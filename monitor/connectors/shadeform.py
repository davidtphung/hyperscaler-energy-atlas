"""
Connector for Shadeform instance types API.

Best public source for city-level GPU availability across 18 clouds.
API: https://api.shadeform.ai/v1/instances/types
"""

import logging
import os
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import BillingType, DataGap, Quote


logger = logging.getLogger(__name__)


def _parse_display_name(display_name: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """
    Parse Shadeform display_name like 'US, Des Moines, IA' or 'FI, Helsinki'.

    Returns (country, city). Only populates city when Shadeform explicitly names one.
    """
    if not display_name or not isinstance(display_name, str):
        return None, None
    parts = [p.strip() for p in display_name.split(",") if p.strip()]
    if len(parts) >= 3:
        return parts[0], f"{parts[1]}, {parts[2]}"
    if len(parts) == 2:
        return parts[0], parts[1]
    if len(parts) == 1 and len(parts[0]) == 2:
        return parts[0], None
    return None, None


class ShadeformConnector(BaseConnector):
    """
    Shadeform instance types API connector.

    Returns 300+ instance types across 18 clouds with per-region availability.
    Prices in the API (`hourly_price`) are integer cents per instance-hour.
    Docs specify X-API-KEY auth; endpoint also responds keyless (pass
    SHADEFORM_API_KEY env var when available to stay on the documented path).
    """

    API_URL = "https://api.shadeform.ai/v1/instances/types"

    def __init__(self, api_key: Optional[str] = None):
        super().__init__(
            source_name="Shadeform",
            source_url=self.API_URL,
            method="api",
            cadence="hourly",
            tos_status="allowed",
            unofficial=False,
            rate_limit_per_minute=30,
        )
        self.api_key = api_key or os.environ.get("SHADEFORM_API_KEY")

    def parse_payload(
        self,
        data: dict[str, Any],
        raw_text: str,
        run_id: str,
        observed_at: Optional[datetime] = None,
    ) -> tuple[list[Quote], list[DataGap], dict[str, Any]]:
        """Parse Shadeform /v1/instances/types JSON into normalized Quotes and summaries."""
        obs = observed_at or self._now_utc()
        raw_hash = self._hash_payload(raw_text)
        instance_types = data.get("instance_types", [])

        quotes: list[Quote] = []
        gaps: list[DataGap] = []
        gpu_regions: dict[str, dict[str, Any]] = defaultdict(
            lambda: {
                "available_regions": 0,
                "total_regions": 0,
                "lowest_price_usd": None,
                "clouds_available": set(),
            }
        )
        city_rows: list[dict[str, Any]] = []

        for inst in instance_types:
            cloud = inst.get("cloud")
            cfg = inst.get("configuration") or {}
            gpu_type = inst.get("gpu_type") or cfg.get("gpu_type")
            raw_num_gpus = inst.get("num_gpus")
            if raw_num_gpus is None:
                raw_num_gpus = cfg.get("num_gpus")
            num_gpus = int(raw_num_gpus) if raw_num_gpus is not None else 0
            hourly_cents = inst.get("hourly_price")
            availability = inst.get("availability") or []

            # Exclude CPU-only instances (num_gpus == 0 or gpu_type == 'CPU')
            if not cloud or not gpu_type or num_gpus < 1 or str(gpu_type).strip().upper() == "CPU":
                continue

            price_per_gpu: Optional[Decimal] = None
            if hourly_cents is not None and float(hourly_cents) > 0:
                price_per_gpu = (
                    Decimal(str(hourly_cents)) / Decimal("100") / Decimal(str(num_gpus))
                ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

            for reg in availability:
                available = bool(reg.get("available"))
                region_slug = reg.get("region")
                display_name = reg.get("display_name")
                rental_type = (reg.get("rental_type") or "on_demand").lower()
                billing = (
                    BillingType.SPOT
                    if "spot" in rental_type
                    else BillingType.ON_DEMAND
                )
                country, city = _parse_display_name(display_name)
                region_label = display_name or region_slug

                summary = gpu_regions[str(gpu_type)]
                summary["total_regions"] += 1
                if available:
                    summary["available_regions"] += 1
                    summary["clouds_available"].add(str(cloud))
                    if price_per_gpu is not None:
                        p_float = float(price_per_gpu)
                        if (
                            summary["lowest_price_usd"] is None
                            or p_float < summary["lowest_price_usd"]
                        ):
                            summary["lowest_price_usd"] = p_float

                    quote = Quote(
                        observed_at_utc=obs,
                        source_timestamp=None,
                        source=self.source_name,
                        source_url=self.API_URL,
                        unofficial=False,
                        provider=str(cloud),
                        gpu_model=str(gpu_type),
                        gpu_count=num_gpus,
                        region=region_label,
                        city=city,
                        country=country,
                        billing_type=billing,
                        price_per_gpu_hour_usd=price_per_gpu,
                        currency_original="USD",
                        in_stock=True,
                        listings_count=1,
                        available_count=1,
                        total_count=1,
                        ingest_run_id=run_id,
                        raw_payload_hash=raw_hash,
                    )
                    quotes.append(quote)
                    if city:
                        city_rows.append(
                            {
                                "source": self.source_name,
                                "provider": str(cloud),
                                "gpu_model": str(gpu_type),
                                "gpu_count": num_gpus,
                                "city": city,
                                "country": country,
                                "billing_type": billing.value,
                                "price_per_gpu_hour_usd": (
                                    float(price_per_gpu) if price_per_gpu is not None else None
                                ),
                                "in_stock": True,
                            }
                        )
                else:
                    gaps.append(
                        DataGap(
                            source=self.source_name,
                            provider=str(cloud),
                            gpu_model=str(gpu_type),
                            reason=f"unavailable in {region_label or 'region'}",
                            observed_at=obs,
                        )
                    )

        # Build aggregate availability summary per GPU type
        avail_summary = []
        for gpu, stats in sorted(gpu_regions.items()):
            avail_summary.append(
                {
                    "gpu_model": gpu,
                    "available_regions": stats["available_regions"],
                    "total_regions": stats["total_regions"],
                    "lowest_price_usd": stats["lowest_price_usd"],
                    "clouds_available": sorted(stats["clouds_available"]),
                }
            )
            # Emit a summary sold-out quote when a GPU has 0 available regions
            if stats["available_regions"] == 0 and stats["total_regions"] > 0:
                quotes.append(
                    Quote(
                        observed_at_utc=obs,
                        source_timestamp=None,
                        source=self.source_name,
                        source_url=self.API_URL,
                        unofficial=False,
                        provider="Shadeform (all clouds)",
                        gpu_model=gpu,
                        gpu_count=1,
                        region="all listed regions",
                        city=None,
                        country=None,
                        billing_type=BillingType.ON_DEMAND,
                        price_per_gpu_hour_usd=None,
                        currency_original="USD",
                        in_stock=False,
                        listings_count=0,
                        available_count=0,
                        total_count=stats["total_regions"],
                        ingest_run_id=run_id,
                        raw_payload_hash=raw_hash,
                    )
                )

        extra = {
            "instance_types_count": len(instance_types),
            "availability_by_gpu": avail_summary,
            "city_rows": city_rows,
        }
        return quotes, gaps, extra

    async def fetch(self, run_id: str) -> FetchResult:
        """Fetch live instance types from Shadeform."""
        try:
            headers: dict[str, str] = {}
            if self.api_key:
                headers["X-API-KEY"] = self.api_key

            data, raw_text, status_code = await self._get_json(self.API_URL, headers)
            quotes, gaps, extra = self.parse_payload(data, raw_text, run_id)

            if extra["instance_types_count"] == 0:
                err = "Shadeform returned 0 instance types"
                self.metadata.last_error = err
                return FetchResult([], self.metadata, error=err, http_status=status_code)

            obs = self._now_utc()
            self.metadata.last_successful_fetch = obs
            self.metadata.last_error = None
            self.metadata.records_count = len(quotes)
            self.metadata.note = (
                f"{extra['instance_types_count']} instance types across clouds; "
                f"{len(extra['city_rows'])} available city-level slots."
            )
            logger.info(
                f"Shadeform: {extra['instance_types_count']} types, "
                f"{len(quotes)} quotes, {len(extra['city_rows'])} city slots"
            )
            return FetchResult(
                quotes=quotes,
                metadata=self.metadata,
                gaps=gaps,
                extra=extra,
                http_status=status_code,
            )
        except Exception as e:
            err = f"Shadeform fetch failed: {e}"
            logger.error(err)
            self.metadata.last_error = err
            return FetchResult(
                [],
                self.metadata,
                error=err,
                http_status=self.metadata.http_status,
            )
