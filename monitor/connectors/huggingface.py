"""
Connector for Hugging Face Hub models API + VIDraft daily dataset.

Endpoints:
- GET https://huggingface.co/api/models?sort=createdAt&direction=-1&limit=30 (open-weight drops)
- GET https://huggingface.co/api/models?sort=trendingScore&direction=-1&limit=25 (trending open models)
- Direct CC BY 4.0 file resolve on VIDraft/ai-model-market-daily (note: datasets-server/rows
  returns HTTP 500 because the dataset repo is tagged format:imagefolder).
"""

import logging
import os
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional
from dateutil.parser import parse as parse_date
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import DemandSignal


logger = logging.getLogger(__name__)


class HuggingFaceConnector(BaseConnector):
    """Hugging Face open-weight model drops and trending demand connector."""

    RECENT_URL = "https://huggingface.co/api/models?sort=createdAt&direction=-1&limit=30"
    TRENDING_URL = "https://huggingface.co/api/models?sort=trendingScore&direction=-1&limit=25"
    VIDRAFT_RAW_URL = (
        "https://huggingface.co/datasets/VIDraft/ai-model-market-daily/resolve/main/latest/market.json"
    )

    def __init__(self, hf_token: Optional[str] = None):
        super().__init__(
            source_name="Hugging Face",
            source_url=self.RECENT_URL,
            method="api",
            cadence="daily",
            tos_status="allowed",
            unofficial=False,
            rate_limit_per_minute=30,
        )
        self.hf_token = hf_token or os.environ.get("HF_TOKEN")

    def parse_models_list(self, payload: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Parse Hugging Face /api/models JSON list."""
        models: list[dict[str, Any]] = []
        for item in payload:
            mid = str(item.get("id") or item.get("modelId") or "").strip()
            if not mid:
                continue
            author = mid.split("/")[0] if "/" in mid else "unknown"
            tags = [str(t) for t in (item.get("tags") or [])]
            models.append(
                {
                    "id": mid,
                    "author": author,
                    "created_utc": item.get("createdAt"),
                    "downloads": int(item.get("downloads") or 0),
                    "likes": int(item.get("likes") or 0),
                    "trending_score": item.get("trendingScore"),
                    "pipeline_tag": item.get("pipeline_tag"),
                    "library_name": item.get("library_name"),
                    "url": f"https://huggingface.co/{mid}",
                    "tags": tags[:10],
                }
            )
        return models

    def parse_vidraft_market(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Parse VIDraft/ai-model-market-daily latest/market.json summary."""
        date_str = str(payload.get("date") or "")
        top_downloads = payload.get("downloads") or []
        return {
            "date": date_str,
            "built": payload.get("built"),
            "top_downloads_count": len(top_downloads) if isinstance(top_downloads, list) else 0,
            "indices": payload.get("indices") or {},
            "note": (
                "Fetched directly via resolve/main/latest/market.json (CC BY 4.0); "
                "datasets-server.huggingface.co/rows returns HTTP 500 due to format:imagefolder."
            ),
        }

    async def fetch(self, run_id: str) -> FetchResult:
        """Fetch newest open-weight model drops and trending models from Hugging Face."""
        headers: dict[str, str] = {}
        if self.hf_token:
            headers["Authorization"] = f"Bearer {self.hf_token}"

        try:
            recent_raw, _, status_code = await self._get_json(self.RECENT_URL, headers)
            trending_raw, _, _ = await self._get_json(self.TRENDING_URL, headers)

            recent = self.parse_models_list(recent_raw if isinstance(recent_raw, list) else [])
            trending = self.parse_models_list(
                trending_raw if isinstance(trending_raw, list) else []
            )

            vidraft_summary: Optional[dict[str, Any]] = None
            try:
                vd_raw, _, _ = await self._get_json(self.VIDRAFT_RAW_URL, headers)
                if isinstance(vd_raw, dict):
                    vidraft_summary = self.parse_vidraft_market(vd_raw)
            except Exception as e:
                logger.warning(f"Hugging Face VIDraft direct JSON skipped: {e}")

            obs = self._now_utc()
            signals: list[DemandSignal] = []
            for m in trending:
                created_dt = obs
                if m.get("created_utc"):
                    try:
                        parsed = parse_date(m["created_utc"])
                        created_dt = (
                            parsed.astimezone(timezone.utc)
                            if parsed.tzinfo
                            else parsed.replace(tzinfo=timezone.utc)
                        )
                    except Exception:
                        created_dt = obs
                signals.append(
                    DemandSignal(
                        model_name=m["id"],
                        metric="hf_downloads",
                        value=Decimal(str(m["downloads"])),
                        date=created_dt,
                        source=self.source_name,
                        source_url=m["url"],
                    )
                )

            self.metadata.last_successful_fetch = obs
            self.metadata.last_error = None
            self.metadata.records_count = len(recent) + len(trending)
            self.metadata.note = (
                f"{len(recent)} newest uploads + {len(trending)} trending open models from Hub API"
                + (
                    f"; VIDraft daily snapshot {vidraft_summary['date']} via direct resolve."
                    if vidraft_summary
                    else "."
                )
            )
            logger.info(
                f"Hugging Face: {len(recent)} recent drops, {len(trending)} trending models"
            )
            return FetchResult(
                quotes=[],
                metadata=self.metadata,
                demand_signals=signals,
                extra={
                    "recent_drops": recent,
                    "trending_models": trending,
                    "vidraft_summary": vidraft_summary,
                },
                http_status=status_code,
            )
        except Exception as e:
            err = f"Hugging Face fetch failed: {e}"
            logger.error(err)
            self.metadata.last_error = err
            return FetchResult(
                [], self.metadata, error=err, http_status=self.metadata.http_status
            )
