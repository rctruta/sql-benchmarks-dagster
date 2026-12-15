import os
from dagster import asset, AssetExecutionContext
from ..partitions import partitions_def, SCENARIO_CONFIG
from ..constants import DATA_DIR
from ..utils.common import load_context, get_data_dependencies, get_scoped_asset_name
from ..utils.paths import safe_join

from ..plugins.data_sources import (
    declarative_gen,
    local_file_loader,
    passthrough_parquet_loader,
    tpc_h,
    wide_storage_gen,
)

# Explicit static allowlist of supported dataset source plugins (prevents
# arbitrary module execution via untrusted YAML dataset.source values).
_DATA_SOURCE_PLUGINS = {
    "sql_benchmarks.plugins.data_sources.declarative_gen": declarative_gen,
    "sql_benchmarks.plugins.data_sources.local_file_loader": local_file_loader,
    "sql_benchmarks.plugins.data_sources.passthrough_parquet_loader": passthrough_parquet_loader,
    "sql_benchmarks.plugins.data_sources.tpc_h": tpc_h,
    "sql_benchmarks.plugins.data_sources.wide_storage_gen": wide_storage_gen,
}

# 1. LOAD CONTEXT
CTX = load_context()
EXP_ID = CTX['meta'].get("experiment_id", "unknown")

OUTPUT_DIR = os.path.join(DATA_DIR, "staging")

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
        return module.generate(
            context=context, 
            params=params, 
            table_name=table_name, 
            target_path=target_path, 
            dataset_config=CTX['dataset_config']
        )
    return _generator

data_assets = [make_data_asset(t) for t in CTX['tables']]