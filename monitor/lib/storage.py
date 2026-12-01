"""
Storage layer using DuckDB for queries and Parquet for daily history.

Tables:
- quotes: GPU rental quotes and availability observations
- indices: transacted daily indices (Ornn OCPI)
- demand_signals: demand indicators
- utilization: observed GPU utilization from FreeInference
- runs: pipeline run metadata
- idle_proxy: computed idle capacity proxy scores (ESTIMATE)
- gaps: explicit coverage gaps
"""

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
import duckdb
from monitor.lib.schema import (
    DataGap,
    DemandSignal,
    IdleProxy,
    IndexValue,
    PipelineRun,
    Quote,
    UtilizationMetric,
)


logger = logging.getLogger(__name__)


QUOTE_COLUMNS = [
    "quote_id",
    "observed_at_utc",
    "source",
    "provider",
    "gpu_model",
    "gpu_count",
    "region",
    "city",
    "country",
    "billing_type",
    "price_per_gpu_hour_usd",
    "currency_original",
    "in_stock",
    "listings_count",
    "total_count",
    "available_count",
    "hired_count",
    "stock_status",
    "unofficial",
    "source_url",
    "source_timestamp",
    "ingest_run_id",
    "raw_payload_hash",
]

PROXY_COLUMNS = [
    "proxy_id",
    "provider",
    "gpu_model",
    "score",
    "confidence",
    "components_json",
    "computed_at",
    "explanation",
]


