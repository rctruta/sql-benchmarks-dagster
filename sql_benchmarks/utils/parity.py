"""Cross-engine result parity hashing and fail-closed verification.

Computes a deterministic, engine-agnostic SHA-256 digest over query output rows
(normalizing NULLs, booleans, floats/Decimals, and row ordering) so DuckDB,
DataFusion, Lance, and dfv outputs can be verified automatically on every run.
"""
from __future__ import annotations

from decimal import Decimal
import hashlib
import math
from typing import Any, Dict, Iterable, Optional, Sequence, Tuple

MAX_DIGEST_ROWS = 10_000


def normalize_cell(val: Any) -> str:
    """Canonical string representation matching across DuckDB, DataFusion, and Lance."""
    if val is None:
        return "NULL"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, Decimal):
        val = float(val)
    if isinstance(val, float):
        if math.isnan(val):
            return "NaN"
        if math.isinf(val):
            return "Inf" if val > 0 else "-Inf"
        return f"{0.0 if val == 0.0 else val:.6g}"
    if isinstance(val, (bytes, bytearray, memoryview)):
        return bytes(val).hex()
    return str(val)


def compute_result_digest(
    rows: Sequence[Iterable[Any]],
    *,
    max_rows: int = MAX_DIGEST_ROWS,
) -> Tuple[int, Optional[str]]:
    """Return `(row_count, sha256_hex_16 | None)` for a sequence of row tuples."""
    n = len(rows)
    if n > max_rows:
        return n, None
    encoded = sorted("\x1f".join(normalize_cell(c) for c in row) for row in rows)
    h = hashlib.sha256("\x1e".join(encoded).encode("utf-8")).hexdigest()[:16]
    return n, h


def check_cross_engine_parity(
    metrics_by_engine: Dict[str, Dict[str, Any]],
    *,
    mode: str = "row_and_value",
    query_name: str = "",
    partition_key: str = "",
) -> Dict[str, Any]:
    """Compare `row_count` (and `result_hash`) across engines and fail closed on mismatch.

    Returns a structured parity summary dict. Raises `RuntimeError` if two or more
    engines report conflicting row counts (or conflicting result hashes under
    `mode='row_and_value'`).
    """
    if mode == "off":
        return {"status": "OFF", "engines_checked": []}

    observed: Dict[str, Dict[str, Any]] = {}
    for eng, m in sorted(metrics_by_engine.items()):
        if not isinstance(m, dict):
            continue
        if m.get("row_count") is not None or m.get("result_hash") is not None:
            observed[eng] = {
                "row_count": m.get("row_count"),
                "result_hash": m.get("result_hash"),
            }

    if len(observed) < 2:
        return {
            "status": "SKIPPED",
            "engines_checked": sorted(observed.keys()),
        }

    row_counts = {
        eng: rec["row_count"]
        for eng, rec in observed.items()
        if rec["row_count"] is not None
    }
    if len(set(row_counts.values())) > 1:
        raise RuntimeError(
            f"PARITY MISMATCH (row_count) for query={query_name!r} partition={partition_key!r}: "
            f"{row_counts}"
        )

    hashes = {
        eng: rec["result_hash"]
        for eng, rec in observed.items()
        if rec["result_hash"] is not None
    }
    if mode == "row_and_value" and len(hashes) >= 2 and len(set(hashes.values())) > 1:
        raise RuntimeError(
            f"PARITY MISMATCH (result_hash) for query={query_name!r} partition={partition_key!r}: "
            f"{hashes} (row_counts={row_counts})"
        )

    return {
        "status": "PASSED",
        "mode": mode,
        "engines_checked": sorted(observed.keys()),
        "row_count": next(iter(row_counts.values())) if row_counts else None,
        "result_hash": next(iter(hashes.values())) if hashes else None,
    }
