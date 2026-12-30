#!/usr/bin/env bash
# run_remote.sh — Single-terminal Mac/local launcher for native sqlbenchdag EC2 runs.
#
# Runs completely from your local terminal (no jumping back and forth to SSH):
#   1. Optionally bootstraps the EC2 host via 01_bootstrap.sh (--bootstrap [--skip-dfv])
#   2. Syncs sql-benchmarks-dagster on EC2 and creates the temporary S3 bucket
#   3. Executes `uv run sqlbenchdag run <yaml> --auto` on EC2, streaming live output
#   4. Copies the sealed capsule back to ./ec2_capsules/<exp_id>/ and runs `sqlbenchdag verify`
#   5. Optionally deletes the temporary S3 bucket (--teardown)
#
# Usage (short repo-native form — saves ephemeral host/key in ~/.config/sqlbenchdag/ec2.env):
#   bash cloud/ec2/run_remote.sh set-host <ec2-ip> [pem-key]
#   bash cloud/ec2/run_remote.sh smoke
#   bash cloud/ec2/run_remote.sh s4-pilot | s4-full | s3-pilot | s3-full | off
#   bash cloud/ec2/run_remote.sh run <yaml-rel-path> [--bootstrap] [--skip-dfv] [--prepare bluesky|clickbench] [--pilot] [--resume] [--teardown]
#
# Legacy explicit form (100% backward compatible):
#   bash cloud/ec2/run_remote.sh <ec2-ip> <pem-key> <yaml-rel-path> [--bootstrap] [--skip-dfv] [--prepare ...] [--pilot] [--resume] [--teardown]
set -euo pipefail

CONFIG_FILE="${SBD_EC2_CONFIG:-${XDG_CONFIG_HOME:-$HOME/.config}/sqlbenchdag/ec2.env}"

_read_config_val() {
  local key="$1"
  if [ -f "$CONFIG_FILE" ]; then
    awk -F= -v k="$key" '$1 == k { sub(/^[^=]*=/, ""); print; exit }' "$CONFIG_FILE"
  fi
}

_load_saved_target() {
  HOST="${SBD_EC2_HOST:-$(_read_config_val SBD_EC2_HOST)}"
  KEY="${SBD_EC2_KEY:-$(_read_config_val SBD_EC2_KEY)}"
  KEY="${KEY:-$HOME/.ssh/sbd-bench.pem}"
  if [ -z "$HOST" ]; then
    echo "ERROR: No EC2 host configured. Run: bash cloud/ec2/run_remote.sh set-host <ec2-ip> [pem-key]" >&2
    exit 2
  fi
}

_usage() {
  cat >&2 <<'USAGE'
Usage:
  bash cloud/ec2/run_remote.sh set-host <ec2-ip> [pem-key]
  bash cloud/ec2/run_remote.sh <smoke|s4-pilot|s4-full|s3-pilot|s3-full|off> [extra-flags...]
  bash cloud/ec2/run_remote.sh run <yaml-rel-path> [flags...]
  bash cloud/ec2/run_remote.sh <ec2-ip> <pem-key> <yaml-rel-path> [flags...]
USAGE
}

if [ "$#" -lt 1 ]; then
  _usage
  exit 2
fi

CMD="$1"
DO_BOOTSTRAP=0
SKIP_DFV=0
DO_TEARDOWN=0
DO_PILOT=0
DO_RESUME=0
PREPARE_DATASET=""
REMOTE_USER="${SBD_EC2_USER:-ubuntu}"
WORK_ROOT="${SBD_WORK_ROOT:-/mnt/nvme}"
BUCKET_PREFIX="${BUCKET_PREFIX:-}"
LOCAL_OUT_BASE="${SBD_LOCAL_CAPSULE_DIR:-./ec2_capsules}"

