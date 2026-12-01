"""
Connector for Vast.ai API.

Public API for GPU rental marketplace.
"""

import logging
from decimal import Decimal
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import Quote, BillingType, DataGap


logger = logging.getLogger(__name__)


class VastAIConnector(BaseConnector):
    """
    Vast.ai public API connector.
    
    API: https://cloud.vast.ai/api/v0/bundles/
    Returns available GPU rental offers.
    """
    
    API_URL = "https://cloud.vast.ai/api/v0/bundles/"
    
    GPU_MODELS = [
        "H100 SXM",
        "H100 PCIe",
        "H200",
        "A100 SXM4 80GB",
        "A100 PCIe 80GB",
        "A100 SXM4 40GB",
        "B200",
        "GH200",
        "L40S",
        "RTX 4090",
    ]
    
    def __init__(self):
        super().__init__(
            source_name="Vast.ai",
            source_url="https://vast.ai",
            method="api",
            cadence="on-demand",
            tos_status="check terms",
            rate_limit_per_minute=20,
        )
    
    async def fetch(self, run_id: str) -> FetchResult:
        """
        Fetch GPU offers from Vast.ai API.
        
        Query parameters:
        - rentable=true - Only rentable offers
        - num_gpus=1 - Single GPU offers
        - type=on-demand - On-demand pricing
        - gpu_name - GPU model filter
        """
        try:
            quotes: list[Quote] = []
            gaps: list[DataGap] = []
            observed_at = self._now_utc()
            
            for gpu_model in self.GPU_MODELS:
                try:
                    # Build query
                    query = {
                        "rentable": {"eq": True},
                        "num_gpus": {"eq": 1},
                        "gpu_frac": {"eq": 1.0},
                        "type": "on-demand",
                        "gpu_name": {"eq": gpu_model},
                        "order": [["dph_total", "asc"]],
                        "limit": 10,  # Top 10 cheapest
                    }
                    
                    import json
                    query_json = json.dumps(query)
                    url = f"{self.API_URL}?q={query_json}"
                    
                    data = await self._get_json(url)
                    raw_hash = self._hash_payload(str(data))
                    
                    offers = data.get("offers", [])
                    
                    if not offers:
                        gaps.append(DataGap(
                            source=self.source_name,
                            provider="Vast.ai",
                            gpu_model=gpu_model,
                            reason="no offers returned",
                            observed_at=observed_at,
                        ))
                        continue
                    
                    # Take cheapest offer
                    offer = offers[0]
                    
                    price = offer.get("dph_total")
                    if price is None:
                        gaps.append(DataGap(
                            source=self.source_name,
                            provider="Vast.ai",
                            gpu_model=gpu_model,
                            reason="price field missing",
                            observed_at=observed_at,
                        ))
                        continue
                    
                    quote = Quote(
                        observed_at_utc=observed_at,
                        source_timestamp=None,
                        source=self.source_name,
                        source_url=self.API_URL,
                        provider="Vast.ai",
                        gpu_model=gpu_model,
                        gpu_count=1,
                        region=offer.get("geolocation"),
                        billing_type=BillingType.ON_DEMAND,
                        price_per_gpu_hour_usd=Decimal(str(price)),
                        currency_original="USD",
                        in_stock=True,  # If in offers, it's available
                        listings_count=len(offers),
                        ingest_run_id=run_id,
                        raw_payload_hash=raw_hash,
                    )
                    quotes.append(quote)
                    
                    # Small delay between requests
                    import asyncio
                    await asyncio.sleep(0.2)
                
                except Exception as e:
                    logger.warning(f"Vast.ai fetch failed for {gpu_model}: {e}")
                    gaps.append(DataGap(
                        source=self.source_name,
                        provider="Vast.ai",
                        gpu_model=gpu_model,
                        reason=f"fetch error: {e}",
                        observed_at=observed_at,
                    ))
            
            if quotes:
                self.metadata.last_successful_fetch = observed_at
                self.metadata.last_error = None
            else:
                error_msg = "Vast.ai returned no valid quotes"
                self.metadata.last_error = error_msg
            
            logger.info(f"Vast.ai: fetched {len(quotes)} quotes, {len(gaps)} gaps")
            
            return FetchResult(quotes, self.metadata)
        
        except Exception as e:
            error_msg = f"Vast.ai fetch failed: {e}"
            logger.error(error_msg)
            self.metadata.last_error = error_msg
            return FetchResult([], self.metadata, error_msg)
