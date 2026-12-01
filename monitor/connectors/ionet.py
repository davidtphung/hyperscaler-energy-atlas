"""
Connector for io.net explorer market snapshot API (UNOFFICIAL).

API: https://api.io.solutions/v1/io-explorer/network/market-snapshot
Undocumented explorer endpoint. Must be labeled 'unofficial' in data, UI, and README.
No location is reported.
"""

import logging
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import BillingType, DataGap, Quote


logger = logging.getLogger(__name__)


class IONetConnector(BaseConnector):
    """io.net explorer market snapshot connector (unofficial endpoint)."""

    API_URL = "https://api.io.solutions/v1/io-explorer/network/market-snapshot"

    def __init__(self):
        super().__init__(
            source_name="io.net (unofficial)",
            source_url=self.API_URL,
            method="api",
            cadence="hourly",
            tos_status="unofficial",
            unofficial=True,
            rate_limit_per_minute=30,
        )

    def parse_payload(
        self,
        data: dict[str, Any],
        raw_text: str,
        run_id: str,
        observed_at: Optional[datetime] = None,
    ) -> tuple[list[Quote], list[DataGap], dict[str, Any]]:
        """Parse io.net market-snapshot JSON ({status, data: [...]})."""
        obs = observed_at or self._now_utc()
        raw_hash = self._hash_payload(raw_text)
        rows = data.get("data") or []

        quotes: list[Quote] = []
        gaps: list[DataGap] = []
        gpu_rows: list[dict[str, Any]] = []

        for item in rows:
            if str(item.get("type") or "").upper() != "GPU":
                continue
            model = str(item.get("hardware_name") or "").strip()
            if not model:
                continue

            total = int(item.get("total") or 0)
            hired = int(item.get("hired") or 0)
            idle = int(item.get("idle") or 0)
            raw_price = item.get("price")
            price_dec: Optional[Decimal] = None
            if raw_price is not None and float(raw_price) > 0:
                price_dec = Decimal(str(raw_price)).quantize(
                    Decimal("0.0001"), rounding=ROUND_HALF_UP
                )

            gpu_rows.append(
                {
                    "gpu_model": model,
                    "brand": item.get("brand_name"),
                    "total": total,
                    "hired": hired,
                    "idle": idle,
                    "price_usd": float(price_dec) if price_dec is not None else None,
                    "baremetal_price_usd": item.get("baremetal_price"),
                    "vmaas_price_usd": item.get("vmaas_price"),
                }
            )

            quotes.append(
                Quote(
                    observed_at_utc=obs,
                    source_timestamp=None,
                    source=self.source_name,
                    source_url=self.API_URL,
                    unofficial=True,
                    provider="io.net (unofficial)",
                    gpu_model=model,
                    gpu_count=1,
                    region=None,
                    city=None,
                    country=None,
                    billing_type=BillingType.ON_DEMAND,
                    price_per_gpu_hour_usd=price_dec,
                    currency_original="USD",
                    in_stock=idle > 0,
                    listings_count=idle,
                    total_count=total,
                    available_count=idle,
                    hired_count=hired,
                    ingest_run_id=run_id,
                    raw_payload_hash=raw_hash,
                )
            )

            if idle == 0:
                gaps.append(
                    DataGap(
                        source=self.source_name,
                        provider="io.net (unofficial)",
                        gpu_model=model,
                        reason=f"0 idle of {total} total ({hired} hired)",
                        observed_at=obs,
                    )
                )

        total_all = sum(r["total"] for r in gpu_rows)
        idle_all = sum(r["idle"] for r in gpu_rows)
        extra = {
            "unofficial": True,
            "total_gpus": total_all,
            "idle_gpus": idle_all,
            "hired_gpus": sum(r["hired"] for r in gpu_rows),
            "models": gpu_rows,
        }
        return quotes, gaps, extra

    async def fetch(self, run_id: str) -> FetchResult:
        """Fetch live market snapshot from io.net unofficial explorer API."""
        try:
            data, raw_text, status_code = await self._get_json(self.API_URL)
            quotes, gaps, extra = self.parse_payload(data, raw_text, run_id)
            if not quotes:
                err = "io.net returned no GPU rows"
                self.metadata.last_error = err
                return FetchResult([], self.metadata, error=err, http_status=status_code)

            obs = self._now_utc()
            self.metadata.last_successful_fetch = obs
            self.metadata.last_error = None
            self.metadata.records_count = len(quotes)
            self.metadata.note = (
                f"Unofficial explorer API: {extra['idle_gpus']} idle of "
                f"{extra['total_gpus']} total GPUs across {len(quotes)} models."
            )
            logger.info(
                f"io.net (unofficial): {len(quotes)} GPU models, "
                f"{extra['idle_gpus']}/{extra['total_gpus']} idle"
            )
            return FetchResult(
                quotes=quotes,
                metadata=self.metadata,
                gaps=gaps,
                extra=extra,
                http_status=status_code,
            )
        except Exception as e:
            err = f"io.net fetch failed: {e}"
            logger.error(err)
            self.metadata.last_error = err
            return FetchResult(
                [], self.metadata, error=err, http_status=self.metadata.http_status
            )
