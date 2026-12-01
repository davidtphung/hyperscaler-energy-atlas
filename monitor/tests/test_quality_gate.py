"""Unit tests for the data-quality gate and connector accuracy guards."""

import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import pytest

from monitor.connectors import (
    BaseConnector,
    FetchResult,
    RentGPUConnector,
    RunPodConnector,
    ShadeformConnector,
    SpheronConnector,
)
from monitor.lib.quality_gate import (
    DataQualityGateError,
    canonical_chip,
    evaluate_quality_gate,
    load_prior_source_counts,
)
from monitor.lib.schema import BillingType, IndexValue, Quote, SourceMetadata
from monitor.pipeline import Pipeline

NOW = datetime(2026, 12, 1, 9, 30, 0, tzinfo=timezone.utc)


def _make_quote(
    source: str = "Shadeform",
    provider: str = "lambdalabs",
    gpu_model: str = "H100",
    price: str = "3.50",
) -> Quote:
    return Quote(
        observed_at_utc=NOW,
        source=source,
        source_url="https://example.com/api",
        provider=provider,
        gpu_model=gpu_model,
        gpu_count=1,
        billing_type=BillingType.ON_DEMAND,
        price_per_gpu_hour_usd=Decimal(price),
        in_stock=True,
        ingest_run_id="r1",
        raw_payload_hash="h1",
    )


def _make_meta(source: str, records_count: int, status: str = "ok") -> SourceMetadata:
    return SourceMetadata(
        source=source,
        method="api",
        url="https://example.com/api",
        cadence="hourly",
        tos_status="allowed",
        status=status,
        http_status=200,
        records_count=records_count,
    )


def test_quality_gate_aborts_on_out_of_bounds_quote_price():
    # Un-divided cents ($313/GPU-hr for H100) or bogus $0.50 MI300X must fail gate
    bad_h100 = _make_quote(gpu_model="H100 SXM", price="313.00")
    meta = _make_meta("Shadeform", 1)
    with pytest.raises(DataQualityGateError) as exc:
        evaluate_quality_gate([bad_h100], [], [meta])
    assert len(exc.value.violations) == 1
    assert exc.value.violations[0]["chip_family"] == "H100"

    bad_mi300x = _make_quote(source="RunPod", provider="RunPod Community", gpu_model="MI300X", price="0.50")
    with pytest.raises(DataQualityGateError) as exc2:
        evaluate_quality_gate([bad_mi300x], [], [_make_meta("RunPod", 1)])
    assert exc2.value.violations[0]["chip_family"] == "MI300X"


def test_quality_gate_aborts_on_out_of_bounds_index():
    bad_idx = IndexValue(
        series="Ornn OCPI B300",
        value=Decimal("0.40"),
        date=NOW,
        gpu_model="B300",
        unit="USD/GPU-hour",
        source_url="https://api.ornnai.com/api/daily-index/all",
    )
    with pytest.raises(DataQualityGateError):
        evaluate_quality_gate([], [bad_idx], [_make_meta("Ornn OCPI", 1)])


def test_quality_gate_marks_source_degraded_on_gt_80_pct_drop():
    # Source previously had 100 records, now has 10 (90% drop > 80% threshold)
    q_degraded = _make_quote(source="Shadeform", gpu_model="H100", price="3.50")
    q_healthy = _make_quote(source="Akash", provider="Akash", gpu_model="H100", price="2.56")
    metas = [_make_meta("Shadeform", 10), _make_meta("Akash", 28)]

    filtered_q, filtered_idx, report = evaluate_quality_gate(
        quotes=[q_degraded, q_healthy],
        indices=[],
        sources_status=metas,
        prior_counts={"Shadeform": 100, "Akash": 29},
    )
    assert report.passed is True
    assert report.degraded_sources == ["Shadeform"]
    assert metas[0].status == "degraded"
    assert "dropped 90.0%" in (metas[0].last_error or "")
    assert metas[1].status == "ok"
    # Degraded source's truncated quotes must be excluded from published output
    assert [q.source for q in filtered_q] == ["Akash"]
    assert filtered_idx == []


@pytest.mark.asyncio
async def test_pipeline_publish_aborts_preserving_prior_latest_json(tmp_path: Path):
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    prior_file = out_dir / "latest.json"
    prior_file.write_text('{"sentinel": "keep_previous_good_snapshot"}\n', encoding="utf-8")

    class BadPriceConnector(BaseConnector):
        def __init__(self):
            super().__init__("BadSource", "https://example.com", "api", "hourly", "allowed")

        async def fetch(self, run_id: str) -> FetchResult:
            q = _make_quote(source="BadSource", gpu_model="B300", price="999.99")
            self.metadata.records_count = 1
            return FetchResult([q], self.metadata, http_status=200)

    pipeline = Pipeline(
        connectors=[BadPriceConnector()],
        db_path=str(tmp_path / "gate.db"),
        output_dir=out_dir,
    )
    with pytest.raises(DataQualityGateError):
        await pipeline.run()

    # Existing latest.json must NOT be overwritten when gate rejects publish
    assert json.loads(prior_file.read_text()) == {"sentinel": "keep_previous_good_snapshot"}


