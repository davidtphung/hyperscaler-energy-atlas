"""
Connector for Spheron GPU offers API (UNOFFICIAL).

API: https://app.spheron.ai/api/gpu-offers?page=1&limit=50
Undocumented app endpoint. Must be labeled 'unofficial' in data, UI, and README.
Reports cluster region codes (e.g. 'us-southwest-1'), not city names.
"""

import logging
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import BillingType, Quote


logger = logging.getLogger(__name__)


class SpheronConnector(BaseConnector):
    """Spheron GPU offers aggregator connector (unofficial endpoint)."""

    API_URL = "https://app.spheron.ai/api/gpu-offers"

    def __init__(self):
        super().__init__(
            source_name="Spheron (unofficial)",
            source_url=self.API_URL,
            method="api",
            cadence="hourly",
            tos_status="unofficial",
            unofficial=True,
            rate_limit_per_minute=30,
        )

    def parse_page(
        self,
        data: dict[str, Any],
        raw_text: str,
        run_id: str,
        observed_at: Optional[datetime] = None,
    ) -> tuple[list[Quote], list[dict[str, Any]]]:
        """Parse one page of Spheron /api/gpu-offers ({data: [...], total, totalPages})."""
        obs = observed_at or self._now_utc()
        raw_hash = self._hash_payload(raw_text)
        groups = data.get("data") or []

        quotes: list[Quote] = []
        gpu_summaries: list[dict[str, Any]] = []

        for group in groups:
            gpu_name = str(
                group.get("displayName") or group.get("gpuType") or group.get("gpuModel") or ""
            ).strip()
            if not gpu_name or "CPU" in gpu_name.upper():
                continue

            offers = [
                o
                for o in (group.get("offers") or [])
                if int(o.get("gpuCount") or 0) >= 1
            ]
            if not offers:
                continue

            gpu_summaries.append(
                {
                    "gpu_model": gpu_name,
                    "total_available": int(group.get("totalAvailable") or 0),
                    "lowest_price_usd": group.get("lowestPrice"),
                    "providers": group.get("providers") or [],
                    "offers_count": len(offers),
                }
            )

            for offer in offers:
                provider = str(offer.get("provider") or "").strip()
                if not provider:
                    continue
                gpu_count = int(offer.get("gpuCount") or 0)
                if gpu_count < 1:
                    continue
                price_raw = offer.get("price")
                spot_raw = offer.get("spot_price")
                clusters = offer.get("clusters") or []
                region = str(clusters[0]).strip() if clusters else None
                available = bool(offer.get("available", True))
                offer_id = str(offer.get("offerId") or "")

                is_spot_offer = spot_raw is not None and (
                    "_spot" in offer_id.lower()
                    or (
                        price_raw is not None
                        and abs(float(spot_raw) - float(price_raw)) < 1e-6
                    )
                )

                if price_raw is not None and float(price_raw) > 0:
                    per_gpu = (
                        Decimal(str(price_raw)) / Decimal(str(gpu_count))
                    ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                    quotes.append(
                        Quote(
                            observed_at_utc=obs,
                            source_timestamp=None,
                            source=self.source_name,
                            source_url=self.API_URL,
                            unofficial=True,
                            provider=provider,
                            gpu_model=gpu_name,
                            gpu_count=gpu_count,
                            region=region,
                            city=None,
                            country=None,
                            billing_type=(
                                BillingType.SPOT if is_spot_offer else BillingType.ON_DEMAND
                            ),
                            price_per_gpu_hour_usd=per_gpu,
                            currency_original="USD",
                            in_stock=available,
                            listings_count=1 if available else 0,
                            ingest_run_id=run_id,
                            raw_payload_hash=raw_hash,
                        )
                    )

                # If a distinct spot_price exists alongside on-demand price, emit spot quote too
                if (
                    spot_raw is not None
                    and float(spot_raw) > 0
                    and not is_spot_offer
                ):
                    spot_per_gpu = (
                        Decimal(str(spot_raw)) / Decimal(str(gpu_count))
                    ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                    quotes.append(
                        Quote(
                            observed_at_utc=obs,
                            source_timestamp=None,
                            source=self.source_name,
                            source_url=self.API_URL,
                            unofficial=True,
                            provider=provider,
                            gpu_model=gpu_name,
                            gpu_count=gpu_count,
                            region=region,
                            city=None,
                            country=None,
                            billing_type=BillingType.SPOT,
                            price_per_gpu_hour_usd=spot_per_gpu,
                            currency_original="USD",
                            in_stock=available,
                            listings_count=1 if available else 0,
                            ingest_run_id=run_id,
                            raw_payload_hash=raw_hash,
                        )
                    )

        return quotes, gpu_summaries

    async def fetch(self, run_id: str) -> FetchResult:
        """Fetch all paginated GPU offers from Spheron unofficial endpoint."""
        try:
            obs = self._now_utc()
            all_quotes: list[Quote] = []
            all_summaries: list[dict[str, Any]] = []

            page = 1
            total_pages = 1
            last_status = 200
            while page <= total_pages and page <= 10:
                url = f"{self.API_URL}?page={page}&limit=50"
                data, raw_text, status_code = await self._get_json(url)
                last_status = status_code
                total_pages = int(data.get("totalPages") or 1)
                q_page, s_page = self.parse_page(data, raw_text, run_id, obs)
                all_quotes.extend(q_page)
                all_summaries.extend(s_page)
                page += 1

            if not all_quotes:
                err = "Spheron returned no GPU offers"
                self.metadata.last_error = err
                return FetchResult([], self.metadata, error=err, http_status=last_status)

            self.metadata.last_successful_fetch = obs
            self.metadata.last_error = None
            self.metadata.records_count = len(all_quotes)
            self.metadata.note = (
                f"Unofficial app endpoint: {len(all_quotes)} offers across "
                f"{len(all_summaries)} GPU types."
            )
            logger.info(
                f"Spheron (unofficial): {len(all_quotes)} offers across {len(all_summaries)} GPU types"
            )
            return FetchResult(
                quotes=all_quotes,
                metadata=self.metadata,
                extra={"unofficial": True, "gpu_summaries": all_summaries},
                http_status=last_status,
            )
        except Exception as e:
            err = f"Spheron fetch failed: {e}"
            logger.error(err)
            self.metadata.last_error = err
            return FetchResult(
                [], self.metadata, error=err, http_status=self.metadata.http_status
            )
