"""
Connector for Akash Console GPU prices API.

API: https://console-api.akash.network/v1/gpu-prices
Exposes total and available GPUs by model plus min/median/weighted USD prices.
Detects Cloudflare HTML challenge cleanly if a runner IP is blocked.
"""

import json
import logging
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import BillingType, DataGap, Quote


logger = logging.getLogger(__name__)


def _format_akash_model(item: dict[str, Any]) -> str:
    """Format Akash model + ram + interface cleanly (e.g. 'H100 80GB SXM5')."""
    model = str(item.get("model") or "").strip().upper()
    ram = str(item.get("ram") or "").strip().replace("Gi", "GB")
    iface = str(item.get("interface") or "").strip()
    parts = [p for p in [model, ram, iface] if p]
    return " ".join(parts) if parts else "UNKNOWN"


def _is_cloudflare_html(text: str) -> bool:
    head = text.lstrip()[:600].lower()
    return (
        head.startswith("<!doctype html")
        or head.startswith("<html")
        or "attention required" in head
        or "cloudflare" in head
    )


class AkashConnector(BaseConnector):
    """Akash Console GPU prices and availability connector."""

    API_URL = "https://console-api.akash.network/v1/gpu-prices"

    def __init__(self):
        super().__init__(
            source_name="Akash",
            source_url=self.API_URL,
            method="api",
            cadence="hourly",
            tos_status="allowed",
            unofficial=False,
            rate_limit_per_minute=30,
        )

    def parse_response_text(
        self,
        raw_text: str,
        run_id: str,
        observed_at: Optional[datetime] = None,
    ) -> tuple[list[Quote], list[DataGap], dict[str, Any], Optional[str]]:
        """
        Parse raw response text from Akash Console API.

        Returns (quotes, gaps, extra, error_message).
        Handles Cloudflare HTML challenge pages cleanly.
        """
        if _is_cloudflare_html(raw_text):
            return (
                [],
                [],
                {"cloudflare_blocked": True},
                "Blocked by Cloudflare HTML challenge page on this IP/runner",
            )

        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError as e:
            return [], [], {}, f"Akash returned non-JSON payload: {e}"

        return self.parse_payload(data, raw_text, run_id, observed_at)

    def parse_payload(
        self,
        data: dict[str, Any],
        raw_text: str,
        run_id: str,
        observed_at: Optional[datetime] = None,
    ) -> tuple[list[Quote], list[DataGap], dict[str, Any], Optional[str]]:
        """Parse Akash /v1/gpu-prices JSON payload."""
        obs = observed_at or self._now_utc()
        raw_hash = self._hash_payload(raw_text)

        models = data.get("models")
        if not isinstance(models, list) or not models:
            return [], [], {}, "Akash returned no models array"

        overall = data.get("availability") or {}
        quotes: list[Quote] = []
        gaps: list[DataGap] = []
        model_rows: list[dict[str, Any]] = []

        for item in models:
            gpu_name = _format_akash_model(item)
            avail_obj = item.get("availability") or {}
            total = int(avail_obj.get("total") or 0)
            available = int(avail_obj.get("available") or 0)
            hired = max(0, total - available)

            prov_obj = item.get("providerAvailability") or {}
            price_obj = item.get("price") or {}
            med = price_obj.get("med") if isinstance(price_obj, dict) else None
            pmin = price_obj.get("min") if isinstance(price_obj, dict) else None
            weighted = (
                price_obj.get("weightedAverage") if isinstance(price_obj, dict) else None
            )

            chosen_price = med if med is not None else pmin
            price_dec: Optional[Decimal] = None
            if chosen_price is not None and float(chosen_price) > 0:
                price_dec = Decimal(str(chosen_price)).quantize(
                    Decimal("0.0001"), rounding=ROUND_HALF_UP
                )

            model_rows.append(
                {
                    "gpu_model": gpu_name,
                    "vendor": item.get("vendor"),
                    "total": total,
                    "available": available,
                    "hired": hired,
                    "providers_total": prov_obj.get("total"),
                    "providers_available": prov_obj.get("available"),
                    "price_min_usd": pmin,
                    "price_median_usd": med,
                    "price_weighted_usd": weighted,
                }
            )

            quotes.append(
                Quote(
                    observed_at_utc=obs,
                    source_timestamp=None,
                    source=self.source_name,
                    source_url=self.API_URL,
                    unofficial=False,
                    provider="Akash",
                    gpu_model=gpu_name,
                    gpu_count=1,
                    region=None,
                    city=None,
                    country=None,
                    billing_type=BillingType.ON_DEMAND,
                    price_per_gpu_hour_usd=price_dec,
                    currency_original="USD",
                    in_stock=available > 0,
                    listings_count=available,
                    total_count=total,
                    available_count=available,
                    hired_count=hired,
                    ingest_run_id=run_id,
                    raw_payload_hash=raw_hash,
                )
            )

            if available == 0:
                gaps.append(
                    DataGap(
                        source=self.source_name,
                        provider="Akash",
                        gpu_model=gpu_name,
                        reason=f"0 of {total} GPUs available",
                        observed_at=obs,
                    )
                )

        extra = {
            "total_gpus": int(overall.get("total") or sum(r["total"] for r in model_rows)),
            "available_gpus": int(
                overall.get("available") or sum(r["available"] for r in model_rows)
            ),
            "models": model_rows,
        }
        return quotes, gaps, extra, None

    async def fetch(self, run_id: str) -> FetchResult:
        """Fetch live GPU availability and pricing from Akash Console API."""
        try:
            raw_text, status_code, _ = await self._get_text(self.API_URL)
            quotes, gaps, extra, err = self.parse_response_text(raw_text, run_id)
            if err:
                self.metadata.last_error = err
                return FetchResult(
                    [],
                    self.metadata,
                    error=err,
                    extra=extra,
                    http_status=status_code,
                    status="unavailable",
                )

            obs = self._now_utc()
            self.metadata.last_successful_fetch = obs
            self.metadata.last_error = None
            self.metadata.records_count = len(quotes)
            self.metadata.note = (
                f"{extra['available_gpus']} of {extra['total_gpus']} GPUs available "
                f"across {len(quotes)} GPU models."
            )
            logger.info(
                f"Akash: {extra['available_gpus']}/{extra['total_gpus']} GPUs available "
                f"({len(quotes)} models)"
            )
            return FetchResult(
                quotes=quotes,
                metadata=self.metadata,
                gaps=gaps,
                extra=extra,
                http_status=status_code,
            )
        except Exception as e:
            err = f"Akash fetch failed: {e}"
            logger.warning(err)
            self.metadata.last_error = err
            return FetchResult(
                [],
                self.metadata,
                error=err,
                http_status=self.metadata.http_status,
                status="unavailable",
            )
