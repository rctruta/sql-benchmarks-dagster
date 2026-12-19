"""Deterministic round-by-round interleaved execution schedules and paired statistics.

Adapts Apache DataFusion's ABBA lockstep methodology (`benchmarks/interleave.py`)
to multi-engine Dagster benchmark steps:
  - For 2 engines `[A, B]`: exact ABBA counterbalancing (`[A, B], [B, A], ...`)
    cancels both monotonic thermal/CPU drift and same-engine carryover bias.
  - For `k >= 3` engines: mirrored cyclic rotations ensure every engine visits
    every round position symmetrically across `2 * k` rounds.
  - Optional `seeded_random` strategy uses SHA-256 keyed deterministic ordering
    (zero reliance on Python's non-cryptographic `random` PRNG).
"""
from __future__ import annotations

import hashlib
import math
import statistics
from typing import Any, Dict, List, Optional, Sequence, Tuple

INTERLEAVE_STRATEGIES = frozenset({"abba", "seeded_random"})
MIN_PAIRS_FOR_CI = 6


def validate_interleave_config(execution: Optional[Dict[str, Any]]) -> Tuple[bool, str, int]:
    """Validate and extract `(interleaved, interleave_strategy, interleave_seed)`."""
    exec_cfg = execution or {}
    interleaved = exec_cfg.get("interleaved", False)
    if not isinstance(interleaved, bool):
        raise ValueError(
            f"execution.interleaved must be a boolean, got {interleaved!r}"
        )

    strategy = str(exec_cfg.get("interleave_strategy", "abba")).strip().lower()
    if strategy not in INTERLEAVE_STRATEGIES:
        raise ValueError(
            f"Unknown execution.interleave_strategy {strategy!r}. "
            f"Allowed: {sorted(INTERLEAVE_STRATEGIES)}"
        )

    seed = exec_cfg.get("interleave_seed", 42)
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError(
            f"execution.interleave_seed must be an integer, got {seed!r}"
        )

    return interleaved, strategy, seed


def build_round_schedule(
    engines: Sequence[str],
    replications: int,
    *,
    strategy: str = "abba",
    seed: int = 42,
) -> List[List[str]]:
    """Return a list of `replications` engine orderings (one per interleaved round)."""
    ordered = list(engines)
    if not ordered:
        raise ValueError("build_round_schedule requires at least one engine")
    if isinstance(replications, bool) or not isinstance(replications, int) or replications <= 0:
        raise ValueError(f"replications must be a positive integer, got {replications!r}")
    norm_strategy = str(strategy).strip().lower()
    if norm_strategy not in INTERLEAVE_STRATEGIES:
        raise ValueError(
            f"Unknown interleave strategy {strategy!r}. Allowed: {sorted(INTERLEAVE_STRATEGIES)}"
        )

    schedule: List[List[str]] = []
    n_engines = len(ordered)

    if norm_strategy == "abba":
        for round_idx in range(replications):
            if n_engines == 2:
                order = ordered if (round_idx % 2 == 0) else list(reversed(ordered))
            else:
                block = round_idx // 2
                rot = block % n_engines
                rotated = ordered[rot:] + ordered[:rot]
                order = rotated if (round_idx % 2 == 0) else list(reversed(rotated))
            schedule.append(list(order))
        return schedule

    # Deterministic SHA-256 keyed permutation per round
    for round_idx in range(replications):
        order = sorted(
            ordered,
            key=lambda eng: hashlib.sha256(f"{seed}:{round_idx}:{eng}".encode("utf-8")).digest(),
        )
        schedule.append(order)
    return schedule


def median_ci95_rel_half_width(samples: Sequence[float]) -> Optional[float]:
    """Distribution-free 95% CI half-width of the median as a fraction of the median.

    Matches `median_ci_rel_half_width` in Apache DataFusion's `sampler.rs` /
    `interleave.py`. Returns `None` when fewer than `MIN_PAIRS_FOR_CI` (6)
    samples are available.
    """
    n = len(samples)
    if n < MIN_PAIRS_FOR_CI:
        return None
    ordered = sorted(float(x) for x in samples)
    spread = 0.98 * math.sqrt(n)
    lo = max(0, math.floor(n / 2 - spread))
    hi = min(n - 1, math.ceil(n / 2 + spread))
    med = float(statistics.median(ordered))
    if med <= 0.0:
        return 0.0
    return (ordered[hi] - ordered[lo]) / 2.0 / med


def compute_paired_stats(
    durations_by_engine: Dict[str, Sequence[float]],
) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """Compute per-round paired speedup ratios (`engine / peer`) for all engine pairs."""
    engines = sorted(durations_by_engine.keys())
    result: Dict[str, Dict[str, Dict[str, Any]]] = {e: {} for e in engines}

    for eng in engines:
        eng_durs = list(durations_by_engine[eng])
        for peer in engines:
            if peer == eng:
                continue
            peer_durs = list(durations_by_engine[peer])
            n_common = min(len(eng_durs), len(peer_durs))
            ratios: List[float] = []
            for idx in range(n_common):
                a = float(eng_durs[idx])
                b = float(peer_durs[idx])
                if a >= 0.0 and b > 0.0:
                    ratios.append(round(a / b, 6))
            if not ratios:
                continue
            ci = median_ci95_rel_half_width(ratios)
            result[eng][peer] = {
                "n_pairs": len(ratios),
                "median_ratio": round(float(statistics.median(ratios)), 6),
                "ratios_raw": ratios,
                "ci95_rel_half_width": round(ci, 6) if ci is not None else None,
            }
    return result
