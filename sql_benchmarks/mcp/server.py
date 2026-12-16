"""
SQL Benchmarks MCP Server.

Exposes the benchmark API as tools for AI agents (Claude, etc.) via the
Model Context Protocol. Requires the REST API to be running.

Usage:
    sqlbench-mcp                      # stdio (default) — client spawns this
    sqlbench-mcp --transport http     # Streamable HTTP on :8765

TRANSPORTS
    stdio            The client launches this as a subprocess and talks over
                     stdin/stdout. Local only, no network surface, no auth to
                     get wrong. Correct default for a single user on one
                     machine, and what `.mcp.json` uses.

    streamable-http  Each message is an HTTP POST to one endpoint; replies are
                     JSON or a request-scoped SSE stream. Needed for remote or
                     hosted use, or several clients at once. Note this exposes
                     a network port with NO authentication — do not bind it to
                     a public interface as-is.

    (SSE is no longer a separate transport in the current spec; it is a
    response mode inside Streamable HTTP.)

ARCHITECTURE NOTE
    Every tool here proxies the REST API at $SB_API_BASE. That means TWO
    processes must run: the API, and this server. The API is the source of
    truth for results; this is a thin agent-facing façade over it.

Environment variables:
    SB_API_BASE     Base URL of a RUNNING REST API. Optional. When unset, the
                    read tools mount the API in-process and no server is
                    needed. Set it only when the API runs elsewhere, or to
                    submit experiments (see below).
    SB_MCP_PORT     Port for --transport http (default: 8765)
"""
import asyncio
import os
import re

import httpx
from fastmcp import FastMCP
from fastmcp.utilities.types import Image

_EXP_ID_RE = re.compile(r"^[0-9a-f]{8}$")
_TEMPLATE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")

# Optional and deliberately NOT defaulted to localhost:8000. Nine of the ten
# tools below are backed by ResultReader / CatalogReader, which are pure
# filesystem readers over RESULTS_DIR, CONFIG_ARCHIVE_DIR and SQL_DIR. Sending
# those over HTTP to the same machine was overhead inherited from the API, and
# it meant a freshly installed server could not answer anything until the user
# also started a second process. Now the app is mounted in-process by default.
API_BASE = os.getenv("SB_API_BASE")

mcp = FastMCP(
    "sql-benchmarks",
    instructions=(
        "SQL Benchmarks Lab: ground-truth database performance data. "
        "Use these tools to answer questions like 'which engine is fastest for aggregations on 10M rows?' "
        "without running any queries yourself. Results are pre-computed with cold-cache isolation."
    ),
)

_ASGI_CLIENT = None


def _asgi_client() -> httpx.AsyncClient:
    """In-process ASGI HTTP client backed by the FastAPI app (no socket or port)."""
    global _ASGI_CLIENT
    if _ASGI_CLIENT is None:
        from sql_benchmarks.api.app import create_app
        _ASGI_CLIENT = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app()),
            base_url="http://sqlbench.local",
            timeout=30,
        )
    return _ASGI_CLIENT


def _decode_json_response(resp: httpx.Response) -> dict:
    """Decode a JSON response safely without crashing on non-JSON HTTP error pages."""
    try:
        return resp.json()
    except ValueError:
        return {
            "error": f"Lab API returned non-JSON response (HTTP {resp.status_code}).",
            "status_code": resp.status_code,
        }


def _validate_experiment_id(experiment_id: str) -> dict | None:
    if not isinstance(experiment_id, str) or not _EXP_ID_RE.fullmatch(experiment_id):
        return {
            "error": (
                f"Invalid experiment_id: {experiment_id!r}. "
                "Expected an 8-character lowercase hex ID."
            )
        }
    return None


def _validate_template_name(name: str) -> dict | None:
    if (
        not isinstance(name, str)
        or not _TEMPLATE_NAME_RE.fullmatch(name)
        or ".." in name
    ):
        return {"error": f"Invalid template name: {name!r}."}
    return None


async def _get(path: str, params: dict | None = None) -> dict:
    if API_BASE:
        async with httpx.AsyncClient(base_url=API_BASE, timeout=30) as client:
            resp = await client.get(path, params=params or {})
            return _decode_json_response(resp)
    client = _asgi_client()
    resp = await client.get(path, params=params or {})
    return _decode_json_response(resp)


@mcp.tool()
async def list_engines() -> dict:
    """
    List all available database engines (duckdb, duckdb_1_5, duckdb_2_0, dfv,
    postgres, quack, actian, typedb, etc.) and the benchmark test suites each
    engine has SQL for.
    """
    return await _get("/v1/catalog/engines")


