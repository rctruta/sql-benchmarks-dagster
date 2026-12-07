"""Shared validated HTTP client for skills CLI scripts."""
import os
import re
from urllib.parse import urlparse

import httpx

API_BASE = os.getenv("SB_API_BASE", "http://localhost:8000").rstrip("/")
_PARSED = urlparse(API_BASE)
ALLOWED_HOSTS = frozenset(
    h for h in ("localhost", "127.0.0.1", "::1", _PARSED.hostname) if h
)
_SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9._-]+$")


def safe_segment(value: str, label: str = "segment") -> str:
    if not value or ".." in value or not _SAFE_SEGMENT.match(value):
        raise ValueError(f"Invalid {label}: {value!r}")
    return value


def api_get(path: str, params=None, timeout: float = 30.0) -> dict:
    url = f"{API_BASE}{path}"
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or parsed.hostname not in ALLOWED_HOSTS:
        raise ValueError(f"Disallowed API URL: {url!r}")
    return httpx.get(url, params=params, timeout=timeout).json()


def api_post(path: str, payload: dict, timeout: float = 30.0) -> dict:
    url = f"{API_BASE}{path}"
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or parsed.hostname not in ALLOWED_HOSTS:
        raise ValueError(f"Disallowed API URL: {url!r}")
    return httpx.post(url, json=payload, timeout=timeout).json()
