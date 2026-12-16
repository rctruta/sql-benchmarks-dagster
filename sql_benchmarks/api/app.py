from typing import Optional

from fastapi import FastAPI, Query

from ..utils.host_quietness import measure_host_quietness
from .routers import catalog, experiments, recommend, results


def create_app() -> FastAPI:
    app = FastAPI(
        title="SQL Benchmarks API",
        description=(
            "Ground-truth SQL performance data for researchers and AI agents. "
            "Query pre-computed benchmark results across PostgreSQL, DuckDB, and Actian Vector, "
            "or submit new experiments to run against the lab.\n\n"
            "See [AGENTS.md](https://github.com/rctruta/sql-benchmarks-dagster/blob/main/AGENTS.md) for the agentic protocol."
        ),
        version="1.0.0",
        docs_url="/docs",
        openapi_url="/openapi.json",
    )

    app.include_router(catalog.router)
    app.include_router(results.router)
    app.include_router(recommend.router)
    app.include_router(experiments.router)

    @app.get("/health", tags=["meta"])
    def health():
        """Health check."""
        return {"status": "ok"}

    @app.get("/v1/host/quietness", tags=["meta"])
    def host_quietness(
        max_cpu_percent: Optional[float] = Query(None, ge=0.0),
        max_load_per_core: Optional[float] = Query(None, ge=0.0),
        min_available_ram_gb: Optional[float] = Query(None, ge=0.0),
        sample_seconds: float = Query(0.5, ge=0.0, le=5.0),
    ):
        """Sample host CPU, load average, and available RAM against quietness thresholds."""
        return measure_host_quietness(
            sample_seconds=sample_seconds,
            max_cpu_percent=max_cpu_percent,
            max_load_per_core=max_load_per_core,
            min_available_ram_gb=min_available_ram_gb,
        ).model_dump()

    return app
