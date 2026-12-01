"""
Connector for Akash Console GPU prices API.

Clean idle ratio: available over total GPUs.
May be blocked by Cloudflare from some runners.
"""

import logging
from decimal import Decimal
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import Quote, BillingType, DataGap


logger = logging.getLogger(__name__)


class AkashConnector(BaseConnector):
    """
    Akash Console GPU prices API.
    
    Returns total and available GPUs by model with prices.
    Cloudflare may block: test from GitHub Actions runner.
    """
    
    API_URL = "https://console-api.akash.network/v1/gpu-prices"
    
    def __init__(self):
        super().__init__(
            source_name="Akash",
            source_url=self.API_URL,
            method="api",
            cadence="on-demand",
            tos_status="check terms",
            rate_limit_per_minute=30,
        )
    
    async def fetch(self, run_id: str) -> FetchResult:
        """
        Fetch GPU prices from Akash.
        
        Expected response:
        {
          "gpus": [
            {
              "model": "H100",
              "total": 64,
              "available": 5,
              "providers": 12,
              "price_min_usd": 2.50,
              "price_median_usd": 3.10,
              "price_weighted_usd": 3.05
            }
          ]
        }
        """
        try:
            data = await self._get_json(self.API_URL)
            raw_hash = self._hash_payload(str(data))
            
            gpus = data.get("gpus", [])
            if not gpus:
                error_msg = "Akash returned no GPU data"
                logger.warning(error_msg)
                self.metadata.last_error = error_msg
                return FetchResult([], self.metadata, error_msg)
            
            quotes: list[Quote] = []
            gaps: list[DataGap] = []
            observed_at = self._now_utc()
            
            for gpu in gpus:
                model = gpu.get("model")
                total = gpu.get("total")
                available = gpu.get("available")
                price_min = gpu.get("price_min_usd")
                
                if not model:
                    continue
                
                # Record availability even if no price
                if available and available > 0:
                    if price_min:
                        try:
                            quote = Quote(
                                observed_at_utc=observed_at,
                                source_timestamp=None,
                                source=self.source_name,
                                source_url=self.API_URL,
                                provider="Akash",
                                gpu_model=model,
                                gpu_count=1,
                                region=None,
                                billing_type=BillingType.ON_DEMAND,
                                price_per_gpu_hour_usd=Decimal(str(price_min)),
                                currency_original="USD",
                                in_stock=True,
                                listings_count=available,
                                ingest_run_id=run_id,
                                raw_payload_hash=raw_hash,
                            )
                            quotes.append(quote)
                        except Exception as e:
                            logger.warning(f"Failed to parse Akash quote: {e}")
                    else:
                        gaps.append(DataGap(
                            source=self.source_name,
                            provider="Akash",
                            gpu_model=model,
                            reason="available but no price",
                            observed_at=observed_at,
                        ))
                else:
                    # Not available
                    gaps.append(DataGap(
                        source=self.source_name,
                        provider="Akash",
                        gpu_model=model,
                        reason=f"0 of {total} available" if total else "not available",
                        observed_at=observed_at,
                    ))
            
            self.metadata.last_successful_fetch = observed_at
            self.metadata.last_error = None
            
            logger.info(
                f"Akash: fetched {len(quotes)} quotes, {len(gaps)} gaps"
            )
            
            return FetchResult(quotes, self.metadata)
        
        except Exception as e:
            error_msg = f"Akash fetch failed: {e}"
            logger.error(error_msg)
            self.metadata.last_error = error_msg
            return FetchResult([], self.metadata, error_msg)
