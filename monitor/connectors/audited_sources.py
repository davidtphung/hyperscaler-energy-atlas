"""
Audited secondary, key-gated, and unavailable sources.

Every source investigated during connector verification is recorded honestly
with its verified HTTP status, robots.txt or auth evidence, and reason.
"""

from monitor.lib.schema import SourceMetadata


def get_audited_non_live_sources(openrouter_key_set: bool) -> list[SourceMetadata]:
    """Return transparent status entries for audited key-gated, secondary, or dead sources."""
    sources: list[SourceMetadata] = []

    if not openrouter_key_set:
        sources.append(
            SourceMetadata(
                source="OpenRouter Datasets",
                method="api",
                url="https://openrouter.ai/api/v1/datasets/rankings-daily",
                cadence="daily",
                tos_status="cc-by-4.0",
                unofficial=False,
                status="key_not_set",
                http_status=401,
                records_count=0,
                last_error="OPENROUTER_API_KEY not set (endpoint returned HTTP 401 without key)",
                note=(
                    "Sanctioned CC BY 4.0 demand feed (top 50 models + other row). "
                    "Set OPENROUTER_API_KEY to enable; openrouter.ai/rankings HTML is never scraped."
                ),
            )
        )

    sources.extend(
        [
            SourceMetadata(
                source="Silicon Data GPU Index",
                method="api",
                url="https://api.silicondata.com/api/gpu-index/index",
                cadence="daily",
                tos_status="key required",
                unofficial=False,
                status="unavailable",
                http_status=405,
                records_count=0,
                last_error="HTTP 405 on unauthenticated GET; docs confirm paid Plus/Pro Bearer subscription required",
                note="Paid subscription API; Ornn OCPI provides the free daily transacted index.",
            ),
            SourceMetadata(
                source="AIMultiple GPU Pricing",
                method="audited",
                url="https://research.aimultiple.com/gpu-cloud-pricing/",
                cadence="static",
                tos_status="check terms",
                unofficial=False,
                status="unavailable",
                http_status=404,
                records_count=0,
                last_error="HTTP 404 Not Found on 1 Dec 2026",
                note="URL no longer exists; dropped rather than guessing.",
            ),
            SourceMetadata(
                source="GPUs.io",
                method="scrape",
                url="https://gpus.io/",
                cadence="hourly",
                tos_status="check terms",
                unofficial=False,
                status="secondary_skipped",
                http_status=200,
                records_count=0,
                robots_txt_checked=True,
                robots_txt_allows=True,
                note=(
                    "HTTP 200 Next.js HTML aggregator (robots.txt allows /), no public JSON API. "
                    "Skipped in favor of primary provider APIs (Shadeform, Vast, RunPod, Verda, Akash)."
                ),
            ),
            SourceMetadata(
                source="GetDeploying",
                method="scrape",
                url="https://getdeploying.com/gpus",
                cadence="static",
                tos_status="disallowed",
                unofficial=False,
                status="secondary_skipped",
                http_status=200,
                records_count=0,
                robots_txt_checked=True,
                robots_txt_allows=False,
                note=(
                    "HTTP 200 HTML page, but robots.txt explicitly sets Disallow: /api/. "
                    "Secondary aggregator skipped."
                ),
            ),
            SourceMetadata(
                source="Flopper.io",
                method="scrape",
                url="https://flopper.io/",
                cadence="on-demand",
                tos_status="disallowed",
                unofficial=False,
                status="secondary_skipped",
                http_status=200,
                records_count=0,
                robots_txt_checked=True,
                robots_txt_allows=False,
                note=(
                    "HTTP 200 HTML page, but robots.txt sets Disallow: /api/ and Crawl-delay: 1. "
                    "Secondary aggregator skipped."
                ),
            ),
            SourceMetadata(
                source="Prime Intellect",
                method="api",
                url="https://api.primeintellect.ai/api/v1/availability/gpus",
                cadence="hourly",
                tos_status="key required",
                unofficial=False,
                status="key_not_set",
                http_status=403,
                records_count=0,
                last_error="HTTP 403 Not authenticated without Bearer API key",
                note="Optional free account key; documented in README.",
            ),
            SourceMetadata(
                source="TensorDock",
                method="api",
                url="https://dashboard.tensordock.com/api/v2/locations",
                cadence="hourly",
                tos_status="key required",
                unofficial=False,
                status="key_not_set",
                http_status=200,
                records_count=0,
                last_error="HTTP 200 empty locations list without Bearer token",
                note="Optional free account token for additional city-level availability.",
            ),
            SourceMetadata(
                source="Lambda Cloud API",
                method="api",
                url="https://cloud.lambda.ai/api/v1/instance-types",
                cadence="hourly",
                tos_status="key required",
                unofficial=False,
                status="key_not_set",
                http_status=401,
                records_count=0,
                last_error="HTTP 401 invalid/missing API key",
                note="Lambda region availability is already visible via Shadeform.",
            ),
            SourceMetadata(
                source="SF Compute Order Book",
                method="api",
                url="https://api.sfcompute.com/preview/v2/orderbook/quote",
                cadence="hourly",
                tos_status="key required",
                unofficial=False,
                status="key_not_set",
                http_status=400,
                records_count=0,
                last_error="HTTP 400/401 requires Bearer token",
                note="Already documented in Compute Market DROPPED_SOURCES.",
            ),
        ]
    )
    return sources
