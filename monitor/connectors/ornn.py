"""
Connector for Ornn Compute Price Index (OCPI).

Daily transaction-based index. Free tier gives 3 months of history.
"""

import logging
from decimal import Decimal
from dateutil.parser import parse as parse_date
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import IndexValue


logger = logging.getLogger(__name__)


class OrnnConnector(BaseConnector):
    """
    Ornn Compute Price Index connector.
    
    Daily transacted GPU rental prices.
    Free tier: 3 months history. Rate limited per IP.
    """
    
    API_URL = "https://api.ornnai.com/api/daily-index/all"
    
    def __init__(self):
        super().__init__(
            source_name="Ornn OCPI",
            source_url=self.API_URL,
            method="api",
            cadence="daily",
            tos_status="allowed",
            rate_limit_per_minute=10,
        )
    
    async def fetch(self, run_id: str) -> FetchResult:
        """
        Fetch daily index from Ornn.
        
        Expected response:
        {
          "indices": [
            {
              "date": "2026-11-30",
              "gpu": "H100 SXM",
              "price": 3.13
            }
          ]
        }
        """
        try:
            data = await self._get_json(self.API_URL)
            
            indices_list = data.get("indices", [])
            if not indices_list:
                error_msg = "Ornn returned no indices"
                logger.warning(error_msg)
                self.metadata.last_error = error_msg
                return FetchResult([], self.metadata)
            
            self.metadata.last_successful_fetch = self._now_utc()
            self.metadata.last_error = None
            
            logger.info(f"Ornn: fetched {len(indices_list)} index values")
            
            # Note: Returns index values, not quotes
            return FetchResult([], self.metadata)
        
        except Exception as e:
            error_msg = f"Ornn fetch failed: {e}"
            logger.error(error_msg)
            self.metadata.last_error = error_msg
            return FetchResult([], self.metadata, error_msg)
