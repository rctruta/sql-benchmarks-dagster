# Documentation

Everything in `sqlbenchdag` is organized around one primitive: the **reproducible benchmark capsule**.

## Contents

- **[Experiment Catalog (`docs/experiments.md`)](experiments.md)** — Auto-generated index of every published, sealed capsule in this repository (regenerated via `python scripts/tools/gen_experiment_catalog.py` and checked on every commit).
- **[EC2 + Same-Region S3 Reproducibility Kit (`cloud/ec2/README.md`)](../cloud/ec2/README.md)** — Parameterized AWS `c7gd.2xlarge` bootstrap, IAM policy template, Pilot Gate, and native single-command reproducers for Studies A (`04495d5c`) and B (`81c8db87`).
- **[Figures (`docs/figures/`)](figures/)** — Reproducible study charts derived directly from sealed capsule fragments.
- **[FAQ (`FAQ.md`)](../FAQ.md)** — Design trade-offs: container management, synthetic vs. real Parquet datasets, indexing behavior, and cache isolation.
- **[Agent Protocol (`AGENTS.md`)](../AGENTS.md)** — Progressive-disclosure MCP and REST API contract for autonomous agents.

---

## The Capsule Contract & Trust Chain

Every completed experiment writes an immutable directory under `sql_benchmarks/experiments/results/<ID>/` containing:

| Artifact | Purpose |
| :--- | :--- |
| `README.md` | Auto-generated, Pydantic-validated summary card (objective, setup, hardware/software environment, summary table, artifact links) |
| `experiment_config.yaml` | Verbatim copy of the source YAML contract |
| `metadata_<ID>.json` | UTC run timestamp, OS/CPU/RAM/library versions, and build commit (`sqlbenchdag@<sha>`) |
| `<ID>.csv` | Authoritative flattened results table |
| `fragments/*.json` | Raw per-replication timings and optional `output_bytes` per `(engine, query, partition)` |
| `queries/<engine>/*.sql` | Exact SQL executed by each engine |
| `data_stats/*.stats.json` | Input dataset schema and quality statistics |
| `integrity.seal` | Canonical cross-OS SHA-256 digest over every file in the capsule (excluding `integrity.seal*`) |

Each published capsule provides four independent verification guarantees:

1. **Content-addressed identity (automatic):** The 8-character Experiment ID is a SHA-256 fingerprint of the parsed YAML config, normalized SQL, and AST-normalized harness code. Same question + same code yields the same ID; any logic change yields a new ID.
2. **Tamper-evidence (automatic):** `integrity.seal` covers every byte inside the capsule directory (canonical sorted walk, POSIX paths). Modifying a single digit invalidates the seal.
3. **Timestamp proof (optional):** Published releases may attach an OpenTimestamps proof (`integrity.seal.ots`) anchoring the seal to Bitcoin.
4. **Authorship (optional):** Published releases may be covered by a signed git tag (`git verify-tag <tag>`).

---

## Verifying and Reproducing a Capsule

### Verify integrity (no trust required)

```bash
# Inside a repository checkout (or installed sqlbenchdag):
sqlbench verify <capsule_id>

# From any directory via uvx (on sqlbenchdag >= 0.3.2):
uvx sqlbenchdag verify path/to/<capsule_id>
```

### Reproduce (re-run the exact experiment)

```bash
git clone https://github.com/rctruta/sql-benchmarks-dagster.git
cd sql-benchmarks-dagster
./setup.sh && source .venv/bin/activate

# Re-run any published capsule's archived config verbatim:
./run.sh sql_benchmarks/experiments/results/<capsule_id>/experiment_config.yaml --auto
```

To author a new experiment from scratch, copy [`sql_benchmarks/experiments/templates/experiment_template.yaml`](../sql_benchmarks/experiments/templates/experiment_template.yaml) into `sql_benchmarks/experiments/queue/` and run `./run.sh <path> --auto`.
