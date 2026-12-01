"""
Connector for Vast.ai public search bundles API.

API: POST https://console.vast.ai/api/v0/bundles/
Uses non-browser User-Agent (browser UA returns HTTP 403).
Vast hosts are anonymous and geolocation is country or state/country; city is never invented.
"""

import asyncio
import logging
from collections import Counter
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import BillingType, DataGap, Quote


logger = logging.getLogger(__name__)


def _extract_country(geolocation: Optional[str]) -> Optional[str]:
    """Extract country code from Vast geolocation like 'Virginia, US' or ', CN'."""
    if not geolocation or not isinstance(geolocation, str):
        return None
    parts = [p.strip() for p in geolocation.split(",") if p.strip()]
    if not parts:
        return None
    last = parts[-1]
    return last if len(last) <= 3 else parts[-1]


class VastAIConnector(BaseConnector):
    """Vast.ai public marketplace search offers connector."""

    API_URL = "https://console.vast.ai/api/v0/bundles/"

    GPU_MODELS = [
        "H100 SXM",
        "H100 PCIE",
        "H100 NVL",
        "H200",
        "H200 NVL",
        "B200",
        "B300",
        "GB300",
        "GB200",
        "GH200",
        "A100 SXM4",
        "A100 PCIE",
        "L40S",
        "RTX 4090",
        "RTX 5090",
    ]

    def __init__(self):
        super().__init__(
            source_name="Vast.ai",
            source_url=self.API_URL,
            method="api",
            cadence="hourly",
            tos_status="check terms",
            unofficial=False,
            rate_limit_per_minute=20,
        )

    def parse_offers(
        self,
        gpu_model: str,
        offers: list[dict[str, Any]],
        raw_text: str,
        run_id: str,
        observed_at: Optional[datetime] = None,
    ) -> tuple[list[Quote], list[DataGap], dict[str, Any]]:
        """Parse Vast.ai bundle offers for a single GPU model (or mixed bulk response)."""
        obs = observed_at or self._now_utc()
        raw_hash = self._hash_payload(raw_text)
        quotes: list[Quote] = []
        gaps: list[DataGap] = []

        valid_offers: list[tuple[Decimal, dict[str, Any]]] = []
        country_gpus: Counter[str] = Counter()
        total_gpus_available = 0

        for offer in offers:
            dph = offer.get("dph_total")
            num_gpus = max(1, int(offer.get("num_gpus") or 1))
            if dph is None or float(dph) <= 0:
                continue
            per_gpu = (Decimal(str(dph)) / Decimal(str(num_gpus))).quantize(
                Decimal("0.0001"), rounding=ROUND_HALF_UP
            )
            valid_offers.append((per_gpu, offer))
            total_gpus_available += num_gpus
            cc = _extract_country(offer.get("geolocation"))
            if cc:
                country_gpus[cc] += num_gpus

        if not valid_offers:
            gaps.append(
                DataGap(
                    source=self.source_name,
                    provider="Vast.ai",
                    gpu_model=gpu_model,
                    reason="no rentable on-demand offers returned",
                    observed_at=obs,
                )
            )
            return quotes, gaps, {
                "gpu_model": gpu_model,
                "offers_count": 0,
                "gpus_available": 0,
                "country_gpus": {},
            }

        valid_offers.sort(key=lambda pair: pair[0])
        cheapest_price, cheapest = valid_offers[0]
        geo = cheapest.get("geolocation")
        country = _extract_country(geo)
        # Clean leading comma like ', US' -> 'US'
        clean_region = (
            ", ".join(p.strip() for p in str(geo).split(",") if p.strip())
            if geo
            else None
        )

        # Vast hosts are anonymous and geolocation is frequently state/country only;
        # leave city=None to uphold the rule "city only where a source names one".
        quote = Quote(
            observed_at_utc=obs,
            source_timestamp=None,
            source=self.source_name,
            source_url=self.API_URL,
            unofficial=False,
            provider="Vast.ai",
            gpu_model=gpu_model,
            gpu_count=max(1, int(cheapest.get("num_gpus") or 1)),
            region=clean_region,
            city=None,
            country=country,
            billing_type=BillingType.ON_DEMAND,
            price_per_gpu_hour_usd=cheapest_price,
            currency_original="USD",
            in_stock=True,
            listings_count=len(valid_offers),
            available_count=total_gpus_available,
            ingest_run_id=run_id,
            raw_payload_hash=raw_hash,
        )
        quotes.append(quote)

        summary = {
            "gpu_model": gpu_model,
            "offers_count": len(valid_offers),
            "gpus_available": total_gpus_available,
            "cheapest_price_usd": float(cheapest_price),
            "median_price_usd": float(valid_offers[len(valid_offers) // 2][0]),
            "country_gpus": dict(country_gpus),
        }
        return quotes, gaps, summary

    async def fetch(self, run_id: str) -> FetchResult:
        """Fetch live rentable offers across tracked GPU models from Vast.ai."""
        quotes: list[Quote] = []
        gaps: list[DataGap] = []
        summaries: list[dict[str, Any]] = []
        country_totals: Counter[str] = Counter()
        observed_at = self._now_utc()
        last_status: Optional[int] = None

        try:
            for gpu_model in self.GPU_MODELS:
                query = {
                    "rentable": {"eq": True},
                    "gpu_frac": {"eq": 1},
                    "verified": {"eq": True},
                    "type": "ondemand",
                    "gpu_name": {"eq": gpu_model},
                    "order": [["dph_total", "asc"]],
                    "limit": 50,
                }
                try:
                    data, raw_text, status_code = await self._post_json(
                        self.API_URL, query
                    )
                    last_status = status_code
                    offers = data.get("offers", []) if isinstance(data, dict) else []
                    q_list, g_list, summary = self.parse_offers(
                        gpu_model=gpu_model,
                        offers=offers,
                        raw_text=raw_text,
                        run_id=run_id,
                        observed_at=observed_at,
                    )
                    quotes.extend(q_list)
                    gaps.extend(g_list)
                    summaries.append(summary)
                    for cc, cnt in summary.get("country_gpus", {}).items():
                        country_totals[cc] += cnt
                    await asyncio.sleep(0.15)
                except Exception as e:
                    logger.warning(f"Vast.ai query failed for {gpu_model}: {e}")
                    gaps.append(
                        DataGap(
                            source=self.source_name,
                            provider="Vast.ai",
                            gpu_model=gpu_model,
                            reason=f"query error: {e}",
                            observed_at=observed_at,
                        )
                    )

            if not quotes:
                err = "Vast.ai returned no valid quotes across tracked GPUs"
                self.metadata.last_error = err
                return FetchResult(
                    [], self.metadata, error=err, gaps=gaps, http_status=last_status
                )

            self.metadata.last_successful_fetch = observed_at
            self.metadata.last_error = None
            self.metadata.records_count = len(quotes)
            self.metadata.note = (
                f"{len(quotes)} GPU models priced on whole-GPU verified hosts "
                f"({sum(s['gpus_available'] for s in summaries)} rentable GPUs sampled "
                f"across {len(country_totals)} countries)."
            )
            logger.info(f"Vast.ai: fetched {len(quotes)} GPU quotes, {len(gaps)} gaps")
            return FetchResult(
                quotes=quotes,
                metadata=self.metadata,
                gaps=gaps,
                extra={
                    "by_gpu": summaries,
                    "country_gpus": dict(country_totals.most_common(20)),
                },
                http_status=last_status or 200,
            )
        except Exception as e:
            err = f"Vast.ai fetch failed: {e}"
            logger.error(err)
            self.metadata.last_error = err
            return FetchResult(
                [],
                self.metadata,
                error=err,
                http_status=self.metadata.http_status,
            )
