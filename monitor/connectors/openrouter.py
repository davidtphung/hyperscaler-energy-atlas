"""
OpenRouter API only.

Models, providers, and per-model endpoints. The rankings website is not scraped.
Datasets rankings are called only when OPENROUTER_API_KEY is set.
"""

import asyncio
import json
import logging
import os

from monitor.connectors.base import BaseConnector, fail_result, ok_result
from monitor.connectors.parse import (
    build_market_structure,
    evidence_snippet,
    looks_like_html,
    parse_openrouter_endpoints,
    parse_openrouter_models,
    parse_openrouter_providers,
    select_endpoint_models,
)

logger = logging.getLogger(__name__)


class OpenRouterConnector(BaseConnector):
    MODELS_URL = "https://openrouter.ai/api/v1/models"
    PROVIDERS_URL = "https://openrouter.ai/api/v1/providers"
    DATASETS_URL = "https://openrouter.ai/api/v1/datasets/rankings-daily"

    def __init__(self, api_key: str | None = None, fixtures: dict | None = None, endpoint_limit: int = 12):
        super().__init__(
            source_name="OpenRouter",
            source_url=self.MODELS_URL,
            method="api",
            cadence="hourly models and endpoints; datasets daily when a key is set",
            tos_status="documented API; site scraping is not allowed and is not done",
            rate_limit_per_minute=30,
        )
        self.api_key = api_key if api_key is not None else os.environ.get("OPENROUTER_API_KEY")
        self.fixtures = fixtures
        self.endpoint_limit = endpoint_limit

    async def _json(self, url: str, headers: dict | None = None):
        http = await self._request(url, headers=headers)
        if http.error and http.status is None:
            return http, None, http.error
        if looks_like_html(http.text):
            return http, None, evidence_snippet(http.text)
        if http.status != 200:
            return http, None, f"HTTP {http.status}: {evidence_snippet(http.text)}"
        try:
            return http, json.loads(http.text), None
        except json.JSONDecodeError:
            return http, None, "body was not JSON"

    async def fetch(self, run_id: str):
        del run_id
        models_http, models_data, models_err = await self._json(self.MODELS_URL)
        if models_err or models_data is None:
            return fail_result(self, models_http, f"OpenRouter models failed: {models_err}", models_err)
        providers_http, providers_data, providers_err = await self._json(self.PROVIDERS_URL)
        if providers_err or providers_data is None:
            return fail_result(self, providers_http, f"OpenRouter providers failed: {providers_err}", providers_err)
        try:
            models = parse_openrouter_models(models_data)
            providers = parse_openrouter_providers(providers_data)
        except Exception as exc:
            return fail_result(self, models_http, f"OpenRouter parse failed: {exc}", str(exc))

        endpoints = []
        endpoint_errors = []
        limit = 1 if self.fixtures is not None else self.endpoint_limit
        for index, model_id in enumerate(select_endpoint_models(models, limit)):
            url = f"https://openrouter.ai/api/v1/models/{model_id}/endpoints"
            http, data, err = await self._json(url)
            if err or data is None:
                endpoint_errors.append(f"{model_id}: {err}")
                continue
            try:
                endpoints.extend(parse_openrouter_endpoints(data, providers))
            except Exception as exc:
                endpoint_errors.append(f"{model_id}: {exc}")
            if self.fixtures is None and index < self.endpoint_limit - 1:
                await asyncio.sleep(0.12)

        demand = await self._datasets()
        structure = build_market_structure(endpoints)
        extras = {
            "models": models,
            "providers": providers,
            "endpoints": endpoints,
            "market": structure,
            "token_demand": demand,
            "endpoint_errors": endpoint_errors[:8],
        }
        logger.info(
            "OpenRouter: %s models, %s providers, %s endpoints",
            len(models),
            len(providers),
            len(endpoints),
        )
        return ok_result(self, models_http, [], [], extras)

    async def _datasets(self) -> dict:
        if not self.api_key:
            http = await self._request(self.DATASETS_URL)
            status = http.status
            return {
                "status": "key_not_set",
                "http_status": status,
                "kind": "FACT",
                "message": (
                    "OPENROUTER_API_KEY is not set. Rankings were not loaded. "
                    f"A call without a key returned HTTP {status}. "
                    "The openrouter.ai rankings page is not scraped."
                ),
            }
        http, data, err = await self._json(
            self.DATASETS_URL,
            headers={"Authorization": f"Bearer {self.api_key}"},
        )
        if err or data is None:
            return {
                "status": "error",
                "http_status": http.status if http else None,
                "kind": "FACT",
                "message": f"Datasets request failed: {err}",
            }
        rows = _dataset_rows(data)
        return {
            "status": "ok" if rows is not None else "unparsed",
            "http_status": http.status,
            "kind": "FACT",
            "message": "OpenRouter Datasets rankings-daily. CC BY 4.0. Cite OpenRouter.",
            "rows": rows if rows is not None else [],
            "top_level_keys": sorted(data.keys()) if isinstance(data, dict) else ["list"],
        }


def _dataset_rows(data) -> list | None:
    items = data.get("data") if isinstance(data, dict) else data if isinstance(data, list) else None
    if not isinstance(items, list):
        return None
    rows = []
    for item in items:
        if not isinstance(item, dict):
            continue
        model = item.get("model") or item.get("slug") or item.get("id") or item.get("name")
        tokens = item.get("total_tokens")
        if tokens is None:
            tokens = item.get("tokens") or item.get("volume") or item.get("prompt_tokens")
        if model is None and tokens is None:
            continue
        rows.append({
            "model": model,
            "tokens": tokens,
            "date": item.get("date") or item.get("day"),
            "kind": "FACT",
        })
    return rows
