"""Schema rejects invented shapes and keeps nulls."""

from datetime import datetime, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from monitor.lib.schema import BillingType, DataQualityReport, IdleProxy, Quote


def quote(**overrides):
    base = dict(
        observed_at_utc=datetime(2026, 12, 1, tzinfo=timezone.utc),
        source="Shadeform",
        source_url="https://api.shadeform.ai/v1/instances/types",
        provider="massedcompute",
        gpu_model="H100",
        gpu_count=1,
        billing_type=BillingType.ON_DEMAND,
        price_per_gpu_hour_usd=Decimal("3.13"),
        in_stock=True,
        ingest_run_id="run",
        raw_payload_hash="abc",
    )
    base.update(overrides)
    return Quote(**base)


def test_quote_allows_null_price_and_stock():
    item = quote(price_per_gpu_hour_usd=None, in_stock=None, region=None)
    assert item.price_per_gpu_hour_usd is None
    assert item.region is None


def test_quote_rejects_zero_gpu_count():
    with pytest.raises(ValidationError):
        quote(gpu_count=0)


def test_proxy_bounds():
    with pytest.raises(ValidationError):
        IdleProxy(
            provider="A",
            gpu_model="H100",
            score=Decimal("140"),
            confidence=Decimal("0.2"),
            components_json="{}",
            computed_at=datetime.now(timezone.utc),
        )


def test_quality_report_ratios():
    report = DataQualityReport(
        run_id="run",
        computed_at=datetime.now(timezone.utc),
        total_quotes=10,
        unique_providers=2,
        unique_gpus=3,
        provider_gpu_pairs=4,
        null_rate_price=0.1,
        null_rate_in_stock=0.2,
        null_rate_listings=0.3,
        outlier_count=0,
        duplicate_count=0,
    )
    assert report.stale_sources == []
    assert report.proxy_utilization_correlation is None
