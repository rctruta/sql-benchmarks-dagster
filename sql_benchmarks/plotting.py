"""Standard, zero-hardcoding figure generator for sqlbenchdag capsules.

Designed as a reusable library and CLI (`sqlbench plot` / `uvx sqlbenchdag plot`)
that works from ANY working directory — against local capsule paths, local 8-hex
Experiment IDs, or published capsules fetched directly from GitHub.

Every figure is derived strictly from standardized capsule artifacts:
  - ``fragments/*.json`` (per-replication timings, output_bytes, DNF status, parameters)
  - ``metadata_<id>.json`` (environment metadata, run timestamp, build SHA)
  - ``experiment_config.yaml`` (experiment name, test suite, objective)

Supported chart kinds (``kind="auto"`` selects automatically from capsule shape):
  - ``scaling``: log-log duration vs. row count with min-max error bars and slope alpha.
  - ``write``:   dual-panel write latency (with min-max bars) + output file size (MiB).
  - ``sweep``:   multi-panel latency curves across an ordered partition sweep (e.g. row groups).
  - ``bars``:    grouped bar chart across queries/partitions with min-max error bars and
                 automatic log scaling when latency spans >= 10x.
  - ``compare``: cross-capsule overlay comparing multiple capsules on shared queries/engines.
"""
from __future__ import annotations

from dataclasses import dataclass
import glob
import io
import json
import math
import os
from pathlib import Path
import re
import statistics
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import yaml

from .utils.verify import (
    DEFAULT_CAPSULE_REF,
    DEFAULT_CAPSULE_REPO,
    _EXP_ID_RE,
    open_capsule_dir,
    verify_capsule_target,
)

# Canonical display style per engine: (label, hex_color, marker).
# Single source of truth shared with scripts/tools/_plotlib.py.
ENGINE_DISPLAY: Dict[str, Tuple[str, str, str]] = {
    "duckdb":             ("DuckDB in-process",             "#2f6f4f", "o"),
    "duckdb_1_5":         ("DuckDB 1.5.3",                  "#f59e0b", "s"),
    "duckdb_2_0":         ("DuckDB 2.0.0",                  "#dc2626", "^"),
    "datafusion":         ("Apache DataFusion",             "#0d9488", "D"),
    "dfv":                ("DataFusion Variant (dfv)",      "#0f766e", "o"),
    "lance":              ("Lance v2.2 (pylance)",          "#2563eb", "s"),
    "quack":              ("Quack attach (ATTACH + USE)",   "#b3402a", "s"),
    "quack_pushdown":     ("Quack pushdown (remote.query)", "#3b6ea5", "^"),
    "quack_adbc":         ("Quack ADBC",                    "#0284c7", "D"),
    "postgres":           ("PostgreSQL",                    "#7a5ea8", "D"),
    "postgres_transport": ("PostgreSQL transport",          "#6d28d9", "D"),
    "actian":             ("Actian Vector",                 "#c98a1b", "v"),
    "typedb":             ("TypeDB",                        "#4c4c4c", "P"),
    "malloy":             ("Malloy",                        "#0891b2", "P"),
}

_FALLBACK_COLORS: Tuple[str, ...] = (
    "#2563eb",
    "#0f766e",
    "#d97706",
    "#dc2626",
    "#7c3aed",
    "#0891b2",
    "#4f46e5",
    "#be123c",
)
_FALLBACK_MARKERS: Tuple[str, ...] = ("o", "s", "^", "D", "v", "P", "X", "*")

_SUPPORTED_FORMATS = {"png", "svg", "pdf"}
_VALID_KINDS = {"auto", "scaling", "write", "sweep", "bars"}
_VALID_STATS = {"median", "mean"}
_VALID_LOG_Y = {"auto", "always", "never"}

_SIZE_ORDER: Dict[str, int] = {
    "nano": 0,
    "tiny": 1,
    "micro": 2,
    "small": 3,
    "medium": 4,
    "mlarge": 5,
    "large": 6,
    "xlarge": 7,
    "huge": 8,
}
_SHRED_ORDER: Dict[str, int] = {
    "unshredded": 0,
    "envelope": 1,
    "sparse": 2,
}
_CODEC_ORDER: Dict[str, int] = {
    "uncompressed": 0,
    "snappy": 1,
    "zstd": 2,
    "zstd3": 3,
}
_RG_TOKEN_RE = re.compile(r"^rg(\d+)([km]?)$", re.IGNORECASE)
_QUERY_NUM_RE = re.compile(r"^([a-zA-Z_]+?)(\d+)$")
_TOKEN_SPLIT_RE = re.compile(r"[_\-\s]+")


def engine_style(engine: str, index: int = 0) -> Tuple[str, str, str]:
    """Return ``(label, hex_color, marker)`` for ``engine`` with deterministic fallback."""
    if engine in ENGINE_DISPLAY:
        return ENGINE_DISPLAY[engine]
    color = _FALLBACK_COLORS[index % len(_FALLBACK_COLORS)]
    marker = _FALLBACK_MARKERS[index % len(_FALLBACK_MARKERS)]
    return (engine, color, marker)


def bench_string(env: Dict[str, Any], engines: Sequence[str] = ()) -> str:
    """Build a concise one-line hardware/software descriptor from capsule metadata."""
    parts: List[str] = []
    if env.get("machine"):
        parts.append(str(env["machine"]))
    if env.get("cpu_count_logical") is not None:
        parts.append(f"{env['cpu_count_logical']} cores")
    if env.get("ram_gb") is not None:
        parts.append(f"{env['ram_gb']} GB RAM")
    versions = [f"{e} {env[e]}" for e in engines if env.get(e)]
    if versions:
        parts.append(", ".join(versions))
    elif env.get("python"):
        parts.append(f"Python {env['python']}")
    return " · ".join(p for p in parts if p)


def _token_sort_key(tok: str) -> Tuple[int, float, str]:
    low = tok.lower()
    if low.isdigit():
        return (0, float(int(low)), low)
    m_rg = _RG_TOKEN_RE.match(low)
    if m_rg:
        num = int(m_rg.group(1))
        unit = m_rg.group(2).lower()
        mult = 1_000_000 if unit == "m" else (1_000 if unit == "k" else 1)
        return (1, float(num * mult), low)
    if low in _SIZE_ORDER:
        return (2, float(_SIZE_ORDER[low]), low)
    if low in _CODEC_ORDER:
        return (3, float(_CODEC_ORDER[low]), low)
    if low in _SHRED_ORDER:
        return (4, float(_SHRED_ORDER[low]), low)
    return (5, 0.0, low)


