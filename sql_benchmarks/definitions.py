import os
from dagster import Definitions

# 1. FACTORIES (Dynamic Lists)
# We import the lists we explicitly built.
from .assets.data_factory import data_assets
from .assets.ingestion_factory import ingestion_assets
from .assets.benchmark_factory import benchmark_assets
from .assets.semantic_gate import get_semantic_gate_assets

# 2. STATIC ASSETS (Explicit Import)
# STOP using load_assets_from_modules here.
# It creates duplicate keys because it scans imported variables.
from .assets.reporting import performance_dashboard
from .assets.maintenance import cleanup_staging_data
from .assets.data_quality import quality_assets

semantic_gate_assets = get_semantic_gate_assets(benchmark_assets)

# 3. RESOURCES & INFRA
from .resources.postgres import PostgresEngine
from .resources.duckdb import DuckDBEngine
from .resources.datafusion_engine import DataFusionEngine
from .resources.dfv import DfvEngine
from .resources.lance_engine import LanceEngine
from .resources.actian import ActianEngine
from .resources.typedb_engine import TypeDBEngine
from .resources.quack import QuackEngine, QuackAdbcEngine
from .resources.malloy import MalloyEngine
from .resources.postgres_transport import PostgresTransportEngine
from .constants import DATA_DIR, ROOT_DIR
from .jobs import benchmark_job
# from .sensors import experiment_queue_sensor

# 4. CONFIG
pg_user = os.getenv("POSTGRES_USER", "postgres")
pg_password = os.getenv("POSTGRES_PASSWORD", "")
pg_host = os.getenv("POSTGRES_HOST", "localhost")
pg_port = os.getenv("POSTGRES_PORT", "5432")
pg_db = os.getenv("POSTGRES_DB", "postgres")

postgres_url = f"postgresql://{pg_user}:{pg_password}@{pg_host}:{pg_port}/{pg_db}"

# 5. Definitions
all_assets = [
    *data_assets,
    *ingestion_assets,
    *benchmark_assets,
    performance_dashboard,
    cleanup_staging_data,
    *quality_assets,
    *semantic_gate_assets
]

typedb_address = os.getenv("TYPEDB_ADDRESS", "127.0.0.1:1729")

# ---------------------------------------------------------------------------
# Relation configs — keyed by base table name (no partition-key suffix).
# Used by TypeDBEngine.bulk_load to dispatch to bulk_load_relation.
# ---------------------------------------------------------------------------

# Supply-chain hypergraph (3-way: supplier × buyer × product)
SUPPLY_CHAIN_RELATION_CONFIGS = {
    "supply_contract": {
        "roles": {
            "supplier_id": ["supplier", "supplier_role"],
            "buyer_id":    ["buyer",    "buyer_role"],
            "product_id":  ["product",  "product_role"],
        },
        "attributes": ["volume", "price_per_unit"],
    }
}

# Recursive supply-graph (self-referential: company × company)
# Both roles are played by the same entity type — TypeDB handles this natively.
# "inference": "transitive" triggers _build_transitive_inference_schema after
# the relation is loaded, adding a 'reachable' relation + recursive rule so that
# q_transitive_closure.sql can query full reachability without explicit recursion.
RECURSIVE_GRAPH_RELATION_CONFIGS = {
    "supplies": {
        "roles": {
            "from_id": ["company", "seller_role"],
            "to_id":   ["company", "buyer_role"],
        },
        "attributes": [],
        "inference": "transitive",
    }
}

# Active relation config — switch this to match the current experiment.
# The TypeDBEngine is instantiated once at Dagster load time, so only one
# experiment's relation config can be active per process.
ACTIVE_RELATION_CONFIGS = RECURSIVE_GRAPH_RELATION_CONFIGS

