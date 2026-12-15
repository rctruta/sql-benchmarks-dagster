from dagster import asset, AssetExecutionContext, MetadataValue, Output
from typing import List
import polars as pl
import json
import os

from ..constants import DATA_DIR, RESULTS_DIR
from ..utils.common import load_context, get_scoped_asset_name
from ..utils.paths import safe_join
from ..partitions import partitions_def

# Resolved inside assets to stay dynamic

CTX = load_context()
EXP_ID = CTX['meta'].get("experiment_id", "unknown")

quality_assets: List[object] = []

def make_quality_asset(table_name):
    """
    Creates a validation asset for a specific table.
    Reads the staging Parquet file and verifies stats.
    """
    scoped_name = get_scoped_asset_name(f"{table_name}_quality", EXP_ID)
    deps = [get_scoped_asset_name(f"{table_name}_parquet", EXP_ID)]

    @asset(
        name=scoped_name,
        group_name="data_generation",
        partitions_def=partitions_def,
        deps=deps,
        description=f"Validates {table_name} distribution."
    )
    def _validate(context: AssetExecutionContext):
        partition_key = context.partition_key
        
        # Resolve EXP_ID inside the function for dynamic behavior (essential for testing)
        ctx = load_context()
        current_exp_id = ctx['meta'].get("experiment_id", "unknown")
        
        # 2. LOAD DATA
        filename = f"{table_name}_{partition_key}.parquet"
        parquet_path = safe_join(DATA_DIR, "staging", filename)
        
        if not os.path.exists(parquet_path):
            raise FileNotFoundError(f"Staging file not found: {parquet_path}")

        # Fast O(1) PyArrow footer profiling for very wide schemas (>128 cols),
        # large wide-vector payloads (>100 MiB), FixedSizeList/FixedSizeBinary
        # columns, or Parquet LogicalTypes (e.g. Variant) that Polars cannot
        # efficiently profile row-by-row.
        import struct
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

        def _profile_via_pyarrow(fpath: str) -> tuple[int, dict]:
            pf = pq.ParquetFile(fpath)
            rc = pf.metadata.num_rows
            schema = pf.schema_arrow
            cols_summary: dict = {}
            # Cap per-column metadata entries at 64 in JSON to keep 4,096-col stats compact
            for field in list(schema)[:64]:
                cols_summary[field.name] = {
                    "dtype": str(field.type),
                    "metadata": {
                        k.decode("utf-8", errors="replace"): v.decode("utf-8", errors="replace")
                        for k, v in (field.metadata or {}).items()
                    },
                }
            return rc, {
                "rows": rc,
                "profile_backend": "pyarrow_footer_metadata",
                "num_columns": len(schema),
                "row_groups": pf.metadata.num_row_groups,
                "file_size_bytes": os.path.getsize(fpath),
                "parquet_footer_bytes": _parquet_footer_bytes(fpath),
                "columns": cols_summary,
            }

        use_pyarrow_fast = False
        try:
            pf_probe = pq.ParquetFile(parquet_path)
            if (
                len(pf_probe.schema_arrow) > 128
                or os.path.getsize(parquet_path) > 100 * 1024 * 1024
                or any(
                    pa.types.is_fixed_size_list(f.type) or pa.types.is_fixed_size_binary(f.type)
                    for f in pf_probe.schema_arrow
                )
            ):
                use_pyarrow_fast = True
        except Exception:
            use_pyarrow_fast = False

        if use_pyarrow_fast:
            row_count, stats = _profile_via_pyarrow(parquet_path)
        else:
            try:
                df = pl.read_parquet(parquet_path)
                row_count = df.height
                stats = {
                    "rows": row_count,
                    "num_columns": len(df.columns),
                    "file_size_bytes": os.path.getsize(parquet_path),
                    "parquet_footer_bytes": _parquet_footer_bytes(parquet_path),
                    "columns": {},
                }
                for col in df.columns:
                    null_count = df[col].null_count()
                    col_stats = {
                        "null_count": null_count,
                        "null_percent": null_count / row_count if row_count > 0 else 0,
                        "cardinality": df[col].n_unique(),
                        "dtype": str(df[col].dtype),
                    }
                    stats["columns"][col] = col_stats
            except pl.exceptions.ComputeError as exc:
                if "LogicalType" not in str(exc) and "variant" not in str(exc).lower():
                    raise
                row_count, stats = _profile_via_pyarrow(parquet_path)
            
        if row_count == 0:
             raise ValueError(f"Table {table_name} is empty!")

        # Datagen↔stats contract: fail loudly if the generated data drifts from
        # what the config DECLARED (wrong dtype, wrong null rate, missing column)
        # — profiling alone silently records drift instead of catching it.
        # Skipped when no table_def is available (e.g. unit tests that stub
        # load_context); a contract can only be checked against a declaration.
        from ..utils.datagen_contract import verify_stats_against_config
        table_def = ctx.get("table_defs", {}).get(table_name)
        if table_def:
            violations, skipped = verify_stats_against_config(table_def, stats)
            if violations:
                raise ValueError(
                    f"Datagen contract violated for '{table_name}_{partition_key}': "
                    + "; ".join(violations)
                )
            if skipped:
                context.log.info(
                    f"Datagen contract for '{table_name}_{partition_key}': "
                    f"{len(skipped)} check(s) skipped (unverifiable): {skipped}"
                )

        # Results are isolated by current_exp_id in RESULTS_DIR
        target_path = os.path.join(RESULTS_DIR, current_exp_id, "data_stats", f"{table_name}_{partition_key}.stats.json")
        stats_dir = os.path.dirname(target_path)
        os.makedirs(stats_dir, exist_ok=True)
        
        with open(target_path, "w") as f:
            json.dump(stats, f, indent=2)

        return Output(
            value=target_path,
            metadata={
                "stats": MetadataValue.json(stats),
                "profile_path": MetadataValue.path(target_path),
                "archive_location": MetadataValue.path(stats_dir)
            }
        )
    return _validate

# Generate for all tables
if CTX:
    for t in CTX.get('tables', []):
        quality_assets.append(make_quality_asset(t))
