"""Thin repo-root shim for the standalone SQL Benchmarks MCP server.

Delegates directly to ``sql_benchmarks.mcp.server:main`` (which mounts the
FastAPI read surface in-process over ASGI — no separate REST server needed
for catalog, result, verification, or comparison tools).
"""
from sql_benchmarks.mcp.server import main, mcp  # noqa: F401

if __name__ == "__main__":
    main()
