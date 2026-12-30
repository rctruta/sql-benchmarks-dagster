"""Real cloud S3 object-store context and strict YAML validation for sqlbenchdag.

Extends `execution.engine_params.object_store` (and matrix `object_store.*`) with
two additional modes alongside the existing loopback `simulated` proxy:
  - `mode: "local"`     -> direct local NVMe/SSD reads (no proxy, no S3)
  - `mode: "simulated"` -> local loopback `SimulatedObjectStoreProxy` (default)
  - `mode: "s3"`        -> real cloud S3 bucket (`s3://<bucket>/<prefix>/...`)

Security invariants:
  - Credentials NEVER appear in YAML configs; keys such as `access_key`,
    `secret_key`, or `session_token` are rejected at validation time.
  - Bucket names, regions, and key prefixes are strictly validated.
  - Local path mapping enforces `realpath` containment via `startswith(root + os.sep)`.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import json
import logging
import os
import re
import subprocess
from typing import Any, Dict, Iterator, Optional

from .cloud_bench import probe_s3_head_rtt_ms

logger = logging.getLogger("dagster")

ALLOWED_STORAGE_MODES = frozenset({"local", "simulated", "s3"})
ALLOWED_CACHE_MODES = frozenset({"cold_process", "cold_os", "warm"})
ALLOWED_PARITY_MODES = frozenset({"row_and_value", "row_count", "off"})

FORBIDDEN_CREDENTIAL_KEYS = frozenset(
    {
        "access_key",
        "access_key_id",
        "aws_access_key_id",
        "secret_key",
        "secret_access_key",
        "aws_secret_access_key",
        "session_token",
        "aws_session_token",
        "token",
    }
)

CLOUD_S3_CONFIG_KEYS = frozenset(
    {
        "mode",
        "bucket",
        "prefix",
        "region",
        "auto_upload",
    }
)

_S3_BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
_AWS_REGION_RE = re.compile(r"^[a-z]{2}-[a-z]+-\d+$")
_SAFE_PREFIX_SEG_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_ENV_PLACEHOLDER_RE = re.compile(r"^\$\{[A-Z_][A-Z0-9_]*\}$")


def validate_s3_bucket(bucket: str, *, allow_env_placeholder: bool = False) -> str:
    """Validate an S3 bucket name (or `${ENV_VAR}` placeholder at static-validation time)."""
    if not isinstance(bucket, str) or not bucket.strip():
        raise ValueError("object_store.bucket must be a non-empty string for mode='s3'.")
    cleaned = bucket.strip()
    if allow_env_placeholder and _ENV_PLACEHOLDER_RE.fullmatch(cleaned):
        return cleaned
    if not _S3_BUCKET_RE.fullmatch(cleaned) or ".." in cleaned:
        raise ValueError(
            f"Invalid S3 bucket name {bucket!r}; expected lowercase DNS-compliant bucket name."
        )
    return cleaned


def validate_aws_region(region: str) -> str:
    """Validate an AWS region string such as 'us-east-1'."""
    if not isinstance(region, str) or not _AWS_REGION_RE.fullmatch(region.strip()):
        raise ValueError(f"Invalid AWS region {region!r}; expected e.g. 'us-east-1'.")
    return region.strip()


def validate_s3_prefix(prefix: str) -> str:
    """Validate an optional S3 key prefix (no leading/trailing slash or traversal)."""
    if not isinstance(prefix, str):
        raise ValueError(f"object_store.prefix must be a string, got {prefix!r}")
    cleaned = prefix.strip().strip("/")
    if not cleaned:
        return ""
    for seg in cleaned.split("/"):
        if seg in ("", ".", "..") or not _SAFE_PREFIX_SEG_RE.fullmatch(seg):
            raise ValueError(f"Unsafe S3 prefix segment {seg!r} in prefix {prefix!r}")
    return cleaned


def resolve_local_path_to_s3_uri(
    local_path: str,
    root_dir: str,
    bucket: str,
    prefix: str = "",
) -> str:
    """Map a local staged path under `root_dir` to `s3://<bucket>/[prefix/]<rel>`."""
    root_real = os.path.realpath(root_dir)
    target_real = os.path.realpath(local_path)
    if target_real != root_real and not target_real.startswith(root_real + os.sep):
        raise ValueError(
            f"Path {local_path!r} lies outside object-store root {root_real!r}."
        )
    rel = os.path.relpath(target_real, root_real).replace(os.sep, "/").lstrip("/")
    if not rel or rel == ".":
        raise ValueError(f"Path {local_path!r} resolves to root directory, not an object key.")
    clean_prefix = validate_s3_prefix(prefix) if prefix else ""
    key = f"{clean_prefix}/{rel}" if clean_prefix else rel
    return f"s3://{bucket}/{key}"


@dataclass(frozen=True)
class CloudS3Config:
    """Validated real cloud S3 configuration."""

    bucket: str
    region: str = "us-east-1"
    prefix: str = ""
    auto_upload: bool = True

    @classmethod
    def from_dict(
        cls,
        raw: Optional[Dict[str, Any]],
        *,
        allow_env_placeholder: bool = False,
    ) -> "CloudS3Config":
        cfg = dict(raw or {})
        forbidden = {k.lower() for k in cfg} & FORBIDDEN_CREDENTIAL_KEYS
        if forbidden:
            raise ValueError(
                f"Refusing credential key(s) {sorted(forbidden)} in YAML config. "
                "Provide AWS credentials via IAM role or environment variables."
            )
        bucket_raw = cfg.get("bucket")
        if not bucket_raw:
            raise ValueError("object_store.bucket is required when mode='s3'.")
        bucket = validate_s3_bucket(
            str(bucket_raw), allow_env_placeholder=allow_env_placeholder
        )
        region = validate_aws_region(str(cfg.get("region", "us-east-1")))
        prefix = validate_s3_prefix(str(cfg.get("prefix", "")))
        auto_upload = cfg.get("auto_upload", True)
        if not isinstance(auto_upload, bool):
            raise ValueError(
                f"object_store.auto_upload must be a boolean, got {auto_upload!r}"
            )
        return cls(
            bucket=bucket,
            region=region,
            prefix=prefix,
            auto_upload=auto_upload,
        )

    def resolved(self) -> "CloudS3Config":
        """Expand `${ENV_VAR}` placeholders in bucket at runtime and re-validate."""
        expanded_bucket = os.path.expandvars(self.bucket)
        if "$" in expanded_bucket:
            raise ValueError(
                f"Unexpanded environment variable in object_store.bucket: {expanded_bucket!r}. "
                "Export the variable before running."
            )
        return CloudS3Config(
            bucket=validate_s3_bucket(expanded_bucket, allow_env_placeholder=False),
            region=self.region,
            prefix=self.prefix,
            auto_upload=self.auto_upload,
        )


def resolve_storage_mode(object_store_cfg: Optional[Dict[str, Any]]) -> str:
    """Return canonical storage mode ('local', 'simulated', or 's3') for an object_store dict."""
    if not isinstance(object_store_cfg, dict) or not object_store_cfg:
        return "local"
    raw_mode = object_store_cfg.get("mode")
    if raw_mode is None:
        # Backward compatibility: legacy object_store blocks without `mode` use loopback proxy.
        return "simulated"
    mode = str(raw_mode).strip().lower()
    if mode not in ALLOWED_STORAGE_MODES:
        raise ValueError(
            f"Unknown object_store.mode {raw_mode!r}. Allowed: {sorted(ALLOWED_STORAGE_MODES)}"
        )
    return mode


def _export_aws_credentials_if_missing(region: str) -> Dict[str, str]:
    """Export IMDS/profile AWS credentials via AWS CLI when not already in os.environ."""
    exported: Dict[str, str] = {
        "AWS_REGION": region,
        "AWS_DEFAULT_REGION": region,
    }
    if os.environ.get("AWS_ACCESS_KEY_ID") and os.environ.get("AWS_SECRET_ACCESS_KEY"):
        return exported
    try:
        res = subprocess.run(
            ["aws", "configure", "export-credentials", "--format", "env-no-export"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
    except (FileNotFoundError, subprocess.SubprocessError):
        return exported
    for line in res.stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            key = k.strip()
            if key in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
                exported[key] = v.strip()
    return exported


_AWS_SUBPROCESS_ENV_KEYS = (
    "PATH",
    "HOME",
    "USER",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_PROFILE",
    "AWS_CONFIG_FILE",
    "AWS_SHARED_CREDENTIALS_FILE",
    "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",
    "AWS_CONTAINER_CREDENTIALS_FULL_URI",
    "AWS_EC2_METADATA_DISABLED",
)


def _minimal_aws_env(region: str) -> Dict[str, str]:
    """Build a minimal allowlisted env dict for AWS CLI invocations (no parent secret leakage)."""
    env = {k: os.environ[k] for k in _AWS_SUBPROCESS_ENV_KEYS if k in os.environ}
    env["AWS_REGION"] = region
    env["AWS_DEFAULT_REGION"] = region
    return env


class RealS3ObjectStoreContext:
    """Runtime context configuring isolated workers to read from a real cloud S3 bucket."""

    def __init__(self, root_dir: str, config: CloudS3Config) -> None:
        self.root_dir = os.path.realpath(root_dir)
        self.config = config.resolved()
        self._uploaded: set[str] = set()
        self._head_rtt_ms: Optional[float] = None

    def __enter__(self) -> "RealS3ObjectStoreContext":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None

    def ensure_uploaded(self, local_path: str) -> str:
        """Ensure a local Parquet file or `.lance` directory exists at its S3 URI."""
        s3_uri = resolve_local_path_to_s3_uri(
            local_path, self.root_dir, self.config.bucket, self.config.prefix
        )
        if not self.config.auto_upload or s3_uri in self._uploaded:
            return s3_uri
        target_real = os.path.realpath(local_path)
        env = _minimal_aws_env(self.config.region)
        if os.path.isdir(target_real):
            # Skip redundant sync when a shared `.lance` dataset already has `_versions/` on S3
            versions_prefix = s3_uri.rstrip("/") + "/_versions/"
            ls_check = subprocess.run(
                ["aws", "s3", "ls", versions_prefix],
                env=env,
                capture_output=True,
                text=True,
            )
            if ls_check.returncode != 0 or not ls_check.stdout.strip():
                subprocess.run(
                    ["aws", "s3", "sync", "--only-show-errors", target_real, s3_uri],
                    env=env,
                    check=True,
                )
        else:
            key = s3_uri.split(f"s3://{self.config.bucket}/", 1)[1]
            head = subprocess.run(
                [
                    "aws",
                    "s3api",
                    "head-object",
                    "--bucket",
                    self.config.bucket,
                    "--key",
                    key,
                ],
                env=env,
                capture_output=True,
                text=True,
            )
            if head.returncode != 0:
                subprocess.run(
                    ["aws", "s3", "cp", "--only-show-errors", target_real, s3_uri],
                    env=env,
                    check=True,
                )
            if self._head_rtt_ms is None:
                try:
                    probe = probe_s3_head_rtt_ms(
                        self.config.bucket, key, region=self.config.region, reps=3
                    )
                    self._head_rtt_ms = float(probe["median_ms"])
                except Exception as exc:
                    logger.debug("S3 HEAD RTT probe skipped for s3://%s/%s: %s", self.config.bucket, key, exc)
        self._uploaded.add(s3_uri)
        return s3_uri

    def sync_partition_files(self, partition_key: str) -> list[str]:
        """Auto-upload staged Parquet files and Lance directories for `partition_key`."""
        if not self.config.auto_upload:
            return []
        uploaded: list[str] = []
        staging_dir = os.path.join(self.root_dir, "staging")
        if os.path.isdir(staging_dir):
            suffix = f"_{partition_key}.parquet"
            for entry in sorted(os.listdir(staging_dir)):
                if entry.endswith(suffix):
                    uploaded.append(self.ensure_uploaded(os.path.join(staging_dir, entry)))
        lance_dir = os.path.join(self.root_dir, "lance")
        if os.path.isdir(lance_dir):
            suffix_l = f"_{partition_key}.lance"
            for entry in sorted(os.listdir(lance_dir)):
                if entry.endswith(suffix_l):
                    uploaded.append(self.ensure_uploaded(os.path.join(lance_dir, entry)))
            # Also honor shared `.lance` dataset paths recorded in this partition's manifest
            manifest_path = os.path.join(lance_dir, f"tables_{partition_key}.json")
            try:
                with open(manifest_path, "r", encoding="utf-8") as fh:
                    manifest = json.load(fh)
            except (OSError, json.JSONDecodeError):
                manifest = {}
            if isinstance(manifest, dict):
                for ds_path in sorted(set(str(v) for v in manifest.values())):
                    if os.path.isdir(ds_path):
                        uploaded.append(self.ensure_uploaded(ds_path))
        return uploaded

    def reset_metrics(self) -> None:
        return None

    def snapshot_metrics(self) -> Dict[str, Any]:
        metrics: Dict[str, Any] = {
            "storage_mode": "s3",
            "s3_bucket": self.config.bucket,
            "s3_region": self.config.region,
        }
        if self._head_rtt_ms is not None:
            metrics["s3_head_rtt_ms"] = self._head_rtt_ms
        return metrics

    @contextmanager
    def activate_env(self) -> Iterator[None]:
        """Set real S3 env vars (and clear loopback proxy vars) for child workers."""
        updates = _export_aws_credentials_if_missing(self.config.region)
        updates.update(
            {
                "SB_CLOUD_S3_BUCKET": self.config.bucket,
                "SB_CLOUD_S3_PREFIX": self.config.prefix,
                "SB_CLOUD_S3_REGION": self.config.region,
                "SB_CLOUD_S3_ROOT": self.root_dir,
            }
        )
        clear_keys = (
            "SB_OBJECT_STORE_URL",
            "SB_OBJECT_STORE_ROOT",
            "SB_OBJECT_STORE_BUCKET",
            "SB_OBJECT_STORE_TOKEN",
        )
        saved: Dict[str, Optional[str]] = {}
        for k in (*updates.keys(), *clear_keys):
            saved[k] = os.environ.get(k)
        try:
            for k in clear_keys:
                os.environ.pop(k, None)
            for k, v in updates.items():
                os.environ[k] = v
            yield
        finally:
            for k, prev in saved.items():
                if prev is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = prev