def _naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Normalize timezone-aware UTC datetimes to naive UTC for DuckDB TIMESTAMP."""
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


class Storage:
    """DuckDB storage with daily Parquet history export."""

    def __init__(self, db_path: str = ":memory:", history_dir: Optional[Path] = None):
        self.db_path = db_path
        self.history_dir = history_dir
        self.conn = duckdb.connect(db_path)

        if history_dir:
            history_dir.mkdir(parents=True, exist_ok=True)

        self._create_tables()

    def _table_columns(self, table_name: str) -> set[str]:
        rows = self.conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = ?",
            [table_name],
        ).fetchall()
        return {r[0] for r in rows}

    def _table_column_types(self, table_name: str) -> dict[str, str]:
        rows = self.conn.execute(
            "SELECT column_name, data_type FROM information_schema.columns WHERE table_name = ?",
            [table_name],
        ).fetchall()
        return {r[0]: str(r[1]).upper() for r in rows}

    def _create_tables(self):
        """Create or upgrade schema tables."""
        existing_quote_cols = self._table_columns("quotes")
        if existing_quote_cols and not set(QUOTE_COLUMNS).issubset(existing_quote_cols):
            logger.info("Upgrading quotes table schema in DuckDB")
            self.conn.execute("DROP TABLE quotes")

        for tbl, col in (
            ("indices", "value"),
            ("demand_signals", "value"),
            ("idle_proxy", "score"),
        ):
            col_types = self._table_column_types(tbl)
            if col in col_types and col_types[col] != "DOUBLE":
                logger.info(f"Upgrading {tbl}.{col} from {col_types[col]} to DOUBLE")
                self.conn.execute(f"DROP TABLE {tbl}")

        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS quotes (
                quote_id VARCHAR PRIMARY KEY,
                observed_at_utc TIMESTAMP NOT NULL,
                source VARCHAR NOT NULL,
                provider VARCHAR NOT NULL,
                gpu_model VARCHAR NOT NULL,
                gpu_count INTEGER NOT NULL,
                region VARCHAR,
                city VARCHAR,
                country VARCHAR,
                billing_type VARCHAR NOT NULL,
                price_per_gpu_hour_usd DOUBLE,
                currency_original VARCHAR NOT NULL,
                in_stock BOOLEAN,
                listings_count INTEGER,
                total_count INTEGER,
                available_count INTEGER,
                hired_count INTEGER,
                stock_status VARCHAR,
                unofficial BOOLEAN NOT NULL,
                source_url VARCHAR NOT NULL,
                source_timestamp TIMESTAMP,
                ingest_run_id VARCHAR NOT NULL,
                raw_payload_hash VARCHAR NOT NULL
            )
            """
        )

        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_quotes_dedup
            ON quotes(source, provider, gpu_model, observed_at_utc)
            """
        )

        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS indices (
                series VARCHAR NOT NULL,
                value DOUBLE NOT NULL,
                date TIMESTAMP NOT NULL,
                gpu_model VARCHAR,
                unit VARCHAR NOT NULL,
                source_url VARCHAR NOT NULL,
                PRIMARY KEY (series, date)
            )
            """
        )

        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS demand_signals (
                model_name VARCHAR NOT NULL,
                metric VARCHAR NOT NULL,
                value DOUBLE NOT NULL,
                date TIMESTAMP NOT NULL,
                source VARCHAR NOT NULL,
                source_url VARCHAR NOT NULL,
                PRIMARY KEY (model_name, metric, date)
            )
            """
        )

        existing_util_cols = self._table_columns("utilization")
        if existing_util_cols and "node_id" not in existing_util_cols:
            logger.info("Upgrading utilization table schema in DuckDB")
            self.conn.execute("DROP TABLE utilization")

        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS utilization (
                fleet VARCHAR NOT NULL,
                node_id VARCHAR NOT NULL,
                gpu_model VARCHAR,
                metric VARCHAR NOT NULL,
                value DOUBLE NOT NULL,
                timestamp TIMESTAMP NOT NULL,
                source_url VARCHAR NOT NULL,
                PRIMARY KEY (fleet, node_id, metric, timestamp)
            )
            """
        )

        self.conn.execute(
            """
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
            """
        )

        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS idle_proxy (
                proxy_id VARCHAR PRIMARY KEY,
                provider VARCHAR NOT NULL,
                gpu_model VARCHAR NOT NULL,
                score DOUBLE NOT NULL,
                confidence DOUBLE NOT NULL,
                components_json VARCHAR NOT NULL,
                computed_at TIMESTAMP NOT NULL,
                explanation VARCHAR
            )
            """
        )

        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_proxy_lookup
            ON idle_proxy(provider, gpu_model, computed_at)
            """
        )

        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS gaps (
                source VARCHAR NOT NULL,
                provider VARCHAR NOT NULL,
                gpu_model VARCHAR NOT NULL,
                reason VARCHAR NOT NULL,
                observed_at TIMESTAMP NOT NULL
            )
            """
        )

        logger.info(f"Storage initialized: {self.db_path}")

    def upsert_quotes(self, quotes: list[Quote]) -> int:
        """
        Insert or update quotes, deduplicating on quote.key.

        Returns number of duplicate quotes collapsed before insert.
        """
        if not quotes:
            return 0

        deduped: dict[str, dict] = {}
        duplicates = 0
        for q in quotes:
            qid = q.key
            q.quote_id = qid
            if qid in deduped:
                duplicates += 1
                # Keep the cheaper priced quote when duplicate keys appear in the same hour
                prev_price = deduped[qid]["price_per_gpu_hour_usd"]
                cur_price = (
                    float(q.price_per_gpu_hour_usd)
                    if q.price_per_gpu_hour_usd is not None
                    else None
                )
                if prev_price is not None and (cur_price is None or cur_price >= prev_price):
                    continue
            deduped[qid] = {
                "quote_id": qid,
                "observed_at_utc": _naive_utc(q.observed_at_utc),
                "source": q.source,
                "provider": q.provider,
                "gpu_model": q.gpu_model,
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
                "unofficial": q.unofficial,
                "source_url": q.source_url,
                "source_timestamp": _naive_utc(q.source_timestamp),
                "ingest_run_id": q.ingest_run_id,
                "raw_payload_hash": q.raw_payload_hash,
            }

        rows = list(deduped.values())
        col_list = ", ".join(QUOTE_COLUMNS)
        placeholders = ", ".join(["?"] * len(QUOTE_COLUMNS))
        tuples = [tuple(r[c] for c in QUOTE_COLUMNS) for r in rows]
        self.conn.executemany(
            f"INSERT OR REPLACE INTO quotes ({col_list}) VALUES ({placeholders})",
            tuples,
        )
        logger.info(f"Upserted {len(rows)} quotes ({duplicates} duplicates collapsed)")
        return duplicates

    def upsert_indices(self, indices: list[IndexValue]):
        """Insert or update transacted index series rows."""
        if not indices:
            return
        deduped: dict[tuple[str, datetime], IndexValue] = {}
        for idx in indices:
            dt = _naive_utc(idx.date)
            assert dt is not None
            deduped[(idx.series, dt)] = idx
        for (series, dt), idx in deduped.items():
            self.conn.execute(
                """
                INSERT OR REPLACE INTO indices (series, value, date, gpu_model, unit, source_url)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [series, float(idx.value), dt, idx.gpu_model, idx.unit, idx.source_url],
            )
        logger.info(f"Upserted {len(deduped)} index values")

    def upsert_utilization(self, metrics: list[UtilizationMetric]):
        """Insert or update FreeInference utilization records."""
        if not metrics:
            return
        deduped: dict[tuple[str, str, str, datetime], UtilizationMetric] = {}
        for m in metrics:
            dt = _naive_utc(m.timestamp)
            assert dt is not None
            node = m.node_id or "fleet"
            deduped[(m.fleet, node, m.metric, dt)] = m
        for (fleet, node, metric_name, dt), m in deduped.items():
            self.conn.execute(
                """
                INSERT OR REPLACE INTO utilization
                (fleet, node_id, gpu_model, metric, value, timestamp, source_url)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [fleet, node, m.gpu_model, metric_name, float(m.value), dt, m.source_url],
            )
        logger.info(f"Upserted {len(deduped)} utilization metrics")

    def upsert_demand_signals(self, signals: list[DemandSignal]):
        """Insert or update demand signal records."""
        if not signals:
            return
        deduped: dict[tuple[str, str, datetime], DemandSignal] = {}
        for s in signals:
            dt = _naive_utc(s.date)
            assert dt is not None
            deduped[(s.model_name, s.metric, dt)] = s
        for (model_name, metric, dt), s in deduped.items():
            self.conn.execute(
                """
                INSERT OR REPLACE INTO demand_signals
                (model_name, metric, value, date, source, source_url)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [model_name, metric, float(s.value), dt, s.source, s.source_url],
            )
        logger.info(f"Upserted {len(deduped)} demand signals")

    def upsert_idle_proxy(self, proxies: list[IdleProxy]):
        """Insert or update computed idle proxy scores."""
        if not proxies:
            return

        deduped: dict[str, dict] = {}
        for p in proxies:
            hour = p.computed_at.replace(minute=0, second=0, microsecond=0)
            pid = f"{p.provider}|{p.gpu_model}|{hour.isoformat()}"
            p.proxy_id = pid
            deduped[pid] = {
                "proxy_id": pid,
                "provider": p.provider,
                "gpu_model": p.gpu_model,
                "score": float(p.score),
                "confidence": float(p.confidence),
                "components_json": p.components_json,
                "computed_at": _naive_utc(p.computed_at),
                "explanation": p.explanation,
            }

        col_list = ", ".join(PROXY_COLUMNS)
        placeholders = ", ".join(["?"] * len(PROXY_COLUMNS))
        tuples = [tuple(r[c] for c in PROXY_COLUMNS) for r in deduped.values()]
        self.conn.executemany(
            f"INSERT OR REPLACE INTO idle_proxy ({col_list}) VALUES ({placeholders})",
            tuples,
        )
        logger.info(f"Upserted {len(deduped)} idle proxy scores")

    def record_run(self, run: PipelineRun):
        """Record a pipeline execution."""
        self.conn.execute(
            """
            INSERT OR REPLACE INTO runs
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                run.run_id,
                _naive_utc(run.started_at),
                _naive_utc(run.completed_at),
                run.status,
                run.duration_seconds,
                run.error_message,
                run.quotes_fetched,
                run.quotes_stored,
            ],
        )

    def record_gaps(self, gaps: list[DataGap]):
        """Record explicit data gaps."""
        if not gaps:
            return
        tuples = [
            (g.source, g.provider, g.gpu_model, g.reason, _naive_utc(g.observed_at))
            for g in gaps
        ]
        self.conn.executemany(
            "INSERT INTO gaps (source, provider, gpu_model, reason, observed_at) "
            "VALUES (?, ?, ?, ?, ?)",
            tuples,
        )
        logger.info(f"Recorded {len(gaps)} data gaps")

    def get_latest_quotes(self, hours: int = 24) -> list[dict]:
        """Get quotes observed within the last N hours."""
        cutoff = _naive_utc(datetime.now(timezone.utc) - timedelta(hours=hours))
        result = self.conn.execute(
            """
            SELECT *
            FROM quotes
            WHERE observed_at_utc >= ?
            ORDER BY observed_at_utc DESC
            """,
            [cutoff],
        ).fetchall()

        columns = [desc[0] for desc in self.conn.description]
        return [dict(zip(columns, row)) for row in result]

    def get_quote_history(
        self, provider: str, gpu_model: str, days: int = 30
    ) -> list[dict]:
        """Get historical quotes for one provider/GPU pair."""
        cutoff = _naive_utc(datetime.now(timezone.utc) - timedelta(days=days))
        result = self.conn.execute(
            """
            SELECT *
            FROM quotes
            WHERE provider = ?
              AND gpu_model = ?
              AND observed_at_utc >= ?
            ORDER BY observed_at_utc ASC
            """,
            [provider, gpu_model, cutoff],
        ).fetchall()
        columns = [desc[0] for desc in self.conn.description]
        return [dict(zip(columns, row)) for row in result]

    def get_latest_proxies(self) -> list[dict]:
        """Get latest idle proxy scores."""
        result = self.conn.execute(
            """
            SELECT *
            FROM idle_proxy
            WHERE computed_at = (SELECT MAX(computed_at) FROM idle_proxy)
            ORDER BY gpu_model, provider
            """
        ).fetchall()

        columns = [desc[0] for desc in self.conn.description]
        return [dict(zip(columns, row)) for row in result]

    def get_provider_list(self) -> list[dict]:
        """Get unique providers with quote counts and GPU models."""
        result = self.conn.execute(
            """
            SELECT
                provider,
                COUNT(*) as quote_count,
                MAX(observed_at_utc) as last_seen,
                COUNT(DISTINCT gpu_model) as gpu_models,
                COUNT(DISTINCT source) as sources_count
            FROM quotes
            GROUP BY provider
            ORDER BY provider
            """
        ).fetchall()

        return [
            {
                "provider": row[0],
                "quote_count": row[1],
                "last_seen": row[2].isoformat() + "Z" if row[2] else None,
                "gpu_models": row[3],
                "sources_count": row[4],
            }
            for row in result
        ]

    def export_to_parquet(self, table_name: str, output_path: Path):
        """Export a table to compressed Parquet."""
        allowed_tables = {
            "quotes",
            "indices",
            "demand_signals",
            "utilization",
            "runs",
            "idle_proxy",
            "gaps",
        }
        if table_name not in allowed_tables:
            raise ValueError(f"Unsupported table for export: {table_name}")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        escaped = str(output_path).replace("'", "''")
        self.conn.execute(
            f"COPY (SELECT * FROM {table_name}) TO '{escaped}' (FORMAT PARQUET, COMPRESSION ZSTD)"
        )
        logger.info(f"Exported {table_name} to {output_path}")

    def close(self):
        """Close the DuckDB connection."""
        self.conn.close()
