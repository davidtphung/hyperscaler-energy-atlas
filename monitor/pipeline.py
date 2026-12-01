"""
Main pipeline orchestrator for the GPU Idle Compute & Inference Capacity Monitor.

Runs hourly to:
1. Fetch data concurrently from all live connectors (API/dataset/robots-checked pages)
2. Validate and normalize into unified Pydantic schemas
3. Persist into DuckDB and export daily Parquet history
4. Compute honest idle capacity proxy scores (ESTIMATE, 0 to 100 with confidence)
5. Build separate per-source price trend series (never averaged across sources)
6. Run causal FreeInference back-test correlation against observed GPU utilization
7. Publish static JSON outputs under public/data/idle-compute/

HARD RULES:
- Never convert prices or dollars to MW.
- Never write to public/data.json or public/data.csv.
- Never scrape openrouter.ai web pages (API only).
- Label io.net and Spheron as unofficial everywhere.
- Never fabricate data when a source fails or requires a key.
"""

import asyncio
import json
import logging
import os
import sys
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
import yaml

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
    get_audited_non_live_sources,
)
from monitor.lib.backtest import run_freeinference_backtest
from monitor.lib.idle_proxy import IdleProxyCalculator
from monitor.lib.quality_gate import (
    DataQualityGateError,
    QualityGateReport,
    canonical_chip,
    evaluate_quality_gate,
    load_prior_source_counts,
)
from monitor.lib.schema import (
    DataGap,
    DataQualityReport,
    DemandSignal,
    IdleProxy,
    IndexValue,
    PipelineRun,
    Quote,
    SourceMetadata,
    UtilizationMetric,
)
from monitor.lib.storage import Storage


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


CHIP_FAMILIES = [
    "GB300",
    "GB200",
    "B300",
    "B200",
    "GH200",
    "H200",
    "H100",
    "A100",
    "L40S",
    "MI300X",
    "RTX PRO 6000",
    "RTX 5090",
    "RTX 4090",
]


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    return ordered[mid] if n % 2 == 1 else (ordered[mid - 1] + ordered[mid]) / 2.0


