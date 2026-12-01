"""Full-run end-to-end smoke test of Pipeline against recorded fixtures (offline)."""

import json
from datetime import datetime, timezone
from pathlib import Path
import duckdb
import pytest

from monitor.connectors import (
    AkashConnector,
    BaseConnector,
    EpochConnector,
    FetchResult,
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
from monitor.pipeline import Pipeline

FIXTURES = Path(__file__).parent / "fixtures"
OBS = datetime(2026, 12, 1, 9, 0, 0, tzinfo=timezone.utc)


def _fixture_connectors(repo_root: Path) -> list[BaseConnector]:
    """Build fixture-backed connector subclasses that never hit the network."""

    class FixtureShadeform(ShadeformConnector):
        async def fetch(self, run_id: str) -> FetchResult:
            raw = (FIXTURES / "shadeform.json").read_text(encoding="utf-8")
            quotes, gaps, extra = self.parse_payload(json.loads(raw), raw, run_id, OBS)
            self.metadata.last_successful_fetch = OBS
            self.metadata.records_count = len(quotes)
            return FetchResult(quotes, self.metadata, gaps=gaps, extra=extra, http_status=200)

    class FixtureVast(VastAIConnector):
        async def fetch(self, run_id: str) -> FetchResult:
            raw = (FIXTURES / "vast_h100.json").read_text(encoding="utf-8")
            data = json.loads(raw)
            quotes, gaps, summary = self.parse_offers("H100 SXM", data["offers"], raw, run_id, OBS)
            self.metadata.last_successful_fetch = OBS
            self.metadata.records_count = len(quotes)
            return FetchResult(
                quotes,
                self.metadata,
                gaps=gaps,
                extra={"by_gpu": [summary], "country_gpus": summary["country_gpus"]},
                http_status=200,
            )

    class FixtureRunPod(RunPodConnector):
        async def fetch(self, run_id: str) -> FetchResult:
            raw = (FIXTURES / "runpod.json").read_text(encoding="utf-8")
            quotes, gaps, extra = self.parse_payload(json.loads(raw), raw, run_id, OBS)
            self.metadata.last_successful_fetch = OBS
            self.metadata.records_count = len(quotes)
            return FetchResult(quotes, self.metadata, gaps=gaps, extra=extra, http_status=200)

    class FixtureAkash(AkashConnector):
        async def fetch(self, run_id: str) -> FetchResult:
            raw = (FIXTURES / "akash_live.json").read_text(encoding="utf-8")
            quotes, gaps, extra, err = self.parse_response_text(raw, run_id, OBS)
            self.metadata.last_successful_fetch = OBS
            self.metadata.records_count = len(quotes)
            return FetchResult(quotes, self.metadata, error=err, gaps=gaps, extra=extra, http_status=200)

    class FixtureIONet(IONetConnector):
        async def fetch(self, run_id: str) -> FetchResult:
            raw = (FIXTURES / "ionet.json").read_text(encoding="utf-8")
            quotes, gaps, extra = self.parse_payload(json.loads(raw), raw, run_id, OBS)
            self.metadata.last_successful_fetch = OBS
            self.metadata.records_count = len(quotes)
            return FetchResult(quotes, self.metadata, gaps=gaps, extra=extra, http_status=200)

    class FixtureSpheron(SpheronConnector):
        async def fetch(self, run_id: str) -> FetchResult:
            raw = (FIXTURES / "spheron.json").read_text(encoding="utf-8")
            quotes, summaries = self.parse_page(json.loads(raw), raw, run_id, OBS)
            self.metadata.last_successful_fetch = OBS
            self.metadata.records_count = len(quotes)
            return FetchResult(
                quotes,
                self.metadata,
                extra={"unofficial": True, "gpu_summaries": summaries},
                http_status=200,
            )

    class FixtureOpenRouter(OpenRouterConnector):
        async def fetch(self, run_id: str) -> FetchResult:
            models = self.parse_models(json.loads((FIXTURES / "openrouter_models.json").read_text()))
            providers = self.parse_providers(
                json.loads((FIXTURES / "openrouter_providers.json").read_text())
            )
            pmap = {p["name"].lower(): p for p in providers}
            ep1 = json.loads((FIXTURES / "openrouter_endpoints_deepseek.json").read_text())
            ep2 = json.loads((FIXTURES / "openrouter_endpoints_single.json").read_text())
            eps = self.parse_endpoints_payload(ep1, pmap) + self.parse_endpoints_payload(ep2, pmap)
            analytics = self.build_analytics(
                models, providers, eps, [ep1["data"]["id"], ep2["data"]["id"]]
            )
            ds, signals = await self._fetch_datasets()
            analytics["datasets"] = ds
            self.metadata.last_successful_fetch = OBS
            self.metadata.records_count = len(models) + len(providers) + len(eps)
            return FetchResult([], self.metadata, demand_signals=signals, extra=analytics, http_status=200)

    class FixtureOrnn(OrnnConnector):
        async def fetch(self, run_id: str) -> FetchResult:
            daily = self.parse_daily_all(json.loads((FIXTURES / "ornn_daily.json").read_text()))
            hist = self.parse_h100_history(
                json.loads((FIXTURES / "ornn_h100_history.json").read_text())
            )
            self.metadata.last_successful_fetch = OBS
            self.metadata.records_count = len(daily) + len(hist)
            return FetchResult(
                [],
                self.metadata,
                indices=hist + daily,
                extra={
                    "daily_latest": [
                        {
                            "gpu_model": i.gpu_model,
                            "series": i.series,
                            "value_usd": float(i.value),
                            "date_utc": i.date.isoformat(),
                            "unit": i.unit,
                        }
                        for i in daily
                    ],
                    "h100_history": [
                        {"date_utc": i.date.isoformat(), "value_usd": float(i.value)}
                        for i in hist
                    ],
                },
                http_status=200,
            )

    class FixtureHF(HuggingFaceConnector):
        async def fetch(self, run_id: str) -> FetchResult:
            recent = self.parse_models_list(json.loads((FIXTURES / "hf_recent.json").read_text()))
            trending = self.parse_models_list(
                json.loads((FIXTURES / "hf_trending.json").read_text())
            )
            self.metadata.last_successful_fetch = OBS
            self.metadata.records_count = len(recent) + len(trending)
            return FetchResult(
                [],
                self.metadata,
                extra={"recent_drops": recent, "trending_models": trending, "vidraft_summary": None},
                http_status=200,
            )

    class FixtureEpoch(EpochConnector):
        async def fetch(self, run_id: str) -> FetchResult:
            links, total = self.parse_csv((FIXTURES / "epoch_dc.csv").read_text(encoding="utf-8"))
            self.metadata.last_successful_fetch = OBS
            self.metadata.records_count = len(links)
            return FetchResult(
                [],
                self.metadata,
                extra={
                    "total_epoch_rows": total,
                    "campus_links": [l.model_dump() for l in links],
                    "note": "Epoch AI CC-BY tags linked to Hypergrid row IDs. No MW.",
                },
                http_status=200,
            )

    class FixtureVerda(VerdaConnector):
        async def fetch(self, run_id: str) -> FetchResult:
            quotes, extra = self.parse_html(
                (FIXTURES / "verda_pricing.html").read_text(encoding="utf-8"), run_id, OBS
            )
            self.metadata.last_successful_fetch = OBS
            self.metadata.records_count = len(quotes)
            return FetchResult(quotes, self.metadata, extra=extra, http_status=200)

    class FixtureRentGPU(RentGPUConnector):
        async def fetch(self, run_id: str) -> FetchResult:
            raw = (FIXTURES / "rentgpu_prices.json").read_text(encoding="utf-8")
            quotes, extra = self.parse_payload(json.loads(raw), raw, run_id, OBS)
            self.metadata.last_successful_fetch = OBS
            self.metadata.records_count = len(quotes)
            return FetchResult(quotes, self.metadata, extra=extra, http_status=200)

    class FixtureFreeInference(FreeInferenceConnector):
        async def fetch(self, run_id: str) -> FetchResult:
            dash = json.loads((FIXTURES / "freeinference_dashboard.json").read_text())
            hist = json.loads((FIXTURES / "freeinference_history.json").read_text())
            metrics, extra = self.parse_payloads(dash, hist)
            self.metadata.last_successful_fetch = OBS
            self.metadata.records_count = len(metrics)
            return FetchResult([], self.metadata, utilization=metrics, extra=extra, http_status=200)

    return [
        FixtureShadeform(),
        FixtureVast(),
        FixtureRunPod(),
        FixtureAkash(),
        FixtureIONet(),
        FixtureSpheron(),
        FixtureOpenRouter(api_key=None),
        FixtureOrnn(),
        FixtureHF(),
        FixtureEpoch(hypergrid_data_path=repo_root / "public" / "data.json"),
        FixtureVerda(),
        FixtureRentGPU(),
        FixtureFreeInference(),
    ]


@pytest.mark.asyncio
async def test_full_pipeline_smoke_on_fixtures(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    repo_root = Path(__file__).resolve().parent.parent.parent
    out_dir = tmp_path / "published"
    db_file = tmp_path / "test_monitor.db"

    pipeline = Pipeline(
        connectors=_fixture_connectors(repo_root),
        db_path=str(db_file),
        output_dir=out_dir,
        repo_root=repo_root,
    )
    latest = await pipeline.run()

    # Verify all static outputs and Parquet history exist
    for fname in ("latest.json", "providers.json", "health.json", "data-quality.json"):
        assert (out_dir / fname).exists(), f"Missing {fname}"
    parquet_files = list((out_dir / "history").glob("*.parquet"))
    assert len(parquet_files) == 1

    # Verify Parquet is readable by DuckDB
    con = duckdb.connect(":memory:")
    row_count = con.execute(f"SELECT COUNT(*) FROM '{parquet_files[0]}'").fetchone()[0]
    con.close()
    assert row_count > 50

    # Verify core published sections are populated
    assert len(latest["quotes"]) > 100
    assert len(latest["proxy_scores"]) > 10
    assert len(latest["price_series"]) >= 5
    assert len(latest["ornn_daily_index"]) == 7
    assert len(latest["model_drops"]["openrouter"]) > 0
    assert len(latest["model_drops"]["huggingface_recent"]) > 0
    assert len(latest["where_models_run"]["endpoints"]) > 0
    assert len(latest["provider_tiers"]["providers"]) > 0
    assert len(latest["single_provider_models"]) >= 1
    assert len(latest["price_spreads"]) >= 1
    assert len(latest["uptime_board"]) > 0
    assert len(latest["epoch_campuses"]["links"]) >= 15
    assert latest["token_demand"]["openrouter_datasets"]["status"] == "key_not_set"

    # Hard constraints verification
    raw_latest = (out_dir / "latest.json").read_text(encoding="utf-8")
    assert "\u2014" not in raw_latest  # No em dashes
    assert "\u2013" not in raw_latest  # No en dashes

    # Unofficial sources properly tagged
    unoff_quotes = [q for q in latest["quotes"] if q["source"] in ("io.net (unofficial)", "Spheron (unofficial)")]
    assert len(unoff_quotes) > 0
    assert all(q["unofficial"] is True for q in unoff_quotes)

    # City ONLY populated where a source explicitly names one (Shadeform)
    city_sources = {q["source"] for q in latest["quotes"] if q.get("city")}
    assert city_sources == {"Shadeform"}

    # Epoch campuses never carry MW keys
    for link in latest["epoch_campuses"]["links"]:
        assert not any("mw" in k.lower() or "power" in k.lower() for k in link.keys())
