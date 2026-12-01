"""
Connector for FreeInference API.

Ground-truth utilization data for back-testing the idle proxy.
API: https://data.freeinference.org
"""

import logging
from decimal import Decimal
from dateutil.parser import parse as parse_date
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import UtilizationMetric


logger = logging.getLogger(__name__)


class FreeInferenceConnector(BaseConnector):
    """
    FreeInference public data API.
    
    Endpoints:
    - /api/dashboard - Current metrics
    - /api/history?hours=N - Historical metrics
      - N=2: 1-min resolution (last 2 hours)
      - N=24: 20-min resolution (last 24 hours)
      - N=168: hourly resolution (last 7 days)
    """
    
    BASE_URL = "https://data.freeinference.org"
    
    def __init__(self):
        super().__init__(
            source_name="FreeInference",
            source_url=self.BASE_URL,
            method="api",
            cadence="1-20 min",
            tos_status="allowed",
            rate_limit_per_minute=60,
        )
    
    async def fetch(self, run_id: str) -> FetchResult:
        """
        Fetch utilization metrics from FreeInference.
        
        We'll fetch both dashboard (current) and history (last 24h).
        
        Expected JSON structure (example):
        {
          "fleet": "FreeInference",
          "metrics": [
            {
              "metric": "gpu_utilization_pct",
              "value": 78.5,
              "timestamp": "2026-12-01T08:00:00Z"
            },
            {
              "metric": "active_inference_jobs",
              "value": 142,
              "timestamp": "2026-12-01T08:00:00Z"
            }
          ]
        }
        """
        try:
            metrics: list[UtilizationMetric] = []
            
            # Fetch dashboard (current)
            try:
                dashboard = await self._get_json(f"{self.BASE_URL}/api/dashboard")
                if "metrics" in dashboard:
                    for item in dashboard["metrics"]:
                        metric = self._parse_metric_item(item, f"{self.BASE_URL}/api/dashboard")
                        if metric:
                            metrics.append(metric)
            except Exception as e:
                logger.warning(f"FreeInference dashboard fetch failed: {e}")
            
            # Fetch history (last 24h, 20-min resolution)
            try:
                history = await self._get_json(f"{self.BASE_URL}/api/history?hours=24")
                if "metrics" in history:
                    for item in history["metrics"]:
                        metric = self._parse_metric_item(item, f"{self.BASE_URL}/api/history")
                        if metric:
                            metrics.append(metric)
            except Exception as e:
                logger.warning(f"FreeInference history fetch failed: {e}")
            
            if not metrics:
                error_msg = "FreeInference returned no metrics"
                logger.warning(error_msg)
                self.metadata.last_error = error_msg
                # Not a hard error - return empty result
                return FetchResult([], self.metadata)
            
            self.metadata.last_successful_fetch = self._now_utc()
            self.metadata.last_error = None
            
            logger.info(f"FreeInference: fetched {len(metrics)} utilization metrics")
            
            # Note: FetchResult expects quotes, but we're returning utilization
            # We'll need to handle this separately in the pipeline
            # For now, return empty quotes
            return FetchResult([], self.metadata)
        
        except Exception as e:
            error_msg = f"FreeInference fetch failed: {e}"
            logger.error(error_msg)
            self.metadata.last_error = error_msg
            return FetchResult([], self.metadata, error_msg)
    
    def _parse_metric_item(self, item: dict, source_url: str) -> UtilizationMetric | None:
        """Parse a single metric item from the API response."""
        try:
            metric_name = item.get("metric")
            value = item.get("value")
            timestamp = item.get("timestamp")
            
            if not metric_name or value is None or not timestamp:
                return None
            
            return UtilizationMetric(
                fleet="FreeInference",
                metric=metric_name,
                value=Decimal(str(value)),
                timestamp=parse_date(timestamp),
                source_url=source_url,
            )
        except Exception as e:
            logger.warning(f"Failed to parse FreeInference metric: {e}")
            return None
