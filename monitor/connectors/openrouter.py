"""
Connector for OpenRouter public APIs.

Strictly API-only. NEVER scrapes openrouter.ai web pages (prohibited by ToS).
Endpoints:
1. GET /api/v1/models (keyless) - catalog, created dates, token prices
2. GET /api/v1/providers (keyless) - provider list, headquarters, country codes
3. GET /api/v1/models/{author}/{slug}/endpoints (keyless) - per-model providers,
   region tags, quantization, pricing, uptime (5m, 30m, 1d)
4. GET /api/v1/datasets/rankings-daily (requires OPENROUTER_API_KEY, CC BY 4.0)

OpenRouter never names a data center; locations stay strictly at provider + country level.
"""

import asyncio
import logging
import os
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import DemandSignal


logger = logging.getLogger(__name__)

# Providers on OpenRouter that overlap with Hypergrid atlas buyers/counterparties
HYPERGRID_OVERLAP_PATTERNS = (
    "anthropic",
    "openai",
    "xai",
    "google",
    "amazon",
    "bedrock",
    "azure",
    "microsoft",
    "meta",
    "coreweave",
    "crusoe",
    "nebius",
    "nvidia",
    "alibaba",
    "baidu",
    "tencent",
)

# High-priority frontier & open-weight models to inspect via /endpoints
PRIORITY_MODEL_PREFIXES = (
    "deepseek/deepseek-v4.1-flash",
    "deepseek/deepseek-r1-0528",
    "deepseek/deepseek-v3.2",
    "deepseek/deepseek-r1",
    "deepseek/deepseek-chat",
    "anthropic/claude-opus",
    "anthropic/claude-sonnet",
    "openai/gpt-5",
    "openai/gpt-4o",
    "openai/o3",
    "google/gemini-4",
    "google/gemini-2.5",
    "x-ai/grok",
    "meta-llama/llama-4",
    "meta-llama/llama-3.3",
    "qwen/qwen3",
    "moonshotai/kimi",
    "mistralai/mistral-large",
    "stepfun/step",
    "minimax/minimax",
    "z-ai/glm",
)


def _is_hypergrid_overlap(name_or_slug: str) -> bool:
    low = name_or_slug.lower()
    return any(pat in low for pat in HYPERGRID_OVERLAP_PATTERNS)


def _per_mtok(raw: Any) -> Optional[float]:
    """Convert OpenRouter per-token string price to USD per 1M tokens."""
    if raw is None:
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if val < 0:
        return None
    return round(val * 1_000_000.0, 4)


def _blended_8_to_1(prompt_mtok: Optional[float], completion_mtok: Optional[float]) -> Optional[float]:
    """8:1 input:output blended price per 1M tokens (matches InferenceX chat mix)."""
    if prompt_mtok is None or completion_mtok is None:
        return None
    return round((8.0 * prompt_mtok + completion_mtok) / 9.0, 4)


def _median_float(values: list[float]) -> float:
    s = sorted(values)
    n = len(s)
    mid = n // 2
    return s[mid] if n % 2 == 1 else (s[mid - 1] + s[mid]) / 2.0


def _unix_to_iso(ts: Any) -> Optional[str]:
    if ts is None:
        return None
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OSError):
        return None


