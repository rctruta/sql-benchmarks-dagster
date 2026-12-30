"""Reusable cloud and Linux cold-cache benchmarking primitives for ``sqlbenchdag``.

Extracted from verified AWS EC2 (``c7gd.2xlarge``) + same-region S3 studies
(capsules ``c928f745`` and ``47cc581c``) so both local Dagster runs and standalone
cloud reproducibility runners share one tested implementation:

- Strict ``s3://`` URI validation via ``urllib.parse.urlparse`` (no substring matching).
- Physical Parquet layout audit via ``pyarrow.parquet.ParquetFile`` (actual row groups,
  min/max rows per row group, file size, and exact Thrift footer bytes).
- Exact child Peak RSS via Linux ``/proc/self/status`` ``VmHWM`` (immune to POSIX
  ``fork()`` ``ru_maxrss`` inheritance from memory-heavy parent builders).
- Explicit Linux OS page-cache eviction (``sync`` + ``/proc/sys/vm/drop_caches``).
- Warm HTTPS HEAD RTT probing for same-region or cross-WAN S3 calibration.
- DataFusion / ``dfv`` ``EXPLAIN ANALYZE`` metric extraction (``bytes_scanned``,
  ``output_bytes``, ``scan_efficiency_ratio``, ``output_rows_skew``, ``projection``).
- Deterministic mirrored-cyclic ABBA schedule generator for ``k >= 2`` engines/lanes.
"""

from __future__ import annotations

import http.client
import os
import pathlib
import re
import resource
import statistics
import subprocess
import sys
import time
from typing import Any, Sequence
from urllib.parse import urlparse

import pyarrow.parquet as pq

_BYTES_UNIT_SCALE: dict[str, float] = {
    "B": 1.0,
    "KB": 1e3,
    "MB": 1e6,
    "GB": 1e9,
    "TB": 1e12,
    "KIB": float(1024),
    "MIB": float(1024**2),
    "GIB": float(1024**3),
}

_COUNT_UNIT_SCALE: dict[str, float] = {
    "": 1.0,
    "K": 1e3,
    "M": 1e6,
    "B": 1e9,
}

_VMHWM_RE = re.compile(r"^VmHWM:[ \t]+([0-9]+)[ \t]+kB$")
_PROJECTION_RE = re.compile(r"projection=\[([^\]]*)\]")
_BYTES_METRIC_RE = re.compile(
    r"\b(bytes_scanned|bytes_processed|output_bytes)=([0-9]+(?:\.[0-9]+)?)[ \t]*(B|KB|MB|GB|TB|KiB|MiB|GiB)\b"
)
_OUTPUT_ROWS_RE = re.compile(r"\boutput_rows=([0-9]+(?:\.[0-9]+)?)[ \t]*([KMB])?\b")
_SKEW_RE = re.compile(r"\boutput_rows_skew=([0-9]+(?:\.[0-9]+)?)%")
_SCAN_EFF_RE = re.compile(r"\bscan_efficiency_ratio=([0-9]+(?:\.[0-9]+)?)%")


def is_s3_uri(uri: str) -> bool:
    """Return True iff *uri* is a well-formed ``s3://<bucket>/<key>`` URI."""
    parsed = urlparse(uri)
    return parsed.scheme == "s3" and bool(parsed.netloc) and len(parsed.path.lstrip("/")) > 0


def parse_s3_uri(uri: str) -> tuple[str, str]:
    """Parse ``s3://<bucket>/<key>`` into ``(bucket, key)`` or raise ``ValueError``."""
    parsed = urlparse(uri)
    key = parsed.path.lstrip("/")
    if parsed.scheme != "s3" or not parsed.netloc or not key:
        raise ValueError(f"Expected s3://<bucket>/<key>, got: {uri!r}")
    return parsed.netloc, key


