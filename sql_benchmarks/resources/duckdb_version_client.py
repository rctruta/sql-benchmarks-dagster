"""Stateful client that executes operations in an isolated subprocess under a
specified DuckDB version via uv."""
import json
import logging
import os
import shutil
import subprocess
import sys
from typing import Dict, Any, Optional

from ..utils.paths import safe_join
from .duckdb_client import refuse_cold

logger = logging.getLogger("dagster")

_INITIALIZED_DB_FILES: set = set()
_LAST_RUN_METRICS: Dict[tuple[str, str], Dict[str, Any]] = {}
_BULK_LOAD_METRICS: Dict[tuple[str, str], Dict[str, Any]] = {}


def _normalize_ru_maxrss_to_bytes(raw_rss: int) -> int:
    """Normalize resource.getrusage ru_maxrss (bytes on macOS, KiB on Linux) to bytes."""
    return int(raw_rss) if sys.platform == "darwin" else int(raw_rss) * 1024


def _find_uv_bin() -> str:
    """Locate the uv binary on PATH or within the active Python environment."""
    bin_path = shutil.which("uv")
    if bin_path:
        return bin_path
    venv_bin = os.path.join(os.path.dirname(sys.executable), "uv")
    if os.path.isfile(venv_bin) and os.access(venv_bin, os.X_OK):
        return venv_bin
    return "uv"


def _parse_worker_error(stderr: str) -> Optional[dict]:
    """The worker's structured error, or None if the worker never reported one.

    The worker prints {"status": "error", ...} as its last stderr line when
    DuckDB itself rejects the query. Anything else (uv unable to install the
    version, an import failure, a crash) means the worker did not run.
    """
    lines = [line for line in stderr.strip().splitlines() if line.strip()]
    if not lines:
        return None
    try:
        payload = json.loads(lines[-1])
    except json.JSONDecodeError:
        return None
    if isinstance(payload, dict) and payload.get("status") == "error":
        return payload
    return None