@mcp.tool()
async def list_suites(category: str, include_sql: bool = False) -> dict:
    """
    List benchmark test suites for a specific category.
    Suites include: analytical_wall, group_by, joins, null_logic, null_sentinel,
    recursion, selectivity, tpch, acid_test, variant_write, variant_read.

    Args:
        category: Required filter by category (e.g. "scaling", "columnar"). Use list_categories to find valid options.
        include_sql: If true, include the raw SQL per engine (can be large).
    """
    params = {"category": category}
    if include_sql:
        params["include_sql"] = "true"
    return await _get("/v1/catalog/suites", params)


@mcp.tool()
async def list_results(suite: str | None = None, engine: str | None = None) -> dict:
    """
    List completed benchmark experiments.

    Args:
        suite: Optional filter by test suite name (e.g. "analytical_wall").
        engine: Optional filter by engine name (e.g. "duckdb").
    """
    params = {k: v for k, v in {"suite": suite, "engine": engine}.items() if v}
    return await _get("/v1/results", params)


@mcp.tool()
async def analyze_experiment(
    experiment_id: str,
    intent: str,
    partition: str | None = None,
) -> dict:
    """
    Analyze a completed experiment. Choose the right intent for your question.
    To compare two experiments side-by-side (e.g. fsync=false vs true), use
    ``compare_experiments(baseline_id, candidate_id)``.
    
    Intents:
    - "summary": Compact digest (tier, engine_params, means + output_bytes, scaling, narrative). Start here.
    - "means": Mean duration, replication_count, and output_bytes (when recorded) per partition/engine.
    - "scaling": Pairwise scaling factors across ordinal partitions (omitted for categorical matrices).
    - "stability": Std dev, min, max, CV across raw replications for reliability questions.
    - "compare": Ranked cross-engine comparison. (Can filter by `partition`).
    - "compare_by_partition": Ranked comparison broken down per partition.
    - "raw": The full raw JSON payload (use ONLY if projections aren't enough).
    
    Args:
        experiment_id: 8-character experiment ID.
        intent: The type of analysis to perform.
        partition: Optional partition key. Only used if intent is "compare".
    """
    if err := _validate_experiment_id(experiment_id):
        return err
    if intent == "summary":
        return await _get(f"/v1/results/{experiment_id}/projections/summary")
    elif intent == "means":
        return await _get(f"/v1/results/{experiment_id}/projections/means")
    elif intent == "scaling":
        return await _get(f"/v1/results/{experiment_id}/projections/scaling")
    elif intent == "stability":
        return await _get(f"/v1/results/{experiment_id}/projections/stability")
    elif intent == "compare":
        params = {"partition": partition} if partition else {}
        return await _get(f"/v1/results/{experiment_id}/compare", params)
    elif intent == "compare_by_partition":
        return await _get(f"/v1/results/{experiment_id}/compare/by-partition")
    elif intent == "raw":
        return await _get(f"/v1/results/{experiment_id}")
    else:
        return {"error": f"Unknown intent: {intent}"}


@mcp.tool()
async def recommend_engine(suite: str | None = None, scale: str | None = None) -> dict:
    """
    Get an engine recommendation based on pre-computed benchmark data.
    Returns the fastest engine for the given workload with confidence level and reasoning.

    Args:
        suite: Test suite name representing the workload type
               (e.g. "analytical_wall", "joins", "selectivity").
        scale: Partition key substring to filter by data scale
               (e.g. "large", "medium", "1000000").
    """
    params = {k: v for k, v in {"suite": suite, "scale": scale}.items() if v}
    return await _get(f"/v1/recommend", params)


@mcp.tool()
async def check_host_quietness(
    max_cpu_percent: float | None = None,
    max_load_per_core: float | None = None,
    min_available_ram_gb: float | None = None,
) -> dict:
    """
    Sample host CPU utilization, 1/5/15-min load averages, and free RAM against
    quietness thresholds BEFORE submitting a ``tier: verified`` benchmark.

    Returns ``status`` (``"quiet"`` | ``"busy"``), ``quiet`` bool, measured
    readings, breached ``reasons``, and actionable ``remediation`` steps.
    Works with zero running API server (in-process ASGI).

    Args:
        max_cpu_percent: Optional max CPU%% threshold override (default 25.0).
        max_load_per_core: Optional max 1-min load per logical core (default 0.75).
        min_available_ram_gb: Optional min free RAM in GB (default 2.0).
    """
    params: dict[str, str] = {}
    if max_cpu_percent is not None:
        params["max_cpu_percent"] = str(max_cpu_percent)
    if max_load_per_core is not None:
        params["max_load_per_core"] = str(max_load_per_core)
    if min_available_ram_gb is not None:
        params["min_available_ram_gb"] = str(min_available_ram_gb)
    return await _get("/v1/host/quietness", params or None)


