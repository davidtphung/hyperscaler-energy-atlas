"""Shadeform instance types. City-level availability. Prices are cents per instance."""

import json
import logging

from monitor.connectors.base import BaseConnector, fail_result, ok_result
from monitor.connectors.parse import evidence_snippet, looks_like_html, parse_shadeform

logger = logging.getLogger(__name__)


class ShadeformConnector(BaseConnector):
    API_URL = "https://api.shadeform.ai/v1/instances/types"

    def __init__(self, api_key: str | None = None, fixtures: dict | None = None):
        super().__init__(
            source_name="Shadeform",
            source_url=self.API_URL,
            method="api",
            cadence="hourly",
            tos_status="documented API; a key is recommended and the endpoint answered without one on 1 Dec 2026",
        )
        self.api_key = api_key
        self.fixtures = fixtures

    async def fetch(self, run_id: str):
        headers = {}
        if self.api_key:
            headers["X-API-Key"] = self.api_key
        http = await self._request(self.API_URL, headers=headers or None)
        if http.error and http.status is None:
            return fail_result(self, http, http.error, http.error)
        if looks_like_html(http.text) or http.status != 200:
            evidence = evidence_snippet(http.text) if http.text else f"HTTP {http.status}"
            return fail_result(self, http, f"Shadeform HTTP {http.status}", evidence)
        try:
            data = json.loads(http.text)
            observed = self._now_utc()
            quotes, rows, extras = parse_shadeform(
                data, run_id, observed, self._hash_payload(http.text), self.API_URL
            )
        except Exception as exc:
            return fail_result(self, http, f"Shadeform parse failed: {exc}", evidence_snippet(http.text))
        if not quotes and not extras.get("summaries"):
            return fail_result(self, http, "Shadeform returned no instance types", "empty instance_types")
        logger.info("Shadeform: %s available quotes", len(quotes))
        return ok_result(self, http, quotes, rows, extras)
