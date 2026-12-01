"""
FastAPI service for GPU Idle Compute Monitor.

Self-hosting option for the monitor. The live site uses static JSON files,
but this API can be self-hosted for custom deployments.
"""

import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from monitor.lib.storage import Storage


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


# Initialize FastAPI app
app = FastAPI(
    title="GPU Idle Compute Monitor API",
    description="Hourly GPU availability, pricing, and idle capacity proxy scores",
    version="1.0.0",
)

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Initialize storage
db_path = Path(__file__).parent.parent / "data" / "monitor.db"
storage = Storage(str(db_path))


@app.get("/health")
async def health():
    """
    Health check endpoint.
    
    Returns:
        Health status and basic metrics
    """
    try:
        # Check if we can query the database
        quotes = storage.get_latest_quotes(hours=1)
        
        return {
            "status": "ok",
            "timestamp": datetime.utcnow().isoformat(),
            "recent_quotes": len(quotes),
        }
    except Exception as e:
        logger.error(f"Health check failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/latest")
async def get_latest(
    provider: Optional[str] = None,
    gpu_model: Optional[str] = None,
    hours: int = Query(default=24, ge=1, le=168),
):
    """
    Get latest quotes and proxy scores.
    
    Args:
        provider: Filter by provider (optional)
        gpu_model: Filter by GPU model (optional)
        hours: Look back N hours (default 24, max 168)
    
    Returns:
        Latest quotes and idle proxy scores
    """
    try:
        # Get quotes
        quotes = storage.get_latest_quotes(hours=hours)
        
        # Filter if requested
        if provider:
            quotes = [q for q in quotes if q["provider"] == provider]
        if gpu_model:
            quotes = [q for q in quotes if q["gpu_model"] == gpu_model]
        
        # Get proxy scores
        proxies = storage.get_latest_proxies()
        
        # Filter proxies
        if provider:
            proxies = [p for p in proxies if p["provider"] == provider]
        if gpu_model:
            proxies = [p for p in proxies if p["gpu_model"] == gpu_model]
        
        return {
            "fetched_at": datetime.utcnow().isoformat(),
            "hours": hours,
            "filters": {
                "provider": provider,
                "gpu_model": gpu_model,
            },
            "quotes": quotes,
            "proxy_scores": proxies,
        }
    except Exception as e:
        logger.error(f"Failed to get latest: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/history")
async def get_history(
    provider: str,
    gpu_model: str,
    hours: int = Query(default=168, ge=1, le=720),
):
    """
    Get historical data for a specific provider/GPU pair.
    
    Args:
        provider: Provider name (required)
        gpu_model: GPU model (required)
        hours: Look back N hours (default 168 = 7 days, max 720 = 30 days)
    
    Returns:
        Time series of quotes
    """
    try:
        cutoff = datetime.utcnow() - timedelta(hours=hours)
        
        result = storage.conn.execute("""
            SELECT *
            FROM quotes
            WHERE provider = ?
              AND gpu_model = ?
              AND observed_at_utc >= ?
            ORDER BY observed_at_utc ASC
        """, [provider, gpu_model, cutoff]).fetchall()
        
        columns = [desc[0] for desc in storage.conn.description]
        rows = [dict(zip(columns, row)) for row in result]
        
        return {
            "provider": provider,
            "gpu_model": gpu_model,
            "hours": hours,
            "count": len(rows),
            "history": rows,
        }
    except Exception as e:
        logger.error(f"Failed to get history: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/providers")
async def get_providers():
    """
    Get list of all providers with metadata.
    
    Returns:
        List of providers with quote counts and last seen timestamps
    """
    try:
        providers = storage.get_provider_list()
        
        return {
            "count": len(providers),
            "providers": providers,
        }
    except Exception as e:
        logger.error(f"Failed to get providers: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/")
async def root():
    """API root endpoint."""
    return {
        "name": "GPU Idle Compute Monitor API",
        "version": "1.0.0",
        "endpoints": [
            "/health",
            "/latest",
            "/history",
            "/providers",
        ],
        "docs": "/docs",
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