def _count_iqr_outliers(quotes: list[Quote], multiplier: float = 3.0) -> int:
    """Count price outliers per chip family using IQR."""
    by_chip: dict[str, list[float]] = defaultdict(list)
    for q in quotes:
        if q.price_per_gpu_hour_usd is not None and float(q.price_per_gpu_hour_usd) > 0:
            by_chip[canonical_chip(q.gpu_model)].append(float(q.price_per_gpu_hour_usd))

    outliers = 0
    for vals in by_chip.values():
        if len(vals) < 4:
            continue
        s = sorted(vals)
        q1 = s[len(s) // 4]
        q3 = s[(3 * len(s)) // 4]
        iqr = q3 - q1
        if iqr <= 0:
            continue
        low = q1 - multiplier * iqr
        high = q3 + multiplier * iqr
        outliers += sum(1 for v in s if v < low or v > high)
    return outliers


class Pipeline:
    """Main pipeline orchestrator."""

    def __init__(
        self,
        config_path: Optional[Path] = None,
        connectors: Optional[list[BaseConnector]] = None,
        db_path: Optional[str] = None,
        output_dir: Optional[Path] = None,
        repo_root: Optional[Path] = None,
    ):
        self.repo_root = repo_root or Path(__file__).resolve().parent.parent
        if config_path is None:
            config_path = Path(__file__).resolve().parent / "config.yaml"

        with open(config_path, encoding="utf-8") as f:
            self.config = yaml.safe_load(f) or {}

        self.run_id = str(uuid.uuid4())
        self.started_at = datetime.now(timezone.utc).replace(microsecond=0)

        self.output_dir = output_dir or (
            self.repo_root / "public" / "data" / "idle-compute"
        )
        self.history_dir = self.output_dir / "history"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.history_dir.mkdir(parents=True, exist_ok=True)

        if db_path is None:
            default_db = Path(__file__).resolve().parent / "data" / "monitor.db"
            default_db.parent.mkdir(parents=True, exist_ok=True)
            db_path = str(default_db)

        self.storage = Storage(db_path, self.history_dir)

        if connectors is not None:
            self.connectors = connectors
        else:
            self.connectors = [
                ShadeformConnector(),
                VastAIConnector(),
                RunPodConnector(),
                AkashConnector(),
                IONetConnector(),
                SpheronConnector(),
                OpenRouterConnector(),
                OrnnConnector(),
                HuggingFaceConnector(),
                EpochConnector(
                    hypergrid_data_path=self.repo_root / "public" / "data.json"
                ),
                VerdaConnector(),
                RentGPUConnector(),
                FreeInferenceConnector(),
            ]

        weights = self.config.get("idle_proxy_weights")
        confidence_config = self.config.get("confidence", {})
        self.proxy_calc = IdleProxyCalculator(
            weights=weights,
            min_sources=confidence_config.get("min_sources", 2),
            min_history_days=confidence_config.get("min_history_days", 7),
        )

    async def run(self) -> dict[str, Any]:
        """Run the full pipeline and return the published latest snapshot dict."""
        logger.info(f"Pipeline run {self.run_id} started")

        try:
            # Step 1: Fetch concurrently from all connectors
            results_by_name = await self._fetch_all()

            all_quotes: list[Quote] = []
            all_indices: list[IndexValue] = []
            all_signals: list[DemandSignal] = []
            all_utilization: list[UtilizationMetric] = []
            all_gaps: list[DataGap] = []
            sources_status: list[SourceMetadata] = []

            for name, res in results_by_name.items():
                all_quotes.extend(res.quotes)
                all_indices.extend(res.indices)
                all_signals.extend(res.demand_signals)
                all_utilization.extend(res.utilization)
                all_gaps.extend(res.gaps)
                sources_status.append(res.metadata)

            # Append audited non-live / key-gated / secondary sources transparently
            or_res = results_by_name.get("OpenRouter")
            or_ds_status = (
                (or_res.extra.get("datasets") or {}).get("status")
                if or_res and or_res.extra
                else None
            )
            openrouter_key_set = bool(
                os.environ.get("OPENROUTER_API_KEY") or or_ds_status == "ok"
            )
            sources_status.extend(get_audited_non_live_sources(openrouter_key_set))

            # Step 1.5: Enforce data-quality gate BEFORE storage publish
            # - >80% count drop vs previous health.json marks that source degraded and excludes its rows
            # - Any out-of-bounds price per GPU class raises DataQualityGateError and aborts publish
            prior_counts = load_prior_source_counts(self.output_dir / "health.json")
            all_quotes, all_indices, gate_report = evaluate_quality_gate(
                quotes=all_quotes,
                indices=all_indices,
                sources_status=sources_status,
                prior_counts=prior_counts,
            )

            # Step 2: Persist validated records to DuckDB + daily Parquet snapshot
            duplicate_count = self.storage.upsert_quotes(all_quotes)
            self.storage.upsert_indices(all_indices)
            self.storage.upsert_demand_signals(all_signals)
            self.storage.upsert_utilization(all_utilization)
            self.storage.record_gaps(all_gaps)

            day_stamp = self.started_at.strftime("%Y-%m-%d")
            if all_quotes:
                self.storage.export_to_parquet(
                    "quotes", self.history_dir / f"{day_stamp}.parquet"
                )

            # Step 3: Compute idle proxy scores (ESTIMATE)
            proxies = self._compute_proxies(all_quotes, results_by_name)
            self.storage.upsert_idle_proxy(proxies)

            # Step 4: Run honest FreeInference back-test
            fi_res = results_by_name.get("FreeInference")
            fi_history_gpu = (
                fi_res.extra.get("history_gpu", []) if fi_res and fi_res.extra else []
            )
            fi_fleet_summary = (
                fi_res.extra.get("fleet_summary", {}) if fi_res and fi_res.extra else {}
            )
            backtest = run_freeinference_backtest(
                freeinference_history=fi_history_gpu,
                compute_market_history_dir=(
                    self.repo_root / "public" / "data" / "compute-market" / "history"
                ),
                fleet_summary=fi_fleet_summary,
            )

            # Step 5: Generate data quality report
            quality_report = self._generate_quality_report(
                quotes=all_quotes,
                duplicate_count=duplicate_count,
                sources_status=sources_status,
                backtest=backtest,
                gate_report=gate_report,
            )

            # Step 6: Build separate per-source price series (never averaged across sources)
            price_series = self._build_price_series(
                quotes=all_quotes,
                indices=all_indices,
                results_by_name=results_by_name,
            )

            # Step 7: Publish static JSON outputs
            latest_payload = self._publish_outputs(
                quotes=all_quotes,
                proxies=proxies,
                quality_report=quality_report,
                sources_status=sources_status,
                results_by_name=results_by_name,
                price_series=price_series,
                backtest=backtest,
                gate_report=gate_report,
            )

            completed_at = datetime.now(timezone.utc).replace(microsecond=0)
            duration = (completed_at - self.started_at).total_seconds()
            ok_count = sum(1 for r in results_by_name.values() if r.success)

            run = PipelineRun(
                run_id=self.run_id,
                started_at=self.started_at,
                completed_at=completed_at,
                status="success" if ok_count == len(self.connectors) else "partial",
                duration_seconds=duration,
                error_message=None,
                quotes_fetched=len(all_quotes),
                quotes_stored=len(all_quotes) - duplicate_count,
            )
            self.storage.record_run(run)

            logger.info(
                f"Pipeline run {self.run_id} finished in {duration:.1f}s: "
                f"{ok_count}/{len(self.connectors)} live connectors ok, "
                f"{len(all_quotes)} quotes, {len(proxies)} proxy scores."
            )
            return latest_payload

        except Exception as e:
            logger.error(f"Pipeline run {self.run_id} failed: {e}", exc_info=True)
            completed_at = datetime.now(timezone.utc).replace(microsecond=0)
            duration = (completed_at - self.started_at).total_seconds()
            run = PipelineRun(
                run_id=self.run_id,
                started_at=self.started_at,
                completed_at=completed_at,
                status="failed",
                duration_seconds=duration,
                error_message=str(e),
                quotes_fetched=0,
                quotes_stored=0,
            )
            self.storage.record_run(run)
            raise
        finally:
            self.storage.close()

    async def _fetch_all(self) -> dict[str, FetchResult]:
        """Fetch data from all live connectors concurrently."""
        logger.info(f"Fetching from {len(self.connectors)} live connectors...")
        tasks = [connector.fetch(self.run_id) for connector in self.connectors]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        out: dict[str, FetchResult] = {}
        for connector, result in zip(self.connectors, results):
            if isinstance(result, Exception):
                err = f"{connector.source_name} raised exception: {result}"
                logger.error(err)
                connector.metadata.last_error = err
                connector.metadata.status = "unavailable"
                out[connector.source_name] = FetchResult(
                    [], connector.metadata, error=err, status="unavailable"
                )
            else:
                out[connector.source_name] = result
                if result.success:
                    logger.info(
                        f"  [OK {result.metadata.http_status}] {connector.source_name}: "
                        f"{result.metadata.records_count} records"
                    )
                else:
                    logger.warning(
                        f"  [{result.metadata.status} {result.metadata.http_status}] "
                        f"{connector.source_name}: {result.error}"
                    )
        return out

    def _compute_proxies(
        self,
        quotes: list[Quote],
        results_by_name: dict[str, FetchResult],
    ) -> list[IdleProxy]:
        """
        Compute idle capacity proxy scores (ESTIMATE) per (source, chip_family)
        using observable availability, stock status, price softness, and slack.
        """
        logger.info("Computing idle capacity proxy scores (ESTIMATE)...")

        # Pull Shadeform per-chip region totals so Shadeform scores reflect available/total regions
        sf_region_stats: dict[str, dict[str, int]] = defaultdict(
            lambda: {"available": 0, "total": 0}
        )
        sf_res = results_by_name.get("Shadeform")
        if sf_res and sf_res.extra:
            for item in sf_res.extra.get("availability_by_gpu", []):
                chip = canonical_chip(str(item.get("gpu_model") or ""))
                if chip != "Other":
                    sf_region_stats[chip]["available"] += int(
                        item.get("available_regions") or 0
                    )
                    sf_region_stats[chip]["total"] += int(item.get("total_regions") or 0)

        # Group quotes by (source, chip_family) — only for sources reporting availability/stock
        grouped: dict[tuple[str, str], list[Quote]] = defaultdict(list)
        sources_per_chip: dict[str, set[str]] = defaultdict(set)
        for q in quotes:
            if (
                q.in_stock is None
                and q.available_count is None
                and q.stock_status is None
                and q.listings_count is None
            ):
                continue
            chip = canonical_chip(q.gpu_model)
            if chip == "Other":
                continue
            grouped[(q.source, chip)].append(q)
            sources_per_chip[chip].add(q.source)

        # Load historical series from compute-market/series for Vast and RunPod 7d/24h lookback
        cm_history = self._load_compute_market_chip_history()

        proxies: list[IdleProxy] = []
        now = self.started_at

        for (source, chip), qs in sorted(grouped.items()):
            # Use on-demand prices only when comparing against on-demand 7d history / 24h momentum
            od_priced = [
                float(q.price_per_gpu_hour_usd)
                for q in qs
                if q.billing_type.value == "on-demand"
                and q.price_per_gpu_hour_usd is not None
                and float(q.price_per_gpu_hour_usd) > 0
            ]
            current_price = _median(od_priced) if od_priced else None

            total_count: Optional[int] = None
            avail_count: Optional[int] = None
            hired_count: Optional[int] = None
            stock_status: Optional[str] = None

            if source == "Shadeform" and chip in sf_region_stats:
                avail_count = sf_region_stats[chip]["available"]
                total_count = sf_region_stats[chip]["total"]
                hired_count = max(0, total_count - avail_count)
            else:
                totals = [q.total_count for q in qs if q.total_count is not None]
                avails = [q.available_count for q in qs if q.available_count is not None]
                hireds = [q.hired_count for q in qs if q.hired_count is not None]
                if totals:
                    total_count = sum(totals)
                if avails:
                    avail_count = sum(avails)
                if hireds:
                    hired_count = sum(hireds)
                statuses = [q.stock_status for q in qs if q.stock_status]
                if statuses:
                    order = {"High": 3, "Medium": 2, "Low": 1, "Out": 0}
                    stock_status = max(statuses, key=lambda s: order.get(s, -1))

            in_stock_vals = [q.in_stock for q in qs if q.in_stock is not None]
            in_stock = any(in_stock_vals) if in_stock_vals else None
            listings = sum(q.listings_count for q in qs if q.listings_count is not None) or (
                0 if in_stock is False else None
            )

            hist_entry = cm_history.get((source, chip), {})
            current_data = {
                "num_sources": len(sources_per_chip[chip]),
                "in_stock": in_stock,
                "listings_count": listings,
                "available_count": avail_count,
                "total_count": total_count,
                "hired_count": hired_count,
                "stock_status": stock_status,
                "price_per_gpu_hour_usd": current_price,
            }
            historical_data = {
                "days_available": hist_entry.get("days_available", 1),
                "price_history_7d": hist_entry.get("price_history_7d", []),
                "price_24h_ago": hist_entry.get("price_24h_ago"),
                "listings_count_history": [],
            }

            proxy = self.proxy_calc.calculate(
                provider=source,
                gpu_model=chip,
                current_data=current_data,
                historical_data=historical_data,
                computed_at=now,
            )
            proxies.append(proxy)

        logger.info(f"Computed {len(proxies)} idle proxy scores")
        return proxies

    def _load_compute_market_chip_history(self) -> dict[tuple[str, str], dict[str, Any]]:
        """Read-only lookback from existing compute-market/series for 7d softness & 24h momentum."""
        series_dir = self.repo_root / "public" / "data" / "compute-market" / "series"
        index_path = series_dir / "index.json"
        if not index_path.exists():
            return {}

        out: dict[tuple[str, str], dict[str, Any]] = {}
        try:
            idx = json.loads(index_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

        now_ms = int(self.started_at.timestamp() * 1000)
        seven_days_ms = 7 * 86_400_000
        day_ms = 86_400_000

        for entry in idx.get("series", []):
            if entry.get("layer") != "gpu-hours" or entry.get("history") == "clob":
                continue
            src = entry.get("source")
            if src not in ("Vast.ai", "RunPod"):
                continue
            chip = canonical_chip(str(entry.get("name") or ""))
            if chip == "Other":
                continue
            fpath = series_dir / str(entry.get("file") or "")
            if not fpath.exists():
                continue
            try:
                sf = json.loads(fpath.read_text(encoding="utf-8"))
            except Exception:
                continue
            pts = sf.get("points") or []
            if not pts:
                continue
            recent = [p for p in pts if now_ms - p["t"] <= seven_days_ms]
            if not recent:
                recent = pts[-7:]
            prices_7d = [float(p["v"]) for p in recent if p.get("v") and p["v"] > 0]
            # Closest point ~24h ago
            p24 = None
            best_diff = float("inf")
            for p in pts:
                age = now_ms - p["t"]
                if 12 * 3_600_000 <= age <= 48 * 3_600_000:
                    diff = abs(age - day_ms)
                    if diff < best_diff:
                        best_diff = diff
                        p24 = float(p["v"])
            span_days = max(
                1, int((pts[-1]["t"] - pts[0]["t"]) // day_ms) + 1
            )
            key = (src, chip)
            if key not in out or len(prices_7d) > len(out[key]["price_history_7d"]):
                out[key] = {
                    "days_available": min(30, span_days),
                    "price_history_7d": prices_7d,
                    "price_24h_ago": p24,
                }
        return out

    def _build_price_series(
        self,
        quotes: list[Quote],
        indices: list[IndexValue],
        results_by_name: dict[str, FetchResult],
    ) -> list[dict[str, Any]]:
        """
        Build per-source price trend series.

        HARD RULE: Each source stays its own separate series. NEVER averaged across sources.
        """
        series_list: list[dict[str, Any]] = []

        # 1. Ornn OCPI transacted daily index (90-day H100 history + latest daily for other chips)
        ornn_by_chip: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for idx in indices:
            if not idx.series.startswith("Ornn"):
                continue
            chip = canonical_chip(idx.gpu_model or idx.series)
            ornn_by_chip[chip].append(
                {"t_utc": idx.date.isoformat(), "v": float(idx.value)}
            )
        for chip, pts in sorted(ornn_by_chip.items()):
            dedup_pts = {p["t_utc"][:10]: p for p in sorted(pts, key=lambda x: x["t_utc"])}
            ordered = sorted(dedup_pts.values(), key=lambda x: x["t_utc"])
            series_list.append(
                {
                    "id": f"ornn-ocpi-{chip.lower().replace(' ', '-')}",
                    "name": f"Ornn OCPI {chip} (transacted index)",
                    "chip_family": chip,
                    "source": "Ornn OCPI",
                    "kind": "transacted_index",
                    "unofficial": False,
                    "label": "FACT",
                    "unit": "USD/GPU-hour",
                    "url": "https://api.ornnai.com/api/daily-index/all",
                    "points": ordered,
                }
            )

        # 2. Existing compute-market/series (read-only) for H100, H200, B200, B300, GB300, A100, L40S
        cm_dir = self.repo_root / "public" / "data" / "compute-market" / "series"
        cm_index = cm_dir / "index.json"
        existing_ids: set[str] = set()
        if cm_index.exists():
            try:
                idx_data = json.loads(cm_index.read_text(encoding="utf-8"))
                wanted_ids = {
                    "vast-h100-sxm",
                    "vast-h200",
                    "vast-b200",
                    "vast-a100-sxm4",
                    "vast-l40s",
                    "vast-rtx-4090",
                    "runpod-h100-sxm-secure",
                    "runpod-h100-sxm-community",
                    "runpod-h200-sxm-secure",
                    "runpod-b200-secure",
                    "runpod-b300-secure",
                    "runpod-a100-sxm-secure",
                    "runpod-l40s-secure",
                    "coreweave-h100",
                    "coreweave-h200",
                    "coreweave-b200",
                    "lambda-h100",
                    "lambda-h200",
                    "lambda-b200",
                    "sf-h100-1",
                    "sf-b300-1",
                }
                for entry in idx_data.get("series", []):
                    sid = str(entry.get("id") or "")
                    if sid not in wanted_ids:
                        continue
                    fpath = cm_dir / str(entry.get("file") or "")
                    if not fpath.exists():
                        continue
                    sf = json.loads(fpath.read_text(encoding="utf-8"))
                    chip = canonical_chip(str(sf.get("name") or sid))
                    pts = [
                        {
                            "t_utc": datetime.fromtimestamp(
                                p["t"] / 1000.0, tz=timezone.utc
                            ).isoformat(),
                            "v": float(p["v"]),
                        }
                        for p in (sf.get("points") or [])[-120:]
                        if p.get("v") is not None
                    ]
                    if not pts:
                        continue
                    existing_ids.add(sid)
                    src_name = str(sf.get("source") or "Compute Market")
                    raw_name = str(sf.get("name") or sid)
                    lane_suffix = ""
                    if "secure" in sid and "secure" not in raw_name.lower():
                        lane_suffix = " (secure)"
                    elif "community" in sid and "community" not in raw_name.lower():
                        lane_suffix = " (community)"
                    display_name = (
                        f"{raw_name}{lane_suffix}"
                        if src_name.lower() in raw_name.lower()
                        else f"{src_name} {raw_name}{lane_suffix}"
                    )
                    series_list.append(
                        {
                            "id": sid,
                            "name": display_name,
                            "chip_family": chip,
                            "source": src_name,
                            "kind": "posted_list",
                            "unofficial": False,
                            "label": "FACT",
                            "unit": sf.get("unit") or "USD/GPU-hour",
                            "url": sf.get("url") or "",
                            "points": pts,
                        }
                    )
            except Exception as e:
                logger.warning(f"Could not read compute-market series: {e}")

        # 3. Current live snapshots per (source, billing_type, chip_family) as separate series
        live_buckets: dict[tuple[str, str, str], list[Quote]] = defaultdict(list)
        for q in quotes:
            if q.price_per_gpu_hour_usd is None or float(q.price_per_gpu_hour_usd) <= 0:
                continue
            chip = canonical_chip(q.gpu_model)
            if chip == "Other":
                continue
            live_buckets[(q.source, q.billing_type.value, chip)].append(q)

        now_iso = self.started_at.isoformat()
        for (source, billing, chip), qs in sorted(live_buckets.items()):
            # Pick lowest price from that single source (never averaging across sources)
            cheapest = min(qs, key=lambda q: float(q.price_per_gpu_hour_usd or 0))
            sid = (
                f"live-{source.lower().replace(' ', '-').replace('(', '').replace(')', '').replace('.', '')}"
                f"-{chip.lower().replace(' ', '-')}-{billing}"
            )
            if sid in existing_ids:
                continue
            series_list.append(
                {
                    "id": sid,
                    "name": f"{source} {chip} ({billing})",
                    "chip_family": chip,
                    "source": source,
                    "kind": f"live_{billing}",
                    "unofficial": cheapest.unofficial,
                    "label": "FACT",
                    "unit": "USD/GPU-hour",
                    "url": cheapest.source_url,
                    "points": [
                        {
                            "t_utc": now_iso,
                            "v": float(cheapest.price_per_gpu_hour_usd),
                        }
                    ],
                }
            )

        return series_list

    def _generate_quality_report(
        self,
        quotes: list[Quote],
        duplicate_count: int,
        sources_status: list[SourceMetadata],
        backtest: dict[str, Any],
        gate_report: QualityGateReport,
    ) -> DataQualityReport:
        total = len(quotes)
        stale = [
            s.source
            for s in sources_status
            if s.status in ("unavailable", "error")
        ]
        corr = backtest.get("pearson_r")
        if total == 0:
            return DataQualityReport(
                run_id=self.run_id,
                computed_at=self.started_at,
                total_quotes=0,
                unique_providers=0,
                unique_gpus=0,
                provider_gpu_pairs=0,
                null_rate_price=1.0,
                null_rate_in_stock=1.0,
                null_rate_listings=1.0,
                outlier_count=0,
                duplicate_count=duplicate_count,
                stale_sources=stale,
                degraded_sources=gate_report.degraded_sources,
                quality_gate_passed=gate_report.passed,
                proxy_utilization_correlation=corr,
            )

        price_nulls = sum(1 for q in quotes if q.price_per_gpu_hour_usd is None)
        in_stock_nulls = sum(1 for q in quotes if q.in_stock is None)
        listings_nulls = sum(1 for q in quotes if q.listings_count is None)
        providers = {q.provider for q in quotes}
        gpus = {q.gpu_model for q in quotes}
        pairs = {(q.provider, q.gpu_model) for q in quotes}
        iqr_mult = float(self.config.get("quality", {}).get("outlier_iqr_multiplier", 3.0))

        return DataQualityReport(
            run_id=self.run_id,
            computed_at=self.started_at,
            total_quotes=total,
            unique_providers=len(providers),
            unique_gpus=len(gpus),
            provider_gpu_pairs=len(pairs),
            null_rate_price=round(price_nulls / total, 4),
            null_rate_in_stock=round(in_stock_nulls / total, 4),
            null_rate_listings=round(listings_nulls / total, 4),
            outlier_count=_count_iqr_outliers(quotes, iqr_mult),
            duplicate_count=duplicate_count,
            stale_sources=stale,
            degraded_sources=gate_report.degraded_sources,
            quality_gate_passed=gate_report.passed,
            proxy_utilization_correlation=corr,
        )

    def _publish_outputs(
        self,
        quotes: list[Quote],
        proxies: list[IdleProxy],
        quality_report: DataQualityReport,
        sources_status: list[SourceMetadata],
        results_by_name: dict[str, FetchResult],
        price_series: list[dict[str, Any]],
        backtest: dict[str, Any],
        gate_report: QualityGateReport,
    ) -> dict[str, Any]:
        """Publish static JSON files under public/data/idle-compute/."""
        logger.info(f"Publishing static JSON files to {self.output_dir}...")

        def _extra(name: str) -> dict[str, Any]:
            res = results_by_name.get(name)
            return res.extra if (res and res.extra) else {}

        or_extra = _extra("OpenRouter")
        hf_extra = _extra("Hugging Face")
        sf_extra = _extra("Shadeform")
        ak_extra = _extra("Akash")
        io_extra = _extra("io.net (unofficial)")
        rp_extra = _extra("RunPod")
        vast_extra = _extra("Vast.ai")
        ornn_extra = _extra("Ornn OCPI")
        epoch_extra = _extra("Epoch AI")
        verda_extra = _extra("Verda")

        # Build GPU-level availability summary cards from primary sources
        availability_summary = {
            "shadeform_by_gpu": sf_extra.get("availability_by_gpu", []),
            "akash_overall": {
                "total_gpus": ak_extra.get("total_gpus"),
                "available_gpus": ak_extra.get("available_gpus"),
                "models": ak_extra.get("models", []),
            },
            "ionet_unofficial": {
                "unofficial": True,
                "total_gpus": io_extra.get("total_gpus"),
                "idle_gpus": io_extra.get("idle_gpus"),
                "hired_gpus": io_extra.get("hired_gpus"),
                "models": io_extra.get("models", []),
            },
            "runpod_stock": rp_extra.get("stock_by_gpu", []),
            "vast_by_gpu": vast_extra.get("by_gpu", []),
            "vast_country_gpus": vast_extra.get("country_gpus", {}),
        }

        # Calculator FACT anchors (Verda GB300, Ornn OCPI, OpenRouter model prices, InferenceX)
        verda_anchors = verda_extra.get("anchors", {})
        ornn_daily = {
            row["gpu_model"]: row["value_usd"]
            for row in ornn_extra.get("daily_latest", [])
            if row.get("gpu_model")
        }
        calculator_anchors = {
            "rent_presets": [
                {
                    "id": "verda-gb300-ondemand",
                    "label": "Verda GB300 SXM6 on-demand",
                    "gpu": "GB300",
                    "usd_per_gpu_hour": verda_anchors.get("gb300_on_demand_usd", 15.01),
                    "source": "Verda pricing page",
                    "evidence": "FACT",
                },
                {
                    "id": "verda-gb300-spot",
                    "label": "Verda GB300 SXM6 spot",
                    "gpu": "GB300",
                    "usd_per_gpu_hour": verda_anchors.get("gb300_spot_usd", 7.504),
                    "source": "Verda pricing page",
                    "evidence": "FACT",
                },
                {
                    "id": "ornn-b300",
                    "label": "Ornn OCPI B300 transacted daily index",
                    "gpu": "B300",
                    "usd_per_gpu_hour": ornn_daily.get("B300", 10.81),
                    "source": "Ornn OCPI",
                    "evidence": "FACT",
                },
                {
                    "id": "ornn-b200",
                    "label": "Ornn OCPI B200 transacted daily index",
                    "gpu": "B200",
                    "usd_per_gpu_hour": ornn_daily.get("B200", 9.25),
                    "source": "Ornn OCPI",
                    "evidence": "FACT",
                },
                {
                    "id": "ornn-h200",
                    "label": "Ornn OCPI H200 transacted daily index",
                    "gpu": "H200",
                    "usd_per_gpu_hour": ornn_daily.get("H200", 6.70),
                    "source": "Ornn OCPI",
                    "evidence": "FACT",
                },
                {
                    "id": "ornn-h100",
                    "label": "Ornn OCPI H100 SXM transacted daily index",
                    "gpu": "H100 SXM",
                    "usd_per_gpu_hour": ornn_daily.get("H100 SXM", 3.13),
                    "source": "Ornn OCPI",
                    "evidence": "FACT",
                },
            ],
            "throughput_presets": [
                {
                    "id": "gb300-peak",
                    "label": "GB300 NVL72 DeepSeek R1 peak batch (2,035.7 out / 18,321 total tok/s/GPU)",
                    "output_tok_s_per_gpu": 2035.67,
                    "total_tok_s_per_gpu": 18321,
                    "basis": "inferencex_total_split_8_to_1",
                    "source": "SemiAnalysis InferenceX (run 2026-06-17, 8k in / 1k out, per GPU)",
                    "url": "https://inferencex.semianalysis.com/run/deepseek-r1-on-gb300-nvl72",
                    "evidence": "FACT",
                },
                {
                    "id": "gb300-50tps",
                    "label": "GB300 NVL72 DeepSeek R1 at 50 tok/s/user (675.4 out / 6,079 total tok/s/GPU)",
                    "output_tok_s_per_gpu": 675.44,
                    "total_tok_s_per_gpu": 6079,
                    "basis": "inferencex_total_split_8_to_1",
                    "source": "SemiAnalysis InferenceX (run 2026-06-17, 8k in / 1k out, per GPU)",
                    "url": "https://inferencex.semianalysis.com/run/deepseek-r1-on-gb300-nvl72",
                    "evidence": "FACT",
                },
                {
                    "id": "gb300-75tps",
                    "label": "GB300 NVL72 DeepSeek R1 at 75 tok/s/user (569.9 out / 5,129 total tok/s/GPU)",
                    "output_tok_s_per_gpu": 569.89,
                    "total_tok_s_per_gpu": 5129,
                    "basis": "inferencex_total_split_8_to_1",
                    "source": "SemiAnalysis InferenceX (run 2026-06-17, 8k in / 1k out, per GPU)",
                    "url": "https://inferencex.semianalysis.com/run/deepseek-r1-on-gb300-nvl72",
                    "evidence": "FACT",
                },
                {
                    "id": "gb300-100tps",
                    "label": "GB300 NVL72 DeepSeek R1 at 100 tok/s/user (175.1 out / 1,576 total tok/s/GPU)",
                    "output_tok_s_per_gpu": 175.11,
                    "total_tok_s_per_gpu": 1576,
                    "basis": "inferencex_total_split_8_to_1",
                    "source": "SemiAnalysis InferenceX (run 2026-06-17, 8k in / 1k out, per GPU)",
                    "url": "https://inferencex.semianalysis.com/run/deepseek-r1-on-gb300-nvl72",
                    "evidence": "FACT",
                },
                {
                    "id": "gb300-6079-output-only",
                    "label": "Sensitivity: 6,079 output tok/s/GPU (if decode-only; 54,711 total at 8:1)",
                    "output_tok_s_per_gpu": 6079,
                    "total_tok_s_per_gpu": 54711,
                    "basis": "output_only_sensitivity",
                    "source": "Sensitivity check treating 6,079 as pure decode tok/s/GPU (3x above InferenceX peak total)",
                    "url": "https://inferencex.semianalysis.com/run/deepseek-r1-on-gb300-nvl72",
                    "evidence": "ESTIMATE",
                },
            ],
            "model_presets": or_extra.get("calculator_models", []),
        }

        latest = {
            "fetched_at": self.started_at.isoformat(),
            "run_id": self.run_id,
            "honesty_note": (
                "No public source reports true market-wide idle compute. "
                "Proxy scores are ESTIMATE values (0 to 100) derived from public availability, "
                "stock flags, and price signals. Prices and dollars never convert to MW."
            ),
            "quotes": [
                {
                    "source": q.source,
                    "source_url": q.source_url,
                    "unofficial": q.unofficial,
                    "provider": q.provider,
                    "gpu_model": q.gpu_model,
                    "chip_family": canonical_chip(q.gpu_model),
                    "gpu_count": q.gpu_count,
                    "region": q.region,
                    "city": q.city,
                    "country": q.country,
                    "billing_type": q.billing_type.value,
                    "price_per_gpu_hour_usd": (
                        float(q.price_per_gpu_hour_usd)
                        if q.price_per_gpu_hour_usd is not None
                        else None
                    ),
                    "currency_original": q.currency_original,
                    "in_stock": q.in_stock,
                    "listings_count": q.listings_count,
                    "total_count": q.total_count,
                    "available_count": q.available_count,
                    "hired_count": q.hired_count,
                    "stock_status": q.stock_status,
                    "observed_at": q.observed_at_utc.isoformat(),
                    "label": "FACT",
                }
                for q in quotes
            ],
            "proxy_scores": [
                {
                    "provider": p.provider,
                    "gpu_model": p.gpu_model,
                    "score": float(p.score),
                    "confidence": float(p.confidence),
                    "components": json.loads(p.components_json),
                    "explanation": p.explanation,
                    "computed_at": p.computed_at.isoformat(),
                    "label": "ESTIMATE",
                }
                for p in proxies
            ],
            "availability_summary": availability_summary,
            "price_series": price_series,
            "ornn_daily_index": ornn_extra.get("daily_latest", []),
            "calculator_anchors": calculator_anchors,
            "token_demand": {
                "openrouter_datasets": or_extra.get(
                    "datasets",
                    {
                        "status": "key_not_set",
                        "env_var": "OPENROUTER_API_KEY",
                        "message": "OPENROUTER_API_KEY is not set.",
                        "rows": [],
                    },
                ),
                "earnings_reference_points": [
                    {
                        "source": "Google Q2 2026 earnings remarks (July 2026)",
                        "url": "https://blog.google/company-news/inside-google/message-ceo/alphabet-earnings-q2-2026/",
                        "stated_metric": "About 22B model API tokens per minute (up from 16B in Q1 2026)",
                        "stated_label": "FACT",
                        "derived_weekly_tokens": "About 222T tokens per week",
                        "derived_label": "ESTIMATE",
                        "note": "Dated point from public earnings remarks. No interpolation.",
                    }
                ],
            },
            "model_drops": {
                "openrouter": or_extra.get("model_drops", []),
                "huggingface_recent": hf_extra.get("recent_drops", []),
                "huggingface_trending": hf_extra.get("trending_models", []),
                "vidraft_summary": hf_extra.get("vidraft_summary"),
            },
            "where_models_run": {
                "note": or_extra.get(
                    "where_models_run_note",
                    "OpenRouter names only the inference provider, region tag, and provider country codes. It never names a data center.",
                ),
                "endpoints": or_extra.get("where_models_run", []),
                "provider_countries": or_extra.get("provider_countries", {}),
                "hypergrid_overlap_providers": or_extra.get(
                    "hypergrid_overlap_providers", []
                ),
            },
            "provider_tiers": {
                "note": or_extra.get(
                    "provider_tiers_note",
                    "Ranked by tracked models served on OpenRouter /endpoints. Weekly tokens by provider are not public and are not estimated.",
                ),
                "tracked_models_count": or_extra.get("tracked_models_count", 0),
                "providers": or_extra.get("provider_tiers", []),
            },
            "single_provider_models": or_extra.get("single_provider_models", []),
            "price_spreads": or_extra.get("price_spreads", []),
            "uptime_board": or_extra.get("uptime_board", []),
            "epoch_campuses": {
                "note": epoch_extra.get(
                    "note",
                    "Epoch AI lab-to-campus tags (CC-BY) linked to Hypergrid data.json row IDs. Epoch MW figures are excluded.",
                ),
                "total_epoch_rows": epoch_extra.get("total_epoch_rows", 0),
                "links": epoch_extra.get("campus_links", []),
            },
            "freeinference_backtest": backtest,
            "sources_status": [s.model_dump(mode="json") for s in sources_status],
            "data_quality": quality_report.model_dump(mode="json"),
            "quality_gate": gate_report.to_dict(),
        }

        _atomic_write_json(self.output_dir / "latest.json", latest)

        providers_list = self.storage.get_provider_list()
        _atomic_write_json(self.output_dir / "providers.json", providers_list)

        live_ok = sum(1 for s in sources_status if s.status == "ok")
        health = {
            "status": "ok" if live_ok > 0 else "degraded",
            "last_run_utc": self.started_at.isoformat(),
            "run_id": self.run_id,
            "sources_ok": live_ok,
            "sources_total": len(sources_status),
            "quotes_count": len(quotes),
            "proxies_count": len(proxies),
            "price_series_count": len(price_series),
            "sources": [
                {
                    "source": s.source,
                    "status": s.status,
                    "http_status": s.http_status,
                    "unofficial": s.unofficial,
                    "records_count": s.records_count,
                    "last_successful_fetch": (
                        s.last_successful_fetch.isoformat()
                        if s.last_successful_fetch
                        else None
                    ),
                    "last_error": s.last_error,
                }
                for s in sources_status
            ],
        }
        _atomic_write_json(self.output_dir / "health.json", health)
        _atomic_write_json(
            self.output_dir / "data-quality.json",
            quality_report.model_dump(mode="json"),
        )

        logger.info(f"Published static JSON outputs to {self.output_dir}")
        return latest


def _atomic_write_json(path: Path, data: Any):
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, default=str)
        f.write("\n")
    tmp.replace(path)


async def main():
    pipeline = Pipeline()
    await pipeline.run()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Pipeline interrupted by user")
        sys.exit(0)
    except Exception as e:
        logger.error(f"Pipeline failed: {e}", exc_info=True)
        sys.exit(1)
