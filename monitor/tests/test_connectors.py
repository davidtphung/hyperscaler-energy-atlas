"""Per-connector unit tests on recorded fixtures (100% offline)."""

import json
from datetime import datetime, timezone
from pathlib import Path
import pytest

from monitor.connectors import (
    AkashConnector,
    EpochConnector,
    FreeInferenceConnector,
    HuggingFaceConnector,
    IONetConnector,
    OpenRouterConnector,
    OrnnConnector,
    RentGPUConnector,
    RunPodConnector,
    ShadeformConnector,
    SpheronConnector,
    VastAIConnector,
    VerdaConnector,
)
from monitor.lib.schema import BillingType

FIXTURES = Path(__file__).parent / "fixtures"
OBS = datetime(2026, 12, 1, 8, 30, 0, tzinfo=timezone.utc)
RUN_ID = "test-run-001"


def _read_json(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_shadeform_fixture_parses_cents_and_cities():
    raw = (FIXTURES / "shadeform.json").read_text(encoding="utf-8")
    data = json.loads(raw)
    conn = ShadeformConnector()
    quotes, gaps, extra = conn.parse_payload(data, raw, RUN_ID, OBS)

    assert extra["instance_types_count"] == len(data["instance_types"])
    assert len(quotes) > 0
    assert len(gaps) > 0

    # Verify cents-to-USD per-GPU conversion and city extraction
    avail_quotes = [q for q in quotes if q.in_stock]
    assert len(avail_quotes) > 0
    for q in avail_quotes:
        assert q.source == "Shadeform"
        assert q.unofficial is False
        assert q.price_per_gpu_hour_usd is not None
        assert float(q.price_per_gpu_hour_usd) < 50.0  # cents properly divided by 100

    # At least one available quote has explicit city & country
    city_quotes = [q for q in avail_quotes if q.city]
    assert len(city_quotes) > 0
    assert all(q.country for q in city_quotes)

    # Sold-out B200/B300 emitted with in_stock=False and total_count > 0
    sold_out = [q for q in quotes if q.in_stock is False]
    assert any(q.gpu_model in ("B200", "B300") for q in sold_out)


def test_vast_fixture_parses_offers_without_inventing_city():
    raw = (FIXTURES / "vast_h100.json").read_text(encoding="utf-8")
    data = json.loads(raw)
    conn = VastAIConnector()
    quotes, gaps, summary = conn.parse_offers("H100 SXM", data["offers"], raw, RUN_ID, OBS)

    assert len(quotes) == 1
    assert len(gaps) == 0
    q = quotes[0]
    assert q.source == "Vast.ai"
    assert q.gpu_model == "H100 SXM"
    assert q.city is None  # Vast hosts are anonymous; city is never invented
    assert q.in_stock is True
    assert q.listings_count == summary["offers_count"]
    assert q.price_per_gpu_hour_usd is not None and float(q.price_per_gpu_hour_usd) > 0


def test_runpod_fixture_parses_stock_status_and_prices():
    raw = (FIXTURES / "runpod.json").read_text(encoding="utf-8")
    data = json.loads(raw)
    conn = RunPodConnector()
    quotes, gaps, extra = conn.parse_payload(data, raw, RUN_ID, OBS)

    assert extra["gpu_types_count"] == len(data["data"]["gpuTypes"])
    assert len(quotes) > 0
    assert all(q.city is None for q in quotes)
    assert any(q.stock_status in ("High", "Medium", "Low") for q in quotes)
    # Zero or null prices must never become <= 0 quotes
    assert all(
        q.price_per_gpu_hour_usd is None or float(q.price_per_gpu_hour_usd) > 0
        for q in quotes
    )


def test_akash_live_json_fixture_parses_availability_and_prices():
    raw = (FIXTURES / "akash_live.json").read_text(encoding="utf-8")
    conn = AkashConnector()
    quotes, gaps, extra, err = conn.parse_response_text(raw, RUN_ID, OBS)

    assert err is None
    assert extra["total_gpus"] > 0
    assert extra["available_gpus"] >= 0
    assert len(quotes) > 10
    assert all(q.city is None for q in quotes)
    assert any(q.total_count and q.available_count is not None for q in quotes)


def test_akash_cloudflare_html_detected_cleanly():
    raw = (FIXTURES / "akash_cloudflare.html").read_text(encoding="utf-8")
    conn = AkashConnector()
    quotes, gaps, extra, err = conn.parse_response_text(raw, RUN_ID, OBS)

    assert quotes == []
    assert extra.get("cloudflare_blocked") is True
    assert err is not None and "Cloudflare" in err


def test_ionet_fixture_labeled_unofficial():
    raw = (FIXTURES / "ionet.json").read_text(encoding="utf-8")
    data = json.loads(raw)
    conn = IONetConnector()
    quotes, gaps, extra = conn.parse_payload(data, raw, RUN_ID, OBS)

    assert extra["unofficial"] is True
    assert len(quotes) > 0
    assert all(q.unofficial is True for q in quotes)
    assert all("unofficial" in q.source.lower() for q in quotes)
    assert all(q.city is None for q in quotes)
    h100 = next(q for q in quotes if "H100" in q.gpu_model)
    assert h100.total_count == 960
    assert h100.hired_count == 960
    assert h100.available_count == 0
    assert h100.in_stock is False


def test_spheron_fixture_labeled_unofficial_and_per_gpu_normalized():
    raw = (FIXTURES / "spheron.json").read_text(encoding="utf-8")
    data = json.loads(raw)
    conn = SpheronConnector()
    quotes, summaries = conn.parse_page(data, raw, RUN_ID, OBS)

    assert len(summaries) == 4
    assert len(quotes) > 10
    assert all(q.unofficial is True for q in quotes)
    assert all("unofficial" in q.source.lower() for q in quotes)
    assert all(q.city is None for q in quotes)
    # 8x B300 offer priced at $65.3188 total must normalize to ~$8.1649/GPU-hr
    b300_8x = next(
        q for q in quotes if "B300" in q.gpu_model and q.gpu_count == 8 and q.provider == "data-crunch"
    )
    assert b300_8x.billing_type == BillingType.SPOT
    assert 8.0 < float(b300_8x.price_per_gpu_hour_usd) < 8.5


def test_openrouter_models_providers_endpoints_and_analytics():
    models_raw = _read_json("openrouter_models.json")
    providers_raw = _read_json("openrouter_providers.json")
    ep_multi_raw = _read_json("openrouter_endpoints_deepseek.json")
    ep_single_raw = _read_json("openrouter_endpoints_single.json")

    conn = OpenRouterConnector(api_key=None)
    models = conn.parse_models(models_raw)
    providers = conn.parse_providers(providers_raw)
    prov_map = {p["name"].lower(): p for p in providers}
    for p in providers:
        if p.get("slug"):
            prov_map[p["slug"].lower()] = p

    eps = conn.parse_endpoints_payload(ep_multi_raw, prov_map) + conn.parse_endpoints_payload(
        ep_single_raw, prov_map
    )
    analytics = conn.build_analytics(
        models=models,
        providers=providers,
        endpoints=eps,
        tracked_model_ids=[
            ep_multi_raw["data"]["id"],
            ep_single_raw["data"]["id"],
        ],
    )

    assert analytics["models_count"] == len(models)
    assert analytics["providers_count"] == len(providers)
    assert len(analytics["model_drops"]) > 0
    assert len(analytics["provider_tiers"]) > 0
    assert len(analytics["price_spreads"]) >= 1
    assert len(analytics["uptime_board"]) == len(eps)
    assert "never names a data center" in analytics["where_models_run_note"].lower()
    assert len(analytics["single_provider_models"]) >= 1


@pytest.mark.asyncio
async def test_openrouter_datasets_key_not_set_state(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    conn = OpenRouterConnector(api_key=None)
    ds, signals = await conn._fetch_datasets()
    assert ds["status"] == "key_not_set"
    assert ds["env_var"] == "OPENROUTER_API_KEY"
    assert signals == []


def test_ornn_daily_and_h100_history_fixtures():
    daily_raw = _read_json("ornn_daily.json")
    hist_raw = _read_json("ornn_h100_history.json")
    conn = OrnnConnector()

    daily = conn.parse_daily_all(daily_raw)
    hist = conn.parse_h100_history(hist_raw)

    assert len(daily) == 7
    assert any(i.gpu_model == "H100 SXM" and float(i.value) > 0 for i in daily)
    assert any(i.gpu_model == "B300" and float(i.value) > 0 for i in daily)
    assert len(hist) == len(hist_raw["data"])
    assert all(i.unit == "USD/GPU-hour" for i in hist)


def test_huggingface_recent_and_trending_fixtures():
    recent_raw = _read_json("hf_recent.json")
    trending_raw = _read_json("hf_trending.json")
    conn = HuggingFaceConnector()

    recent = conn.parse_models_list(recent_raw)
    trending = conn.parse_models_list(trending_raw)

    assert len(recent) == len(recent_raw)
    assert len(trending) == len(trending_raw)
    assert all(m["url"].startswith("https://huggingface.co/") for m in recent)
    assert trending[0]["trending_score"] is not None


def test_epoch_csv_fixture_links_to_hypergrid_with_no_mw():
    csv_text = (FIXTURES / "epoch_dc.csv").read_text(encoding="utf-8")
    conn = EpochConnector()
    links, total = conn.parse_csv(csv_text)

    assert total >= 90
    assert len(links) >= 15
    colossus2 = next(l for l in links if l.hypergrid_id == "xai-colossus-2")
    assert any(u["lab"] == "Anthropic" and u["confidence"] == "confident" for u in colossus2.users)
    # Hard rule: EpochCampusLink must never carry any MW field
    dumped = colossus2.model_dump()
    assert not any("mw" in k.lower() or "power" in k.lower() for k in dumped.keys())


def test_verda_jsonld_fixture_parses_gb300_anchors():
    html = (FIXTURES / "verda_pricing.html").read_text(encoding="utf-8")
    conn = VerdaConnector()
    quotes, extra = conn.parse_html(html, RUN_ID, OBS)

    assert len(quotes) >= 8
    assert extra["anchors"]["gb300_on_demand_usd"] == pytest.approx(15.01, rel=1e-3)
    assert extra["anchors"]["gb300_spot_usd"] == pytest.approx(7.504, rel=1e-3)
    assert all(q.in_stock is None for q in quotes)  # pricing page, not stock feed
    assert all(q.city is None for q in quotes)


def test_rentgpu_fixture_filters_live_crawler_offers():
    raw = (FIXTURES / "rentgpu_prices.json").read_text(encoding="utf-8")
    data = json.loads(raw)
    conn = RentGPUConnector()
    quotes, extra = conn.parse_payload(data, raw, RUN_ID, OBS)

    assert extra["offers_total"] == len(data["offers"])
    assert len(quotes) > 0
    assert all(q.price_per_gpu_hour_usd is not None and float(q.price_per_gpu_hour_usd) > 0 for q in quotes)
    assert all(q.city is None for q in quotes)


def test_freeinference_fixture_parses_kpis_and_history():
    dash = _read_json("freeinference_dashboard.json")
    hist = _read_json("freeinference_history.json")
    conn = FreeInferenceConnector()
    metrics, extra = conn.parse_payloads(dash, hist)

    assert len(metrics) > 10
    fs = extra["fleet_summary"]
    assert fs["gpus_online"] is not None
    assert fs["avg_utilization_pct"] is not None
    assert len(extra["history_gpu"]) == len(hist["gpu"])
