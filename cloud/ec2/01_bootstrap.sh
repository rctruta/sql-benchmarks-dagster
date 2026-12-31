#!/usr/bin/env bash
# 01_bootstrap.sh — Provision an AWS EC2 c7gd.2xlarge (Ubuntu 24.04 ARM64) host
# to reproduce sqlbenchdag EC2 NVMe vs. same-region S3 studies (04495d5c, 81c8db87).
#
# Environment overrides (all optional):
#   DFV_COMMIT     datafusion-variant git rev to compile (default: dcb3870)
#   DFV_REPO_URL   git URL for datafusion-variant (default: upstream GitHub)
#   SBD_REPO_URL   git URL for sql-benchmarks-dagster (default: upstream GitHub)
#   SBD_WORK_ROOT  mount/work root directory (default: /mnt/nvme)
#   AWS_REGION     AWS region for temporary S3 bucket (default: us-east-1)
#   BUCKET_PREFIX  S3 bucket prefix allowed by IAM role (default: sbd-study-a)
#   SKIP_DFV_BUILD set to 1 to skip Rust dfv build (~90s bootstrap)
#   AUTO_SHUTDOWN_MIN  Safety auto-terminate timer in minutes (default: 180)
set -euo pipefail

DFV_COMMIT="${DFV_COMMIT:-dcb3870}"
DFV_REPO_URL="${DFV_REPO_URL:-https://github.com/datafusion-contrib/datafusion-variant.git}"
SBD_REPO_URL="${SBD_REPO_URL:-https://github.com/rctruta/sql-benchmarks-dagster.git}"
SKIP_DFV_BUILD="${SKIP_DFV_BUILD:-0}"
AWS_REGION="${AWS_REGION:-us-east-1}"
BUCKET_PREFIX="${BUCKET_PREFIX:-sbd-study-a}"
AUTO_SHUTDOWN_MIN="${AUTO_SHUTDOWN_MIN:-180}"

NVME_MOUNT="${SBD_WORK_ROOT:-/mnt/nvme}"
WORK_DIR="${NVME_MOUNT}/sbd_cloud"

echo "=== [1/6] Arming ${AUTO_SHUTDOWN_MIN}-minute safety auto-terminate timer ==="
sudo shutdown -h "+${AUTO_SHUTDOWN_MIN}" "sqlbenchdag EC2 safety auto-terminate" || true

echo "=== [2/6] Detecting & mounting local NVMe instance store ==="
ROOT_DISK=$(lsblk -no PKNAME "$(findmnt -n -o SOURCE /)" | head -n1)
NVME_DEV=""
for dev in /dev/nvme*n1; do
  [ -b "$dev" ] || continue
  base=$(basename "$dev")
  if [ "$base" != "$ROOT_DISK" ]; then
    NVME_DEV="$dev"
    break
  fi
done

if [ -z "$NVME_DEV" ]; then
  echo "[INFO] No secondary local NVMe device found (root is /dev/${ROOT_DISK})."
  echo "[INFO] Falling back to root volume at ${NVME_MOUNT} (fine for smoke/small runs; use c7gd.* for 16M+ NVMe studies)."
  sudo mkdir -p "$NVME_MOUNT"
else
  echo "Found local NVMe instance store: ${NVME_DEV} (root disk: /dev/${ROOT_DISK})"
  if ! mountpoint -q "$NVME_MOUNT"; then
    if [ -z "$(sudo blkid -s TYPE -o value "$NVME_DEV" 2>/dev/null || true)" ]; then
      sudo mkfs.ext4 -F -m 0 "$NVME_DEV"
    fi
    sudo mkdir -p "$NVME_MOUNT"
    sudo mount -o noatime "$NVME_DEV" "$NVME_MOUNT"
  fi
fi
sudo chown -R "$USER:$USER" "$NVME_MOUNT"
mkdir -p "$WORK_DIR/sbd_data" "$NVME_MOUNT/cargo-target" "$NVME_MOUNT/tmp" "$NVME_MOUNT/uv-cache"
export UV_CACHE_DIR="${NVME_MOUNT}/uv-cache"
df -h / "$NVME_MOUNT"

echo "=== [3/6] Installing system tools (build-essential, awscli, uv, rustup) ==="
export DEBIAN_FRONTEND=noninteractive
sudo apt-get update -qq
sudo apt-get install -y -qq build-essential pkg-config libssl-dev curl git jq unzip ca-certificates python3-dev

if ! command -v aws >/dev/null 2>&1; then
  TMP_AWS=$(mktemp -d)
  curl -fsSL "https://awscli.amazonaws.com/awscli-exe-linux-aarch64.zip" -o "${TMP_AWS}/awscliv2.zip"
  unzip -qo "${TMP_AWS}/awscliv2.zip" -d "${TMP_AWS}"
  sudo "${TMP_AWS}/aws/install" --update
  rm -rf "${TMP_AWS}"
fi

if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"

