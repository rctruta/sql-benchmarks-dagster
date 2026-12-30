import json
import datetime
import os
import glob
import time
from contextlib import nullcontext
import jinja2
from jinja2.sandbox import SandboxedEnvironment
import statistics
from dagster import (
    AssetExecutionContext,
    AssetKey,
    AssetOut,
    MaterializeResult,
    MetadataValue,
    Output,
    asset,
    multi_asset,
)
from ..partitions import partitions_def, SCENARIO_CONFIG
from ..constants import DATA_DIR, RESULTS_DIR
from ..utils.common import load_context, get_tables_used_in_sql, get_target_sql_dir, infer_metadata_from_sql, get_engine_asset_prefix, get_engine_sql_dialect, get_engine_benchmark_group, get_scoped_asset_name
from ..utils.interleaving import (
    build_round_schedule,
    compute_paired_stats,
    validate_interleave_config,
)
from ..utils.cloud_bench import drop_linux_page_caches
from ..utils.cloud_s3 import (
    CloudS3Config,
    RealS3ObjectStoreContext,
    resolve_storage_mode,
)
from ..utils.parity import check_cross_engine_parity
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

def _compute_p95(durations):
    """Return linear-interpolated 95th percentile for a non-empty duration sequence."""
    ordered = sorted(float(d) for d in durations)
    n = len(ordered)
    if n == 1:
        return ordered[0]
    pos = 0.95 * (n - 1)
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    frac = pos - lo
    return ordered[lo] + frac * (ordered[hi] - ordered[lo])


def _compute_iqr(durations):
    """Return interquartile range (Q3 - Q1) for a non-empty duration sequence."""
    ordered = sorted(float(d) for d in durations)
    if len(ordered) < 2:
        return 0.0
    q1, _q2, q3 = statistics.quantiles(ordered, n=4, method="inclusive")
    return q3 - q1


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
        "duration_seconds": statistics.median(durations),
        "duration_mean": statistics.mean(durations),
        "duration_p95": _compute_p95(durations),
        "duration_iqr": _compute_iqr(durations),
        # Raw per-replication measurements: the spread under identical
        # conditions is itself evidence (thermal drift, scheduler noise,
        # cold-cache approximation). Median alone hides it.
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

def _render_query_sql(raw_template, used_tables, pk, dims):
    render_ctx = {c: c for c in ALL_COLUMNS}
    render_ctx.update({f"{t}_table": f"{t}_{pk}" for t in used_tables})
    render_ctx.update(dims)
    tmpl_env = SandboxedEnvironment(
        loader=jinja2.DictLoader({"query.sql": raw_template}),
        autoescape=jinja2.select_autoescape(["html", "xml"]),
    )
    return tmpl_env.get_template("query.sql").render(render_ctx)


def _aggregate_rep_metrics(rep_metrics_list):
    if not rep_metrics_list:
        return None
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
    return extra_metrics


def _get_execution_runtime_options():
    exec_cfg = FULL_CONFIG.get("execution") or {}
    cache_mode = str(exec_cfg.get("cache_mode") or "cold_process").strip().lower()
    warmup_reps = int(exec_cfg.get("warmup_replications", 1 if cache_mode == "warm" else 0))
    parity_mode = str(exec_cfg.get("parity") or "row_and_value").strip().lower()
    capture_explain = bool(exec_cfg.get("capture_explain", False))
    return cache_mode, warmup_reps, parity_mode, capture_explain


def _enforce_cache_mode(cache_mode: str) -> None:
    """Enforce OS page-cache eviction when `cache_mode == 'cold_os'`; fail closed otherwise."""
    if cache_mode != "cold_os":
        return
    status = drop_linux_page_caches()
    if not status.get("dropped"):
        raise RuntimeError(
            f"cache_mode='cold_os' failed closed (platform={status.get('platform')}): "
            f"{status.get('reason')}"
        )


def _make_object_store_cm(object_store_cfg):
    mode = resolve_storage_mode(object_store_cfg)
    if mode == "local":
        return nullcontext(None)
    if mode == "s3":
        cfg = CloudS3Config.from_dict(object_store_cfg, allow_env_placeholder=True)
        return RealS3ObjectStoreContext(DATA_DIR, cfg)
    sim_cfg = {k: v for k, v in object_store_cfg.items() if k != "mode"}
    return SimulatedObjectStoreProxy(DATA_DIR, sim_cfg)


