"""rentgpu.link prices API. Logged from the live response, including timeouts."""

import logging

from monitor.connectors.base import BaseConnector, fail_result
from monitor.connectors.parse import evidence_snippet, looks_like_html

logger = logging.getLogger(__name__)


class RentGPUConnector(BaseConnector):
    def __init__(self, fixtures: dict | None = None):
        super().__init__(
            source_name="rentgpu.link",
            source_url="https://rentgpu.link/api/prices",
            method="api",
            cadence="unknown",
            tos_status="claimed keyless JSON API; not confirmed from this runner",
            timeout_seconds=12,
            max_retries=2,
        )
        self.fixtures = fixtures

    async def fetch(self, run_id: str):
        del run_id
        http = await self._request(self.source_url)
        if http.error and http.status is None:
            root = await self._request("https://rentgpu.link/")
            root_bit = ""
            if root.text:
                root_bit = " Site root: " + evidence_snippet(root.text)
            elif root.error:
                root_bit = f" Site root error: {root.error}"
            evidence = f"{http.error}.{root_bit}"
            return fail_result(self, http, "rentgpu.link /api/prices did not return data", evidence)
        if looks_like_html(http.text) or http.status != 200:
            return fail_result(
                self,
                http,
                f"rentgpu.link HTTP {http.status}",
                evidence_snippet(http.text),
            )
        return fail_result(
            self,
            http,
            "rentgpu.link returned a body this parser does not recognize",
            evidence_snippet(http.text),
        )