case "$CMD" in
  -h|--help|help)
    _usage
    exit 0
    ;;
  set-host)
    if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
      echo "Usage: bash cloud/ec2/run_remote.sh set-host <ec2-ip> [pem-key]" >&2
      exit 2
    fi
    NEW_HOST="$2"
    NEW_KEY="${3:-$HOME/.ssh/sbd-bench.pem}"
    if [[ ! "$NEW_HOST" =~ ^[A-Za-z0-9._-]+$ ]]; then
      echo "ERROR: Invalid host value: ${NEW_HOST}" >&2
      exit 2
    fi
    if [[ ! "$NEW_KEY" =~ ^[A-Za-z0-9._/~-]+$ ]]; then
      echo "ERROR: Invalid SSH key path: ${NEW_KEY}" >&2
      exit 2
    fi
    mkdir -p "$(dirname "$CONFIG_FILE")"
    umask 077
    printf 'SBD_EC2_HOST=%s\nSBD_EC2_KEY=%s\n' "$NEW_HOST" "$NEW_KEY" > "$CONFIG_FILE"
    chmod 600 "$CONFIG_FILE"
    echo "Saved EC2 target to ${CONFIG_FILE}: host=${NEW_HOST} key=${NEW_KEY}"
    exit 0
    ;;
  off)
    _load_saved_target
    if [ ! -f "$KEY" ]; then
      echo "ERROR: SSH key not found: $KEY" >&2
      exit 1
    fi
    echo "Shutting down EC2 instance ${REMOTE_USER}@${HOST}..."
    ssh -i "$KEY" -o StrictHostKeyChecking=accept-new -o ConnectTimeout=10 \
      "${REMOTE_USER}@${HOST}" "sudo shutdown -h now"
    echo "Shutdown command sent (with Shutdown behavior = Terminate -> \$0.00 compute)."
    exit 0
    ;;
  smoke)
    _load_saved_target
    YAML_REL="sql_benchmarks/experiments/queue/smoke_ec2.yaml"
    DO_BOOTSTRAP=1
    SKIP_DFV=1
    DO_TEARDOWN=1
    shift
    ;;
  s4-pilot)
    _load_saved_target
    YAML_REL="sql_benchmarks/experiments/queue/study_b_ec2.yaml"
    DO_BOOTSTRAP=1
    PREPARE_DATASET="clickbench"
    DO_PILOT=1
    AUTO_SHUTDOWN_MIN="${AUTO_SHUTDOWN_MIN:-300}"
    shift
    ;;
  s4-full)
    _load_saved_target
    YAML_REL="sql_benchmarks/experiments/queue/study_b_ec2.yaml"
    DO_RESUME=1
    shift
    ;;
  s3-pilot)
    _load_saved_target
    YAML_REL="sql_benchmarks/experiments/queue/study_a_ec2.yaml"
    PREPARE_DATASET="bluesky"
    DO_PILOT=1
    shift
    ;;
  s3-full)
    _load_saved_target
    YAML_REL="sql_benchmarks/experiments/queue/study_a_ec2.yaml"
    DO_RESUME=1
    DO_TEARDOWN=1
    shift
    ;;
  run)
    if [ "$#" -lt 2 ]; then
      echo "Usage: bash cloud/ec2/run_remote.sh run <yaml-rel-path> [flags...]" >&2
      exit 2
    fi
    _load_saved_target
    YAML_REL="$2"
    shift 2
    ;;
  *)
    if [ "$#" -lt 3 ]; then
      _usage
      exit 2
    fi
    HOST="$1"
    KEY="$2"
    YAML_REL="$3"
    shift 3
    ;;
esac

while [ "$#" -gt 0 ]; do
  case "$1" in
    --bootstrap) DO_BOOTSTRAP=1 ;;
    --skip-dfv)  SKIP_DFV=1 ;;
    --teardown)  DO_TEARDOWN=1 ;;
    --pilot)     DO_PILOT=1 ;;
    --resume)    DO_RESUME=1 ;;
    --prepare)
      shift
      PREPARE_DATASET="${1:-}"
      if [ "$PREPARE_DATASET" != "bluesky" ] && [ "$PREPARE_DATASET" != "clickbench" ]; then
        echo "ERROR: --prepare expects 'bluesky' or 'clickbench', got '${PREPARE_DATASET}'" >&2
        exit 2
      fi
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
  shift
done

