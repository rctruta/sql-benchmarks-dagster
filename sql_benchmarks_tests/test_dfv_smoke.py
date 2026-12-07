"""Live end-to-end smoke test for the ``dfv`` engine and cross-engine Variant reads.

Verifies the real ``dfv`` binary against a tiny synthetic Bluesky-shaped Parquet
Variant dataset (no external downloads required):
  1. Writes unshredded and sparse-shredded Parquet Variant files via ``DfvEngine``
     and checks that exact ``output_bytes`` are recorded.
  2. Executes all 7 ``variant_read`` queries (``q1``-``q7``) through both ``dfv``
     and DuckDB (via ``external_parquet=True`` view) on the exact same
     ``dfv``-written shredded Parquet Variant file, asserting identical results.

Skips cleanly when no ``dfv`` binary is configured via ``SB_DFV_BIN`` or ``PATH``.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import List

import duckdb
import pytest

from sql_benchmarks.constants import SQL_DIR
from sql_benchmarks.resources.dfv import DfvEngine
from sql_benchmarks.resources.dfv_client import (
    _parse_last_elapsed_seconds,
    find_dfv_binary,
)
from sql_benchmarks.resources.duckdb_client import DuckDBClient


def _resolve_dfv_or_skip() -> str:
    try:
        return find_dfv_binary()
    except FileNotFoundError:
        pytest.skip("dfv binary not found (set SB_DFV_BIN or add dfv to PATH)")


_SAMPLE_EVENTS = [
    {
        "kind": "commit",
        "did": "did:plc:alice",
        "time_us": 1732206349000167,
        "commit": {
            "collection": "app.bsky.feed.post",
            "operation": "create",
            "cid": "bafy_cid_1",
            "rkey": "3lbh_001",
            "record": {
                "createdAt": "2024-11-21T16:25:49.000Z",
                "text": "hello parquet variant",
            },
        },
    },
    {
        "kind": "commit",
        "did": "did:plc:alice",
        "time_us": 1732206449000167,
        "commit": {
            "collection": "app.bsky.feed.post",
            "operation": "create",
            "cid": "bafy_cid_2",
            "rkey": "3lbh_002",
            "record": {
                "createdAt": "2024-11-21T16:27:29.000Z",
                "text": "second post",
            },
        },
    },
    {
        "kind": "commit",
        "did": "did:plc:bob",
        "time_us": 1732206399000500,
        "commit": {
            "collection": "app.bsky.feed.post",
            "operation": "create",
            "cid": "bafy_cid_3",
            "rkey": "3lbh_003",
            "record": {
                "createdAt": "2024-11-21T16:26:39.000Z",
                "text": "bob says hi",
            },
        },
    },
    {
        "kind": "commit",
        "did": "did:plc:carol",
        "time_us": 1732206410000000,
        "commit": {
            "collection": "app.bsky.feed.like",
            "operation": "create",
            "cid": "bafy_cid_4",
            "rkey": "3lbh_004",
            "record": {
                "createdAt": "2024-11-21T16:26:50.000Z",
            },
        },
    },
]


def _parse_dfv_markdown_table(stdout: str) -> List[List[str]]:
    """Parse DataFusion CLI ASCII table rows (excluding header and borders)."""
    data_lines = [line for line in stdout.splitlines() if line.startswith("|")]
    # First '|' row is the column header; remaining rows are data.
    rows = []
    for line in data_lines[1:]:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        rows.append(cells)
    return rows


def _normalize_duckdb_rows(rows) -> List[List[str]]:
    norm = []
    for row in rows:
        cells = []
        for val in row:
            if hasattr(val, "isoformat"):
                cells.append(val.isoformat())
            elif val is None:
                cells.append("")
            else:
                cells.append(str(val))
        norm.append(cells)
    return norm


def test_dfv_live_smoke_write_and_cross_engine_read_parity(tmp_path: Path) -> None:
    dfv_bin = _resolve_dfv_or_skip()

    # 1. Seed a tiny unshredded Parquet Variant file via real dfv
    seed_parquet = tmp_path / "seed_unshredded.parquet"
    values_sql = ",\n".join(
        f"(parse_json('{json.dumps(evt)}'))" for evt in _SAMPLE_EVENTS
    )
    seed_sql = (
        f"COPY (SELECT column1 AS data FROM (VALUES {values_sql})) "  # noqa: S608  # synthetic test constants + pytest tmp_path
        f"TO '{seed_parquet}' STORED AS PARQUET;"
    )
    seed_res = subprocess.run(
        [dfv_bin, "-c", seed_sql],
        capture_output=True,
        text=True,
        check=True,
    )
    assert seed_res.returncode == 0
    assert seed_parquet.is_file() and seed_parquet.stat().st_size > 0

    # 2. Write a sparse-shredded Parquet Variant file through DfvEngine
    dfv_engine = DfvEngine(
        data_folder=str(tmp_path / "dfv_state"),
        dfv_binary=dfv_bin,
    )
    dfv_engine.bulk_load(
        filepath=str(seed_parquet),
        table_name="bluesky_smoke",
        partition_key="smoke",
    )

    shredded_parquet = tmp_path / "out_sparse.parquet"
    shred_spec = (
        '{"data": "STRUCT<kind VARCHAR, did VARCHAR, time_us BIGINT, '
        'commit STRUCT<collection VARCHAR, operation VARCHAR, '
        'record STRUCT<\\"createdAt\\" VARCHAR, text VARCHAR>>>"}'
    )
    copy_sql = (
        f"COPY bluesky_smoke TO '{shredded_parquet}' "
        f"STORED AS PARQUET OPTIONS ('variant.shredding' '{shred_spec}');"
    )
    write_dur = dfv_engine.run_query(
        sql=copy_sql,
        partition_key="smoke",
        engine_params={"compression": "zstd(3)", "max_row_group_size": 65536},
    )
    assert write_dur is not None and write_dur >= 0.0
    assert shredded_parquet.is_file()
    metrics = dfv_engine.get_last_run_metrics("smoke")
    assert metrics == {"output_bytes": shredded_parquet.stat().st_size}
    assert metrics["output_bytes"] > 0

    # 3. Register the dfv-written shredded Parquet Variant file on BOTH engines
    dfv_read = DfvEngine(
        data_folder=str(tmp_path / "dfv_read_state"),
        dfv_binary=dfv_bin,
    )
    dfv_read.bulk_load(
        filepath=str(shredded_parquet),
        table_name="bluesky_read",
        partition_key="read",
    )

    duck_client = DuckDBClient(data_folder=str(tmp_path / "duck_read_state"))
    duck_client.bulk_load(
        filepath=str(shredded_parquet),
        target_table_name="bluesky_read",
        partition_key="read",
        table_def={"external_parquet": True},
    )

    # 4. Run all 7 variant_read queries (q1-q7) on both engines & verify parity
    with duckdb.connect(duck_client._get_db_path("read"), read_only=True) as con:
        for idx in range(1, 8):
            q_name = f"q{idx}"
            dfv_tmpl = (Path(SQL_DIR) / "variant_read" / "dfv" / f"{q_name}.sql").read_text(
                encoding="utf-8"
            )
            duck_tmpl = (
                Path(SQL_DIR) / "variant_read" / "duckdb" / f"{q_name}.sql"
            ).read_text(encoding="utf-8")

            dfv_sql = dfv_tmpl.replace("{{ bluesky_table }}", "bluesky_read")
            duck_sql = duck_tmpl.replace("{{ bluesky_table }}", "bluesky_read")

            # Verify DfvEngine.run_query executes cleanly and clears output_bytes
            read_dur = dfv_read.run_query(sql=dfv_sql, partition_key="read")
            assert read_dur is not None and read_dur >= 0.0
            assert dfv_read.get_last_run_metrics("read") == {}

            # Verify exact row-by-row output parity between dfv and DuckDB
            script_text, _ = dfv_read._get_client().build_script(dfv_sql, "read")
            script_path = tmp_path / f"check_{q_name}.sql"
            script_path.write_text(script_text, encoding="utf-8")
            proc = subprocess.run(
                [dfv_bin, "-f", str(script_path)],
                capture_output=True,
                text=True,
                check=True,
            )
            assert _parse_last_elapsed_seconds(proc.stdout) is not None, (
                f"Real dfv stdout for {q_name} did not include an 'Elapsed' line"
            )
            dfv_rows = _parse_dfv_markdown_table(proc.stdout)
            duck_rows = _normalize_duckdb_rows(con.execute(duck_sql).fetchall())
            assert dfv_rows, f"{q_name} returned no rows in dfv"
            assert dfv_rows == duck_rows, (
                f"Parity mismatch on {q_name}:\n  dfv:    {dfv_rows}\n  duckdb: {duck_rows}"
            )
