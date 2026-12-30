"""Pydantic-validated BenchPlot cube (`cube.json`) exporter for sqlbenchdag capsules.

Transforms a capsule's archived `experiment_config.yaml`, `metadata_<id>.json`,
`fragments/*.json`, and optional `integrity.seal` into a strictly validated
`benchplot.BenchPlotCube` JSON document ready for interactive `<bench-plot>`
exploration and catalog indexing.
"""
from __future__ import annotations

import csv
import datetime
import json
import logging
from pathlib import Path
import re
import statistics
from typing import Any, Dict, List, Optional

from benchplot import (
    BenchPlotCube,
    CubeMeta,
    CubeRecord,
    DimensionSpec,
    MetricPoint,
    MetricSpec,
    SeriesSpec,
)
import yaml

from .capsule_readme import _clean_query_label

logger = logging.getLogger("dagster")

_EXP_ID_RE = re.compile(r"^[0-9a-f]{8}$")
_SEAL_HEX_RE = re.compile(r"^[0-9a-fA-F]{16,64}$")

_SERIES_PALETTE = [
    "#2563eb",
    "#0d9488",
    "#d97706",
    "#dc2626",
    "#7c3aed",
    "#059669",
    "#db2777",
    "#475569",
]

_ENGINE_LABELS = {
    "datafusion": "DataFusion",
    "dfv": "DataFusion Variant (dfv)",
    "duckdb": "DuckDB",
    "duckdb_1_5": "DuckDB 1.5",
    "duckdb_2_0": "DuckDB 2.0",
    "lance": "Lance",
    "postgres": "PostgreSQL",
    "quack": "Quack",
}

_EXCLUDED_DIM_KEYS = frozenset(
    {
        "file_bytes",
        "footer_bytes",
        "size_bytes",
        "num_rows",
        "num_row_groups",
        "num_rgs_or_frags",
        "derived_selectivity",
    }
)


