"""
Main pipeline orchestrator.

Runs hourly to:
1. Fetch data from all connectors
2. Validate and normalize
3. Store in DuckDB
4. Compute idle proxy scores
5. Publish static JSON files
6. Send alerts on big changes
"""

import asyncio
import json
import logging
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
import yaml

from monitor.connectors import (
    RentGPUConnector,
    VastAIConnector,
    FreeInferenceConnector,
    HuggingFaceConnector,
    ShadeformConnector,
    AkashConnector,
    IONetConnector,
    SpheronConnector,
    OpenRouterConnector,
    OrnnConnector,
)
from monitor.lib.schema import (
    Quote,
    IdleProxy,
    PipelineRun,
    DataQualityReport,
    SourceMetadata,
)
from monitor.lib.storage import Storage
from monitor.lib.idle_proxy import IdleProxyCalculator


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


class Pipeline:
    """Main pipeline orchestrator."""
    
    def __init__(self, config_path: Optional[Path] = None):
        """
        Initialize pipeline.
        
        Args:
            config_path: Path to config.yaml, or None to use default
        """
        if config_path is None:
            config_path = Path(__file__).parent / "config.yaml"
        
        with open(config_path) as f:
            self.config = yaml.safe_load(f)
        
        self.run_id = str(uuid.uuid4())
        self.started_at = datetime.now(timezone.utc).replace(microsecond=0)
        
        # Initialize storage
        db_path = Path(__file__).parent / "data" / "monitor.db"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        
        history_dir = Path(__file__).parent.parent / "public" / "data" / "idle-compute" / "history"
        
        self.storage = Storage(str(db_path), history_dir)
        
        # Initialize connectors
        # Keyless hourly connectors
        self.connectors = [
            RentGPUConnector(),
            VastAIConnector(),
            ShadeformConnector(),  # Get a free key to stay documented
            AkashConnector(),  # May be blocked by Cloudflare
            IONetConnector(),  # Unofficial
            SpheronConnector(),  # Unofficial
            OpenRouterConnector(),  # Models, providers, endpoints
        ]
        
        # Daily connectors
        self.connectors.extend([
            OrnnConnector(),  # Daily index
            HuggingFaceConnector(),  # Model drops
            FreeInferenceConnector(),  # Utilization reference
        ])
        
        # Initialize idle proxy calculator
        weights = self.config.get("idle_proxy_weights", {})
        confidence_config = self.config.get("confidence", {})
        
        self.proxy_calc = IdleProxyCalculator(
            weights=weights,
            min_sources=confidence_config.get("min_sources", 2),
            min_history_days=confidence_config.get("min_history_days", 7),
        )
    
    async def run(self):
        """Run the full pipeline."""
        logger.info(f"Pipeline run {self.run_id} started")
        
        try:
            # Step 1: Fetch from all connectors
            all_quotes = await self._fetch_all()
            
            # Step 2: Store quotes
            self.storage.upsert_quotes(all_quotes)
            
            # Step 3: Compute idle proxy scores
            proxies = await self._compute_proxies()
            self.storage.upsert_idle_proxy(proxies)
            
            # Step 4: Generate data quality report
            quality_report = self._generate_quality_report(all_quotes)
            
            # Step 5: Publish static JSON files
            await self._publish_outputs(all_quotes, proxies, quality_report)
            
            # Step 6: Check for alerts
            await self._check_alerts(all_quotes, proxies)
            
            # Record successful run
            completed_at = datetime.now(timezone.utc).replace(microsecond=0)
            duration = (completed_at - self.started_at).total_seconds()
            
            run = PipelineRun(
                run_id=self.run_id,
                started_at=self.started_at,
                completed_at=completed_at,
                status="success",
                duration_seconds=duration,
                error_message=None,
                quotes_fetched=len(all_quotes),
                quotes_stored=len(all_quotes),
            )
            self.storage.record_run(run)
            
            logger.info(
                f"Pipeline run {self.run_id} completed successfully in {duration:.1f}s. "
                f"Fetched {len(all_quotes)} quotes, computed {len(proxies)} proxy scores."
            )
            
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
    
    async def _fetch_all(self) -> list[Quote]:
        """Fetch data from all connectors in parallel."""
        logger.info(f"Fetching from {len(self.connectors)} connectors...")
        
        tasks = [connector.fetch(self.run_id) for connector in self.connectors]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        
        all_quotes: list[Quote] = []
        
        for connector, result in zip(self.connectors, results):
            if isinstance(result, Exception):
                logger.error(f"{connector.source_name} failed: {result}")
                continue
            
            if result.success:
                all_quotes.extend(result.quotes)
                logger.info(
                    f"{connector.source_name}: {len(result.quotes)} quotes"
                )
            else:
                logger.warning(
                    f"{connector.source_name}: {result.error}"
                )
        
        return all_quotes
    
    async def _compute_proxies(self) -> list[IdleProxy]:
        """Compute idle proxy scores for all provider/GPU pairs."""
        logger.info("Computing idle proxy scores...")
        
        # Get latest quotes
        latest_quotes = self.storage.get_latest_quotes(hours=1)
        
        # Group by provider/GPU
        grouped: dict[tuple[str, str], list[dict]] = {}
        for quote in latest_quotes:
            key = (quote["provider"], quote["gpu_model"])
            if key not in grouped:
                grouped[key] = []
            grouped[key].append(quote)
        
        proxies: list[IdleProxy] = []
        
        for (provider, gpu_model), quotes in grouped.items():
            # Prepare current data
            current_data = {
                "num_sources": len(set(q["source"] for q in quotes)),
                "in_stock": any(q.get("in_stock") for q in quotes),
                "listings_count": sum(
                    q.get("listings_count", 0) or 0 for q in quotes
                ),
                "price_per_gpu_hour_usd": quotes[0].get("price_per_gpu_hour_usd"),
            }
            
            # TODO: Fetch historical data for comparison
            # For now, use minimal history
            historical_data = {
                "days_available": 1,
                "price_history_7d": [],
                "listings_count_history": [],
            }
            
            try:
                proxy = self.proxy_calc.calculate(
                    provider=provider,
                    gpu_model=gpu_model,
                    current_data=current_data,
                    historical_data=historical_data,
                )
                proxies.append(proxy)
            except Exception as e:
                logger.warning(
                    f"Failed to compute proxy for {provider} {gpu_model}: {e}"
                )
        
        logger.info(f"Computed {len(proxies)} idle proxy scores")
        return proxies
    
    def _generate_quality_report(self, quotes: list[Quote]) -> DataQualityReport:
        """Generate data quality report for this run."""
        total = len(quotes)
        if total == 0:
            return DataQualityReport(
                run_id=self.run_id,
                computed_at=datetime.now(timezone.utc).replace(microsecond=0),
                total_quotes=0,
                unique_providers=0,
                unique_gpus=0,
                provider_gpu_pairs=0,
                null_rate_price=1.0,
                null_rate_in_stock=1.0,
                null_rate_listings=1.0,
                outlier_count=0,
                duplicate_count=0,
                stale_sources=[],
            )
        
        # Count nulls
        price_nulls = sum(1 for q in quotes if q.price_per_gpu_hour_usd is None)
        in_stock_nulls = sum(1 for q in quotes if q.in_stock is None)
        listings_nulls = sum(1 for q in quotes if q.listings_count is None)
        
        # Count unique dimensions
        providers = set(q.provider for q in quotes)
        gpus = set(q.gpu_model for q in quotes)
        pairs = set((q.provider, q.gpu_model) for q in quotes)
        
        return DataQualityReport(
            run_id=self.run_id,
            computed_at=datetime.now(timezone.utc).replace(microsecond=0),
            total_quotes=total,
            unique_providers=len(providers),
            unique_gpus=len(gpus),
            provider_gpu_pairs=len(pairs),
            null_rate_price=price_nulls / total,
            null_rate_in_stock=in_stock_nulls / total,
            null_rate_listings=listings_nulls / total,
            outlier_count=0,  # TODO: Implement outlier detection
            duplicate_count=0,  # Deduped at storage level
            stale_sources=[],  # TODO: Check connector metadata
        )
    
    async def _publish_outputs(
        self,
        quotes: list[Quote],
        proxies: list[IdleProxy],
        quality_report: DataQualityReport,
    ):
        """Publish static JSON files for the site."""
        logger.info("Publishing static JSON files...")
        
        output_dir = Path(__file__).parent.parent / "public" / "data" / "idle-compute"
        output_dir.mkdir(parents=True, exist_ok=True)
        
        # Latest snapshot
        latest = {
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "run_id": self.run_id,
            "quotes": [
                {
                    "provider": q.provider,
                    "gpu_model": q.gpu_model,
                    "price_per_gpu_hour_usd": float(q.price_per_gpu_hour_usd) if q.price_per_gpu_hour_usd else None,
                    "in_stock": q.in_stock,
                    "listings_count": q.listings_count,
                    "source": q.source,
                    "observed_at": q.observed_at_utc.isoformat(),
                }
                for q in quotes
            ],
            "proxy_scores": [
                {
                    "provider": p.provider,
                    "gpu_model": p.gpu_model,
                    "score": float(p.score),
                    "confidence": float(p.confidence),
                    "explanation": p.explanation,
                }
                for p in proxies
            ],
        }
        
        with open(output_dir / "latest.json", "w") as f:
            json.dump(latest, f, indent=2)
        
        # Provider list
        providers = self.storage.get_provider_list()
        with open(output_dir / "providers.json", "w") as f:
            json.dump(providers, f, indent=2)
        
        # Health status
        health = {
            "status": "ok",
            "last_run": datetime.now(timezone.utc).isoformat(),
            "quotes_count": len(quotes),
            "proxies_count": len(proxies),
        }
        with open(output_dir / "health.json", "w") as f:
            json.dump(health, f, indent=2)
        
        # Data quality report
        with open(output_dir / "data-quality.json", "w") as f:
            json.dump(quality_report.model_dump(), f, indent=2, default=str)
        
        logger.info(f"Published files to {output_dir}")
    
    async def _check_alerts(self, quotes: list[Quote], proxies: list[IdleProxy]):
        """Check for alert conditions and send notifications."""
        # TODO: Implement alert logic
        pass


async def main():
    """Main entry point."""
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
