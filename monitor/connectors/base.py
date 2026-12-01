"""
Base connector interface for GPU idle compute and market data sources.

All connectors inherit from BaseConnector and expose:
- Synchronous parser method(s) testable directly on recorded fixtures
- Async fetch(run_id) returning a structured FetchResult
"""

import asyncio
import hashlib
import logging
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser
import httpx
from monitor.lib.schema import (
    DataGap,
    DemandSignal,
    IndexValue,
    Quote,
    SourceMetadata,
    UtilizationMetric,
)


logger = logging.getLogger(__name__)

USER_AGENT = (
    "hypergrid-atlas/1.0 (+https://hypergrid.davidtphung.com; "
    "public GPU market monitoring)"
)


class FetchResult:
    """Result of a connector fetch operation."""

    def __init__(
        self,
        quotes: list[Quote],
        metadata: SourceMetadata,
        error: Optional[str] = None,
        indices: Optional[list[IndexValue]] = None,
        demand_signals: Optional[list[DemandSignal]] = None,
        utilization: Optional[list[UtilizationMetric]] = None,
        gaps: Optional[list[DataGap]] = None,
        extra: Optional[dict[str, Any]] = None,
        http_status: Optional[int] = None,
        status: Optional[str] = None,
    ):
        self.quotes = quotes
        self.metadata = metadata
        self.error = error
        self.indices = indices or []
        self.demand_signals = demand_signals or []
        self.utilization = utilization or []
        self.gaps = gaps or []
        self.extra = extra or {}
        self.http_status = http_status
        self.success = error is None
        if status is not None:
            self.metadata.status = status
        else:
            self.metadata.status = "ok" if self.success else "unavailable"
        if http_status is not None:
            self.metadata.http_status = http_status
        if self.metadata.records_count == 0:
            self.metadata.records_count = (
                len(self.quotes)
                + len(self.indices)
                + len(self.demand_signals)
                + len(self.utilization)
            )

    def __repr__(self) -> str:
        st = self.metadata.status if self.success else f"error: {self.error}"
        return (
            f"<FetchResult {self.metadata.source}: {len(self.quotes)} quotes, "
            f"{len(self.indices)} indices, {st}>"
        )


class BaseConnector(ABC):
    """Base class for all data source connectors."""

    def __init__(
        self,
        source_name: str,
        source_url: str,
        method: str,
        cadence: str,
        tos_status: str,
        unofficial: bool = False,
        rate_limit_per_minute: int = 30,
        timeout_seconds: int = 25,
        max_retries: int = 2,
    ):
        self.source_name = source_name
        self.source_url = source_url
        self.method = method
        self.cadence = cadence
        self.tos_status = tos_status
        self.unofficial = unofficial
        self.rate_limit_per_minute = rate_limit_per_minute
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries

        self.metadata = SourceMetadata(
            source=source_name,
            method=method,
            url=source_url,
            cadence=cadence,
            tos_status=tos_status,
            unofficial=unofficial,
        )

    @abstractmethod
    async def fetch(self, run_id: str) -> FetchResult:
        """Fetch and normalize data from this source."""
        pass

    async def _request(
        self,
        method: str,
        url: str,
        headers: Optional[dict[str, str]] = None,
        json_body: Optional[dict[str, Any]] = None,
    ) -> httpx.Response:
        """Execute an HTTP request with retries and explicit User-Agent."""
        req_headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/csv, text/html;q=0.9",
        }
        if headers:
            req_headers.update(headers)

        attempt = 0
        last_error: Optional[Exception] = None

        while attempt < self.max_retries:
            try:
                async with httpx.AsyncClient(
                    timeout=self.timeout_seconds, follow_redirects=True
                ) as client:
                    response = await client.request(
                        method, url, headers=req_headers, json=json_body
                    )
                    self.metadata.http_status = response.status_code
                    response.raise_for_status()
                    return response
            except httpx.HTTPStatusError as e:
                self.metadata.http_status = e.response.status_code
                last_error = e
                # Do not retry 4xx auth/not-found/gone responses
                if 400 <= e.response.status_code < 500 and e.response.status_code != 429:
                    break
                attempt += 1
                if attempt < self.max_retries:
                    await asyncio.sleep(2 ** attempt)
            except (httpx.HTTPError, httpx.TimeoutException) as e:
                last_error = e
                attempt += 1
                if attempt < self.max_retries:
                    await asyncio.sleep(2 ** attempt)

        raise RuntimeError(
            f"{self.source_name}: HTTP request failed ({url}): {last_error}"
        ) from last_error

    async def _get_json(
        self, url: str, headers: Optional[dict[str, str]] = None
    ) -> tuple[Any, str, int]:
        """HTTP GET returning (parsed_json, raw_text, status_code)."""
        response = await self._request("GET", url, headers=headers)
        raw_text = response.text
        return response.json(), raw_text, response.status_code

    async def _post_json(
        self,
        url: str,
        json_body: dict[str, Any],
        headers: Optional[dict[str, str]] = None,
    ) -> tuple[Any, str, int]:
        """HTTP POST with JSON body returning (parsed_json, raw_text, status_code)."""
        req_headers = {"Content-Type": "application/json"}
        if headers:
            req_headers.update(headers)
        response = await self._request("POST", url, headers=req_headers, json_body=json_body)
        raw_text = response.text
        return response.json(), raw_text, response.status_code

    async def _get_text(
        self, url: str, headers: Optional[dict[str, str]] = None
    ) -> tuple[str, int, str]:
        """HTTP GET returning (raw_text, status_code, content_type)."""
        response = await self._request("GET", url, headers=headers)
        ct = response.headers.get("content-type", "")
        return response.text, response.status_code, ct

    def _hash_payload(self, content: str | bytes) -> str:
        """Return SHA256 hex digest of raw payload."""
        if isinstance(content, str):
            content = content.encode("utf-8")
        return hashlib.sha256(content).hexdigest()

    def _now_utc(self) -> datetime:
        """Return current UTC timestamp with second precision."""
        return datetime.now(timezone.utc).replace(microsecond=0)

    async def check_robots_txt(self, target_url: Optional[str] = None) -> bool:
        """Verify robots.txt allows fetching target_url using stdlib RobotFileParser."""
        url = target_url or self.source_url
        parsed = urlparse(url)
        robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"

        try:
            async with httpx.AsyncClient(timeout=10, follow_redirects=True) as client:
                response = await client.get(
                    robots_url, headers={"User-Agent": USER_AGENT, "Accept": "text/plain"}
                )
                if response.status_code == 404:
                    self.metadata.robots_txt_checked = True
                    self.metadata.robots_txt_allows = True
                    return True
                if response.status_code != 200:
                    self.metadata.robots_txt_checked = True
                    self.metadata.robots_txt_allows = False
                    return False

                parser = RobotFileParser()
                parser.parse(response.text.splitlines())
                allowed = parser.can_fetch("*", url)
                self.metadata.robots_txt_checked = True
                self.metadata.robots_txt_allows = allowed
                return allowed
        except Exception as e:
            logger.warning(f"{self.source_name}: robots.txt check failed: {e}")
            self.metadata.robots_txt_checked = True
            self.metadata.robots_txt_allows = False
            return False