RUN_FLAGS="--auto"
if [ "$DO_PILOT" -eq 1 ]; then
  RUN_FLAGS="${RUN_FLAGS} --pilot"
fi
if [ "$DO_RESUME" -eq 1 ]; then
  RUN_FLAGS="${RUN_FLAGS} --resume"
fi

if [ ! -f "$KEY" ]; then
  echo "ERROR: SSH key not found: $KEY" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SSH_OPTS=(-i "$KEY" -o StrictHostKeyChecking=accept-new -o ServerAliveInterval=30)

echo "=== [1/4] Checking SSH connectivity to ${REMOTE_USER}@${HOST} ==="
ssh "${SSH_OPTS[@]}" "${REMOTE_USER}@${HOST}" "echo 'Connected to' \$(hostname) '(' \$(uname -m) ')'"

if [ "$DO_BOOTSTRAP" -eq 1 ]; then
  echo "=== [2/4] Bootstrapping EC2 host (SKIP_DFV_BUILD=${SKIP_DFV}) ==="
  ssh "${SSH_OPTS[@]}" "${REMOTE_USER}@${HOST}" "mkdir -p ~/sbd_bootstrap"
  scp "${SSH_OPTS[@]}" "${SCRIPT_DIR}/01_bootstrap.sh" "${REMOTE_USER}@${HOST}:~/sbd_bootstrap/01_bootstrap.sh"
  ssh "${SSH_OPTS[@]}" "${REMOTE_USER}@${HOST}" \
    "SBD_WORK_ROOT='${WORK_ROOT}' BUCKET_PREFIX='${BUCKET_PREFIX:-sbd-study-a}' SKIP_DFV_BUILD=${SKIP_DFV} AUTO_SHUTDOWN_MIN='${AUTO_SHUTDOWN_MIN:-180}' bash ~/sbd_bootstrap/01_bootstrap.sh"
else
  echo "=== [2/4] Skipping bootstrap (pass --bootstrap on a fresh instance) ==="
fi

