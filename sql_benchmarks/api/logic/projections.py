"""Granular projections over a completed experiment's fragments.

Each projection returns:
  - a small derived value (means, scaling factors, stability metrics, or
    a compact prose summary),
  - a `provenance` block naming the fragments consumed (fragment_keys,
    fragment_count, computed_at) — for eventual sealing (Fork B; see
    `docs/decisions_log.md`).

Same function backs three surfaces:
  - Python import: `from sql_benchmarks.api.logic.projections import ...`
  - REST endpoint: `sql_benchmarks/api/routers/results.py` (thin wrapper)
  - CLI: `sqlbench project <projection> <exp_id>` (thin wrapper)

Human-and-agent parity: whoever needs the projection gets it from the
surface most natural to them, hitting the same code path.
"""
from datetime import datetime, timezone
import re
from statistics import mean, stdev
from typing import Any

_TOKEN_SPLIT_RE = re.compile(r"[_\-\s]+")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _semantic_sort_key(part: str) -> tuple:
    """Sort partitions semantically.
    Numerical strings (e.g. '1000000') are sorted numerically.
    Size words (e.g. 'tiny', 'small', 'medium', 'large', 'xlarge', 'huge')
    are matched on whole delimiter-separated tokens so 'xlarge' does not
    collide with 'large' and 'tinyint' does not falsely match 'tiny'.
    Fallback to alphabetical string sort.
    """
    if not part:
        return (3, part)

    try:
        return (1, int(part))
    except ValueError:
        pass

    sizes = {"tiny": 0, "small": 1, "medium": 2, "large": 3, "xlarge": 4, "huge": 5}
    tokens = _TOKEN_SPLIT_RE.split(part.lower())
    for tok in tokens:
        if tok in sizes:
            return (2, sizes[tok], part)

    return (3, part)


def _is_ordinal_axis(partitions: list[str]) -> bool:
    """Return True when every partition on the axis is numerically or size-ordered."""
    if len(partitions) < 2:
        return False
    return all(_semantic_sort_key(p)[0] < 3 for p in partitions)


def _format_bytes_short(size_bytes: int) -> str:
    if size_bytes >= 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} MiB"
    if size_bytes >= 1024:
        return f"{size_bytes / 1024:.1f} KiB"
    return f"{size_bytes} B"


def _fragment_key(f) -> str:
    """`<asset>__<partition>` — matches the on-disk filename convention."""
    return f"{f.meta.asset}__{f.meta.partition}"


def _provenance(fragments) -> dict:
    """The `(fragment set, computed_at)` tuple every projection returns.

    Fork B pre-work: when the analysis becomes sealed alongside the
    measurement capsule, this block IS the provenance receipt — the exact
    set of fragments that produced the derived value, plus when the
    derivation ran."""
    return {
        "fragment_keys": sorted(_fragment_key(f) for f in fragments),
        "fragment_count": len(fragments),
        "computed_at": _now_iso(),
    }


def get_means_by_partition(exp_id: str, reader) -> dict:
    """Mean duration (and output_bytes when recorded) per (partition, engine).

    Preserves ``sample_count`` as fragment count for backwards compatibility,
    and also surfaces ``replication_count`` (total raw replications across
    those fragments) so callers don't have to guess why ``stability`` reports
    ``N`` replications while ``means`` reports ``1`` fragment.
    """
    fragments = reader.get_fragments(exp_id)
    grouped: dict[str, dict[str, list]] = {}
    for f in fragments:
        grouped.setdefault(f.meta.partition, {}).setdefault(f.meta.engine, []).append(f)
    partitions_out: dict[str, dict[str, dict]] = {}
    for part in sorted(grouped.keys()):
        partitions_out[part] = {}
        for eng in sorted(grouped[part].keys()):
            bucket = grouped[part][eng]
            non_dnf = [f for f in bucket if not f.metrics.dnf]
            active = non_dnf or bucket
            durations = [f.metrics.duration_seconds for f in active]
            rep_count = sum(
                len(f.metrics.durations_raw)
                if f.metrics.durations_raw
                else max(int(f.metrics.replication_factor or 1), 1)
                for f in active
            )
            entry: dict[str, Any] = {
                "mean_duration_seconds": round(mean(durations), 6),
                "sample_count": len(durations),
                "replication_count": rep_count,
            }
            if not non_dnf:
                entry["dnf"] = True
            out_bytes = [
                f.metrics.output_bytes
                for f in active
                if f.metrics.output_bytes is not None
            ]
            if out_bytes:
                entry["output_bytes"] = int(round(mean(out_bytes)))
            partitions_out[part][eng] = entry
    return {
        "experiment_id": exp_id,
        "partitions": partitions_out,
        "provenance": _provenance(fragments),
    }