def inspect_parquet_layout(path: str | pathlib.Path) -> dict[str, Any]:
    """Audit a physical Parquet file's row-group layout and Thrift footer length.

    Reads actual row-group counts via ``pyarrow.parquet.ParquetFile`` and the exact
    4-byte little-endian Thrift footer length preceding the trailing ``PAR1`` magic,
    preventing silent row-group splits from going undetected.
    """
    p = pathlib.Path(path)
    pf = pq.ParquetFile(p)
    meta = pf.metadata
    rg_rows = [meta.row_group(i).num_rows for i in range(meta.num_row_groups)]
    rg_bytes = [meta.row_group(i).total_byte_size for i in range(meta.num_row_groups)]
    file_bytes = p.stat().st_size

    with p.open("rb") as fh:
        fh.seek(-8, os.SEEK_END)
        trailer = fh.read(8)
    if len(trailer) != 8 or trailer[4:] != b"PAR1":
        raise ValueError(f"Invalid Parquet trailer in {p}")
    footer_bytes = int.from_bytes(trailer[:4], "little")

    return {
        "filename": p.name,
        "num_rows": meta.num_rows,
        "num_columns": meta.num_columns,
        "num_row_groups": meta.num_row_groups,
        "min_rows_per_rg": min(rg_rows) if rg_rows else 0,
        "max_rows_per_rg": max(rg_rows) if rg_rows else 0,
        "avg_rg_uncomp_mb": round(statistics.mean(rg_bytes) / (1024 * 1024), 2) if rg_bytes else 0.0,
        "file_bytes": file_bytes,
        "file_mib": round(file_bytes / (1024 * 1024), 2),
        "footer_bytes": footer_bytes,
        "footer_kib": round(footer_bytes / 1024.0, 2),
        "column_names": [pf.schema_arrow.field(i).name for i in range(len(pf.schema_arrow))],
    }


def read_process_vmhwm_mb(status_path: str | pathlib.Path = "/proc/self/status") -> float:
    """Return current process Peak RSS in MiB using Linux ``VmHWM`` when available.

    On Linux, ``os.wait4`` / ``RUSAGE_CHILDREN`` inherits the parent's ``ru_maxrss``
    across ``fork()``. Reading ``VmHWM`` inside the exec'd worker process gives the
    worker's true Peak RSS because ``execve()`` resets ``VmHWM``. Falls back cleanly
    to ``resource.getrusage(RUSAGE_SELF)`` on macOS and non-procfs hosts.
    """
    p = pathlib.Path(status_path)
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    for line in text.splitlines():
        m = _VMHWM_RE.match(line.strip())
        if m:
            return round(int(m.group(1)) / 1024.0, 2)

    raw_rss = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    divisor = float(1024 * 1024) if sys.platform == "darwin" else 1024.0
    return round(raw_rss / divisor, 2)


def drop_linux_page_caches(*, dry_run: bool = False) -> dict[str, Any]:
    """Evict Linux OS page cache, dentries, and inodes (``sync`` + ``drop_caches=3``).

    Returns a structured status record rather than silently succeeding on non-Linux hosts.
    """
    if not sys.platform.startswith("linux"):
        return {
            "supported": False,
            "dropped": False,
            "platform": sys.platform,
            "reason": "Linux /proc/sys/vm/drop_caches unavailable on this platform",
        }
    if dry_run:
        return {
            "supported": True,
            "dropped": False,
            "platform": sys.platform,
            "reason": "dry_run=True",
        }
    os.sync()
    proc_file = pathlib.Path("/proc/sys/vm/drop_caches")
    try:
        proc_file.write_text("3\n", encoding="utf-8")
    except PermissionError:
        subprocess.run(
            ["sudo", "-n", "sh", "-c", "sync; echo 3 > /proc/sys/vm/drop_caches"],
            check=True,
        )
    return {
        "supported": True,
        "dropped": True,
        "platform": sys.platform,
        "reason": "ok",
    }