def partition_sort_key(partition: str) -> Tuple[Tuple[int, float, str], ...]:
    """Semantic sort key for numeric, size-named, row-group, codec, and shredding partitions."""
    tokens = [t for t in _TOKEN_SPLIT_RE.split(partition) if t]
    if not tokens:
        return ((9, 0.0, ""),)
    return tuple(_token_sort_key(t) for t in tokens)


def query_sort_key(query: str) -> Tuple[str, int, str]:
    """Natural sort key for query names (e.g. ``q1``, ``q2``, ..., ``q10``)."""
    m = _QUERY_NUM_RE.match(query)
    if m:
        return (m.group(1).lower(), int(m.group(2)), query)
    return (query.lower(), 0, query)


@dataclass(frozen=True)
class FragmentRecord:
    """Normalized metrics from a single capsule fragment."""

    partition: str
    engine: str
    query: str
    durations_raw: Tuple[float, ...]
    median: float
    mean: float
    min_val: float
    max_val: float
    output_mib: Optional[float]
    rows: Optional[int]
    dnf: bool
    parameters: Dict[str, Any]

    def value(self, stat: str = "median") -> float:
        return self.mean if stat == "mean" else self.median


@dataclass(frozen=True)
class CapsuleData:
    """Normalized, plot-ready representation of a sealed or local benchmark capsule."""

    exp_id: str
    name: str
    suite: str
    source: str
    env: Dict[str, Any]
    records: Tuple[FragmentRecord, ...]

    @property
    def engines(self) -> List[str]:
        return sorted({r.engine for r in self.records})

    @property
    def queries(self) -> List[str]:
        return sorted({r.query for r in self.records}, key=query_sort_key)

    @property
    def partitions(self) -> List[str]:
        return sorted({r.partition for r in self.records}, key=partition_sort_key)

    @property
    def has_output_bytes(self) -> bool:
        return any(r.output_mib is not None for r in self.records)

    def filter(
        self,
        *,
        partitions: Optional[Sequence[str]] = None,
        queries: Optional[Sequence[str]] = None,
        engines: Optional[Sequence[str]] = None,
    ) -> "CapsuleData":
        recs = list(self.records)
        if partitions:
            pset = set(partitions)
            recs = [r for r in recs if r.partition in pset]
        if queries:
            qset = set(queries)
            recs = [r for r in recs if r.query in qset]
        if engines:
            eset = set(engines)
            recs = [r for r in recs if r.engine in eset]
        return CapsuleData(
            exp_id=self.exp_id,
            name=self.name,
            suite=self.suite,
            source=self.source,
            env=self.env,
            records=tuple(recs),
        )


def _extract_query_name(asset: str) -> str:
    if "_benchmark_" in asset:
        return asset.split("_benchmark_", 1)[-1]
    return asset


def _load_capsule_from_dir(capsule_dir: str, exp_id: str, source: str) -> CapsuleData:
    """Parse ``fragments/*.json``, ``metadata_*.json``, and ``experiment_config.yaml``."""
    frag_paths = sorted(glob.glob(os.path.join(capsule_dir, "fragments", "*.json")))
    if not frag_paths:
        raise ValueError(f"Capsule '{exp_id}' contains no fragment JSON files.")

    records: List[FragmentRecord] = []
    for path in frag_paths:
        with open(path, "r", encoding="utf-8") as fh:
            d = json.load(fh)
        meta = d.get("meta", {})
        metrics = d.get("metrics", {})
        params = d.get("parameters", {}) or {}
        dnf = bool(metrics.get("dnf", False))
        raw = metrics.get("durations_raw")
        if not raw and metrics.get("duration_seconds") is not None:
            raw = [metrics["duration_seconds"]]
        raw_floats = tuple(float(v) for v in (raw or []) if v is not None)
        if not raw_floats or dnf:
            continue

        ob = metrics.get("output_bytes")
        output_mib = (float(ob) / (1024.0 * 1024.0)) if ob is not None else None

        rows_raw = params.get("rows")
        rows_int: Optional[int] = None
        if rows_raw is not None:
            try:
                rows_int = int(rows_raw)
            except (TypeError, ValueError):
                rows_int = None

        records.append(
            FragmentRecord(
                partition=str(meta.get("partition", "default")),
                engine=str(meta.get("engine", "unknown")),
                query=_extract_query_name(str(meta.get("asset", "query"))),
                durations_raw=raw_floats,
                median=statistics.median(raw_floats),
                mean=statistics.mean(raw_floats),
                min_val=min(raw_floats),
                max_val=max(raw_floats),
                output_mib=output_mib,
                rows=rows_int,
                dnf=dnf,
                parameters=dict(params),
            )
        )

    if not records:
        raise ValueError(f"Capsule '{exp_id}' has no valid non-DNF timing records.")

    # Optional metadata & config
    env: Dict[str, Any] = {}
    name = exp_id
    suite = ""
    meta_files = sorted(glob.glob(os.path.join(capsule_dir, "metadata_*.json")))
    if meta_files:
        with open(meta_files[0], "r", encoding="utf-8") as fh:
            mdata = json.load(fh)
        env = mdata.get("environment") or mdata.get("env") or {}
        name = mdata.get("experiment_name") or mdata.get("name") or name
        suite = mdata.get("test_suite") or ""

    cfg_path = os.path.join(capsule_dir, "experiment_config.yaml")
    try:
        with open(cfg_path, "r", encoding="utf-8") as fh:
            cfg = yaml.safe_load(fh) or {}
    except FileNotFoundError:
        cfg = {}
    if isinstance(cfg, dict):
        meta_cfg = cfg.get("meta")
        if isinstance(meta_cfg, dict):
            name = meta_cfg.get("name") or name
            suite = meta_cfg.get("test_suite") or suite
        exp_cfg = cfg.get("experiment")
        if isinstance(exp_cfg, dict):
            name = exp_cfg.get("name") or name
            suite = exp_cfg.get("test_suite") or suite
        name = cfg.get("name") or name
        suite = cfg.get("test_suite") or suite

    return CapsuleData(
        exp_id=exp_id,
        name=str(name),
        suite=str(suite),
        source=source,
        env=env,
        records=tuple(records),
    )


