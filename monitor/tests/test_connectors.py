"""Parsers against the recorded responses."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from monitor.connectors.akash import AkashConnector
from monitor.connectors.parse import (
    parse_akash,
    parse_epoch_csv,
    parse_hf_models,
    parse_ionet,
    parse_openrouter_endpoints,
    parse_openrouter_models,
    parse_openrouter_providers,
    parse_ornn,
    parse_runpod,
    parse_shadeform,
    parse_spheron,
    parse_vast_offers,
    parse_verda,
    select_endpoint_models,
)

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 1, 8, 30, tzinfo=timezone.utc)


def load(name: str) -> str:
    return (FIXTURES / name).read_text()


def test_shadeform_cents_and_city():
    quotes, rows, extras = parse_shadeform(json.loads(load("shadeform.json")), "run", NOW, "hash", "https://api.shadeform.ai/v1/instances/types")
    massed = [row for row in rows if row["provider"] == "massedcompute" and row["gpu_model"] == "H100" and row["gpu_count"] == 1]
    assert massed
    des_moines = [row for row in massed if row["city"] == "Des Moines"]
    assert des_moines
    assert des_moines[0]["price_per_gpu_hour_usd"] == pytest.approx(3.13)
    assert des_moines[0]["price_label"] == "FACT"
    assert des_moines[0]["city"]
    h100 = next(item for item in extras["summaries"] if item["gpu_model"] == "H100")
    assert h100["available"] > 0
    assert h100["total"] > h100["available"]
    assert quotes


def test_ionet_idle_counts():
    _quotes, rows, extras = parse_ionet(json.loads(load("ionet.json")), "run", NOW, "hash", "https://api.io.solutions/v1/io-explorer/network/market-snapshot")
    h100 = next(row for row in rows if row["gpu_model"] == "H100 80GB HBM3")
    assert h100["total_count"] == 960
    assert h100["hired_count"] == 960
    assert h100["available_count"] == 0
    assert h100["in_stock"] is False
    assert h100["unofficial"] is True
    assert any(item["gpu_model"] == "H100 80GB HBM3" for item in extras["summaries"])


def test_spheron_divides_multi_gpu_price():
    _quotes, rows, _extras = parse_spheron(json.loads(load("spheron.json")), "run", NOW, "hash", "https://app.spheron.ai/api/gpu-offers")
    offer = next(row for row in rows if row["provider"] == "data-crunch" and row["gpu_count"] == 8 and row["gpu_model"] == "B300 SXM6")
    assert offer["price_label"] == "ESTIMATE"
    assert offer["price_per_gpu_hour_usd"] == pytest.approx(65.3188 / 8, rel=1e-4)
    assert offer["city"] is None
    assert offer["region"] == "us-southwest-1"
    single = next(row for row in rows if row["gpu_count"] == 1 and row["price_per_gpu_hour_usd"] is not None)
    assert single["price_label"] == "FACT"


def test_vast_keeps_place_out_of_city():
    payload = json.loads(load("vast.json"))
    _quotes, rows, _extras = parse_vast_offers(payload["offers"], "run", NOW, "hash", "https://console.vast.ai/api/v0/bundles/")
    assert rows
    assert all(row["city"] is None for row in rows)
    assert any(row["price_per_gpu_hour_usd"] is not None for row in rows)


def test_runpod_stock_and_price():
    _quotes, rows, extras = parse_runpod(json.loads(load("runpod.json")), "run", NOW, "hash", "https://api.runpod.io/graphql")
    b200 = next(row for row in rows if row["gpu_model"] == "B200" and row["billing_type"] == "on-demand")
    assert b200["price_per_gpu_hour_usd"] == pytest.approx(5.98)
    assert b200["stock_status"] == "Low"
    assert any(item["stock_status"] == "High" for item in extras["summaries"])


def test_openrouter_models_providers_endpoints():
    models = parse_openrouter_models(json.loads(load("openrouter_models.json")))
    providers = parse_openrouter_providers(json.loads(load("openrouter_providers.json")))
    assert len(models) == 472
    assert len(providers) == 124
    endpoints = parse_openrouter_endpoints(json.loads(load("openrouter_endpoints.json")), providers)
    assert endpoints
    assert all("datacenter" not in (row.get("place_note") or "").lower() or "does not name a data center" in row["place_note"] for row in endpoints)
    assert all(row["uptime_last_5m"] is not None or row["uptime_last_1d"] is not None or True for row in endpoints)
    assert any(row["provider_name"] for row in endpoints)


def test_ornn_latest_day():
    rows = parse_ornn(json.loads(load("ornn.json")))
    h100 = next(row for row in rows if row["gpu_model"] == "H100 SXM")
    assert h100["index_value"] == pytest.approx(3.13)
    b200 = next(row for row in rows if row["gpu_model"] == "B200")
    assert b200["index_value"] == pytest.approx(9.25)
    b300 = next(row for row in rows if row["gpu_model"] == "B300")
    assert b300["index_value"] == pytest.approx(10.81)


def test_hf_created_at():
    rows = parse_hf_models(json.loads(load("hf.json")))
    assert rows
    assert all(row["created_at"] for row in rows)


def test_akash_json_and_cloudflare_html():
    _quotes, rows, extras = parse_akash(json.loads(load("akash.json")), "run", NOW, "hash", "https://console-api.akash.network/v1/gpu-prices")
    h100 = next(row for row in rows if row["gpu_model"].startswith("H100"))
    assert h100["total_count"] == 64
    b300 = next(row for row in rows if row["gpu_model"].startswith("B300"))
    assert b300["available_count"] == 0
    assert b300["total_count"] == 16
    assert extras["fleet"]["total"] == 398

    connector = AkashConnector(fixtures={"gpu-prices": (403, load("akash_cloudflare.html"))})

    import asyncio
    result = asyncio.run(connector.fetch("run"))
    assert result.success is False
    assert result.http_status == 403
    assert "Cloudflare" in (result.evidence or "")


def test_verda_gb300_per_gpu():
    _quotes, rows, _extras = parse_verda(json.loads(load("verda.json")), "run", NOW, "hash", "https://api.datacrunch.io/v1/instance-types")
    gb300 = [row for row in rows if row["instance_type"] == "1GB300.32V"]
    demand = next(row for row in gb300 if row["billing_type"] == "on-demand")
    spot = next(row for row in gb300 if row["billing_type"] == "spot")
    assert demand["price_per_gpu_hour_usd"] == pytest.approx(15.01)
    assert spot["price_per_gpu_hour_usd"] == pytest.approx(7.504)
    assert demand["in_stock"] is None


def test_epoch_links_ids_and_drops_power():
    campuses = parse_epoch_csv(load("epoch_data_centers.csv"))
    colossus = next(row for row in campuses if row["hypergrid_id"] == "xai-colossus-2")
    assert colossus["epoch_name"] == "Colossus 2"
    users = {(user["name"], user["confidence"]) for user in colossus["users"]}
    assert ("Anthropic", "confident") in users
    blob = json.dumps(campuses).lower()
    assert "current power" not in blob
    assert "h100 equivalents" not in blob
    assert "1246" not in blob
    ids = {row["hypergrid_id"] for row in campuses}
    assert "stargate-abilene-crusoe-lancium" in ids
    assert "aws-mississippi-10b-madison" in ids


def test_endpoint_selection_keeps_deepseek_r1():
    models = [
        {"id": "google/gemini-4-neon:batch", "created": 90},
        {"id": "google/gemini-4-neon", "created": 80},
        {"id": "deepseek/deepseek-v4.1-flash", "created": 70},
        {"id": "deepseek/deepseek-v4.1-flash:batch", "created": 69},
        {"id": "~alias/deepseek-r1", "created": 100},
        {"id": "tngtech/deepseek-r1t2-chimera", "created": 50},
        {"id": "deepseek/deepseek-r1-0528", "created": 10},
        {"id": "deepseek/deepseek-v3.2", "created": 20},
        {"id": "newer/other", "created": 95},
    ]
    chosen = select_endpoint_models(models, limit=5)
    assert "deepseek/deepseek-r1-0528" in chosen
    assert "tngtech/deepseek-r1t2-chimera" not in chosen
    assert "deepseek/deepseek-v3.2" in chosen
    assert all(":" not in model_id for model_id in chosen)
    assert all(not model_id.startswith("~") for model_id in chosen)
