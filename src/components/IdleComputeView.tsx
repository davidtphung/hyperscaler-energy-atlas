import { useEffect, useMemo, useState } from "react";
import { pathForPage } from "../lib/routes";

type Row = {
  source: string;
  unofficial?: boolean;
  provider: string;
  gpu_model: string;
  gpu_count?: number;
  city?: string | null;
  country?: string | null;
  region?: string | null;
  billing_type?: string;
  price_per_gpu_hour_usd?: number | null;
  price_label?: string | null;
  price_note?: string | null;
  in_stock?: boolean | null;
  listings_count?: number | null;
  available_count?: number | null;
  total_count?: number | null;
  stock_status?: string | null;
  observed_at?: string;
};

type Summary = {
  source: string;
  gpu_model: string;
  available: number | null;
  total: number | null;
  unit: string;
  stock_status?: string | null;
  unofficial?: boolean;
  kind?: string;
};

type Series = {
  id: string;
  source: string;
  gpu_model: string;
  billing_type?: string;
  kind?: string;
  note?: string;
  points: Array<{ t: string; v: number }>;
};

type SourceRow = {
  source: string;
  url: string;
  method: string;
  cadence: string;
  tos_status: string;
  unofficial: boolean;
  ok: boolean;
  http_status: number | null;
  error: string | null;
  evidence: string | null;
  records: number;
  freshness: string;
  fetched_at: string;
};

type IdleData = {
  fetched_at: string;
  quotes: Row[];
  summaries: Summary[];
  proxy_scores: Array<{
    provider: string;
    gpu_model: string;
    score: number;
    confidence: number;
    explanation: string | null;
    kind: string;
  }>;
  price_series: Series[];
  model_drops: {
    openrouter: Array<{ id: string; name?: string; created?: number; prompt_per_token?: number | null; completion_per_token?: number | null; kind?: string }>;
    huggingface: Array<{ id: string; created_at?: string; downloads?: number; likes?: number; kind?: string }>;
  };
  token_prices: Array<{ id: string; name?: string; prompt_per_token?: number | null; completion_per_token?: number | null; kind?: string }>;
  endpoints: Array<{
    model_id: string;
    provider_name: string;
    tag?: string | null;
    country_codes: string[];
    quantization?: string | null;
    place_note?: string;
  }>;
  where_note?: string;
  tiers: Array<{ provider: string; models_served: number; share_of_queried_models: number | null; note?: string; kind?: string }>;
  single_provider_models: Array<{ model_id: string; provider: string; note?: string; kind?: string }>;
  price_spreads: Array<{
    model_id: string;
    cheapest_provider: string;
    cheapest_prompt_usd_per_million: number;
    median_prompt_usd_per_million: number;
    spread_usd_per_million: number;
    provider_count: number;
    kind?: string;
    note?: string;
  }>;
  uptime: Array<{
    model_id: string;
    provider: string;
    country_codes: string[];
    uptime_last_5m: number | null;
    uptime_last_30m: number | null;
    uptime_last_1d: number | null;
    kind?: string;
  }>;
  queried_model_count?: number;
  indices: Array<{ gpu_model: string; index_value: number; date: string; kind?: string; note?: string }>;
  campuses: Array<{
    epoch_name: string;
    hypergrid_id: string;
    owner: Array<{ name: string; confidence: string | null }>;
    users: Array<{ name: string; confidence: string | null }>;
    country?: string | null;
    address?: string | null;
    note?: string;
    kind?: string;
  }>;
  token_demand: { status: string; http_status?: number | null; message?: string; rows?: Array<{ model?: string; tokens?: number | null; date?: string | null }>; kind?: string };
  google_token_points: Array<{ period: string; tokens_per_minute_billions: number; kind: string; note: string; url: string }>;
  calculator: {
    throughput: Array<{ id: string; label: string; tokens_per_s: number; kind: string; source: string; url: string }>;
    blend: string;
    rents: Array<{ source: string; gpu_model: string; billing_type: string; price_per_gpu_hour_usd: number; kind: string; instance_type?: string }>;
  };
  backtest: { status: string; reason?: string | null; evidence?: string | null; correlation?: number | null; kind?: string };
  sources: SourceRow[];
  limitations: string[];
};

