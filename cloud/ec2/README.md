# Reproducing EC2 Local-NVMe vs. Same-Region S3 Studies

This kit reproduces the sealed AWS EC2 (`c7gd.2xlarge`, `us-east-1`) capsules published in `sql-benchmarks-dagster` — and lets engine contributors re-run the exact same 16M-row S3 matrices against a patched binary (for example, `datafusion-variant` PR `#225` / `#199` on DataFusion `56.1.0`).

## Two Tiers of Reproducibility

| Tier | What It Verifies | Where It Runs | Wall-Clock Time | Cost |
| :--- | :--- | :--- | :--- | :--- |
| **Tier 1 — Audit & Seal Verification** | SHA-256 `integrity.seal`, raw CSVs, SQL queries, physical Parquet metadata, `EXPLAIN ANALYZE` plans | Any laptop (`uvx sqlbenchdag verify c928f745`) | ~10 seconds | `$0.00` |
| **Tier 2 — Full Cloud Re-Execution** | Downloads real Bluesky / ClickBench Parquet files, builds all 12+ layouts, runs cold NVMe (`drop_caches`) + same-region S3 ABBA matrices | AWS EC2 `c7gd.2xlarge` (`us-east-1`) | See budget below | ~$0.60–$1.20 on-demand (`$0.00` recurring after teardown) |

## Realistic Time & Dollar Budget (`c7gd.2xlarge` @ ~$0.34/hr in `us-east-1`)

AWS dollar spend is small, **wall-clock time is the real budget** — especially on a first run:

| Phase | First-Time Run | Repeat Run (Role & Key Exist) | AWS Spend |
| :--- | :--- | :--- | :--- |
| IAM Role + Security Group + SSH Key setup | ~20–30 min | ~2 min | `$0.00` |
| `01_bootstrap.sh` (NVMe mount + Rust `dfv` release compile + 3 Python venvs) | ~12–15 min | ~12–15 min | ~$0.09 |
| **Study A (`c928f745`)** — 1M–16M Bluesky build + pilot + 576 cold runs | ~75 min | ~75 min | ~$0.43 |
| **Study B (`47cc581c`)** — 1M–16M ClickBench build + pilot + 1,120 cold runs | ~25 min | ~25 min | ~$0.15 |
| Pull tarballs (`<250 KiB`) + `04_teardown.sh` | ~1 min | ~1 min | `$0.00` recurring |

---

## The 5 Storage & Network Regimes (Mental Reference)

Always state which physical regime a number belongs to — latencies are not interchangeable across regimes:

| # | Regime | OS Page Cache | Transport | Representative RTT | Role in `sqlbenchdag` |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **1** | Local Disk (Warm) | Warm (RAM) | NVMe / SSD | `0 ms` | CPU & memory-bandwidth ceiling |
| **2** | Local NVMe (True Cold) | Evicted (`drop_caches=3`) | Direct NVMe PCIe | `<0.2 ms` | Clean disk I/O baseline (`c928f745`, `47cc581c`) |
| **3** | Loopback RTT Proxy | Local HTTP server | `127.0.0.1` synthetic delay | Configurable | Offline CI HTTP request-count profiler only |
| **4** | **Same-Region Cloud S3** | None (fresh process) | EC2 → S3 HTTPS (`us-east-1`) | **`8–10 ms`** | Production lakehouse baseline (`c928f745`, `47cc581c`) |
| **5** | Cross-WAN S3 | None (fresh process) | Laptop → S3 over internet | `35–60 ms` | Edge / analyst laptop latency |

---

## Step 1: One-Time AWS IAM Role & Instance Launch

1. **Create a least-privilege IAM Role** (`EC2` trusted entity) using [`iam_policy.template.json`](iam_policy.template.json). It restricts S3 access strictly to temporary `sbd-study-*` buckets — **never put static AWS access keys on an EC2 host**.
2. **Launch `c7gd.2xlarge` in `us-east-1`** (8 Graviton3 vCPUs, 15.3 GiB RAM, 474 GB local NVMe SSD):
   - **AMI:** Ubuntu Server 24.04 LTS (**64-bit Arm**).
     - *Console gotcha:* Confirming the Ubuntu 24.04 AMI can silently reset Architecture back to `64-bit (x86)`, making `c7gd.2xlarge` appear "not supported". Re-select **`64-bit (Arm)`** first.
   - **Security Group (SSH port 22):**
     - *Console gotcha:* AWS's `My IP` preset often picks an IPv6 CIDR (`.../32`) while `ssh` connects over IPv4 (`Operation timed out`). Run `curl -4 -s https://checkip.amazonaws.com` locally and add a fresh `Custom` SSH rule for `<your-ipv4>/32`.
   - **Advanced Details:**
     - Attach your IAM Instance Profile.
     - Set **Shutdown behavior = `Terminate`** so `sudo shutdown -h` (and the 3-hour safety timer) permanently terminates the host.

