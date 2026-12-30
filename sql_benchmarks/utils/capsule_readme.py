"""Pydantic-validated capsule README.md generator.

Derives a succinct, human- and machine-readable README.md strictly from the
capsule's own archived artifacts (``experiment_config.yaml``,
``metadata_<id>.json``, and ``fragments/*.json``) using frozen Pydantic V2
models (``extra="forbid"``) and a sandboxed Jinja2 Markdown template.

Zero hand-written experiment prose is ever hardcoded here. In
``ExperimentCoordinator``, ``write_capsule_readme`` runs immediately before
``generate_integrity_seal`` so ``README.md`` is covered by ``integrity.seal``.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import statistics
from pathlib import Path
from typing import Any, Dict, List, Optional

import jinja2
from jinja2.sandbox import SandboxedEnvironment
import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

_EXP_ID_RE = re.compile(r"^[0-9a-f]{8}$")
_ASSET_PREFIX_RE = re.compile(r"^e_[0-9a-f]{8}__")
_TEMPLATE_PATH = Path(__file__).resolve().parent.parent / "templates" / "capsule_readme.md.j2"
DEFAULT_MAX_SUMMARY_ROWS = 50


def _sanitize_cell(value: Any) -> str:
    """Escape pipe characters and collapse newlines so values never break GFM tables."""
    text = str(value).replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    return text.replace("|", "\\|").strip()


def _format_bytes(size_bytes: Optional[int]) -> str:
    if size_bytes is None:
        return "—"
    if size_bytes >= 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} MiB"
    if size_bytes >= 1024:
        return f"{size_bytes / 1024:.1f} KiB"
    return f"{size_bytes} B"


def _clean_query_label(asset_name: str, engine: str) -> str:
    """Turn ``e_<id>__<engine>_benchmark_<query>`` into ``<query>``."""
    label = _ASSET_PREFIX_RE.sub("", asset_name)
    eng_marker = f"{engine}_benchmark_"
    if label.startswith(eng_marker):
        return label[len(eng_marker) :]
    if "_benchmark_" in label:
        return label.split("_benchmark_", 1)[1]
    return label


class CapsuleEnvironment(BaseModel):
    """Hardware & runtime environment captured in ``metadata_<id>.json``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    os: Optional[str] = None
    machine: Optional[str] = None
    cpu_count_physical: Optional[int] = None
    cpu_count_logical: Optional[int] = None
    ram_total_gb: Optional[float] = None
    python: Optional[str] = None
    duckdb: Optional[str] = None
    dagster: Optional[str] = None
    polars: Optional[str] = None

    def to_summary(self) -> str:
        parts: List[str] = []
        os_arch = " ".join(p for p in (self.os, self.machine) if p)
        if os_arch:
            parts.append(os_arch)
        if self.cpu_count_physical and self.cpu_count_logical:
            if self.cpu_count_physical == self.cpu_count_logical:
                parts.append(f"{self.cpu_count_physical} cores")
            else:
                parts.append(f"{self.cpu_count_physical}C/{self.cpu_count_logical}T")
        elif self.cpu_count_logical:
            parts.append(f"{self.cpu_count_logical} logical CPUs")
        if self.ram_total_gb is not None:
            parts.append(f"{self.ram_total_gb:.1f} GB RAM")
        if self.python:
            parts.append(f"Python {self.python}")
        if self.duckdb:
            parts.append(f"DuckDB {self.duckdb}")
        if self.dagster:
            parts.append(f"Dagster {self.dagster}")
        return " · ".join(parts) if parts else "not recorded"


class CapsuleResultRow(BaseModel):
    """Single aggregated (partition, engine, query) row derived from a fragment JSON."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    partition: str
    engine: str
    query_label: str
    median_s: Optional[float] = None
    mean_s: Optional[float] = None
    min_s: Optional[float] = None
    max_s: Optional[float] = None
    replications: int = Field(default=0, ge=0)
    dnf: bool = False
    output_bytes: Optional[int] = Field(default=None, ge=0)

    @property
    def median_display(self) -> str:
        return "—" if self.dnf or self.median_s is None else f"{self.median_s:.3f}"

    @property
    def range_display(self) -> str:
        if self.dnf or self.min_s is None or self.max_s is None:
            return "—"
        if self.replications <= 1 or abs(self.max_s - self.min_s) < 1e-9:
            return f"{self.min_s:.3f}"
        return f"{self.min_s:.3f}–{self.max_s:.3f}"

    @property
    def output_size_display(self) -> str:
        return _format_bytes(self.output_bytes)

    @property
    def status(self) -> str:
        return "DNF" if self.dnf else "OK"


class CapsuleArtifactLink(BaseModel):
    """Verified relative link to an artifact inside the capsule directory."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    label: str
    rel_path: str
    description: str


