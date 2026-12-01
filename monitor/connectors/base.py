"""
Base connector interface for GPU price data sources.

All connectors must inherit from BaseConnector and implement fetch().
"""

import hashlib
import logging
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Optional
import httpx
from monitor.lib.schema import Quote, SourceMetadata


logger = logging.getLogger(__name__)


class FetchResult:
    """Result of a connector fetch operation."""
    
    def __init__(
        self,
        quotes: list[Quote],
        metadata: SourceMetadata,
        error: Optional[str] = None,
    ):
        self.quotes = quotes
        self.metadata = metadata
        self.error = error
        self.success = error is None
    
    def __repr__(self) -> str:
        status = "success" if self.success else f"error: {self.error}"
        return f"<FetchResult {self.metadata.source}: {len(self.quotes)} quotes, {status}>"


class BaseConnector(ABC):
    """
    Base class for all data source connectors.
    
    Responsibilities:
    - Check robots.txt (for scrapers)
    - Respect rate limits
    - Retry with exponential backoff
    - Return normalized Quote objects
    - Return None for fields that don't exist (no invented data)
    """
    
    def __init__(
        self,
        source_name: str,
        source_url: str,
        method: str,  # 'api' | 'scrape' | 'dataset'
        cadence: str,
        tos_status: str,
        rate_limit_per_minute: int = 30,
        timeout_seconds: int = 30,
        max_retries: int = 2,  # Reduced for faster failures
    ):
        self.source_name = source_name
        self.source_url = source_url
        self.method = method
        self.cadence = cadence
        self.tos_status = tos_status
        self.rate_limit_per_minute = rate_limit_per_minute
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        
        self.metadata = SourceMetadata(
            source=source_name,
            method=method,
            url=source_url,
            cadence=cadence,
            tos_status=tos_status,
        )
    
    @abstractmethod
    async def fetch(self, run_id: str) -> FetchResult:
        """
        Fetch and normalize data from this source.
        
        Args:
            run_id: UUID of the current pipeline run
        
        Returns:
            FetchResult with quotes and metadata
        """
        pass
    
    async def _get_json(self, url: str, headers: Optional[dict] = None) -> dict:
        """
        HTTP GET returning JSON.
        Includes retry logic and user-agent.
        """
        if headers is None:
            headers = {}
        headers["User-Agent"] = (
            "hypergrid-atlas/1.0 (+https://hypergrid.davidtphung.com; "
            "public GPU price monitoring)"
        )
        
        attempt = 0
        last_error = None
        
        while attempt < self.max_retries:
            try:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    response = await client.get(url, headers=headers)
                    response.raise_for_status()
                    return response.json()
            except (httpx.HTTPError, httpx.TimeoutException) as e:
                last_error = e
                attempt += 1
                if attempt < self.max_retries:
                    wait = 2 ** attempt  # Exponential backoff
                    logger.warning(
                        f"{self.source_name}: Attempt {attempt} failed, "
                        f"retrying in {wait}s: {e}"
                    )
                    import asyncio
                    await asyncio.sleep(wait)
        
        raise Exception(
            f"{self.source_name}: All {self.max_retries} attempts failed. "
            f"Last error: {last_error}"
        )
    
    async def _get_html(self, url: str, headers: Optional[dict] = None) -> str:
        """HTTP GET returning HTML. Includes retry logic."""
        if headers is None:
            headers = {}
        headers["User-Agent"] = (
            "hypergrid-atlas/1.0 (+https://hypergrid.davidtphung.com; "
            "public GPU price monitoring)"
        )
        
        attempt = 0
        last_error = None
        
        while attempt < self.max_retries:
            try:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    response = await client.get(url, headers=headers)
                    response.raise_for_status()
                    return response.text
            except (httpx.HTTPError, httpx.TimeoutException) as e:
                last_error = e
                attempt += 1
                if attempt < self.max_retries:
                    wait = 2 ** attempt
                    logger.warning(
                        f"{self.source_name}: Attempt {attempt} failed, "
                        f"retrying in {wait}s: {e}"
                    )
                    import asyncio
                    await asyncio.sleep(wait)
        
        raise Exception(
            f"{self.source_name}: All {self.max_retries} attempts failed. "
            f"Last error: {last_error}"
        )
    
    def _hash_payload(self, content: str | bytes) -> str:
        """Return SHA256 hash of raw payload for deduplication."""
        if isinstance(content, str):
            content = content.encode("utf-8")
        return hashlib.sha256(content).hexdigest()
    
    def _now_utc(self) -> datetime:
        """Return current UTC timestamp."""
        return datetime.now(timezone.utc).replace(microsecond=0)
    
    async def check_robots_txt(self) -> bool:
        """
        Check if robots.txt allows scraping this URL.
        Only needed for method='scrape'.
        """
        if self.method != "scrape":
            return True
        
        from urllib.parse import urlparse
        from robots_txt_parser import RobotsTxtParser
        
        parsed = urlparse(self.source_url)
        robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
        
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.get(robots_url)
                if response.status_code == 404:
                    logger.info(f"{self.source_name}: No robots.txt found, proceeding")
                    self.metadata.robots_txt_checked = True
                    self.metadata.robots_txt_allows = True
                    return True
                
                if response.status_code != 200:
                    logger.warning(
                        f"{self.source_name}: robots.txt returned {response.status_code}"
                    )
                    return False
                
                parser = RobotsTxtParser()
                parser.parse(response.text)
                allowed = parser.is_allowed("*", parsed.path or "/")
                
                self.metadata.robots_txt_checked = True
                self.metadata.robots_txt_allows = allowed
                
                if not allowed:
                    logger.error(
                        f"{self.source_name}: robots.txt disallows {parsed.path}"
                    )
                
                return allowed
        except Exception as e:
            logger.error(f"{self.source_name}: robots.txt check failed: {e}")
            return False
