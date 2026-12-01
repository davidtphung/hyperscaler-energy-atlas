"""Ornn OCPI daily index. Anonymous callers get the latest day."""

import json
import logging

from monitor.connectors.base import BaseConnector, fail_result, ok_result
from monitor.connectors.parse import evidence_snippet, looks_like_html, parse_ornn

logger = logging.getLogger(__name__)


class OrnnConnector(BaseConnector):
    API_URL = "https://api.ornnai.com/api/daily-index/all"

    def __init__(self, fixtures: dict | None = None):
        super().__init__(
            source_name="Ornn OCPI",
            source_url=self.API_URL,
            method="api",
            cadence="daily",
            tos_status="free anonymous tier, rate limited per IP; history API needs a key",
            rate_limit_per_minute=10,
        )
        self.fixtures = fixtures

    async def fetch(self, run_id: str):
        del run_id
        http = await self._request(self.API_URL)
        if http.error and http.status is None:
            return fail_result(self, http, http.error, http.error)
        if looks_like_html(http.text) or http.status != 200:
            return fail_result(self, http, f"Ornn HTTP {http.status}", evidence_snippet(http.text))
        try:
            rows = parse_ornn(json.loads(http.text))
        except Exception as exc:
            return fail_result(self, http, f"Ornn parse failed: {exc}", evidence_snippet(http.text))
        logger.info("Ornn: %s index rows", len(rows))
        return ok_result(self, http, [], [], {"indices": rows})
