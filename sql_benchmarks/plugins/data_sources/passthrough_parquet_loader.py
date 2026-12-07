"""Byte-faithful passthrough loader for existing external Parquet files.

Unlike ``local_file_loader.py`` (which scans and re-sinks through Polars), this
plugin preserves the exact Parquet bytes, row-group layout, and Arrow extension
metadata (such as ``ARROW:extension:name = arrow.parquet.variant``) that Polars
cannot currently read or round-trip.
"""
from __future__ import annotations

import os
import shutil
from dagster import MaterializeResult, MetadataValue
import pyarrow.parquet as pq


def _resolve_source_path(source_template: str, params: dict) -> str:
    expanded = os.path.expanduser(os.path.expandvars(source_template))
    try:
        formatted = expanded.format(**params)
    except KeyError as exc:
        raise ValueError(
            f"Unresolved placeholder {exc} in dataset.paths template: {source_template!r}"
        ) from exc
    if "$" in formatted:
        raise ValueError(
            f"Unexpanded environment variable in dataset.paths: {formatted!r}. "
            "Export the variable before running the experiment."
        )
    return os.path.realpath(formatted)


def generate(context, params, table_name, target_path, dataset_config):
    """Stage an existing Parquet file into ``target_path`` without re-encoding."""
    paths = dataset_config.get("paths", {})
    source_template = paths.get(table_name)
    if not source_template:
        raise ValueError(
            f"CRITICAL: No path defined for table '{table_name}' in dataset.paths"
        )

    source_file = _resolve_source_path(source_template, params)

    # Read Parquet footer via PyArrow (O(1), supports Parquet Variant LogicalType).
    try:
        pf = pq.ParquetFile(source_file)
    except (FileNotFoundError, OSError) as exc:
        raise FileNotFoundError(
            f"CRITICAL: External Parquet file not found: {source_file}"
        ) from exc
    row_count = pf.metadata.num_rows
    num_row_groups = pf.metadata.num_row_groups
    file_size_bytes = os.path.getsize(source_file)
    if row_count <= 0:
        raise ValueError(f"CRITICAL: External Parquet file is empty: {source_file}")

    os.makedirs(os.path.dirname(target_path), exist_ok=True)
    if os.path.lexists(target_path):
        os.unlink(target_path)

    # Prefer zero-copy hardlink on same filesystem; fall back to symlink/copy.
    stage_mode = "hardlink"
    try:
        os.link(source_file, target_path)
    except OSError:
        try:
            os.symlink(source_file, target_path)
            stage_mode = "symlink"
        except OSError:
            shutil.copy2(source_file, target_path)
            stage_mode = "copy"

    context.log.info(
        f"Staged external Parquet ({stage_mode}): {source_file} -> {target_path} "
        f"({row_count:,} rows, {num_row_groups} row groups, {file_size_bytes:,} bytes)"
    )

    return MaterializeResult(
        metadata={
            "path": MetadataValue.path(target_path),
            "source_file": MetadataValue.path(source_file),
            "row_count": MetadataValue.int(row_count),
            "row_groups": MetadataValue.int(num_row_groups),
            "file_size_bytes": MetadataValue.int(file_size_bytes),
            "loader_backend": f"pyarrow_passthrough_{stage_mode}",
        }
    )
