# GPU Idle Compute & Inference Capacity Monitor

Production-grade hourly monitor for GPU availability, pricing, and demand signals across cloud compute providers.

## Honesty Constraint

**No public source reports true idle compute.** This system computes a **clearly labeled proxy score (0-100)** derived from:
- Listing counts and in-stock flags
- Price vs 7-day median (softness indicator)
- Price momentum (24h change)
- Marketplace supply/demand where available
- Demand pressure (inverse of token-sales trend)

Each row includes a **confidence score**. The formula is documented in `lib/idle_proxy.py`.

## Data Sources

| Source | Method | Cadence | ToS Status | URL |
|--------|--------|---------|------------|-----|
| rentgpu.link | API (keyless JSON) | ~45 min | Allowed | https://rentgpu.link/api/prices |
| Vast.ai | API (public) | On-demand | Check terms | https://cloud.vast.ai |
| GPUs.io | Scrape | Hourly | robots.txt check | https://gpus.io |
| GetDeploying | Scrape | Static | robots.txt check | https://getdeploying.com |
| Flopper.io | Scrape | On-demand | robots.txt check | https://flopper.io |
| Silicon Data Index | Dataset | Daily | Allowed | https://silicondata.ai |
| FreeInference | API (public) | 1-20 min | Allowed | https://data.freeinference.org |
| HuggingFace VIDraft | Dataset | Daily | CC BY 4.0 | https://huggingface.co/datasets/VIDraft/ai-model-market-daily |

## Setup

### Quick Start (Docker)

```bash
# Build and run with docker-compose
docker-compose up -d

# API available at http://localhost:8000
# Health check: http://localhost:8000/health
```

### Local Development

```bash
# Install Python 3.12+
python -m venv venv
source venv/bin/activate  # or venv\Scripts\activate on Windows

# Install dependencies
pip install -r requirements.txt

# Run the pipeline once
python -m monitor.pipeline

# Start the API server
python -m monitor.api.main
```

### Environment Variables

```bash
# Optional: Enable LLM-powered features
OPENAI_API_KEY=sk-...  # For agent layer (summary, Q&A)

# Optional: Alerting (disabled when unset)
SLACK_WEBHOOK_URL=https://hooks.slack.com/services/...
EMAIL_WEBHOOK_URL=https://...
ALERT_WEBHOOK_URL=https://...

# Optional: Custom config
CONFIG_PATH=./config.yaml
```

## Architecture

```
monitor/
├── connectors/          # Pluggable data source connectors
│   ├── base.py         # Base connector interface
│   ├── rentgpu.py      # rentgpu.link API
│   ├── vast.py         # Vast.ai API
│   ├── gpus_io.py      # GPUs.io scraper
│   ├── getdeploying.py # GetDeploying scraper
│   ├── flopper.py      # Flopper.io scraper
│   ├── indices.py      # Silicon, AIMultiple, Ornn indices
│   ├── freeinference.py # FreeInference API
│   └── huggingface.py  # HuggingFace dataset
├── lib/
│   ├── schema.py       # Pydantic models
│   ├── storage.py      # DuckDB + Parquet
│   ├── idle_proxy.py   # Proxy calculation
│   ├── currency.py     # USD conversion
│   ├── alerts.py       # Webhook alerting
│   └── agent.py        # Optional LLM layer
├── api/
│   ├── main.py         # FastAPI app
│   └── routes.py       # Endpoints
├── tests/
│   ├── fixtures/       # Recorded API responses
│   ├── test_connectors.py
│   ├── test_schema.py
│   ├── test_idle_proxy.py
│   └── test_pipeline.py
├── pipeline.py         # Main orchestrator
├── config.yaml         # Weights, thresholds
├── requirements.txt
├── Dockerfile
└── docker-compose.yml
```

## Pipeline Flow

1. **Fetch**: Each connector retrieves data with rate limits, retries, ETag caching
2. **Validate**: Pydantic models enforce schema
3. **Normalize**: Convert to unified schema, USD currency
4. **Upsert**: Dedupe on (source, provider, gpu, observed_at hour) → DuckDB
5. **Compute Proxy**: Calculate idle capacity score 0-100
6. **Publish**: Write JSON files to `public/data/idle-compute/`
7. **Alert**: Send notifications on big changes

## Outputs

### Static JSON (for gh-pages site)

- `public/data/idle-compute/latest.json` - Current snapshot
- `public/data/idle-compute/history/*.parquet` - Daily history
- `public/data/idle-compute/providers.json` - Provider list
- `public/data/idle-compute/health.json` - Data freshness
- `public/data/idle-compute/idle_proxy.json` - Proxy scores
- `public/data/idle-compute/data-quality.json` - Per-run quality report

### API Endpoints (self-hosted)

- `GET /latest` - Current prices and proxy scores
- `GET /history?provider=&gpu=&hours=24` - Historical data
- `GET /providers` - Provider metadata
- `GET /health` - System health

## Data Quality

Each run produces a quality report:
- Null rate per field
- Outlier detection (IQR method)
- Duplicate rate
- Source staleness (last updated)
- Coverage (providers × GPUs)

## Known Limitations

- **Proxy is not idle capacity**: It's a signal derived from public market data.
- **No real-time**: Data is as fresh as the slowest source (up to 1 hour).
- **Coverage gaps**: Not all providers list all GPUs publicly.
- **Terms of Service**: Some sources may disallow scraping; check `dropped_sources` in output.
- **Confidence varies**: Low when fewer than 2 sources cover a provider/GPU pair.

## Testing

```bash
# Run all tests
pytest

# Run with coverage
pytest --cov=monitor --cov-report=html

# Run smoke test (full pipeline with fixtures)
pytest -v tests/test_pipeline.py::test_full_pipeline_smoke
```

## Contributing

1. Add new connectors in `monitor/connectors/`
2. Implement the `BaseConnector` interface
3. Add fixtures in `tests/fixtures/`
4. Update `config.yaml` weights if needed
5. Run tests before PR

## License

MIT (same as parent project)
