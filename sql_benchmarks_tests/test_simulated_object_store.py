"""Unit, contract, HTTP/S3 protocol, and live cross-engine tests for SimulatedObjectStoreProxy."""
from __future__ import annotations

import http.client
import json
import re
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from sql_benchmarks.assets import benchmark_factory, reporting
from sql_benchmarks.resources.datafusion_engine import DataFusionEngine
from sql_benchmarks.resources.duckdb import DuckDBEngine
from sql_benchmarks.resources.lance_engine import LanceEngine
from sql_benchmarks.utils.simulated_object_store import (
    OBJECT_STORE_PROFILES,
    ObjectStoreProxyConfig,
    SimulatedObjectStoreProxy,
    _ProxyState,
    _resolve_contained_path,
    parse_byte_range,
    validate_loopback_proxy_url,
)
from sql_benchmarks.validation import _check_object_store_config


def _write_sample_parquet(path: Path, n_rows: int = 200) -> Path:
    tbl = pa.table(
        {
            "id": list(range(n_rows)),
            "group_key": [f"g{i % 4}" for i in range(n_rows)],
            "val": [float(i * 3) for i in range(n_rows)],
        }
    )
    pq.write_table(tbl, path)
    return path


def test_object_store_config_profiles_overrides_and_validation() -> None:
    for profile in OBJECT_STORE_PROFILES:
        cfg = ObjectStoreProxyConfig.from_dict({"profile": profile})
        assert cfg.profile == profile

    cfg = ObjectStoreProxyConfig.from_dict({"profile": "s3", "rtt_ms": 40, "bandwidth_mbps": 50})
    assert cfg.get_ttfb_ms == 40.0
    assert cfg.head_ttfb_ms == 20.0
    assert cfg.list_ttfb_ms == 60.0
    assert cfg.bandwidth_mbps == 50.0

    with pytest.raises(ValueError, match="Unknown object_store config key"):
        ObjectStoreProxyConfig.from_dict({"bogus_key": 1})
    with pytest.raises(ValueError, match="Unknown object_store profile"):
        ObjectStoreProxyConfig.from_dict({"profile": "not_a_cloud"})
    with pytest.raises(ValueError, match="non-negative"):
        ObjectStoreProxyConfig.from_dict({"rtt_ms": -1})
    with pytest.raises(ValueError, match="positive integer"):
        ObjectStoreProxyConfig.from_dict({"max_connections": 0})
    with pytest.raises(ValueError, match="Invalid object_store.bucket"):
        ObjectStoreProxyConfig.from_dict({"bucket": "../escape"})

    # Submission-time validation choke point rejects bad matrix dims
    with pytest.raises(ValueError, match="Unknown object_store profile"):
        _check_object_store_config(
            {"execution": {"matrix": {"object_store.profile": ["s3", "bogus"]}}},
            "bad.yaml",
        )
    # Valid static + matrix sweep passes
    _check_object_store_config(
        {
            "execution": {
                "engine_params": {"object_store": {"profile": "s3"}},
                "matrix": {"object_store.rtt_ms": [0, 24, 75]},
            }
        },
        "ok.yaml",
    )


def test_parse_byte_range_rfc9110_cases() -> None:
    assert parse_byte_range("bytes=0-9", 100) == ((0, 9), True)
    assert parse_byte_range("bytes=90-999", 100) == ((90, 99), True)
    assert parse_byte_range("bytes=95-", 100) == ((95, 99), True)
    assert parse_byte_range("bytes=-8", 100) == ((92, 99), True)
    assert parse_byte_range("bytes=-500", 100) == ((0, 99), True)
    # Multi-range falls back cleanly to 200 OK
    assert parse_byte_range("bytes=0-5, 10-15", 100) == (None, True)
    # Invalid / out-of-bounds -> 416
    assert parse_byte_range("bytes=100-110", 100) == (None, False)
    assert parse_byte_range("bytes=20-10", 100) == (None, False)
    assert parse_byte_range("bytes=-0", 100) == (None, False)
    assert parse_byte_range("bytes=-", 100) == (None, False)
    assert parse_byte_range("bytes=0-0", 0) == (None, False)
    assert parse_byte_range("items=0-5", 100) == (None, False)


