import json
import datetime
import os
import glob
import time
from contextlib import nullcontext
import jinja2
from jinja2.sandbox import SandboxedEnvironment
import statistics
from dagster import asset, AssetExecutionContext, MaterializeResult, MetadataValue
from ..partitions import partitions_def, SCENARIO_CONFIG
from ..constants import DATA_DIR, RESULTS_DIR
from ..utils.common import load_context, get_tables_used_in_sql, get_target_sql_dir, infer_metadata_from_sql, get_engine_asset_prefix, get_engine_sql_dialect, get_engine_benchmark_group, get_scoped_asset_name
from ..utils.simulated_object_store import SimulatedObjectStoreProxy

CTX = load_context()
ACTIVE_ENGINES = CTX['engines']
EXPERIMENT_META = CTX['meta']
EXP_ID = EXPERIMENT_META.get("experiment_id", "unknown")
VALID_TABLES = set(CTX['tables'])
FULL_CONFIG = CTX['full_config']
REPLICATION_FACTOR = FULL_CONFIG.get("execution", {}).get("replication", 1)

# Every dataset column name, bound to itself, so SQL templates can reference
# columns as {{ col }} uniformly — not just {{ tbl_table }}. A column that is
# *parameterized* (a matrix dimension) still wins, because `dims` updates the
# render context last. This is what makes {{ join_key_a }} resolve.
ALL_COLUMNS = {
    col["name"]
    for tdef in CTX['table_defs'].values() if isinstance(tdef, dict)
    for col in tdef.get("columns", []) if isinstance(col, dict) and "name" in col
}

def _smart_cast(val):
    if isinstance(val, (int, float, bool)): return val
    return str(val)

def write_benchmark_fragment(
    experiment_id,
    run_id,
    engine,
    asset_name,
    pk,
    durations,
    params,
    extra_metrics=None,
):
    """
    Writes the atomic result fragment to disk. 
    Isolates the 'Scientific Proof' logic from the Dagster asset.
    """
    # Results are isolated by experiment_id in RESULTS_DIR
    fragment_path = os.path.join(
        RESULTS_DIR, 
        experiment_id,
        "fragments",
        f"{asset_name}__{pk}.json"
    )
    
    os.makedirs(os.path.dirname(fragment_path), exist_ok=True)

    metrics = {
        "duration_seconds": statistics.mean(durations),
        # Raw per-replication measurements: the spread under identical
        # conditions is itself evidence (thermal drift, scheduler noise,
        # cold-cache approximation). Mean alone hides it.
        "durations_raw": durations,
        "replication_factor": REPLICATION_FACTOR,
    }
    if extra_metrics:
        metrics.update(extra_metrics)

    payload = {
        "meta": {
            "timestamp": datetime.datetime.now().isoformat(),
            "experiment_id": experiment_id,
            "dagster_run_id": run_id,
            "engine": engine,
            "asset": asset_name,
            "partition": pk
        },
        "metrics": metrics,
        "parameters": params # The "Jagged" Context
    }
    
    with open(fragment_path, "w") as f:
        json.dump(payload, f, default=str, indent=2)
        
    return fragment_path