def get_scaling_factor(exp_id: str, reader) -> dict:
    """For each engine, pairwise scaling factors across ordinal partitions.

    Partitions are sorted semantically using ``_semantic_sort_key`` so numeric
    row counts and size labels (tiny/small/medium/large) are ordered properly.
    For categorical/factorial matrices (e.g. ``snappy_rg64k_unshredded`` vs
    ``zstd3_rg256k_sparse``), adjacent/overall ratios are omitted and
    ``applicable=False`` is returned instead of misleading alphabetical ratios.
    """
    fragments = reader.get_fragments(exp_id)
    grouped: dict[str, dict[str, list]] = {}
    for f in fragments:
        if f.metrics.dnf:
            continue
        grouped.setdefault(f.meta.engine, {}).setdefault(f.meta.partition, []).append(
            f.metrics.duration_seconds
        )
    all_partitions = sorted(
        {f.meta.partition for f in fragments if f.meta.partition and not f.metrics.dnf},
        key=_semantic_sort_key,
    )
    ordinal = _is_ordinal_axis(all_partitions)

    engines_out: dict[str, dict] = {}
    for eng in sorted(grouped.keys()):
        parts_present = [p for p in all_partitions if p in grouped[eng]]
        means = [mean(grouped[eng][p]) for p in parts_present]
        adjacent: list = []
        overall: float | None = None
        if ordinal:
            for i in range(1, len(means)):
                if means[i - 1] > 0:
                    adjacent.append(round(means[i] / means[i - 1], 4))
                else:
                    adjacent.append(None)
            if len(means) >= 2 and means[0] > 0:
                overall = round(means[-1] / means[0], 4)
        engines_out[eng] = {
            "partitions_order": parts_present,
            "mean_durations": [round(m, 6) for m in means],
            "adjacent_ratios": adjacent,
            "overall_ratio": overall,
        }

    note = (
        "Partitions ordered semantically (e.g. small→medium→large or numerical scale)."
        if ordinal
        else (
            "Partitions are categorical (non-ordinal matrix); scaling ratios are "
            "omitted. Compare partitions directly via means or get_capsule_readme."
        )
    )
    return {
        "experiment_id": exp_id,
        "applicable": ordinal,
        "axis_type": "ordinal" if ordinal else "categorical",
        "note": note,
        "engines": engines_out,
        "provenance": _provenance(fragments),
    }


def get_replication_stability(exp_id: str, reader) -> dict:
    """Per (partition, engine): std, coefficient of variation, min, max
    across the raw per-replication durations.

    Uses `metrics.durations_raw` when present (post-#PR fragments);
    falls back to `[metrics.duration_seconds]` for older fragments that
    didn't capture the per-replication list. In the fallback case
    `sample_count == 1` and `std == 0` — a signal to the caller that
    this fragment's stability is not measurable from what was stored."""
    fragments = reader.get_fragments(exp_id)
    grouped: dict[str, dict[str, list]] = {}
    for f in fragments:
        raw = f.metrics.durations_raw or [f.metrics.duration_seconds]
        grouped.setdefault(f.meta.partition, {}).setdefault(f.meta.engine, []).extend(raw)

    partitions_out: dict[str, dict[str, dict]] = {}
    for part in sorted(grouped.keys()):
        partitions_out[part] = {}
        for eng in sorted(grouped[part].keys()):
            raw = grouped[part][eng]
            m = mean(raw)
            s = stdev(raw) if len(raw) >= 2 else 0.0
            cv = (s / m) if m > 0 else None
            partitions_out[part][eng] = {
                "mean_duration_seconds": round(m, 6),
                "std_duration_seconds": round(s, 6),
                "coefficient_of_variation": (round(cv, 4) if cv is not None else None),
                "min_duration_seconds": round(min(raw), 6),
                "max_duration_seconds": round(max(raw), 6),
                "sample_count": len(raw),
            }
    return {
        "experiment_id": exp_id,
        "partitions": partitions_out,
        "provenance": _provenance(fragments),
    }


