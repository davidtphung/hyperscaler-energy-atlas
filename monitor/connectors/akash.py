"""Akash console GPU prices. Cloudflare may return an HTML block page."""

import json
import logging

from monitor.connectors.base import BaseConnector, fail_result, ok_result
from monitor.connectors.parse import evidence_snippet, looks_like_html, parse_akash

logger = logging.getLogger(__name__)


class AkashConnector(BaseConnector):
    API_URL = "https://console-api.akash.network/v1/gpu-prices"

    def __init__(self, fixtures: dict | None = None):
        super().__init__(
            source_name="Akash",
            source_url=self.API_URL,
            method="api",
            cadence="hourly",
            tos_status="public console read; Cloudflare may block some clients",
        )
        self.fixtures = fixtures

    async def fetch(self, run_id: str):
        http = await self._request(self.API_URL)
        if http.error and http.status is None:
            return fail_result(self, http, http.error, http.error)
        if looks_like_html(http.text) or http.status != 200:
            evidence = evidence_snippet(http.text) if http.text else f"HTTP {http.status}"
            return fail_result(self, http, f"Akash unavailable: HTTP {http.status}. {evidence}", evidence)
        try:
            data = json.loads(http.text)
            observed = self._now_utc()
            quotes, rows, extras = parse_akash(
                data, run_id, observed, self._hash_payload(http.text), self.API_URL
            )
        except Exception as exc:
            return fail_result(self, http, f"Akash parse failed: {exc}", evidence_snippet(http.text))
        logger.info("Akash: %s models", len(rows))
        return ok_result(self, http, quotes, rows, extras)