@mcp.tool()
async def submit_experiment(config_yaml: str, allow_busy_host: bool = False) -> dict:
    """
    Submit a new benchmark experiment. The experiment will run asynchronously.
    Use get_experiment_status() to poll for completion, then analyze_experiment()
    to retrieve data.

    If this exact experiment has been run before (same config + SQL + code),
    it returns status "duplicate" and you can immediately read its results.

    HOST QUIETNESS GATE: ``tier: verified`` submissions are rejected (HTTP 503
    with ``error="host_busy"`` + remediation) when the host exceeds quiet
    thresholds. Call ``check_host_quietness()`` first, or pass
    ``allow_busy_host=True`` to proceed with an explicit override recorded in
    capsule metadata.

    CRITICAL: For dataset.tables.*.rows, you MUST use a string alias that maps 
    to definitions.rows, NOT a literal integer. Literal integers will be rejected.

    Args:
        config_yaml: YAML string defining the experiment (dataset, engines, matrix).
        allow_busy_host: If True, bypass the verified-tier busy-host block and
            disclose ``override_used=true`` in capsule metadata.
    """
    # The ONLY tool that genuinely requires a running server, and the reason
    # is not stylistic. Submitting hands the work to ExperimentCoordinator via
    # FastAPI BackgroundTasks, which needs a process that outlives the request.
    # Mounted in-process, the background task would run inside THIS request --
    # blocking until the whole experiment finished, long past any MCP client
    # timeout, and dying with the MCP server if it stopped. Refusing is
    # honest; pretending to submit and losing the run is not.
    if not API_BASE:
        return {
            "error": "submit_experiment requires a running REST API.",
            "why": (
                "Submitting starts a long-lived background job. The read tools "
                "mount the API in-process, but a background task there would "
                "block this request for the entire run and be lost if this "
                "server stopped."
            ),
            "fix": (
                "Start the API (uvicorn sql_benchmarks.api.app:create_app "
                "--factory --port 8000), then set SB_API_BASE=http://localhost:8000 "
                "and restart this MCP server."
            ),
        }
    async with httpx.AsyncClient(base_url=API_BASE, timeout=30) as c:
        resp = await c.post(
            "/v1/experiments",
            json={"config_yaml": config_yaml, "allow_busy_host": bool(allow_busy_host)},
        )
        return _decode_json_response(resp)


@mcp.tool()
async def get_experiment_status(experiment_id: str) -> dict:
    """
    Check the status of a submitted experiment.
    Status values: "queued", "running", "complete", "not_found".

    Args:
        experiment_id: 8-character experiment ID returned by submit_experiment().
    """
    if err := _validate_experiment_id(experiment_id):
        return err
    return await _get(f"/v1/experiments/{experiment_id}/status")


@mcp.tool()
async def list_categories() -> dict:
    """
    List the category taxonomy to narrow down test suites.
    Small payload — call this FIRST to narrow the suite search.
    """
    return await _get("/v1/catalog/categories")


@mcp.tool()
async def list_templates() -> dict:
    """
    List curated experiment templates. Each is a valid, human-authored
    config you can get_template(name) and adapt.
    """
    return await _get("/v1/catalog/templates")


@mcp.tool()
async def get_template(name: str) -> dict:
    """
    Return the raw YAML content of a template by name.
    
    Args:
        name: Name of the template from list_templates().
    """
    if err := _validate_template_name(name):
        return err
    return await _get(f"/v1/catalog/templates/{name}")


@mcp.tool()
async def list_published_capsules(
    category: str | None = None,
    suite: str | None = None,
    engine: str | None = None,
    tier: str | None = None,
    tracked_only: bool = False,
) -> dict:
    """
    List sealed benchmark capsules, sorted newest first.

    Returns ``experiment_id``, ``suite``, ``tier``, ``engines``, ``engine_params``,
    ``replication``, ``partitions``, ``categories``, ``created_at`` (UTC ISO-8601),
    ``tracked_in_git``, and ``description`` per capsule.

    Args:
        category: Optional taxonomy category (e.g. "columnar", "cross-engine").
        suite: Optional test suite filter (e.g. "variant_write", "analytical_wall").
        engine: Optional engine filter (e.g. "dfv", "duckdb").
        tier: Optional tier filter (e.g. "verified", "exploratory").
        tracked_only: If True, exclude local-only sealed runs and return only git-tracked capsules.
    """
    params: dict[str, str] = {}
    if category:
        params["category"] = category
    if suite:
        params["suite"] = suite
    if engine:
        params["engine"] = engine
    if tier:
        params["tier"] = tier
    if tracked_only:
        params["tracked_only"] = "true"
    return await _get("/v1/catalog/published", params or None)


