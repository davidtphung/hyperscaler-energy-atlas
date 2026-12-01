"""
Storage layer using DuckDB for queries and Parquet for history.

Schema:
- quotes: main table of price quotes
- indices: market index values
- demand_signals: demand indicators
- utilization: ground-truth utilization from FreeInference
- runs: pipeline run metadata
- idle_proxy: computed proxy scores
"""

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
import duckdb
import polars as pl
from monitor.lib.schema import (
    Quote,
    IndexValue,
    DemandSignal,
    UtilizationMetric,
    IdleProxy,
    PipelineRun,
    DataGap,
)


logger = logging.getLogger(__name__)


def _as_naive_utc(value):
    if value is None:
        return None
    if isinstance(value, datetime) and value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _quote_row(quote: Quote) -> dict:
    billing = quote.billing_type.value if hasattr(quote.billing_type, "value") else str(quote.billing_type)
    price = quote.price_per_gpu_hour_usd
    return {
        "quote_id": quote.quote_id,
        "observed_at_utc": _as_naive_utc(quote.observed_at_utc),
        "source": quote.source,
        "provider": quote.provider,
        "gpu_model": quote.gpu_model,
        "gpu_count": quote.gpu_count,
        "region": quote.region,
        "billing_type": billing,
        "price_per_gpu_hour_usd": float(price) if price is not None else None,
        "currency_original": quote.currency_original,
        "in_stock": quote.in_stock,
        "listings_count": quote.listings_count,
        "source_url": quote.source_url,
        "source_timestamp": _as_naive_utc(quote.source_timestamp),
        "ingest_run_id": quote.ingest_run_id,
        "raw_payload_hash": quote.raw_payload_hash,
    }