class CapsuleCard(BaseModel):
    """Strict, immutable Pydantic contract for a capsule's README.md."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    experiment_id: str
    name: str
    objective: Optional[str] = None
    tier: str = "undeclared"
    test_suite: str
    engines: List[str]
    replication: int = Field(ge=1)
    partition_count: int = Field(ge=0)
    run_timestamp_utc: str
    generator: str
    dataset_source: Optional[str] = None
    external_parquet: Optional[bool] = None
    dataset_seed: Optional[int] = None
    matrix_dimensions: Dict[str, List[str]] = Field(default_factory=dict)
    engine_params: Dict[str, str] = Field(default_factory=dict)
    worker_versions_summary: Optional[str] = None
    environment: CapsuleEnvironment
    host_quietness_summary: Optional[str] = None
    s3_rtt_summary: Optional[str] = None
    cloud_reproduce_doc: Optional[str] = None
    results: List[CapsuleResultRow] = Field(default_factory=list)
    max_summary_rows: int = Field(default=DEFAULT_MAX_SUMMARY_ROWS, ge=1)
    artifacts: List[CapsuleArtifactLink] = Field(default_factory=list)
    verify_command: str

    @field_validator("experiment_id")
    @classmethod
    def _validate_exp_id(cls, value: str) -> str:
        if not _EXP_ID_RE.match(value):
            raise ValueError(f"Invalid capsule experiment_id: {value!r} (expected 8 lowercase hex chars)")
        return value

    @property
    def environment_summary(self) -> str:
        return self.environment.to_summary()

    @property
    def total_result_rows(self) -> int:
        return len(self.results)

    @property
    def displayed_results(self) -> List[CapsuleResultRow]:
        return self.results[: self.max_summary_rows]

    @property
    def truncated(self) -> bool:
        return len(self.results) > self.max_summary_rows

    @property
    def dnf_count(self) -> int:
        return sum(1 for row in self.results if row.dnf)

    @property
    def has_output_bytes(self) -> bool:
        return any(row.output_bytes is not None for row in self.results)


def _read_yaml_file(path: Path) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as fh:
        raw = fh.read()
    parsed = yaml.safe_load(raw) or {}
    if not isinstance(parsed, dict):
        raise ValueError(f"Expected YAML mapping in {path}")
    return parsed


def _read_metadata_file(capsule_path: Path, exp_id: str) -> Dict[str, Any]:
    meta_path = capsule_path / f"metadata_{exp_id}.json"
    try:
        with open(meta_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {meta_path}")
    return data


def _format_utc_timestamp(ts_value: Any) -> str:
    if isinstance(ts_value, (int, float)):
        dt = datetime.datetime.fromtimestamp(ts_value, tz=datetime.timezone.utc)
        return dt.strftime("%Y-%m-%d %H:%M:%S UTC")
    if isinstance(ts_value, str) and ts_value.strip():
        return _sanitize_cell(ts_value)
    return "unknown"


def _extract_external_parquet(dataset_cfg: Dict[str, Any]) -> Optional[bool]:
    tables = dataset_cfg.get("tables")
    if not isinstance(tables, dict):
        return None
    flags = [
        bool(tdef["external_parquet"])
        for tdef in tables.values()
        if isinstance(tdef, dict) and "external_parquet" in tdef
    ]
    if not flags:
        return None
    if len(set(flags)) == 1:
        return flags[0]
    return None


def _load_fragment_rows(capsule_path: Path) -> List[CapsuleResultRow]:
    frag_dir = capsule_path / "fragments"
    try:
        entries = sorted(os.scandir(frag_dir), key=lambda e: e.name)
    except FileNotFoundError:
        return []

    rows: List[CapsuleResultRow] = []
    for entry in entries:
        if not entry.is_file() or not entry.name.endswith(".json"):
            continue
        with open(entry.path, "r", encoding="utf-8") as fh:
            payload = json.load(fh)
        meta = payload.get("meta") or {}
        metrics = payload.get("metrics") or {}

        partition = _sanitize_cell(meta.get("partition", "unknown"))
        engine = _sanitize_cell(meta.get("engine", "unknown"))
        asset = str(meta.get("asset", "unknown"))
        query_label = _sanitize_cell(_clean_query_label(asset, engine))
        dnf = bool(metrics.get("dnf", False))

        raw_durations = metrics.get("durations_raw")
        valid_durations: List[float] = []
        if isinstance(raw_durations, list):
            valid_durations = [
                float(x) for x in raw_durations if isinstance(x, (int, float))
            ]
        elif isinstance(metrics.get("duration_seconds"), (int, float)):
            valid_durations = [float(metrics["duration_seconds"])]

        median_s = statistics.median(valid_durations) if (valid_durations and not dnf) else None
        mean_s = statistics.mean(valid_durations) if (valid_durations and not dnf) else None
        min_s = min(valid_durations) if (valid_durations and not dnf) else None
        max_s = max(valid_durations) if (valid_durations and not dnf) else None

        replications = int(metrics.get("replication_factor") or len(valid_durations))
        raw_out_bytes = metrics.get("output_bytes")
        output_bytes = int(raw_out_bytes) if isinstance(raw_out_bytes, (int, float)) and not isinstance(raw_out_bytes, bool) else None

        rows.append(
            CapsuleResultRow(
                partition=partition,
                engine=engine,
                query_label=query_label,
                median_s=median_s,
                mean_s=mean_s,
                min_s=min_s,
                max_s=max_s,
                replications=replications,
                dnf=dnf,
                output_bytes=output_bytes,
            )
        )

    rows.sort(key=lambda r: (r.query_label, r.engine, r.partition))
    return rows


def _discover_artifacts(
    capsule_path: Path,
    exp_id: str,
    *,
    include_pending_seal: bool,
) -> List[CapsuleArtifactLink]:
    candidates = [
        (
            "experiment_config.yaml",
            "experiment_config.yaml",
            "Byte-faithful source experiment contract archived verbatim",
            False,
        ),
        (
            f"metadata_{exp_id}.json",
            f"metadata_{exp_id}.json",
            "Run timestamp, software/hardware environment, and build SHA",
            False,
        ),
        (
            f"{exp_id}.csv",
            f"{exp_id}.csv",
            "Authoritative flattened benchmark summary table (CSV)",
            False,
        ),
        (
            "raw_runs.csv",
            "raw_runs.csv",
            "Per-replication raw execution log across all runs",
            False,
        ),
        (
            "fragments/",
            "fragments/",
            "Raw per-(engine, query, partition) JSON fragments with per-replication timings",
            True,
        ),
        (
            "cube.json",
            "cube.json",
            "Pydantic-validated BenchPlot interactive cube (`benchplot` schema v1.0)",
            False,
        ),
        (
            "explain/",
            "explain/",
            "Verbatim engine `EXPLAIN ANALYZE` execution plans and scan metrics",
            True,
        ),
        (
            "queries/",
            "queries/",
            "Exact dialect SQL queries executed by the selected engines",
            True,
        ),
        (
            "data_stats/",
            "data_stats/",
            "Input dataset quality and schema profile artifacts",
            True,
        ),
        (
            f"{exp_id}.html",
            f"{exp_id}.html",
            "WIP — experimental Plotly charts (use the CSV and fragments above as authoritative)",
            False,
        ),
        (
            "integrity.seal",
            "integrity.seal",
            "SHA-256 tamper-evidence seal covering every file in this capsule",
            False,
        ),
        (
            "integrity.seal.ots",
            "integrity.seal.ots",
            "OpenTimestamps Bitcoin attestation proof for `integrity.seal`",
            False,
        ),
    ]

    links: List[CapsuleArtifactLink] = []
    for label, rel_path, description, is_dir in candidates:
        target = capsule_path / rel_path.rstrip("/")
        exists = target.is_dir() if is_dir else target.is_file()
        if not exists and include_pending_seal and rel_path == "integrity.seal":
            exists = True
        if exists:
            links.append(
                CapsuleArtifactLink(
                    label=label,
                    rel_path=rel_path,
                    description=description,
                )
            )
    return links


def _format_host_quietness(raw_hq: Any) -> Optional[str]:
    if not isinstance(raw_hq, dict) or not raw_hq:
        return None
    status = _sanitize_cell(raw_hq.get("status") or "unknown")
    parts: List[str] = []
    if isinstance(raw_hq.get("cpu_percent"), (int, float)):
        parts.append(f"CPU {float(raw_hq['cpu_percent']):.1f}%")
    if isinstance(raw_hq.get("load_1m"), (int, float)):
        load_str = f"load {float(raw_hq['load_1m']):.2f}"
        if isinstance(raw_hq.get("load_per_core"), (int, float)):
            load_str += f" ({float(raw_hq['load_per_core']):.2f}/core)"
        parts.append(load_str)
    if isinstance(raw_hq.get("ram_available_gb"), (int, float)):
        parts.append(f"{float(raw_hq['ram_available_gb']):.1f} GB RAM free")
    override_tag = " [override_used=true]" if raw_hq.get("override_used") else ""
    detail = f" ({', '.join(parts)})" if parts else ""
    return f"{status}{override_tag}{detail}"


def build_capsule_card(
    capsule_dir: str | Path,
    *,
    include_pending_seal: bool = False,
    max_summary_rows: int = DEFAULT_MAX_SUMMARY_ROWS,
) -> CapsuleCard:
    """Parse and validate a capsule directory into a frozen ``CapsuleCard``."""
    capsule_path = Path(capsule_dir).resolve()
    exp_id = capsule_path.name
    if not _EXP_ID_RE.match(exp_id):
        raise ValueError(
            f"Capsule directory basename must be an 8-hex Experiment ID, got {exp_id!r}"
        )

    cfg = _read_yaml_file(capsule_path / "experiment_config.yaml")
    meta_cfg = cfg.get("meta") or {}
    exec_cfg = cfg.get("execution") or {}
    dataset_cfg = cfg.get("dataset") or {}
    run_meta = _read_metadata_file(capsule_path, exp_id)

    raw_env = run_meta.get("environment") or {}
    env = CapsuleEnvironment(
        os=raw_env.get("os"),
        machine=raw_env.get("machine"),
        cpu_count_physical=raw_env.get("cpu_count_physical"),
        cpu_count_logical=raw_env.get("cpu_count_logical") or raw_env.get("cpus"),
        ram_total_gb=raw_env.get("ram_total_gb") if raw_env.get("ram_total_gb") is not None else raw_env.get("ram_gb"),
        python=raw_env.get("python"),
        duckdb=raw_env.get("duckdb"),
        dagster=raw_env.get("dagster"),
        polars=raw_env.get("polars"),
    )

    matrix_raw = exec_cfg.get("matrix") or exec_cfg.get("dimensions") or {}
    matrix_dimensions: Dict[str, List[str]] = {}
    if isinstance(matrix_raw, dict):
        for dim in sorted(matrix_raw.keys()):
            vals = matrix_raw[dim]
            val_list = vals if isinstance(vals, list) else [vals]
            matrix_dimensions[_sanitize_cell(dim)] = [_sanitize_cell(v) for v in val_list]

    partition_count = 1 if matrix_dimensions else 0
    for vals in matrix_dimensions.values():
        partition_count *= max(len(vals), 1)

    engine_params_raw = exec_cfg.get("engine_params") or {}
    engine_params: Dict[str, str] = {}
    if isinstance(engine_params_raw, dict):
        for eng in sorted(engine_params_raw.keys()):
            engine_params[_sanitize_cell(eng)] = _sanitize_cell(
                json.dumps(engine_params_raw[eng], sort_keys=True)
            )

    results = _load_fragment_rows(capsule_path)
    if partition_count == 0 and results:
        partition_count = len({r.partition for r in results})

    raw_name = str(meta_cfg.get("name") or f"Experiment {exp_id}").strip()
    raw_desc = meta_cfg.get("description")
    objective = str(raw_desc).strip() if raw_desc and str(raw_desc).strip() else None
    raw_tier = str(meta_cfg.get("tier") or "").strip()
    tier = raw_tier if raw_tier else "undeclared"

    engines = [_sanitize_cell(e) for e in (exec_cfg.get("engines") or [])]
    test_suite = _sanitize_cell(exec_cfg.get("test_suite") or "unknown")
    replication = int(exec_cfg.get("replication") or 1)

    raw_seed = run_meta.get("dataset_seed")
    if raw_seed is None:
        raw_seed = dataset_cfg.get("seed")
    dataset_seed = int(raw_seed) if isinstance(raw_seed, int) and not isinstance(raw_seed, bool) else None

    artifacts = _discover_artifacts(
        capsule_path,
        exp_id,
        include_pending_seal=include_pending_seal,
    )

    hq_summary = _format_host_quietness(run_meta.get("host_quietness"))
    if hq_summary is None:
        hq_before = _format_host_quietness(run_meta.get("host_quietness_before"))
        hq_after = _format_host_quietness(run_meta.get("host_quietness_after"))
        if hq_before and hq_after:
            hq_summary = f"before: {hq_before} · after: {hq_after}"
        else:
            hq_summary = hq_before or hq_after

    s3_info = run_meta.get("s3_info")
    s3_head_rtt = run_meta.get("s3_head_rtt_ms")
    s3_rtt_summary: Optional[str] = None
    cloud_reproduce_doc: Optional[str] = None
    if isinstance(s3_info, dict) and s3_info.get("warm_head_rtt_median_ms") is not None:
        reg = _sanitize_cell(s3_info.get("region") or "us-east-1")
        rtt = float(s3_info["warm_head_rtt_median_ms"])
        s3_rtt_summary = f"`{reg}` · warm HEAD RTT median `{rtt:.2f} ms`"
        cloud_reproduce_doc = "../../../../cloud/ec2/README.md"
    elif isinstance(s3_head_rtt, dict) and s3_head_rtt.get("median_ms") is not None:
        reg = _sanitize_cell(s3_head_rtt.get("region") or "us-east-1")
        rtt = float(s3_head_rtt["median_ms"])
        s3_rtt_summary = f"`{reg}` · warm HEAD RTT median `{rtt:.2f} ms`"
        cloud_reproduce_doc = "../../../../cloud/ec2/README.md"

    raw_wv = run_meta.get("worker_versions")
    worker_versions_summary: Optional[str] = None
    if isinstance(raw_wv, dict) and raw_wv:
        wv_parts = [
            f"`{_sanitize_cell(eng)} {_sanitize_cell(ver)}`"
            for eng, ver in sorted(raw_wv.items())
            if ver
        ]
        if wv_parts:
            worker_versions_summary = " · ".join(wv_parts)

    ts_raw = run_meta.get("timestamp") or run_meta.get("timestamp_utc")
    default_gen = "sqlbenchdag (ec2-c7gd.2xlarge)" if s3_rtt_summary else "sqlbenchdag"

    return CapsuleCard(
        experiment_id=exp_id,
        name=_sanitize_cell(raw_name),
        objective=objective,
        tier=_sanitize_cell(tier),
        test_suite=test_suite,
        engines=engines,
        replication=replication,
        partition_count=partition_count,
        run_timestamp_utc=_format_utc_timestamp(ts_raw),
        generator=_sanitize_cell(run_meta.get("generator") or default_gen),
        dataset_source=_sanitize_cell(dataset_cfg["source"]) if dataset_cfg.get("source") else None,
        external_parquet=_extract_external_parquet(dataset_cfg),
        dataset_seed=dataset_seed,
        matrix_dimensions=matrix_dimensions,
        engine_params=engine_params,
        worker_versions_summary=worker_versions_summary,
        environment=env,
        host_quietness_summary=hq_summary,
        s3_rtt_summary=s3_rtt_summary,
        cloud_reproduce_doc=cloud_reproduce_doc,
        results=results,
        max_summary_rows=max_summary_rows,
        artifacts=artifacts,
        verify_command=f"uvx sqlbenchdag verify {exp_id}",
    )


def render_capsule_readme(card: CapsuleCard) -> str:
    """Render a validated ``CapsuleCard`` through the sandboxed Markdown template."""
    template_src = _TEMPLATE_PATH.read_text(encoding="utf-8")
    env = SandboxedEnvironment(
        loader=jinja2.DictLoader({"capsule_readme.md.j2": template_src}),
        autoescape=jinja2.select_autoescape(["html", "xml"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    rendered = env.get_template("capsule_readme.md.j2").render(card=card)
    return rendered.rstrip() + "\n"


def write_capsule_readme(
    capsule_dir: str | Path,
    *,
    include_pending_seal: bool = False,
    max_summary_rows: int = DEFAULT_MAX_SUMMARY_ROWS,
) -> Path:
    """Build, validate, and write ``README.md`` inside ``capsule_dir``."""
    card = build_capsule_card(
        capsule_dir,
        include_pending_seal=include_pending_seal,
        max_summary_rows=max_summary_rows,
    )
    readme_path = Path(capsule_dir) / "README.md"
    readme_path.write_text(render_capsule_readme(card), encoding="utf-8")
    return readme_path