def _slugify(text: str, fallback: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", (text or "").lower())
    cleaned = cleaned.strip("-")
    if len(cleaned) < 2:
        cleaned = fallback.lower()
    cleaned = cleaned[:64].rstrip("-")
    if not cleaned or not cleaned[0].isalnum():
        cleaned = f"exp-{fallback.lower()}"
    return cleaned


def _humanize_dim_label(key: str) -> str:
    special = {
        "query": "Query",
        "arm": "Storage Arm",
        "scale": "Scale",
        "rows": "Rows",
        "row_group": "Row Group",
        "layout": "Layout",
        "codec": "Codec",
        "shredding": "Shredding",
        "object_store.mode": "Storage Mode",
    }
    if key in special:
        return special[key]
    return key.replace(".", " ").replace("_", " ").title()


def _sort_dim_values(values: List[str]) -> List[str]:
    """Order scale-like ('1m', '4m', 'rg64k') and query-like ('q0', 'q2', 'q19') values numerically."""
    scale_mult = {"k": 1_000, "m": 1_000_000, "g": 1_000_000_000}

    def _key(v: str):
        low = v.lower().strip()
        try:
            return (0, float(low), v)
        except ValueError:
            pass
        m = re.fullmatch(r"(?:rg)?(\d+(?:\.\d+)?)([kmg])", low)
        if m:
            return (0, float(m.group(1)) * scale_mult[m.group(2)], v)
        qm = re.fullmatch(r"([a-z_]+)(\d+)(.*)", low)
        if qm:
            return (0, float(qm.group(2)), f"{qm.group(1)}|{qm.group(3)}|{v}")
        return (1, 0.0, v)

    return sorted(values, key=_key)


def _read_seal_sha256(capsule_dir: Path) -> Optional[str]:
    seal_path = capsule_dir / "integrity.seal"
    try:
        text = seal_path.read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines():
        token = line.strip()
        if _SEAL_HEX_RE.fullmatch(token):
            return token.lower()
    return None


def _host_summary(metadata: Dict[str, Any]) -> Optional[str]:
    env = metadata.get("environment") or {}
    if not isinstance(env, dict):
        return None
    parts: List[str] = []
    os_name = env.get("os")
    machine = env.get("machine")
    if os_name or machine:
        parts.append(" ".join(str(x) for x in (os_name, machine) if x))
    if env.get("cpu_count_logical"):
        parts.append(f"{env['cpu_count_logical']} vCPU")
    if env.get("ram_total_gb") is not None:
        parts.append(f"{env['ram_total_gb']} GB RAM")
    return " · ".join(parts) if parts else None


def build_capsule_cube(
    capsule_dir: str | Path,
    *,
    source_uri: Optional[str] = None,
) -> Optional[BenchPlotCube]:
    """Build a strictly validated `BenchPlotCube` from a sqlbenchdag capsule directory.

    Returns `None` if the capsule contains no non-DNF fragment measurements.
    """
    cdir = Path(capsule_dir)
    exp_id = cdir.name
    if not _EXP_ID_RE.fullmatch(exp_id):
        # Fallback: look for metadata_<8hex>.json inside the directory
        meta_files = sorted(cdir.glob("metadata_*.json"))
        if meta_files:
            exp_id = meta_files[0].stem.replace("metadata_", "")

    cfg_path = cdir / "experiment_config.yaml"
    try:
        cfg: Dict[str, Any] = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    except OSError:
        cfg = {}

    meta_path = cdir / f"metadata_{exp_id}.json"
    try:
        metadata: Dict[str, Any] = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        metadata = {}

    frag_dir = cdir / "fragments"
    if not frag_dir.is_dir():
        return None

    parsed_frags: List[Dict[str, Any]] = []
    for fpath in sorted(frag_dir.glob("*.json")):
        try:
            payload = json.loads(fpath.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        metrics = payload.get("metrics") or {}
        if metrics.get("dnf") or metrics.get("duration_seconds") is None:
            continue
        parsed_frags.append(payload)

    if not parsed_frags:
        return None

    # Collect engines, queries, and scalar parameter dimensions
    engines_seen: List[str] = []
    raw_dim_values: Dict[str, set[str]] = {"query": set()}
    for payload in parsed_frags:
        fmeta = payload.get("meta") or {}
        eng = str(fmeta.get("engine") or "unknown")
        if eng not in engines_seen:
            engines_seen.append(eng)
        q_label = _clean_query_label(str(fmeta.get("asset") or ""), eng)
        raw_dim_values["query"].add(q_label)

        params = payload.get("parameters") or {}
        for k, v in params.items():
            if k in _EXCLUDED_DIM_KEYS or isinstance(v, (dict, list)) or v is None:
                continue
            raw_dim_values.setdefault(str(k), set()).add(str(v))

    # Keep dimensions that vary (>1 value) plus always retain `query` (or `partition` fallback)
    matrix_order = list(((cfg.get("execution") or {}).get("matrix") or {}).keys())
    dim_keys: List[str] = []
    for mk in matrix_order:
        if mk in raw_dim_values and len(raw_dim_values[mk]) > 0:
            dim_keys.append(mk)
    for k in sorted(raw_dim_values.keys()):
        if k not in dim_keys and (k == "query" or len(raw_dim_values[k]) > 1):
            dim_keys.append(k)
    if not dim_keys:
        dim_keys = ["query"]

    ordered_candidates = {"rows", "scale", "row_group", "selectivity", "layout"}
    dimensions: List[DimensionSpec] = []
    for dk in dim_keys:
        vals = _sort_dim_values(list(raw_dim_values[dk]))
        dimensions.append(
            DimensionSpec(
                key=dk,
                label=_humanize_dim_label(dk),
                ordered=(dk in ordered_candidates and len(vals) >= 2),
                values=vals,
                default=vals[0],
            )
        )

    # Pick default X-axis: first multi-valued ordered dim, else first multi-valued dim, else query
    default_x = next(
        (d.key for d in dimensions if d.ordered and len(d.values) >= 2),
        next((d.key for d in dimensions if len(d.values) >= 2), dimensions[0].key),
    )

    series_specs: List[SeriesSpec] = []
    for idx, eng in enumerate(sorted(engines_seen)):
        series_specs.append(
            SeriesSpec(
                id=eng,
                label=_ENGINE_LABELS.get(eng, eng),
                color=_SERIES_PALETTE[idx % len(_SERIES_PALETTE)],
            )
        )

    # Determine available metrics across all fragments
    has_init = any((p.get("metrics") or {}).get("init_seconds") is not None for p in parsed_frags)
    has_rss = any(
        (p.get("metrics") or {}).get("peak_rss_bytes") is not None
        or (p.get("metrics") or {}).get("peak_rss_mb") is not None
        for p in parsed_frags
    )
    has_http = any((p.get("metrics") or {}).get("http_requests") is not None for p in parsed_frags)

    metric_specs: List[MetricSpec] = [
        MetricSpec(
            key="duration_s",
            label="Execution Time",
            unit="s",
            direction="lower_is_better",
            decimals=4,
            default=True,
        )
    ]
    if has_init:
        metric_specs.append(
            MetricSpec(
                key="init_s",
                label="Cold Open / Init",
                unit="s",
                direction="lower_is_better",
                decimals=4,
            )
        )
    if has_rss:
        metric_specs.append(
            MetricSpec(
                key="peak_rss_mb",
                label="Peak Memory (RSS)",
                unit="MB",
                direction="lower_is_better",
                decimals=1,
            )
        )
    if has_http:
        metric_specs.append(
            MetricSpec(
                key="http_requests",
                label="HTTP Requests",
                unit="req",
                direction="lower_is_better",
                decimals=0,
            )
        )

    records: List[CubeRecord] = []
    for payload in parsed_frags:
        fmeta = payload.get("meta") or {}
        metrics = payload.get("metrics") or {}
        params = payload.get("parameters") or {}
        eng = str(fmeta.get("engine") or "unknown")
        q_label = _clean_query_label(str(fmeta.get("asset") or ""), eng)

        rec_dims: Dict[str, str] = {}
        for dk in dim_keys:
            if dk == "query":
                rec_dims[dk] = q_label
            elif dk in params and params[dk] is not None:
                rec_dims[dk] = str(params[dk])
            else:
                rec_dims[dk] = raw_dim_values[dk] and _sort_dim_values(list(raw_dim_values[dk]))[0]

        raw_durs = [float(x) for x in (metrics.get("durations_raw") or []) if x is not None]
        dur_val = float(statistics.median(raw_durs)) if raw_durs else float(metrics["duration_seconds"])
        rec_vals: Dict[str, MetricPoint] = {
            "duration_s": MetricPoint(
                value=round(dur_val, 6),
                min=round(min(raw_durs), 6) if raw_durs else None,
                max=round(max(raw_durs), 6) if raw_durs else None,
                n=len(raw_durs) if raw_durs else None,
            )
        }
        if has_init and metrics.get("init_seconds") is not None:
            rec_vals["init_s"] = MetricPoint(value=round(float(metrics["init_seconds"]), 6))
        if has_rss:
            if metrics.get("peak_rss_mb") is not None:
                rec_vals["peak_rss_mb"] = MetricPoint(value=round(float(metrics["peak_rss_mb"]), 2))
            elif metrics.get("peak_rss_bytes") is not None:
                rec_vals["peak_rss_mb"] = MetricPoint(
                    value=round(float(metrics["peak_rss_bytes"]) / (1024 * 1024), 2)
                )
        if has_http and metrics.get("http_requests") is not None:
            rec_vals["http_requests"] = MetricPoint(value=float(metrics["http_requests"]))

        records.append(CubeRecord(dims=rec_dims, series=eng, values=rec_vals))

    cfg_meta = cfg.get("meta") or {}
    title = str(cfg_meta.get("name") or f"SQLBenchDAG Capsule {exp_id}")
    suite_name = str((cfg.get("execution") or {}).get("test_suite") or "")
    slug = _slugify(suite_name or title, fallback=exp_id)
    ts = metadata.get("timestamp")
    created_at = (
        datetime.datetime.fromtimestamp(float(ts), tz=datetime.timezone.utc).isoformat()
        if isinstance(ts, (int, float))
        else None
    )

    cube_meta = CubeMeta(
        cube_id=exp_id,
        slug=slug,
        dataset=suite_name or None,
        host=_host_summary(metadata),
        seal_sha256=_read_seal_sha256(cdir),
        source_uri=source_uri
        or f"https://github.com/rctruta/sql-benchmarks-dagster/tree/main/sql_benchmarks/experiments/results/{exp_id}",
        created_at=created_at,
        tags=[t for t in (suite_name, *sorted(engines_seen)) if t],
    )

    return BenchPlotCube(
        schema_version="1.0",
        meta=cube_meta,
        title=title,
        subtitle=str(cfg_meta.get("description") or "").strip()[:240] or None,
        default_x=default_x,
        default_chart="auto",
        dimensions=dimensions,
        series=series_specs,
        metrics=metric_specs,
        records=records,
    )


def write_capsule_cube(
    capsule_dir: str | Path,
    *,
    out_path: Optional[str | Path] = None,
    source_uri: Optional[str] = None,
) -> Optional[Path]:
    """Generate and write validated `cube.json` for a capsule directory."""
    cdir = Path(capsule_dir)
    cube = build_capsule_cube(cdir, source_uri=source_uri)
    if cube is None:
        logger.debug("No non-DNF fragments in %s; skipping cube.json export.", cdir)
        return None
    dest = Path(out_path) if out_path is not None else (cdir / "cube.json")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(
        json.dumps(cube.model_dump(exclude_none=True), indent=2) + "\n",
        encoding="utf-8",
    )
    return dest


def write_raw_runs_csv(
    capsule_dir: str | Path,
    *,
    out_path: Optional[str | Path] = None,
) -> Optional[Path]:
    """Expand per-replication fragment arrays into a flat, sorted `raw_runs.csv`."""
    cdir = Path(capsule_dir)
    frag_dir = cdir / "fragments"
    if not frag_dir.is_dir():
        return None

    rows: List[Dict[str, Any]] = []
    extra_param_keys: set[str] = set()
    for fpath in sorted(frag_dir.glob("*.json")):
        try:
            payload = json.loads(fpath.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        fmeta = payload.get("meta") or {}
        metrics = payload.get("metrics") or {}
        params = payload.get("parameters") or {}
        raw_durs = metrics.get("durations_raw") or []
        if not raw_durs:
            continue
        raw_inits = metrics.get("init_seconds_raw") or metrics.get("init_raw") or []
        raw_rss = metrics.get("peak_rss_raw") or []
        round_pos = metrics.get("round_positions") or []

        scalar_params = {
            str(k): v
            for k, v in params.items()
            if not isinstance(v, (dict, list)) and v is not None
        }
        extra_param_keys.update(scalar_params.keys())

        for rep_idx, dur in enumerate(raw_durs):
            rss_mb = None
            if rep_idx < len(raw_rss) and raw_rss[rep_idx] is not None:
                raw_r = float(raw_rss[rep_idx])
                rss_mb = round(raw_r / (1024 * 1024), 2) if raw_r > 100_000 else round(raw_r, 2)
            elif metrics.get("peak_rss_mb") is not None:
                rss_mb = round(float(metrics["peak_rss_mb"]), 2)
            elif metrics.get("peak_rss_bytes") is not None:
                rss_mb = round(float(metrics["peak_rss_bytes"]) / (1024 * 1024), 2)

            init_s = (
                round(float(raw_inits[rep_idx]), 6)
                if rep_idx < len(raw_inits) and raw_inits[rep_idx] is not None
                else (
                    round(float(metrics["init_seconds"]), 6)
                    if metrics.get("init_seconds") is not None
                    else None
                )
            )
            row: Dict[str, Any] = {
                "Asset": str(fmeta.get("asset") or ""),
                "Partition": str(fmeta.get("partition") or ""),
                "Engine": str(fmeta.get("engine") or ""),
                "Replication": rep_idx + 1,
                "Round_Position": round_pos[rep_idx] if rep_idx < len(round_pos) else "",
                "Duration_Seconds": round(float(dur), 6),
                "Init_Seconds": "" if init_s is None else init_s,
                "Peak_RSS_MB": "" if rss_mb is None else rss_mb,
                "Row_Count": "" if metrics.get("row_count") is None else metrics["row_count"],
                "Result_Hash": "" if metrics.get("result_hash") is None else metrics["result_hash"],
                "Cache_Mode": str(metrics.get("cache_mode") or ""),
                "Storage_Mode": str(metrics.get("storage_mode") or ""),
            }
            for pk_name, pk_val in scalar_params.items():
                if pk_name not in row:
                    row[pk_name] = pk_val
            rows.append(row)

    if not rows:
        return None

    base_cols = [
        "Asset",
        "Partition",
        "Engine",
        "Replication",
        "Round_Position",
        "Duration_Seconds",
        "Init_Seconds",
        "Peak_RSS_MB",
        "Row_Count",
        "Result_Hash",
        "Cache_Mode",
        "Storage_Mode",
    ]
    extra_cols = sorted(k for k in extra_param_keys if k not in base_cols)
    fieldnames = base_cols + extra_cols

    rows.sort(key=lambda r: (r["Partition"], r["Asset"], r["Engine"], int(r["Replication"])))
    dest = Path(out_path) if out_path is not None else (cdir / "raw_runs.csv")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return dest


def collect_capsule_telemetry(capsule_dir: str | Path) -> Dict[str, Any]:
    """Collect isolated worker versions, S3 HEAD RTT, and physical Parquet layout audits."""
    cdir = Path(capsule_dir)
    worker_versions: Dict[str, str] = {}
    s3_rtt_samples: List[float] = []
    s3_bucket: Optional[str] = None
    s3_region: Optional[str] = None

    frag_dir = cdir / "fragments"
    if frag_dir.is_dir():
        for fpath in sorted(frag_dir.glob("*.json")):
            try:
                payload = json.loads(fpath.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            eng = str((payload.get("meta") or {}).get("engine") or "")
            metrics = payload.get("metrics") or {}
            for vkey in ("datafusion_version", "duckdb_version", "pylance_version"):
                if metrics.get(vkey) and eng:
                    worker_versions[eng] = str(metrics[vkey])
            if metrics.get("s3_head_rtt_ms") is not None:
                s3_rtt_samples.append(float(metrics["s3_head_rtt_ms"]))
            if metrics.get("s3_bucket"):
                s3_bucket = str(metrics["s3_bucket"])
            if metrics.get("s3_region"):
                s3_region = str(metrics["s3_region"])

    physical_layout: List[Dict[str, Any]] = []
    stats_dir = cdir / "data_stats"
    if stats_dir.is_dir():
        for lpath in sorted(stats_dir.glob("*.layout.json")):
            try:
                physical_layout.append(json.loads(lpath.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue

    out: Dict[str, Any] = {}
    if worker_versions:
        out["worker_versions"] = dict(sorted(worker_versions.items()))
    if s3_rtt_samples:
        out["s3_head_rtt_ms"] = {
            "median_ms": round(statistics.median(s3_rtt_samples), 2),
            "bucket": s3_bucket,
            "region": s3_region,
        }
    if physical_layout:
        out["physical_layout"] = physical_layout
    return out
