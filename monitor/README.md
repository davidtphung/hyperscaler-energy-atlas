# GPU Idle Compute monitor

Hourly readings of public GPU rental feeds and token prices. The site tab is `/idle-compute`. The pipeline writes `public/data/idle-compute/`. It does not edit Hypergrid commitment rows, and it does not convert prices or dollars to MW.

No public source reports true idle compute. The tab shows an idle proxy from 0 to 100. That score is an ESTIMATE. Confidence falls when history is short or a signal is missing. Missing signals are not filled in.

Labels used on the tab:

| Label | Meaning |
| --- | --- |
| FACT | A reading from a primary source, with a timestamp in Pacific Time |
| ESTIMATE | Derived math, including the proxy, revenue, and break-even utilization |
| CLAIM | Something a person or vendor said that this monitor did not verify |

## Source table

Checked from this pipeline. io.net and Spheron are unofficial.

| Source | Method | Cadence | ToS status | What happened |
| --- | --- | --- | --- | --- |
| Shadeform | API `GET /v1/instances/types` | Hourly | Documented API. A key is recommended. The endpoint answered without one. | Works. `hourly_price` is cents for the instance. City comes from `display_name`. |
| Vast.ai | API `GET /api/v0/bundles/` | Hourly | Documented public search. Terms were not fully reviewed. | Works. Place strings are not treated as cities. |
| RunPod | API GraphQL `gpuTypes` | Hourly | Public query, no key. | Works. Stock is High, Medium, or Low. |
| io.net | API market snapshot | Hourly | Unofficial explorer endpoint. No public docs found. | Works. Labeled unofficial. |
| Spheron | API `GET /api/gpu-offers` | Hourly | Unofficial app endpoint. | Works. Labeled unofficial. Multi-GPU per-GPU prices are ESTIMATE (price divided by gpuCount). |
| Akash | API `GET /v1/gpu-prices` | Hourly | Public console read. Cloudflare may block some clients. | Works from this runner (HTTP 200 JSON). The recorded curl fixture is a Cloudflare HTML block page, and the connector logs that instead of parsing it. |
| OpenRouter models, providers, endpoints | API only | Hourly | Documented API. Scraping the site is not allowed and is not done. | Works. Country codes come from the providers API. No data center is named. |
| OpenRouter Datasets | API `GET /api/v1/datasets/rankings-daily` | Daily | CC BY 4.0. Needs any OpenRouter API key. 500 calls a day. | HTTP 401 when `OPENROUTER_API_KEY` is unset. The tab says key not set. The rankings page is not scraped. |
| Ornn OCPI | API `GET /api/daily-index/all` | Daily | Anonymous tier, rate limited per IP. History on data.ornn.com needs a key (HTTP 401). | Works for the latest day only. H100 SXM, B200, and B300 match the published index. |
| Hugging Face | API `GET /api/models?sort=createdAt` | Daily | Public Hub API, rate limited. | Works. |
| Hugging Face VIDraft | Dataset server rows API | Daily | CC BY 4.0 if the server is up. | HTTP 500 from the dataset server. Not used. |
| Verda | API `GET https://api.datacrunch.io/v1/instance-types` | Hourly | Documented open instance-types endpoint. | Works. List price per GPU. Availability is not in this feed. The pricing HTML page is not parsed. |
| Epoch AI | Dataset CSV, CC-BY | Weekly | CC-BY. | Works. Power, capital cost, and H100-equivalent columns are not read. Campuses link to Hypergrid row ids. |
| rentgpu.link | Claimed `GET /api/prices` | Unknown | Not confirmed. | `/api/prices` timed out. The site root is an HTML page, not a JSON feed. Logged unavailable. |
| FreeInference | Claimed `/api/dashboard` and `/api/history` | Not available | The host is a dataset hub (Harvard MadSys). | Both API paths return HTTP 404. The root is an HTML catalog. No utilization series, so no back-test correlation. |
| GPUs.io | Page fetch | Not scheduled | Cloudflare challenge. No public JSON API confirmed. | HTTP 403 challenge HTML. Logged unavailable. |
| GetDeploying | Page fetch | Not scheduled | Public HTML catalog. No JSON price API found. | HTTP 200 HTML ("Compare 130 Cloud Providers"). Logged unavailable as a price feed. |
| Flopper | Page fetch | Not scheduled | Cloudflare challenge. No public JSON API confirmed. | HTTP 403 challenge HTML. Logged unavailable. |
| Silicon Data | API `GET /api/gpu-index/index` | Daily with a subscription | Paid. Anonymous GET is not the documented method. | HTTP 200 body says method not allowed (405). Logged unavailable. |

## Run

From the repo root:

```bash
pip install -r monitor/requirements.txt
python -m monitor.pipeline
pytest monitor/tests
```

Optional: `OPENROUTER_API_KEY` for the Datasets rankings feed. `SHADEFORM_API_KEY` is sent when set.

Docker:

```bash
docker compose -f monitor/docker-compose.yml up -d
```

GitHub Actions runs `.github/workflows/idle-compute-data.yml` hourly at minute 05. It commits `public/data/idle-compute/` when the JSON changes. It does not deploy unless the repo variable `DEPLOY_ON_DATA` is true or a manual run asks for a deploy.

## Outputs

- `public/data/idle-compute/latest.json` is the tab snapshot.
- `public/data/idle-compute/price-history.json` appends one point per source, GPU, and billing type. Sources stay separate.
- `public/data/idle-compute/history/YYYY-MM-DD.json` is that day's source table.
- `public/data/idle-compute/health.json` is the run health summary.
- DuckDB at `monitor/data/monitor.db` stores quotes for the optional API.

## Idle proxy

Weights in `config.yaml` must sum to 1: availability 0.30, price softness 0.25, price momentum 0.20, marketplace slack 0.15, demand pressure 0.10.

The score uses only the signals present for that provider and GPU, then rescales those weights so the result stays on 0 to 100. Confidence is lower with one source, no history, or missing signals.

Availability ratio, when the source gives a count: Shadeform available regions over regions, Akash and io.net available over total. RunPod stock words map to 0.85, 0.50, and 0.20 only inside the proxy. The stock word on the table is the FACT.

## Rent versus revenue

```
blend per token = (8 * prompt + completion) / 9
revenue per GPU-hour = tokens per second * 3600 * blend * utilization
break-even utilization = rent / revenue at full utilization
```

Throughput inputs are the InferenceX DeepSeek R1 on GB300 NVL72 measurements (50, 75, and 100 tok/s per user, plus the peak). They are cited, not scraped. Output is an ESTIMATE.

## Known limitations

- The proxy is not a count of idle GPUs.
- Prices are not megawatts.
- City is filled only when Shadeform names one.
- OpenRouter never names a data center.
- io.net and Spheron can change without notice.
- Akash may be blocked by Cloudflare on other networks, including GitHub runners.
- Ornn's free endpoint is one day, not the full history.
- Verda does not say whether a SKU is in stock.
- A chart with one point is the first stored reading, not a trend.
- FreeInference could not be joined to the proxy, so there is no correlation.
- Provider tiers count queried models. Token volume by provider is not public and is not estimated.

## Tests

```bash
pytest monitor/tests
```

Covers each connector parser on the recorded fixtures, schema bounds, the proxy formula, the revenue formula, and a full pipeline smoke run on fixtures with no network.
