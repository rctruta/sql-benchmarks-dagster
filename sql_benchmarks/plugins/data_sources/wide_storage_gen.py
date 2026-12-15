"""Deterministic PyArrow data generator for wide-schema and wide-vector storage boundaries.

Supports two experiment modes declared in `dataset.tables.<tbl>` or matrix params:
  - `wide_schema`: Generates N rows x `num_cols` typed columns (`id`, `group_key`,
    `filter_val`, `metric_0 .. metric_{K-1}`) at configurable `row_group_size`
    and `codec` to expose Parquet's monolithic Thrift footer cliff vs. Lance.
  - `wide_vector`: Generates N rows x `dim` L2-normalized float16 hypervectors
    encoded as either Parquet `FixedSizeList(float16, dim)` (`fsl`) or
    Parquet `FIXED_LEN_BYTE_ARRAY(dim * 2)` (`flba`), with configurable
    `page_layout` (`default` vs. Onehouse-style `tuned_50k`: 50 KiB pages,
    RG=4096, page index).
"""
from __future__ import annotations

import os
import struct
import time
from typing import Any, Dict

from dagster import MaterializeResult, MetadataValue
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq


def _parquet_footer_bytes(fpath: str) -> int:
    try:
        with open(fpath, "rb") as fh:
            fh.seek(-8, os.SEEK_END)
            tail = fh.read(8)
        if len(tail) == 8 and tail[4:] == b"PAR1":
            return int(struct.unpack("<I", tail[:4])[0])
    except OSError:
        return 0
    return 0


def _generate_wide_schema(
    params: Dict[str, Any],
    table_def: Dict[str, Any],
    target_path: str,
) -> Dict[str, Any]:
    n_rows = int(params.get("rows", table_def.get("rows", 50_000)))
    num_cols = int(params.get("num_cols", table_def.get("num_cols", 256)))
    row_group_size = int(params.get("row_group_size", table_def.get("row_group_size", 65_536)))
    codec = str(params.get("codec", table_def.get("codec", "zstd"))).lower()
    seed = int(params.get("seed", table_def.get("seed", 42)))

    if num_cols < 4:
        raise ValueError(f"wide_schema requires num_cols >= 4, got {num_cols}")

    rng = np.random.default_rng(seed)
    n_metrics = num_cols - 3

    cols: Dict[str, pa.Array] = {
        "id": pa.array(np.arange(n_rows, dtype=np.int64)),
        "group_key": pa.array(rng.integers(0, 64, size=n_rows, dtype=np.int32)),
        "filter_val": pa.array(rng.random(n_rows, dtype=np.float64)),
    }
    # Generate compact deterministic float32 feature columns in blocks to stay fast & memory-light
    base_vec = rng.standard_normal(n_rows, dtype=np.float32)
    for i in range(n_metrics):
        shift = np.float32((i % 37) * 0.125)
        scale = np.float32(1.0 + (i % 13) * 0.05)
        cols[f"metric_{i}"] = pa.array(base_vec * scale + shift, type=pa.float32())

    tbl = pa.table(cols)
    os.makedirs(os.path.dirname(target_path), exist_ok=True)
    t0 = time.perf_counter()
    pq.write_table(
        tbl,
        target_path,
        compression=None if codec == "none" else codec,
        row_group_size=row_group_size,
        write_page_index=True,
    )
    write_s = time.perf_counter() - t0
    pf = pq.ParquetFile(target_path)
    return {
        "mode": "wide_schema",
        "rows": n_rows,
        "num_columns": num_cols,
        "row_groups": pf.metadata.num_row_groups,
        "file_size_bytes": os.path.getsize(target_path),
        "parquet_footer_bytes": _parquet_footer_bytes(target_path),
        "parquet_write_seconds": round(write_s, 4),
    }


