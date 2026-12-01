# GPU Idle Compute and Inference Capacity Monitor

Hourly monitor for public GPU availability, separate per-source rental pricing, OpenRouter inference supply, Epoch AI lab-to-campus links, and an honest idle capacity proxy score.

## Honesty Constraint

No public source reports true idle compute across hyperscalers or enterprise clusters. This system computes a clearly labeled **ESTIMATE** proxy score (0 to 100) from observable public signals:

- **Availability (0.30):** explicit available/total ratio (Shadeform regions, Akash GPUs, io.net GPUs), RunPod categorical stockStatus (`High`, `Medium`, `Low`), or listing count vs history.
- **Price softness (0.25):** current same-source on-demand price vs same-source 7-day median.
- **Price momentum (0.20):** 24-hour same-source price change (negative change indicates softer demand).
- **Marketplace slack (0.15):** unrented/idle vs hired/rented ratio when reported.
- **Demand pressure (0.10):** inverse of token or download demand trend when available.

Every proxy row includes a **confidence rating (0.00 to 1.00)** that drops when history is short, sources are sparse, or components are missing. The formula is implemented in `monitor/lib/idle_proxy.py`.

## Hard Guardrails

- Prices and dollars are **never** converted to MW.
- Nothing in `monitor/` writes to Hypergrid `public/data.json` or `public/data.csv` commitments or counted totals.
- `openrouter.ai` web pages are **never** scraped (prohibited by OpenRouter Terms of Service). All OpenRouter data uses documented public API endpoints.
- Undocumented endpoints (`io.net`, `Spheron`) are labeled `unofficial` across data, UI, and documentation.
- City names are shown only where a source explicitly names a city (Shadeform).
- OpenRouter endpoints name only the inference provider, region tag, and provider country codes; they never name a data center.
- Epoch AI campus rows link to verified Hypergrid `data.json` row IDs with Epoch confidence words and **no MW figures**.

## Data Sources

### Live Keyless and Verified Sources (13 Connectors)

| Source | Method | Cadence | ToS Status | Live Status (1 Dec 2026) | Endpoint / Notes |
| --- | --- | --- | --- | --- | --- |
| Shadeform | API | Hourly | Allowed (docs note key; works keyless) | OK (HTTP 200) | `https://api.shadeform.ai/v1/instances/types` - 300 instance types across 18 clouds; `hourly_price` in cents; city-level region availability |
| Vast.ai | API | Hourly | Check terms | OK (HTTP 200) | `POST https://console.vast.ai/api/v0/bundles/` - live rentable offers (`type: ondemand`, non-browser UA); country/region only |
| RunPod | API (GraphQL) | Hourly | Allowed | OK (HTTP 200) | `POST https://api.runpod.io/graphql` - secure, community, spot bid floor, and `stockStatus` (`High`/`Medium`/`Low`) |
| Akash | API | Hourly | Allowed | OK (HTTP 200) | `https://console-api.akash.network/v1/gpu-prices` - available/total GPUs by model + USD prices; detects Cloudflare HTML challenge cleanly if blocked |
| io.net (unofficial) | API | Hourly | Unofficial (undocumented) | OK (HTTP 200) | `https://api.io.solutions/v1/io-explorer/network/market-snapshot` - total, hired, idle GPUs by model; labeled unofficial |
| Spheron (unofficial) | API | Hourly | Unofficial (undocumented) | OK (HTTP 200) | `https://app.spheron.ai/api/gpu-offers` - paginated offers by provider and cluster region; labeled unofficial |
| OpenRouter (models, providers, endpoints) | API | Hourly | Allowed (API only; no scraping) | OK (HTTP 200) | `/api/v1/models`, `/api/v1/providers`, `/api/v1/models/{id}/endpoints` - model drops, provider tiers, spreads, 5m/30m/1d uptime |
| Ornn OCPI | API | Daily | Allowed (free tier) | OK (HTTP 200) | `/api/daily-index/all` + `/api/h100-history` (90-day daily H100 SXM transacted index) |
| Hugging Face | API + Dataset | Daily | Allowed / CC BY 4.0 | OK (HTTP 200) | `/api/models?sort=createdAt`, `sort=trendingScore`, plus direct resolve of `VIDraft/ai-model-market-daily` (`datasets-server` returns 500 due to `format:imagefolder`) |
| Epoch AI | Dataset (CSV) | Weekly | CC-BY | OK (HTTP 200) | `https://epoch.ai/data/data_centers/data_centers.csv` - 99 campuses joined to 17 verified Hypergrid row IDs; no MW imported |
| Verda (DataCrunch) | Scrape (JSON-LD) | Daily | Allowed (`robots.txt` allows `/`) | OK (HTTP 200) | `https://verda.com/pricing` - Schema.org JSON-LD Offer blocks (GB300 on-demand $15.01, spot $7.504); posted prices only |
| rentgpu.link | Dataset (JSON) | 45 min | CC BY 4.0 | OK (HTTP 200) | `https://rentgpu.link/data/prices.json` - 141 live crawler quotes (`source=crawler`, non-stale); legacy `/api/prices` timed out after 25s |
| FreeInference | API | Hourly | Allowed | OK (HTTP 200) | `https://freeinference.org/public-openinfra` + `/history?hours=168` - moved from `data.freeinference.org` (404) and `openinfra.freeinference.org` (410) |

### Audited Key-Gated, Unavailable, and Secondary Sources

