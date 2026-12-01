"""
Connector for Ornn Compute Price Index (OCPI).

Endpoints (free tier, keyless):
- GET https://api.ornnai.com/api/daily-index/all (7 GPUs daily transacted index)
- GET https://api.ornnai.com/api/h100-history (90-day daily H100 SXM history)

Transaction-based daily index kept as its own series and never averaged with list prices.
"""

import logging
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional
from dateutil.parser import parse as parse_date
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import IndexValue


logger = logging.getLogger(__name__)


def _parse_utc(raw: Any) -> Optional[datetime]:
    if not raw:
        return None
    try:
        dt = parse_date(str(raw))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


class OrnnConnector(BaseConnector):
    """Ornn Compute Price Index (OCPI) daily transacted index connector."""

    DAILY_ALL_URL = "https://api.ornnai.com/api/daily-index/all"
    H100_HISTORY_URL = "https://api.ornnai.com/api/h100-history"

    def __init__(self):
        super().__init__(
            source_name="Ornn OCPI",
            source_url=self.DAILY_ALL_URL,
            method="api",
            cadence="daily",
            tos_status="allowed",
            unofficial=False,
            rate_limit_per_minute=10,
        )

    def parse_daily_all(self, payload: dict[str, Any]) -> list[IndexValue]:
        """Parse /api/daily-index/all JSON ({success, date, data: [...]})."""
        indices: list[IndexValue] = []
        fallback_date = _parse_utc(payload.get("date")) or self._now_utc()
        for item in payload.get("data") or []:
            gpu_type = str(item.get("gpu_type") or "").strip()
            val = item.get("index_value")
            if not gpu_type or val is None:
                continue
            dt = _parse_utc(item.get("date")) or fallback_date
            indices.append(
                IndexValue(
                    series=f"Ornn OCPI {gpu_type}",
                    value=Decimal(str(val)).quantize(
                        Decimal("0.0001"), rounding=ROUND_HALF_UP
                    ),
                    date=dt,
                    gpu_model=gpu_type,
                    unit="USD/GPU-hour",
                    source_url=self.DAILY_ALL_URL,
                )
            )
        return indices

    def parse_h100_history(self, payload: dict[str, Any]) -> list[IndexValue]:
        """Parse /api/h100-history 90-day daily H100 SXM transacted history."""
        indices: list[IndexValue] = []
        gpu_type = str(payload.get("gpu_type") or "H100 SXM").strip()
        for item in payload.get("data") or []:
            val = item.get("index_value")
            dt = _parse_utc(item.get("timestamp") or item.get("date"))
            if val is None or dt is None:
                continue
            indices.append(
                IndexValue(
                    series=f"Ornn OCPI {gpu_type}",
                    value=Decimal(str(val)).quantize(
                        Decimal("0.0001"), rounding=ROUND_HALF_UP
                    ),
                    date=dt,
                    gpu_model=gpu_type,
                    unit="USD/GPU-hour",
                    source_url=self.H100_HISTORY_URL,
                )
            )
        return indices

    async def fetch(self, run_id: str) -> FetchResult:
        """Fetch latest daily indices for all GPUs plus 90-day H100 SXM history."""
        try:
            daily_data, _, status_code = await self._get_json(self.DAILY_ALL_URL)
            daily_indices = self.parse_daily_all(daily_data)

            history_indices: list[IndexValue] = []
            try:
                hist_data, _, _ = await self._get_json(self.H100_HISTORY_URL)
                history_indices = self.parse_h100_history(hist_data)
            except Exception as e:
                logger.warning(f"Ornn h100-history unavailable: {e}")

            all_indices = history_indices + daily_indices
            if not all_indices:
                err = "Ornn OCPI returned no index rows"
                self.metadata.last_error = err
                return FetchResult([], self.metadata, error=err, http_status=status_code)

            obs = self._now_utc()
            self.metadata.last_successful_fetch = obs
            self.metadata.last_error = None
            self.metadata.records_count = len(all_indices)
            self.metadata.note = (
                f"{len(daily_indices)} GPU daily indices + {len(history_indices)} daily H100 SXM history points (public-3mo)."
            )
            logger.info(
                f"Ornn OCPI: {len(daily_indices)} daily GPUs, {len(history_indices)} H100 history points"
            )
            return FetchResult(
                quotes=[],
                metadata=self.metadata,
                indices=all_indices,
                extra={
                    "daily_latest": [
                        {
                            "gpu_model": idx.gpu_model,
                            "series": idx.series,
                            "value_usd": float(idx.value),
                            "date_utc": idx.date.isoformat(),
                            "unit": idx.unit,
                        }
                        for idx in daily_indices
                    ],
                    "h100_history": [
                        {
                            "date_utc": idx.date.isoformat(),
                            "value_usd": float(idx.value),
                        }
                        for idx in history_indices
                    ],
                },
                http_status=status_code,
            )
        except Exception as e:
            err = f"Ornn OCPI fetch failed: {e}"
            logger.error(err)
            self.metadata.last_error = err
            return FetchResult(
                [], self.metadata, error=err, http_status=self.metadata.http_status
            )