def test_runpod_excludes_disabled_cloud_placeholder_prices():
    payload = {
        "data": {
            "gpuTypes": [
                {
                    "id": "AMD Instinct MI300X OAM",
                    "displayName": "MI300X",
                    "memoryInGb": 192,
                    "secureCloud": True,
                    "communityCloud": False,
                    "securePrice": 2.39,
                    "communityPrice": 0.5,
                    "lowestPrice": {"minimumBidPrice": None, "uninterruptablePrice": None, "stockStatus": None},
                },
                {
                    "id": "NVIDIA H200 NVL",
                    "displayName": "H200 NVL",
                    "memoryInGb": 141,
                    "secureCloud": True,
                    "communityCloud": False,
                    "securePrice": 3.79,
                    "communityPrice": 0.5,
                    "lowestPrice": {"minimumBidPrice": None, "uninterruptablePrice": None, "stockStatus": None},
                },
            ]
        }
    }
    conn = RunPodConnector()
    quotes, _, _ = conn.parse_payload(payload, json.dumps(payload), "r1", NOW)
    assert len(quotes) == 2
    assert all(q.provider == "RunPod Secure" for q in quotes)
    assert all(float(q.price_per_gpu_hour_usd) > 2.0 for q in quotes)


def test_shadeform_and_spheron_exclude_cpu_only_instances():
    sf_payload = {
        "instance_types": [
            {
                "cloud": "massedcompute",
                "gpu_type": "CPU",
                "num_gpus": 0,
                "hourly_price": 12,
                "availability": [{"region": "us-1", "available": True, "display_name": "US, Austin, TX", "rental_type": "on_demand"}],
            },
            {
                "cloud": "massedcompute",
                "gpu_type": "H100",
                "num_gpus": 1,
                "hourly_price": 313,
                "availability": [{"region": "us-1", "available": True, "display_name": "US, Des Moines, IA", "rental_type": "on_demand"}],
            },
        ]
    }
    sf_quotes, _, _ = ShadeformConnector().parse_payload(sf_payload, json.dumps(sf_payload), "r1", NOW)
    assert len(sf_quotes) == 1
    assert sf_quotes[0].gpu_model == "H100"

    sp_payload = {
        "data": [
            {
                "displayName": "CPU NODE",
                "gpuType": "CPU_NODE",
                "totalAvailable": 5,
                "offers": [{"provider": "data-crunch", "gpuCount": 0, "price": 0.22, "available": True, "clusters": ["fin-1"]}],
            },
            {
                "displayName": "H100 SXM5",
                "gpuType": "H100_SXM5",
                "totalAvailable": 2,
                "offers": [{"provider": "data-crunch", "gpuCount": 1, "price": 3.51, "available": True, "clusters": ["fin-2"]}],
            },
        ]
    }
    sp_quotes, _ = SpheronConnector().parse_page(sp_payload, json.dumps(sp_payload), "r1", NOW)
    assert len(sp_quotes) == 1
    assert sp_quotes[0].gpu_model == "H100 SXM5"


def test_rentgpu_skips_direct_primaries_stale_and_duplicates():
    payload = {
        "offers": [
            {
                "platform": "runpod",
                "gpu_model": "MI300X 192GB",
                "price_hour_usd": 0.5,
                "price_type": "spot",
                "stock": "available",
                "source": "crawler",
                "fetched_at": "2026-12-01T08:00:00+08:00",
            },
            {
                "platform": "jygpu",
                "gpu_model": "RTX 4090",
                "price_hour_usd": 0.26,
                "price_type": "ondemand",
                "stock": "available",
                "source": "crawler",
                "fetched_at": "2026-12-01T08:00:00+08:00",
            },
            {
                "platform": "jygpu",
                "gpu_model": "RTX 4090",
                "price_hour_usd": 0.26,
                "price_type": "ondemand",
                "stock": "available",
                "source": "crawler",
                "fetched_at": "2026-12-01T08:00:00+08:00",
            },
            {
                "platform": "oldcloud",
                "gpu_model": "H100",
                "price_hour_usd": 2.5,
                "price_type": "ondemand",
                "stock": "available",
                "source": "crawler",
                "fetched_at": "2026-10-01T08:00:00+08:00",
            },
        ]
    }
    quotes, extra = RentGPUConnector().parse_payload(payload, json.dumps(payload), "r1", NOW)
    assert len(quotes) == 1
    assert quotes[0].provider == "jygpu"
    assert extra["offers_skipped_direct_primary"] == 1
    assert extra["offers_skipped_duplicates"] == 1
    assert extra["offers_skipped_stale_or_seed"] == 1


def test_canonical_chip_keeps_mig_slices_separate_from_full_cards():
    assert canonical_chip("PRO 6000 MIG 24GB") == "Other"
    assert canonical_chip("RTX PRO 6000 WK") == "RTX PRO 6000"
    assert canonical_chip("PRO6000SE 96GB PCIe") == "RTX PRO 6000"
    assert canonical_chip("GB300 SXM6 288GB") == "GB300"
    assert canonical_chip("B300 SXM6") == "B300"


def test_load_prior_source_counts_reads_health_json(tmp_path: Path):
    hp = tmp_path / "health.json"
    hp.write_text(
        json.dumps(
            {
                "sources": [
                    {"source": "Shadeform", "status": "ok", "records_count": 90},
                    {"source": "OpenRouter Datasets", "status": "key_not_set", "records_count": 0},
                ]
            }
        ),
        encoding="utf-8",
    )
    counts = load_prior_source_counts(hp)
    assert counts == {"Shadeform": 90}