defs = Definitions(
    assets=all_assets,
    resources={
        "postgres": PostgresEngine(connection_string=postgres_url),
        # Postgres accessed via a pluggable result-transport client (psycopg /
        # adbc / connectorx), chosen per-partition via the matrix dim
        # `postgres_transport.client`. Measures connectivity cost, not execution.
        "postgres_transport": PostgresTransportEngine(connection_string=postgres_url),
        "duckdb": DuckDBEngine(data_folder=os.path.join(DATA_DIR, "duckdb")),
        # Version-isolated DuckDB engines for cross-release metrology benchmarking:
        "duckdb_1_5": DuckDBEngine(
            data_folder=os.path.join(DATA_DIR, "duckdb_1_5"),
            version="1.5.3",
            engine_name="duckdb_1_5",
        ),
        "duckdb_2_0": DuckDBEngine(
            data_folder=os.path.join(DATA_DIR, "duckdb_2_0"),
            version="2.0.0",
            engine_name="duckdb_2_0",
        ),
        # Vanilla Apache DataFusion: isolated uv worker (datafusion==56.0.0) by
        # default, or local datafusion-cli binary when SB_DATAFUSION_BIN is set.
        "datafusion": DataFusionEngine(
            data_folder=os.path.join(DATA_DIR, "datafusion"),
            datafusion_binary=os.getenv("SB_DATAFUSION_BIN"),
        ),
        # DataFusion Variant CLI (dfv): fresh subprocess per query/write run,
        # zero-copy Parquet manifest, honest process-cold/OS-warm contract.
        # Configure binary path via SB_DFV_BIN (or place `dfv` on PATH).
        "dfv": DfvEngine(
            data_folder=os.path.join(DATA_DIR, "dfv"),
            dfv_binary=os.getenv("SB_DFV_BIN"),
        ),
        # Isolated Lance (pylance) engine: fresh uv worker subprocess per run,
        # native ds.sql() DataFusion SQL + positional LANCE_TAKE, exact peak RSS.
        "lance": LanceEngine(
            data_folder=os.path.join(DATA_DIR, "lance"),
        ),
        # DuckDB-over-Malloy-Publisher: same data, measured through the Malloy
        # semantic layer (compile + REST). duckdb vs malloy isolates the
        # semantic-layer cost, as duckdb vs quack isolates the protocol cost.
        # Requires: docker compose -f infrastructure/malloy/docker-compose.yml up -d
        # The engine declares its mount contract (host_dir <-> container_dir)
        # and MountedVolumeStore verifies delivery end-to-end through the
        # container (probe file + docker exec) before any data lands.
        # host_dir matches the bind mount in the compose file and is
        # ROOT-anchored on purpose: the per-experiment DATA_DIR sandbox is
        # invisible to the long-lived Publisher container.
        "malloy": MalloyEngine(
            host_dir=os.path.join(ROOT_DIR, "data", "malloy", "bench"),
            port=int(os.getenv("SB_MALLOY_PORT", "4001")),
        ),
        "quack": QuackEngine(
            data_folder=os.path.join(DATA_DIR, "quack"),
            port=int(os.getenv("SB_QUACK_PORT", "9494")),
            token=os.getenv("SB_QUACK_TOKEN", ""),
        ),
        # Same protocol, server-side execution via remote.query() — own data
        # folder and port so it never contends with the attach-mode engine.
        "quack_pushdown": QuackEngine(
            data_folder=os.path.join(DATA_DIR, "quack_pushdown"),
            port=int(os.getenv("SB_QUACK_PUSHDOWN_PORT", "9495")),
            token=os.getenv("SB_QUACK_TOKEN", ""),
            pushdown=True,
        ),
        # DuckDB-over-Quack measured through GizmoData's ADBC Quack driver
        # (adbc-driver-quack, Arrow) instead of the native client — isolates the
        # standardized transport vs the native one. Own port/folder.
        # Native Quack client, but materialized to Arrow (.arrow()) — the
        # apples-to-apples baseline for quack_adbc (same target, native protocol).
        "quack_arrow": QuackEngine(
            data_folder=os.path.join(DATA_DIR, "quack_arrow"),
            port=int(os.getenv("SB_QUACK_ARROW_PORT", "9497")),
            token=os.getenv("SB_QUACK_TOKEN", ""),
            pushdown=True,
            arrow=True,
        ),
        "quack_adbc": QuackAdbcEngine(
            data_folder=os.path.join(DATA_DIR, "quack_adbc"),
            port=int(os.getenv("SB_QUACK_ADBC_PORT", "9496")),
            token=os.getenv("SB_QUACK_TOKEN", ""),
            pushdown=True,
        ),
        "actian": ActianEngine(),
        "typedb": TypeDBEngine(
            address=typedb_address,
            relation_configs=ACTIVE_RELATION_CONFIGS,
        ),
    },
    jobs=[benchmark_job],
)