def load_capsule(
    target: str,
    *,
    results_dir: Optional[str] = None,
    repo: str = DEFAULT_CAPSULE_REPO,
    ref: str = DEFAULT_CAPSULE_REF,
    allow_remote: bool = True,
    verify_seal: bool = False,
) -> CapsuleData:
    """Load a capsule from a local directory, local ID, or GitHub published archive."""
    if verify_seal:
        vres = verify_capsule_target(
            target,
            results_dir=results_dir,
            check_ots=False,
            repo=repo,
            ref=ref,
            allow_remote=allow_remote,
        )
        if not vres.valid:
            raise ValueError(
                f"Capsule '{target}' failed integrity verification: "
                + "; ".join(vres.messages)
            )
    with open_capsule_dir(
        target,
        results_dir=results_dir,
        repo=repo,
        ref=ref,
        allow_remote=allow_remote,
    ) as (capsule_dir, exp_id, source):
        return _load_capsule_from_dir(capsule_dir, exp_id, source)


def discover_capsules(
    results_dir: Optional[str] = None,
    *,
    sealed_only: bool = True,
) -> List[str]:
    """Discover capsule Experiment IDs in ``results_dir`` (default: package RESULTS_DIR)."""
    base = results_dir or os.getenv("SB_RESULTS_DIR")
    if not base:
        from .constants import RESULTS_DIR

        base = RESULTS_DIR
    if not os.path.isdir(base):
        return []
    found: List[str] = []
    for entry in sorted(os.listdir(base)):
        if not _EXP_ID_RE.fullmatch(entry):
            continue
        cdir = os.path.join(base, entry)
        if not os.path.isdir(cdir):
            continue
        if sealed_only and not os.path.isfile(os.path.join(cdir, "integrity.seal")):
            continue
        if glob.glob(os.path.join(cdir, "fragments", "*.json")):
            found.append(entry)
    return found


def _split_factorial_partitions(
    partitions: Sequence[str],
) -> Optional[Tuple[List[str], List[str]]]:
    """Detect ``<prefix>_<suffix>`` factorial partitions (e.g. ``zstd3_rg64k_sparse``).

    Returns ``(ordered_prefixes, ordered_suffixes)`` when there are >= 2 prefixes
    and 2..4 shared suffix levels covering at least half of the Cartesian grid.
    """
    if len(partitions) < 4:
        return None
    pairs: List[Tuple[str, str]] = []
    for p in partitions:
        if "_" not in p:
            return None
        prefix, suffix = p.rsplit("_", 1)
        pairs.append((prefix, suffix))
    prefixes = sorted({a for a, _ in pairs}, key=partition_sort_key)
    suffixes = sorted({b for _, b in pairs}, key=partition_sort_key)
    if len(prefixes) < 2 or not (2 <= len(suffixes) <= 4):
        return None
    if len(pairs) < 0.5 * len(prefixes) * len(suffixes):
        return None
    return prefixes, suffixes


def _is_1d_sweep(partitions: Sequence[str]) -> bool:
    """Return True if ``partitions`` form a >=3-point ordered 1D sweep (e.g. rg16k..rg1m)."""
    if len(partitions) < 3:
        return False
    split_tokens = [p.split("_") for p in partitions]
    lengths = {len(t) for t in split_tokens}
    if len(lengths) == 1:
        n_tok = next(iter(lengths))
        varying = [i for i in range(n_tok) if len({t[i] for t in split_tokens}) > 1]
        if len(varying) == 1:
            return True
    return False


def detect_plot_kind(data: CapsuleData) -> str:
    """Automatically infer the most informative chart type for ``data``."""
    if (
        data.has_output_bytes
        and len(data.queries) == 1
        and all(r.output_mib is not None for r in data.records)
    ):
        return "write"

    distinct_rows = {r.rows for r in data.records if r.rows is not None}
    if len(data.queries) == 1 and len(distinct_rows) >= 2:
        # Exclude 2D thread x size sweeps (e.g. 1_medium..8_large) from plain row-scaling
        non_row_axes = {
            tuple(
                sorted(
                    (k, str(v))
                    for k, v in r.parameters.items()
                    if k not in ("rows", "scale_factor")
                )
            )
            for r in data.records
        }
        if len(non_row_axes) <= 1:
            return "scaling"

    if _is_1d_sweep(data.partitions) and len(data.engines) <= 3:
        return "sweep"

    return "bars"


def _fit_log_slope(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    pts = [(math.log(x), math.log(y)) for x, y in zip(xs, ys) if x > 0 and y > 0]
    if len(pts) < 2:
        return None
    mx = sum(a for a, _ in pts) / len(pts)
    my = sum(b for _, b in pts) / len(pts)
    denom = sum((a - mx) ** 2 for a, _ in pts)
    if denom <= 0:
        return None
    return sum((a - mx) * (b - my) for a, b in pts) / denom


def _import_matplotlib():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.ticker as ticker
    import numpy as np

    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.grid": True,
            "grid.alpha": 0.25,
            "grid.linestyle": "--",
            "figure.facecolor": "white",
            "axes.facecolor": "white",
        }
    )
    return plt, ticker, np


def _format_duration_label(val_s: float) -> str:
    if val_s < 0.001:
        return f"{val_s * 1e6:.0f}us"
    if val_s < 0.1:
        return f"{val_s * 1000:.0f}ms"
    if val_s < 10.0:
        return f"{val_s:.2f}s"
    return f"{val_s:.1f}s"


def _apply_log_policy(ax, ticker, vals: Sequence[float], log_y: str) -> bool:
    positives = [v for v in vals if v > 0]
    if not positives:
        return False
    use_log = log_y == "always" or (
        log_y == "auto" and (max(positives) / min(positives)) >= 10.0
    )
    if use_log:
        ax.set_yscale("log")
        ax.set_ylim(min(positives) * 0.5, max(positives) * 3.2)
        ax.yaxis.set_major_formatter(
            ticker.FuncFormatter(
                lambda y, _: f"{y * 1000:.0f} ms" if y < 1 else f"{y:g} s"
            )
        )
    else:
        ax.set_ylim(0, max(positives) * 1.28)
    return use_log


