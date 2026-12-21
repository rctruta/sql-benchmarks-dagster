"""Zero-dependency loopback HTTP/1.1 + S3-compatible Range-Read Object Store proxy.

Serves staged local benchmark files (Parquet, Lance datasets, etc.) over
`http://127.0.0.1:<ephemeral_port>` with configurable cloud-realistic latency,
per-connection bandwidth throttling, concurrency limits, and exact wire-level
telemetry (`http_requests`, `http_head_requests`, `http_range_requests`,
`http_list_requests`, `http_bytes_transferred`, `simulated_network_seconds`).

Cloud latency profiles are anchored to Apache DataFusion's Oct 2026 S3/GCS
measurements (`benchmarks/src/util/simulated_object_store.rs`), generalized
across engines (Apache DataFusion, DuckDB `httpfs`, Lance `s3://`).

Security invariants:
  - Binds strictly to `127.0.0.1` on an ephemeral OS port (`0`).
  - Strictly read-only (`HEAD` and `GET` only; write verbs return `405`).
  - Enforces `realpath` root containment (`os.path.commonpath`) on every key.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import datetime
import email.utils
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import re
import secrets
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse
from xml.sax.saxutils import escape as xml_escape

DEFAULT_BUCKET = "bench"
DEFAULT_MAX_CONNECTIONS = 128
DEFAULT_LIST_PAGE_SIZE = 1000
_CHUNK_BYTES = 64 * 1024

_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_LOOPBACK_URL_RE = re.compile(r"^http://127\.0\.0\.1:(\d{1,5})$")

# Named cloud object-store latency & bandwidth profiles.
# S3/GCS baselines match apache/datafusion benchmarks/src/util/simulated_object_store.rs.
OBJECT_STORE_PROFILES: Dict[str, Dict[str, float]] = {
    "local_zero": {
        "get_ttfb_ms": 0.0,
        "head_ttfb_ms": 0.0,
        "list_ttfb_ms": 0.0,
        "bandwidth_mbps": 0.0,  # 0 = unthrottled transfer
    },
    "s3": {
        "get_ttfb_ms": 24.0,
        "head_ttfb_ms": 11.0,
        "list_ttfb_ms": 50.0,
        "bandwidth_mbps": 100.0,
    },
    "gcs": {
        "get_ttfb_ms": 75.0,
        "head_ttfb_ms": 18.0,
        "list_ttfb_ms": 83.0,
        "bandwidth_mbps": 80.0,
    },
    "s3_gcs_mix": {
        "get_ttfb_ms": 50.0,
        "head_ttfb_ms": 15.0,
        "list_ttfb_ms": 65.0,
        "bandwidth_mbps": 90.0,
    },
    "wan_edge": {
        "get_ttfb_ms": 120.0,
        "head_ttfb_ms": 60.0,
        "list_ttfb_ms": 150.0,
        "bandwidth_mbps": 25.0,
    },
}

OBJECT_STORE_CONFIG_KEYS = frozenset(
    {
        "profile",
        "rtt_ms",
        "head_rtt_ms",
        "list_rtt_ms",
        "bandwidth_mbps",
        "max_connections",
        "list_page_size",
        "jitter_ms",
        "seed",
        "bucket",
    }
)


def validate_loopback_proxy_url(url: str) -> str:
    """Validate that a proxy URL targets strictly `http://127.0.0.1:<port>`."""
    if not isinstance(url, str):
        raise ValueError(f"object_store_url must be a string, got {url!r}")
    cleaned = url.strip().rstrip("/")
    match = _LOOPBACK_URL_RE.fullmatch(cleaned)
    if not match:
        raise ValueError(
            f"Refusing non-loopback object_store_url {url!r}; "
            "only http://127.0.0.1:<port> is permitted."
        )
    port = int(match.group(1))
    if port < 1 or port > 65535:
        raise ValueError(f"Invalid loopback proxy port: {port}")
    return cleaned


@dataclass(frozen=True)
class ObjectStoreProxyConfig:
    """Validated runtime configuration for `SimulatedObjectStoreProxy`."""

    profile: str = "s3"
    get_ttfb_ms: float = 24.0
    head_ttfb_ms: float = 11.0
    list_ttfb_ms: float = 50.0
    bandwidth_mbps: float = 100.0
    max_connections: int = DEFAULT_MAX_CONNECTIONS
    list_page_size: int = DEFAULT_LIST_PAGE_SIZE
    jitter_ms: float = 0.0
    seed: int = 42
    bucket: str = DEFAULT_BUCKET

    @classmethod
    def from_dict(cls, raw: Optional[Dict[str, Any]]) -> "ObjectStoreProxyConfig":
        cfg = dict(raw or {})
        unknown = set(cfg.keys()) - OBJECT_STORE_CONFIG_KEYS
        if unknown:
            raise ValueError(
                f"Unknown object_store config key(s) {sorted(unknown)}. "
                f"Allowed: {sorted(OBJECT_STORE_CONFIG_KEYS)}"
            )

        profile = str(cfg.get("profile", "s3")).strip().lower()
        if profile not in OBJECT_STORE_PROFILES:
            raise ValueError(
                f"Unknown object_store profile {profile!r}. "
                f"Allowed: {sorted(OBJECT_STORE_PROFILES)}"
            )
        base = OBJECT_STORE_PROFILES[profile]

        def _nonneg_float(key: str, default: float) -> float:
            val = cfg.get(key, default)
            if isinstance(val, bool) or not isinstance(val, (int, float)) or val < 0:
                raise ValueError(f"object_store.{key} must be a non-negative number, got {val!r}")
            return float(val)

        def _pos_int(key: str, default: int) -> int:
            val = cfg.get(key, default)
            if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
                raise ValueError(f"object_store.{key} must be a positive integer, got {val!r}")
            return int(val)

        if "rtt_ms" in cfg:
            get_ms = _nonneg_float("rtt_ms", base["get_ttfb_ms"])
            head_ms = _nonneg_float("head_rtt_ms", get_ms * 0.5)
            list_ms = _nonneg_float("list_rtt_ms", get_ms * 1.5)
        else:
            get_ms = base["get_ttfb_ms"]
            head_ms = _nonneg_float("head_rtt_ms", base["head_ttfb_ms"])
            list_ms = _nonneg_float("list_rtt_ms", base["list_ttfb_ms"])

        bw = _nonneg_float("bandwidth_mbps", base["bandwidth_mbps"])
        max_conn = _pos_int("max_connections", DEFAULT_MAX_CONNECTIONS)
        page_size = _pos_int("list_page_size", DEFAULT_LIST_PAGE_SIZE)
        jitter = _nonneg_float("jitter_ms", 0.0)

        seed_val = cfg.get("seed", 42)
        if isinstance(seed_val, bool) or not isinstance(seed_val, int):
            raise ValueError(f"object_store.seed must be an integer, got {seed_val!r}")

        bucket = str(cfg.get("bucket", DEFAULT_BUCKET)).strip()
        if not bucket or not re.fullmatch(r"[A-Za-z0-9._-]+", bucket):
            raise ValueError(f"Invalid object_store.bucket {bucket!r}")

        return cls(
            profile=profile,
            get_ttfb_ms=get_ms,
            head_ttfb_ms=head_ms,
            list_ttfb_ms=list_ms,
            bandwidth_mbps=bw,
            max_connections=max_conn,
            list_page_size=page_size,
            jitter_ms=jitter,
            seed=seed_val,
            bucket=bucket,
        )


def parse_byte_range(header_value: str, total_size: int) -> Tuple[Optional[Tuple[int, int]], bool]:
    """Parse an RFC 9110 single byte-range header.

    Returns `(range_tuple, is_satisfiable)`:
      - `((start, end), True)` for a valid single byte range (inclusive).
      - `(None, True)` for multi-range headers (fallback to full 200 OK).
      - `(None, False)` for invalid or unsatisfiable ranges (caller sends 416).
    """
    value = (header_value or "").strip()
    if "," in value:
        return None, True
    match = _RANGE_RE.fullmatch(value)
    if not match:
        return None, False
    start_s, end_s = match.group(1), match.group(2)
    if not start_s and not end_s:
        return None, False
    if total_size <= 0:
        return None, False

    if not start_s:
        # Suffix range: bytes=-N (last N bytes)
        suffix = int(end_s)
        if suffix <= 0:
            return None, False
        start = max(0, total_size - suffix)
        end = total_size - 1
        return (start, end), True

    start = int(start_s)
    if start >= total_size:
        return None, False
    if not end_s:
        end = total_size - 1
    else:
        end = min(int(end_s), total_size - 1)
    if end < start:
        return None, False
    return (start, end), True


def _resolve_contained_path(root_real: str, rel_key: str) -> Optional[str]:
    """Resolve `rel_key` strictly inside `root_real`, returning None on traversal."""
    if "\x00" in rel_key:
        return None
    parts = [p for p in rel_key.split("/") if p]
    if any(p in (".", "..") for p in parts):
        return None
    candidate = os.path.realpath(os.path.join(root_real, *parts))
    try:
        if os.path.commonpath([root_real, candidate]) != root_real:
            return None
    except ValueError:
        return None
    return candidate


def _format_iso_mtime(mtime: float) -> str:
    return datetime.datetime.fromtimestamp(mtime, tz=datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.000Z"
    )


def _format_etag(size: int, mtime_ns: int) -> str:
    digest = hashlib.sha256(f"{size}:{mtime_ns}".encode("utf-8")).hexdigest()[:32]
    return f'"{digest}"'


class _ProxyState:
    """Thread-safe shared state for HTTP handler instances."""

    def __init__(self, root_dir: str, config: ObjectStoreProxyConfig) -> None:
        self.root_real = os.path.realpath(root_dir)
        self.config = config
        self.semaphore = threading.BoundedSemaphore(config.max_connections)
        self._lock = threading.Lock()
        self._jitter_counter = 0
        self.reset_metrics()

    def reset_metrics(self) -> None:
        with self._lock:
            self.http_requests = 0
            self.http_head_requests = 0
            self.http_range_requests = 0
            self.http_full_get_requests = 0
            self.http_list_requests = 0
            self.http_bytes_transferred = 0
            self.simulated_network_seconds = 0.0

    def snapshot_metrics(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "http_requests": self.http_requests,
                "http_head_requests": self.http_head_requests,
                "http_range_requests": self.http_range_requests,
                "http_full_get_requests": self.http_full_get_requests,
                "http_list_requests": self.http_list_requests,
                "http_bytes_transferred": self.http_bytes_transferred,
                "simulated_network_seconds": round(self.simulated_network_seconds, 6),
                "proxy_profile": self.config.profile,
                "proxy_rtt_ms": self.config.get_ttfb_ms,
                "proxy_bandwidth_mbps": self.config.bandwidth_mbps,
            }

    def sample_delay_seconds(self, base_ms: float) -> float:
        if base_ms <= 0.0 and self.config.jitter_ms <= 0.0:
            return 0.0
        jitter = 0.0
        if self.config.jitter_ms > 0.0:
            with self._lock:
                seq = self._jitter_counter
                self._jitter_counter += 1
            digest = hashlib.sha256(f"{self.config.seed}:{seq}".encode("utf-8")).digest()
            unit = int.from_bytes(digest[:8], "big") / float(1 << 64)
            jitter = (2.0 * unit - 1.0) * self.config.jitter_ms
        return max(0.0, (base_ms + jitter) / 1000.0)

    def transfer_delay_seconds(self, num_bytes: int) -> float:
        if num_bytes <= 0 or self.config.bandwidth_mbps <= 0.0:
            return 0.0
        bytes_per_sec = self.config.bandwidth_mbps * 1024.0 * 1024.0
        return num_bytes / bytes_per_sec

    def record(
        self,
        *,
        kind: str,
        bytes_sent: int = 0,
        sim_seconds: float = 0.0,
    ) -> None:
        with self._lock:
            self.http_requests += 1
            if kind == "head":
                self.http_head_requests += 1
            elif kind == "range_get":
                self.http_range_requests += 1
            elif kind == "full_get":
                self.http_full_get_requests += 1
            elif kind == "list":
                self.http_list_requests += 1
            self.http_bytes_transferred += bytes_sent
            self.simulated_network_seconds += sim_seconds

    def list_objects(
        self,
        prefix: str,
        delimiter: str,
        max_keys: int,
        continuation_token: str,
    ) -> Tuple[List[Tuple[str, int, float, int]], List[str], bool, Optional[str]]:
        """Enumerate files under `root_real` matching S3 `ListObjectsV2` semantics."""
        norm_prefix = prefix.lstrip("/")
        entries: List[Tuple[str, int, float, int]] = []
        common_prefixes_set: set[str] = set()

        for dirpath, dirnames, filenames in os.walk(self.root_real):
            dirnames.sort()
            rel_dir = os.path.relpath(dirpath, self.root_real)
            rel_prefix = "" if rel_dir == "." else rel_dir.replace(os.sep, "/") + "/"
            for fname in sorted(filenames):
                key = f"{rel_prefix}{fname}"
                if norm_prefix and not key.startswith(norm_prefix):
                    continue
                if delimiter:
                    rest = key[len(norm_prefix) :]
                    delim_idx = rest.find(delimiter)
                    if delim_idx != -1:
                        common_prefixes_set.add(norm_prefix + rest[: delim_idx + len(delimiter)])
                        continue
                full_path = os.path.join(dirpath, fname)
                try:
                    st = os.stat(full_path)
                except OSError:
                    continue
                entries.append((key, int(st.st_size), float(st.st_mtime), int(st.st_mtime_ns)))

        entries.sort(key=lambda item: item[0])
        common_prefixes = sorted(common_prefixes_set)

        page_limit = min(max(1, max_keys), self.config.list_page_size)
        offset = 0
        if continuation_token:
            try:
                offset = max(0, int(continuation_token))
            except ValueError:
                offset = 0

        page = entries[offset : offset + page_limit]
        is_truncated = (offset + page_limit) < len(entries)
        next_token = str(offset + page_limit) if is_truncated else None
        return page, common_prefixes, is_truncated, next_token


def _make_handler(state: _ProxyState) -> type[BaseHTTPRequestHandler]:
    bucket = state.config.bucket

    class _SimulatedObjectStoreHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return None

        def _strip_bucket(self, raw_path: str) -> Tuple[str, bool]:
            """Strip optional leading `/<bucket>/` prefix. Returns `(rel_key, is_bucket_root)`."""
            cleaned = unquote(raw_path).lstrip("/")
            if cleaned == bucket or cleaned == f"{bucket}/":
                return "", True
            prefix = f"{bucket}/"
            if cleaned.startswith(prefix):
                return cleaned[len(prefix) :], False
            return cleaned, cleaned == ""

        def _send_bytes(
            self,
            status: int,
            body: bytes,
            content_type: str = "application/octet-stream",
            extra_headers: Optional[Dict[str, str]] = None,
            send_body: bool = True,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Accept-Ranges", "bytes")
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if send_body and body:
                self.wfile.write(body)

        def _send_s3_not_found(self, key: str, head_only: bool = False) -> None:
            xml_body = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                f"<Error><Code>NoSuchKey</Code><Key>{xml_escape(key)}</Key></Error>"
            ).encode("utf-8")
            self._send_bytes(
                404,
                xml_body,
                content_type="application/xml",
                send_body=not head_only,
            )

        def _handle_list(self, query: Dict[str, List[str]]) -> None:
            delay_s = state.sample_delay_seconds(state.config.list_ttfb_ms)
            if delay_s > 0.0:
                time.sleep(delay_s)

            prefix = (query.get("prefix") or [""])[0]
            delimiter = (query.get("delimiter") or [""])[0]
            token = (query.get("continuation-token") or [""])[0]
            try:
                max_keys = int((query.get("max-keys") or [str(state.config.list_page_size)])[0])
            except ValueError:
                max_keys = state.config.list_page_size

            page, common_prefixes, is_truncated, next_token = state.list_objects(
                prefix=prefix,
                delimiter=delimiter,
                max_keys=max_keys,
                continuation_token=token,
            )

            parts = [
                '<?xml version="1.0" encoding="UTF-8"?>',
                '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">',
                f"<Name>{xml_escape(bucket)}</Name>",
                f"<Prefix>{xml_escape(prefix)}</Prefix>",
                f"<KeyCount>{len(page) + len(common_prefixes)}</KeyCount>",
                f"<MaxKeys>{min(max(1, max_keys), state.config.list_page_size)}</MaxKeys>",
                f"<IsTruncated>{'true' if is_truncated else 'false'}</IsTruncated>",
            ]
            if next_token is not None:
                parts.append(f"<NextContinuationToken>{xml_escape(next_token)}</NextContinuationToken>")
            for key, size, mtime, mtime_ns in page:
                parts.append(
                    "<Contents>"
                    f"<Key>{xml_escape(key)}</Key>"
                    f"<LastModified>{_format_iso_mtime(mtime)}</LastModified>"
                    f"<ETag>{xml_escape(_format_etag(size, mtime_ns))}</ETag>"
                    f"<Size>{size}</Size>"
                    "<StorageClass>STANDARD</StorageClass>"
                    "</Contents>"
                )
            for cp in common_prefixes:
                parts.append(f"<CommonPrefixes><Prefix>{xml_escape(cp)}</Prefix></CommonPrefixes>")
            parts.append("</ListBucketResult>")
            body = "".join(parts).encode("utf-8")

            bw_s = state.transfer_delay_seconds(len(body))
            if bw_s > 0.0:
                time.sleep(bw_s)

            state.record(kind="list", bytes_sent=len(body), sim_seconds=delay_s + bw_s)
            self._send_bytes(200, body, content_type="application/xml")

        def _handle_object(self, head_only: bool) -> None:
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query, keep_blank_values=True)
            rel_key, is_bucket_root = self._strip_bucket(parsed.path)

            if not head_only and (
                "list-type" in query
                or (is_bucket_root and ("prefix" in query or "delimiter" in query or parsed.query == ""))
            ):
                self._handle_list(query)
                return

            if not rel_key:
                self._send_s3_not_found(rel_key, head_only=head_only)
                return

            target = _resolve_contained_path(state.root_real, rel_key)
            if target is None:
                self._send_bytes(403, b"Forbidden", content_type="text/plain", send_body=not head_only)
                return

            if head_only:
                delay_s = state.sample_delay_seconds(state.config.head_ttfb_ms)
                if delay_s > 0.0:
                    time.sleep(delay_s)
                try:
                    with open(target, "rb") as fh:
                        st = os.fstat(fh.fileno())
                except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
                    state.record(kind="head", bytes_sent=0, sim_seconds=delay_s)
                    self._send_s3_not_found(rel_key, head_only=True)
                    return

                state.record(kind="head", bytes_sent=0, sim_seconds=delay_s)
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(st.st_size))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("ETag", _format_etag(st.st_size, st.st_mtime_ns))
                self.send_header("Last-Modified", email.utils.formatdate(st.st_mtime, usegmt=True))
                self.end_headers()
                return

            # GET object (full or byte-range)
            delay_s = state.sample_delay_seconds(state.config.get_ttfb_ms)
            if delay_s > 0.0:
                time.sleep(delay_s)

            try:
                fh = open(target, "rb")  # noqa: SIM115 — closed in try/finally below
            except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
                state.record(kind="full_get", bytes_sent=0, sim_seconds=delay_s)
                self._send_s3_not_found(rel_key, head_only=False)
                return

            try:
                st = os.fstat(fh.fileno())
                total_size = int(st.st_size)
                etag = _format_etag(total_size, st.st_mtime_ns)
                last_mod = email.utils.formatdate(st.st_mtime, usegmt=True)
                range_hdr = self.headers.get("Range")

                if range_hdr:
                    byte_range, satisfiable = parse_byte_range(range_hdr, total_size)
                    if not satisfiable:
                        state.record(kind="range_get", bytes_sent=0, sim_seconds=delay_s)
                        self._send_bytes(
                            416,
                            b"",
                            extra_headers={"Content-Range": f"bytes */{total_size}"},
                        )
                        return
                else:
                    byte_range = None

                if byte_range is not None:
                    start, end = byte_range
                    length = end - start + 1
                    bw_s = state.transfer_delay_seconds(length)
                    if bw_s > 0.0:
                        time.sleep(bw_s)
                    state.record(kind="range_get", bytes_sent=length, sim_seconds=delay_s + bw_s)
                    self.send_response(206)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Range", f"bytes {start}-{end}/{total_size}")
                    self.send_header("Content-Length", str(length))
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("ETag", etag)
                    self.send_header("Last-Modified", last_mod)
                    self.end_headers()
                    fh.seek(start)
                    remaining = length
                    try:
                        while remaining > 0:
                            chunk = fh.read(min(_CHUNK_BYTES, remaining))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            remaining -= len(chunk)
                    except (BrokenPipeError, ConnectionResetError):
                        return
                else:
                    bw_s = state.transfer_delay_seconds(total_size)
                    if bw_s > 0.0:
                        time.sleep(bw_s)
                    state.record(kind="full_get", bytes_sent=total_size, sim_seconds=delay_s + bw_s)
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(total_size))
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("ETag", etag)
                    self.send_header("Last-Modified", last_mod)
                    self.end_headers()
                    try:
                        while True:
                            chunk = fh.read(_CHUNK_BYTES)
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                    except (BrokenPipeError, ConnectionResetError):
                        return
            finally:
                fh.close()

        def do_HEAD(self) -> None:  # noqa: N802
            with state.semaphore:
                self._handle_object(head_only=True)

        def do_GET(self) -> None:  # noqa: N802
            with state.semaphore:
                self._handle_object(head_only=False)

        def do_PUT(self) -> None:  # noqa: N802
            self._send_bytes(405, b"Method Not Allowed", content_type="text/plain")

        def do_POST(self) -> None:  # noqa: N802
            self._send_bytes(405, b"Method Not Allowed", content_type="text/plain")

        def do_DELETE(self) -> None:  # noqa: N802
            self._send_bytes(405, b"Method Not Allowed", content_type="text/plain")

    return _SimulatedObjectStoreHandler


class _HighBacklogThreadingHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer with a larger TCP listen backlog for concurrent Range GET bursts."""

    request_queue_size = 128
    daemon_threads = True