DFV_BIN=""
RESOLVED_DFV_COMMIT="skipped"
if [ "$SKIP_DFV_BUILD" != "1" ]; then
  if ! command -v cargo >/dev/null 2>&1; then
    curl -fsSL https://sh.rustup.rs | sh -s -- -y --profile minimal
  fi
  # shellcheck disable=SC1091
  source "$HOME/.cargo/env"

  echo "=== [4/6] Cloning & building release dfv @ ${DFV_COMMIT} (~10-14 min on c7gd.2xlarge) ==="
  DFV_REPO="${NVME_MOUNT}/datafusion-variant"
  if [ ! -d "$DFV_REPO/.git" ]; then
    git clone "$DFV_REPO_URL" "$DFV_REPO"
  fi
  git -C "$DFV_REPO" fetch origin --quiet
  git -C "$DFV_REPO" checkout --detach "$DFV_COMMIT"
  RESOLVED_DFV_COMMIT=$(git -C "$DFV_REPO" rev-parse HEAD)
  echo "Pinned datafusion-variant HEAD: ${RESOLVED_DFV_COMMIT}"

  CARGO_TARGET_DIR="${NVME_MOUNT}/cargo-target" cargo build \
    --manifest-path "$DFV_REPO/Cargo.toml" --release --bin dfv
  DFV_BIN="${NVME_MOUNT}/cargo-target/release/dfv"
  "$DFV_BIN" --version
else
  echo "=== [4/6] Skipping Rust dfv build (SKIP_DFV_BUILD=1) ==="
fi

echo "=== [5/6] Syncing sql-benchmarks-dagster & isolated engine venvs ==="
SBD_REPO="${NVME_MOUNT}/sql-benchmarks-dagster"
if [ ! -d "$SBD_REPO/.git" ]; then
  git clone "$SBD_REPO_URL" "$SBD_REPO"
fi
git -C "$SBD_REPO" pull --ff-only --quiet || true
(cd "$SBD_REPO" && uv sync --quiet)

DUCKDB2_VENV="${WORK_DIR}/duckdb2_venv"
DF56_VENV="${WORK_DIR}/df56_venv"
LANCE15_VENV="${WORK_DIR}/lance15_venv"

if [ "$SKIP_DFV_BUILD" != "1" ]; then
  # Isolated prebuilt ARM64 venvs for legacy reproduce_study_*.py scripts
  uv venv "$DUCKDB2_VENV" --python 3.12 --clear --quiet
  uv pip install --python "${DUCKDB2_VENV}/bin/python" --quiet "duckdb==2.0.0"
  "${DUCKDB2_VENV}/bin/python" -c "import duckdb; con=duckdb.connect(); con.execute('INSTALL httpfs; LOAD httpfs;'); print('DuckDB:', duckdb.__version__)"

  uv venv "$DF56_VENV" --python 3.12 --clear --quiet
  uv pip install --python "${DF56_VENV}/bin/python" --quiet "datafusion==56.0.0" "pyarrow>=18.0.0"
  "${DF56_VENV}/bin/python" -c "import datafusion; print('DataFusion:', datafusion.__version__)"

  uv venv "$LANCE15_VENV" --python 3.12 --clear --quiet
  uv pip install --python "${LANCE15_VENV}/bin/python" --quiet "pylance==15.0.0" "pyarrow>=18.0.0"
  "${LANCE15_VENV}/bin/python" -c "import lance; print('Lance:', lance.__version__)"
else
  echo "Skipping legacy standalone venvs (native sqlbenchdag manages isolated uv workers on demand)"
fi

echo "=== [6/6] Verifying IAM Instance Profile & writing env.sh ==="
BUCKET_SUFFIX=$(date -u +%Y%m%d%H%M)-$(head -c 4 /dev/urandom | od -An -tx1 | tr -d ' \n')
S3_BUCKET="${BUCKET_PREFIX}-${BUCKET_SUFFIX}"

aws sts get-caller-identity --region "$AWS_REGION"

cat > "${WORK_DIR}/env.sh" <<EOF
export PATH="\$HOME/.local/bin:\$HOME/.cargo/bin:\$PATH"
export AWS_DEFAULT_REGION="${AWS_REGION}"
export AWS_REGION="${AWS_REGION}"
export SBD_WORK_ROOT="${NVME_MOUNT}"
export SBD_CLOUD_DIR="${WORK_DIR}"
export SBD_BUCKET_PREFIX="${BUCKET_PREFIX}"
export SBD_STUDY_BUCKET="${S3_BUCKET}"
export DFV_BIN="${DFV_BIN}"
export DFV_COMMIT="${RESOLVED_DFV_COMMIT}"
export SBD_REPO="${SBD_REPO}"
export TMPDIR="${NVME_MOUNT}/tmp"
export UV_CACHE_DIR="${NVME_MOUNT}/uv-cache"
EOF

echo ""
echo "=== BOOTSTRAP COMPLETE ==="
echo "  Env file:   ${WORK_DIR}/env.sh"
echo "  dfv binary: ${DFV_BIN} (${RESOLVED_DFV_COMMIT})"
echo "  S3 bucket:  s3://${S3_BUCKET} (created on demand by reproducer scripts)"
echo "  Safety net: auto-terminates in ~${AUTO_SHUTDOWN_MIN} min (extend: sudo shutdown -c && sudo shutdown -h +180)"