def _default_title(data: CapsuleData, suffix: str = "") -> str:
    base = f"{data.name}{suffix}"
    if data.name == data.exp_id:
        return base
    return f"{base} ({data.exp_id})"


def _pick_distinct_color(preferred: str, used: set[str], fallback_start: int) -> str:
    if preferred not in used:
        used.add(preferred)
        return preferred
    for i in range(len(_FALLBACK_COLORS)):
        cand = _FALLBACK_COLORS[(fallback_start + i) % len(_FALLBACK_COLORS)]
        if cand not in used:
            used.add(cand)
            return cand
    return preferred


def _render_scaling(
    data: CapsuleData,
    *,
    stat: str,
    title: Optional[str],
    dpi: int,
):
    plt, _, _ = _import_matplotlib()
    fig, ax = plt.subplots(figsize=(8.2, 5.2), dpi=dpi)

    by_eng: Dict[str, Dict[int, List[float]]] = {}
    for rec in data.records:
        if rec.rows is None:
            continue
        by_eng.setdefault(rec.engine, {}).setdefault(rec.rows, []).extend(rec.durations_raw)

    for idx, eng in enumerate(sorted(by_eng)):
        pts = by_eng[eng]
        xs = sorted(pts)
        ys_s = [
            statistics.mean(pts[n]) if stat == "mean" else statistics.median(pts[n])
            for n in xs
        ]
        ys_ms = [y * 1000.0 for y in ys_s]
        lo = [(y - min(pts[n])) * 1000.0 for n, y in zip(xs, ys_s)]
        hi = [(max(pts[n]) - y) * 1000.0 for n, y in zip(xs, ys_s)]
        alpha = _fit_log_slope(xs, ys_s)
        lbl, color, marker = engine_style(eng, idx)
        if alpha is not None:
            lbl = f"{lbl}  (alpha={alpha:.2f})"
        if any(a > 0 or b > 0 for a, b in zip(lo, hi)):
            ax.errorbar(
                xs,
                ys_ms,
                yerr=[lo, hi],
                marker=marker,
                color=color,
                linewidth=2.0,
                markersize=6.5,
                capsize=3,
                label=lbl,
            )
        else:
            ax.plot(
                xs,
                ys_ms,
                marker=marker,
                color=color,
                linewidth=2.0,
                markersize=6.5,
                label=lbl,
            )

    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlabel("Rows (log scale)", fontsize=10)
    ax.set_ylabel(f"{stat.capitalize()} Latency, ms (log scale)", fontsize=10)
    ax.legend(frameon=True, framealpha=0.95, fontsize=8.8)

    bench = bench_string(data.env, data.engines)
    main_title = title or _default_title(data)
    sub = f"Source: capsule {data.exp_id}" + (f" · {bench}" if bench else "")
    fig.suptitle(f"{main_title}\n{sub}", fontsize=11.5, fontweight="bold", y=0.98)
    fig.tight_layout(rect=[0, 0, 1, 0.90])
    return fig


