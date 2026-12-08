# FAQ

## Why isn't there a `docker-compose up` step?

**Containers are managed in code, not by Compose.** The PostgreSQL engine (`sql_benchmarks/resources/postgres.py`) and TypeDB engine start, health-check, and *reset* their containers directly through the Docker SDK as part of a run — including container restarts between measured iterations so engine buffers start empty. DuckDB (`duckdb`, `duckdb_1_5`, `duckdb_2_0`) and DataFusion Variant (`dfv`) run as isolated local subprocesses and do not require Docker at all.

## Why synthetic data? Is that a limitation?

It's a deliberate fit to the question. For a **mechanism** question — *"where does a client-server protocol spend its time?"* — synthetic data (`declarative_gen`, supporting choice weights, null probability, and Zipf skew) or canonical TPC-H (`dbgen`) isolates variables without real-world data confounders and regenerates byte-for-byte from a seed.

For **real-world format and capacity** questions — such as Parquet Variant shredding on real Bluesky firehose events — real data is essential, and the lab supports it directly via `passthrough_parquet_loader`.

## Can I run experiments on real data?

Yes. The lab provides two real-data loaders:

1. **`passthrough_parquet_loader`** (`sql_benchmarks/plugins/data_sources/passthrough_parquet_loader.py`): zero-copy Parquet ingestion using an O(1) PyArrow footer inspection and `os.link` hardlink — used by all six verified Bluesky Parquet Variant capsules (`c6fdb60a`, `1776d796`, `014fb8f6`, `75e5b5b8`, `02c9a581`, `d60c474a`). Supports both external Parquet views (`external_parquet: true`) and native engine ingestion (`external_parquet: false`).
2. **`local_file_loader`** (`sql_benchmarks/plugins/data_sources/local_file_loader.py`): streams local CSV, Parquet, or JSON files into staged Parquet.

*Note on input provenance:* synthetic datasets are pinned by their random seed; external Parquet inputs record their schema and statistics in `data_stats/*.stats.json`. Folding a full content digest of large external input files into the Experiment ID remains an open roadmap item.

## Does the lab build indexes (primary keys, secondary indexes)?

Yes. A table's declared `primary_key:` and `indexes:` are applied to PostgreSQL during ingestion — *outside* the timed query loop — so queries measure steady-state latency against an already-indexed table (columnar engines such as DuckDB and DataFusion use Parquet/native min-max zone maps instead).

An index is not always a win: the selectivity capsules (indexed [`461beee8`](sql_benchmarks/experiments/results/461beee8/) vs. unindexed [`28f7aa1c`](sql_benchmarks/experiments/results/28f7aa1c/)) show PostgreSQL's B-tree winning 4.3× at 0.1% selectivity on 10M rows via Index-Only Scan, while degrading behind a sequential scan at 5% selectivity on a cold cache.

## Can this lab be used for AI-security research?

Yes. The architecture generalizes: experiments become adversarial evaluations, engines become models or agent harnesses, and the semantic auditor (`sql_benchmarks/utils/semantic_auditor.py`) enforces structural and behavioral invariants before sealing. A sealed, timestamped capsule provides reproducible provenance whether the workload is a SQL benchmark or a security probe.

## Do I have to sign and timestamp every experiment?

No. Two of the four trust-chain guarantees are **automatic**; two are **optional**:

- **Automatic on every run:** the content-addressed **Experiment ID** (reproducibility) and **`integrity.seal`** (canonical cross-OS SHA-256 tamper-evidence).
- **Optional when publishing:** an **OpenTimestamps** proof (`integrity.seal.ots`) and a **signed git tag** (`git verify-tag`).

## How do I verify or reproduce a published capsule?

See [docs/README.md](docs/README.md) for the full trust chain and verification steps, and [docs/experiments.md](docs/experiments.md) for the auto-generated catalog of all published capsules.