class OpenRouterConnector(BaseConnector):
    """OpenRouter public API connector (models, providers, endpoints, optional datasets)."""

    MODELS_URL = "https://openrouter.ai/api/v1/models"
    PROVIDERS_URL = "https://openrouter.ai/api/v1/providers"
    ENDPOINTS_URL_TEMPLATE = "https://openrouter.ai/api/v1/models/{model_id}/endpoints"
    DATASETS_URL = "https://openrouter.ai/api/v1/datasets/rankings-daily"

    def __init__(self, api_key: Optional[str] = None, max_endpoint_models: int = 30):
        super().__init__(
            source_name="OpenRouter",
            source_url=self.MODELS_URL,
            method="api",
            cadence="hourly",
            tos_status="allowed",
            unofficial=False,
            rate_limit_per_minute=30,
        )
        self.api_key = api_key or os.environ.get("OPENROUTER_API_KEY")
        self.max_endpoint_models = max_endpoint_models

    def parse_models(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        """Parse /api/v1/models response into normalized model records."""
        rows: list[dict[str, Any]] = []
        for m in payload.get("data") or []:
            mid = str(m.get("id") or "").strip()
            if not mid:
                continue
            pricing = m.get("pricing") or {}
            prompt_mtok = _per_mtok(pricing.get("prompt"))
            completion_mtok = _per_mtok(pricing.get("completion"))
            cache_read_mtok = _per_mtok(pricing.get("input_cache_read"))
            author = mid.lstrip("~").split("/")[0] if "/" in mid else "unknown"
            rows.append(
                {
                    "id": mid,
                    "name": str(m.get("name") or mid),
                    "author": author,
                    "is_alias": mid.startswith("~") or bool(m.get("alias_target")),
                    "created_ts": m.get("created"),
                    "created_utc": _unix_to_iso(m.get("created")),
                    "context_length": m.get("context_length"),
                    "prompt_per_mtok": prompt_mtok,
                    "completion_per_mtok": completion_mtok,
                    "cache_read_per_mtok": cache_read_mtok,
                    "blended_per_mtok": _blended_8_to_1(prompt_mtok, completion_mtok),
                    "hugging_face_id": m.get("hugging_face_id"),
                }
            )
        return rows

    def parse_providers(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        """Parse /api/v1/providers response into normalized provider metadata."""
        rows: list[dict[str, Any]] = []
        for p in payload.get("data") or []:
            name = str(p.get("name") or "").strip()
            slug = str(p.get("slug") or "").strip()
            if not name:
                continue
            dcs = [str(c) for c in (p.get("datacenters") or []) if c]
            rows.append(
                {
                    "name": name,
                    "slug": slug,
                    "headquarters": p.get("headquarters"),
                    "countries": sorted(set(dcs)),
                    "hypergrid_overlap": _is_hypergrid_overlap(f"{name} {slug}"),
                    "status_page_url": p.get("status_page_url"),
                }
            )
        return rows

    def parse_endpoints_payload(
        self,
        payload: dict[str, Any],
        providers_by_key: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Parse /api/v1/models/{author}/{slug}/endpoints response."""
        data = payload.get("data") or {}
        model_id = str(data.get("id") or "").strip()
        model_name = str(data.get("name") or model_id)
        endpoints = data.get("endpoints") or []

        parsed: list[dict[str, Any]] = []
        for ep in endpoints:
            prov_name = str(ep.get("provider_name") or "").strip()
            if not prov_name:
                continue
            tag = str(ep.get("tag") or "").strip() or None
            tag_slug = tag.split("/")[0].lower() if tag else ""
            prov_meta = (
                providers_by_key.get(prov_name.lower())
                or providers_by_key.get(tag_slug)
                or {}
            )
            countries = list(prov_meta.get("countries") or [])
            if not countries and tag and "/" in tag:
                suffix = tag.split("/", 1)[1].upper()
                if len(suffix) == 2 and suffix.isalpha():
                    countries = [suffix]

            pricing = ep.get("pricing") or {}
            prompt_mtok = _per_mtok(pricing.get("prompt"))
            completion_mtok = _per_mtok(pricing.get("completion"))
            parsed.append(
                {
                    "model_id": model_id or str(ep.get("model_id") or ""),
                    "model_name": model_name or str(ep.get("model_name") or ""),
                    "provider_name": prov_name,
                    "tag": tag,
                    "countries": countries,
                    "headquarters": prov_meta.get("headquarters"),
                    "hypergrid_overlap": bool(
                        prov_meta.get("hypergrid_overlap")
                        or _is_hypergrid_overlap(prov_name)
                    ),
                    "quantization": ep.get("quantization"),
                    "prompt_per_mtok": prompt_mtok,
                    "completion_per_mtok": completion_mtok,
                    "blended_per_mtok": _blended_8_to_1(prompt_mtok, completion_mtok),
                    "uptime_last_5m": ep.get("uptime_last_5m"),
                    "uptime_last_30m": ep.get("uptime_last_30m"),
                    "uptime_last_1d": ep.get("uptime_last_1d"),
                    "latency_last_30m": ep.get("latency_last_30m"),
                    "throughput_last_30m": ep.get("throughput_last_30m"),
                    "status": ep.get("status"),
                }
            )
        return parsed

    def build_analytics(
        self,
        models: list[dict[str, Any]],
        providers: list[dict[str, Any]],
        endpoints: list[dict[str, Any]],
        tracked_model_ids: list[str],
    ) -> dict[str, Any]:
        """Compute provider tiers, single-provider gaps, price spreads, uptime, and model drops."""
        # 1. Model drops: newest 30 models by created_ts
        sorted_models = sorted(
            [m for m in models if m.get("created_ts") is not None],
            key=lambda m: int(m["created_ts"]),
            reverse=True,
        )
        model_drops = sorted_models[:30]

        # 2. Group endpoints by model and by provider
        by_model: dict[str, list[dict[str, Any]]] = defaultdict(list)
        by_provider: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for ep in endpoints:
            by_model[ep["model_id"]].append(ep)
            by_provider[ep["provider_name"]].append(ep)

        total_tracked = max(1, len(tracked_model_ids))

        # 3. Provider tiers (ranked by unique tracked models served)
        provider_tiers: list[dict[str, Any]] = []
        for prov_name, eps in by_provider.items():
            unique_models = sorted({e["model_id"] for e in eps})
            countries = sorted({c for e in eps for c in e.get("countries", [])})
            u5 = [float(e["uptime_last_5m"]) for e in eps if e.get("uptime_last_5m") is not None]
            u30 = [float(e["uptime_last_30m"]) for e in eps if e.get("uptime_last_30m") is not None]
            u1d = [float(e["uptime_last_1d"]) for e in eps if e.get("uptime_last_1d") is not None]
            degraded = sum(
                1
                for e in eps
                if (e.get("uptime_last_30m") is not None and float(e["uptime_last_30m"]) < 99.0)
                or (e.get("uptime_last_1d") is not None and float(e["uptime_last_1d"]) < 99.0)
            )
            models_count = len(unique_models)
            if models_count >= 10:
                tier = "Tier 1 (Broad)"
            elif models_count >= 4:
                tier = "Tier 2 (Multi-model)"
            else:
                tier = "Tier 3 (Specialist)"

            provider_tiers.append(
                {
                    "provider_name": prov_name,
                    "tier": tier,
                    "models_served": models_count,
                    "endpoints_count": len(eps),
                    "tracked_coverage_pct": round((models_count / total_tracked) * 100.0, 1),
                    "countries": countries,
                    "hypergrid_overlap": any(e.get("hypergrid_overlap") for e in eps),
                    "avg_uptime_5m": round(sum(u5) / len(u5), 2) if u5 else None,
                    "avg_uptime_30m": round(sum(u30) / len(u30), 2) if u30 else None,
                    "avg_uptime_1d": round(sum(u1d) / len(u1d), 2) if u1d else None,
                    "degraded_endpoints": degraded,
                }
            )
        provider_tiers.sort(
            key=lambda p: (-p["models_served"], -p["endpoints_count"], p["provider_name"])
        )

        # 4. Single-provider models (supply gap) & cheapest vs median price spread
        models_by_id = {m["id"]: m for m in models}
        single_provider_models: list[dict[str, Any]] = []
        price_spreads: list[dict[str, Any]] = []

        for mid, eps in sorted(by_model.items()):
            unique_providers = sorted({e["provider_name"] for e in eps})
            m_info = models_by_id.get(mid, {})
            if len(unique_providers) == 1:
                ep0 = eps[0]
                single_provider_models.append(
                    {
                        "model_id": mid,
                        "model_name": ep0["model_name"] or m_info.get("name", mid),
                        "provider_name": unique_providers[0],
                        "tag": ep0.get("tag"),
                        "countries": ep0.get("countries", []),
                        "prompt_per_mtok": ep0.get("prompt_per_mtok"),
                        "completion_per_mtok": ep0.get("completion_per_mtok"),
                        "uptime_last_1d": ep0.get("uptime_last_1d"),
                    }
                )
            elif len(unique_providers) >= 2:
                # One cheapest blended price per provider for fair spread comparison
                prov_best: dict[str, dict[str, Any]] = {}
                for e in eps:
                    blended = e.get("blended_per_mtok")
                    if blended is None or blended <= 0:
                        continue
                    pn = e["provider_name"]
                    if pn not in prov_best or blended < prov_best[pn]["blended_per_mtok"]:
                        prov_best[pn] = e
                if len(prov_best) >= 2:
                    ordered = sorted(
                        prov_best.values(), key=lambda e: e["blended_per_mtok"]
                    )
                    blended_vals = [e["blended_per_mtok"] for e in ordered]
                    cheapest = ordered[0]
                    most_exp = ordered[-1]
                    med = round(_median_float(blended_vals), 4)
                    spread_pct = (
                        round(((med - cheapest["blended_per_mtok"]) / med) * 100.0, 1)
                        if med > 0
                        else 0.0
                    )
                    price_spreads.append(
                        {
                            "model_id": mid,
                            "model_name": cheapest["model_name"],
                            "provider_count": len(ordered),
                            "cheapest_provider": cheapest["provider_name"],
                            "cheapest_blended_per_mtok": cheapest["blended_per_mtok"],
                            "cheapest_prompt_per_mtok": cheapest["prompt_per_mtok"],
                            "cheapest_completion_per_mtok": cheapest["completion_per_mtok"],
                            "median_blended_per_mtok": med,
                            "max_provider": most_exp["provider_name"],
                            "max_blended_per_mtok": most_exp["blended_per_mtok"],
                            "cheapest_vs_median_discount_pct": spread_pct,
                            "max_to_min_ratio": (
                                round(
                                    most_exp["blended_per_mtok"]
                                    / cheapest["blended_per_mtok"],
                                    2,
                                )
                                if cheapest["blended_per_mtok"] > 0
                                else None
                            ),
                        }
                    )

        price_spreads.sort(
            key=lambda x: (
                -(x["cheapest_vs_median_discount_pct"] or 0),
                -x["provider_count"],
            )
        )

        # 5. Uptime board (lowest uptime first so stress signals surface immediately)
        uptime_board = sorted(
            [
                {
                    "model_id": e["model_id"],
                    "model_name": e["model_name"],
                    "provider_name": e["provider_name"],
                    "tag": e.get("tag"),
                    "countries": e.get("countries", []),
                    "quantization": e.get("quantization"),
                    "uptime_last_5m": e.get("uptime_last_5m"),
                    "uptime_last_30m": e.get("uptime_last_30m"),
                    "uptime_last_1d": e.get("uptime_last_1d"),
                    "latency_last_30m": e.get("latency_last_30m"),
                    "throughput_last_30m": e.get("throughput_last_30m"),
                    "status": e.get("status"),
                }
                for e in endpoints
            ],
            key=lambda e: (
                e["uptime_last_30m"] if e["uptime_last_30m"] is not None else 999.0,
                e["uptime_last_1d"] if e["uptime_last_1d"] is not None else 999.0,
                e["provider_name"],
            ),
        )

        # Provider country counts across all 124 OpenRouter providers
        country_provider_counts: dict[str, int] = defaultdict(int)
        for p in providers:
            for cc in p.get("countries", []):
                country_provider_counts[cc] += 1

        # Calculator model presets sourced from live OpenRouter /models
        calc_models = []
        for target_id in (
            "deepseek/deepseek-r1-0528",
            "deepseek/deepseek-v3.2",
            "deepseek/deepseek-v4.1-flash-1017",
            "deepseek/deepseek-v4.1-flash",
            "anthropic/claude-opus-5.5",
            "google/gemini-4-neon",
        ):
            found = models_by_id.get(target_id)
            if found and found.get("prompt_per_mtok") is not None:
                calc_models.append(found)

        return {
            "models_count": len(models),
            "providers_count": len(providers),
            "tracked_models_count": len(tracked_model_ids),
            "endpoints_count": len(endpoints),
            "model_drops": model_drops,
            "where_models_run": endpoints,
            "where_models_run_note": (
                "OpenRouter names only the inference provider, region tag, and provider country "
                "codes. It never names a data center."
            ),
            "provider_tiers": provider_tiers,
            "provider_tiers_note": (
                "Providers ranked by tracked models served on OpenRouter /endpoints. "
                "Weekly tokens by provider are not public and are not estimated."
            ),
            "single_provider_models": single_provider_models,
            "price_spreads": price_spreads,
            "uptime_board": uptime_board,
            "provider_countries": dict(
                sorted(country_provider_counts.items(), key=lambda kv: (-kv[1], kv[0]))
            ),
            "hypergrid_overlap_providers": [
                p for p in providers if p.get("hypergrid_overlap")
            ],
            "calculator_models": calc_models,
        }

    def _select_models_for_endpoints(self, models: list[dict[str, Any]]) -> list[str]:
        """Choose concrete frontier + newest models to inspect via /endpoints."""
        selected: list[str] = []
        seen: set[str] = set()

        non_alias = [
            m
            for m in models
            if not m.get("is_alias")
            and "/" in m["id"]
            and ":" not in m["id"]
        ]

        # First: priority frontier/open-weight families
        for prefix in PRIORITY_MODEL_PREFIXES:
            matches = [m for m in non_alias if m["id"].startswith(prefix)]
            matches.sort(key=lambda m: int(m.get("created_ts") or 0), reverse=True)
            for m in matches[:2]:
                if m["id"] not in seen:
                    seen.add(m["id"])
                    selected.append(m["id"])
                    if len(selected) >= self.max_endpoint_models:
                        return selected

        # Fill remaining slots with newest non-alias models
        newest = sorted(
            non_alias, key=lambda m: int(m.get("created_ts") or 0), reverse=True
        )
        for m in newest:
            if m["id"] not in seen:
                seen.add(m["id"])
                selected.append(m["id"])
                if len(selected) >= self.max_endpoint_models:
                    break
        return selected

    async def _fetch_datasets(self) -> tuple[dict[str, Any], list[DemandSignal]]:
        """
        Fetch OpenRouter Datasets rankings-daily ONLY when OPENROUTER_API_KEY is set.
        Never scrapes openrouter.ai/rankings.
        """
        if not self.api_key:
            return (
                {
                    "status": "key_not_set",
                    "env_var": "OPENROUTER_API_KEY",
                    "url": self.DATASETS_URL,
                    "http_status_without_key": 401,
                    "license": "CC BY 4.0",
                    "citation": "Source: OpenRouter (openrouter.ai/rankings)",
                    "message": (
                        "OPENROUTER_API_KEY is not set. Provide any free OpenRouter API key to "
                        "enable daily/weekly token demand from /api/v1/datasets/rankings-daily "
                        "(top 50 models plus an other row). Web scraping is prohibited by OpenRouter ToS."
                    ),
                    "rows": [],
                },
                [],
            )

        try:
            data, _, status_code = await self._get_json(
                self.DATASETS_URL,
                headers={"Authorization": f"Bearer {self.api_key}"},
            )
            rows = data.get("data") if isinstance(data, dict) else data
            if not isinstance(rows, list):
                rows = []
            signals: list[DemandSignal] = []
            now = self._now_utc()
            for r in rows[:100]:
                if not isinstance(r, dict):
                    continue
                model = str(r.get("model") or r.get("model_id") or r.get("slug") or "")
                tokens = r.get("tokens") or r.get("total_tokens")
                if model and tokens is not None:
                    signals.append(
                        DemandSignal(
                            model_name=model,
                            metric="openrouter_tokens",
                            value=Decimal(str(tokens)),
                            date=now,
                            source="OpenRouter Datasets",
                            source_url=self.DATASETS_URL,
                        )
                    )
            return (
                {
                    "status": "ok",
                    "http_status": status_code,
                    "url": self.DATASETS_URL,
                    "license": "CC BY 4.0",
                    "citation": "Source: OpenRouter (openrouter.ai/rankings)",
                    "rows": rows[:100],
                },
                signals,
            )
        except Exception as e:
            return (
                {
                    "status": "error",
                    "url": self.DATASETS_URL,
                    "error": str(e),
                    "rows": [],
                },
                [],
            )

    async def fetch(self, run_id: str) -> FetchResult:
        """Fetch live models, providers, per-model endpoints, and optional datasets."""
        try:
            models_raw, _, models_status = await self._get_json(self.MODELS_URL)
            providers_raw, _, _ = await self._get_json(self.PROVIDERS_URL)

            models = self.parse_models(models_raw)
            providers = self.parse_providers(providers_raw)

            providers_by_key: dict[str, dict[str, Any]] = {}
            for p in providers:
                providers_by_key[p["name"].lower()] = p
                if p.get("slug"):
                    providers_by_key[p["slug"].lower()] = p

            tracked_ids = self._select_models_for_endpoints(models)

            sem = asyncio.Semaphore(5)

            async def _fetch_one_ep(mid: str) -> list[dict[str, Any]]:
                url = self.ENDPOINTS_URL_TEMPLATE.format(model_id=mid)
                async with sem:
                    try:
                        ep_raw, _, _ = await self._get_json(url)
                        return self.parse_endpoints_payload(ep_raw, providers_by_key)
                    except Exception as err:
                        logger.debug(f"OpenRouter endpoints skipped for {mid}: {err}")
                        return []

            ep_batches = await asyncio.gather(*(_fetch_one_ep(mid) for mid in tracked_ids))
            all_endpoints = [ep for batch in ep_batches for ep in batch]

            datasets_info, demand_signals = await self._fetch_datasets()
            analytics = self.build_analytics(models, providers, all_endpoints, tracked_ids)
            analytics["datasets"] = datasets_info

            obs = self._now_utc()
            self.metadata.last_successful_fetch = obs
            self.metadata.last_error = None
            self.metadata.records_count = len(models) + len(providers) + len(all_endpoints)
            self.metadata.note = (
                f"{len(models)} models, {len(providers)} providers, "
                f"{len(all_endpoints)} endpoints across {len(tracked_ids)} models. "
                f"Datasets API: {datasets_info['status']}."
            )
            logger.info(
                f"OpenRouter: {len(models)} models, {len(providers)} providers, "
                f"{len(all_endpoints)} endpoints (datasets={datasets_info['status']})"
            )
            return FetchResult(
                quotes=[],
                metadata=self.metadata,
                demand_signals=demand_signals,
                extra=analytics,
                http_status=models_status,
            )
        except Exception as e:
            err = f"OpenRouter fetch failed: {e}"
            logger.error(err)
            self.metadata.last_error = err
            return FetchResult(
                [], self.metadata, error=err, http_status=self.metadata.http_status
            )