@mcp.tool()
async def compare_experiments(baseline_id: str, candidate_id: str) -> dict:
    """
    Compare overlapping (partition, engine) cells across two experiments
    (e.g. fsync=false vs fsync=true, or two release builds).

    Returns latency deltas, percent change, speedup, output_bytes deltas (when
    recorded), and each experiment's ``engine_params`` and ``tier``.

    Args:
        baseline_id: 8-character lowercase hex ID of the baseline experiment.
        candidate_id: 8-character lowercase hex ID of the candidate experiment.
    """
    if err := _validate_experiment_id(baseline_id):
        return err
    if err := _validate_experiment_id(candidate_id):
        return err
    return await _get(
        "/v1/results/compare-experiments",
        {"baseline": baseline_id, "candidate": candidate_id},
    )


@mcp.tool()
async def verify_capsule(experiment_id: str) -> dict:
    """
    Verify a sealed capsule's SHA-256 integrity seal (and optional OpenTimestamps proof).

    Args:
        experiment_id: 8-character lowercase hex experiment ID.
    """
    if err := _validate_experiment_id(experiment_id):
        return err
    return await _get(f"/v1/results/{experiment_id}/verify")


@mcp.tool()
async def get_capsule_readme(experiment_id: str) -> dict:
    """
    Return a capsule's succinct Pydantic-validated README.md summary (reads the
    sealed README.md if present, or renders it on demand for legacy capsules).

    Args:
        experiment_id: 8-character lowercase hex experiment ID.
    """
    if err := _validate_experiment_id(experiment_id):
        return err
    return await _get(f"/v1/results/{experiment_id}/readme")


@mcp.tool()
async def plot_capsule(
    experiment_id: str,
    compare_with_id: str | None = None,
    kind: str = "auto",
    partition: str | None = None,
    stat: str = "median",
    log_y: str = "auto",
) -> Image | dict:
    """
    Render a publication-grade PNG chart strictly in memory (zero disk writes)
    for a sealed or local capsule — or overlay two capsules when
    ``compare_with_id`` is provided.

    Auto-detects the chart shape (``scaling``, ``write``, ``sweep``, or ``bars``)
    directly from the capsule's standardized fragments. Returns inline MCP
    ``ImageContent`` (PNG) so clients can inspect the chart immediately.

    Args:
        experiment_id: 8-character lowercase hex experiment ID.
        compare_with_id: Optional second 8-character lowercase hex ID to overlay
            side-by-side (e.g. external Parquet ``014fb8f6`` vs native ``75e5b5b8``).
        kind: Chart type — ``"auto"``, ``"scaling"``, ``"write"``, ``"sweep"``, or ``"bars"``.
        partition: Optional partition filter (e.g. ``"snappy_rg64k_sparse"``).
        stat: Summary statistic across replications — ``"median"`` or ``"mean"``.
        log_y: Y-axis log scaling policy — ``"auto"``, ``"always"``, or ``"never"``.
    """
    if err := _validate_experiment_id(experiment_id):
        return err
    if compare_with_id is not None:
        if err := _validate_experiment_id(compare_with_id):
            return err

    from sql_benchmarks.plotting import render_capsule_bytes, render_comparison_bytes

    partitions = [partition] if partition else None
    try:
        if compare_with_id is not None:
            png_bytes = await asyncio.to_thread(
                render_comparison_bytes,
                [experiment_id, compare_with_id],
                partitions=partitions,
                stat=stat,
                log_y=log_y,
                fmt="png",
                dpi=160,
            )
        else:
            png_bytes, _ = await asyncio.to_thread(
                render_capsule_bytes,
                experiment_id,
                kind=kind,
                partitions=partitions,
                stat=stat,
                log_y=log_y,
                fmt="png",
                dpi=160,
            )
        return Image(data=png_bytes, format="png")
    except Exception as exc:
        return {"error": f"Failed to render capsule figure: {exc}"}





def main() -> None:
    """Console entry point (`sqlbench-mcp`).

    Registered in pyproject so the installed package is directly runnable —
    which is what the MCP registry's pypi package type resolves to.
    """
    import argparse

    ap = argparse.ArgumentParser(prog="sqlbench-mcp", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--transport", choices=["stdio", "http"], default="stdio",
                    help="stdio (default, local subprocess) or http (network)")
    ap.add_argument("--port", type=int,
                    default=int(os.getenv("SB_MCP_PORT", "8765")))
    ap.add_argument("--host", default="127.0.0.1",
                    help="bind address for --transport http. Defaults to "
                         "loopback: this server has no authentication, so "
                         "binding it to 0.0.0.0 exposes the lab to the network.")
    a = ap.parse_args()

    if a.transport == "http":
        mcp.run(transport="http", host=a.host, port=a.port)
    else:
        mcp.run()


if __name__ == "__main__":
    main()
