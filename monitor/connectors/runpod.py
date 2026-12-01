"""
Connector for RunPod public GraphQL gpuTypes API.

API: POST https://api.runpod.io/graphql
Exposes secure cloud, community cloud, spot bid floor, and stockStatus (High/Medium/Low).
No location is reported in this query.
"""

import logging
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import BillingType, DataGap, Quote


logger = logging.getLogger(__name__)


GRAPHQL_QUERY = """
query {
  gpuTypes {
    id
    displayName
    memoryInGb
    secureCloud
    communityCloud
    securePrice
    communityPrice
    lowestPrice(input: {gpuCount: 1}) {
      minimumBidPrice
      uninterruptablePrice
      stockStatus
    }
  }
}
"""


def _positive_decimal(value: Any) -> Optional[Decimal]:
    if value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num <= 0:
        return None
    return Decimal(str(num)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


class RunPodConnector(BaseConnector):
    """RunPod public GraphQL gpuTypes connector."""

    API_URL = "https://api.runpod.io/graphql"

    def __init__(self):
        super().__init__(
            source_name="RunPod",
            source_url=self.API_URL,
            method="api",
            cadence="hourly",
            tos_status="allowed",
            unofficial=False,
            rate_limit_per_minute=30,
        )

    def parse_payload(
        self,
        data: dict[str, Any],
        raw_text: str,
        run_id: str,
        observed_at: Optional[datetime] = None,
    ) -> tuple[list[Quote], list[DataGap], dict[str, Any]]:
        """Parse RunPod GraphQL response into Quotes and stockStatus summary."""
        obs = observed_at or self._now_utc()
        raw_hash = self._hash_payload(raw_text)
        gpu_types = (data.get("data") or {}).get("gpuTypes") or []

        quotes: list[Quote] = []
        gaps: list[DataGap] = []
        stock_summary: list[dict[str, Any]] = []

        for item in gpu_types:
            display_name = (item.get("displayName") or item.get("id") or "").strip()
            if not display_name:
                continue

            lowest = item.get("lowestPrice") or {}
            stock_status = lowest.get("stockStatus")
            in_stock = (
                stock_status in ("High", "Medium", "Low")
                if isinstance(stock_status, str)
                else None
            )

            secure_cloud = bool(item.get("secureCloud"))
            community_cloud = bool(item.get("communityCloud"))

            secure_price = _positive_decimal(item.get("securePrice")) if secure_cloud else None
            community_price = (
                _positive_decimal(item.get("communityPrice")) if community_cloud else None
            )
            uninterruptable = _positive_decimal(lowest.get("uninterruptablePrice"))
            spot_bid = _positive_decimal(lowest.get("minimumBidPrice"))

            # Never emit a price for a cloud tier whose availability boolean is False
            # (RunPod GraphQL returns placeholder 0.5 values on disabled tiers).
            effective_secure = secure_price or (uninterruptable if secure_cloud else None)
            effective_community = community_price or (
                uninterruptable if (community_cloud and not secure_cloud) else None
            )

            stock_summary.append(
                {
                    "id": item.get("id"),
                    "gpu_model": display_name,
                    "memory_gb": item.get("memoryInGb"),
                    "stock_status": stock_status,
                    "secure_price_usd": (
                        float(effective_secure) if effective_secure is not None else None
                    ),
                    "community_price_usd": (
                        float(effective_community)
                        if effective_community is not None
                        else None
                    ),
                    "spot_bid_usd": float(spot_bid) if spot_bid is not None else None,
                }
            )

            emitted = False
            if effective_secure is not None:
                quotes.append(
                    Quote(
                        observed_at_utc=obs,
                        source_timestamp=None,
                        source=self.source_name,
                        source_url=self.API_URL,
                        unofficial=False,
                        provider="RunPod Secure",
                        gpu_model=display_name,
                        gpu_count=1,
                        region=None,
                        city=None,
                        country=None,
                        billing_type=BillingType.ON_DEMAND,
                        price_per_gpu_hour_usd=effective_secure,
                        currency_original="USD",
                        in_stock=in_stock,
                        stock_status=stock_status,
                        ingest_run_id=run_id,
                        raw_payload_hash=raw_hash,
                    )
                )
                emitted = True

            if effective_community is not None:
                quotes.append(
                    Quote(
                        observed_at_utc=obs,
                        source_timestamp=None,
                        source=self.source_name,
                        source_url=self.API_URL,
                        unofficial=False,
                        provider="RunPod Community",
                        gpu_model=display_name,
                        gpu_count=1,
                        region=None,
                        city=None,
                        country=None,
                        billing_type=BillingType.ON_DEMAND,
                        price_per_gpu_hour_usd=effective_community,
                        currency_original="USD",
                        in_stock=in_stock,
                        stock_status=stock_status,
                        ingest_run_id=run_id,
                        raw_payload_hash=raw_hash,
                    )
                )
                emitted = True

            if spot_bid is not None:
                quotes.append(
                    Quote(
                        observed_at_utc=obs,
                        source_timestamp=None,
                        source=self.source_name,
                        source_url=self.API_URL,
                        unofficial=False,
                        provider="RunPod Spot",
                        gpu_model=display_name,
                        gpu_count=1,
                        region=None,
                        city=None,
                        country=None,
                        billing_type=BillingType.SPOT,
                        price_per_gpu_hour_usd=spot_bid,
                        currency_original="USD",
                        in_stock=in_stock,
                        stock_status=stock_status,
                        ingest_run_id=run_id,
                        raw_payload_hash=raw_hash,
                    )
                )
                emitted = True

            if not emitted:
                gaps.append(
                    DataGap(
                        source=self.source_name,
                        provider="RunPod",
                        gpu_model=display_name,
                        reason="not priced above zero in feed",
                        observed_at=obs,
                    )
                )

        return quotes, gaps, {"gpu_types_count": len(gpu_types), "stock_by_gpu": stock_summary}

    async def fetch(self, run_id: str) -> FetchResult:
        """Fetch live GPU catalog and stock levels from RunPod GraphQL."""
        try:
            data, raw_text, status_code = await self._post_json(
                self.API_URL, {"query": GRAPHQL_QUERY}
            )
            quotes, gaps, extra = self.parse_payload(data, raw_text, run_id)
            if not quotes:
                err = "RunPod GraphQL returned no priced GPU types"
                self.metadata.last_error = err
                return FetchResult([], self.metadata, error=err, http_status=status_code)

            obs = self._now_utc()
            self.metadata.last_successful_fetch = obs
            self.metadata.last_error = None
            self.metadata.records_count = len(quotes)
            self.metadata.note = (
                f"{extra['gpu_types_count']} GPU types returned; "
                f"{len(quotes)} secure/community/spot quotes with stockStatus."
            )
            logger.info(
                f"RunPod: {extra['gpu_types_count']} types, {len(quotes)} quotes"
            )
            return FetchResult(
                quotes=quotes,
                metadata=self.metadata,
                gaps=gaps,
                extra=extra,
                http_status=status_code,
            )
        except Exception as e:
            err = f"RunPod fetch failed: {e}"
            logger.error(err)
            self.metadata.last_error = err
            return FetchResult(
                [], self.metadata, error=err, http_status=self.metadata.http_status
            )
