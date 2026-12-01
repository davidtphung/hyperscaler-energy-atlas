"""
Connector for Verda (DataCrunch) public pricing page.

Page: https://verda.com/pricing (robots.txt checked; allows /).
Parses structured Schema.org JSON-LD @type=Offer blocks embedded in the page.
Provides posted GB300, B300, B200, H200, and H100 on-demand and spot list prices.
Pricing page lists prices only, not live availability (in_stock stays None).
"""

import json
import logging
import re
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional
from bs4 import BeautifulSoup
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import BillingType, Quote


logger = logging.getLogger(__name__)

# Match names like "1x GB300 SXM6 288GB on-demand" or "72x GB300 SXM6 288GB instant cluster"
OFFER_NAME_RE = re.compile(
    r"^(\d+)x\s+(.+?)\s+(on-demand|spot|instant cluster)$", re.IGNORECASE
)


def _iter_offers(node: Any):
    """Yield Schema.org Offer dicts recursively from parsed JSON-LD."""
    if isinstance(node, dict):
        t = node.get("@type")
        if t == "Offer" or (isinstance(t, list) and "Offer" in t):
            yield node
        for val in node.values():
            yield from _iter_offers(val)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_offers(item)


class VerdaConnector(BaseConnector):
    """Verda (DataCrunch) public pricing page connector (JSON-LD Offer parser)."""

    PRICING_URL = "https://verda.com/pricing"

    def __init__(self):
        super().__init__(
            source_name="Verda",
            source_url=self.PRICING_URL,
            method="scrape",
            cadence="daily",
            tos_status="allowed",
            unofficial=False,
            rate_limit_per_minute=10,
        )

    def parse_html(
        self,
        html: str,
        run_id: str,
        observed_at: Optional[datetime] = None,
    ) -> tuple[list[Quote], dict[str, Any]]:
        """Extract GPU quotes from Verda Schema.org JSON-LD Offer blocks."""
        obs = observed_at or self._now_utc()
        raw_hash = self._hash_payload(html)
        soup = BeautifulSoup(html, "html.parser")

        quotes: list[Quote] = []
        seen_keys: set[tuple[str, int, str]] = set()
        anchors: dict[str, float] = {}

        for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
            raw_json = script.string or script.get_text() or ""
            if not raw_json.strip():
                continue
            try:
                parsed = json.loads(raw_json)
            except json.JSONDecodeError:
                continue

            for offer in _iter_offers(parsed):
                name = str(offer.get("name") or "").strip()
                price = offer.get("price")
                currency = str(offer.get("priceCurrency") or "USD").upper()
                if not name or price is None or currency != "USD":
                    continue
                # Skip serverless container variants to keep VM/cluster GPU-hour prices clean
                if "serverless" in name.lower():
                    continue
                m = OFFER_NAME_RE.match(name)
                if not m:
                    continue

                gpu_count = max(1, int(m.group(1)))
                gpu_model = " ".join(m.group(2).split())
                tier = m.group(3).lower()

                # Keep 1x instance rows plus the 72x GB300 NVL72 instant cluster anchor
                if gpu_count != 1 and not (
                    gpu_count == 72 and "gb300" in gpu_model.lower()
                ):
                    continue

                billing = BillingType.SPOT if tier == "spot" else BillingType.ON_DEMAND
                dedup = (gpu_model, gpu_count, billing.value)
                if dedup in seen_keys:
                    continue
                seen_keys.add(dedup)

                per_gpu = (
                    Decimal(str(price)) / Decimal(str(gpu_count))
                ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

                if gpu_count == 1 and "gb300" in gpu_model.lower():
                    if billing == BillingType.ON_DEMAND:
                        anchors["gb300_on_demand_usd"] = float(per_gpu)
                    elif billing == BillingType.SPOT:
                        anchors["gb300_spot_usd"] = float(per_gpu)
                elif gpu_count == 72 and "gb300" in gpu_model.lower():
                    anchors["gb300_72x_cluster_per_gpu_usd"] = float(per_gpu)
                    anchors["gb300_72x_cluster_total_usd"] = float(price)

                quotes.append(
                    Quote(
                        observed_at_utc=obs,
                        source_timestamp=None,
                        source=self.source_name,
                        source_url=self.PRICING_URL,
                        unofficial=False,
                        provider="Verda",
                        gpu_model=gpu_model,
                        gpu_count=gpu_count,
                        region=None,
                        city=None,
                        country=None,
                        billing_type=billing,
                        price_per_gpu_hour_usd=per_gpu,
                        currency_original="USD",
                        in_stock=None,  # List pricing page does not report live stock
                        ingest_run_id=run_id,
                        raw_payload_hash=raw_hash,
                    )
                )

        return quotes, {"anchors": anchors}

    async def fetch(self, run_id: str) -> FetchResult:
        """Check robots.txt and fetch Verda pricing page."""
        try:
            allowed = await self.check_robots_txt(self.PRICING_URL)
            if not allowed:
                err = "Verda robots.txt disallowed /pricing"
                self.metadata.last_error = err
                return FetchResult([], self.metadata, error=err, status="unavailable")

            html, status_code, _ = await self._get_text(
                self.PRICING_URL, headers={"Accept": "text/html"}
            )
            quotes, extra = self.parse_html(html, run_id)
            if not quotes:
                err = "Verda pricing page contained no parseable JSON-LD GPU offers"
                self.metadata.last_error = err
                return FetchResult([], self.metadata, error=err, http_status=status_code)

            obs = self._now_utc()
            self.metadata.last_successful_fetch = obs
            self.metadata.last_error = None
            self.metadata.records_count = len(quotes)
            gb300 = extra.get("anchors", {}).get("gb300_on_demand_usd")
            self.metadata.note = (
                f"{len(quotes)} posted list prices parsed from JSON-LD"
                + (f" (GB300 on-demand ${gb300:.2f}/GPU-hr)." if gb300 else ".")
            )
            logger.info(f"Verda: parsed {len(quotes)} posted GPU prices")
            return FetchResult(
                quotes=quotes,
                metadata=self.metadata,
                extra=extra,
                http_status=status_code,
            )
        except Exception as e:
            err = f"Verda fetch failed: {e}"
            logger.error(err)
            self.metadata.last_error = err
            return FetchResult(
                [], self.metadata, error=err, http_status=self.metadata.http_status
            )
