"""Dagster ConfigurableResource facade for the DataFusion Variant CLI (``dfv``)."""
from __future__ import annotations

from typing import Any, Dict, Optional

from dagster import ConfigurableResource
from pydantic import ConfigDict

from .dfv_client import DfvClient


class DfvEngine(ConfigurableResource):
    """Immutable Dagster resource wrapping ``DfvClient`` (fresh subprocess per run).

    Process-level DataFusion caches (Parquet metadata, statistics, allocator)
    always start empty because each ``run_query`` spawns a fresh ``dfv`` binary.
    OS page cache is not evicted on macOS, so ``cold=False`` is passed honestly
    (matching ``DuckDBEngine``).
    """

    data_folder: str
    dfv_binary: Optional[str] = None
    engine_name: str = "dfv"
    model_config = ConfigDict(extra="forbid")

    def _get_client(self) -> DfvClient:
        return DfvClient(data_folder=self.data_folder, dfv_binary=self.dfv_binary)

    def get_engine_name(self) -> str:
        return self.engine_name

    def clear_cache(self) -> None:
        # Each run_query spawns a fresh dfv subprocess, so engine caches are
        # already empty. We intentionally do not claim OS page-cache eviction.
        return None

    def bulk_load(
        self,
        filepath: str,
        table_name: str,
        partition_key: str,
        table_def: Optional[dict] = None,
    ) -> None:
        client = self._get_client()
        client.bulk_load(
            filepath=filepath,
            target_table_name=table_name,
            partition_key=partition_key,
            table_def=table_def,
        )

    def run_query(
        self,
        sql: str,
        partition_key: str,
        engine_params: Optional[Dict[str, Any]] = None,
    ) -> Optional[float]:
        self.clear_cache()
        client = self._get_client()
        return client.run_query(
            sql=sql,
            partition_key=partition_key,
            engine_params=engine_params,
            cold=False,  # OS page-cache eviction not implemented on macOS
        )

    def capture_explain(
        self,
        sql: str,
        partition_key: str,
        engine_params: Optional[Dict[str, Any]] = None,
    ) -> Optional[str]:
        return self._get_client().capture_explain(
            sql=sql, partition_key=partition_key, engine_params=engine_params
        )

    def get_last_run_metrics(self, partition_key: str) -> Dict[str, Any]:
        """Expose auxiliary metrics (output_bytes, peak_rss_bytes) from the last run."""
        return self._get_client().get_last_run_metrics(partition_key)