def make_benchmark_asset(name, engine, used_tables, raw_template, static_meta, extra_context=None):
    prefix = get_engine_asset_prefix(engine)
    deps = [get_scoped_asset_name(f"{prefix}{t}_table", EXP_ID) for t in used_tables]
    asset_base_name = f"{prefix}benchmark_{name}"
    asset_scoped_name = get_scoped_asset_name(asset_base_name, EXP_ID)
    tags = {}

    # Single-Lane Limit for engines with exclusive infrastructure or full-CPU
    # multi-threaded execution (datafusion, dfv, and lance use all cores per run),
    # or whenever the loopback simulated object store is active for this experiment.
    exec_cfg = FULL_CONFIG.get("execution") or {}
    uses_object_store = bool(
        (exec_cfg.get("engine_params") or {}).get("object_store")
        or any(str(k).startswith("object_store.") for k in (exec_cfg.get("matrix") or {}))
    )
    if uses_object_store:
        tags["dagster/concurrency_key"] = "object_store_exclusive"
    elif engine in ("postgres", "quack", "quack_pushdown", "quack_adbc", "quack_arrow", "postgres_transport", "datafusion", "dfv", "lance"):
        # postgres_transport shares the one Postgres container (restarted for
        # cold cache), so it must run single-lane like the other exclusive engines.
        tags["dagster/concurrency_key"] = f"{engine}_exclusive"
    tags["experiment_scope"] = "partitioned"

    @asset(
        name=asset_scoped_name,
        partitions_def=partitions_def,
        deps=deps,
        group_name=get_engine_benchmark_group(engine),
        required_resource_keys={engine},
        op_tags=tags
    )
    def _benchmark(context: AssetExecutionContext):
        db = getattr(context.resources, engine)
        pk = context.partition_key
        params = SCENARIO_CONFIG.get(pk, {})
        # Each engine receives ONLY its own namespace of engine_params
        # (assembled by config_loader from execution.engine_params + namespaced
        # matrix dimensions like 'postgres.work_mem').
        engine_params = params.get("engine_params", {}).get(engine, {})
        dims = {k: v for k, v in params.items() if k != "engine_params"}

        # SQL render — precedence: matrix dims > table names > column names.
        # columns bind to themselves; {{ tbl_table }} → physical partition table;
        # a parameterized column/table (a matrix dim) overrides. engine_params
        # stays out of the SQL (applied as session settings, not text).
        render_ctx = {c: c for c in ALL_COLUMNS}
        render_ctx.update({f"{t}_table": f"{t}_{pk}" for t in used_tables})
        render_ctx.update(dims)
        tmpl_env = SandboxedEnvironment(
            loader=jinja2.DictLoader({"query.sql": raw_template}),
            autoescape=jinja2.select_autoescape(["html", "xml"]),
        )
        sql = tmpl_env.get_template("query.sql").render(render_ctx)

        # 3. Execution (Replicated, with optional loopback simulated object store)
        # None return means the engine signalled a non-fatal failure (e.g. TypeDB
        # stack overflow on recursive queries).  We stop after the first None and
        # record the run as DNF rather than crashing the entire Dagster step.
        object_store_cfg = params.get("engine_params", {}).get("object_store")
        proxy_cm = (
            SimulatedObjectStoreProxy(DATA_DIR, object_store_cfg)
            if isinstance(object_store_cfg, dict) and object_store_cfg
            else nullcontext(None)
        )

        durations = []
        rep_metrics_list = []
        dnf = False
        has_metrics_hook = hasattr(db, "get_last_run_metrics")
        with proxy_cm as proxy:
            env_cm = proxy.activate_env() if proxy is not None else nullcontext(None)
            with env_cm:
                for _ in range(REPLICATION_FACTOR):
                    if proxy is not None:
                        proxy.reset_metrics()
                    duration = db.run_query(sql=sql, partition_key=pk, engine_params=engine_params)
                    if duration is None:
                        dnf = True
                        break
                    durations.append(duration)
                    rep_m = dict(db.get_last_run_metrics(pk) or {}) if has_metrics_hook else {}
                    if proxy is not None:
                        rep_m.update(proxy.snapshot_metrics())
                    if rep_m:
                        rep_metrics_list.append(rep_m)

        if dnf:
            context.log.warning(
                f"Engine '{engine}' returned None for partition '{pk}' — "
                f"recording as DNF (did-not-finish). "
                f"Likely cause: server crash / stack overflow / OOM during query evaluation."
            )
            # Write a sentinel fragment directly (bypass write_benchmark_fragment
            # which requires at least one duration measurement)
            experiment_id = EXPERIMENT_META.get("experiment_id", "unknown")
            fragment_path = os.path.join(
                RESULTS_DIR, experiment_id, "fragments",
                f"{asset_scoped_name}__{pk}.json"
            )
            os.makedirs(os.path.dirname(fragment_path), exist_ok=True)
            import json as _json, datetime as _dt
            _json.dump({
                "meta": {
                    "timestamp": _dt.datetime.now().isoformat(),
                    "experiment_id": experiment_id,
                    "dagster_run_id": context.run.run_id,
                    "engine": engine,
                    "asset": asset_scoped_name,
                    "partition": pk,
                },
                "metrics": {"duration_seconds": None, "durations_raw": [], "replication_factor": 0, "dnf": True},
                # dnf lives in metrics; duplicating it into parameters leaked a
                # redundant lowercase 'dnf' column into the flattened CSV.
                "parameters": params,
            }, open(fragment_path, "w"), default=str, indent=2)
            return MaterializeResult(metadata={
                "dnf": MetadataValue.bool(True),
                "engine": MetadataValue.text(engine),
                "partition": MetadataValue.text(pk),
            })

        # 4. Write Fragment (The Isolated Call)
        experiment_id = EXPERIMENT_META.get("experiment_id", "unknown")
        extra_metrics = None
        if rep_metrics_list:
            extra_metrics = dict(rep_metrics_list[-1])
            rss_vals = [int(m["peak_rss_bytes"]) for m in rep_metrics_list if m.get("peak_rss_bytes") is not None]
            if rss_vals:
                extra_metrics["peak_rss_raw"] = rss_vals
                extra_metrics["peak_rss_bytes"] = int(statistics.median(rss_vals))
            init_vals = [float(m["init_seconds"]) for m in rep_metrics_list if m.get("init_seconds") is not None]
            if init_vals:
                extra_metrics["init_seconds_raw"] = init_vals
                extra_metrics["init_seconds"] = float(statistics.median(init_vals))
            req_vals = [int(m["http_requests"]) for m in rep_metrics_list if m.get("http_requests") is not None]
            if req_vals:
                extra_metrics["http_requests_raw"] = req_vals
                extra_metrics["http_requests"] = int(statistics.median(req_vals))
            for int_key in (
                "http_head_requests",
                "http_range_requests",
                "http_full_get_requests",
                "http_list_requests",
            ):
                vals = [int(m[int_key]) for m in rep_metrics_list if m.get(int_key) is not None]
                if vals:
                    extra_metrics[int_key] = int(statistics.median(vals))
            byte_vals = [
                int(m["http_bytes_transferred"])
                for m in rep_metrics_list
                if m.get("http_bytes_transferred") is not None
            ]
            if byte_vals:
                extra_metrics["http_bytes_transferred_raw"] = byte_vals
                extra_metrics["http_bytes_transferred"] = int(statistics.median(byte_vals))
            sim_vals = [
                float(m["simulated_network_seconds"])
                for m in rep_metrics_list
                if m.get("simulated_network_seconds") is not None
            ]
            if sim_vals:
                extra_metrics["simulated_network_seconds_raw"] = sim_vals
                extra_metrics["simulated_network_seconds"] = round(float(statistics.median(sim_vals)), 6)

        write_benchmark_fragment(
            experiment_id=experiment_id,
            run_id=context.run.run_id,
            engine=engine,
            asset_name=asset_scoped_name,
            pk=pk,
            durations=durations,
            params=dims,
            extra_metrics=extra_metrics,
        )

        meta = {
            "duration": MetadataValue.float(statistics.mean(durations)),
            "sql": MetadataValue.md(f"```sql\n{sql}\n```"),
            "experiment_id": experiment_id,
            "config_engine": engine,
            **{k: _smart_cast(v) for k, v in static_meta.items()},
            **{f"dim_{k}": _smart_cast(v) for k, v in dims.items()},
        }
        if extra_metrics and "output_bytes" in extra_metrics:
            meta["output_bytes"] = MetadataValue.int(int(extra_metrics["output_bytes"]))
        if extra_metrics and "peak_rss_bytes" in extra_metrics:
            meta["peak_rss_mb"] = MetadataValue.float(round(int(extra_metrics["peak_rss_bytes"]) / (1024 * 1024), 2))
        if extra_metrics and "http_requests" in extra_metrics:
            meta["http_requests"] = MetadataValue.int(int(extra_metrics["http_requests"]))
        if extra_metrics and "http_bytes_transferred" in extra_metrics:
            meta["http_bytes_transferred"] = MetadataValue.int(int(extra_metrics["http_bytes_transferred"]))
        return MaterializeResult(metadata=meta)

    return _benchmark

