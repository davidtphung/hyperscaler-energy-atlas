"""io.net explorer market snapshot. Undocumented. Labeled unofficial."""

import json
import logging

from monitor.connectors.base import BaseConnector, fail_result, ok_result
from monitor.connectors.parse import evidence_snippet, looks_like_html, parse_ionet

logger = logging.getLogger(__name__)


class IONetConnector(BaseConnector):
    API_URL = "https://api.io.solutions/v1/io-explorer/network/market-snapshot"

    def __init__(self, fixtures: dict | None = None):
        super().__init__(
            source_name="io.net (unofficial)",
            source_url=self.API_URL,
            method="api",
            cadence="hourly",
            tos_status="unofficial explorer endpoint, no public docs found",
        )
        self.fixtures = fixtures

    async def fetch(self, run_id: str):
        http = await self._request(self.API_URL)
        if http.error and http.status is None:
            return fail_result(self, http, http.error, http.error)
        if looks_like_html(http.text) or http.status != 200:
            return fail_result(self, http, f"io.net HTTP {http.status}", evidence_snippet(http.text))
        try:
            data = json.loads(http.text)
            observed = self._now_utc()
            quotes, rows, extras = parse_ionet(
                data, run_id, observed, self._hash_payload(http.text), self.API_URL
            )
        except Exception as exc:
            return fail_result(self, http, f"io.net parse failed: {exc}", evidence_snippet(http.text))
        logger.info("io.net: %s hardware rows", len(rows))
        return ok_result(self, http, quotes, rows, extras)