def get_experiment_summary(exp_id: str, reader) -> dict:
    """A compact digest — the `format=summary` half of the "raw vs
    summary" fork named in `docs/decisions_log.md`.

    Combines config context (suite, tier, engine_params), means (including
    ``output_bytes`` when recorded), scaling ratios (when the partition axis
    is ordinal), and a prose ``narrative`` field.
    """
    fragments = reader.get_fragments(exp_id)
    config = reader.get_config(exp_id) or {}
    exec_block = config.get("execution") or {}
    meta_block = config.get("meta") or {}
    suite = exec_block.get("test_suite")
    raw_ep = exec_block.get("engine_params")
    engine_params = raw_ep if isinstance(raw_ep, dict) else {}
    raw_tier = meta_block.get("tier")
    tier = str(raw_tier).strip() if raw_tier else "undeclared"
    description = " ".join(str(meta_block.get("description") or meta_block.get("name") or "").split())

    engines = sorted({f.meta.engine for f in fragments})
    partitions = sorted({f.meta.partition for f in fragments if f.meta.partition})

    means = get_means_by_partition(exp_id, reader)
    scaling = get_scaling_factor(exp_id, reader)

    lines: list[str] = [
        f"Experiment {exp_id} — suite={suite or 'unknown'}, tier={tier}, "
        f"engines={engines}, partitions={partitions}."
    ]
    if engine_params:
        lines.append(f"  engine_params={engine_params}")
    for eng in engines:
        eng_cells = [
            (p, means["partitions"][p][eng])
            for p in partitions
            if eng in means["partitions"].get(p, {})
        ]
        if eng_cells:
            formatted = []
            for p, cell in eng_cells:
                dur_str = f"{cell['mean_duration_seconds'] * 1000:.2f}ms"
                if "output_bytes" in cell:
                    dur_str += f" ({_format_bytes_short(cell['output_bytes'])})"
                formatted.append(f"{p}={dur_str}")
            lines.append(f"  {eng}: " + ", ".join(formatted))
        eng_scaling = scaling["engines"].get(eng, {})
        if scaling["applicable"] and eng_scaling.get("overall_ratio") is not None:
            po = eng_scaling.get("partitions_order") or []
            if len(po) >= 2:
                lines.append(
                    f"    scaling {po[0]}→{po[-1]}: {eng_scaling['overall_ratio']}×"
                )

    meta_json = reader.get_metadata(exp_id) if hasattr(reader, "get_metadata") else None
    host_quietness = meta_json.get("host_quietness") if isinstance(meta_json, dict) else None

    summary = {
        "experiment_id": exp_id,
        "suite": suite,
        "tier": tier,
        "engine_params": engine_params,
        "description": description,
        "engines": engines,
        "partitions": partitions,
        "means": means["partitions"],
        "scaling_applicable": scaling["applicable"],
        "scaling": scaling["engines"],
        "narrative": "\n".join(lines),
        "provenance": _provenance(fragments),
    }
    if host_quietness is not None:
        summary["host_quietness"] = host_quietness
    return summary