class SimulatedObjectStoreProxy:
    """Managed loopback HTTP/1.1 + S3 Range-Read proxy serving a local root directory."""

    def __init__(
        self,
        root_dir: str,
        config: Optional[ObjectStoreProxyConfig | Dict[str, Any]] = None,
    ) -> None:
        if isinstance(config, ObjectStoreProxyConfig):
            self.config = config
        else:
            self.config = ObjectStoreProxyConfig.from_dict(config)
        self.root_dir = os.path.realpath(root_dir)
        self._ephemeral_token = secrets.token_hex(16)
        self._state = _ProxyState(self.root_dir, self.config)
        self._server: Optional[_HighBacklogThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def port(self) -> int:
        if self._server is None:
            raise RuntimeError("SimulatedObjectStoreProxy is not started")
        return int(self._server.server_address[1])

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def key_for_path(self, local_path: str) -> str:
        """Convert a local path inside `root_dir` into its POSIX object key."""
        real = os.path.realpath(local_path)
        if os.path.commonpath([self.root_dir, real]) != self.root_dir:
            raise ValueError(f"Path {local_path!r} lies outside proxy root {self.root_dir!r}")
        rel = os.path.relpath(real, self.root_dir)
        return rel.replace(os.sep, "/")

    def http_url_for(self, local_path: str) -> str:
        return f"{self.base_url}/{self.key_for_path(local_path)}"

    def s3_uri_for(self, local_path: str) -> str:
        return f"s3://{self.config.bucket}/{self.key_for_path(local_path)}"

    def start(self) -> "SimulatedObjectStoreProxy":
        if self._server is not None:
            return self
        handler_cls = _make_handler(self._state)
        self._server = _HighBacklogThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
            name="sbd-object-store-proxy",
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None

    def reset_metrics(self) -> None:
        self._state.reset_metrics()

    def snapshot_metrics(self) -> Dict[str, Any]:
        return self._state.snapshot_metrics()

    @contextmanager
    def activate_env(self):
        """Temporarily export loopback proxy env vars for engine subprocess workers."""
        keys = (
            "SB_OBJECT_STORE_URL",
            "SB_OBJECT_STORE_ROOT",
            "SB_OBJECT_STORE_BUCKET",
            "SB_OBJECT_STORE_TOKEN",
            "AWS_EC2_METADATA_DISABLED",
        )
        previous = {k: os.environ.get(k) for k in keys}
        os.environ["SB_OBJECT_STORE_URL"] = self.base_url
        os.environ["SB_OBJECT_STORE_ROOT"] = self.root_dir
        os.environ["SB_OBJECT_STORE_BUCKET"] = self.config.bucket
        os.environ["SB_OBJECT_STORE_TOKEN"] = self._ephemeral_token
        os.environ["AWS_EC2_METADATA_DISABLED"] = "true"
        try:
            yield self
        finally:
            for k, old in previous.items():
                if old is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = old

    def __enter__(self) -> "SimulatedObjectStoreProxy":
        return self.start()

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        self.stop()
