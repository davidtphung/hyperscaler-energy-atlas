"""Epoch AI frontier data centers CSV. Power columns are dropped."""

import logging

from monitor.connectors.base import BaseConnector, fail_result, ok_result
from monitor.connectors.parse import evidence_snippet, looks_like_html, parse_epoch_csv

logger = logging.getLogger(__name__)


class EpochConnector(BaseConnector):
    API_URL = "https://epoch.ai/data/data_centers/data_centers.csv"

    def __init__(self, fixtures: dict | None = None):
        super().__init__(
            source_name="Epoch AI",
            source_url=self.API_URL,
            method="dataset",
            cadence="weekly",
            tos_status="CC-BY data centers CSV",
        )
        self.fixtures = fixtures

    async def fetch(self, run_id: str):
        del run_id
        http = await self._request(self.API_URL, headers={"Accept": "text/csv"})
        if http.error and http.status is None:
            return fail_result(self, http, http.error, http.error)
        if looks_like_html(http.text) or http.status != 200:
            return fail_result(self, http, f"Epoch HTTP {http.status}", evidence_snippet(http.text))
        try:
            campuses = parse_epoch_csv(http.text)
        except Exception as exc:
            return fail_result(self, http, f"Epoch parse failed: {exc}", evidence_snippet(http.text))
        logger.info("Epoch: %s campuses linked to Hypergrid ids", len(campuses))
        return ok_result(self, http, [], [], {"campuses": campuses})