def _render_write(
    data: CapsuleData,
    *,
    stat: str,
    title: Optional[str],
    dpi: int,
):
    plt, _, np = _import_matplotlib()
    parts = data.partitions
    lookup = {(r.partition, r.engine): r for r in data.records}
    primary_engine = data.engines[0]

    factorial = _split_factorial_partitions(parts) if len(data.engines) == 1 else None

    fig, (ax_lat, ax_sz) = plt.subplots(1, 2, figsize=(13.2, 5.2), dpi=dpi)

    if factorial is not None:
        prefixes, suffixes = factorial
        x = np.arange(len(prefixes))
        width = min(0.26, 0.78 / max(1, len(suffixes)))
        mode_colors = {
            "unshredded": "#94a3b8",
            "envelope": "#3b82f6",
            "sparse": "#0f766e",
        }
        max_lat = 0.0
        max_sz = 0.0
        for s_idx, suf in enumerate(suffixes):
            offset = (s_idx - (len(suffixes) - 1) / 2.0) * width
            color = mode_colors.get(suf.lower(), _FALLBACK_COLORS[s_idx % len(_FALLBACK_COLORS)])
            lats, err_lo, err_hi, sizes, maxs = [], [], [], [], []
            for pref in prefixes:
                rec = lookup.get((f"{pref}_{suf}", primary_engine))
                if rec is None:
                    lats.append(0.0)
                    err_lo.append(0.0)
                    err_hi.append(0.0)
                    sizes.append(0.0)
                    maxs.append(0.0)
                else:
                    v = rec.value(stat)
                    lats.append(v)
                    err_lo.append(max(0.0, v - rec.min_val))
                    err_hi.append(max(0.0, rec.max_val - v))
                    sizes.append(rec.output_mib or 0.0)
                    maxs.append(rec.max_val)
            max_lat = max(max_lat, max(maxs or [0.0]))
            max_sz = max(max_sz, max(sizes or [0.0]))
            b1 = ax_lat.bar(
                x + offset,
                lats,
                width,
                label=suf,
                color=color,
                alpha=0.92,
                yerr=[err_lo, err_hi],
                capsize=2.5,
                error_kw={"elinewidth": 0.9, "ecolor": "#334155"},
            )
            b2 = ax_sz.bar(x + offset, sizes, width, label=suf, color=color, alpha=0.92)
            for bar, v, hi in zip(b1, lats, maxs):
                if v > 0:
                    ax_lat.text(
                        bar.get_x() + bar.get_width() / 2,
                        hi + max_lat * 0.025,
                        _format_duration_label(v),
                        ha="center",
                        va="bottom",
                        fontsize=7.2,
                        fontweight="bold",
                        color="#1e293b",
                        rotation=90,
                    )
            for bar, sz in zip(b2, sizes):
                if sz > 0:
                    ax_sz.text(
                        bar.get_x() + bar.get_width() / 2,
                        sz + max_sz * 0.02,
                        f"{sz:.0f}",
                        ha="center",
                        va="bottom",
                        fontsize=7.2,
                        color="#1e293b",
                        rotation=90,
                    )
        xlabels = [p.replace("_", "\n") for p in prefixes]
        ax_lat.set_xticks(x)
        ax_lat.set_xticklabels(xlabels, fontsize=8.5)
        ax_sz.set_xticks(x)
        ax_sz.set_xticklabels(xlabels, fontsize=8.5)
        ax_lat.set_ylim(0, max_lat * 1.32 if max_lat > 0 else 1.0)
        ax_sz.set_ylim(0, max_sz * 1.24 if max_sz > 0 else 1.0)
        ax_lat.legend(loc="upper left", fontsize=8.5, frameon=True, framealpha=0.95)
    else:
        x = np.arange(len(parts))
        lats, err_lo, err_hi, sizes, maxs = [], [], [], [], []
        for p in parts:
            rec = lookup.get((p, primary_engine))
            v = rec.value(stat) if rec else 0.0
            lats.append(v)
            err_lo.append(max(0.0, v - rec.min_val) if rec else 0.0)
            err_hi.append(max(0.0, rec.max_val - v) if rec else 0.0)
            sizes.append((rec.output_mib or 0.0) if rec else 0.0)
            maxs.append(rec.max_val if rec else 0.0)
        max_lat = max(maxs or [1.0])
        max_sz = max(sizes or [1.0])
        b1 = ax_lat.bar(
            x,
            lats,
            width=0.55,
            color="#0f766e",
            alpha=0.9,
            yerr=[err_lo, err_hi],
            capsize=3,
            error_kw={"elinewidth": 1.0, "ecolor": "#334155"},
        )
        b2 = ax_sz.bar(x, sizes, width=0.55, color="#475569", alpha=0.88)
        for bar, v, hi in zip(b1, lats, maxs):
            ax_lat.text(
                bar.get_x() + bar.get_width() / 2,
                hi + max_lat * 0.03,
                _format_duration_label(v),
                ha="center",
                va="bottom",
                fontsize=8.2,
                fontweight="bold",
                color="#1e293b",
            )
        for bar, sz in zip(b2, sizes):
            ax_sz.text(
                bar.get_x() + bar.get_width() / 2,
                sz + max_sz * 0.02,
                f"{sz:.1f}",
                ha="center",
                va="bottom",
                fontsize=8.2,
                fontweight="bold",
                color="#1e293b",
            )
        xlabels = [p.replace("_", "\n") for p in parts]
        ax_lat.set_xticks(x)
        ax_lat.set_xticklabels(xlabels, fontsize=8.5)
        ax_sz.set_xticks(x)
        ax_sz.set_xticklabels(xlabels, fontsize=8.5)
        ax_lat.set_ylim(0, max_lat * 1.25)
        ax_sz.set_ylim(0, max_sz * 1.22)

    ax_lat.set_title(f"Write Latency ({stat}, min-max bars)", fontsize=10.8, fontweight="bold")
    ax_lat.set_ylabel("Seconds (lower is faster)", fontsize=9.8)
    ax_sz.set_title("Output File Size (MiB)", fontsize=10.8, fontweight="bold")
    ax_sz.set_ylabel("MiB (lower is smaller)", fontsize=9.8)

    bench = bench_string(data.env, data.engines)
    main_title = title or _default_title(data)
    sub = f"Source: capsule {data.exp_id}" + (f" · {bench}" if bench else "")
    fig.suptitle(f"{main_title}\n{sub}", fontsize=12, fontweight="bold", y=0.99)
    fig.tight_layout(rect=[0, 0, 1, 0.90])
    return fig


def _render_sweep(
    data: CapsuleData,
    *,
    stat: str,
    log_y: str,
    title: Optional[str],
    dpi: int,
):
    plt, ticker, np = _import_matplotlib()
    parts = data.partitions
    engines = data.engines
    queries = data.queries
    x = np.arange(len(parts))

    # Extract concise x-axis labels from the varying token if shared prefix/suffix exists
    toks = [p.split("_") for p in parts]
    if len({len(t) for t in toks}) == 1:
        varying = [i for i in range(len(toks[0])) if len({t[i] for t in toks}) > 1]
        if len(varying) == 1:
            xlabels = [t[varying[0]] for t in toks]
        else:
            xlabels = [p.replace("_", "\n") for p in parts]
    else:
        xlabels = [p.replace("_", "\n") for p in parts]

    lookup = {(r.partition, r.engine, r.query): r for r in data.records}
    n_eng = len(engines)
    fig, axes = plt.subplots(
        1, n_eng, figsize=(6.2 * n_eng, 4.9), dpi=dpi, squeeze=False
    )

    for e_idx, eng in enumerate(engines):
        ax = axes[0][e_idx]
        all_vals: List[float] = []
        for q_idx, q in enumerate(queries):
            ys = [
                lookup[(p, eng, q)].value(stat)
                if (p, eng, q) in lookup
                else float("nan")
                for p in parts
            ]
            valid_ys = [v for v in ys if not math.isnan(v)]
            all_vals.extend(valid_ys)
            color = _FALLBACK_COLORS[q_idx % len(_FALLBACK_COLORS)]
            marker = _FALLBACK_MARKERS[q_idx % len(_FALLBACK_MARKERS)]
            ax.plot(x, ys, marker=marker, linewidth=2.0, markersize=6.0, label=q, color=color)

        _apply_log_policy(ax, ticker, all_vals, log_y)
        eng_lbl, _, _ = engine_style(eng, e_idx)
        ax.set_title(eng_lbl, fontsize=10.8, fontweight="bold")
        ax.set_ylabel(f"{stat.capitalize()} Latency (s)", fontsize=9.5)
        ax.set_xticks(x)
        ax.set_xticklabels(xlabels, fontsize=8.8)
        ax.legend(loc="upper left", fontsize=7.8, ncol=2 if len(queries) > 4 else 1, frameon=True)

    bench = bench_string(data.env, engines)
    main_title = title or _default_title(data)
    sub = f"Source: capsule {data.exp_id}" + (f" · {bench}" if bench else "")
    fig.suptitle(f"{main_title}\n{sub}", fontsize=11.8, fontweight="bold", y=0.99)
    fig.tight_layout(rect=[0, 0, 1, 0.89])
    return fig


