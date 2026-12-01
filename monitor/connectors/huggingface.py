"""Hugging Face model drops, plus a logged check of the VIDraft dataset server."""

import json
import logging

from monitor.connectors.base import BaseConnector, fail_result, ok_result
from monitor.connectors.parse import evidence_snippet, looks_like_html, parse_hf_models

logger = logging.getLogger(__name__)


class HuggingFaceConnector(BaseConnector):
    API_URL = "https://huggingface.co/api/models?sort=createdAt&direction=-1&limit=30"
    VIDRAFT_URL = (
        "https://datasets-server.huggingface.co/rows?dataset=VIDraft/ai-model-market-daily"
        "&config=default&split=train&offset=0&length=1"
    )

    def __init__(self, fixtures: dict | None = None):
        super().__init__(
            source_name="Hugging Face",
            source_url=self.API_URL,
            method="api",
            cadence="daily",
            tos_status="public Hub API, rate limited",
        )
        self.fixtures = fixtures

    async def fetch(self, run_id: str):
        del run_id
        http = await self._request(self.API_URL)
        if http.error and http.status is None:
            return fail_result(self, http, http.error, http.error)
        if looks_like_html(http.text) or http.status != 200:
            return fail_result(self, http, f"Hugging Face HTTP {http.status}", evidence_snippet(http.text))
        try:
            models = parse_hf_models(json.loads(http.text))
        except Exception as exc:
            return fail_result(self, http, f"Hugging Face parse failed: {exc}", evidence_snippet(http.text))
        vidraft = await self._vidraft()
        logger.info("Hugging Face: %s new models", len(models))
        return ok_result(self, http, [], [], {"models": models, "vidraft": vidraft})

    async def _vidraft(self) -> dict:
        http = await self._request(self.VIDRAFT_URL)
        if http.error and http.status is None:
            return {"ok": False, "http_status": None, "evidence": http.error}
        if http.status == 200 and not looks_like_html(http.text):
            return {"ok": True, "http_status": 200, "evidence": "VIDraft rows endpoint returned JSON."}
        return {
            "ok": False,
            "http_status": http.status,
            "evidence": evidence_snippet(http.text) if http.text else http.error,
        }
