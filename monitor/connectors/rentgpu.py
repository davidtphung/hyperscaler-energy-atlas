"""
Connector for rentgpu.link API.

Priority 1 source: keyless JSON API, re-crawled every ~45 minutes.
"""

import logging
from decimal import Decimal
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import Quote, BillingType, DataGap


logger = logging.getLogger(__name__)


class RentGPUConnector(BaseConnector):
    """
    rentgpu.link public API connector.
    
    API: GET https://rentgpu.link/api/prices
    Returns JSON with current GPU rental prices across providers.
    """
    
    def __init__(self):
        super().__init__(
            source_name="rentgpu.link",
            source_url="https://rentgpu.link/api/prices",
            method="api",
            cadence="~45 min",
            tos_status="allowed",
            rate_limit_per_minute=30,
        )
    
    async def fetch(self, run_id: str) -> FetchResult:
        """
        Fetch prices from rentgpu.link API.
        
        Expected JSON structure (example):
        {
          "prices": [
            {
              "provider": "Lambda Labs",
              "gpu": "H100 SXM",
              "price_per_hour": 2.49,
              "currency": "USD",
              "available": true,
              "region": "us-west-1",
              "listings": 5
            },
            ...
          ],
          "updated_at": "2026-12-01T08:00:00Z"
        }
        """
        try:
            data = await self._get_json(self.source_url)
            raw_hash = self._hash_payload(str(data))
            
            prices_list = data.get("prices", [])
            if not prices_list:
                error_msg = "rentgpu.link returned no prices"
                logger.warning(error_msg)
                self.metadata.last_error = error_msg
                return FetchResult([], self.metadata, error_msg)
            
            # Parse updated_at from API if available
            source_ts = None
            if "updated_at" in data:
                from dateutil.parser import parse as parse_date
                try:
                    source_ts = parse_date(data["updated_at"])
                except Exception as e:
                    logger.warning(f"Could not parse updated_at: {e}")
            
            quotes: list[Quote] = []
            gaps: list[DataGap] = []
            observed_at = self._now_utc()
            
            for item in prices_list:
                # Extract fields (some may be missing)
                provider = item.get("provider")
                gpu = item.get("gpu")
                price = item.get("price_per_hour")
                currency = item.get("currency", "USD")
                available = item.get("available")
                region = item.get("region")
                listings = item.get("listings")
                
                if not provider or not gpu:
                    continue
                
                # Record gap if no price
                if price is None:
                    gaps.append(DataGap(
                        source=self.source_name,
                        provider=provider,
                        gpu_model=gpu,
                        reason="price field missing or null",
                        observed_at=observed_at,
                    ))
                    continue
                
                try:
                    quote = Quote(
                        observed_at_utc=observed_at,
                        source_timestamp=source_ts,
                        source=self.source_name,
                        source_url=self.source_url,
                        provider=provider,
                        gpu_model=gpu,
                        gpu_count=1,  # rentgpu.link quotes are per-GPU
                        region=region,
                        billing_type=BillingType.ON_DEMAND,  # Assumed from site
                        price_per_gpu_hour_usd=Decimal(str(price)) if currency == "USD" else None,
                        currency_original=currency,
                        in_stock=available if isinstance(available, bool) else None,
                        listings_count=listings if isinstance(listings, int) else None,
                        ingest_run_id=run_id,
                        raw_payload_hash=raw_hash,
                    )
                    quotes.append(quote)
                except Exception as e:
                    logger.warning(f"Failed to parse rentgpu quote: {e}, item={item}")
                    continue
            
            self.metadata.last_successful_fetch = observed_at
            self.metadata.last_error = None
            
            logger.info(
                f"rentgpu.link: fetched {len(quotes)} quotes, {len(gaps)} gaps"
            )
            
            return FetchResult(quotes, self.metadata)
        
        except Exception as e:
            error_msg = f"rentgpu.link fetch failed: {e}"
            logger.error(error_msg)
            self.metadata.last_error = error_msg
            return FetchResult([], self.metadata, error_msg)