def _render_bars(
    data: CapsuleData,
    *,
    stat: str,
    log_y: str,
    title: Optional[str],
    dpi: int,
):
    plt, ticker, np = _import_matplotlib()
    engines = data.engines
    queries = data.queries
    parts = data.partitions

    # Choose primary x-axis: queries when multiple queries exist; else partitions.
    # If both multiple queries and multiple partitions exist, pick the first partition
    # (caller can pass --partition to target any specific partition).
    selected_part: Optional[str] = None
    if len(queries) > 1:
        if len(parts) > 1:
            selected_part = parts[0]
            recs = [r for r in data.records if r.partition == selected_part]
        else:
            selected_part = parts[0]
            recs = list(data.records)
        x_keys = queries
        by_key = {(r.query, r.engine): r for r in recs}
        x_label = "Query"
    else:
        x_keys = parts
        by_key = {(r.partition, r.engine): r for r in data.records}
        x_label = "Partition"

    fig, ax = plt.subplots(figsize=(max(8.5, 1.45 * len(x_keys) + 2.5), 5.4), dpi=dpi)
    x = np.arange(len(x_keys))
    n_eng = max(1, len(engines))
    width = min(0.65 / n_eng, 0.28)
    all_vals: List[float] = []

    for e_idx, eng in enumerate(engines):
        offset = (e_idx - (n_eng - 1) / 2.0) * width
        lbl, color, _ = engine_style(eng, e_idx)
        vals, lo, hi, maxs = [], [], [], []
        for k in x_keys:
            rec = by_key.get((k, eng))
            if rec is None:
                vals.append(0.0)
                lo.append(0.0)
                hi.append(0.0)
                maxs.append(0.0)
            else:
                v = rec.value(stat)
                vals.append(v)
                lo.append(max(0.0, v - rec.min_val))
                hi.append(max(0.0, rec.max_val - v))
                maxs.append(rec.max_val)
                all_vals.append(v)
        bars = ax.bar(
            x + offset,
            vals,
            width,
            label=lbl,
            color=color,
            alpha=0.92,
            yerr=[lo, hi],
            capsize=2.5,
            error_kw={"elinewidth": 0.9, "ecolor": "#334155"},
        )
        use_log_preview = log_y == "always" or (
            log_y == "auto" and all_vals and (max(all_vals) / max(min(all_vals), 1e-9)) >= 10.0
        )
        for bar, v, mx in zip(bars, vals, maxs):
            if v <= 0:
                continue
            y_pos = mx * 1.15 if use_log_preview else mx + max(all_vals or [1.0]) * 0.02
            ax.text(
                bar.get_x() + bar.get_width() / 2,
                y_pos,
                _format_duration_label(v),
                ha="center",
                va="bottom",
                fontsize=7.4,
                fontweight="bold",
                color="#1e293b",
                rotation=90 if len(engines) > 1 or len(x_keys) > 6 else 0,
            )

    use_log = _apply_log_policy(ax, ticker, all_vals, log_y)
    ax.set_xlabel(x_label, fontsize=10)
    scale_note = " — Log Scale" if use_log else ""
    ax.set_ylabel(f"{stat.capitalize()} Latency (s){scale_note}", fontsize=10)
    ax.set_xticks(x)
    ax.set_xticklabels([k.replace("_", "\n") for k in x_keys], fontsize=8.8)
    ax.legend(loc="upper center", ncol=min(4, n_eng), fontsize=8.6, frameon=True, bbox_to_anchor=(0.5, 1.11))

    part_note = f" [{selected_part}]" if selected_part and len(parts) > 1 else ""
    bench = bench_string(data.env, engines)
    main_title = title or _default_title(data, part_note)
    sub = f"Source: capsule {data.exp_id}" + (f" · {bench}" if bench else "")
    fig.suptitle(f"{main_title}\n{sub}", fontsize=11.5, fontweight="bold", y=0.99)
    fig.tight_layout(rect=[0, 0, 1, 0.87])
    return fig


def _build_capsule_figure(
    target: str,
    *,
    kind: str = "auto",
    partitions: Optional[Sequence[str]] = None,
    queries: Optional[Sequence[str]] = None,
    engines: Optional[Sequence[str]] = None,
    stat: str = "median",
    log_y: str = "auto",
    fmt: str = "png",
    dpi: int = 220,
    title: Optional[str] = None,
    results_dir: Optional[str] = None,
    repo: str = DEFAULT_CAPSULE_REPO,
    ref: str = DEFAULT_CAPSULE_REF,
    allow_remote: bool = True,
    verify_seal: bool = False,
):
    if kind not in _VALID_KINDS:
        raise ValueError(f"Unsupported kind {kind!r}; expected one of {sorted(_VALID_KINDS)}")
    if stat not in _VALID_STATS:
        raise ValueError(f"Unsupported stat {stat!r}; expected one of {sorted(_VALID_STATS)}")
    if log_y not in _VALID_LOG_Y:
        raise ValueError(f"Unsupported log_y {log_y!r}; expected one of {sorted(_VALID_LOG_Y)}")
    fmt_clean = fmt.lower().lstrip(".")
    if fmt_clean not in _SUPPORTED_FORMATS:
        raise ValueError(f"Unsupported format {fmt!r}; expected one of {sorted(_SUPPORTED_FORMATS)}")

    data = load_capsule(
        target,
        results_dir=results_dir,
        repo=repo,
        ref=ref,
        allow_remote=allow_remote,
        verify_seal=verify_seal,
    )
    data = data.filter(partitions=partitions, queries=queries, engines=engines)
    if not data.records:
        raise ValueError(f"No matching fragments remain in capsule '{data.exp_id}' after filtering.")

    resolved_kind = detect_plot_kind(data) if kind == "auto" else kind
    if resolved_kind == "scaling":
        fig = _render_scaling(data, stat=stat, title=title, dpi=dpi)
    elif resolved_kind == "write":
        fig = _render_write(data, stat=stat, title=title, dpi=dpi)
    elif resolved_kind == "sweep":
        fig = _render_sweep(data, stat=stat, log_y=log_y, title=title, dpi=dpi)
    else:
        fig = _render_bars(data, stat=stat, log_y=log_y, title=title, dpi=dpi)
    return fig, data, resolved_kind, fmt_clean


