"""Google Cloud BigQuery connector: run SQL and return a DataFrame."""

import os
from typing import Any

import pandas as pd
from google.cloud.bigquery import DatasetReference
from google.cloud import bigquery
from google.cloud.bigquery import QueryJobConfig, ScalarQueryParameter

from .base import BaseConnector


class BigQueryConnector(BaseConnector):
    """Connect to BigQuery and run queries. Uses GOOGLE_APPLICATION_CREDENTIALS or ADC."""

    def __init__(self, project: str | None = None, dataset_id: str | None = None):
        self._project = project or os.environ.get("GOOGLE_CLOUD_PROJECT")
        self._dataset_id = dataset_id or os.environ.get("BIGQUERY_DATASET", "")
        self._client: bigquery.Client | None = None

    def _get_client(self) -> bigquery.Client:
        if self._client is None:
            self._client = bigquery.Client(project=self._project)
        return self._client

    @property
    def source_id(self) -> str:
        return "bigquery"

    def run_query(self, query: str, params: dict[str, Any] | None = None) -> pd.DataFrame:
        client = self._get_client()
        job_config = None
        if params:
            job_params = [
                ScalarQueryParameter(k, "STRING", str(v))
                for k, v in params.items()
            ]
            job_config = QueryJobConfig(query_parameters=job_params)
        return client.query(query, job_config=job_config).to_dataframe()

    def get_schema(self, dataset_id: str | None = None) -> list[dict[str, Any]]:
        """Return list of {dataset, table, columns: [{name, type}]}. Uses dataset_id param or instance default."""
        client = self._get_client()
        ds = dataset_id or self._dataset_id
        if not ds:
            datasets = list(client.list_datasets(max_results=1))
            if not datasets:
                return []
            ds = datasets[0].dataset_id
        ref = DatasetReference(self._project, ds) if self._project else ds
        tables_out = []
        for t in client.list_tables(ref):
            table = client.get_table(t.reference)
            cols = [{"name": f.name, "type": f.field_type} for f in table.schema]
            tables_out.append({"dataset": ds, "table": t.table_id, "columns": cols})
        return tables_out