def test_loopback_url_and_root_containment_security(tmp_path: Path) -> None:
    assert validate_loopback_proxy_url("http://127.0.0.1:8080/") == "http://127.0.0.1:8080"
    for bad in (
        "http://169.254.169.254:80",
        "http://localhost:8080",
        "https://127.0.0.1:8080",
        "http://127.0.0.1:8080/path",
        "http://127.0.0.1:99999",
        "http://user@127.0.0.1:8080",
    ):
        with pytest.raises(ValueError):
            validate_loopback_proxy_url(bad)

    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("secret", encoding="utf-8")
    escape_link = root / "link.txt"
    escape_link.symlink_to(outside)

    root_real = str(root.resolve())
    assert _resolve_contained_path(root_real, "../secret.txt") is None
    assert _resolve_contained_path(root_real, "a/../../secret.txt") is None
    assert _resolve_contained_path(root_real, "link.txt") is None
    assert _resolve_contained_path(root_real, "bad\x00key") is None
    ok = _resolve_contained_path(root_real, "sub/file.parquet")
    assert ok is not None and ok.startswith(root_real)


def test_proxy_state_s3_list_pagination_and_delimiter(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "f1.parquet").write_bytes(b"111")
    (tmp_path / "a" / "f2.parquet").write_bytes(b"2222")
    (tmp_path / "a" / "nested").mkdir()
    (tmp_path / "a" / "nested" / "f3.parquet").write_bytes(b"33333")
    (tmp_path / "b.parquet").write_bytes(b"44")

    state = _ProxyState(str(tmp_path), ObjectStoreProxyConfig(list_page_size=2))
    page1, _cp, trunc1, tok1 = state.list_objects("a/", "", 2, "")
    assert [k for k, *_ in page1] == ["a/f1.parquet", "a/f2.parquet"]
    assert trunc1 is True
    assert tok1 == "2"

    page2, _cp2, trunc2, tok2 = state.list_objects("a/", "", 2, tok1)
    assert [k for k, *_ in page2] == ["a/nested/f3.parquet"]
    assert trunc2 is False
    assert tok2 is None

    # Delimiter collapses nested/ into CommonPrefixes
    page_d, cp_d, _tr, _tk = state.list_objects("a/", "/", 10, "")
    assert [k for k, *_ in page_d] == ["a/f1.parquet", "a/f2.parquet"]
    assert cp_d == ["a/nested/"]


def test_http_telemetry_projected_to_fragment_and_csv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(benchmark_factory, "RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(reporting, "RESULTS_DIR", str(tmp_path))

    frag = benchmark_factory.write_benchmark_fragment(
        experiment_id="cafe1234",
        run_id="run-http-1",
        engine="datafusion",
        asset_name="e_cafe1234__datafusion_benchmark_q1",
        pk="s3_p1",
        durations=[0.120, 0.125, 0.122],
        params={"rows": 1000, "object_store.profile": "s3"},
        extra_metrics={
            "http_requests": 4,
            "http_requests_raw": [4, 4, 4],
            "http_range_requests": 2,
            "http_bytes_transferred": 65536,
            "simulated_network_seconds": 0.072,
        },
    )
    payload = json.loads(Path(frag).read_text(encoding="utf-8"))
    assert payload["metrics"]["http_requests"] == 4
    assert payload["metrics"]["http_bytes_transferred"] == 65536

    records = reporting.parse_fragments_to_records("cafe1234")
    assert len(records) == 1
    row = records[0]
    assert row["HTTP_Requests"] == 4
    assert row["HTTP_Range_Requests"] == 2
    assert row["HTTP_Bytes_Transferred"] == 65536
    assert row["Simulated_Network_Seconds"] == pytest.approx(0.072)


def test_proxy_activate_env_disables_ec2_metadata_and_lance_requires_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify activate_env sets/restores AWS_EC2_METADATA_DISABLED and lance_worker passes static loopback creds."""
    import os
    from types import SimpleNamespace
    from sql_benchmarks.resources import lance_worker

    monkeypatch.delenv("AWS_EC2_METADATA_DISABLED", raising=False)
    proxy = SimulatedObjectStoreProxy(str(tmp_path), {"profile": "local_zero"})
    proxy._server = SimpleNamespace(server_address=("127.0.0.1", 19999))  # avoid socket bind in offline test
    with proxy.activate_env():
        assert os.environ.get("AWS_EC2_METADATA_DISABLED") == "true"
        assert os.environ.get("SB_OBJECT_STORE_TOKEN")
        captured: dict = {}

        class _FakeLance:
            @staticmethod
            def dataset(uri: str, storage_options: dict | None = None):
                captured["uri"] = uri
                captured["opts"] = storage_options or {}
                return "ok"

        ds_dir = tmp_path / "tbl.lance"
        ds_dir.mkdir()
        assert lance_worker._open_lance_dataset(_FakeLance, str(ds_dir)) == "ok"
        assert captured["opts"]["aws_access_key_id"] == os.environ["SB_OBJECT_STORE_TOKEN"]
        assert captured["opts"]["aws_secret_access_key"] == os.environ["SB_OBJECT_STORE_TOKEN"]

        monkeypatch.delenv("SB_OBJECT_STORE_TOKEN", raising=False)
        with pytest.raises(ValueError, match="SB_OBJECT_STORE_TOKEN"):
            lance_worker._open_lance_dataset(_FakeLance, str(ds_dir))
    assert "AWS_EC2_METADATA_DISABLED" not in os.environ


def test_duckdb_http_init_seconds_excludes_httpfs_install_and_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify one-time INSTALL/LOAD httpfs latency is excluded from DuckDB Init_Seconds."""
    import time
    from sql_benchmarks.resources import duckdb_worker

    pq_file = tmp_path / "tbl.parquet"
    pq_file.write_bytes(b"PAR1")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"wide": str(pq_file)}), encoding="utf-8")

    monkeypatch.setenv("SB_OBJECT_STORE_URL", "http://127.0.0.1:19999")
    monkeypatch.setenv("SB_OBJECT_STORE_ROOT", str(tmp_path))

    seen_sql: list[str] = []
    seen_urls: list[str] = []

    class _FakeRel:
        def to_view(self, name: str, replace: bool = True) -> None:
            seen_urls.append(f"view:{name}")

    class _FakeCon:
        def execute(self, sql: str) -> None:
            seen_sql.append(sql)
            if sql == "LOAD httpfs" and "INSTALL httpfs" not in seen_sql:
                raise RuntimeError("httpfs not installed yet")
            if sql == "INSTALL httpfs":
                time.sleep(0.06)

        def read_parquet(self, url: str) -> _FakeRel:
            seen_urls.append(url)
            return _FakeRel()

    init_s = duckdb_worker._setup_http_object_store_views(_FakeCon(), str(manifest))
    assert seen_sql == ["LOAD httpfs", "INSTALL httpfs", "LOAD httpfs"]
    assert seen_urls == ["http://127.0.0.1:19999/tbl.parquet", "view:wide"]
    assert init_s < 0.03, f"INSTALL httpfs delay leaked into init_seconds: {init_s:.4f}s"


