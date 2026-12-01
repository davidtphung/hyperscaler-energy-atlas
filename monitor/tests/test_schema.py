"""Schema validation tests for Pydantic models."""

from datetime import datetime, timezone
from decimal import Decimal
import pytest
from pydantic import ValidationError

from monitor.lib.schema import (
    BillingType,
    DataQualityReport,
    EpochCampusLink,
    IdleProxy,
    IndexValue,
    Quote,
    SourceMetadata,
    UtilizationMetric,
)

NOW = datetime(2026, 12, 1, 9, 0, 0, tzinfo=timezone.utc)


def test_quote_valid_and_dedup_key_preserves_region_and_billing():
    q1 = Quote(
        observed_at_utc=NOW,
        source="Shadeform",
        source_url="https://api.shadeform.ai/v1/instances/types",
        provider="  lambdalabs  ",
        gpu_model="H100  SXM",
        gpu_count=1,
        region="US, Austin, TX",
        city="Austin, TX",
        country="US",
        billing_type=BillingType.ON_DEMAND,
        price_per_gpu_hour_usd=Decimal("4.36"),
        in_stock=True,
        ingest_run_id="run-1",
        raw_payload_hash="abc123",
    )
    q2 = q1.model_copy(update={"region": "US, Salt Lake City, UT", "city": "Salt Lake City, UT"})
    q3 = q1.model_copy(update={"billing_type": BillingType.SPOT})

    assert q1.provider == "lambdalabs"
    assert q1.gpu_model == "H100 SXM"
    assert q1.key != q2.key
    assert q1.key != q3.key


def test_quote_rejects_negative_price_and_zero_gpu_count():
    with pytest.raises(ValidationError):
        Quote(
            observed_at_utc=NOW,
            source="Vast.ai",
            source_url="https://console.vast.ai/api/v0/bundles/",
            provider="Vast.ai",
            gpu_model="H100 SXM",
            gpu_count=0,
            ingest_run_id="run-1",
            raw_payload_hash="abc",
        )
    with pytest.raises(ValidationError):
        Quote(
            observed_at_utc=NOW,
            source="Vast.ai",
            source_url="https://console.vast.ai/api/v0/bundles/",
            provider="Vast.ai",
            gpu_model="H100 SXM",
            gpu_count=1,
            price_per_gpu_hour_usd=Decimal("-1.0"),
            ingest_run_id="run-1",
            raw_payload_hash="abc",
        )


def test_epoch_campus_link_forbids_mw_fields():
    link = EpochCampusLink(
        epoch_campus="Colossus 2",
        owner="SpaceXAI",
        owner_confidence="confident",
        users=[{"lab": "Anthropic", "confidence": "confident"}],
        hypergrid_id="xai-colossus-2",
        country="United States",
    )
    assert link.hypergrid_id == "xai-colossus-2"

    # Attempting to attach MW or power fields must fail validation
    with pytest.raises(ValidationError):
        EpochCampusLink(
            epoch_campus="Colossus 2",
            hypergrid_id="xai-colossus-2",
            mw=500,  # type: ignore[call-arg]
        )


def test_idle_proxy_enforces_bounds():
    ok = IdleProxy(
        provider="Akash",
        gpu_model="H100",
        score=Decimal("12.50"),
        confidence=Decimal("0.65"),
        components_json="{}",
        computed_at=NOW,
    )
    assert float(ok.score) == 12.5

    with pytest.raises(ValidationError):
        IdleProxy(
            provider="Akash",
            gpu_model="H100",
            score=Decimal("105"),
            confidence=Decimal("0.5"),
            components_json="{}",
            computed_at=NOW,
        )

    with pytest.raises(ValidationError):
        IdleProxy(
            provider="Akash",
            gpu_model="H100",
            score=Decimal("50"),
            confidence=Decimal("1.5"),
            components_json="{}",
            computed_at=NOW,
        )


def test_data_quality_and_source_metadata_validation():
    dq = DataQualityReport(
        run_id="r1",
        computed_at=NOW,
        total_quotes=10,
        unique_providers=3,
        unique_gpus=4,
        provider_gpu_pairs=6,
        null_rate_price=0.1,
        null_rate_in_stock=0.2,
        null_rate_listings=0.3,
        outlier_count=0,
        duplicate_count=1,
        proxy_utilization_correlation=-0.25,
    )
    assert dq.proxy_utilization_correlation == -0.25

    meta = SourceMetadata(
        source="io.net (unofficial)",
        method="api",
        url="https://api.io.solutions/v1/io-explorer/network/market-snapshot",
        cadence="hourly",
        tos_status="unofficial",
        unofficial=True,
        status="ok",
        http_status=200,
        records_count=11,
    )
    assert meta.unofficial is True


def test_index_and_utilization_models():
    idx = IndexValue(
        series="Ornn OCPI H100 SXM",
        value=Decimal("3.13"),
        date=NOW,
        gpu_model="H100 SXM",
        unit="USD/GPU-hour",
        source_url="https://api.ornnai.com/api/daily-index/all",
    )
    assert float(idx.value) == 3.13

    util = UtilizationMetric(
        fleet="FreeInference",
        node_id="h200b:0",
        gpu_model="NVIDIA H200",
        metric="gpu_utilization_pct",
        value=Decimal("42.5"),
        timestamp=NOW,
        source_url="https://freeinference.org/public-openinfra",
    )
    assert util.node_id == "h200b:0"