def _capture_explain_plan(
    db,
    experiment_id: str,
    engine: str,
    query_name: str,
    pk: str,
    sql: str,
    engine_params: dict,
):
    if not hasattr(db, "capture_explain"):
        return None
    plan_text = db.capture_explain(sql=sql, partition_key=pk, engine_params=engine_params)
    if not plan_text:
        return None
    rel_path = os.path.join("explain", f"{engine}__{query_name}__{pk}.txt")
    out_path = os.path.join(RESULTS_DIR, experiment_id, rel_path)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(plan_text)
    return rel_path.replace(os.sep, "/")


def _write_dnf_fragment(experiment_id, run_id, engine, asset_scoped_name, pk, params, extra_metrics=None):
    fragment_path = os.path.join(
        RESULTS_DIR,
        experiment_id,
        "fragments",
        f"{asset_scoped_name}__{pk}.json",
    )
    os.makedirs(os.path.dirname(fragment_path), exist_ok=True)
    metrics = {
        "duration_seconds": None,
        "durations_raw": [],
        "replication_factor": 0,
        "dnf": True,
    }
    if extra_metrics:
        metrics.update(extra_metrics)
    payload = {
        "meta": {
            "timestamp": datetime.datetime.now().isoformat(),
            "experiment_id": experiment_id,
            "dagster_run_id": run_id,
            "engine": engine,
            "asset": asset_scoped_name,
            "partition": pk,
        },
        "metrics": metrics,
        "parameters": params,
    }
    with open(fragment_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, default=str, indent=2)
    return fragment_path