---

## Step 2: Bootstrap the EC2 Host

SSH into the instance and run:

```bash
git clone https://github.com/rctruta/sql-benchmarks-dagster.git ~/sql-benchmarks-dagster
bash ~/sql-benchmarks-dagster/cloud/ec2/01_bootstrap.sh
```

To benchmark a different `datafusion-variant` commit or fork (for example, testing [`datafusion-variant#225`](https://github.com/datafusion-contrib/datafusion-variant/pull/225) or [`#199`](https://github.com/datafusion-contrib/datafusion-variant/issues/199) against the `c928f745` baseline):

```bash
DFV_COMMIT=<commit_or_branch> DFV_REPO_URL=https://github.com/<fork>/datafusion-variant.git \
  bash ~/sql-benchmarks-dagster/cloud/ec2/01_bootstrap.sh
```

---

## Step 3: Reproduce Study A (`c928f745` — Bluesky 16M Variant)

Always run the **Pilot Gate** first (builds the 12 Parquet files, runs `pq.ParquetFile` physical audit, captures `EXPLAIN ANALYZE`, uploads to S3, and verifies 1-rep parity):

```bash
source /mnt/nvme/sbd_cloud/env.sh
uv run --project "$SBD_REPO" python "$SBD_REPO/cloud/ec2/reproduce_study_a.py" --mode pilot
```

After inspecting the pilot report, run the full 576-run symmetric ABBA matrix (`n=4`, `q1/q3/q4`, `1m/4m/8m/16m`, `rg64k/rg256k/rg1m`, `nvme_cold` + `s3_same_region`):

```bash
source /mnt/nvme/sbd_cloud/env.sh
uv run --project "$SBD_REPO" python "$SBD_REPO/cloud/ec2/reproduce_study_a.py" --mode full
```

Output tarball: `/mnt/nvme/sbd_cloud/study_a/study_a_capsules.tar.gz` (`<150 KiB`).

---

## Step 4: Reproduce Study B (`47cc581c` — ClickBench 16M × 105 Columns)

Run the **Pilot Gate** (downloads `hits_0..hits_15.parquet`, normalizes `binary -> utf8` matching `apache/datafusion#16591`, builds 12 Parquet + 4 Lance v2.2 artifacts, logs column-index anti-manipulation audit, verifies row + scalar parity):

```bash
source /mnt/nvme/sbd_cloud/env.sh
uv run --project "$SBD_REPO" python "$SBD_REPO/cloud/ec2/reproduce_study_b.py" --mode pilot
```

Then run the full 1,120-run mirrored-cyclic ABBA matrix (`n=4`, 7 engine/layout lanes, `q1/q9/q19/q20/q23`, `1m/4m/8m/16m`, `nvme_cold` + `s3_same_region`, child `VmHWM` Peak RSS):

```bash
source /mnt/nvme/sbd_cloud/env.sh
uv run --project "$SBD_REPO" python "$SBD_REPO/cloud/ec2/reproduce_study_b.py" --mode full
```

Output tarball: `/mnt/nvme/sbd_cloud/study_b/study_b_capsules.tar.gz` (`<250 KiB`).

---

## Step 5: Pull Sealed Capsules & Teardown (`$0.00` Recurring)

From your local machine:

```bash
scp -i ~/.ssh/sbd-bench.pem ubuntu@<EC2_IP>:/mnt/nvme/sbd_cloud/study_a/study_a_capsules.tar.gz .
scp -i ~/.ssh/sbd-bench.pem ubuntu@<EC2_IP>:/mnt/nvme/sbd_cloud/study_b/study_b_capsules.tar.gz .
```

Then on the EC2 host (deletes the temporary S3 bucket and terminates the instance):

```bash
bash /mnt/nvme/sql-benchmarks-dagster/cloud/ec2/04_teardown.sh
```