| Source | Method | Cadence | ToS Status | Audit Status (1 Dec 2026) | Reason / Evidence |
| --- | --- | --- | --- | --- | --- |
| OpenRouter Datasets | API | Daily | CC BY 4.0 | Key not set (HTTP 401) | Wired behind `OPENROUTER_API_KEY`; `/api/v1/datasets/rankings-daily` requires any free key |
| Silicon Data GPU Index | API | Daily | Paid subscription | Unavailable (HTTP 405) | Paid Plus/Professional Bearer plan required per docs |
| AIMultiple GPU Pricing | Audited | Static | Check terms | Unavailable (HTTP 404) | `https://research.aimultiple.com/gpu-cloud-pricing/` returned 404 |
| GPUs.io | Scrape | Hourly | Check terms | Secondary skipped (HTTP 200) | HTML aggregator without public JSON API; skipped in favor of primary provider APIs |
| GetDeploying | Scrape | Static | Disallowed (`/api/`) | Secondary skipped (HTTP 200) | `robots.txt` explicitly disallows `/api/`; skipped |
| Flopper.io | Scrape | On-demand | Disallowed (`/api/`) | Secondary skipped (HTTP 200) | `robots.txt` disallows `/api/` and sets `Crawl-delay: 1`; skipped |
| Prime Intellect | API | Hourly | Key required | Key not set (HTTP 403) | Optional free account Bearer key |
| TensorDock | API | Hourly | Key required | Key not set (HTTP 200 empty) | Returns empty locations array without Bearer token |
| Lambda Cloud API | API | Hourly | Key required | Key not set (HTTP 401) | Requires API key; Lambda regions already visible via Shadeform |
| SF Compute Order Book | API | Hourly | Key required | Key not set (HTTP 400/401) | Requires Bearer token; already in Compute Market `DROPPED_SOURCES` |

## Local Development and Pipeline Run

Run commands from the repository root:

```bash
pip install -r monitor/requirements.txt

# Run the live pipeline once (writes DuckDB, Parquet, and public/data/idle-compute/*.json)
python -m monitor.pipeline

# Optional: enable OpenRouter Datasets token demand feed
OPENROUTER_API_KEY=sk-or-... python -m monitor.pipeline

# Start optional self-hosted FastAPI service
python -m monitor.api.main
```

## Testing

All tests run offline against recorded fixtures in `monitor/tests/fixtures/`:

```bash
python -m pytest -v monitor/tests/
```

Test suites included:
- `monitor/tests/test_connectors.py` - unit tests for all 13 connector parsers + Cloudflare HTML detection + `key_not_set` + unofficial/no-MW guards
- `monitor/tests/test_schema.py` - Pydantic validation and deduplication key tests
- `monitor/tests/test_idle_proxy.py` - proxy score formula, bounds, and confidence decay tests
- `monitor/tests/test_calculator.py` and `scripts/check-idle-calculator.ts` - decomposed output + input Rent vs Revenue calculator tests
- `monitor/tests/test_quality_gate.py` - per-GPU sane price bounds publish abort, >80% source count drop degradation, and RunPod/Shadeform/Spheron/rentgpu accuracy guards
- `monitor/tests/test_backtest.py` - Pearson r, Spearman rho, and causal FreeInference alignment tests
- `monitor/tests/test_pipeline.py` - full end-to-end pipeline smoke test verifying static JSON and Parquet output

## Data-Quality Gate

Before publishing to `public/data/idle-compute/`, `monitor/lib/quality_gate.py` enforces two mandatory checks:
- **Per-GPU-class sane price bounds:** every priced quote and index value must sit within class bounds (for example H100 $0.60-$15.00, B300 $2.50-$35.00, GB300 $2.50-$40.00, MI300X $0.80-$15.00, RTX 4090 $0.10-$4.00). Any out-of-bounds price raises `DataQualityGateError` and aborts publish without overwriting the previous good snapshot.
- **>80% record count drop guard:** if a live source with >=5 records in the previous `health.json` drops by more than 80%, the source is marked `degraded` and its rows are excluded from publication instead of publishing truncated junk.

## Outputs

Static JSON files published under `public/data/idle-compute/`:
- `latest.json` - complete snapshot consumed by the `/idle-compute` tab
- `providers.json` - provider quote counts and GPU coverage
- `health.json` - per-source live status, HTTP codes, and freshness timestamps
- `data-quality.json` - null rates, IQR outlier count, duplicates, stale sources, back-test correlation
- `history/YYYY-MM-DD.parquet` - daily compressed Parquet snapshot of normalized quotes

## Known Limitations

- **Proxy is an ESTIMATE, not true idle capacity:** public APIs do not expose private hyperscaler or enterprise cluster utilization.
- **Hourly cadence, not real-time:** availability changes minute by minute; snapshots reflect the latest hourly run (times shown in PT).
- **Unofficial endpoints can change:** `io.net` and `Spheron` are undocumented endpoints and are always marked `unofficial`.
- **Runner IP sensitivity:** Akash Console API can return Cloudflare challenges on some datacenter IPs; the connector detects HTML challenges and records unavailable status cleanly.
- **FreeInference back-test is a small pilot:** FreeInference is a 6-online-GPU academic research cluster (4x H200 + 2x RTX PRO 6000), and current historical overlap is 9 UTC hours over 3 days. Stable correlation analysis requires 30+ days of hourly pipeline history.
- **OpenRouter Datasets requires a key:** token volume tables stay in a clear `key not set` state unless `OPENROUTER_API_KEY` is provided.
- **No MW conversion:** rental rates, token revenues, and Epoch tags stay strictly separate from Hypergrid commitment MW totals.

## License

MIT (same as parent repository). Built by David T Phung.