def _build_asset_metadata(experiment_id, engine, sql, durations, static_meta, dims, extra_metrics):
    meta = {
        "duration": MetadataValue.float(statistics.median(durations)),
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
    if extra_metrics and extra_metrics.get("interleaved"):
        meta["interleaved"] = MetadataValue.bool(True)
    return meta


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

        # 3. Execution (Replicated, with optional local / simulated / real cloud S3 object store)
        # None return means the engine signalled a non-fatal failure (e.g. TypeDB
        # stack overflow on recursive queries).  We stop after the first None and
        # record the run as DNF rather than crashing the entire Dagster step.
        cache_mode, warmup_reps, _parity_mode, capture_explain = _get_execution_runtime_options()
        object_store_cfg = params.get("engine_params", {}).get("object_store")
        proxy_cm = _make_object_store_cm(object_store_cfg)

        durations = []
        rep_metrics_list = []
        dnf = False
        explain_rel = None
        experiment_id = EXPERIMENT_META.get("experiment_id", "unknown")
        has_metrics_hook = hasattr(db, "get_last_run_metrics")
        with proxy_cm as proxy:
            if hasattr(proxy, "sync_partition_files"):
                proxy.sync_partition_files(pk)
            env_cm = proxy.activate_env() if proxy is not None else nullcontext(None)
            with env_cm:
                if cache_mode == "warm" and warmup_reps > 0:
                    for _ in range(warmup_reps):
                        db.run_query(sql=sql, partition_key=pk, engine_params=engine_params)
                for _ in range(REPLICATION_FACTOR):
                    _enforce_cache_mode(cache_mode)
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
                if not dnf and capture_explain:
                    explain_rel = _capture_explain_plan(
                        db, experiment_id, engine, name, pk, sql, engine_params
                    )

        if dnf:
            context.log.warning(
                f"Engine '{engine}' returned None for partition '{pk}' — "
                f"recording as DNF (did-not-finish). "
                f"Likely cause: server crash / stack overflow / OOM during query evaluation."
            )
            _write_dnf_fragment(
                experiment_id=experiment_id,
                run_id=context.run.run_id,
                engine=engine,
                asset_scoped_name=asset_scoped_name,
                pk=pk,
                params=params,
            )
            return MaterializeResult(metadata={
                "dnf": MetadataValue.bool(True),
                "engine": MetadataValue.text(engine),
                "partition": MetadataValue.text(pk),
            })

        # 4. Write Fragment (The Isolated Call)
        extra_metrics = _aggregate_rep_metrics(rep_metrics_list) or {}
        extra_metrics["cache_mode"] = cache_mode
        if explain_rel:
            extra_metrics["explain_file"] = explain_rel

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

        meta = _build_asset_metadata(
            experiment_id=experiment_id,
            engine=engine,
            sql=sql,
            durations=durations,
            static_meta=static_meta,
            dims=dims,
            extra_metrics=extra_metrics,
        )
        return MaterializeResult(metadata=meta)

    return _benchmark


def make_interleaved_benchmark_asset(query_name, engine_specs, strategy="abba", seed=42):
    """Create a Dagster `@multi_asset` executing engines in counterbalanced rounds."""
    ordered_specs = sorted(engine_specs, key=lambda s: s["engine"])
    engine_names = [s["engine"] for s in ordered_specs]

    outs = {}
    deps = set()
    scoped_names = {}
    for spec in ordered_specs:
        eng = spec["engine"]
        prefix = get_engine_asset_prefix(eng)
        scoped = get_scoped_asset_name(f"{prefix}benchmark_{query_name}", EXP_ID)
        scoped_names[eng] = scoped
        outs[eng] = AssetOut(
            key=AssetKey(scoped),
            group_name=get_engine_benchmark_group(eng),
        )
        for tbl in spec["used_tables"]:
            deps.add(get_scoped_asset_name(f"{prefix}{tbl}_table", EXP_ID))

    op_name = get_scoped_asset_name(f"interleaved_benchmark_{query_name}", EXP_ID)
    tags = {
        "experiment_scope": "partitioned",
        "dagster/concurrency_key": "interleaved_exclusive",
    }

    @multi_asset(
        name=op_name,
        outs=outs,
        deps=sorted(deps),
        partitions_def=partitions_def,
        required_resource_keys=set(engine_names),
        op_tags=tags,
    )
    def _interleaved_benchmark(context: AssetExecutionContext):
        pk = context.partition_key
        params = SCENARIO_CONFIG.get(pk, {})
        dims = {k: v for k, v in params.items() if k != "engine_params"}
        cache_mode, warmup_reps, parity_mode, capture_explain = _get_execution_runtime_options()
        all_engine_params = params.get("engine_params", {})
        object_store_cfg = all_engine_params.get("object_store")
        proxy_cm = _make_object_store_cm(object_store_cfg)

        rendered_sql = {
            spec["engine"]: _render_query_sql(spec["raw_template"], spec["used_tables"], pk, dims)
            for spec in ordered_specs
        }
        static_meta_by_eng = {spec["engine"]: spec["static_meta"] for spec in ordered_specs}
        schedule = build_round_schedule(
            engine_names,
            REPLICATION_FACTOR,
            strategy=strategy,
            seed=seed,
        )

        durations_by_eng = {eng: [] for eng in engine_names}
        round_positions_by_eng = {eng: [] for eng in engine_names}
        rep_metrics_by_eng = {eng: [] for eng in engine_names}
        dnf_engines = set()
        explain_by_eng = {}
        experiment_id = EXPERIMENT_META.get("experiment_id", "unknown")

        with proxy_cm as proxy:
            if hasattr(proxy, "sync_partition_files"):
                proxy.sync_partition_files(pk)
            env_cm = proxy.activate_env() if proxy is not None else nullcontext(None)
            with env_cm:
                if cache_mode == "warm" and warmup_reps > 0:
                    for _ in range(warmup_reps):
                        for eng in engine_names:
                            db = getattr(context.resources, eng)
                            db.run_query(
                                sql=rendered_sql[eng],
                                partition_key=pk,
                                engine_params=all_engine_params.get(eng, {}),
                            )
                for round_order in schedule:
                    for pos_idx, eng in enumerate(round_order):
                        if eng in dnf_engines:
                            continue
                        _enforce_cache_mode(cache_mode)
                        db = getattr(context.resources, eng)
                        if proxy is not None:
                            proxy.reset_metrics()
                        duration = db.run_query(
                            sql=rendered_sql[eng],
                            partition_key=pk,
                            engine_params=all_engine_params.get(eng, {}),
                        )
                        if duration is None:
                            dnf_engines.add(eng)
                            continue
                        durations_by_eng[eng].append(duration)
                        round_positions_by_eng[eng].append(pos_idx)
                        rep_m = (
                            dict(db.get_last_run_metrics(pk) or {})
                            if hasattr(db, "get_last_run_metrics")
                            else {}
                        )
                        if proxy is not None:
                            rep_m.update(proxy.snapshot_metrics())
                        if rep_m:
                            rep_metrics_by_eng[eng].append(rep_m)
                if capture_explain:
                    for eng in engine_names:
                        if eng in dnf_engines or not durations_by_eng[eng]:
                            continue
                        db = getattr(context.resources, eng)
                        rel_p = _capture_explain_plan(
                            db,
                            experiment_id,
                            eng,
                            query_name,
                            pk,
                            rendered_sql[eng],
                            all_engine_params.get(eng, {}),
                        )
                        if rel_p:
                            explain_by_eng[eng] = rel_p

        agg_by_eng = {
            eng: (_aggregate_rep_metrics(rep_metrics_by_eng[eng]) or {})
            for eng in engine_names
            if eng not in dnf_engines and durations_by_eng[eng]
        }
        parity_summary = check_cross_engine_parity(
            agg_by_eng,
            mode=parity_mode,
            query_name=query_name,
            partition_key=pk,
        )

        completed_durations = {
            eng: durs for eng, durs in durations_by_eng.items() if eng not in dnf_engines and durs
        }
        paired_all = compute_paired_stats(completed_durations)

        for eng in engine_names:
            if eng in dnf_engines or not durations_by_eng[eng]:
                context.log.warning(
                    f"Interleaved engine '{eng}' returned None for partition '{pk}' — recording as DNF."
                )
                _write_dnf_fragment(
                    experiment_id=experiment_id,
                    run_id=context.run.run_id,
                    engine=eng,
                    asset_scoped_name=scoped_names[eng],
                    pk=pk,
                    params=params,
                    extra_metrics={
                        "interleaved": True,
                        "interleave_strategy": strategy,
                        "execution_schedule": schedule,
                        "cache_mode": cache_mode,
                    },
                )
                yield Output(
                    None,
                    output_name=eng,
                    metadata={
                        "dnf": MetadataValue.bool(True),
                        "engine": MetadataValue.text(eng),
                        "partition": MetadataValue.text(pk),
                        "interleaved": MetadataValue.bool(True),
                    },
                )
                continue

            extra_metrics = dict(agg_by_eng.get(eng) or {})
            extra_metrics["interleaved"] = True
            extra_metrics["interleave_strategy"] = strategy
            extra_metrics["round_positions"] = round_positions_by_eng[eng]
            extra_metrics["execution_schedule"] = schedule
            extra_metrics["cache_mode"] = cache_mode
            extra_metrics["parity"] = parity_summary
            if explain_by_eng.get(eng):
                extra_metrics["explain_file"] = explain_by_eng[eng]
            if paired_all.get(eng):
                extra_metrics["paired_vs"] = paired_all[eng]

            write_benchmark_fragment(
                experiment_id=experiment_id,
                run_id=context.run.run_id,
                engine=eng,
                asset_name=scoped_names[eng],
                pk=pk,
                durations=durations_by_eng[eng],
                params=dims,
                extra_metrics=extra_metrics,
            )

            meta = _build_asset_metadata(
                experiment_id=experiment_id,
                engine=eng,
                sql=rendered_sql[eng],
                durations=durations_by_eng[eng],
                static_meta=static_meta_by_eng[eng],
                dims=dims,
                extra_metrics=extra_metrics,
            )
            yield Output(None, output_name=eng, metadata=meta)

    return _interleaved_benchmark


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
    interleaved, strategy, seed = validate_interleave_config(FULL_CONFIG.get("execution"))
    
    target_dir = get_target_sql_dir(FULL_CONFIG)
    grouped_specs = {}

    for engine in ACTIVE_ENGINES:
        path = os.path.join(target_dir, get_engine_sql_dialect(engine))
        if not os.path.exists(path): continue

        # Query text is query text: SQL dialects use .sql, Malloy uses .malloy.
        query_files = glob.glob(os.path.join(path, "*.sql")) + \
            glob.glob(os.path.join(path, "*.malloy"))
        for f in sorted(query_files):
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

            if interleaved:
                grouped_specs.setdefault(base, []).append(
                    {
                        "engine": engine,
                        "used_tables": tables,
                        "raw_template": raw,
                        "static_meta": static_meta,
                        "extra_context": col_ctx,
                    }
                )
            else:
                asset_wrapper = make_benchmark_asset(base, engine, tables, raw, static_meta, extra_context=col_ctx)
                try:
                    asset_obj = asset_wrapper.to_asset_def()
                except AttributeError:
                    asset_obj = asset_wrapper
                assets.append(asset_obj)

    if interleaved:
        for query_name, specs in sorted(grouped_specs.items()):
            if len(specs) >= 2:
                asset_wrapper = make_interleaved_benchmark_asset(
                    query_name=query_name,
                    engine_specs=specs,
                    strategy=strategy,
                    seed=seed,
                )
            else:
                spec = specs[0]
                asset_wrapper = make_benchmark_asset(
                    query_name,
                    spec["engine"],
                    spec["used_tables"],
                    spec["raw_template"],
                    spec["static_meta"],
                    extra_context=spec["extra_context"],
                )
            try:
                asset_obj = asset_wrapper.to_asset_def()
            except AttributeError:
                asset_obj = asset_wrapper
            assets.append(asset_obj)
            
    return assets

benchmark_assets = get_benchmark_assets()
