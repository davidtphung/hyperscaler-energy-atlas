"""
Connector for rentgpu.link open dataset (CC BY 4.0).

Investigation finding (1 Dec 2026):
- GET https://rentgpu.link/api/prices timed out after 25s with 0 bytes received.
- rentgpu.link/robots.txt and /llms-full.txt publish the open CC BY 4.0 full JSON
  snapshot at https://rentgpu.link/data/prices.json (refreshed every 45 minutes,
  168 offers across 31 platforms with price_hour_usd at 1 USD = 7.2 CNY).

Accuracy guards:
- Keeps only live crawler offers (source == 'crawler', data_status not stale/suspect,
  and fetched_at within 7 days of observation per rentgpu.link methodology).
- Skips secondary re-crawls of platforms already fetched via direct primary connectors
  (runpod, vast, verda) to prevent cross-source double-counting and upstream placeholder
  price leaks (for example rentgpu.link's RunPod MI300X $0.50 scrape).
- Deduplicates exact (platform, gpu_model, price_type) rows.
"""

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional
from dateutil.parser import parse as parse_date
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import BillingType, Quote


logger = logging.getLogger(__name__)

# Platforms already fetched directly by primary first-hand connectors
DIRECT_PRIMARY_PLATFORMS = {"runpod", "vast", "verda"}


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
        """Parse rentgpu.link /data/prices.json with freshness, dedup, and overlap guards."""
        obs = observed_at or self._now_utc()
        raw_hash = self._hash_payload(raw_text)
        offers = data.get("offers") or []

        quotes: list[Quote] = []
        seen: set[tuple[str, str, str]] = set()
        skipped_stale = 0
        skipped_primary = 0
        skipped_dup = 0
        max_age = timedelta(days=7)

        for item in offers:
            src_kind = str(item.get("source") or "").lower()
            data_status = str(item.get("data_status") or "").lower()
            if src_kind != "crawler" or data_status in ("stale", "suspect"):
                skipped_stale += 1
                continue

            platform_slug = str(item.get("platform") or "").strip().lower()
            if platform_slug in DIRECT_PRIMARY_PLATFORMS:
                skipped_primary += 1
                continue

            provider = str(item.get("platform") or item.get("platform_name") or "").strip()
            gpu = str(item.get("gpu_model") or "").strip()
            usd = item.get("price_hour_usd")
            if not provider or not gpu or usd is None or float(usd) <= 0:
                continue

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

            # Respect rentgpu.link's own 7-day freshness window
            if src_ts is not None and (obs - src_ts) > max_age:
                skipped_stale += 1
                continue

            price_type = str(item.get("price_type") or "ondemand").lower()
            billing = BillingType.SPOT if price_type == "spot" else BillingType.ON_DEMAND

            dedup_key = (provider.lower(), gpu.lower(), billing.value)
            if dedup_key in seen:
                skipped_dup += 1
                continue
            seen.add(dedup_key)

            stock_raw = str(item.get("stock") or "").lower()
            in_stock = True if stock_raw in ("available", "scarce") else None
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
            "offers_skipped_direct_primary": skipped_primary,
            "offers_skipped_duplicates": skipped_dup,
        }
        return quotes, extra

    async def fetch(self, run_id: str) -> FetchResult:
        """Fetch live rentgpu.link /data/prices.json snapshot."""
        try:
            data, raw_text, status_code = await self._get_json(self.DATA_URL)
            quotes, extra = self.parse_payload(data, raw_text, run_id)
            if not quotes:
                err = "rentgpu.link /data/prices.json returned no live non-duplicate crawler offers"
                self.metadata.last_error = err
                return FetchResult([], self.metadata, error=err, http_status=status_code)

            obs = self._now_utc()
            self.metadata.last_successful_fetch = obs
            self.metadata.last_error = None
            self.metadata.records_count = len(quotes)
            self.metadata.note = (
                f"CC BY 4.0 /data/prices.json ({len(quotes)} incremental live crawler offers; "
                f"{extra['offers_skipped_stale_or_seed']} stale/seed, "
                f"{extra['offers_skipped_direct_primary']} RunPod/Vast/Verda duplicates, "
                f"{extra['offers_skipped_duplicates']} upstream dupes skipped). "
                "Legacy /api/prices timed out after 25s."
            )
            logger.info(
                f"rentgpu.link: fetched {len(quotes)} clean live offers from /data/prices.json"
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
