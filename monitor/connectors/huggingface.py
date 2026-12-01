"""
Connector for HuggingFace VIDraft/ai-model-market-daily dataset.

Demand signal: daily AI model market data including OpenRouter token sales.
"""

import logging
from decimal import Decimal
from dateutil.parser import parse as parse_date
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import DemandSignal


logger = logging.getLogger(__name__)


class HuggingFaceConnector(BaseConnector):
    """
    HuggingFace VIDraft/ai-model-market-daily dataset.
    
    Dataset: https://huggingface.co/datasets/VIDraft/ai-model-market-daily
    License: CC BY 4.0
    
    Contains daily snapshots of AI model usage metrics, pricing, and demand.
    """
    
    DATASET_URL = "https://huggingface.co/datasets/VIDraft/ai-model-market-daily"
    API_URL = "https://datasets-server.huggingface.co/rows"
    
    def __init__(self):
        super().__init__(
            source_name="HuggingFace VIDraft",
            source_url=self.DATASET_URL,
            method="dataset",
            cadence="daily",
            tos_status="allowed",  # CC BY 4.0
            rate_limit_per_minute=30,
        )
    
    async def fetch(self, run_id: str) -> FetchResult:
        """
        Fetch demand signals from HuggingFace dataset.
        
        Uses the HuggingFace Datasets Server API to fetch the latest rows.
        
        Expected structure (example):
        {
          "rows": [
            {
              "row": {
                "model_name": "gpt-4",
                "date": "2026-12-01",
                "token_volume": 1500000000,
                "requests_per_day": 850000,
                "avg_tokens_per_request": 1764
              }
            },
            ...
          ]
        }
        """
        try:
            # Fetch latest rows from dataset
            # API: GET https://datasets-server.huggingface.co/rows?dataset=VIDraft/ai-model-market-daily&config=default&split=train&offset=0&length=100
            params = {
                "dataset": "VIDraft/ai-model-market-daily",
                "config": "default",
                "split": "train",
                "offset": 0,
                "length": 100,  # Fetch last 100 rows
            }
            
            query_string = "&".join([f"{k}={v}" for k, v in params.items()])
            url = f"{self.API_URL}?{query_string}"
            
            data = await self._get_json(url)
            rows_data = data.get("rows", [])
            
            if not rows_data:
                error_msg = "HuggingFace dataset returned no rows"
                logger.warning(error_msg)
                self.metadata.last_error = error_msg
                return FetchResult([], self.metadata)
            
            signals: list[DemandSignal] = []
            
            for row_wrapper in rows_data:
                row = row_wrapper.get("row", {})
                
                model_name = row.get("model_name")
                date_str = row.get("date")
                
                if not model_name or not date_str:
                    continue
                
                try:
                    date = parse_date(date_str)
                except Exception as e:
                    logger.warning(f"Could not parse date {date_str}: {e}")
                    continue
                
                # Extract metrics as demand signals
                for metric_name in ["token_volume", "requests_per_day", "avg_tokens_per_request"]:
                    value = row.get(metric_name)
                    if value is not None:
                        try:
                            signal = DemandSignal(
                                model_name=model_name,
                                metric=metric_name,
                                value=Decimal(str(value)),
                                date=date,
                                source=self.source_name,
                                source_url=self.DATASET_URL,
                            )
                            signals.append(signal)
                        except Exception as e:
                            logger.warning(f"Failed to parse demand signal: {e}")
            
            self.metadata.last_successful_fetch = self._now_utc()
            self.metadata.last_error = None
            
            logger.info(f"HuggingFace: fetched {len(signals)} demand signals")
            
            # Note: FetchResult expects quotes, but we're returning demand signals
            # We'll handle this separately in the pipeline
            return FetchResult([], self.metadata)
        
        except Exception as e:
            error_msg = f"HuggingFace dataset fetch failed: {e}"
            logger.error(error_msg)
            self.metadata.last_error = error_msg
            return FetchResult([], self.metadata, error_msg)
