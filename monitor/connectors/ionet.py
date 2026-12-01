"""
Connector for io.net explorer API (UNOFFICIAL).

Undocumented endpoint. Label as unofficial in UI and README.
"""

import logging
from decimal import Decimal
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import Quote, BillingType, DataGap


logger = logging.getLogger(__name__)


class IONetConnector(BaseConnector):
    """
    io.net market snapshot (undocumented).
    
    Returns total, hired, and idle GPUs by model.
    This is an unofficial endpoint that may change.
    """
    
    API_URL = "https://api.io.solutions/v1/io-explorer/network/market-snapshot"
    
    def __init__(self):
        super().__init__(
            source_name="io.net (unofficial)",
            source_url=self.API_URL,
            method="api",
            cadence="on-demand",
            tos_status="unofficial",
            rate_limit_per_minute=30,
        )
    
    async def fetch(self, run_id: str) -> FetchResult:
        """
        Fetch market snapshot from io.net.
        
        Expected response (example):
        {
          "gpus": [
            {
              "model": "H100",
              "total": 960,
              "hired": 960,
              "idle": 0,
              "price": 3.50
            }
          ]
        }
        """
        try:
            data = await self._get_json(self.API_URL)
            raw_hash = self._hash_payload(str(data))
            
            gpus = data.get("gpus", [])
            if not gpus:
                error_msg = "io.net returned no GPU data"
                logger.warning(error_msg)
                self.metadata.last_error = error_msg
                return FetchResult([], self.metadata, error_msg)
            
            quotes: list[Quote] = []
            gaps: list[DataGap] = []
            observed_at = self._now_utc()
            
            for gpu in gpus:
                model = gpu.get("model")
                idle = gpu.get("idle")
                price = gpu.get("price")
                
                if not model:
                    continue
                
                if idle and idle > 0 and price:
                    try:
                        quote = Quote(
                            observed_at_utc=observed_at,
                            source_timestamp=None,
                            source=self.source_name,
                            source_url=self.API_URL,
                            provider="io.net",
                            gpu_model=model,
                            gpu_count=1,
                            region=None,
                            billing_type=BillingType.ON_DEMAND,
                            price_per_gpu_hour_usd=Decimal(str(price)),
                            currency_original="USD",
                            in_stock=True,
                            listings_count=idle,
                            ingest_run_id=run_id,
                            raw_payload_hash=raw_hash,
                        )
                        quotes.append(quote)
                    except Exception as e:
                        logger.warning(f"Failed to parse io.net quote: {e}")
                else:
                    total = gpu.get("total", 0)
                    hired = gpu.get("hired", 0)
                    gaps.append(DataGap(
                        source=self.source_name,
                        provider="io.net",
                        gpu_model=model,
                        reason=f"{idle or 0} idle of {total} total ({hired} hired)",
                        observed_at=observed_at,
                    ))
            
            self.metadata.last_successful_fetch = observed_at
            self.metadata.last_error = None
            
            logger.info(
                f"io.net: fetched {len(quotes)} quotes, {len(gaps)} gaps"
            )
            
            return FetchResult(quotes, self.metadata)
        
        except Exception as e:
            error_msg = f"io.net fetch failed: {e}"
            logger.error(error_msg)
            self.metadata.last_error = error_msg
            return FetchResult([], self.metadata, error_msg)
