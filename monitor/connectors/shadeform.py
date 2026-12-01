"""
Connector for Shadeform instance types API.

Best source for idle map: availability by cloud and city.
API: https://api.shadeform.ai/v1/instances/types
"""

import logging
from decimal import Decimal
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import Quote, BillingType, DataGap


logger = logging.getLogger(__name__)


class ShadeformConnector(BaseConnector):
    """
    Shadeform instance types API connector.
    
    Returns 300+ instance types across 18 clouds with city-level availability.
    Docs say API key but responded without one on 1 Dec 2026.
    """
    
    API_URL = "https://api.shadeform.ai/v1/instances/types"
    
    def __init__(self, api_key: str | None = None):
        super().__init__(
            source_name="Shadeform",
            source_url=self.API_URL,
            method="api",
            cadence="on-demand",
            tos_status="allowed",
            rate_limit_per_minute=30,
        )
        self.api_key = api_key
    
    async def fetch(self, run_id: str) -> FetchResult:
        """
        Fetch instance types from Shadeform.
        
        Expected response:
        {
          "instance_types": [
            {
              "cloud": "lambda",
              "instance_type": "gpu_1x_h100_sxm5",
              "gpu_type": "H100",
              "num_gpus": 1,
              "regions": [
                {
                  "name": "us-tx-1",
                  "city": "Austin",
                  "state": "TX",
                  "country": "US",
                  "available": true
                }
              ],
              "price": {"on_demand": 2.49, "spot": null}
            }
          ]
        }
        """
        try:
            headers = {}
            if self.api_key:
                headers["Authorization"] = f"Bearer {self.api_key}"
            
            data = await self._get_json(self.API_URL, headers)
            raw_hash = self._hash_payload(str(data))
            
            instance_types = data.get("instance_types", [])
            if not instance_types:
                error_msg = "Shadeform returned no instance types"
                logger.warning(error_msg)
                self.metadata.last_error = error_msg
                return FetchResult([], self.metadata, error_msg)
            
            quotes: list[Quote] = []
            gaps: list[DataGap] = []
            observed_at = self._now_utc()
            
            for inst in instance_types:
                cloud = inst.get("cloud")
                gpu_type = inst.get("gpu_type")
                num_gpus = inst.get("num_gpus", 1)
                regions = inst.get("regions", [])
                price_data = inst.get("price", {})
                
                if not cloud or not gpu_type:
                    continue
                
                # Process each region
                for region in regions:
                    available = region.get("available")
                    region_name = region.get("name")
                    city = region.get("city")
                    state = region.get("state")
                    country = region.get("country")
                    
                    # Build location string
                    location_parts = []
                    if country:
                        location_parts.append(country)
                    if city:
                        location_parts.append(city)
                    if state:
                        location_parts.append(state)
                    location = ", ".join(location_parts) if location_parts else region_name
                    
                    # On-demand price
                    on_demand = price_data.get("on_demand")
                    if on_demand and available:
                        try:
                            quote = Quote(
                                observed_at_utc=observed_at,
                                source_timestamp=None,
                                source=self.source_name,
                                source_url=self.API_URL,
                                provider=cloud,
                                gpu_model=gpu_type,
                                gpu_count=num_gpus,
                                region=location,
                                billing_type=BillingType.ON_DEMAND,
                                price_per_gpu_hour_usd=Decimal(str(on_demand)),
                                currency_original="USD",
                                in_stock=True,
                                listings_count=None,
                                ingest_run_id=run_id,
                                raw_payload_hash=raw_hash,
                            )
                            quotes.append(quote)
                        except Exception as e:
                            logger.warning(f"Failed to parse Shadeform quote: {e}")
                    
                    elif not available:
                        gaps.append(DataGap(
                            source=self.source_name,
                            provider=cloud,
                            gpu_model=gpu_type,
                            reason=f"not available in {location}",
                            observed_at=observed_at,
                        ))
            
            self.metadata.last_successful_fetch = observed_at
            self.metadata.last_error = None
            
            logger.info(
                f"Shadeform: fetched {len(quotes)} quotes, {len(gaps)} gaps"
            )
            
            return FetchResult(quotes, self.metadata)
        
        except Exception as e:
            error_msg = f"Shadeform fetch failed: {e}"
            logger.error(error_msg)
            self.metadata.last_error = error_msg
            return FetchResult([], self.metadata, error_msg)
