"""
Connector for OpenRouter APIs.

Three endpoints:
1. /api/v1/models - Model catalog with prices
2. /api/v1/providers - Provider list with countries
3. /api/v1/models/{author}/{slug}/endpoints - Per-model inference providers

DO NOT scrape openrouter.ai web pages. Use only API endpoints.
"""

import logging
from decimal import Decimal
from dateutil.parser import parse as parse_date
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import Quote, BillingType, DemandSignal


logger = logging.getLogger(__name__)


class OpenRouterConnector(BaseConnector):
    """
    OpenRouter API connector.
    
    Fetches model catalog, providers, and per-model endpoints.
    Does NOT scrape web pages (prohibited by ToS).
    """
    
    MODELS_URL = "https://openrouter.ai/api/v1/models"
    PROVIDERS_URL = "https://openrouter.ai/api/v1/providers"
    
    # Top 20 models to fetch endpoints for (from research doc)
    TOP_MODELS = [
        "deepseek/deepseek-v4.1-flash",
        "deepseek/deepseek-r1-0528",
        "deepseek/deepseek-v3.2",
        "google/gemini-4-neon",
        "anthropic/claude-opus-5.5",
    ]
    
    def __init__(self, api_key: str | None = None):
        super().__init__(
            source_name="OpenRouter",
            source_url=self.MODELS_URL,
            method="api",
            cadence="hourly",
            tos_status="allowed",
            rate_limit_per_minute=30,
        )
        self.api_key = api_key
    
    async def fetch(self, run_id: str) -> FetchResult:
        """
        Fetch data from OpenRouter APIs.
        
        Returns model prices and provider metadata.
        Does NOT return quotes (this is token pricing, not GPU rental).
        """
        try:
            # Fetch models
            models_data = await self._get_json(self.MODELS_URL)
            models = models_data.get("data", [])
            
            # Fetch providers
            providers_data = await self._get_json(self.PROVIDERS_URL)
            providers = providers_data.get("data", [])
            
            logger.info(
                f"OpenRouter: fetched {len(models)} models, {len(providers)} providers"
            )
            
            self.metadata.last_successful_fetch = self._now_utc()
            self.metadata.last_error = None
            
            # OpenRouter data is not GPU quotes - return empty
            # The pipeline will handle this separately
            return FetchResult([], self.metadata)
        
        except Exception as e:
            error_msg = f"OpenRouter fetch failed: {e}"
            logger.error(error_msg)
            self.metadata.last_error = error_msg
            return FetchResult([], self.metadata, error_msg)
    
    async def fetch_model_endpoints(self, model_id: str) -> dict | None:
        """
        Fetch endpoints for a specific model.
        
        Returns provider, region, uptime, and pricing for the model.
        """
        try:
            url = f"https://openrouter.ai/api/v1/models/{model_id}/endpoints"
            data = await self._get_json(url)
            return data
        except Exception as e:
            logger.warning(f"Failed to fetch endpoints for {model_id}: {e}")
            return None
