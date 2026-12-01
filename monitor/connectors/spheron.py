"""Spheron GPU offers. Undocumented app endpoint. Labeled unofficial."""

import json
import logging

from monitor.connectors.base import BaseConnector, fail_result, ok_result
from monitor.connectors.parse import evidence_snippet, looks_like_html, parse_spheron

logger = logging.getLogger(__name__)


class SpheronConnector(BaseConnector):
    API_URL = "https://app.spheron.ai/api/gpu-offers"

    def __init__(self, fixtures: dict | None = None):
        super().__init__(
            source_name="Spheron (unofficial)",
            source_url=self.API_URL,
            method="api",
            cadence="hourly",
            tos_status="unofficial app endpoint",
        )
        self.fixtures = fixtures

    async def fetch(self, run_id: str):
        page = 1
        items = []
        last_http = None
        raw_parts = []
        while page <= 8:
            url = f"{self.API_URL}?page={page}&limit=100"
            http = await self._request(url)
            last_http = http
            if http.error and http.status is None:
                if items:
                    break
                return fail_result(self, http, http.error, http.error)
            if looks_like_html(http.text) or http.status != 200:
                if items:
                    break
                return fail_result(self, http, f"Spheron HTTP {http.status}", evidence_snippet(http.text))
            try:
                data = json.loads(http.text)
            except json.JSONDecodeError:
                return fail_result(self, http, "Spheron body was not JSON", evidence_snippet(http.text))
            raw_parts.append(http.text)
            batch = data.get("data") if isinstance(data, dict) else None
            if not isinstance(batch, list) or not batch:
                break
            items.extend(batch)
            total_pages = int(data.get("totalPages") or 1)
            # Fixture mode returns the same body for every page. Stop after one.
            if self.fixtures is not None or page >= total_pages:
                break
            page += 1
        if last_http is None:
            return fail_result(self, None, "Spheron was not requested", "no request")
        try:
            observed = self._now_utc()
            payload = {"data": items, "total": len(items)}
            quotes, rows, extras = parse_spheron(
                payload, run_id, observed, self._hash_payload("".join(raw_parts)), self.API_URL
            )
        except Exception as exc:
            return fail_result(self, last_http, f"Spheron parse failed: {exc}", str(exc))
        logger.info("Spheron: %s offers", len(rows))
        return ok_result(self, last_http, quotes, rows, extras)
