"""Vast.ai public bundles search. Place strings are not treated as cities."""

import asyncio
import json
import logging
from urllib.parse import quote

from monitor.connectors.base import BaseConnector, fail_result, ok_result
from monitor.connectors.parse import evidence_snippet, looks_like_html, parse_vast_offers

logger = logging.getLogger(__name__)

VAST_NAMES = [
    "H100 PCIE",
    "H100 NVL",
    "H100 SXM",
    "H100",
    "H200 NVL",
    "H200 SXM",
    "H200",
    "A100 PCIE",
    "A100 SXM4",
    "B200",
    "B300",
    "GB300",
    "GB200",
    "GH200",
    "L40S",
    "RTX 4090",
]


class VastAIConnector(BaseConnector):
    API_URL = "https://console.vast.ai/api/v0/bundles/"

    def __init__(self, fixtures: dict | None = None):
        super().__init__(
            source_name="Vast.ai",
            source_url=self.API_URL,
            method="api",
            cadence="hourly",
            tos_status="documented public search API; terms not fully reviewed",
            rate_limit_per_minute=20,
        )
        self.fixtures = fixtures

    def _url(self, query: dict) -> str:
        return f"{self.API_URL}?q={quote(json.dumps(query, separators=(',', ':')))}"

    async def fetch(self, run_id: str):
        offers = []
        errors = []
        last_http = None
        queries = [
            {
                "rentable": {"eq": True},
                "type": "ondemand",
                "order": [["dph_total", "asc"]],
                "limit": 64,
            }
        ]
        for name in VAST_NAMES:
            queries.append({
                "rentable": {"eq": True},
                "num_gpus": {"eq": 1},
                "gpu_frac": {"eq": 1},
                "type": "ondemand",
                "gpu_name": {"eq": name},
                "order": [["dph_total", "asc"]],
                "limit": 3,
            })
        raw_chunks = []
        for index, query in enumerate(queries):
            http = await self._request(self._url(query))
            last_http = http
            if http.error and http.status is None:
                errors.append(http.error)
                continue
            if looks_like_html(http.text) or http.status != 200:
                errors.append(f"HTTP {http.status}: {evidence_snippet(http.text)}")
                continue
            try:
                data = json.loads(http.text)
            except json.JSONDecodeError:
                errors.append("body was not JSON")
                continue
            raw_chunks.append(http.text[:200])
            batch = data.get("offers") if isinstance(data, dict) else None
            if isinstance(batch, list):
                offers.extend(batch)
            if self.fixtures is not None:
                break
            if index + 1 < len(queries):
                await asyncio.sleep(0.15)
        if not offers:
            evidence = errors[0] if errors else "no offers"
            return fail_result(self, last_http, f"Vast.ai returned no offers. {evidence}", evidence)
        try:
            observed = self._now_utc()
            quotes, rows, extras = parse_vast_offers(
                offers, run_id, observed, self._hash_payload("".join(raw_chunks)), self.API_URL
            )
        except Exception as exc:
            return fail_result(self, last_http, f"Vast.ai parse failed: {exc}", str(exc))
        if errors:
            extras["partial_errors"] = errors[:5]
        logger.info("Vast.ai: %s offers", len(rows))
        return ok_result(self, last_http, quotes, rows, extras)