def get_benchmark_assets():
    assets = []
    
    if not CTX: 
        return [] 

    ACTIVE_ENGINES = CTX.get('engines')
    if not ACTIVE_ENGINES:
        return []
        
    FULL_CONFIG = CTX.get('full_config', {})
    dataset_cfg = CTX.get('dataset_config', {})
    VALID_TABLES = CTX.get('tables', set())
    
    target_dir = get_target_sql_dir(FULL_CONFIG)

    for engine in ACTIVE_ENGINES:
        path = os.path.join(target_dir, get_engine_sql_dialect(engine))
        if not os.path.exists(path): continue

        # Query text is query text: SQL dialects use .sql, Malloy uses .malloy.
        query_files = glob.glob(os.path.join(path, "*.sql")) + \
            glob.glob(os.path.join(path, "*.malloy"))
        for f in query_files:
            if os.path.getsize(f) == 0:
                print(f"[WARN] Skipping empty benchmark file: {f}")
                continue

            base = os.path.splitext(os.path.basename(f))[0]
            tables, raw = get_tables_used_in_sql(f, VALID_TABLES)
            static_meta = infer_metadata_from_sql(raw, dataset_cfg)

            # Context Injection: Enable {{ column_name }} in SQL
            col_ctx = {}
            if dataset_cfg and 'tables' in dataset_cfg:
                for t in tables:
                     t_def = dataset_cfg['tables'].get(t, {})
                     for c in t_def.get('columns', []):
                         col_ctx[c['name']] = c['name']

            asset_wrapper = make_benchmark_asset(base, engine, tables, raw, static_meta, extra_context=col_ctx)
            
            try:
                asset_obj = asset_wrapper.to_asset_def()
            except AttributeError:
                asset_obj = asset_wrapper
                
            assets.append(asset_obj)
            
    return assets

benchmark_assets = get_benchmark_assets()