const CHIPS = ["GB300", "B300", "B200", "H200", "H100", "A100", "L40S", "Other"];
const COLORS = ["#d6ef6a", "#7fc4ec", "#ffb4a8", "#e7c26a", "#c4b5fd", "#86efac", "#f9a8d4", "#93c5fd", "#fde68a", "#a5b4fc"];

function formatPacific(value?: string | number | null): string {
  if (value == null || value === "") return "time unavailable";
  const numeric = typeof value === "number" ? value : Number.NaN;
  const date = typeof value === "number"
    ? new Date(numeric < 10_000_000_000 ? numeric * 1000 : numeric)
    : new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  const formatted = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/Los_Angeles",
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).format(date);
  return `${formatted} PT`;
}

function chipOf(gpu: string): string {
  const name = gpu.toUpperCase();
  for (const chip of CHIPS) {
    if (chip !== "Other" && name.includes(chip)) return chip;
  }
  return "Other";
}

function money(value?: number | null): string {
  if (value == null || Number.isNaN(value)) return "not listed";
  return `$${value.toFixed(2)}`;
}

function perMillion(value?: number | null): string {
  if (value == null) return "not listed";
  return `$${(value * 1_000_000).toFixed(3)}`;
}

function pct(value?: number | null): string {
  if (value == null || Number.isNaN(value)) return "not listed";
  return `${value.toFixed(1)}%`;
}

function Tag({ children }: { children: string }) {
  return <span className="sig-tag">{children}</span>;
}

function blendPerToken(prompt: number, completion: number): number {
  return (8 * prompt + completion) / 9;
}

function revenueAt(tokensPerS: number, prompt: number, completion: number, utilization: number): number {
  return tokensPerS * 3600 * blendPerToken(prompt, completion) * utilization;
}