def _generate_wide_vector(
    params: Dict[str, Any],
    table_def: Dict[str, Any],
    target_path: str,
) -> Dict[str, Any]:
    n_rows = int(params.get("rows", table_def.get("rows", 50_000)))
    dim = int(params.get("dim", table_def.get("dim", 8192)))
    encoding = str(params.get("encoding", table_def.get("encoding", "flba"))).lower()
    page_layout = str(params.get("page_layout", table_def.get("page_layout", "tuned_50k"))).lower()
    codec = str(params.get("codec", table_def.get("codec", "zstd"))).lower()
    seed = int(params.get("seed", table_def.get("seed", 42)))

    if encoding not in ("fsl", "flba"):
        raise ValueError(f"Unsupported wide_vector encoding: {encoding!r} (expected 'fsl' or 'flba')")

    rng = np.random.default_rng(seed)
    hvs_f32 = rng.standard_normal((n_rows, dim), dtype=np.float32)
    norms = np.linalg.norm(hvs_f32, axis=1, keepdims=True)
    hvs_f16 = (hvs_f32 / np.maximum(norms, 1e-8)).astype(np.float16)

    countries = np.array(["France", "US", "Italy", "Spain", "Portugal", "Germany", "Argentina"])
    base_cols: Dict[str, pa.Array] = {
        "row_idx": pa.array(np.arange(n_rows, dtype=np.int64)),
        "country": pa.array(countries[rng.integers(0, len(countries), size=n_rows)]),
        "points": pa.array(rng.integers(80, 101, size=n_rows, dtype=np.int32)),
        "price": pa.array(rng.uniform(10.0, 250.0, size=n_rows).astype(np.float64)),
    }

    if encoding == "fsl":
        hv_col = pa.FixedSizeListArray.from_arrays(
            pa.array(hvs_f16.reshape(-1), type=pa.float16()),
            dim,
        )
    else:
        raw_bytes = hvs_f16.tobytes()
        hv_col = pa.FixedSizeBinaryArray.from_buffers(
            pa.binary(dim * 2),
            n_rows,
            [None, pa.py_buffer(raw_bytes)],
        )
    base_cols["hv"] = hv_col
    tbl = pa.table(base_cols)

    os.makedirs(os.path.dirname(target_path), exist_ok=True)
    write_kwargs: Dict[str, Any] = {
        "compression": None if codec == "none" else codec,
    }
    if page_layout == "tuned_50k":
        write_kwargs["row_group_size"] = 4096
        write_kwargs["data_page_size"] = 50 * 1024
        write_kwargs["write_page_index"] = True
    elif page_layout != "default":
        raise ValueError(f"Unsupported page_layout: {page_layout!r} (expected 'default' or 'tuned_50k')")

    t0 = time.perf_counter()
    pq.write_table(tbl, target_path, **write_kwargs)
    write_s = time.perf_counter() - t0
    pf = pq.ParquetFile(target_path)
    return {
        "mode": "wide_vector",
        "rows": n_rows,
        "dim": dim,
        "encoding": encoding,
        "page_layout": page_layout,
        "row_groups": pf.metadata.num_row_groups,
        "file_size_bytes": os.path.getsize(target_path),
        "parquet_footer_bytes": _parquet_footer_bytes(target_path),
        "parquet_write_seconds": round(write_s, 4),
    }


def generate(context, params, table_name, target_path, dataset_config):
    """Dagster data-source plugin entry point for wide-schema and wide-vector staging files."""
    table_def = (dataset_config.get("tables") or {}).get(table_name, {})
    mode = str(params.get("mode", table_def.get("mode", "wide_schema"))).lower()
    if mode == "wide_schema":
        info = _generate_wide_schema(params, table_def, target_path)
    elif mode == "wide_vector":
        info = _generate_wide_vector(params, table_def, target_path)
    else:
        raise ValueError(f"Unsupported wide_storage_gen mode: {mode!r}")

    context.log.info(
        f"Generated {mode} Parquet: {target_path} "
        f"(rows={info['rows']:,}, rgs={info['row_groups']}, "
        f"size={info['file_size_bytes']:,} B, footer={info['parquet_footer_bytes']:,} B, "
        f"write={info['parquet_write_seconds']}s)"
    )
    return MaterializeResult(
        metadata={
            "path": MetadataValue.path(target_path),
            "mode": info["mode"],
            "row_count": MetadataValue.int(int(info["rows"])),
            "row_groups": MetadataValue.int(int(info["row_groups"])),
            "file_size_bytes": MetadataValue.int(int(info["file_size_bytes"])),
            "parquet_footer_bytes": MetadataValue.int(int(info["parquet_footer_bytes"])),
            "parquet_write_seconds": MetadataValue.float(float(info["parquet_write_seconds"])),
        }
    )