def render_capsule_bytes(
    target: str,
    *,
    kind: str = "auto",
    partitions: Optional[Sequence[str]] = None,
    queries: Optional[Sequence[str]] = None,
    engines: Optional[Sequence[str]] = None,
    stat: str = "median",
    log_y: str = "auto",
    fmt: str = "png",
    dpi: int = 160,
    title: Optional[str] = None,
    results_dir: Optional[str] = None,
    repo: str = DEFAULT_CAPSULE_REPO,
    ref: str = DEFAULT_CAPSULE_REF,
    allow_remote: bool = True,
    verify_seal: bool = False,
) -> Tuple[bytes, str]:
    """Render a single capsule figure strictly in memory (zero disk writes).

    Returns ``(image_bytes, resolved_kind)``. Ideal for read-only MCP tools and HTTP APIs.
    """
    fig, _, resolved_kind, fmt_clean = _build_capsule_figure(
        target,
        kind=kind,
        partitions=partitions,
        queries=queries,
        engines=engines,
        stat=stat,
        log_y=log_y,
        fmt=fmt,
        dpi=dpi,
        title=title,
        results_dir=results_dir,
        repo=repo,
        ref=ref,
        allow_remote=allow_remote,
        verify_seal=verify_seal,
    )
    plt, _, _ = _import_matplotlib()
    buf = io.BytesIO()
    try:
        fig.savefig(buf, format=fmt_clean, dpi=dpi)
    finally:
        plt.close(fig)
    return buf.getvalue(), resolved_kind


def plot_capsule(
    target: str,
    out: str | Path,
    *,
    kind: str = "auto",
    partitions: Optional[Sequence[str]] = None,
    queries: Optional[Sequence[str]] = None,
    engines: Optional[Sequence[str]] = None,
    stat: str = "median",
    log_y: str = "auto",
    fmt: str = "png",
    dpi: int = 220,
    title: Optional[str] = None,
    results_dir: Optional[str] = None,
    repo: str = DEFAULT_CAPSULE_REPO,
    ref: str = DEFAULT_CAPSULE_REF,
    allow_remote: bool = True,
    verify_seal: bool = False,
) -> Path:
    """Render a publication-grade figure from a single capsule and return the saved path."""
    fig, data, resolved_kind, fmt_clean = _build_capsule_figure(
        target,
        kind=kind,
        partitions=partitions,
        queries=queries,
        engines=engines,
        stat=stat,
        log_y=log_y,
        fmt=fmt,
        dpi=dpi,
        title=title,
        results_dir=results_dir,
        repo=repo,
        ref=ref,
        allow_remote=allow_remote,
        verify_seal=verify_seal,
    )
    out_path = Path(out)
    if out_path.suffix.lower().lstrip(".") in _SUPPORTED_FORMATS:
        final_path = out_path
        final_path.parent.mkdir(parents=True, exist_ok=True)
    else:
        out_path.mkdir(parents=True, exist_ok=True)
        final_path = out_path / f"{data.exp_id}_{resolved_kind}.{fmt_clean}"

    plt, _, _ = _import_matplotlib()
    try:
        fig.savefig(final_path, dpi=dpi)
    finally:
        plt.close(fig)
    return final_path


def _build_comparison_figure(
    targets: Sequence[str],
    *,
    partitions: Optional[Sequence[str]] = None,
    queries: Optional[Sequence[str]] = None,
    engines: Optional[Sequence[str]] = None,
    stat: str = "median",
    log_y: str = "auto",
    fmt: str = "png",
    dpi: int = 220,
    title: Optional[str] = None,
    results_dir: Optional[str] = None,
    repo: str = DEFAULT_CAPSULE_REPO,
    ref: str = DEFAULT_CAPSULE_REF,
    allow_remote: bool = True,
    verify_seal: bool = False,
):
    if len(targets) < 2:
        raise ValueError("plot_comparison requires at least 2 capsule targets.")
    if stat not in _VALID_STATS:
        raise ValueError(f"Unsupported stat {stat!r}; expected one of {sorted(_VALID_STATS)}")
    if log_y not in _VALID_LOG_Y:
        raise ValueError(f"Unsupported log_y {log_y!r}; expected one of {sorted(_VALID_LOG_Y)}")
    fmt_clean = fmt.lower().lstrip(".")
    if fmt_clean not in _SUPPORTED_FORMATS:
        raise ValueError(f"Unsupported format {fmt!r}; expected one of {sorted(_SUPPORTED_FORMATS)}")

    datasets: List[CapsuleData] = []
    for t in targets:
        d = load_capsule(
            t,
            results_dir=results_dir,
            repo=repo,
            ref=ref,
            allow_remote=allow_remote,
            verify_seal=verify_seal,
        )
        # Apply partition filter only if this capsule contains those partitions;
        # otherwise keep its native partition (enables cross-storage anchors like 014fb8f6 + 75e5b5b8).
        part_filter = partitions if (partitions and set(partitions) & set(d.partitions)) else None
        d = d.filter(partitions=part_filter, queries=queries, engines=engines)
        if not d.records:
            raise ValueError(f"No matching fragments remain in capsule '{d.exp_id}' after filtering.")
        datasets.append(d)

    # Shared query axis (preferred) or union of partitions
    shared_queries = sorted(
        set.intersection(*(set(d.queries) for d in datasets)),
        key=query_sort_key,
    )
    use_queries = len(shared_queries) >= 1 and any(len(d.queries) > 1 for d in datasets)
    if use_queries:
        x_keys = shared_queries
        x_label = "Query"
    else:
        x_keys = sorted(
            set.union(*(set(d.partitions) for d in datasets)),
            key=partition_sort_key,
        )
        x_label = "Partition"

    series: List[Tuple[str, List[Optional[FragmentRecord]], str]] = []
    used_colors: set[str] = set()
    color_idx = 0
    for d in datasets:
        part_pick = d.partitions[0]
        for eng in d.engines:
            lbl_base, base_color, _ = engine_style(eng, color_idx)
            # Differentiate series across capsules clearly
            label = f"{lbl_base} ({d.exp_id})"
            color = _pick_distinct_color(base_color, used_colors, color_idx)
            color_idx += 1
            if use_queries:
                by_q = {
                    r.query: r
                    for r in d.records
                    if r.engine == eng and r.partition == part_pick
                }
                recs = [by_q.get(k) for k in x_keys]
            else:
                by_p = {r.partition: r for r in d.records if r.engine == eng}
                recs = [by_p.get(k) for k in x_keys]
            series.append((label, recs, color))

    plt, ticker, np = _import_matplotlib()
    fig, ax = plt.subplots(figsize=(max(9.5, 1.55 * len(x_keys) + 2.5), 5.6), dpi=dpi)
    x = np.arange(len(x_keys))
    n_ser = max(1, len(series))
    width = min(0.76 / n_ser, 0.24)
    all_vals: List[float] = [
        rec.value(stat)
        for _, recs, _ in series
        for rec in recs
        if rec is not None and rec.value(stat) > 0
    ]
    use_log_preview = log_y == "always" or (
        log_y == "auto" and all_vals and (max(all_vals) / max(min(all_vals), 1e-9)) >= 10.0
    )

    for s_idx, (label, recs, color) in enumerate(series):
        offset = (s_idx - (n_ser - 1) / 2.0) * width
        vals = [r.value(stat) if r else 0.0 for r in recs]
        lo = [max(0.0, r.value(stat) - r.min_val) if r else 0.0 for r in recs]
        hi = [max(0.0, r.max_val - r.value(stat)) if r else 0.0 for r in recs]
        maxs = [r.max_val if r else 0.0 for r in recs]
        bars = ax.bar(
            x + offset,
            vals,
            width,
            label=label,
            color=color,
            alpha=0.92,
            yerr=[lo, hi],
            capsize=2.2,
            error_kw={"elinewidth": 0.85, "ecolor": "#334155"},
        )
        for bar, v, mx in zip(bars, vals, maxs):
            if v <= 0:
                continue
            y_pos = mx * 1.15 if use_log_preview else mx + max(all_vals or [1.0]) * 0.02
            ax.text(
                bar.get_x() + bar.get_width() / 2,
                y_pos,
                _format_duration_label(v),
                ha="center",
                va="bottom",
                fontsize=7.2,
                fontweight="bold",
                color="#1e293b",
                rotation=90,
            )

    use_log = _apply_log_policy(ax, ticker, all_vals, log_y)
    ax.set_xlabel(x_label, fontsize=10)
    scale_note = " — Log Scale" if use_log else ""
    ax.set_ylabel(f"{stat.capitalize()} Latency (s){scale_note}", fontsize=10)
    ax.set_xticks(x)
    ax.set_xticklabels([k.replace("_", "\n") for k in x_keys], fontsize=8.8)
    ax.legend(
        loc="upper center",
        ncol=min(4, n_ser),
        fontsize=8.3,
        frameon=True,
        bbox_to_anchor=(0.5, 1.12),
    )

    ids_joined = "_vs_".join(d.exp_id for d in datasets)
    main_title = title or f"Capsule Comparison: {' vs. '.join(d.exp_id for d in datasets)}"
    sub = "Sources: " + ", ".join(f"{d.exp_id} ({d.name})" for d in datasets)
    fig.suptitle(f"{main_title}\n{sub}", fontsize=11.5, fontweight="bold", y=0.99)
    fig.tight_layout(rect=[0, 0, 1, 0.86])
    return fig, ids_joined, fmt_clean