export default function IdleComputeView() {
  const [data, setData] = useState<IdleData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [chip, setChip] = useState("H100");
  const [moreCities, setMoreCities] = useState(false);
  const [moreProxy, setMoreProxy] = useState(false);
  const [rentIndex, setRentIndex] = useState(0);
  const [modelIndex, setModelIndex] = useState(0);
  const [speedId, setSpeedId] = useState("50");
  const [utilization, setUtilization] = useState(50);

  useEffect(() => {
    fetch("./data/idle-compute/latest.json")
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      })
      .then((json: IdleData) => {
        setData(json);
        const gb = (json.calculator?.rents || []).findIndex((rent) => rent.gpu_model === "GB300" && rent.billing_type === "on-demand");
        if (gb >= 0) setRentIndex(gb);
        const deepseek = (json.token_prices || []).findIndex((model) => model.id.includes("deepseek-r1") || model.id.includes("deepseek-v3.2"));
        if (deepseek >= 0) setModelIndex(deepseek);
        setLoading(false);
      })
      .catch((err: Error) => {
        setError(err.message);
        setLoading(false);
      });
  }, []);

  const filtered = useMemo(() => {
    if (!data) return { summaries: [], cities: [], proxies: [], series: [] };
    const summaries = data.summaries.filter((row) => chipOf(row.gpu_model) === chip);
    const cities = data.quotes.filter((row) => row.city && chipOf(row.gpu_model) === chip);
    const proxies = data.proxy_scores.filter((row) => chipOf(row.gpu_model) === chip);
    const series = data.price_series.filter((row) => chipOf(row.gpu_model) === chip);
    return { summaries, cities, proxies, series };
  }, [data, chip]);

  if (loading) return <div className="page page--idle"><p className="cm-status">Loading idle compute data.</p></div>;
  if (error) return <div className="page page--idle"><p className="cm-status">Error loading data: {error}</p></div>;
  if (!data) return <div className="page page--idle"><p className="cm-status">No data available.</p></div>;

  const cityRows = moreCities ? filtered.cities : filtered.cities.slice(0, 24);
  const proxyRows = moreProxy ? filtered.proxies : filtered.proxies.slice(0, 12);
  const atlasHref = (id: string) => {
    const path = pathForPage("atlas", window.location.pathname);
    const joiner = path.includes("?") ? "&" : "?";
    return `${path}${joiner}row=${encodeURIComponent(id)}`;
  };

  return (
    <div className="page page--idle">
      <header className="page__head">
        <p className="overview__eyebrow">GPU market transparency</p>
        <h1 className="page__title">Idle Compute</h1>
        <p className="page__lead">
          Hourly readings of public GPU rental feeds and token prices. The idle score is an estimate. Nothing on this tab is a megawatt, and nothing here is written into the commitment rows.
        </p>
        <p className="cm-note">
          <Tag>FACT</Tag>
          Last pipeline run {formatPacific(data.fetched_at)}. Times on this tab are Pacific Time.
        </p>
      </header>

      <div className="cm-stack">
        <div className="cm-scrollchips" role="tablist" aria-label="GPU family">
          {CHIPS.map((item) => (
            <button key={item} type="button" className="cm-range" aria-pressed={chip === item} onClick={() => { setChip(item); setMoreCities(false); setMoreProxy(false); }}>
              {item}
            </button>
          ))}
        </div>

        <section className="cm-block" aria-labelledby="proxy-scores">
          <h2 id="proxy-scores">Idle proxy</h2>
          <p className="cm-note">
            <Tag>ESTIMATE</Tag>
            0 means the signals we have look tight. 100 means they look slack. Missing signals lower the confidence. They are not filled in. The score uses the cheapest offer for that provider and GPU, not an average across sources.
          </p>
          {proxyRows.length === 0 && <p className="cm-status">No proxy for {chip} in this run.</p>}
          {proxyRows.length > 0 && (
            <div className="idle-table-wrap">
              <table className="idle-table">
                <thead>
                  <tr>
                    <th>Provider</th>
                    <th>GPU</th>
                    <th>Score</th>
                    <th>Confidence</th>
                    <th>Why</th>
                  </tr>
                </thead>
                <tbody>
                  {proxyRows.map((row) => (
                    <tr key={`${row.provider}-${row.gpu_model}`}>
                      <td>{row.provider}</td>
                      <td>{row.gpu_model}</td>
                      <td className="idle-num">{row.score.toFixed(1)}</td>
                      <td className="idle-num">{pct(row.confidence * 100)}</td>
                      <td>{row.explanation}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {filtered.proxies.length > 12 && (
            <button type="button" className="cm-more" onClick={() => setMoreProxy((open) => !open)}>
              {moreProxy ? "Show fewer scores" : `Show all ${filtered.proxies.length} scores`}
            </button>
          )}
        </section>

        <section className="cm-block" aria-labelledby="availability">
          <h2 id="availability">Availability</h2>
          <p className="cm-note">
            <Tag>FACT</Tag>
            Counts use each source's own unit. Shadeform counts regions. Akash and io.net count GPUs. RunPod reports a stock word. A city is shown only when the source names one.
          </p>
          {filtered.summaries.length === 0 && <p className="cm-status">No availability summary for {chip}.</p>}
          {filtered.summaries.length > 0 && (
            <div className="idle-table-wrap">
              <table className="idle-table">
                <thead>
                  <tr>
                    <th>Source</th>
                    <th>GPU</th>
                    <th>Available</th>
                    <th>Total</th>
                    <th>Unit</th>
                  </tr>
                </thead>
                <tbody>
                  {filtered.summaries.map((row, index) => (
                    <tr key={`${row.source}-${row.gpu_model}-${index}`}>
                      <td>{row.source}{row.unofficial ? " (unofficial)" : ""}</td>
                      <td>{row.gpu_model}</td>
                      <td className="idle-num">{row.stock_status || (row.available ?? "not listed")}</td>
                      <td className="idle-num">{row.total ?? "not listed"}</td>
                      <td>{row.unit}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <h3>Cities the source named</h3>
          {cityRows.length === 0 && <p className="cm-status">No source named a city for {chip} in this run.</p>}
          {cityRows.length > 0 && (
            <div className="idle-table-wrap">
              <table className="idle-table">
                <thead>
                  <tr>
                    <th>Source</th>
                    <th>Provider</th>
                    <th>GPU</th>
                    <th>City</th>
                    <th>Price per GPU-hour</th>
                    <th>Billing</th>
                  </tr>
                </thead>
                <tbody>
                  {cityRows.map((row, index) => (
                    <tr key={`${row.provider}-${row.region}-${index}`}>
                      <td>{row.source}</td>
                      <td>{row.provider}</td>
                      <td>{row.gpu_model}</td>
                      <td>{row.city}</td>
                      <td className="idle-num">{money(row.price_per_gpu_hour_usd)} <Tag>{row.price_label || "FACT"}</Tag></td>
                      <td>{row.billing_type}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {filtered.cities.length > 24 && (
            <button type="button" className="cm-more" onClick={() => setMoreCities((open) => !open)}>
              {moreCities ? "Show fewer cities" : `Show all ${filtered.cities.length} cities`}
            </button>
          )}
        </section>

        <section className="cm-block" aria-labelledby="prices">
          <h2 id="prices">Price trends</h2>
          <p className="cm-note">
            <Tag>FACT</Tag>
            Each line is one source. The point is that source's lowest listed price for {chip}. Sources are not averaged. Ornn is the transacted index, kept on its own line. A single point means this is the first stored reading.
          </p>
          <PriceChart series={filtered.series} />
          {data.indices.length > 0 && (
            <div className="idle-table-wrap">
              <table className="idle-table">
                <caption>Ornn OCPI, latest anonymous day. <Tag>FACT</Tag></caption>
                <thead>
                  <tr><th>GPU</th><th>Index</th><th>Date</th></tr>
                </thead>
                <tbody>
                  {data.indices.map((row) => (
                    <tr key={row.gpu_model}>
                      <td>{row.gpu_model}</td>
                      <td className="idle-num">{money(row.index_value)}</td>
                      <td>{formatPacific(row.date)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="cm-note">{data.indices[0]?.note}</p>
        </section>

        <Calculator data={data} rentIndex={rentIndex} setRentIndex={setRentIndex} modelIndex={modelIndex} setModelIndex={setModelIndex} speedId={speedId} setSpeedId={setSpeedId} utilization={utilization} setUtilization={setUtilization} />

        <section className="cm-block" aria-labelledby="demand">
          <h2 id="demand">Token demand</h2>
          {data.token_demand.status === "key_not_set" ? (
            <div className="idle-callout">
              <p><Tag>FACT</Tag> Key not set.</p>
              <p className="cm-note">{data.token_demand.message}</p>
            </div>
          ) : data.token_demand.status === "ok" ? (
            <div className="idle-table-wrap">
              <table className="idle-table">
                <caption><Tag>FACT</Tag> OpenRouter Datasets, CC BY 4.0.</caption>
                <thead><tr><th>Model</th><th>Tokens</th><th>Date</th></tr></thead>
                <tbody>
                  {(data.token_demand.rows || []).slice(0, 12).map((row, index) => (
                    <tr key={`${row.model}-${index}`}>
                      <td>{row.model || "not named"}</td>
                      <td className="idle-num">{row.tokens ?? "not listed"}</td>
                      <td>{row.date ? formatPacific(row.date) : "not listed"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="cm-note"><Tag>FACT</Tag> {data.token_demand.message || "Datasets feed did not return rows."}</p>
          )}
          <h3>Google tokens per minute</h3>
          <p className="cm-note">Dated remarks. No line is drawn between them.</p>
          <ul className="cm-note">
            {data.google_token_points.map((point) => (
              <li key={point.period}>
                <Tag>{point.kind}</Tag> {point.period}: about {point.tokens_per_minute_billions}B tokens per minute. {point.note}{" "}
                <a href={point.url}>Source</a>
              </li>
            ))}
          </ul>
        </section>

        <section className="cm-block" aria-labelledby="drops">
          <h2 id="drops">Model drops</h2>
          <p className="cm-note"><Tag>FACT</Tag> Newest OpenRouter models by created time, and the newest Hugging Face uploads from this run. Alias ids that start with a tilde are left out.</p>
          <div className="idle-table-wrap">
            <table className="idle-table">
              <thead><tr><th>Source</th><th>Model</th><th>Created</th><th>Prompt / 1M</th><th>Output / 1M</th></tr></thead>
              <tbody>
                {data.model_drops.openrouter.slice(0, 15).map((row) => (
                  <tr key={row.id}>
                    <td>OpenRouter</td>
                    <td>{row.name || row.id}</td>
                    <td>{formatPacific(row.created)}</td>
                    <td className="idle-num">{perMillion(row.prompt_per_token)}</td>
                    <td className="idle-num">{perMillion(row.completion_per_token)}</td>
                  </tr>
                ))}
                {data.model_drops.huggingface.slice(0, 15).map((row) => (
                  <tr key={row.id}>
                    <td>Hugging Face</td>
                    <td>{row.id}</td>
                    <td>{formatPacific(row.created_at)}</td>
                    <td>not a token price</td>
                    <td>not a token price</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section className="cm-block" aria-labelledby="where">
          <h2 id="where">Where models run</h2>
          <p className="cm-note"><Tag>FACT</Tag> {data.where_note} Country codes come from the providers API. The endpoint tag is a provider label, not a place.</p>
          {data.endpoints.length === 0 && <p className="cm-status">No endpoint rows in this run.</p>}
          {data.endpoints.length > 0 && (
            <div className="idle-table-wrap">
              <table className="idle-table">
                <thead><tr><th>Model</th><th>Provider</th><th>Countries</th><th>Tag</th></tr></thead>
                <tbody>
                  {data.endpoints.slice(0, 40).map((row, index) => (
                    <tr key={`${row.model_id}-${row.provider_name}-${index}`}>
                      <td>{row.model_id}</td>
                      <td>{row.provider_name}</td>
                      <td>{row.country_codes.length ? row.country_codes.join(", ") : "not listed"}</td>
                      <td>{row.tag || "not listed"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <h3>Lab to campus</h3>
          <p className="cm-note">
            <Tag>FACT</Tag>
            Epoch's user tags, with Epoch's confidence word, linked to a Hypergrid row id. This does not say a model runs at that campus. Epoch megawatts are not shown.
          </p>
          <div className="idle-table-wrap">
            <table className="idle-table">
              <thead><tr><th>Epoch campus</th><th>Users</th><th>Hypergrid row</th></tr></thead>
              <tbody>
                {data.campuses.map((row) => (
                  <tr key={row.hypergrid_id + row.epoch_name}>
                    <td>{row.epoch_name}{row.country ? `, ${row.country}` : ""}</td>
                    <td>{row.users.map((user) => `${user.name} (${user.confidence || "untagged"})`).join(", ")}</td>
                    <td><a href={atlasHref(row.hypergrid_id)}>{row.hypergrid_id}</a></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section className="cm-block" aria-labelledby="structure">
          <h2 id="structure">Provider tiers and gaps</h2>
          <p className="cm-note">
            <Tag>ESTIMATE</Tag>
            Ranked by how many of the {data.queried_model_count || 0} queried models each provider serves. Weekly tokens by provider are not public, so they are not estimated.
          </p>
          <div className="idle-table-wrap">
            <table className="idle-table">
              <thead><tr><th>Provider</th><th>Models served</th><th>Share of queried models</th></tr></thead>
              <tbody>
                {data.tiers.slice(0, 15).map((row) => (
                  <tr key={row.provider}>
                    <td>{row.provider}</td>
                    <td className="idle-num">{row.models_served}</td>
                    <td className="idle-num">{row.share_of_queried_models == null ? "not listed" : pct(row.share_of_queried_models * 100)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <h3>Single-provider models</h3>
          <p className="cm-note"><Tag>FACT</Tag> Among the models whose endpoints were queried this run.</p>
          {data.single_provider_models.length === 0 && <p className="cm-status">None in this query set.</p>}
          <ul className="cm-note">
            {data.single_provider_models.map((row) => (
              <li key={row.model_id}>{row.model_id}: only {row.provider}</li>
            ))}
          </ul>
          <h3>Cheapest versus median prompt price</h3>
          <p className="cm-note"><Tag>FACT</Tag> Within one model's providers. The median is the middle provider, not a blend across GPU rental sources.</p>
          <div className="idle-table-wrap">
            <table className="idle-table">
              <thead><tr><th>Model</th><th>Cheapest</th><th>Median</th><th>Spread</th></tr></thead>
              <tbody>
                {data.price_spreads.map((row) => (
                  <tr key={row.model_id}>
                    <td>{row.model_id}</td>
                    <td>{row.cheapest_provider} <span className="idle-num">${row.cheapest_prompt_usd_per_million.toFixed(3)}</span></td>
                    <td className="idle-num">${row.median_prompt_usd_per_million.toFixed(3)}</td>
                    <td className="idle-num">${row.spread_usd_per_million.toFixed(3)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section className="cm-block" aria-labelledby="uptime">
          <h2 id="uptime">Uptime</h2>
          <p className="cm-note"><Tag>FACT</Tag> OpenRouter endpoint uptime over 5 minutes, 30 minutes, and 1 day. Country only. No data center.</p>
          <div className="idle-table-wrap">
            <table className="idle-table">
              <thead><tr><th>Model</th><th>Provider</th><th>Countries</th><th>5 min</th><th>30 min</th><th>1 day</th></tr></thead>
              <tbody>
                {data.uptime.slice(0, 30).map((row, index) => (
                  <tr key={`${row.model_id}-${row.provider}-${index}`}>
                    <td>{row.model_id}</td>
                    <td>{row.provider}</td>
                    <td>{row.country_codes.length ? row.country_codes.join(", ") : "not listed"}</td>
                    <td className="idle-num">{pct(row.uptime_last_5m)}</td>
                    <td className="idle-num">{pct(row.uptime_last_30m)}</td>
                    <td className="idle-num">{pct(row.uptime_last_1d)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section className="cm-block" aria-labelledby="sources">
          <h2 id="sources">Sources and freshness</h2>
          <p className="cm-note">A source is marked stale after 3 failed runs in a row. io.net and Spheron are unofficial.</p>
          <div className="idle-table-wrap">
            <table className="idle-table">
              <thead>
                <tr><th>Source</th><th>Method</th><th>Cadence</th><th>ToS</th><th>Status</th><th>HTTP</th><th>Checked</th></tr>
              </thead>
              <tbody>
                {data.sources.map((row) => (
                  <tr key={row.source}>
                    <td>
                      <a href={row.url}>{row.source}</a>
                      {row.unofficial ? <Tag>UNOFFICIAL</Tag> : null}
                    </td>
                    <td>{row.method}</td>
                    <td>{row.cadence}</td>
                    <td>{row.tos_status}</td>
                    <td><Tag>{row.freshness.toUpperCase()}</Tag> {row.ok ? `${row.records} records` : row.error}</td>
                    <td className="idle-num">{row.http_status ?? "none"}</td>
                    <td>{formatPacific(row.fetched_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section className="cm-block" aria-labelledby="backtest">
          <h2 id="backtest">FreeInference back-test</h2>
          <p className="cm-note">
            <Tag>FACT</Tag>
            {data.backtest.reason} {data.backtest.correlation == null ? "No correlation is reported." : `Correlation ${data.backtest.correlation}.`}
          </p>
          {data.backtest.evidence && <p className="cm-note">{data.backtest.evidence}</p>}
        </section>

        <section className="cm-block" aria-labelledby="limitations">
          <h2 id="limitations">Known limitations</h2>
          <ul className="cm-note">
            {data.limitations.map((item) => <li key={item}>{item}</li>)}
          </ul>
        </section>

        <p className="cm-credit">
          Built by{" "}
          <a href="https://x.com/davidtphung" target="_blank" rel="noopener noreferrer">David T Phung</a>
        </p>
      </div>
    </div>
  );
}

function PriceChart({ series }: { series: Series[] }) {
  if (series.length === 0) return <p className="cm-status">No price series for this GPU yet.</p>;
  const width = 640;
  const height = 200;
  const pad = { l: 48, r: 12, t: 12, b: 28 };
  const values = series.flatMap((item) => item.points.map((point) => point.v));
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const times = series.flatMap((item) => item.points.map((point) => Date.parse(point.t))).filter((t) => !Number.isNaN(t));
  const tMin = Math.min(...times);
  const tMax = Math.max(...times);
  const tSpan = tMax - tMin || 1;
  const xOf = (t: string, index: number, count: number) => {
    const parsed = Date.parse(t);
    if (Number.isNaN(parsed) || tMax === tMin) {
      return pad.l + ((count <= 1 ? 0.5 : index / Math.max(1, count - 1)) * (width - pad.l - pad.r));
    }
    return pad.l + ((parsed - tMin) / tSpan) * (width - pad.l - pad.r);
  };
  const yOf = (value: number) => pad.t + (1 - (value - min) / span) * (height - pad.t - pad.b);
  return (
    <figure className="idle-chart">
      <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Lowest price by source">
        {[0, 0.5, 1].map((step) => {
          const value = min + span * step;
          const y = yOf(value);
          return (
            <g key={step}>
              <line x1={pad.l} x2={width - pad.r} y1={y} y2={y} className="cm-chart__grid" />
              <text x={4} y={y + 4} className="cm-chart__tick">{`$${value.toFixed(2)}`}</text>
            </g>
          );
        })}
        {series.map((item, index) => {
          const color = COLORS[index % COLORS.length];
          const points = item.points.map((point, pointIndex) => `${xOf(point.t, pointIndex, item.points.length)},${yOf(point.v)}`).join(" ");
          return (
            <g key={item.id}>
              {item.points.length > 1 && <polyline fill="none" stroke={color} strokeWidth="2" points={points} />}
              {item.points.map((point, pointIndex) => (
                <circle key={point.t} cx={xOf(point.t, pointIndex, item.points.length)} cy={yOf(point.v)} r="3.5" fill={color} />
              ))}
            </g>
          );
        })}
      </svg>
      <ul className="cm-chart__legend">
        {series.map((item, index) => (
          <li key={item.id}>
            <span className="cm-chart__swatch" style={{ background: COLORS[index % COLORS.length] }} />
            {item.source}{item.billing_type ? `, ${item.billing_type}` : ""} <Tag>{item.kind || "FACT"}</Tag>
          </li>
        ))}
      </ul>
    </figure>
  );
}

function Calculator({
  data, rentIndex, setRentIndex, modelIndex, setModelIndex, speedId, setSpeedId, utilization, setUtilization,
}: {
  data: IdleData;
  rentIndex: number;
  setRentIndex: (value: number) => void;
  modelIndex: number;
  setModelIndex: (value: number) => void;
  speedId: string;
  setSpeedId: (value: string) => void;
  utilization: number;
  setUtilization: (value: number) => void;
}) {
  const rents = data.calculator.rents;
  const models = data.token_prices.filter((model) => model.prompt_per_token != null && model.completion_per_token != null);
  const speeds = data.calculator.throughput;
  const rent = rents[rentIndex];
  const model = models[modelIndex];
  const speed = speeds.find((item) => item.id === speedId) || speeds[0];
  const util = utilization / 100;
  const full = rent && model && speed ? revenueAt(speed.tokens_per_s, model.prompt_per_token || 0, model.completion_per_token || 0, 1) : null;
  const revenue = full == null ? null : full * util;
  const breakeven = full && full > 0 && rent ? rent.price_per_gpu_hour_usd / full : null;
  const breakevenPct = breakeven == null ? null : Math.max(0, Math.min(1, breakeven)) * 100;
  return (
    <section className="cm-block" aria-labelledby="calculator">
      <h2 id="calculator">Rent versus revenue</h2>
          <p className="cm-note">
            <Tag>FACT</Tag> Inputs are the rent, the token price, and the InferenceX throughput.
          </p>
          <p className="cm-note">
            <Tag>ESTIMATE</Tag> Output is revenue and the break-even utilization. Mix is {data.calculator.blend}.
          </p>
      <div className="idle-form">
        <label>
          GPU rent
          <select value={rentIndex} onChange={(event) => setRentIndex(Number(event.target.value))}>
            {rents.map((item, index) => (
              <option key={`${item.instance_type}-${item.billing_type}-${index}`} value={index}>
                {item.gpu_model} {item.instance_type} {item.billing_type} {money(item.price_per_gpu_hour_usd)} ({item.source})
              </option>
            ))}
          </select>
        </label>
        <label>
          Token price
          <select value={modelIndex} onChange={(event) => setModelIndex(Number(event.target.value))}>
            {models.map((item, index) => (
              <option key={item.id} value={index}>{item.name || item.id}</option>
            ))}
          </select>
        </label>
        <label>
          Per-user speed
          <select value={speed?.id || ""} onChange={(event) => setSpeedId(event.target.value)}>
            {speeds.map((item) => (
              <option key={item.id} value={item.id}>{item.label} ({item.tokens_per_s} tok/s per GPU)</option>
            ))}
          </select>
        </label>
        <label>
          Utilization assumption {utilization}%
          <input type="range" min={0} max={100} value={utilization} onChange={(event) => setUtilization(Number(event.target.value))} />
        </label>
      </div>
      {rent && model && speed && full != null && revenue != null && (
        <div className="idle-callout">
          <p><Tag>FACT</Tag> Rent {money(rent.price_per_gpu_hour_usd)} per GPU-hour. Prompt {perMillion(model.prompt_per_token)} and output {perMillion(model.completion_per_token)} per million tokens. Throughput {speed.tokens_per_s} tok/s.</p>
          <p><Tag>ESTIMATE</Tag> Revenue at this utilization: {money(revenue)} per GPU-hour. Revenue if the GPU stayed full: {money(full)} per GPU-hour.</p>
          <p><Tag>ESTIMATE</Tag> Break-even utilization: {breakeven == null ? "not defined" : `${(breakeven * 100).toFixed(1)}%`}.</p>
          <div className="idle-bar" role="img" aria-label="Utilization against the break-even line">
            <div className="idle-bar__track">
              <div className="idle-bar__fill" style={{ width: `${utilization}%` }} />
              {breakevenPct != null && <div className="idle-bar__mark" style={{ left: `${breakevenPct}%` }} />}
            </div>
          </div>
          <p className="cm-note">The bar is the utilization you set. The mark is the break-even line.</p>
          <p className="cm-note">{speed.source}. <a href={speed.url}>InferenceX</a></p>
        </div>
      )}
    </section>
  );
}