def probe_s3_head_rtt_ms(
    bucket: str,
    key: str,
    region: str = "us-east-1",
    *,
    reps: int = 5,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    """Measure warm HTTPS HEAD round-trip latency (ms) to an S3 virtual-hosted endpoint."""
    if not bucket or not key:
        raise ValueError("bucket and key must be non-empty")
    if reps < 1:
        raise ValueError("reps must be >= 1")

    host = f"{bucket}.s3.{region}.amazonaws.com"
    path = "/" + key.lstrip("/")
    samples_ms: list[float] = []
    conn = http.client.HTTPSConnection(host, timeout=timeout_s)
    try:
        # 1 warm-up HEAD to establish TLS session before measuring steady-state RTT
        conn.request("HEAD", path)
        conn.getresponse().read()
        for _ in range(reps):
            t0 = time.perf_counter()
            conn.request("HEAD", path)
            conn.getresponse().read()
            samples_ms.append(round((time.perf_counter() - t0) * 1000.0, 2))
    finally:
        conn.close()

    return {
        "host": host,
        "region": region,
        "reps": reps,
        "median_ms": round(statistics.median(samples_ms), 2),
        "min_ms": min(samples_ms),
        "max_ms": max(samples_ms),
        "samples_ms": samples_ms,
    }


def parse_dfv_explain_metrics(explain_text: str) -> dict[str, Any]:
    """Extract scan-node metrics from DataFusion / ``dfv`` ``EXPLAIN ANALYZE`` output.

    Targets the ``DataSourceExec`` (or legacy ``ParquetExec``) line to report exact
    ``projection``, ``bytes_scanned``, ``bytes_processed``, ``output_bytes``,
    ``output_rows``, ``output_rows_skew_pct``, and ``scan_efficiency_pct``.
    """
    scan_line = ""
    for line in explain_text.splitlines():
        if "DataSourceExec:" in line or "ParquetExec:" in line:
            scan_line = line
            break

    if not scan_line:
        return {"found_scan": False}

    result: dict[str, Any] = {"found_scan": True}

    proj_match = _PROJECTION_RE.search(scan_line)
    if proj_match:
        raw_proj = proj_match.group(1).strip()
        result["projection"] = [col.strip() for col in raw_proj.split(",") if col.strip()]

    for name, num_str, unit in _BYTES_METRIC_RE.findall(scan_line):
        val = float(num_str)
        scale = _BYTES_UNIT_SCALE[unit.upper()]
        result[f"{name}_raw"] = f"{num_str} {unit}"
        result[f"{name}_bytes"] = int(round(val * scale))
        if name == "bytes_scanned":
            result["bytes_scanned_mb"] = round((val * scale) / 1e6, 2)
        elif name == "output_bytes":
            result["output_bytes_gb"] = round((val * scale) / 1e9, 2)

    rows_match = _OUTPUT_ROWS_RE.search(scan_line)
    if rows_match:
        row_val = float(rows_match.group(1))
        row_unit = (rows_match.group(2) or "").upper()
        result["output_rows"] = int(round(row_val * _COUNT_UNIT_SCALE[row_unit]))

    skew_match = _SKEW_RE.search(scan_line)
    if skew_match:
        result["output_rows_skew_pct"] = float(skew_match.group(1))

    eff_match = _SCAN_EFF_RE.search(scan_line)
    if eff_match:
        result["scan_efficiency_pct"] = float(eff_match.group(1))

    return result


def build_mirrored_abba_schedule(items: Sequence[str], replications: int) -> list[list[str]]:
    """Build a deterministic mirrored-cyclic ABBA schedule over *items*.

    For ``k`` items across ``replications`` rounds, round ``r`` rotates the base order
    by ``r // 2`` and reverses it on odd ``r``, neutralizing monotonic drift (thermal,
    S3 cache warming, background noise) across both 2-engine and multi-lane matrices.
    """
    base = list(items)
    if not base:
        raise ValueError("items must be non-empty")
    if replications < 1:
        raise ValueError("replications must be >= 1")

    k = len(base)
    schedule: list[list[str]] = []
    for r in range(replications):
        shift = (r // 2) % k
        rotated = base[shift:] + base[:shift]
        if r % 2 == 1:
            rotated = list(reversed(rotated))
        schedule.append(rotated)
    return schedule
