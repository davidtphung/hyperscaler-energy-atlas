"""
FreeInference utilization reference.

The paths named in the original monitor spec (/api/dashboard, /api/history)
are checked and logged. A correlation is not invented when they are missing.
"""

import logging

from monitor.connectors.base import BaseConnector, fail_result
from monitor.connectors.parse import evidence_snippet, looks_like_html

logger = logging.getLogger(__name__)


class FreeInferenceConnector(BaseConnector):
    BASE_URL = "https://data.freeinference.org"

    def __init__(self, fixtures: dict | None = None):
        super().__init__(
            source_name="FreeInference",
            source_url=self.BASE_URL,
            method="api",
            cadence="not available",
            tos_status="site is a dataset hub; the utilization API in the original spec was not found",
            timeout_seconds=15,
            max_retries=2,
        )
        self.fixtures = fixtures

    async def fetch(self, run_id: str):
        del run_id
        checks = []
        for path in ("/api/dashboard", "/api/history?hours=24", "/"):
            http = await self._request(self.BASE_URL + path)
            if http.error and http.status is None:
                checks.append(f"{path}: {http.error}")
                continue
            if http.status == 200 and not looks_like_html(http.text) and path != "/":
                checks.append(f"{path}: HTTP 200 JSON")
            else:
                snippet = evidence_snippet(http.text) if http.text else ""
                checks.append(f"{path}: HTTP {http.status}. {snippet}")
        evidence = " | ".join(checks)
        logger.info("FreeInference: %s", evidence[:300])
        return fail_result(
            self,
            None,
            "FreeInference utilization API was not found, so no back-test correlation is computed",
            evidence,
        )
