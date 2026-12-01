import { useEffect, useState } from "react";

type IdleData = {
  fetched_at: string;
  quotes: Array<{
    provider: string;
    gpu_model: string;
    price_per_gpu_hour_usd: number | null;
    in_stock: boolean | null;
    listings_count: number | null;
    source: string;
    observed_at: string;
  }>;
  proxy_scores: Array<{
    provider: string;
    gpu_model: string;
    score: number;
    confidence: number;
    explanation: string | null;
  }>;
};

export default function IdleComputeView() {
  const [data, setData] = useState<IdleData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetch("./data/idle-compute/latest.json")
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      })
      .then((json) => {
        setData(json);
        setLoading(false);
      })
      .catch((err) => {
        setError(err.message);
        setLoading(false);
      });
  }, []);

  if (loading) return <div className="page page--idle"><p className="cm-status">Loading idle compute data.</p></div>;
  if (error) return <div className="page page--idle"><p className="cm-status">Error loading data: {error}</p></div>;
  if (!data) return <div className="page page--idle"><p className="cm-status">No data available.</p></div>;

  const formatPacific = (iso: string) => {
    const d = new Date(iso);
    return d.toLocaleString("en-US", { timeZone: "America/Los_Angeles", hour12: false });
  };

  // Group quotes by GPU model
  const quotesByGpu = data.quotes.reduce((acc, q) => {
    if (!acc[q.gpu_model]) acc[q.gpu_model] = [];
    acc[q.gpu_model].push(q);
    return acc;
  }, {} as Record<string, typeof data.quotes>);

  // Group proxies by GPU
  const proxiesByGpu = data.proxy_scores.reduce((acc, p) => {
    if (!acc[p.gpu_model]) acc[p.gpu_model] = [];
    acc[p.gpu_model].push(p);
    return acc;
  }, {} as Record<string, typeof data.proxy_scores>);

  return (
    <div className="page page--idle">
      <header className="page__head">
        <p className="overview__eyebrow">GPU market transparency</p>
        <h1 className="page__title">Idle Compute Monitor</h1>
        <p className="page__lead">
          Hourly GPU availability, pricing, and idle capacity proxy scores across cloud providers.
        </p>
        <details className="cm-about">
          <summary>About this monitor</summary>
          <p className="cm-note">
            <span className="sig-tag">HONESTY CONSTRAINT</span>
            No public source reports true idle compute. This monitor computes a proxy score (0-100) from observable signals:
            availability flags, price changes, listings counts, and demand indicators. Each score includes a confidence rating.
            Higher scores suggest more likely idle capacity. This is an estimate, not a fact.
          </p>
          <p className="cm-note">
            Data updated hourly at minute 05 PT. Last fetched: {formatPacific(data.fetched_at)}.
          </p>
        </details>
      </header>

      <div className="cm-stack">
        {/* Idle Proxy Scores */}
        <section className="cm-block" aria-labelledby="proxy-scores">
          <h2 id="proxy-scores">Idle Capacity Proxy Scores</h2>
          <p className="cm-note">
            <span className="sig-tag">ESTIMATE</span>
            Computed from availability, price softness, momentum, marketplace slack, and demand pressure.
            0 = likely high demand. 100 = likely high slack. Confidence shows data quality (0-1).
          </p>
          {data.proxy_scores.length === 0 && <p className="cm-status">No proxy scores computed yet.</p>}
          {Object.keys(proxiesByGpu).map((gpu) => (
            <div key={gpu} className="cm-gpu-section">
              <h3>{gpu}</h3>
              {proxiesByGpu[gpu].map((proxy) => (
                <article className="cm-card" key={`${proxy.provider}-${proxy.gpu_model}`}>
                  <h4>{proxy.provider}</h4>
                  <p className="cm-card__label">
                    Score: <strong>{proxy.score.toFixed(1)}</strong> / 100
                  </p>
                  <p className="cm-card__meta">
                    Confidence: {(proxy.confidence * 100).toFixed(0)}%
                  </p>
                  {proxy.explanation && <p className="cm-note">{proxy.explanation}</p>}
                </article>
              ))}
            </div>
          ))}
        </section>

        {/* Availability Map */}
        <section className="cm-block" aria-labelledby="availability">
          <h2 id="availability">Availability by Provider and GPU</h2>
          <p className="cm-note">
            <span className="sig-tag">FACT</span>
            Live readings from public APIs. Unofficial sources (io.net, Spheron) are labeled.
            City-level data shown where available (Shadeform).
          </p>
          {data.quotes.length === 0 && <p className="cm-status">No availability data.</p>}
          {Object.keys(quotesByGpu).sort().map((gpu) => (
            <div key={gpu} className="cm-gpu-section">
              <h3>{gpu}</h3>
              <div className="cm-cards">
                {quotesByGpu[gpu]
                  .filter((q) => q.in_stock || (q.listings_count && q.listings_count > 0))
                  .map((quote, idx) => (
                    <article className="cm-card" key={idx}>
                      <h4>{quote.provider}</h4>
                      <p className="cm-card__label">
                        {quote.price_per_gpu_hour_usd
                          ? `$${quote.price_per_gpu_hour_usd.toFixed(2)}/GPU-hour`
                          : "Price unavailable"}
                      </p>
                      {quote.listings_count && (
                        <p className="cm-card__meta">{quote.listings_count} listings</p>
                      )}
                      {quote.in_stock && <p className="cm-card__meta">In stock</p>}
                      <p className="cm-card__src">
                        <span className="sig-tag">FACT</span>
                        {quote.source.includes("unofficial") && (
                          <span className="sig-tag" style={{ marginLeft: "0.5em" }}>
                            UNOFFICIAL
                          </span>
                        )}
                        {` ${quote.source} · ${formatPacific(quote.observed_at)}`}
                      </p>
                    </article>
                  ))}
              </div>
            </div>
          ))}
        </section>

        {/* Rent vs Revenue Calculator */}
        <section className="cm-block" aria-labelledby="calculator">
          <h2 id="calculator">Rent vs Revenue Calculator</h2>
          <p className="cm-note">
            <span className="sig-tag">ESTIMATE</span>
            Calculate breakeven utilization for a GPU rental. Inputs are FACT (measured throughput,
            market prices). Output is an estimate based on your assumptions.
          </p>
          <p className="cm-status">
            Calculator coming soon. Formula: revenue/hour = tokens/s/GPU × 3600 × blend price × utilization.
            Breakeven when revenue = rent cost.
          </p>
        </section>

        {/* Price Trends */}
        <section className="cm-block" aria-labelledby="prices">
          <h2 id="prices">Price Trends</h2>
          <p className="cm-note">
            <span className="sig-tag">FACT</span>
            Latest prices by provider. Ornn OCPI is a transaction-based daily index (not list prices).
          </p>
          {Object.keys(quotesByGpu).sort().map((gpu) => {
            const quotes = quotesByGpu[gpu].filter((q) => q.price_per_gpu_hour_usd);
            if (quotes.length === 0) return null;
            
            const cheapest = quotes.reduce((min, q) =>
              q.price_per_gpu_hour_usd! < min.price_per_gpu_hour_usd! ? q : min
            );
            const avg =
              quotes.reduce((sum, q) => sum + (q.price_per_gpu_hour_usd || 0), 0) / quotes.length;

            return (
              <div key={gpu} className="cm-row">
                <span>{gpu}</span>
                <span>
                  Cheapest: ${cheapest.price_per_gpu_hour_usd!.toFixed(2)} ({cheapest.provider}) ·
                  Average: ${avg.toFixed(2)} · {quotes.length} sources
                </span>
              </div>
            );
          })}
        </section>

        {/* Data Sources */}
        <section className="cm-block" aria-labelledby="sources">
          <h2 id="sources">Data Sources</h2>
          <p className="cm-note">
            All sources are public APIs or documented feeds. Unofficial sources are labeled.
            No web scraping. OpenRouter web pages are never scraped (prohibited by ToS).
          </p>
          <div className="cm-row">
            <span>rentgpu.link</span>
            <span>API, keyless, ~45 min cadence</span>
          </div>
          <div className="cm-row">
            <span>Vast.ai</span>
            <span>API, public bundles, on-demand</span>
          </div>
          <div className="cm-row">
            <span>Shadeform</span>
            <span>API, 300+ types, 18 clouds, city-level</span>
          </div>
          <div className="cm-row">
            <span>Akash</span>
            <span>Console API, available/total ratio (may be blocked by Cloudflare)</span>
          </div>
          <div className="cm-row">
            <span>io.net</span>
            <span>
              Market snapshot API, idle count <span className="sig-tag">UNOFFICIAL</span>
            </span>
          </div>
          <div className="cm-row">
            <span>Spheron</span>
            <span>
              GPU offers API <span className="sig-tag">UNOFFICIAL</span>
            </span>
          </div>
          <div className="cm-row">
            <span>OpenRouter</span>
            <span>Models, providers, endpoints APIs (NOT web scraping)</span>
          </div>
          <div className="cm-row">
            <span>Ornn OCPI</span>
            <span>Daily transaction index, 3 months free</span>
          </div>
          <div className="cm-row">
            <span>Hugging Face</span>
            <span>Model drops API, open weights</span>
          </div>
          <div className="cm-row">
            <span>FreeInference</span>
            <span>Utilization API, ground-truth reference</span>
          </div>
        </section>

        {/* Known Limitations */}
        <section className="cm-block" aria-labelledby="limitations">
          <h2 id="limitations">Known Limitations</h2>
          <ul className="cm-note">
            <li>Proxy score is NOT idle capacity. It's a signal derived from public market data.</li>
            <li>No real-time updates. Data is as fresh as the slowest source (up to 1 hour).</li>
            <li>Coverage gaps: not all providers list all GPUs publicly.</li>
            <li>Confidence varies: low when fewer than 2 sources cover a provider/GPU pair.</li>
            <li>Unofficial endpoints (io.net, Spheron) may change without notice.</li>
            <li>Cloudflare may block some connectors from GitHub Actions runners.</li>
          </ul>
        </section>

        <p className="cm-credit">
          Built by{" "}
          <a href="https://x.com/davidtphung" target="_blank" rel="noopener noreferrer">
            David T Phung
          </a>
        </p>
      </div>
    </div>
  );
}