class Storage:
    """DuckDB storage with Parquet history."""
    
    def __init__(self, db_path: str = ":memory:", history_dir: Optional[Path] = None):
        """
        Initialize storage.
        
        Args:
            db_path: DuckDB database path (:memory: for in-memory)
            history_dir: Directory for Parquet history files
        """
        self.db_path = db_path
        self.history_dir = history_dir
        self.conn = duckdb.connect(db_path)
        
        if history_dir:
            history_dir.mkdir(parents=True, exist_ok=True)
        
        self._create_tables()
    
    def _create_tables(self):
        """Create tables if they don't exist."""
        
        # Quotes table
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS quotes (
                quote_id VARCHAR PRIMARY KEY,
                observed_at_utc TIMESTAMP NOT NULL,
                source VARCHAR NOT NULL,
                provider VARCHAR NOT NULL,
                gpu_model VARCHAR NOT NULL,
                gpu_count INTEGER NOT NULL,
                region VARCHAR,
                billing_type VARCHAR NOT NULL,
                price_per_gpu_hour_usd DECIMAL(10, 4),
                currency_original VARCHAR NOT NULL,
                in_stock BOOLEAN,
                listings_count INTEGER,
                source_url VARCHAR NOT NULL,
                source_timestamp TIMESTAMP,
                ingest_run_id VARCHAR NOT NULL,
                raw_payload_hash VARCHAR NOT NULL
            )
        """)
        
        # Create index for deduplication
        self.conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_quotes_dedup 
            ON quotes(source, provider, gpu_model, observed_at_utc)
        """)
        
        # Indices table
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS indices (
                series VARCHAR NOT NULL,
                value DECIMAL(10, 4) NOT NULL,
                date TIMESTAMP NOT NULL,
                gpu_model VARCHAR,
                unit VARCHAR NOT NULL,
                source_url VARCHAR NOT NULL,
                PRIMARY KEY (series, date)
            )
        """)
        
        # Demand signals table
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS demand_signals (
                model_name VARCHAR NOT NULL,
                metric VARCHAR NOT NULL,
                value DECIMAL(10, 4) NOT NULL,
                date TIMESTAMP NOT NULL,
                source VARCHAR NOT NULL,
                source_url VARCHAR NOT NULL,
                PRIMARY KEY (model_name, metric, date)
            )
        """)
        
        # Utilization table
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS utilization (
                fleet VARCHAR NOT NULL,
                metric VARCHAR NOT NULL,
                value DECIMAL(10, 4) NOT NULL,
                timestamp TIMESTAMP NOT NULL,
                source_url VARCHAR NOT NULL,
                PRIMARY KEY (fleet, metric, timestamp)
            )
        """)
        
        # Pipeline runs table
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS runs (
                run_id VARCHAR PRIMARY KEY,
                started_at TIMESTAMP NOT NULL,
                completed_at TIMESTAMP,
                status VARCHAR NOT NULL,
                duration_seconds DOUBLE,
                error_message VARCHAR,
                quotes_fetched INTEGER NOT NULL,
                quotes_stored INTEGER NOT NULL
            )
        """)
        
        # Idle proxy table
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS idle_proxy (
                proxy_id VARCHAR PRIMARY KEY,
                provider VARCHAR NOT NULL,
                gpu_model VARCHAR NOT NULL,
                score DECIMAL(5, 2) NOT NULL,
                confidence DECIMAL(3, 2) NOT NULL,
                components_json VARCHAR NOT NULL,
                computed_at TIMESTAMP NOT NULL,
                explanation VARCHAR
            )
        """)
        
        self.conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_proxy_lookup
            ON idle_proxy(provider, gpu_model, computed_at)
        """)
        
        # Data gaps table
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS gaps (
                source VARCHAR NOT NULL,
                provider VARCHAR NOT NULL,
                gpu_model VARCHAR NOT NULL,
                reason VARCHAR NOT NULL,
                observed_at TIMESTAMP NOT NULL
            )
        """)
        
        logger.info(f"Storage initialized: {self.db_path}")
    
    def upsert_quotes(self, quotes: list[Quote]):
        """
        Insert or update quotes. Dedupe on (source, provider, gpu, hour).
        """
        if not quotes:
            return
        
        rows = []
        seen = set()
        for q in quotes:
            if not q.quote_id:
                hour = q.observed_at_utc.replace(minute=0, second=0, microsecond=0)
                region = q.region or ""
                billing = q.billing_type.value if hasattr(q.billing_type, "value") else str(q.billing_type)
                q.quote_id = f"{q.source}|{q.provider}|{q.gpu_model}|{q.gpu_count}|{region}|{billing}|{hour.isoformat()}"
            if q.quote_id in seen:
                continue
            seen.add(q.quote_id)
            rows.append(_quote_row(q))
        df = pl.DataFrame(rows)
        
        # Register as temp table
        self.conn.register("temp_quotes", df)
        
        # Upsert by deleting existing and inserting new
        self.conn.execute("""
            DELETE FROM quotes
            WHERE quote_id IN (SELECT quote_id FROM temp_quotes)
        """)
        
        self.conn.execute("""
            INSERT INTO quotes (
                quote_id, observed_at_utc, source, provider, gpu_model, gpu_count,
                region, billing_type, price_per_gpu_hour_usd, currency_original,
                in_stock, listings_count, source_url, source_timestamp,
                ingest_run_id, raw_payload_hash
            )
            SELECT
                quote_id, observed_at_utc, source, provider, gpu_model, gpu_count,
                region, billing_type, price_per_gpu_hour_usd, currency_original,
                in_stock, listings_count, source_url, source_timestamp,
                ingest_run_id, raw_payload_hash
            FROM temp_quotes
        """)
        
        self.conn.unregister("temp_quotes")
        logger.info(f"Upserted {len(quotes)} quotes")
    
    def upsert_idle_proxy(self, proxies: list[IdleProxy]):
        """Insert or update idle proxy scores."""
        if not proxies:
            return
        
        # Add proxy_id
        for p in proxies:
            hour = p.computed_at.replace(minute=0, second=0, microsecond=0)
            p.proxy_id = f"{p.provider}|{p.gpu_model}|{hour.isoformat()}"  # type: ignore
        
        rows = []
        for p in proxies:
            row = p.model_dump()
            row["score"] = float(row["score"])
            row["confidence"] = float(row["confidence"])
            row["computed_at"] = _as_naive_utc(row["computed_at"])
            rows.append(row)
        df = pl.DataFrame(rows)
        self.conn.register("temp_proxy", df)
        
        # Delete existing and insert new
        self.conn.execute("""
            DELETE FROM idle_proxy
            WHERE proxy_id IN (SELECT proxy_id FROM temp_proxy)
        """)
        
        self.conn.execute("""
            INSERT INTO idle_proxy
            SELECT * FROM temp_proxy
        """)
        
        self.conn.unregister("temp_proxy")
        logger.info(f"Upserted {len(proxies)} idle proxy scores")
    
    def record_run(self, run: PipelineRun):
        """Record a pipeline run."""
        self.conn.execute("""
            INSERT OR REPLACE INTO runs
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, [
            run.run_id,
            run.started_at,
            run.completed_at,
            run.status,
            run.duration_seconds,
            run.error_message,
            run.quotes_fetched,
            run.quotes_stored,
        ])
    
    def record_gaps(self, gaps: list[DataGap]):
        """Record data gaps."""
        if not gaps:
            return
        
        rows = [g.model_dump() for g in gaps]
        df = pl.DataFrame(rows)
        self.conn.register("temp_gaps", df)
        
        self.conn.execute("""
            INSERT INTO gaps
            SELECT * FROM temp_gaps
        """)
        
        self.conn.unregister("temp_gaps")
        logger.info(f"Recorded {len(gaps)} data gaps")
    
    def get_latest_quotes(self, hours: int = 24) -> list[dict]:
        """Get latest quotes within the last N hours."""
        cutoff = datetime.utcnow() - timedelta(hours=hours)
        result = self.conn.execute("""
            SELECT *
            FROM quotes
            WHERE observed_at_utc >= ?
            ORDER BY observed_at_utc DESC
        """, [cutoff]).fetchall()
        
        columns = [desc[0] for desc in self.conn.description]
        return [dict(zip(columns, row)) for row in result]
    
    def get_latest_proxies(self) -> list[dict]:
        """Get latest idle proxy scores."""
        result = self.conn.execute("""
            SELECT *
            FROM idle_proxy
            WHERE computed_at = (SELECT MAX(computed_at) FROM idle_proxy)
            ORDER BY provider, gpu_model
        """).fetchall()
        
        columns = [desc[0] for desc in self.conn.description]
        return [dict(zip(columns, row)) for row in result]
    
    def get_provider_list(self) -> list[dict]:
        """Get unique providers with quote counts."""
        result = self.conn.execute("""
            SELECT
                provider,
                COUNT(*) as quote_count,
                MAX(observed_at_utc) as last_seen,
                COUNT(DISTINCT gpu_model) as gpu_models
            FROM quotes
            GROUP BY provider
            ORDER BY provider
        """).fetchall()
        
        return [
            {
                "provider": row[0],
                "quote_count": row[1],
                "last_seen": row[2].isoformat() if row[2] else None,
                "gpu_models": row[3],
            }
            for row in result
        ]
    
    def export_to_parquet(self, table_name: str, output_path: Path):
        """Export a table to Parquet."""
        self.conn.execute(f"""
            COPY (SELECT * FROM {table_name})
            TO '{output_path}'
            (FORMAT PARQUET, COMPRESSION ZSTD)
        """)
        logger.info(f"Exported {table_name} to {output_path}")
    
    def close(self):
        """Close the database connection."""
        self.conn.close()
