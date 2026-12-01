"""Hourly GPU idle compute pipeline.

Fetches each connector, stores quotes, computes the idle proxy, and writes
public/data/idle-compute JSON. A connector that fails is logged. It does not
erase the sources that succeeded, and it does not invent their rows.
"""

import asyncio
import logging
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import yaml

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
    extra_probes,
)
from monitor.lib.publish import compute_proxies, publish_snapshot
from monitor.lib.schema import PipelineRun
from monitor.lib.storage import Storage

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


def default_connectors():
    return [
        ShadeformConnector(api_key=os.environ.get("SHADEFORM_API_KEY")),
        VastAIConnector(),
        RunPodConnector(),
        IONetConnector(),
        SpheronConnector(),
        AkashConnector(),
        OpenRouterConnector(),
        OrnnConnector(),
        HuggingFaceConnector(),
        VerdaConnector(),
        EpochConnector(),
        RentGPUConnector(),
        FreeInferenceConnector(),
        *extra_probes(),
    ]


class Pipeline:
    def __init__(
        self,
        config_path: Optional[Path] = None,
        connectors=None,
        output_dir: Optional[Path] = None,
        db_path: Optional[str] = None,
    ):
        if config_path is None:
            config_path = Path(__file__).parent / "config.yaml"
        with open(config_path) as handle:
            self.config = yaml.safe_load(handle)

        self.run_id = str(uuid.uuid4())
        self.started_at = datetime.now(timezone.utc).replace(microsecond=0)
        self.connectors = connectors if connectors is not None else default_connectors()

        if db_path is None:
            db_file = Path(__file__).parent / "data" / "monitor.db"
            db_file.parent.mkdir(parents=True, exist_ok=True)
            db_path = str(db_file)
        if output_dir is None:
            output_dir = Path(__file__).parent.parent / "public" / "data" / "idle-compute"
        self.output_dir = output_dir
        self.storage = Storage(db_path)

    async def run(self):
        logger.info("Pipeline run %s started", self.run_id)
        results = []
        try:
            results = await self._fetch_all()
            quotes = [quote for result in results if result.success for quote in result.quotes]
            self.storage.upsert_quotes(quotes)
            rows = [row for result in results for row in (result.rows or [])]
            weights = self.config.get("idle_proxy_weights", {})
            confidence = self.config.get("confidence", {})
            proxies = compute_proxies(
                rows,
                weights,
                confidence.get("min_sources", 2),
                confidence.get("min_history_days", 7),
            )
            self.storage.upsert_idle_proxy(proxies)
            publish_snapshot(
                output_dir=self.output_dir,
                run_id=self.run_id,
                fetched_at=self.started_at,
                results=results,
                proxies=proxies,
            )
            ok = sum(1 for result in results if result.success)
            failed = len(results) - ok
            status = "success" if failed == 0 else "partial" if ok else "failed"
            self._record(status, len(quotes), None)
            logger.info(
                "Pipeline %s %s. %s sources ok, %s failed, %s quotes, %s proxy rows.",
                self.run_id,
                status,
                ok,
                failed,
                len(quotes),
                len(proxies),
            )
            for result in results:
                if result.success:
                    logger.info("OK %s http=%s rows=%s", result.metadata.source, result.http_status, len(result.rows))
                else:
                    logger.warning(
                        "FAIL %s http=%s %s | %s",
                        result.metadata.source,
                        result.http_status,
                        result.error,
                        (result.evidence or "")[:240],
                    )
        except Exception as exc:
            logger.error("Pipeline run %s failed: %s", self.run_id, exc, exc_info=True)
            self._record("failed", 0, str(exc))
            raise
        finally:
            self.storage.close()

    async def _fetch_all(self):
        tasks = [connector.fetch(self.run_id) for connector in self.connectors]
        fetched = await asyncio.gather(*tasks, return_exceptions=True)
        results = []
        for connector, result in zip(self.connectors, fetched):
            if isinstance(result, Exception):
                logger.error("%s raised %s", connector.source_name, result)
                from monitor.connectors.base import fail_result
                results.append(fail_result(connector, None, f"{type(result).__name__}: {result}", str(result)))
            else:
                results.append(result)
        return results

    def _record(self, status: str, quotes: int, error: Optional[str]):
        completed = datetime.now(timezone.utc).replace(microsecond=0)
        duration = (completed - self.started_at).total_seconds()
        try:
            self.storage.record_run(PipelineRun(
                run_id=self.run_id,
                started_at=self.started_at,
                completed_at=completed,
                status=status,
                duration_seconds=duration,
                error_message=error,
                quotes_fetched=quotes,
                quotes_stored=quotes,
            ))
        except Exception as exc:
            logger.warning("Could not record pipeline run: %s", exc)


async def main():
    pipeline = Pipeline()
    await pipeline.run()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Pipeline interrupted")
        sys.exit(0)
    except Exception as exc:
        logger.error("Pipeline failed: %s", exc, exc_info=True)
        sys.exit(1)
