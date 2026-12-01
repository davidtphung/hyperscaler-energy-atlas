"""
Sources from the original monitor spec that do not have a usable public feed.

Each probe records the HTTP status and a short piece of evidence.
"""

import json
import logging

from monitor.connectors.base import BaseConnector, fail_result
from monitor.connectors.parse import evidence_snippet, looks_like_html

logger = logging.getLogger(__name__)


class ProbeConnector(BaseConnector):
    """One GET (or POST) whose result is logged and not parsed into quotes."""

    def __init__(
        self,
        source_name: str,
        source_url: str,
        cadence: str,
        tos_status: str,
        expect_note: str,
        fixtures: dict | None = None,
        method: str = "api",
        timeout_seconds: int = 20,
    ):
        super().__init__(
            source_name=source_name,
            source_url=source_url,
            method=method,
            cadence=cadence,
            tos_status=tos_status,
            timeout_seconds=timeout_seconds,
            max_retries=2,
        )
        self.expect_note = expect_note
        self.fixtures = fixtures

    async def fetch(self, run_id: str):
        del run_id
        http = await self._request(self.source_url)
        if http.error and http.status is None:
            return fail_result(self, http, f"{self.source_name}: {http.error}", f"{self.expect_note} {http.error}")
        body_note = evidence_snippet(http.text) if http.text else ""
        if http.status == 200 and http.text and not looks_like_html(http.text):
            try:
                payload = json.loads(http.text)
            except json.JSONDecodeError:
                payload = None
            meta_code = None
            if isinstance(payload, dict):
                meta = payload.get("meta")
                if isinstance(meta, dict):
                    meta_code = meta.get("code")
            if meta_code and int(meta_code) >= 400:
                message = payload.get("meta", {}).get("message") or body_note
                return fail_result(
                    self,
                    http,
                    f"{self.source_name}: HTTP 200 body says {meta_code}. {message}",
                    f"{self.expect_note} {body_note}",
                )
            return fail_result(
                self,
                http,
                f"{self.source_name}: HTTP 200 but no parser is wired for this feed. {self.expect_note}",
                body_note,
            )
        return fail_result(
            self,
            http,
            f"{self.source_name}: HTTP {http.status}. {self.expect_note}",
            body_note or self.expect_note,
        )


def extra_probes(fixtures: dict | None = None) -> list[ProbeConnector]:
    return [
        ProbeConnector(
            "GPUs.io",
            "https://gpus.io/",
            "not on a schedule",
            "Cloudflare challenge on a direct fetch; no public JSON API confirmed",
            "Direct fetch is a bot challenge.",
            fixtures,
            method="scrape",
        ),
        ProbeConnector(
            "GetDeploying",
            "https://getdeploying.com/",
            "not on a schedule",
            "public HTML catalog of providers; no JSON price API found",
            "HTML comparison site, not a machine-readable price feed.",
            fixtures,
            method="scrape",
        ),
        ProbeConnector(
            "Flopper",
            "https://flopper.io/",
            "not on a schedule",
            "Cloudflare challenge on a direct fetch; no public JSON API confirmed",
            "Direct fetch is a bot challenge.",
            fixtures,
            method="scrape",
        ),
        ProbeConnector(
            "Silicon Data",
            "https://api.silicondata.com/api/gpu-index/index",
            "daily when subscribed",
            "paid API; anonymous GET is not the documented method",
            "Index API requires a paid plan.",
            fixtures,
        ),
    ]