def test_proxy_server_uses_high_tcp_backlog() -> None:
    """Verify proxy overrides stdlib TCPServer's default listen(5) backlog for Range bursts."""
    from sql_benchmarks.utils.simulated_object_store import _HighBacklogThreadingHTTPServer

    assert _HighBacklogThreadingHTTPServer.request_queue_size >= 128
    assert _HighBacklogThreadingHTTPServer.daemon_threads is True


def test_live_http_proxy_protocol_ranges_list_and_latency(tmp_path: Path) -> None:
    """Verify real HTTP/1.1 HEAD, 206 Range, 416, 405, S3 ListObjectsV2 XML, and RTT injection."""
    pq_path = _write_sample_parquet(tmp_path / "sample.parquet", n_rows=100)
    raw_bytes = pq_path.read_bytes()

    with SimulatedObjectStoreProxy(
        str(tmp_path),
        {"profile": "local_zero", "rtt_ms": 15.0, "head_rtt_ms": 5.0, "bandwidth_mbps": 0.0},
    ) as proxy:
        conn = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=5)
        try:
            # 1. HEAD
            conn.request("HEAD", "/sample.parquet")
            r_head = conn.getresponse()
            r_head.read()
            assert r_head.status == 200
            assert int(r_head.getheader("Content-Length")) == len(raw_bytes)
            assert r_head.getheader("Accept-Ranges") == "bytes"

            # 2. Suffix range GET (Parquet footer magic)
            conn.request("GET", "/bench/sample.parquet", headers={"Range": "bytes=-8"})
            r_rng = conn.getresponse()
            body_rng = r_rng.read()
            assert r_rng.status == 206
            assert body_rng == raw_bytes[-8:]
            assert body_rng[-4:] == b"PAR1"

            # 3. Invalid range -> 416
            conn.request("GET", "/sample.parquet", headers={"Range": "bytes=9999999-9999999"})
            r_416 = conn.getresponse()
            r_416.read()
            assert r_416.status == 416

            # 4. S3 ListObjectsV2 XML
            conn.request("GET", "/bench?list-type=2&prefix=sample")
            r_list = conn.getresponse()
            xml_body = r_list.read()
            assert r_list.status == 200
            keys = re.findall(r"<Key>([^<]+)</Key>", xml_body.decode("utf-8"))
            assert keys == ["sample.parquet"]

            # 5. Read-only enforcement (PUT -> 405)
            conn.request("PUT", "/sample.parquet", body=b"nope")
            r_put = conn.getresponse()
            r_put.read()
            assert r_put.status == 405
        finally:
            conn.close()

        snap = proxy.snapshot_metrics()
        assert snap["http_head_requests"] == 1
        assert snap["http_range_requests"] == 2
        assert snap["http_list_requests"] == 1
        assert snap["http_bytes_transferred"] >= 8
        assert snap["simulated_network_seconds"] >= 0.030


