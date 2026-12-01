"""
Unified schema for GPU compute market data.

All connectors must normalize to these Pydantic models.
No invented data allowed - nulls are acceptable.
"""

from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field, field_validator, ConfigDict


class BillingType(str, Enum):
    """Billing model for GPU compute."""
    ON_DEMAND = "on-demand"
    SPOT = "spot"
    RESERVED = "reserved"
    UNKNOWN = "unknown"


class Quote(BaseModel):
    """
    Raw price quote from a source.
    
    One quote = one provider offering one GPU model at one price point,
    observed at one moment. No aggregation.
    """
    model_config = ConfigDict(str_strip_whitespace=True, extra='allow')
    
    # Deduplication
    quote_id: Optional[str] = Field(None, description="Deduplication key (generated)")
    
    # Temporal
    observed_at_utc: datetime = Field(description="When this quote was captured (UTC)")
    source_timestamp: Optional[datetime] = Field(None, description="Source's own timestamp if available")
    
    # Source
    source: str = Field(description="Data source name (e.g. 'rentgpu.link', 'Vast.ai')")
    source_url: str = Field(description="URL of the source page or API endpoint")
    
    # Offering
    provider: str = Field(description="Provider name (e.g. 'AWS', 'Lambda Labs', 'Vast.ai')")
    gpu_model: str = Field(description="GPU model (e.g. 'H100 SXM', 'A100 80GB')")
    gpu_count: int = Field(ge=1, description="Number of GPUs in this configuration")
    
    # Location
    region: Optional[str] = Field(None, description="Region or datacenter location")
    
    # Pricing
    billing_type: BillingType = Field(BillingType.ON_DEMAND, description="Billing model")
    price_per_gpu_hour_usd: Optional[Decimal] = Field(None, description="Price per GPU per hour in USD")
    currency_original: str = Field("USD", description="Original currency code")
    
    # Availability signals
    in_stock: Optional[bool] = Field(None, description="Availability flag from source")
    listings_count: Optional[int] = Field(None, ge=0, description="Number of active listings")
    
    # Provenance
    ingest_run_id: str = Field(description="UUID of the pipeline run that ingested this")
    raw_payload_hash: str = Field(description="SHA256 of the raw API response or page HTML")
    
    @field_validator("gpu_model", "provider", "source")
    @classmethod
    def normalize_whitespace(cls, v: str) -> str:
        """Normalize whitespace in string fields."""
        return " ".join(v.split())
    
    @property
    def key(self) -> str:
        """Deduplication key: source + provider + gpu + hour."""
        hour = self.observed_at_utc.replace(minute=0, second=0, microsecond=0).isoformat()
        return f"{self.source}|{self.provider}|{self.gpu_model}|{hour}"


class IndexValue(BaseModel):
    """
    Market index data point (Silicon Data, AIMultiple, Ornn).
    Trend context, not per-provider quotes.
    """
    series: str = Field(description="Index name (e.g. 'Silicon Data Silicon Index')")
    value: Decimal = Field(description="Index value or price")
    date: datetime = Field(description="Index date (UTC)")
    gpu_model: Optional[str] = Field(None, description="GPU model if index is per-model")
    unit: str = Field(description="Unit (e.g. 'USD/hour', 'index points')")
    source_url: str = Field(description="URL of the index source")


class DemandSignal(BaseModel):
    """
    Demand indicator (e.g. OpenRouter token sales, model popularity).
    """
    model_name: str = Field(description="AI model name (e.g. 'gpt-4', 'llama-3')")
    metric: str = Field(description="Metric name (e.g. 'token_volume', 'requests_per_day')")
    value: Decimal = Field(description="Metric value")
    date: datetime = Field(description="Date (UTC)")
    source: str = Field(description="Data source")
    source_url: str = Field(description="URL of the source")


class UtilizationMetric(BaseModel):
    """
    Ground-truth utilization from FreeInference.
    Reference for back-testing the idle proxy.
    """
    fleet: str = Field("FreeInference", description="Fleet identifier")
    metric: str = Field(description="Metric name (e.g. 'gpu_utilization_pct', 'active_inference_jobs')")
    value: Decimal = Field(description="Metric value")
    timestamp: datetime = Field(description="Timestamp (UTC)")
    source_url: str = Field(description="API endpoint")


class IdleProxy(BaseModel):
    """
    Computed idle capacity proxy score.
    
    NOT A FACT. This is an estimate derived from public signals.
    0 = likely high demand / low slack
    100 = likely low demand / high slack
    """
    model_config = ConfigDict(extra='allow')
    
    proxy_id: Optional[str] = Field(None, description="Deduplication key (generated)")
    provider: str = Field(description="Provider name")
    gpu_model: str = Field(description="GPU model")
    score: Decimal = Field(ge=0, le=100, description="Proxy score 0-100")
    confidence: Decimal = Field(ge=0, le=1, description="Confidence 0-1")
    components_json: str = Field(description="JSON object of weighted components")
    computed_at: datetime = Field(description="When this was computed (UTC)")
    
    # Explanation
    explanation: Optional[str] = Field(None, description="Human-readable explanation of the score")


class PipelineRun(BaseModel):
    """Metadata for one pipeline execution."""
    run_id: str = Field(description="UUID of this run")
    started_at: datetime = Field(description="Run start time (UTC)")
    completed_at: Optional[datetime] = Field(None, description="Run completion time (UTC)")
    status: str = Field(description="success | partial | failed")
    duration_seconds: Optional[float] = Field(None, ge=0)
    error_message: Optional[str] = Field(None)
    quotes_fetched: int = Field(ge=0)
    quotes_stored: int = Field(ge=0)


class DataGap(BaseModel):
    """Record of missing data."""
    source: str
    provider: str
    gpu_model: str
    reason: str = Field(description="Why data is missing (e.g. 'not listed', 'API error')")
    observed_at: datetime


class DataQualityReport(BaseModel):
    """Per-run data quality metrics."""
    run_id: str
    computed_at: datetime
    
    # Coverage
    total_quotes: int
    unique_providers: int
    unique_gpus: int
    provider_gpu_pairs: int
    
    # Quality
    null_rate_price: float = Field(ge=0, le=1)
    null_rate_in_stock: float = Field(ge=0, le=1)
    null_rate_listings: float = Field(ge=0, le=1)
    
    # Anomalies
    outlier_count: int = Field(ge=0, description="Price outliers detected")
    duplicate_count: int = Field(ge=0, description="Duplicate quotes (same key)")
    
    # Freshness
    stale_sources: list[str] = Field(default_factory=list, description="Sources with no update in >3h")
    
    # Back-test correlation (optional, requires FreeInference history)
    proxy_utilization_correlation: Optional[float] = Field(None, ge=-1, le=1)


class SourceMetadata(BaseModel):
    """Per-source metadata for transparency."""
    source: str
    method: str = Field(description="'api' | 'scrape' | 'dataset'")
    url: str
    cadence: str = Field(description="Update frequency (e.g. '45 min', 'hourly', 'daily')")
    tos_status: str = Field(description="'allowed' | 'check terms' | 'disallowed'")
    last_successful_fetch: Optional[datetime] = None
    last_error: Optional[str] = None
    robots_txt_checked: bool = Field(False)
    robots_txt_allows: Optional[bool] = None
