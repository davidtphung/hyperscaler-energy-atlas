"""
Connector for Spheron GPU offers API (UNOFFICIAL).

Undocumented app endpoint. Label as unofficial in UI and README.
"""

import logging
from decimal import Decimal
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import Quote, BillingType


logger = logging.getLogger(__name__)


class SpheronConnector(BaseConnector):
    """
    Spheron GPU offers (undocumented).
    
    Returns available offers by provider and cluster region.
    This is an unofficial endpoint that may change.
    """
    
    API_URL = "https://app.spheron.ai/api/gpu-offers"
    
    def __init__(self):
        super().__init__(
            source_name="Spheron (unofficial)",
            source_url=self.API_URL,
            method="api",
            cadence="on-demand",
            tos_status="unofficial",
            rate_limit_per_minute=30,
        )
    
    async def fetch(self, run_id: str) -> FetchResult:
        """
        Fetch GPU offers from Spheron.
        
        Expected response:
        {
          "offers": [
            {
              "provider": "data-crunch",
              "gpu_type": "B300",
              "gpu_count": 8,
              "cluster_region": "us-southwest-1",
              "price": 120.08,
              "spot_price": 60.04
            }
          ]
        }
        """
        try:
            data = await self._get_json(self.API_URL)
            raw_hash = self._hash_payload(str(data))
            
            offers = data.get("offers", [])
            if not offers:
                error_msg = "Spheron returned no offers"
                logger.warning(error_msg)
                self.metadata.last_error = error_msg
                return FetchResult([], self.metadata, error_msg)
            
            quotes: list[Quote] = []
            observed_at = self._now_utc()
            
            for offer in offers:
                provider = offer.get("provider")
                gpu_type = offer.get("gpu_type")
                gpu_count = offer.get("gpu_count", 1)
                region = offer.get("cluster_region")
                price = offer.get("price")
                spot_price = offer.get("spot_price")
                
                if not provider or not gpu_type:
                    continue
                
                # On-demand price
                if price:
                    try:
                        price_per_gpu = Decimal(str(price)) / gpu_count
                        quote = Quote(
                            observed_at_utc=observed_at,
                            source_timestamp=None,
                            source=self.source_name,
                            source_url=self.API_URL,
                            provider=provider,
                            gpu_model=gpu_type,
                            gpu_count=gpu_count,
                            region=region,
                            billing_type=BillingType.ON_DEMAND,
                            price_per_gpu_hour_usd=price_per_gpu,
                            currency_original="USD",
                            in_stock=True,
                            listings_count=None,
                            ingest_run_id=run_id,
                            raw_payload_hash=raw_hash,
                        )
                        quotes.append(quote)
                    except Exception as e:
                        logger.warning(f"Failed to parse Spheron offer: {e}")
                
                # Spot price
                if spot_price:
                    try:
                        spot_per_gpu = Decimal(str(spot_price)) / gpu_count
                        quote = Quote(
                            observed_at_utc=observed_at,
                            source_timestamp=None,
                            source=self.source_name,
                            source_url=self.API_URL,
                            provider=provider,
                            gpu_model=gpu_type,
                            gpu_count=gpu_count,
                            region=region,
                            billing_type=BillingType.SPOT,
                            price_per_gpu_hour_usd=spot_per_gpu,
                            currency_original="USD",
                            in_stock=True,
                            listings_count=None,
                            ingest_run_id=run_id,
                            raw_payload_hash=raw_hash,
                        )
                        quotes.append(quote)
                    except Exception as e:
                        logger.warning(f"Failed to parse Spheron spot: {e}")
            
            self.metadata.last_successful_fetch = observed_at
            self.metadata.last_error = None
            
            logger.info(f"Spheron: fetched {len(quotes)} quotes")
            
            return FetchResult(quotes, self.metadata)
        
        except Exception as e:
            error_msg = f"Spheron fetch failed: {e}"
            logger.error(error_msg)
            self.metadata.last_error = error_msg
            return FetchResult([], self.metadata, error_msg)