echo "=== [3/4] Running native sqlbenchdag on EC2 (${YAML_REL}) ==="
REMOTE_OUT=$(ssh "${SSH_OPTS[@]}" "${REMOTE_USER}@${HOST}" "bash -s" <<EOF
set -euo pipefail
source "${WORK_ROOT}/sbd_cloud/env.sh"
if [ -n "${BUCKET_PREFIX}" ]; then
  SUFFIX=\$(date -u +%Y%m%d%H%M)-\$(head -c 4 /dev/urandom | od -An -tx1 | tr -d ' \n')
  export SBD_STUDY_BUCKET="${BUCKET_PREFIX}-\${SUFFIX}"
  export SBD_BUCKET_PREFIX="${BUCKET_PREFIX}"
fi
export SBD_S3_BUCKET="\${SBD_STUDY_BUCKET}"
export SB_DATA_DIR="\${SBD_CLOUD_DIR}/sbd_data"
export SBD_BLUESKY_DIR="\${SBD_CLOUD_DIR}/datasets/bluesky"
export SBD_CLICKBENCH_DIR="\${SBD_CLOUD_DIR}/datasets/clickbench"
export UV_CACHE_DIR="\${SBD_WORK_ROOT:-/mnt/nvme}/uv-cache"
if [ -n "\${DFV_BIN:-}" ]; then
  export SB_DFV_BIN="\${DFV_BIN}"
fi
mkdir -p "\$SB_DATA_DIR" "\$SBD_BLUESKY_DIR" "\$SBD_CLICKBENCH_DIR" "\$UV_CACHE_DIR"

cd "\$SBD_REPO"
git fetch origin main --quiet
git checkout main --quiet
git pull --ff-only origin main --quiet
uv sync --quiet

if [ -n "${PREPARE_DATASET}" ]; then
  if [ "${PREPARE_DATASET}" = "bluesky" ]; then
    uv run python cloud/ec2/prepare_datasets.py --dataset bluesky --out-dir "\$SBD_BLUESKY_DIR" 1>&2
  else
    uv run python cloud/ec2/prepare_datasets.py --dataset clickbench --out-dir "\$SBD_CLICKBENCH_DIR" 1>&2
  fi
fi

if ! aws s3api head-bucket --bucket "\$SBD_S3_BUCKET" 2>/dev/null; then
  aws s3 mb "s3://\$SBD_S3_BUCKET" --region "\$AWS_REGION" >/dev/null
fi

EXP_ID=\$(uv run python -c '
import sys, yaml
from sql_benchmarks.canonicalization import canonicalize
from sql_benchmarks.utils.hasher import generate_experiment_hash
cfg = canonicalize(yaml.safe_load(open(sys.argv[1], encoding="utf-8")))
print(generate_experiment_hash(cfg, "."))
' "${YAML_REL}")

uv run sqlbenchdag run "${YAML_REL}" ${RUN_FLAGS} 1>&2
if [ "${DO_PILOT}" -eq 1 ]; then
  echo "SBD_CAPSULE_ID=\${EXP_ID}_pilot"
else
  echo "SBD_CAPSULE_ID=\$EXP_ID"
fi
echo "SBD_REMOTE_REPO=\$SBD_REPO"
echo "SBD_ACTIVE_BUCKET=\$SBD_S3_BUCKET"
EOF
)

CAPSULE_ID=$(printf '%s\n' "$REMOTE_OUT" | awk -F= '/^SBD_CAPSULE_ID=/{print $2}' | tail -n 1)
REMOTE_REPO=$(printf '%s\n' "$REMOTE_OUT" | awk -F= '/^SBD_REMOTE_REPO=/{print $2}' | tail -n 1)
ACTIVE_BUCKET=$(printf '%s\n' "$REMOTE_OUT" | awk -F= '/^SBD_ACTIVE_BUCKET=/{print $2}' | tail -n 1)
if [ -z "$CAPSULE_ID" ] || [ -z "$REMOTE_REPO" ]; then
  echo "ERROR: Could not determine remote capsule ID or repo path." >&2
  exit 1
fi

echo "=== [4/4] Pulling sealed capsule ${CAPSULE_ID} back locally & verifying ==="
mkdir -p "$LOCAL_OUT_BASE"
rm -rf "${LOCAL_OUT_BASE:?}/${CAPSULE_ID}"
scp -r "${SSH_OPTS[@]}" \
  "${REMOTE_USER}@${HOST}:${REMOTE_REPO}/sql_benchmarks/experiments/results/${CAPSULE_ID}" \
  "${LOCAL_OUT_BASE}/${CAPSULE_ID}"

if [ "$DO_PILOT" -eq 0 ]; then
  if command -v uv >/dev/null 2>&1; then
    uv run sqlbenchdag verify "${LOCAL_OUT_BASE}/${CAPSULE_ID}"
  else
    python3 -m sql_benchmarks.cli verify "${LOCAL_OUT_BASE}/${CAPSULE_ID}"
  fi
else
  echo "[PILOT] Non-sealing pilot report pulled to ${LOCAL_OUT_BASE}/${CAPSULE_ID}/pilot_report.json"
fi

if [ "$DO_TEARDOWN" -eq 1 ]; then
  echo "=== [Teardown] Deleting temporary S3 bucket s3://${ACTIVE_BUCKET} on EC2 ==="
  ssh "${SSH_OPTS[@]}" "${REMOTE_USER}@${HOST}" "bash -s" <<EOF
set -euo pipefail
source "${WORK_ROOT}/sbd_cloud/env.sh"
aws s3 rb "s3://${ACTIVE_BUCKET}" --force
echo "Remaining matching buckets:"
aws s3 ls | grep -E "\${SBD_BUCKET_PREFIX:-sbd-study}" || echo "  (none — \$0.00 S3 storage)"
EOF
fi

echo ""
echo "=== DONE: Verified capsule at ${LOCAL_OUT_BASE}/${CAPSULE_ID} ==="
echo "  README:   ${LOCAL_OUT_BASE}/${CAPSULE_ID}/README.md"
echo "  Cube:     ${LOCAL_OUT_BASE}/${CAPSULE_ID}/cube.json"
echo "  Explain:  ${LOCAL_OUT_BASE}/${CAPSULE_ID}/explain/"