def test_live_cross_engine_simulated_object_store_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end live verification: DataFusion, Lance, and DuckDB reading over one proxy."""
    import shutil
    from sql_benchmarks.resources.duckdb_version_client import _find_uv_bin

    if not shutil.which("uv") and _find_uv_bin() == "uv":
        pytest.skip("uv binary not available on system PATH")

    monkeypatch.delenv("SB_DATAFUSION_BIN", raising=False)
    staging = tmp_path / "staging"
    staging.mkdir()
    pq_path = _write_sample_parquet(staging / "items_p1.parquet", n_rows=200)

    df_eng = DataFusionEngine(data_folder=str(tmp_path / "datafusion"))
    df_eng.bulk_load(str(pq_path), "items_p1", "p1")

    lance_eng = LanceEngine(data_folder=str(tmp_path / "lance"))
    lance_eng.bulk_load(str(pq_path), "items_p1", "p1")

    duck_eng = DuckDBEngine(
        data_folder=str(tmp_path / "duckdb_1_5"),
        version="1.5.3",
        engine_name="duckdb_1_5",
    )
    duck_eng.bulk_load(str(pq_path), "items_p1", "p1", table_def={"external_parquet": True})

    sql = "SELECT group_key, COUNT(*) AS cnt FROM items_p1 GROUP BY group_key ORDER BY group_key;"

    with SimulatedObjectStoreProxy(str(tmp_path), {"profile": "local_zero", "rtt_ms": 5.0}) as proxy:
        with proxy.activate_env():
            # 1. DataFusion over S3 loopback proxy
            proxy.reset_metrics()
            dur_df = df_eng.run_query(sql, partition_key="p1")
            m_df = proxy.snapshot_metrics()
            assert dur_df is not None and dur_df >= 0.0
            assert df_eng.get_last_run_metrics("p1")["row_count"] == 4
            assert m_df["http_requests"] >= 2
            assert m_df["http_range_requests"] >= 1
            assert m_df["http_bytes_transferred"] > 0

            # 2. Lance over S3 loopback proxy
            proxy.reset_metrics()
            dur_lance = lance_eng.run_query(sql, partition_key="p1")
            m_lance = proxy.snapshot_metrics()
            assert dur_lance is not None and dur_lance >= 0.0
            assert lance_eng.get_last_run_metrics("p1")["row_count"] == 4
            assert m_lance["http_requests"] >= 2
            assert m_lance["http_list_requests"] >= 1
            assert m_lance["http_bytes_transferred"] > 0

            # 3. DuckDB over HTTP loopback proxy
            proxy.reset_metrics()
            dur_duck = duck_eng.run_query(sql, partition_key="p1")
            m_duck = proxy.snapshot_metrics()
            assert dur_duck is not None and dur_duck >= 0.0
            assert m_duck["http_requests"] >= 2
            assert m_duck["http_bytes_transferred"] > 0


def test_live_http_proxy_concurrent_range_burst(tmp_path: Path) -> None:
    """Verify 32 simultaneous Range GETs succeed without TCP listen-backlog drops."""
    from concurrent.futures import ThreadPoolExecutor

    pq_path = _write_sample_parquet(tmp_path / "burst.parquet", n_rows=200)
    raw_bytes = pq_path.read_bytes()

    with SimulatedObjectStoreProxy(
        str(tmp_path),
        {"profile": "local_zero", "rtt_ms": 5.0, "bandwidth_mbps": 0.0},
    ) as proxy:

        def _fetch_suffix(_idx: int) -> tuple[int, bytes]:
            conn = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=5)
            try:
                conn.request("GET", "/bench/burst.parquet", headers={"Range": "bytes=-8"})
                resp = conn.getresponse()
                return resp.status, resp.read()
            finally:
                conn.close()

        with ThreadPoolExecutor(max_workers=32) as pool:
            results = list(pool.map(_fetch_suffix, range(32)))

        assert len(results) == 32
        assert all(status == 206 and body == raw_bytes[-8:] for status, body in results)
        snap = proxy.snapshot_metrics()
        assert snap["http_range_requests"] == 32
