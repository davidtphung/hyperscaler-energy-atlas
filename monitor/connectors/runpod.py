"""RunPod public GraphQL gpuTypes. Stock status plus lowest price."""

import json
import logging

from monitor.connectors.base import BaseConnector, fail_result, ok_result
from monitor.connectors.parse import evidence_snippet, looks_like_html, parse_runpod

logger = logging.getLogger(__name__)

QUERY = """query { gpuTypes { id displayName memoryInGb secureCloud communityCloud
 lowestPrice { minimumBidPrice uninterruptablePrice stockStatus } } }"""


class RunPodConnector(BaseConnector):
    API_URL = "https://api.runpod.io/graphql"

    def __init__(self, fixtures: dict | None = None):
        super().__init__(
            source_name="RunPod",
            source_url=self.API_URL,
            method="api",
            cadence="hourly",
            tos_status="public GraphQL gpuTypes query, no key",
        )
        self.fixtures = fixtures

    async def fetch(self, run_id: str):
        http = await self._request(
            self.API_URL,
            method="POST",
            headers={"content-type": "application/json", "accept": "application/json"},
            json_body={"query": QUERY},
        )
        if http.error and http.status is None:
            return fail_result(self, http, http.error, http.error)
        if looks_like_html(http.text) or http.status != 200:
            return fail_result(self, http, f"RunPod HTTP {http.status}", evidence_snippet(http.text))
        try:
            data = json.loads(http.text)
            if data.get("errors"):
                return fail_result(self, http, "RunPod GraphQL errors", json.dumps(data["errors"])[:300])
            observed = self._now_utc()
            quotes, rows, extras = parse_runpod(
                data, run_id, observed, self._hash_payload(http.text), self.API_URL
            )
        except Exception as exc:
            return fail_result(self, http, f"RunPod parse failed: {exc}", evidence_snippet(http.text))
        logger.info("RunPod: %s rows", len(rows))
        return ok_result(self, http, quotes, rows, extras)
