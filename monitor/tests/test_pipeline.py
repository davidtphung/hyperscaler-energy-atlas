"""Full pipeline smoke test on recorded fixtures. No network."""

import asyncio
import json
from pathlib import Path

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
from monitor.connectors.probes import ProbeConnector
from monitor.pipeline import Pipeline

FIXTURES = Path(__file__).parent / "fixtures"


def body(name: str) -> str:
    return (FIXTURES / name).read_text()


def fixture_connectors():
    return [
        ShadeformConnector(fixtures={"instances/types": (200, body("shadeform.json"))}),
        VastAIConnector(fixtures={"bundles/": (200, body("vast.json"))}),
        RunPodConnector(fixtures={"graphql": (200, body("runpod.json"))}),
        IONetConnector(fixtures={"market-snapshot": (200, body("ionet.json"))}),
        SpheronConnector(fixtures={"gpu-offers": (200, body("spheron.json"))}),
        AkashConnector(fixtures={"gpu-prices": (200, body("akash.json"))}),
        OpenRouterConnector(fixtures={
            "https://openrouter.ai/api/v1/models/": (200, body("openrouter_endpoints.json")),
            "https://openrouter.ai/api/v1/models": (200, body("openrouter_models.json")),
            "providers": (200, body("openrouter_providers.json")),
            "datasets/rankings-daily": (401, '{"error":{"message":"No cookie auth credentials found","code":401}}'),
        }),
        OrnnConnector(fixtures={"daily-index": (200, body("ornn.json"))}),
        HuggingFaceConnector(fixtures={
            "huggingface.co/api/models": (200, body("hf.json")),
            "VIDraft": (500, '{"error":"Server error"}'),
        }),
        VerdaConnector(fixtures={"instance-types": (200, body("verda.json"))}),
        EpochConnector(fixtures={"data_centers.csv": (200, body("epoch_data_centers.csv"))}),
        RentGPUConnector(fixtures={
            "https://rentgpu.link/api/prices": (None, ""),
            "https://rentgpu.link/": (200, "<!DOCTYPE html><html><title>rentgpu</title><body>html</body></html>"),
        }),
        FreeInferenceConnector(fixtures={
            "https://data.freeinference.org/api/dashboard": (404, ""),
            "https://data.freeinference.org/api/history?hours=24": (404, ""),
            "https://data.freeinference.org/": (200, "<!DOCTYPE html><html><title>Open Data</title></html>"),
        }),
        ProbeConnector(
            "GPUs.io",
            "https://gpus.io/",
            "not on a schedule",
            "challenge",
            "bot challenge",
            {"gpus.io": (403, "<!DOCTYPE html><html><title>Just a moment...</title></html>")},
        ),
    ]


def test_full_pipeline_smoke(tmp_path):
    pipeline = Pipeline(
        connectors=fixture_connectors(),
        output_dir=tmp_path / "out",
        db_path=str(tmp_path / "monitor.db"),
    )
    asyncio.run(pipeline.run())
    latest = json.loads((tmp_path / "out" / "latest.json").read_text())
    required = {
        "fetched_at",
        "quotes",
        "summaries",
        "proxy_scores",
        "price_series",
        "model_drops",
        "token_prices",
        "providers",
        "endpoints",
        "tiers",
        "single_provider_models",
        "price_spreads",
        "uptime",
        "indices",
        "campuses",
        "token_demand",
        "calculator",
        "backtest",
        "sources",
        "limitations",
    }
    assert required <= set(latest)
    by_source = {row["source"]: row for row in latest["sources"]}
    assert by_source["Shadeform"]["ok"] is True
    assert by_source["Vast.ai"]["ok"] is True
    assert by_source["RunPod"]["ok"] is True
    assert by_source["io.net (unofficial)"]["ok"] is True
    assert by_source["io.net (unofficial)"]["unofficial"] is True
    assert by_source["Spheron (unofficial)"]["unofficial"] is True
    assert by_source["OpenRouter"]["ok"] is True
    assert by_source["Ornn OCPI"]["ok"] is True
    assert by_source["Hugging Face"]["ok"] is True
    assert by_source["Verda"]["ok"] is True
    assert by_source["Epoch AI"]["ok"] is True
    assert by_source["Akash"]["ok"] is True
    assert by_source["FreeInference"]["ok"] is False
    assert latest["backtest"]["correlation"] is None
    assert latest["backtest"]["status"] == "not_computed"
    assert latest["token_demand"]["status"] == "key_not_set"
    assert any(row["hypergrid_id"] == "xai-colossus-2" for row in latest["campuses"])
    campus_blob = json.dumps(latest["campuses"]).lower()
    assert "current power" not in campus_blob
    assert " mw" not in campus_blob
    # Each price series names one source. There is no blended series.
    sources_in_series = {series["source"] for series in latest["price_series"]}
    assert "Ornn OCPI" in sources_in_series
    assert "Shadeform" in sources_in_series
    assert all(series["source"] for series in latest["price_series"])
    assert not any(series["source"].lower().startswith("average") for series in latest["price_series"])
    assert len({series["source"] for series in latest["price_series"]}) > 1
    assert latest["proxy_scores"]
    assert all(row["kind"] == "ESTIMATE" for row in latest["proxy_scores"])
    massed = [
        row for row in latest["quotes"]
        if row["provider"] == "massedcompute" and row["gpu_model"] == "H100" and row.get("city") == "Des Moines"
    ]
    assert massed
    assert massed[0]["price_per_gpu_hour_usd"] == 3.13
    h100 = next(row for row in latest["indices"] if row["gpu_model"] == "H100 SXM")
    assert h100["index_value"] == 3.13
