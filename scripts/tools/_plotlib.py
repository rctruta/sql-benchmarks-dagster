"""Shared display metadata + paths for legacy figure tools (scripts/tools/plot_*.py).

Re-exports the canonical ``ENGINE_DISPLAY``, ``engine_style``, and ``bench_string``
from :mod:`sql_benchmarks.plotting` so the package and scripts share one single
source of truth.
"""
import os
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from sql_benchmarks.constants import RESULTS_DIR  # noqa: E402
from sql_benchmarks.plotting import (  # noqa: E402
    ENGINE_DISPLAY,
    bench_string,
    engine_style,
)


def style(engine: str):
    """(label, color, marker) for an engine; falls back to a deterministic style."""
    return engine_style(engine)


__all__ = ["ENGINE_DISPLAY", "REPO_ROOT", "RESULTS_DIR", "bench_string", "style"]
