"""Subprocess client for DataFusion Variant CLI (``dfv``).

Design invariants:
  1. Fresh ``dfv`` process per ``run_query`` call -> engine/metadata/statistics
     caches start empty every iteration.
  2. Single ordered temporary ``.sql`` file (``dfv -f <file>``) -> immune to
     ``dfv`` executing all ``-f`` files before ``-c`` commands.
  3. Strict error detection -> checks BOTH non-zero exit code AND DataFusion
     error lines in stdout/stderr (``dfv`` can exit 0 after a statement error).
  4. Honest cache contract -> ``cold`` has no default; ``cold=True`` raises
     via ``refuse_cold`` until verified OS page-cache eviction exists.
  5. Strict ``engine_params`` allowlist -> unknown keys fail loudly instead of
     becoming silent no-ops.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, Optional

from ..constants import ROOT_DIR
from ..utils.paths import safe_join
from .duckdb_client import refuse_cold

logger = logging.getLogger("dagster")

# Per-(data_folder, partition_key) last run auxiliary telemetry. Stored out-of-band
# so IBenchmarkEngine.run_query keeps its Optional[float] return contract while
# write/read benchmarks still record exact output_bytes and peak_rss_bytes.
_LAST_OUTPUT_BYTES: Dict[tuple[str, str], Optional[int]] = {}
_LAST_PEAK_RSS_BYTES: Dict[tuple[str, str], Optional[int]] = {}
_LAST_INIT_SECONDS: Dict[tuple[str, str], Optional[float]] = {}
_LAST_ROW_COUNT: Dict[tuple[str, str], Optional[int]] = {}


def _run_with_child_rusage(cmd: list[str], cwd: str) -> tuple[int, str, str, Optional[int]]:
    """Run subprocess and capture exact child peak RSS bytes via os.wait4 on POSIX."""
    with tempfile.TemporaryFile(mode="w+t", encoding="utf-8", errors="replace") as out_f, tempfile.TemporaryFile(
        mode="w+t", encoding="utf-8", errors="replace"
    ) as err_f:
        proc = subprocess.Popen(cmd, cwd=cwd, stdout=out_f, stderr=err_f)
        peak_rss_bytes: Optional[int] = None
        if hasattr(os, "wait4"):
            _pid, status, rusage = os.wait4(proc.pid, 0)
            returncode = os.waitstatus_to_exitcode(status)
            raw_rss = int(getattr(rusage, "ru_maxrss", 0) or 0)
            if raw_rss > 0:
                peak_rss_bytes = raw_rss if sys.platform == "darwin" else raw_rss * 1024
        else:
            returncode = proc.wait()
        out_f.seek(0)
        err_f.seek(0)
        return returncode, out_f.read(), err_f.read(), peak_rss_bytes

# Maps YAML engine_params keys -> (DataFusion SET key, expected value kind)
DFV_SETTING_KEYS: Dict[str, tuple[str, str]] = {
    "target_partitions": ("datafusion.execution.target_partitions", "int"),
    "batch_size": ("datafusion.execution.batch_size", "int"),
    "compression": ("datafusion.execution.parquet.compression", "compression"),
    "max_row_group_size": ("datafusion.execution.parquet.max_row_group_size", "int"),
    "allow_single_file_parallelism": (
        "datafusion.execution.parquet.allow_single_file_parallelism",
        "bool",
    ),
    "pushdown_filters": ("datafusion.execution.parquet.pushdown_filters", "bool"),
    "enable_page_index": ("datafusion.execution.parquet.enable_page_index", "bool"),
}

# Client-only knobs (handled in Python rather than emitted as SQL SET)
DFV_CLIENT_KEYS = {"fsync_output"}

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_COMPRESSION_RE = re.compile(
    r"^(uncompressed|snappy|gzip(\(\d+\))?|brotli(\(\d+\))?|lz4|lz4_raw|zstd(\(\d+\))?)$",
    re.IGNORECASE,
)
_COPY_TARGET_RE = re.compile(
    r"\bCOPY\b.+?\bTO\s+'([^']+)'",
    re.IGNORECASE | re.DOTALL,
)
_DFV_ERROR_RE = re.compile(
    r"(?m)^(Error:|DataFusion error:|Arrow error:|External error:|SQL error:|Execution error:|Plan error:)"
)
_DFV_ELAPSED_RE = re.compile(
    r"(?m)^Elapsed[ \t]+([0-9]+(?:\.[0-9]+)?)[ \t]+seconds\.[ \t\r]*$"
)
_DFV_ROWS_RE = re.compile(
    r"(?m)^([0-9]+)[ \t]+row(?:\(s\)|s)?[ \t]+(?:fetched|in[ \t]+set)\."
)


def _parse_last_row_count(stdout: str) -> Optional[int]:
    matches = _DFV_ROWS_RE.findall(stdout)
    if not matches:
        return None
    return int(matches[-1])


def _parse_last_elapsed_seconds(stdout: str) -> Optional[float]:
    """Return the final statement's ``Elapsed X.XXX seconds.`` value from ``dfv`` stdout."""
    matches = _DFV_ELAPSED_RE.findall(stdout)
    if not matches:
        return None
    return float(matches[-1])


