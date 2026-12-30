#!/usr/bin/env bash
# 04_teardown.sh — Delete temporary S3 bucket and terminate the EC2 instance ($0.00 recurring).
set -euo pipefail

ENV_FILE="${1:-/mnt/nvme/sbd_cloud/env.sh}"
if [ ! -f "$ENV_FILE" ]; then
  echo "ERROR: Environment file not found: ${ENV_FILE}" >&2
  exit 1
fi
# shellcheck disable=SC1090
source "$ENV_FILE"

AUTO_CONFIRM="${2:-}"
if [ "$AUTO_CONFIRM" != "--yes" ]; then
  echo "=== sqlbenchdag EC2 Teardown ==="
  echo "Confirm you have already copied your sealed capsule tarball(s) off this instance."
  read -r -p "Type 'yes' to delete s3://${SBD_STUDY_BUCKET} and TERMINATE this EC2 instance: " confirm
  if [ "$confirm" != "yes" ]; then
    echo "Aborted. Nothing was deleted."
    exit 1
  fi
fi

echo "Deleting temporary bucket s3://${SBD_STUDY_BUCKET} ..."
aws s3 rb "s3://${SBD_STUDY_BUCKET}" --force --region "${AWS_REGION}" || true

echo "Checking remaining sbd-study-* buckets:"
aws s3 ls | grep "sbd-study-" || echo "  (none — \$0.00 S3 storage)"

echo "Shutting down EC2 instance (with Shutdown behavior = Terminate -> \$0.00 compute)..."
sudo shutdown -h now
