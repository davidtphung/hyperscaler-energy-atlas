"""
Connector for FreeInference OpenInfra GPU telemetry (Harvard SEAS MadSys Lab).

Investigation finding (1 Dec 2026):
- https://data.freeinference.org/api/dashboard -> HTTP 404 Not Found.
- https://openinfra.freeinference.org/api/dashboard -> HTTP 410 Gone with redirect notice
  to https://freeinference.org/openinfra.
- Live JSON telemetry endpoints are:
  - GET https://freeinference.org/public-openinfra (current fleet KPIs & per-GPU stats)
  - GET https://freeinference.org/public-openinfra/history?hours=168 (hourly GPU history)
"""

import logging
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import UtilizationMetric


logger = logging.getLogger(__name__)


def _ms_to_utc(ms: Any) -> datetime:
    return datetime.fromtimestamp(float(ms) / 1000.0, tz=timezone.utc).replace(microsecond=0)


class FreeInferenceConnector(BaseConnector):
    """FreeInference OpenInfra public GPU utilization telemetry connector."""

    DASHBOARD_URL = "https://freeinference.org/public-openinfra"
    HISTORY_URL = "https://freeinference.org/public-openinfra/history?hours=168"

    def __init__(self):
        super().__init__(
            source_name="FreeInference",
            source_url=self.DASHBOARD_URL,
            method="api",
            cadence="hourly",
            tos_status="allowed",
            unofficial=False,
            rate_limit_per_minute=30,
        )

    def parse_payloads(
        self,
        dashboard: dict[str, Any],
        history: Optional[dict[str, Any]] = None,
    ) -> tuple[list[UtilizationMetric], dict[str, Any]]:
        """Parse FreeInference /public-openinfra and /public-openinfra/history JSON."""
        metrics: list[UtilizationMetric] = []
        kpis = dashboard.get("kpis") or {}
        gen_ts = (
            _ms_to_utc(dashboard["generated_at"])
            if dashboard.get("generated_at")
            else self._now_utc()
        )

        # Map gpu_id -> hardware model name from dashboard
        gpu_name_map: dict[str, str] = {}
        online_gpu_models: dict[str, int] = {}
        for g in dashboard.get("gpus") or []:
            gid = str(g.get("id") or "")
            gname = str(g.get("name") or "")
            if gid and gname:
                gpu_name_map[gid] = gname
            if g.get("status") == "online" and gname:
                online_gpu_models[gname] = online_gpu_models.get(gname, 0) + 1

        kpi_fields = [
            ("fleet_avg_utilization_pct", kpis.get("avg_utilization_pct")),
            ("gpus_online", kpis.get("gpus_online")),
            ("running_reqs", kpis.get("running_reqs")),
            ("queue_reqs", kpis.get("queue_reqs")),
            ("gen_throughput_tps", kpis.get("gen_throughput")),
            ("cache_hit_rate", kpis.get("cache_hit_rate")),
        ]
        for metric_name, val in kpi_fields:
            if val is None:
                continue
            metrics.append(
                UtilizationMetric(
                    fleet="FreeInference",
                    node_id="fleet",
                    gpu_model=None,
                    metric=metric_name,
                    value=Decimal(str(val)).quantize(
                        Decimal("0.0001"), rounding=ROUND_HALF_UP
                    ),
                    timestamp=gen_ts,
                    source_url=self.DASHBOARD_URL,
                )
            )

        history_gpu_rows: list[dict[str, Any]] = []
        if history and isinstance(history.get("gpu"), list):
            for row in history["gpu"]:
                ts = row.get("ts")
                util = row.get("utilization_pct")
                gid = str(row.get("gpu_id") or "")
                node_id = str(row.get("node_id") or "unknown")
                if ts is None or util is None:
                    continue
                history_gpu_rows.append(
                    {
                        "node_id": node_id,
                        "gpu_id": gid,
                        "ts": int(ts),
                        "utilization_pct": float(util),
                    }
                )
                metrics.append(
                    UtilizationMetric(
                        fleet="FreeInference",
                        node_id=gid or node_id,
                        gpu_model=gpu_name_map.get(gid),
                        metric="gpu_utilization_pct",
                        value=Decimal(str(util)).quantize(
                            Decimal("0.0001"), rounding=ROUND_HALF_UP
                        ),
                        timestamp=_ms_to_utc(ts),
                        source_url=self.HISTORY_URL,
                    )
                )

        fleet_summary = {
            "generated_at_utc": gen_ts.isoformat(),
            "fleet_status": dashboard.get("fleet"),
            "nodes_total": kpis.get("nodes"),
            "nodes_online": kpis.get("nodes_online"),
            "gpus_total": kpis.get("gpus"),
            "gpus_online": kpis.get("gpus_online"),
            "online_gpu_models": online_gpu_models,
            "avg_utilization_pct": (
                round(float(kpis["avg_utilization_pct"]), 2)
                if kpis.get("avg_utilization_pct") is not None
                else None
            ),
            "avg_idle_pct": (
                round(100.0 - float(kpis["avg_utilization_pct"]), 2)
                if kpis.get("avg_utilization_pct") is not None
                else None
            ),
            "running_reqs": kpis.get("running_reqs"),
            "queue_reqs": kpis.get("queue_reqs"),
            "gen_throughput_tps": kpis.get("gen_throughput"),
            "cache_hit_rate": (
                round(float(kpis["cache_hit_rate"]), 4)
                if kpis.get("cache_hit_rate") is not None
                else None
            ),
            "history_rows_count": len(history_gpu_rows),
        }
        return metrics, {
            "fleet_summary": fleet_summary,
            "history_gpu": history_gpu_rows,
        }

    async def fetch(self, run_id: str) -> FetchResult:
        """Fetch live OpenInfra telemetry and 168h hourly history from freeinference.org."""
        try:
            dashboard, _, status_code = await self._get_json(self.DASHBOARD_URL)
            history: Optional[dict[str, Any]] = None
            try:
                history, _, _ = await self._get_json(self.HISTORY_URL)
            except Exception as e:
                logger.warning(f"FreeInference history fetch failed: {e}")

            metrics, extra = self.parse_payloads(dashboard, history)
            if not metrics:
                err = "FreeInference /public-openinfra returned no metrics"
                self.metadata.last_error = err
                return FetchResult([], self.metadata, error=err, http_status=status_code)

            obs = self._now_utc()
            self.metadata.last_successful_fetch = obs
            self.metadata.last_error = None
            self.metadata.records_count = len(metrics)
            fs = extra["fleet_summary"]
            self.metadata.note = (
                f"Live OpenInfra telemetry moved to /public-openinfra (legacy data.freeinference.org "
                f"404, openinfra.freeinference.org 410). {fs.get('gpus_online')}/{fs.get('gpus_total')} "
                f"GPUs online, avg util {fs.get('avg_utilization_pct')}%, "
                f"{fs.get('history_rows_count')} hourly GPU history rows."
            )
            logger.info(
                f"FreeInference: {len(metrics)} utilization records "
                f"(avg util {fs.get('avg_utilization_pct')}%)"
            )
            return FetchResult(
                quotes=[],
                metadata=self.metadata,
                utilization=metrics,
                extra=extra,
                http_status=status_code,
            )
        except Exception as e:
            err = f"FreeInference fetch failed: {e}"
            logger.error(err)
            self.metadata.last_error = err
            return FetchResult(
                [], self.metadata, error=err, http_status=self.metadata.http_status
            )