def _parse_ddl_init_seconds(stdout: str) -> Optional[float]:
    """Sum preceding ``Elapsed X.XXX seconds.`` lines (SET / CREATE EXTERNAL TABLE DDL)."""
    matches = _DFV_ELAPSED_RE.findall(stdout)
    if len(matches) <= 1:
        return None
    return sum(float(x) for x in matches[:-1])


def find_dfv_binary(explicit_path: Optional[str] = None) -> str:
    """Resolve the ``dfv`` binary from explicit config, ``SB_DFV_BIN``, or PATH."""
    candidates = [
        explicit_path,
        os.getenv("SB_DFV_BIN"),
        shutil.which("dfv"),
    ]
    for cand in candidates:
        if cand:
            resolved = os.path.expanduser(os.path.expandvars(cand))
            if os.path.isfile(resolved) and os.access(resolved, os.X_OK):
                return resolved
            raise FileNotFoundError(
                f"Configured dfv binary is not executable: {resolved!r}"
            )
    raise FileNotFoundError(
        "dfv binary not found. Set SB_DFV_BIN=/path/to/datafusion-variant/target/release/dfv "
        "or place 'dfv' on PATH."
    )


def _format_setting_sql(key: str, value: Any) -> str:
    if key not in DFV_SETTING_KEYS:
        allowed = sorted(set(DFV_SETTING_KEYS) | DFV_CLIENT_KEYS)
        raise ValueError(
            f"Unknown dfv engine_param {key!r}. Allowed keys: {allowed}"
        )
    df_key, kind = DFV_SETTING_KEYS[key]
    if kind == "int":
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError(
                f"dfv setting {key!r} expects a positive integer, got {value!r}"
            )
        return f"SET {df_key} = {value};"
    if kind == "bool":
        if not isinstance(value, bool):
            raise ValueError(
                f"dfv setting {key!r} expects a boolean, got {value!r}"
            )
        return f"SET {df_key} = {'true' if value else 'false'};"
    if kind == "compression":
        if not isinstance(value, str) or not _COMPRESSION_RE.match(value.strip()):
            raise ValueError(
                f"dfv setting 'compression' has invalid codec {value!r}"
            )
        codec = value.strip().lower()
        return f"SET {df_key} = '{codec}';"
    raise ValueError(f"Unsupported setting kind {kind!r} for key {key!r}")


def _escape_sql_path(path: str) -> str:
    return path.replace("'", "''")


def _extract_copy_targets(sql: str) -> list[str]:
    return [m.group(1) for m in _COPY_TARGET_RE.finditer(sql)]


