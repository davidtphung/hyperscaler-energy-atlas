"""
Unified schema for GPU compute market and idle capacity monitor data.

All connectors normalize to these Pydantic models.
No fabricated data allowed - nulls are acceptable when a source omits a field.
Prices and dollars never convert to MW.
"""

from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Any, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator


class BillingType(str, Enum):
    """Billing model for GPU compute."""

    ON_DEMAND = "on-demand"
    SPOT = "spot"
    RESERVED = "reserved"
    UNKNOWN = "unknown"


class Quote(BaseModel):
    """
    Raw price and availability quote from a source.

    One quote = one provider offering one GPU model in one region/billing tier,
    observed at one moment. No averaging across sources.
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="allow")

    # Deduplication
    quote_id: Optional[str] = Field(None, description="Deterministic deduplication key")

    # Temporal
    observed_at_utc: datetime = Field(description="When this quote was captured (UTC)")
    source_timestamp: Optional[datetime] = Field(
        None, description="Source timestamp if reported"
    )

    # Source
    source: str = Field(description="Data source name (e.g. 'Shadeform', 'Vast.ai')")
    source_url: str = Field(description="URL of the API endpoint or public page")
    unofficial: bool = Field(
        False, description="True for undocumented/unofficial endpoints (io.net, Spheron)"
    )

    # Offering
    provider: str = Field(description="Cloud or marketplace provider name")
    gpu_model: str = Field(description="GPU model name (e.g. 'H100 SXM', 'B300')")
    gpu_count: int = Field(ge=1, description="Number of GPUs in this offering")

    # Location (city is populated ONLY when the source explicitly names a city)
    region: Optional[str] = Field(None, description="Region, country, or cluster code")
    city: Optional[str] = Field(
        None, description="City name ONLY when explicitly provided by the source"
    )
    country: Optional[str] = Field(None, description="Country name or ISO code")

    # Pricing (never converted to MW)
    billing_type: BillingType = Field(
        BillingType.ON_DEMAND, description="Billing model"
    )
    price_per_gpu_hour_usd: Optional[Decimal] = Field(
        None, ge=0, description="Price per GPU-hour in USD"
    )
    currency_original: str = Field("USD", description="Original currency code")

    # Availability signals
    in_stock: Optional[bool] = Field(None, description="Availability flag from source")
    listings_count: Optional[int] = Field(
        None, ge=0, description="Active listings or available unit count"
    )
    total_count: Optional[int] = Field(
        None, ge=0, description="Total fleet or region count when reported"
    )
    available_count: Optional[int] = Field(
        None, ge=0, description="Available GPU or region count when reported"
    )
    hired_count: Optional[int] = Field(
        None, ge=0, description="Hired or rented GPU count when reported"
    )
    stock_status: Optional[str] = Field(
        None, description="Categorical stock level (e.g. RunPod High, Medium, Low)"
    )

    # Provenance
    ingest_run_id: str = Field(description="UUID of the pipeline run")
    raw_payload_hash: str = Field(description="SHA256 of raw response payload")

    @field_validator("gpu_model", "provider", "source")
    @classmethod
    def normalize_whitespace(cls, v: str) -> str:
        """Normalize internal whitespace in identifier strings."""
        cleaned = " ".join(v.split())
        if not cleaned:
            raise ValueError("Field cannot be empty")
        return cleaned

    @property
    def key(self) -> str:
        """Deduplication key: source + provider + gpu + region + billing + count + hour."""
        hour = self.observed_at_utc.replace(minute=0, second=0, microsecond=0).isoformat()
        reg = (self.region or "").strip()
        return (
            f"{self.source}|{self.provider}|{self.gpu_model}|"
            f"{reg}|{self.billing_type.value}|{self.gpu_count}|{hour}"
        )


class IndexValue(BaseModel):
    """
    Market index data point (Ornn OCPI transacted index).
    Kept as its own series and never averaged with posted list prices.
    """

    series: str = Field(description="Index series name (e.g. 'Ornn OCPI H100 SXM')")
    value: Decimal = Field(ge=0, description="Index value")
    date: datetime = Field(description="Index date (UTC)")
    gpu_model: Optional[str] = Field(None, description="GPU model")
    unit: str = Field(description="Unit (e.g. 'USD/GPU-hour')")
    source_url: str = Field(description="URL of the index source")


class DemandSignal(BaseModel):
    """Demand indicator (e.g. OpenRouter Datasets token volume, HF model metrics)."""

    model_name: str = Field(description="AI model identifier")
    metric: str = Field(description="Metric name (e.g. 'weekly_tokens', 'downloads')")
    value: Decimal = Field(description="Metric value")
    date: datetime = Field(description="Date (UTC)")
    source: str = Field(description="Data source")
    source_url: str = Field(description="URL of the source")


class UtilizationMetric(BaseModel):
    """
    Observed GPU utilization from FreeInference OpenInfra telemetry.
    Reference signal for honest back-testing of the idle proxy.
    """

    fleet: str = Field("FreeInference", description="Fleet identifier")
    node_id: Optional[str] = Field(None, description="Node identifier (e.g. h200b)")
    gpu_model: Optional[str] = Field(None, description="GPU model (e.g. NVIDIA H200)")
    metric: str = Field(
        description="Metric name (e.g. 'gpu_utilization_pct', 'fleet_avg_utilization_pct')"
    )
    value: Decimal = Field(description="Metric value")
    timestamp: datetime = Field(description="Timestamp (UTC)")
    source_url: str = Field(description="Telemetry API endpoint")


class IdleProxy(BaseModel):
    """
    Computed idle capacity proxy score (ESTIMATE, never FACT).

    0 = likely tight supply / high demand
    100 = likely soft market / high slack
    """

    model_config = ConfigDict(extra="allow")

    proxy_id: Optional[str] = Field(None, description="Deduplication key")
    provider: str = Field(description="Provider or market scope")
    gpu_model: str = Field(description="GPU model")
    score: Decimal = Field(ge=0, le=100, description="Proxy score 0 to 100")
    confidence: Decimal = Field(ge=0, le=1, description="Confidence 0 to 1")
    components_json: str = Field(description="JSON object of normalized components")
    computed_at: datetime = Field(description="Computation timestamp (UTC)")
    explanation: Optional[str] = Field(
        None, description="Plain-English explanation of the estimate"
    )


class EpochCampusLink(BaseModel):
    """
    Epoch AI lab-to-campus tag linked to a Hypergrid data.json row id.

    HARD RULE: Never carries Epoch MW figures.
    """

    model_config = ConfigDict(extra="forbid")

    epoch_campus: str = Field(description="Campus name from Epoch data_centers.csv")
    owner: Optional[str] = Field(None, description="Owner from Epoch")
    owner_confidence: Optional[str] = Field(None, description="Epoch owner confidence tag")
    users: list[dict[str, str]] = Field(
        default_factory=list, description="List of {lab, confidence} entries from Epoch"
    )
    hypergrid_id: str = Field(description="Verified row id in Hypergrid public/data.json")
    hypergrid_project: Optional[str] = Field(
        None, description="Project name from Hypergrid public/data.json"
    )
    country: Optional[str] = Field(None, description="Country from Epoch CSV")
    address: Optional[str] = Field(None, description="Street address from Epoch CSV")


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
    """Record of missing or unavailable data."""

    source: str
    provider: str
    gpu_model: str
    reason: str = Field(description="Why data is missing (e.g. '0 of 16 available')")
    observed_at: datetime


class DataQualityReport(BaseModel):
    """Per-run data quality metrics."""

    run_id: str
    computed_at: datetime

    # Coverage
    total_quotes: int = Field(ge=0)
    unique_providers: int = Field(ge=0)
    unique_gpus: int = Field(ge=0)
    provider_gpu_pairs: int = Field(ge=0)

    # Quality
    null_rate_price: float = Field(ge=0, le=1)
    null_rate_in_stock: float = Field(ge=0, le=1)
    null_rate_listings: float = Field(ge=0, le=1)

    # Anomalies
    outlier_count: int = Field(ge=0, description="Price outliers detected (IQR)")
    duplicate_count: int = Field(ge=0, description="Duplicate quotes collapsed")

    # Freshness and quality gate
    stale_sources: list[str] = Field(
        default_factory=list, description="Sources failing or stale (>3h)"
    )
    degraded_sources: list[str] = Field(
        default_factory=list,
        description="Sources marked degraded after >80% record count drop vs prior run",
    )
    quality_gate_passed: bool = Field(
        True, description="True when per-GPU price bounds and drop checks passed"
    )

    # Back-test correlation (FreeInference telemetry overlap)
    proxy_utilization_correlation: Optional[float] = Field(None, ge=-1, le=1)


class SourceMetadata(BaseModel):
    """Per-source metadata and live audit status for transparency."""

    source: str
    method: str = Field(description="'api' | 'scrape' | 'dataset' | 'audited'")
    url: str
    cadence: str = Field(description="Update frequency (e.g. 'hourly', 'daily', '45 min')")
    tos_status: str = Field(
        description="'allowed' | 'unofficial' | 'cc-by-4.0' | 'cc-by' | 'key required' | 'check terms' | 'disallowed'"
    )
    unofficial: bool = Field(False)
    status: str = Field(
        "pending",
        description="'ok' | 'degraded' | 'key_not_set' | 'unavailable' | 'secondary_skipped' | 'pending'",
    )
    http_status: Optional[int] = Field(None)
    records_count: int = Field(0, ge=0)
    last_successful_fetch: Optional[datetime] = None
    last_error: Optional[str] = None
    note: Optional[str] = None
    robots_txt_checked: bool = Field(False)
    robots_txt_allows: Optional[bool] = None
    extra: dict[str, Any] = Field(default_factory=dict)