def compare_two_experiments(baseline_id: str, candidate_id: str, reader) -> dict:
    """Compare overlapping ``(partition, engine)`` cells across two experiments.

    Surfaces latency deltas (``candidate - baseline``), percent change,
    speedup (``baseline / candidate``), output-byte deltas (when recorded),
    and each experiment's ``engine_params`` so A/B variables (e.g.
    ``fsync_output=false`` vs ``true``) are immediately legible.
    """
    base_means = get_means_by_partition(baseline_id, reader)
    cand_means = get_means_by_partition(candidate_id, reader)

    def _exp_context(exp_id: str) -> dict:
        cfg = reader.get_config(exp_id) or {}
        exec_block = cfg.get("execution") or {}
        meta_block = cfg.get("meta") or {}
        raw_ep = exec_block.get("engine_params")
        raw_tier = meta_block.get("tier")
        return {
            "experiment_id": exp_id,
            "suite": exec_block.get("test_suite"),
            "tier": str(raw_tier).strip() if raw_tier else "undeclared",
            "engine_params": raw_ep if isinstance(raw_ep, dict) else {},
        }

    base_parts = set(base_means["partitions"].keys())
    cand_parts = set(cand_means["partitions"].keys())
    overlap_parts = sorted(base_parts & cand_parts, key=_semantic_sort_key)

    comparisons: dict[str, dict[str, dict]] = {}
    for part in overlap_parts:
        base_engs = base_means["partitions"][part]
        cand_engs = cand_means["partitions"][part]
        shared_engs = sorted(set(base_engs.keys()) & set(cand_engs.keys()))
        if not shared_engs:
            continue
        comparisons[part] = {}
        for eng in shared_engs:
            b = base_engs[eng]
            c = cand_engs[eng]
            b_mean = b["mean_duration_seconds"]
            c_mean = c["mean_duration_seconds"]
            delta_s = round(c_mean - b_mean, 6)
            delta_pct = round(((c_mean - b_mean) / b_mean) * 100.0, 2) if b_mean > 0 else None
            speedup = round(b_mean / c_mean, 4) if c_mean > 0 else None
            row: dict[str, Any] = {
                "baseline_mean_seconds": b_mean,
                "candidate_mean_seconds": c_mean,
                "delta_seconds": delta_s,
                "delta_pct": delta_pct,
                "speedup_vs_baseline": speedup,
            }
            if "output_bytes" in b or "output_bytes" in c:
                b_bytes = b.get("output_bytes")
                c_bytes = c.get("output_bytes")
                row["baseline_output_bytes"] = b_bytes
                row["candidate_output_bytes"] = c_bytes
                if b_bytes is not None and c_bytes is not None:
                    row["output_bytes_delta"] = c_bytes - b_bytes
            comparisons[part][eng] = row

    return {
        "baseline": _exp_context(baseline_id),
        "candidate": _exp_context(candidate_id),
        "overlapping_partitions": list(comparisons.keys()),
        "baseline_only_partitions": sorted(base_parts - cand_parts, key=_semantic_sort_key),
        "candidate_only_partitions": sorted(cand_parts - base_parts, key=_semantic_sort_key),
        "comparisons": comparisons,
        "provenance": {
            "baseline_fragment_count": base_means["provenance"]["fragment_count"],
            "candidate_fragment_count": cand_means["provenance"]["fragment_count"],
            "computed_at": _now_iso(),
        },
    }


def get_means_by_benchmark(exp_id: str, reader) -> dict:
    """Mean duration per (benchmark, partition, engine) — the disaggregated
    view. Suites that encode the OBJECT of comparison as the benchmark
    (null_logic: 3VL vs hand-decomposed 2VL vs IS NOT DISTINCT FROM;
    selectivity: q_0_1_percent vs q_10_percent) are invisible to the
    partition-pooled projections — a reference-librarian run refused a
    paper-prep question for exactly this reason (2026-07-06). Additive:
    the pooled projections keep their shape."""
    fragments = reader.get_fragments(exp_id)
    grouped: dict = {}
    out_bytes_grouped: dict = {}
    for f in fragments:
        raw = f.metrics.durations_raw or [f.metrics.duration_seconds]
        key = (f.meta.asset, f.meta.partition, f.meta.engine)
        grouped.setdefault(key, []).extend(raw)
        if f.metrics.output_bytes is not None:
            out_bytes_grouped.setdefault(key, []).append(f.metrics.output_bytes)
    benchmarks: dict = {}
    for (asset, part, eng), raws in sorted(grouped.items()):
        m = mean(raws)
        s = stdev(raws) if len(raws) >= 2 else 0.0
        cell: dict[str, Any] = {
            "mean_duration_seconds": round(m, 6),
            "std_duration_seconds": round(s, 6),
            "sample_count": len(raws),
        }
        ob = out_bytes_grouped.get((asset, part, eng))
        if ob:
            cell["output_bytes"] = int(round(mean(ob)))
        benchmarks.setdefault(asset, {}).setdefault(part, {})[eng] = cell
    return {
        "experiment_id": exp_id,
        "benchmarks": benchmarks,
        "provenance": _provenance(fragments),
    }