def _fsync_file(path: str) -> None:
    if not os.path.isfile(path):
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class DfvClient:
    """Stateful manifest-backed client executing SQL in a fresh ``dfv`` process."""

    def __init__(
        self,
        data_folder: str,
        dfv_binary: Optional[str] = None,
        workdir: Optional[str] = None,
    ):
        self.data_folder = data_folder
        self.dfv_binary = dfv_binary
        self.workdir = workdir or ROOT_DIR

    def _manifest_path(self, partition_key: str) -> str:
        safe_pk = partition_key or "default"
        return safe_join(self.data_folder, f"tables_{safe_pk}.json")

    def _load_manifest(self, partition_key: str) -> Dict[str, str]:
        path = self._manifest_path(partition_key)
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except FileNotFoundError:
            return {}
        if not isinstance(data, dict):
            raise ValueError(f"Corrupt dfv table manifest: {path}")
        return {str(k): str(v) for k, v in data.items()}

    def bulk_load(
        self,
        filepath: str,
        target_table_name: str,
        partition_key: str,
        table_def: Optional[dict] = None,
    ) -> None:
        """Register a staged Parquet file in this partition's manifest (zero-copy)."""
        if not _IDENT_RE.match(target_table_name):
            raise ValueError(f"Invalid SQL table identifier: {target_table_name!r}")
        real_path = os.path.realpath(filepath)
        if not os.path.exists(real_path):
            raise FileNotFoundError(f"Parquet file not found for dfv bulk_load: {real_path}")

        os.makedirs(self.data_folder, exist_ok=True)
        manifest = self._load_manifest(partition_key)
        manifest[target_table_name] = real_path
        manifest_path = self._manifest_path(partition_key)
        with open(manifest_path, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=2, sort_keys=True)

    def build_script(
        self,
        sql: str,
        partition_key: str,
        engine_params: Optional[Dict[str, Any]] = None,
    ) -> tuple[str, bool]:
        """Assemble the ordered SQL script (SET -> CREATE EXTERNAL TABLE -> query)."""
        params = dict(engine_params or {})
        fsync_output = params.pop("fsync_output", False)
        if not isinstance(fsync_output, bool):
            raise ValueError(
                f"dfv setting 'fsync_output' expects a boolean, got {fsync_output!r}"
            )

        lines: list[str] = []
        for key in sorted(params.keys()):
            lines.append(_format_setting_sql(key, params[key]))

        manifest = self._load_manifest(partition_key)
        cloud_bucket = (os.getenv("SB_CLOUD_S3_BUCKET") or "").strip()
        cloud_root = os.getenv("SB_CLOUD_S3_ROOT") or ""
        cloud_prefix = (os.getenv("SB_CLOUD_S3_PREFIX") or "").strip().strip("/")
        for tbl_name, tbl_path in sorted(manifest.items()):
            if not _IDENT_RE.match(tbl_name):
                raise ValueError(f"Invalid table name in manifest: {tbl_name!r}")
            loc_path = tbl_path
            if cloud_bucket and cloud_root:
                from ..utils.cloud_s3 import resolve_local_path_to_s3_uri

                loc_path = resolve_local_path_to_s3_uri(
                    tbl_path, cloud_root, cloud_bucket, cloud_prefix
                )
            escaped = _escape_sql_path(loc_path)
            lines.append(
                f"CREATE EXTERNAL TABLE IF NOT EXISTS {tbl_name} "
                f"STORED AS PARQUET LOCATION '{escaped}';"
            )

        query = sql.strip()
        if not query:
            raise ValueError("dfv run_query received empty SQL")
        if not query.endswith(";"):
            query = query + ";"
        lines.append(query)
        return "\n".join(lines) + "\n", fsync_output

    def run_query(
        self,
        sql: str,
        partition_key: str,
        engine_params: Optional[Dict[str, Any]] = None,
        *,
        cold: bool,
    ) -> Optional[float]:
        """Execute SQL in a fresh ``dfv`` process and return query execution seconds.

        Duration is parsed from ``dfv``'s final ``Elapsed X.XXX seconds.`` line
        (plus measured ``fsync`` delta when ``fsync_output=True``), excluding CLI
        startup, ``SET`` statements, and ``CREATE EXTERNAL TABLE`` registration so
        the timing boundary matches ``duckdb_worker.py``. Falls back to subprocess
        wall-clock time if ``dfv`` stdout omits an ``Elapsed`` line.

        ``cold`` has no default: until verified OS page-cache eviction exists,
        ``cold=True`` raises via ``refuse_cold``.
        """
        refuse_cold(cold)
        cache_key = (os.path.realpath(self.data_folder), partition_key or "default")
        _LAST_OUTPUT_BYTES.pop(cache_key, None)
        _LAST_PEAK_RSS_BYTES.pop(cache_key, None)
        _LAST_INIT_SECONDS.pop(cache_key, None)
        dfv_bin = find_dfv_binary(self.dfv_binary)
        script_text, fsync_output = self.build_script(sql, partition_key, engine_params)

        copy_targets = [
            target if os.path.isabs(target) else os.path.join(self.workdir, target)
            for target in _extract_copy_targets(sql)
        ]
        for target in copy_targets:
            parent = os.path.dirname(target)
            if parent:
                os.makedirs(parent, exist_ok=True)
            if os.path.isfile(target):
                os.unlink(target)

        tmp_path: Optional[str] = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                suffix=".sql",
                prefix="sbd_dfv_",
                delete=False,
            ) as tmp:
                tmp.write(script_text)
                tmp_path = tmp.name

            t0 = time.perf_counter()
            returncode, stdout_text, stderr_text, child_peak_rss = _run_with_child_rusage(
                [dfv_bin, "-f", tmp_path],
                cwd=self.workdir,
            )
            t_after_proc = time.perf_counter()
            if fsync_output:
                for target in copy_targets:
                    _fsync_file(target)
            t_end = time.perf_counter()
            wall_duration = t_end - t0
            fsync_duration = (t_end - t_after_proc) if fsync_output else 0.0
        finally:
            if tmp_path and os.path.exists(tmp_path):
                os.unlink(tmp_path)

        combined_output = "\n".join(
            part for part in (stdout_text, stderr_text) if part
        )
        if returncode != 0:
            raise RuntimeError(
                f"dfv exited with code {returncode}: {combined_output.strip()[:600]}"
            )
        err_match = _DFV_ERROR_RE.search(combined_output)
        if err_match:
            logger.warning(
                "dfv reported a SQL/execution error (partition=%s): %s",
                partition_key,
                combined_output[err_match.start() : err_match.start() + 400].strip(),
            )
            return None

        query_elapsed = _parse_last_elapsed_seconds(stdout_text or "")
        if query_elapsed is not None:
            duration = query_elapsed + fsync_duration
        else:
            logger.debug(
                "dfv stdout omitted 'Elapsed' line (partition=%s); falling back to wall time %.4fs",
                partition_key,
                wall_duration,
            )
            duration = wall_duration

        total_output_bytes = 0
        has_file_output = False
        for target in copy_targets:
            if not os.path.exists(target):
                raise RuntimeError(
                    f"dfv completed without error but expected COPY output is missing: {target}"
                )
            if os.path.isfile(target):
                size_bytes = os.path.getsize(target)
                total_output_bytes += size_bytes
                has_file_output = True
                logger.info(
                    "dfv COPY output partition=%s path=%s bytes=%d duration=%.4fs fsync=%s",
                    partition_key,
                    target,
                    size_bytes,
                    duration,
                    fsync_output,
                )
            elif os.path.isdir(target):
                dir_bytes = 0
                for dirpath, _dirnames, filenames in os.walk(target):
                    for fname in filenames:
                        dir_bytes += os.path.getsize(os.path.join(dirpath, fname))
                total_output_bytes += dir_bytes
                has_file_output = True
                logger.info(
                    "dfv COPY output dir partition=%s path=%s bytes=%d duration=%.4fs fsync=%s",
                    partition_key,
                    target,
                    dir_bytes,
                    duration,
                    fsync_output,
                )

        cache_key = (os.path.realpath(self.data_folder), partition_key or "default")
        _LAST_OUTPUT_BYTES[cache_key] = total_output_bytes if has_file_output else None
        _LAST_PEAK_RSS_BYTES[cache_key] = child_peak_rss
        _LAST_INIT_SECONDS[cache_key] = _parse_ddl_init_seconds(stdout_text or "")
        _LAST_ROW_COUNT[cache_key] = _parse_last_row_count(stdout_text or "")

        return duration

    def capture_explain(
        self,
        sql: str,
        partition_key: str,
        engine_params: Optional[Dict[str, Any]] = None,
    ) -> Optional[str]:
        """Capture verbatim dfv EXPLAIN ANALYZE plan outside timed benchmark reps."""
        clean_sql = (sql or "").strip().rstrip(";").strip()
        if not clean_sql:
            return None
        dfv_bin = find_dfv_binary(self.dfv_binary)
        script_text, _fsync = self.build_script(
            f"EXPLAIN ANALYZE {clean_sql};", partition_key, engine_params
        )
        tmp_path: Optional[str] = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", suffix=".sql", prefix="sbd_dfv_exp_", delete=False
            ) as tmp:
                tmp.write(script_text)
                tmp_path = tmp.name
            res = subprocess.run([dfv_bin, "-f", tmp_path], cwd=self.workdir, capture_output=True, text=True)
            return res.stdout if res.returncode == 0 else None
        finally:
            if tmp_path and os.path.exists(tmp_path):
                os.unlink(tmp_path)

    def get_last_output_bytes(self, partition_key: str) -> Optional[int]:
        """Return total bytes written by the last successful COPY on this partition."""
        cache_key = (os.path.realpath(self.data_folder), partition_key or "default")
        return _LAST_OUTPUT_BYTES.get(cache_key)

    def get_last_run_metrics(self, partition_key: str) -> Dict[str, Any]:
        """Return auxiliary telemetry (output_bytes, peak_rss_bytes, init_seconds, row_count)."""
        cache_key = (os.path.realpath(self.data_folder), partition_key or "default")
        metrics: Dict[str, Any] = {}
        out_b = _LAST_OUTPUT_BYTES.get(cache_key)
        if out_b is not None:
            metrics["output_bytes"] = out_b
        rss_b = _LAST_PEAK_RSS_BYTES.get(cache_key)
        if rss_b is not None:
            metrics["peak_rss_bytes"] = rss_b
        init_s = _LAST_INIT_SECONDS.get(cache_key)
        if init_s is not None:
            metrics["init_seconds"] = init_s
        row_c = _LAST_ROW_COUNT.get(cache_key)
        if row_c is not None:
            metrics["row_count"] = row_c
        return metrics
