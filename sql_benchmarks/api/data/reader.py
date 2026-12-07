import glob
import json
import logging
import os
from typing import Any, Dict, List, Optional

import yaml

logger = logging.getLogger(__name__)

from ...constants import CONFIG_ARCHIVE_DIR, EXPERIMENTS_DIR, RESULTS_DIR
from ...utils.paths import safe_join
from ..models.results import (
    ExperimentSummary,
    Fragment,
    FragmentMeta,
    FragmentMetrics,
)


def _safe_path(base: str, *parts: str) -> Optional[str]:
    try:
        return safe_join(base, *parts)
    except ValueError:
        return None


class ResultReader:
    """Reads benchmark results from the filesystem. Stateless — reads on every call."""

    def list_experiment_ids(self) -> List[str]:
        if not os.path.isdir(RESULTS_DIR):
            return []
        return [
            d for d in os.listdir(RESULTS_DIR)
            if os.path.isdir(os.path.join(RESULTS_DIR, d))
        ]

    def get_metadata(self, exp_id: str) -> Optional[Dict]:
        path = _safe_path(RESULTS_DIR, exp_id, f"metadata_{exp_id}.json")
        if not path:
            return None
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return None

    def get_config(self, exp_id: str) -> Optional[Dict]:
        for path in (
            _safe_path(CONFIG_ARCHIVE_DIR, f"config_{exp_id}.yaml"),
            _safe_path(RESULTS_DIR, exp_id, "experiment_config.yaml"),
        ):
            if not path:
                continue
            try:
                with open(path, encoding="utf-8") as f:
                    return yaml.safe_load(f)
            except FileNotFoundError:
                continue
        return None

    def get_fragments(self, exp_id: str) -> List[Fragment]:
        frag_dir = _safe_path(RESULTS_DIR, exp_id, "fragments")
        if not frag_dir:
            return []
        pattern = os.path.join(frag_dir, "*.json")
        fragments = []
        for fpath in glob.glob(pattern):
            try:
                with open(fpath) as f:
                    data = json.load(f)
                if data.get("meta", {}).get("experiment_id") != exp_id:
                    continue
                meta = data.get("meta", {})
                metrics = data.get("metrics", {}) or {}
                raw_dur = metrics.get("duration_seconds")
                duration_seconds = float(raw_dur) if raw_dur is not None else 0.0
                raw_out_bytes = metrics.get("output_bytes")
                output_bytes = (
                    int(raw_out_bytes)
                    if isinstance(raw_out_bytes, (int, float))
                    and not isinstance(raw_out_bytes, bool)
                    else None
                )
                # Extract partition from filename: asset__PARTITION.json
                filename = os.path.splitext(os.path.basename(fpath))[0]
                partition = filename.split("__")[-1] if "__" in filename else "default"
                fragments.append(Fragment(
                    meta=FragmentMeta(
                        timestamp=meta.get("timestamp", ""),
                        experiment_id=meta.get("experiment_id", exp_id),
                        dagster_run_id=meta.get("dagster_run_id", ""),
                        engine=meta.get("engine", "unknown"),
                        asset=meta.get("asset", ""),
                        partition=partition,
                    ),
                    metrics=FragmentMetrics(
                        duration_seconds=duration_seconds,
                        replication_factor=int(metrics.get("replication_factor", 1)),
                        durations_raw=metrics.get("durations_raw"),
                        output_bytes=output_bytes,
                        dnf=bool(metrics.get("dnf", False)),
                    ),
                    parameters=data.get("parameters", {}),
                ))
            except Exception as exc:
                logger.debug("Skipping unreadable fragment %s: %s", fpath, exc)
                continue
        return fragments

    def has_csv(self, exp_id: str) -> bool:
        path = _safe_path(RESULTS_DIR, exp_id, f"{exp_id}.csv")
        return bool(path and os.path.exists(path))

    def has_dashboard(self, exp_id: str) -> bool:
        path = _safe_path(RESULTS_DIR, exp_id, f"{exp_id}.html")
        return bool(path and os.path.exists(path))

    def build_summary(self, exp_id: str) -> ExperimentSummary:
        fragments = self.get_fragments(exp_id)
        config = self.get_config(exp_id)
        metadata = self.get_metadata(exp_id)

        engines = list({f.meta.engine for f in fragments})
        partitions = list({f.meta.partition for f in fragments})
        suite = None
        if config:
            suite = config.get("execution", {}).get("test_suite")

        return ExperimentSummary(
            experiment_id=exp_id,
            suite=suite,
            engines=engines,
            partition_count=len(partitions),
            fragment_count=len(fragments),
            has_csv=self.has_csv(exp_id),
            has_dashboard=self.has_dashboard(exp_id),
            created_at=metadata.get("timestamp") if metadata else None,
        )

    def filter_experiments(
        self,
        suite: Optional[str] = None,
        engine: Optional[str] = None,
    ) -> List[ExperimentSummary]:
        summaries = []
        for exp_id in self.list_experiment_ids():
            summary = self.build_summary(exp_id)
            if suite and summary.suite != suite:
                continue
            if engine and engine not in summary.engines:
                continue
            summaries.append(summary)
        return summaries

    def is_queued(self, exp_id: str) -> bool:
        path = _safe_path(EXPERIMENTS_DIR, "queue", f"{exp_id}.yaml")
        return bool(path and os.path.exists(path))

    def is_complete(self, exp_id: str) -> bool:
        path = _safe_path(CONFIG_ARCHIVE_DIR, f"config_{exp_id}.yaml")
        return bool(path and os.path.exists(path))

    def results_exist(self, exp_id: str) -> bool:
        path = _safe_path(RESULTS_DIR, exp_id)
        return bool(path and os.path.isdir(path))

    def has_failure(self, exp_id: str) -> bool:
        from ...failure_marker import has_failure as _has_failure
        return _has_failure(RESULTS_DIR, exp_id)

    def get_failure(self, exp_id: str) -> Optional[Dict]:
        from ...failure_marker import read_failure_marker
        return read_failure_marker(RESULTS_DIR, exp_id)

    def is_running(self, exp_id: str) -> bool:
        """True if the coordinator has picked up this exp_id and started
        execution but not yet finalized/failed. Distinguishes `queued but
        not started` from `running now` — see running_marker.py."""
        from ...running_marker import has_running_marker
        return has_running_marker(RESULTS_DIR, exp_id)