class DuckDBVersionClient:
    """Stateful client executing DuckDB operations in a version-isolated process."""

    def __init__(self, data_folder: str, version: str):
        self.data_folder = data_folder
        self.version = version

    def _get_db_path(self, partition_key: str) -> str:
        if partition_key is None:
            return os.path.join(self.data_folder, "benchmark.duckdb")
        db_filename = f"benchmark_{partition_key}.duckdb"
        return safe_join(self.data_folder, db_filename)

    def _get_manifest_path(self, partition_key: str) -> str:
        safe_pk = partition_key or "default"
        return safe_join(self.data_folder, f"tables_{safe_pk}.json")

    def _record_manifest(self, partition_key: str, table_name: str, filepath: str) -> None:
        manifest_path = self._get_manifest_path(partition_key)
        try:
            with open(manifest_path, "r", encoding="utf-8") as fh:
                manifest = json.load(fh)
            if not isinstance(manifest, dict):
                manifest = {}
        except FileNotFoundError:
            manifest = {}
        manifest[table_name] = filepath
        with open(manifest_path, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=2, sort_keys=True)

    def bulk_load(
        self,
        filepath: str,
        target_table_name: str,
        partition_key: str,
        table_def: dict = None,
    ) -> None:
        db_path = self._get_db_path(partition_key)
        filepath = os.path.realpath(filepath)

        if db_path not in _INITIALIZED_DB_FILES:
            if os.path.exists(db_path):
                try:
                    os.remove(db_path)
                except OSError as e:
                    print(f"[WARN] Could not remove existing DB file {db_path}: {e}")
            manifest_path = self._get_manifest_path(partition_key)
            try:
                os.remove(manifest_path)
            except FileNotFoundError:
                pass
            _INITIALIZED_DB_FILES.add(db_path)

        os.makedirs(os.path.dirname(db_path), exist_ok=True)

        cmd = [
            _find_uv_bin(),
            "run",
            "--quiet",
            "--no-project",
            f"--with=duckdb=={self.version}",
            "python",
            "-m",
            "sql_benchmarks.resources.duckdb_worker",
            "bulk_load",
            "--db-path",
            db_path,
            "--table-name",
            target_table_name,
            "--filepath",
            filepath,
        ]
        if (table_def or {}).get("external_parquet"):
            cmd.append("--external-parquet")
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(
                f"DuckDB {self.version} bulk_load failed (code {result.returncode}): "
                f"{result.stderr or result.stdout}"
            )
        self._record_manifest(partition_key, target_table_name, filepath)
        ext_marker = self._get_manifest_path(partition_key) + ".external"
        if (table_def or {}).get("external_parquet"):
            with open(ext_marker, "w", encoding="utf-8") as fh:
                fh.write("1\n")
        elif os.path.exists(ext_marker):
            os.remove(ext_marker)
        lines = [line.strip() for line in result.stdout.strip().splitlines() if line.strip()]
        if lines:
            try:
                payload = json.loads(lines[-1])
            except json.JSONDecodeError:
                payload = {}
            if isinstance(payload, dict):
                cache_key = (os.path.realpath(self.data_folder), partition_key or "default")
                bulk_meta: Dict[str, Any] = {}
                if payload.get("write_seconds") is not None:
                    bulk_meta["write_seconds"] = float(payload["write_seconds"])
                if payload.get("db_size_bytes") is not None:
                    bulk_meta["db_size_bytes"] = int(payload["db_size_bytes"])
                _BULK_LOAD_METRICS[cache_key] = bulk_meta

    def run_query(
        self,
        sql: str,
        partition_key: str,
        engine_params: Dict[str, Any] = None,
        *,
        cold: bool,
    ) -> Optional[float]:
        """Run one query in a fresh worker process, so DuckDB's buffer pool is
        always empty. cold has no default; until OS page-cache eviction is
        implemented, cold=True raises.

        Returns None (recorded as DNF) only when DuckDB rejected the query;
        a worker that never ran raises.
        """
        refuse_cold(cold)
        db_path = self._get_db_path(partition_key)

        cmd = [
            _find_uv_bin(),
            "run",
            "--quiet",
            "--no-project",
            f"--with=duckdb=={self.version}",
            "python",
            "-m",
            "sql_benchmarks.resources.duckdb_worker",
            "query",
            "--db-path",
            db_path,
        ]
        manifest_path = self._get_manifest_path(partition_key)
        if os.getenv("SB_OBJECT_STORE_URL") or os.getenv("SB_CLOUD_S3_BUCKET"):
            cmd.extend(["--manifest-path", manifest_path])
        elif os.path.isfile(manifest_path + ".external"):
            cmd.extend(["--manifest-path", manifest_path, "--local-external-parquet"])
        if engine_params:
            cmd.extend(["--engine-params", json.dumps(engine_params)])

        # Pass SQL via stdin to support arbitrarily large queries without shell escaping issues
        result = subprocess.run(cmd, input=sql, capture_output=True, text=True)
        if result.returncode != 0:
            worker_error = _parse_worker_error(result.stderr)
            if worker_error is None:
                raise RuntimeError(
                    f"DuckDB {self.version} worker did not run (code {result.returncode}): "
                    f"{result.stderr.strip() or result.stdout.strip()}"
                )
            logger.warning(
                f"DuckDB {self.version} rejected the query "
                f"({worker_error.get('error_type')}): {worker_error.get('error')}"
            )
            return None

        try:
            lines = [line.strip() for line in result.stdout.strip().splitlines() if line.strip()]
            payload = json.loads(lines[-1])
            duration = float(payload["duration_seconds"])
        except Exception as e:
            raise RuntimeError(
                f"Failed to parse DuckDB worker output: {result.stdout!r}. Error: {e}"
            )

        cache_key = (os.path.realpath(self.data_folder), partition_key or "default")
        metrics: Dict[str, Any] = {}
        bulk_meta = _BULK_LOAD_METRICS.get(cache_key) or {}
        if bulk_meta.get("write_seconds") is not None:
            metrics["write_seconds"] = float(bulk_meta["write_seconds"])
        if payload.get("peak_rss_bytes") is not None:
            metrics["peak_rss_bytes"] = int(payload["peak_rss_bytes"])
        elif payload.get("peak_rss") is not None:
            metrics["peak_rss_bytes"] = _normalize_ru_maxrss_to_bytes(int(payload["peak_rss"]))
        if payload.get("init_seconds") is not None:
            metrics["init_seconds"] = float(payload["init_seconds"])
        if payload.get("row_count") is not None:
            metrics["row_count"] = int(payload["row_count"])
        if payload.get("result_hash") is not None:
            metrics["result_hash"] = str(payload["result_hash"])
        if payload.get("version"):
            metrics["duckdb_version"] = str(payload["version"])
        _LAST_RUN_METRICS[cache_key] = metrics
        return duration

    def capture_explain(
        self,
        sql: str,
        partition_key: str,
        engine_params: Dict[str, Any] = None,
    ) -> Optional[str]:
        """Capture verbatim DuckDB EXPLAIN ANALYZE plan outside timed reps."""
        db_path = self._get_db_path(partition_key)
        cmd = [
            _find_uv_bin(),
            "run",
            "--quiet",
            "--no-project",
            f"--with=duckdb=={self.version}",
            "python",
            "-m",
            "sql_benchmarks.resources.duckdb_worker",
            "query",
            "--db-path",
            db_path,
            "--explain",
        ]
        manifest_path = self._get_manifest_path(partition_key)
        if os.getenv("SB_OBJECT_STORE_URL") or os.getenv("SB_CLOUD_S3_BUCKET"):
            cmd.extend(["--manifest-path", manifest_path])
        elif os.path.isfile(manifest_path + ".external"):
            cmd.extend(["--manifest-path", manifest_path, "--local-external-parquet"])
        if engine_params:
            cmd.extend(["--engine-params", json.dumps(engine_params)])
        result = subprocess.run(cmd, input=sql, capture_output=True, text=True)
        if result.returncode != 0:
            return None
        lines = [line.strip() for line in result.stdout.strip().splitlines() if line.strip()]
        if not lines:
            return None
        payload = json.loads(lines[-1])
        return str(payload.get("explain_text") or "")

    def get_last_run_metrics(self, partition_key: str) -> Dict[str, Any]:
        """Return auxiliary telemetry (peak_rss_bytes, duckdb_version) from the last run."""
        cache_key = (os.path.realpath(self.data_folder), partition_key or "default")
        return dict(_LAST_RUN_METRICS.get(cache_key) or {})
