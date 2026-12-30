import json
import os
from dagster import asset, AssetExecutionContext
from ..partitions import partitions_def, SCENARIO_CONFIG
from ..constants import DATA_DIR, RESULTS_DIR
from ..utils.cloud_bench import inspect_parquet_layout
from ..utils.common import load_context, get_data_dependencies, get_scoped_asset_name
from ..utils.paths import safe_join

from ..plugins.data_sources import (
    declarative_gen,
    local_file_loader,
    passthrough_parquet_loader,
    tpc_h,
)

# Explicit static allowlist of supported dataset source plugins (prevents
# arbitrary module execution via untrusted YAML dataset.source values).
_DATA_SOURCE_PLUGINS = {
    "sql_benchmarks.plugins.data_sources.declarative_gen": declarative_gen,
    "sql_benchmarks.plugins.data_sources.local_file_loader": local_file_loader,
    "sql_benchmarks.plugins.data_sources.passthrough_parquet_loader": passthrough_parquet_loader,
    "sql_benchmarks.plugins.data_sources.tpc_h": tpc_h,
}

# 1. LOAD CONTEXT
CTX = load_context()
EXP_ID = CTX['meta'].get("experiment_id", "unknown")

OUTPUT_DIR = os.path.join(DATA_DIR, "staging")

def validate_layout_assertions(layout: dict, assertions: dict, label: str = "table") -> None:
    """Enforce optional physical Parquet layout constraints before running benchmarks."""
    if not isinstance(assertions, dict) or not assertions:
        return
    checks = (
        ("min_rows", "num_rows", lambda v, bound: v >= bound),
        ("max_rows", "num_rows", lambda v, bound: v <= bound),
        ("min_row_groups", "num_row_groups", lambda v, bound: v >= bound),
        ("max_row_groups", "num_row_groups", lambda v, bound: v <= bound),
        ("max_footer_bytes", "footer_bytes", lambda v, bound: v <= bound),
    )
    for key, metric_key, pred in checks:
        if key in assertions and assertions[key] is not None:
            bound = int(assertions[key])
            actual = int(layout[metric_key])
            if not pred(actual, bound):
                raise ValueError(
                    f"PHYSICAL LAYOUT ASSERTION FAILED for {label}: "
                    f"{metric_key}={actual} violated {key}={bound}"
                )


def _record_parquet_layout_audit(
    target_path: str,
    table_name: str,
    partition_key: str,
    table_def: dict | None,
) -> None:
    """Inspect staged Parquet physical layout, enforce assertions, and persist JSON."""
    if not target_path.endswith(".parquet"):
        return
    try:
        layout = inspect_parquet_layout(target_path)
    except (FileNotFoundError, OSError):
        return
    layout["table"] = table_name
    layout["partition"] = partition_key
    assertions = (table_def or {}).get("layout_assertions") if isinstance(table_def, dict) else None
    if assertions:
        validate_layout_assertions(layout, assertions, label=f"{table_name}:{partition_key}")
    stats_dir = os.path.join(RESULTS_DIR, EXP_ID, "data_stats")
    os.makedirs(stats_dir, exist_ok=True)
    out_path = os.path.join(stats_dir, f"{table_name}_{partition_key}.layout.json")
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(layout, fh, indent=2, sort_keys=True)


def make_data_asset(table_name):

    raw_deps = get_data_dependencies(table_name, CTX['table_defs'])
    asset_deps = [get_scoped_asset_name(f"{d}_parquet", EXP_ID) for d in raw_deps]
    scoped_name = get_scoped_asset_name(f"{table_name}_parquet", EXP_ID)

    @asset(
        name=scoped_name,
        partitions_def=partitions_def,
        group_name="data_generation",
        deps=asset_deps,
        description=f"Generates {table_name}"
    )
    def _generator(context: AssetExecutionContext):
        partition_key = context.partition_key
        params = SCENARIO_CONFIG[partition_key]
        
        # Load Plugin from Config (strict allowlist)
        plugin_name = CTX['dataset_config']['source']
        module = _DATA_SOURCE_PLUGINS.get(plugin_name)
        if module is None:
            raise ValueError(
                f"Unknown dataset source plugin {plugin_name!r}. "
                f"Allowed: {sorted(_DATA_SOURCE_PLUGINS)}"
            )
        
        # 1. Construct the path
        file_name = f"{table_name}_{partition_key}.parquet"
        target_path = safe_join(OUTPUT_DIR, file_name)
        
        # 2. Ensure folder exists
        os.makedirs(os.path.dirname(target_path), exist_ok=True)

        # 3. Call Plugin
        result = module.generate(
            context=context, 
            params=params, 
            table_name=table_name, 
            target_path=target_path, 
            dataset_config=CTX['dataset_config']
        )
        # 4. Physical Parquet layout audit & optional fail-closed assertions
        table_def = (CTX.get("table_defs") or {}).get(table_name)
        _record_parquet_layout_audit(target_path, table_name, partition_key, table_def)
        return result
    return _generator

data_assets = [make_data_asset(t) for t in CTX['tables']]