def render_comparison_bytes(
    targets: Sequence[str],
    *,
    partitions: Optional[Sequence[str]] = None,
    queries: Optional[Sequence[str]] = None,
    engines: Optional[Sequence[str]] = None,
    stat: str = "median",
    log_y: str = "auto",
    fmt: str = "png",
    dpi: int = 160,
    title: Optional[str] = None,
    results_dir: Optional[str] = None,
    repo: str = DEFAULT_CAPSULE_REPO,
    ref: str = DEFAULT_CAPSULE_REF,
    allow_remote: bool = True,
    verify_seal: bool = False,
) -> bytes:
    """Render a multi-capsule comparison figure strictly in memory (zero disk writes)."""
    fig, _, fmt_clean = _build_comparison_figure(
        targets,
        partitions=partitions,
        queries=queries,
        engines=engines,
        stat=stat,
        log_y=log_y,
        fmt=fmt,
        dpi=dpi,
        title=title,
        results_dir=results_dir,
        repo=repo,
        ref=ref,
        allow_remote=allow_remote,
        verify_seal=verify_seal,
    )
    plt, _, _ = _import_matplotlib()
    buf = io.BytesIO()
    try:
        fig.savefig(buf, format=fmt_clean, dpi=dpi)
    finally:
        plt.close(fig)
    return buf.getvalue()


def plot_comparison(
    targets: Sequence[str],
    out: str | Path,
    *,
    partitions: Optional[Sequence[str]] = None,
    queries: Optional[Sequence[str]] = None,
    engines: Optional[Sequence[str]] = None,
    stat: str = "median",
    log_y: str = "auto",
    fmt: str = "png",
    dpi: int = 220,
    title: Optional[str] = None,
    results_dir: Optional[str] = None,
    repo: str = DEFAULT_CAPSULE_REPO,
    ref: str = DEFAULT_CAPSULE_REF,
    allow_remote: bool = True,
    verify_seal: bool = False,
) -> Path:
    """Overlay two or more capsules side-by-side on shared queries or partitions."""
    fig, ids_joined, fmt_clean = _build_comparison_figure(
        targets,
        partitions=partitions,
        queries=queries,
        engines=engines,
        stat=stat,
        log_y=log_y,
        fmt=fmt,
        dpi=dpi,
        title=title,
        results_dir=results_dir,
        repo=repo,
        ref=ref,
        allow_remote=allow_remote,
        verify_seal=verify_seal,
    )
    out_path = Path(out)
    if out_path.suffix.lower().lstrip(".") in _SUPPORTED_FORMATS:
        final_path = out_path
        final_path.parent.mkdir(parents=True, exist_ok=True)
    else:
        out_path.mkdir(parents=True, exist_ok=True)
        final_path = out_path / f"compare_{ids_joined}.{fmt_clean}"

    plt, _, _ = _import_matplotlib()
    try:
        fig.savefig(final_path, dpi=dpi)
    finally:
        plt.close(fig)
    return final_path


__all__ = [
    "ENGINE_DISPLAY",
    "CapsuleData",
    "FragmentRecord",
    "bench_string",
    "detect_plot_kind",
    "discover_capsules",
    "engine_style",
    "load_capsule",
    "partition_sort_key",
    "plot_capsule",
    "plot_comparison",
    "query_sort_key",
    "render_capsule_bytes",
    "render_comparison_bytes",
]
