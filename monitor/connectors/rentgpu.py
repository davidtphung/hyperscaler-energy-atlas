"""
Connector for rentgpu.link open dataset (CC BY 4.0).

Investigation finding (1 Dec 2026):
- GET https://rentgpu.link/api/prices timed out after 25s with 0 bytes received.
- rentgpu.link/robots.txt and /llms-full.txt publish the open CC BY 4.0 full JSON
  snapshot at https://rentgpu.link/data/prices.json (refreshed every 45 minutes,
  168 offers across 31 platforms with price_hour_usd at 1 USD = 7.2 CNY).
"""

import logging
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional
from dateutil.parser import parse as parse_date
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import BillingType, Quote


logger = logging.getLogger(__name__)


class RentGPUConnector(BaseConnector):
    """rentgpu.link CC BY 4.0 open prices snapshot connector."""

    DATA_URL = "https://rentgpu.link/data/prices.json"

    def __init__(self):
        super().__init__(
            source_name="rentgpu.link",
            source_url=self.DATA_URL,
            method="dataset",
            cadence="45 min",
            tos_status="cc-by-4.0",
            unofficial=False,
            rate_limit_per_minute=20,
        )

    def parse_payload(
        self,
        data: dict[str, Any],
        raw_text: str,
        run_id: str,
        observed_at: Optional[datetime] = None,
    ) -> tuple[list[Quote], dict[str, Any]]:
        """
        Parse rentgpu.link /data/prices.json.

        Per rentgpu.link methodology, live crawler quotes have source == 'crawler'
        and data_status not in ('stale', 'suspect').
        """
        obs = observed_at or self._now_utc()
        raw_hash = self._hash_payload(raw_text)
        offers = data.get("offers") or []

        quotes: list[Quote] = []
        skipped_stale = 0
        for item in offers:
            src_kind = str(item.get("source") or "").lower()
            data_status = str(item.get("data_status") or "").lower()
            if src_kind != "crawler" or data_status in ("stale", "suspect"):
                skipped_stale += 1
                continue

            provider = str(item.get("platform") or item.get("platform_name") or "").strip()
            gpu = str(item.get("gpu_model") or "").strip()
            usd = item.get("price_hour_usd")
            if not provider or not gpu or usd is None or float(usd) <= 0:
                continue

            price_type = str(item.get("price_type") or "ondemand").lower()
            billing = BillingType.SPOT if price_type == "spot" else BillingType.ON_DEMAND
            stock_raw = str(item.get("stock") or "").lower()
            in_stock = True if stock_raw in ("available", "scarce") else None

            src_ts: Optional[datetime] = None
            if item.get("fetched_at"):
                try:
                    dt = parse_date(str(item["fetched_at"]))
                    src_ts = (
                        dt.astimezone(timezone.utc)
                        if dt.tzinfo
                        else dt.replace(tzinfo=timezone.utc)
                    )
                except Exception:
                    src_ts = None

            region = str(item.get("region") or "").strip() or None
            quotes.append(
                Quote(
                    observed_at_utc=obs,
                    source_timestamp=src_ts,
                    source=self.source_name,
                    source_url=self.DATA_URL,
                    unofficial=False,
                    provider=provider,
                    gpu_model=gpu,
                    gpu_count=1,
                    region=region,
                    city=None,
                    country=region,
                    billing_type=billing,
                    price_per_gpu_hour_usd=Decimal(str(usd)).quantize(
                        Decimal("0.0001"), rounding=ROUND_HALF_UP
                    ),
                    currency_original="CNY",
                    in_stock=in_stock,
                    listings_count=1 if in_stock else None,
                    ingest_run_id=run_id,
                    raw_payload_hash=raw_hash,
                )
            )

        extra = {
            "license": data.get("license", "CC BY 4.0"),
            "generated_at": data.get("generated_at"),
            "offers_total": len(offers),
            "offers_live_ingested": len(quotes),
            "offers_skipped_stale_or_seed": skipped_stale,
        }
        return quotes, extra

    async def fetch(self, run_id: str) -> FetchResult:
        """Fetch live rentgpu.link /data/prices.json snapshot."""
        try:
            data, raw_text, status_code = await self._get_json(self.DATA_URL)
            quotes, extra = self.parse_payload(data, raw_text, run_id)
            if not quotes:
                err = "rentgpu.link /data/prices.json returned no live crawler offers"
                self.metadata.last_error = err
                return FetchResult([], self.metadata, error=err, http_status=status_code)

            obs = self._now_utc()
            self.metadata.last_successful_fetch = obs
            self.metadata.last_error = None
            self.metadata.records_count = len(quotes)
            self.metadata.note = (
                f"Using CC BY 4.0 /data/prices.json ({len(quotes)} live crawler offers; "
                f"{extra['offers_skipped_stale_or_seed']} stale/seed skipped). "
                "Legacy /api/prices timed out after 25s."
            )
            logger.info(
                f"rentgpu.link: fetched {len(quotes)} live offers from /data/prices.json"
            )
            return FetchResult(
                quotes=quotes,
                metadata=self.metadata,
                extra=extra,
                http_status=status_code,
            )
        except Exception as e:
            err = f"rentgpu.link fetch failed: {e}"
            logger.error(err)
            self.metadata.last_error = err
            return FetchResult(
                [], self.metadata, error=err, http_status=self.metadata.http_status
            )
