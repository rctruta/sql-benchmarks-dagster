"""Subprocess-isolated client for Lance (`pylance`) benchmarks via `uv run --no-project`.

Design invariants (matching `duckdb_version_client.py` + `dfv_client.py`):
  1. Fresh worker process per `run_query` -> empty Lance/DataFusion caches and
     exact per-process peak RSS (`ru_maxrss`) on every replication.
  2. Strict query-only timing -> `duration_seconds` measures only `ds.take(...)`
     or `ds.sql(...).build().to_stream_reader().read_all()`; dataset open time
     is recorded separately as `init_seconds`.
  3. Zero dependency pollution -> `pylance` stays isolated inside `uv`'s worker
     environment (`--with pylance==<version>`), keeping `sqlbenchdag`'s main
     wheel and `uv.lock` clean.
  4. Honest cache contract -> `cold` has no default; `cold=True` raises via
     `refuse_cold` until verified OS page-cache eviction exists.
  5. Strict `engine_params` allowlist -> unknown keys fail loudly.
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
from typing import Any, Dict, Optional

from ..utils.paths import safe_join
from .duckdb_client import refuse_cold
from .duckdb_version_client import _find_uv_bin, _parse_worker_error

logger = logging.getLogger("dagster")

DEFAULT_PYLANCE_VERSION = "15.0.0"
DEFAULT_PYARROW_VERSION = ""
DEFAULT_NUMPY_VERSION = ""

LANCE_SETTING_KEYS = frozenset({
    "storage_version",
    "compression",
    "max_rows_per_file",
    "max_rows_per_group",
})

_SAFE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ALLOWED_COMPRESSIONS = frozenset({"zstd", "lz4", "none"})
_ALLOWED_STORAGE_VERSIONS = frozenset({"stable", "legacy", "2.0", "2.1", "2.2"})

# Out-of-band per-(data_folder, partition_key) last run telemetry so
# IBenchmarkEngine.run_query keeps its Optional[float] return contract while
# benchmark_factory captures peak_rss_bytes, init_seconds, output_bytes, etc.
_LAST_RUN_METRICS: Dict[tuple[str, str], Dict[str, Any]] = {}
_BULK_LOAD_METRICS: Dict[tuple[str, str], Dict[str, Any]] = {}


def _validate_lance_params(engine_params: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    params = dict(engine_params or {})
    for key, val in params.items():
        if key not in LANCE_SETTING_KEYS:
            raise ValueError(
                f"Unknown lance engine_param {key!r}. Allowed: {sorted(LANCE_SETTING_KEYS)}"
            )
        if key == "storage_version" and str(val).lower() not in _ALLOWED_STORAGE_VERSIONS:
            raise ValueError(f"Invalid lance storage_version: {val!r}")
        if key == "compression" and str(val).lower() not in _ALLOWED_COMPRESSIONS:
            raise ValueError(f"Invalid lance compression: {val!r}")
        if key in ("max_rows_per_file", "max_rows_per_group"):
            if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
                raise ValueError(f"lance setting {key!r} expects a positive integer, got {val!r}")
    return params


class LanceClient:
    """Manifest-backed client executing Lance operations in isolated `uv` subprocesses."""

    def __init__(
        self,
        data_folder: str,
        pylance_version: str = DEFAULT_PYLANCE_VERSION,
        pyarrow_version: str = DEFAULT_PYARROW_VERSION,
        numpy_version: str = DEFAULT_NUMPY_VERSION,
    ) -> None:
        self.data_folder = data_folder
        self.pylance_version = pylance_version
        self.pyarrow_version = pyarrow_version
        self.numpy_version = numpy_version

    def _manifest_path(self, partition_key: str) -> str:
        safe_pk = partition_key or "default"
        return safe_join(self.data_folder, f"tables_{safe_pk}.json")

    def _dataset_path(self, table_name: str) -> str:
        return safe_join(self.data_folder, f"{table_name}.lance")

    def _load_manifest(self, partition_key: str) -> Dict[str, str]:
        path = self._manifest_path(partition_key)
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except FileNotFoundError:
            return {}
        if not isinstance(data, dict):
            raise ValueError(f"Corrupt lance table manifest: {path}")
        return {str(k): str(v) for k, v in data.items()}

    def _base_worker_cmd(self) -> list[str]:
        worker_script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lance_worker.py")
        pyarrow_spec = f"pyarrow=={self.pyarrow_version}" if self.pyarrow_version else "pyarrow"
        numpy_spec = f"numpy=={self.numpy_version}" if self.numpy_version else "numpy"
        return [
            _find_uv_bin(),
            "run",
            "--quiet",
            "--no-project",
            f"--with=pylance=={self.pylance_version}",
            f"--with={pyarrow_spec}",
            f"--with={numpy_spec}",
            "python",
            worker_script,
        ]

    def bulk_load(
        self,
        filepath: str,
        target_table_name: str,
        partition_key: str,
        table_def: Optional[dict] = None,
    ) -> None:
        """Convert staged Parquet into a `.lance` dataset inside an isolated worker."""
        if not _SAFE_IDENT_RE.match(target_table_name):
            raise ValueError(f"Invalid Lance table identifier: {target_table_name!r}")
        real_path = os.path.realpath(filepath)
        if not os.path.exists(real_path):
            raise FileNotFoundError(f"Parquet file not found for lance bulk_load: {real_path}")

        os.makedirs(self.data_folder, exist_ok=True)
        tdef = table_def or {}
        shared_name = tdef.get("_resolved_lance_dataset_name")
        if shared_name:
            if not _SAFE_IDENT_RE.match(str(shared_name)):
                raise ValueError(f"Invalid shared Lance dataset identifier: {shared_name!r}")
            dataset_path = self._dataset_path(str(shared_name))
            if os.path.isdir(os.path.join(dataset_path, "_versions")):
                manifest = self._load_manifest(partition_key)
                manifest[target_table_name] = dataset_path
                manifest_path = self._manifest_path(partition_key)
                with open(manifest_path, "w", encoding="utf-8") as fh:
                    json.dump(manifest, fh, indent=2, sort_keys=True)
                logger.info(
                    "Lance bulk_load reusing existing shared dataset %s for table=%s",
                    dataset_path,
                    target_table_name,
                )
                return
        else:
            dataset_path = self._dataset_path(target_table_name)
        storage_version = str(tdef.get("lance_storage_version", "stable"))
        compression = str(tdef.get("lance_compression", "zstd"))

        cmd = [
            *self._base_worker_cmd(),
            "bulk_load",
            "--dataset-path",
            dataset_path,
            "--table-name",
            target_table_name,
            "--filepath",
            real_path,
            "--storage-version",
            storage_version,
            "--compression",
            compression,
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(
                f"Lance {self.pylance_version} bulk_load failed (code {result.returncode}): "
                f"{result.stderr.strip() or result.stdout.strip()}"
            )

        lines = [line.strip() for line in result.stdout.strip().splitlines() if line.strip()]
        payload = json.loads(lines[-1])

        manifest = self._load_manifest(partition_key)
        manifest[target_table_name] = dataset_path
        manifest_path = self._manifest_path(partition_key)
        with open(manifest_path, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=2, sort_keys=True)

        cache_key = (os.path.realpath(self.data_folder), partition_key or "default")
        _BULK_LOAD_METRICS[cache_key] = {
            "write_seconds": float(payload["duration_seconds"]),
            "output_bytes": int(payload["output_bytes"]),
            "pylance_version": str(payload.get("version", self.pylance_version)),
        }
        logger.info(
            "Lance bulk_load table=%s rows=%d bytes=%d duration=%.3fs (pylance=%s)",
            target_table_name,
            int(payload.get("row_count", 0)),
            int(payload.get("output_bytes", 0)),
            float(payload.get("duration_seconds", 0.0)),
            payload.get("version"),
        )

    def run_query(
        self,
        sql: str,
        partition_key: str,
        engine_params: Optional[Dict[str, Any]] = None,
        *,
        cold: bool,
    ) -> Optional[float]:
        """Run one Lance SQL or LANCE_TAKE query in a fresh isolated subprocess."""
        refuse_cold(cold)
        params = _validate_lance_params(engine_params)
        cache_key = (os.path.realpath(self.data_folder), partition_key or "default")
        _LAST_RUN_METRICS.pop(cache_key, None)

        manifest_path = self._manifest_path(partition_key)
        cmd = [
            *self._base_worker_cmd(),
            "query",
            "--manifest-path",
            manifest_path,
        ]
        if params:
            cmd.extend(["--engine-params", json.dumps(params)])

        result = subprocess.run(cmd, input=sql, capture_output=True, text=True)
        if result.returncode != 0:
            worker_error = _parse_worker_error(result.stderr)
            if worker_error is None:
                raise RuntimeError(
                    f"Lance {self.pylance_version} worker did not run (code {result.returncode}): "
                    f"{result.stderr.strip() or result.stdout.strip()}"
                )
            logger.warning(
                "Lance %s rejected query (%s): %s",
                self.pylance_version,
                worker_error.get("error_type"),
                worker_error.get("error"),
            )
            return None

        try:
            lines = [line.strip() for line in result.stdout.strip().splitlines() if line.strip()]
            payload = json.loads(lines[-1])
            duration = float(payload["duration_seconds"])
        except Exception as exc:
            raise RuntimeError(
                f"Failed to parse Lance worker output: {result.stdout!r}. Error: {exc}"
            ) from exc

        metrics: Dict[str, Any] = {
            "peak_rss_bytes": int(payload["peak_rss_bytes"]),
            "init_seconds": float(payload["init_seconds"]),
            "row_count": int(payload["row_count"]),
            "result_hash": payload.get("result_hash"),
            "pylance_version": str(payload.get("version", self.pylance_version)),
        }
        bulk_meta = _BULK_LOAD_METRICS.get(cache_key)
        if bulk_meta and "output_bytes" in bulk_meta:
            metrics["output_bytes"] = bulk_meta["output_bytes"]
            metrics["write_seconds"] = bulk_meta["write_seconds"]
        _LAST_RUN_METRICS[cache_key] = metrics
        return duration

    def capture_explain(
        self,
        sql: str,
        partition_key: str,
        engine_params: Optional[Dict[str, Any]] = None,
    ) -> Optional[str]:
        """Capture verbatim Lance query plan outside timed reps."""
        params = _validate_lance_params(engine_params)
        manifest_path = self._manifest_path(partition_key)
        cmd = [*self._base_worker_cmd(), "query", "--manifest-path", manifest_path, "--explain"]
        if params:
            cmd.extend(["--engine-params", json.dumps(params)])
        result = subprocess.run(cmd, input=sql, capture_output=True, text=True)
        if result.returncode != 0:
            return None
        lines = [line.strip() for line in result.stdout.strip().splitlines() if line.strip()]
        if not lines:
            return None
        payload = json.loads(lines[-1])
        return str(payload.get("explain_text") or "")

    def get_last_run_metrics(self, partition_key: str) -> Dict[str, Any]:
        cache_key = (os.path.realpath(self.data_folder), partition_key or "default")
        return dict(_LAST_RUN_METRICS.get(cache_key) or {})
