"""Verda (DataCrunch) public instance-types API. List price, not availability."""

import json
import logging

from monitor.connectors.base import BaseConnector, fail_result, ok_result
from monitor.connectors.parse import evidence_snippet, looks_like_html, parse_verda

logger = logging.getLogger(__name__)


class VerdaConnector(BaseConnector):
    API_URL = "https://api.datacrunch.io/v1/instance-types"

    def __init__(self, fixtures: dict | None = None):
        super().__init__(
            source_name="Verda",
            source_url=self.API_URL,
            method="api",
            cadence="hourly",
            tos_status="documented open instance-types endpoint; pricing page HTML is not parsed",
        )
        self.fixtures = fixtures

    async def fetch(self, run_id: str):
        http = await self._request(self.API_URL)
        if http.error and http.status is None:
            return fail_result(self, http, http.error, http.error)
        if looks_like_html(http.text) or http.status != 200:
            return fail_result(self, http, f"Verda HTTP {http.status}", evidence_snippet(http.text))
        try:
            observed = self._now_utc()
            quotes, rows, extras = parse_verda(
                json.loads(http.text), run_id, observed, self._hash_payload(http.text), self.API_URL
            )
        except Exception as exc:
            return fail_result(self, http, f"Verda parse failed: {exc}", evidence_snippet(http.text))
        logger.info("Verda: %s price rows", len(rows))
        return ok_result(self, http, quotes, rows, extras)
