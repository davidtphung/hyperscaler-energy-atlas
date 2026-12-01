import { useEffect, useMemo, useState } from "react";
import { publicDataUrl } from "../lib/computeMarket";
import {
  calcRentVsRevenue,
  formatCompactCount,
  formatMtok,
  formatPacificDatePT,
  formatPacificPT,
  formatUsd,
  type IdleComputeData,
} from "../lib/idleCompute";
import { BreakevenChart, IDLE_RANGES, IdlePriceChart, type IdleRange } from "./IdleComputeCharts";

const CHIP_ORDER = [
  "All",
  "GB300",
  "B300",
  "B200",
  "H200",
  "H100",
  "A100",
  "L40S",
  "RTX 5090",
  "RTX 4090",
];

const CHART_CHIPS = ["H100", "H200", "B200", "B300", "GB300", "A100", "L40S", "RTX 4090"];

const SECTIONS: Array<{ id: string; label: string }> = [
  { id: "ic-proxy", label: "Idle Proxy" },
  { id: "ic-availability", label: "Availability" },
  { id: "ic-prices", label: "Price Trends" },
  { id: "ic-calc", label: "Rent vs Revenue" },
  { id: "ic-demand", label: "Token Demand" },
  { id: "ic-drops", label: "Model Drops" },
  { id: "ic-where", label: "Where Models Run" },
  { id: "ic-epoch", label: "Epoch Campuses" },
  { id: "ic-tiers", label: "Provider Tiers" },
  { id: "ic-single", label: "Single-Provider" },
  { id: "ic-spread", label: "Price Spread" },
  { id: "ic-uptime", label: "Uptime Board" },
  { id: "ic-backtest", label: "Back-Test" },
  { id: "ic-sources", label: "Sources" },
  { id: "ic-limits", label: "Limitations" },
];

export default function IdleComputeView() {
  const [data, setData] = useState<IdleComputeData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Filters
  const [proxyChip, setProxyChip] = useState("All");
  const [availChip, setAvailChip] = useState("All");
  const [availSource, setAvailSource] = useState("All");
  const [cityOnly, setCityOnly] = useState(false);
  const [availLimit, setAvailLimit] = useState(40);
  const [chartChip, setChartChip] = useState("H100");
  const [chartRange, setChartRange] = useState<IdleRange>("90D");
  const [dropsTab, setDropsTab] = useState<"openrouter" | "hf_trending" | "hf_recent">("openrouter");
  const [whereQuery, setWhereQuery] = useState("");
  const [whereLimit, setWhereLimit] = useState(30);
  const [uptimeLimit, setUptimeLimit] = useState(25);

  // Rent vs Revenue calculator state
  // Default: Verda GB300 $15.01/hr (FACT), InferenceX Peak GB300 DeepSeek R1
  // 2,035.67 output tok/s/GPU (from 18,321 total tok/s/GPU on 8k in / 1k out, FACT),
  // DeepSeek R1-0528 $0.50 in / $2.18 out per 1M (OpenRouter FACT).
  const [rentUsd, setRentUsd] = useState(15.01);
  const [rentSourceLabel, setRentSourceLabel] = useState("Verda pricing page");
  const [outputTokPerSec, setOutputTokPerSec] = useState(2035.67);
  const [throughputSourceLabel, setThroughputSourceLabel] = useState(
    "SemiAnalysis InferenceX (run 2026-06-17, 8k in / 1k out, per GPU)",
  );
  const [promptPerMtok, setPromptPerMtok] = useState(0.5);
  const [completionPerMtok, setCompletionPerMtok] = useState(2.18);
  const [modelSourceLabel, setModelSourceLabel] = useState("OpenRouter /api/v1/models (DeepSeek R1 0528)");
  const [ioRatio, setIoRatio] = useState(8);
  const [utilPct, setUtilPct] = useState(50);

  useEffect(() => {
    let cancelled = false;
    const url = publicDataUrl("data/idle-compute/latest.json");
    fetch(url)
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      })
      .then((json: IdleComputeData) => {
        if (cancelled) return;
        setData(json);
        const gb300Preset = json.calculator_anchors?.rent_presets?.[0];
        if (gb300Preset && gb300Preset.usd_per_gpu_hour > 0) {
          setRentUsd(gb300Preset.usd_per_gpu_hour);
          setRentSourceLabel(gb300Preset.source);
        }
        const r1 = json.calculator_anchors?.model_presets?.find((m) =>
          m.id.includes("deepseek-r1"),
        );
        if (r1?.prompt_per_mtok != null && r1?.completion_per_mtok != null) {
          setPromptPerMtok(r1.prompt_per_mtok);
          setCompletionPerMtok(r1.completion_per_mtok);
          setModelSourceLabel(`OpenRouter /api/v1/models (${r1.name})`);
        }
        setLoading(false);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : "Failed to load idle compute data");
        setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const calc = useMemo(
    () =>
      calcRentVsRevenue({
        rentPerGpuHour: rentUsd,
        outputTokPerSec,
        promptPerMtok,
        completionPerMtok,
        inputOutputRatio: ioRatio,
        utilizationPct: utilPct,
      }),
    [rentUsd, outputTokPerSec, promptPerMtok, completionPerMtok, ioRatio, utilPct],
  );

  const filteredProxies = useMemo(() => {
    if (!data) return [];
    return data.proxy_scores
      .filter((p) => proxyChip === "All" || p.gpu_model === proxyChip)
      .slice()
      .sort((a, b) => a.gpu_model.localeCompare(b.gpu_model) || a.score - b.score);
  }, [data, proxyChip]);

  const quoteSources = useMemo(() => {
    if (!data) return ["All"];
    const set = new Set<string>(data.quotes.map((q) => q.source));
    return ["All", ...Array.from(set).sort()];
  }, [data]);

  const filteredQuotes = useMemo(() => {
    if (!data) return [];
    return data.quotes.filter((q) => {
      if (availChip !== "All" && q.chip_family !== availChip) return false;
      if (availSource !== "All" && q.source !== availSource) return false;
      if (cityOnly && !q.city) return false;
      return true;
    });
  }, [data, availChip, availSource, cityOnly]);

  const activePriceSeries = useMemo(() => {
    if (!data) return [];
    return data.price_series.filter((s) => s.chip_family === chartChip);
  }, [data, chartChip]);

  const filteredWhere = useMemo(() => {
    if (!data) return [];
    const q = whereQuery.trim().toLowerCase();
    if (!q) return data.where_models_run.endpoints;
    return data.where_models_run.endpoints.filter((ep) =>
      `${ep.model_id} ${ep.model_name} ${ep.provider_name} ${ep.tag ?? ""} ${ep.countries.join(" ")}`
        .toLowerCase()
        .includes(q),
    );
  }, [data, whereQuery]);

  if (loading) {
    return (
      <div className="page page--idle">
        <p className="cm-status">Loading idle compute snapshot.</p>
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="page page--idle">
        <p className="cm-status">
          Could not load published idle compute JSON: {error || "No data found."}
        </p>
      </div>
    );
  }

  const liveSourcesOk = data.sources_status.filter((s) => s.status === "ok").length;
  const totalSourcesCount = data.sources_status.length;
  const shadeformFrontier = data.availability_summary.shadeform_by_gpu.filter((g) =>
    ["B200", "B300", "H100", "H200", "A100"].includes(g.gpu_model.toUpperCase()),
  );
  const akashAvail = data.availability_summary.akash_overall;
  const ionet = data.availability_summary.ionet_unofficial;
  const datasets = data.token_demand.openrouter_datasets;
  const bt = data.freeinference_backtest;
  const degradedUptimeCount = data.uptime_board.filter(
    (u) =>
      (u.uptime_last_30m != null && u.uptime_last_30m < 99.9) ||
      (u.uptime_last_1d != null && u.uptime_last_1d < 99.9),
  ).length;

  return (
    <div className="page page--compute page--idle">
      <header className="page__head">
        <p className="overview__eyebrow">Inference economics and market slack</p>
        <h1 className="page__title">Idle Compute Monitor</h1>
        <p className="page__lead">
          Hourly public GPU availability, separate per-source price tracks, OpenRouter inference supply,
          and an honest idle capacity proxy. Dollars never convert to MW.
        </p>
        <p className="ic-freshness">
          <span className="sig-tag">FACT</span>
          <span>
            Last fetched: <strong>{formatPacificPT(data.fetched_at)}</strong>
          </span>
          <span className="ic-pill ic-pill--ok">{liveSourcesOk} live sources</span>
          <span className="ic-pill">{data.quotes.length} quotes</span>
          <span className="ic-pill">{data.proxy_scores.length} proxy scores</span>
        </p>
        <details className="cm-about">
          <summary>About labels and honesty constraint</summary>
          <p className="cm-note">
            <span className="sig-tag">ESTIMATE</span>
            {data.honesty_note}
          </p>
          <p className="cm-note">
            Labels used across this page: <span className="sig-tag">FACT</span> direct API reading or primary
            publication with PT timestamp; <span className="sig-tag">ESTIMATE</span> derived proxy score,
            revenue calculation, or correlation; <span className="sig-tag">CLAIM</span> unverified quote or
            survey statement.
          </p>
        </details>

        <nav className="cm-scrollchips ic-jumps" aria-label="Idle compute sections">
          {SECTIONS.map((sec) => (
            <a key={sec.id} className="cm-range ic-jump" href={`#${sec.id}`}>
              {sec.label}
            </a>
          ))}
        </nav>
      </header>

      <div className="cm-stack">
        {/* Top live summary strip */}
        <section className="ic-kpi-grid" aria-label="Snapshot summary">
          <article className="cm-kpi">
            <p className="cm-kpi__unit">Live Connectors</p>
            <p className="cm-kpi__value">
              {liveSourcesOk} / {totalSourcesCount}
            </p>
            <p className="cm-kpi__time">
              <span className="sig-tag">FACT</span> Pipeline run, {formatPacificPT(data.fetched_at)}
            </p>
          </article>
          <article className="cm-kpi">
            <p className="cm-kpi__unit">Akash Available / Total</p>
            <p className="cm-kpi__value">
              {akashAvail.available_gpus ?? "N/A"} / {akashAvail.total_gpus ?? "N/A"}
            </p>
            <p className="cm-kpi__time">
              <span className="sig-tag">FACT</span> Akash Console API, {formatPacificPT(data.fetched_at)}
            </p>
          </article>
          <article className="cm-kpi">
            <p className="cm-kpi__unit">io.net Idle / Total</p>
            <p className="cm-kpi__value">
              {ionet.idle_gpus ?? "N/A"} / {ionet.total_gpus ?? "N/A"}
            </p>
            <p className="cm-kpi__time">
              <span className="sig-tag">FACT</span> <span className="sig-tag ic-tag--unoff">UNOFFICIAL</span>{" "}
              io.net explorer, {formatPacificPT(data.fetched_at)}
            </p>
          </article>
          <article className="cm-kpi">
            <p className="cm-kpi__unit">FreeInference Fleet Idle</p>
            <p className="cm-kpi__value">
              {bt.freeinference_fleet?.avg_idle_pct != null
                ? `${bt.freeinference_fleet.avg_idle_pct.toFixed(1)}%`
                : "N/A"}
            </p>
            <p className="cm-kpi__time">
              <span className="sig-tag">FACT</span>{" "}
              FreeInference OpenInfra ({bt.freeinference_fleet?.gpus_online ?? 0} GPUs),{" "}
              {formatPacificPT(bt.freeinference_fleet?.generated_at_utc || data.fetched_at)}
            </p>
          </article>
        </section>

        {/* 1. Idle Proxy Scores (ESTIMATE with confidence) */}
        <section className="cm-block" id="ic-proxy" aria-labelledby="h-proxy">
          <h2 id="h-proxy">Idle Capacity Proxy Scores</h2>
          <p className="cm-note">
            <span className="sig-tag">ESTIMATE</span>
            Proxy score from 0 (tight supply / sold out) to 100 (high observable slack), computed per source and
            chip from availability ratios, RunPod stock status, same-source 7-day price softness, and 24-hour
            momentum. Confidence (0 to 100%) drops when a source lacks multi-day history or multiple components.
          </p>

          <div className="cm-scrollchips" role="group" aria-label="Filter proxy scores by GPU">
            {CHIP_ORDER.map((chip) => (
              <button
                key={chip}
                type="button"
                className="cm-range"
                aria-pressed={proxyChip === chip}
                onClick={() => setProxyChip(chip)}
              >
                {chip}
              </button>
            ))}
          </div>

          <div className="cm-cards">
            {filteredProxies.slice(0, 24).map((p) => (
              <article className="cm-card" key={`${p.provider}-${p.gpu_model}`}>
                <div className="ic-card-head">
                  <span className="cm-card__label">{p.gpu_model}</span>
                  <span className="sig-tag">ESTIMATE</span>
                </div>
                <h3 className="cm-card__q">
                  {p.provider}
                  {p.provider.toLowerCase().includes("unofficial") && (
                    <span className="sig-tag ic-tag--unoff">UNOFFICIAL</span>
                  )}
                </h3>
                <p className="cm-card__odds">
                  {p.score.toFixed(1)}
                  <span className="ic-score-denom"> / 100</span>
                </p>
                <div className="ic-meter" aria-hidden="true">
                  <div className="ic-meter__fill" style={{ width: `${Math.max(2, Math.min(100, p.score))}%` }} />
                </div>
                <p className="cm-card__meta">
                  Confidence: <strong>{Math.round(p.confidence * 100)}%</strong>
                </p>
                <p className="cm-card__meta">
                  {p.components.availability != null && `Avail ${(p.components.availability * 100).toFixed(0)}%`}
                  {p.components.price_softness != null && ` | Softness ${(p.components.price_softness * 100).toFixed(0)}%`}
                  {p.components.price_momentum != null && ` | 24h Mom ${(p.components.price_momentum * 100).toFixed(0)}%`}
                </p>
                {p.explanation && <p className="cm-card__src">{p.explanation}</p>}
                <p className="cm-card__src">
                  Source: {p.provider} | Computed {formatPacificPT(p.computed_at)}
                </p>
              </article>
            ))}
          </div>
          {filteredProxies.length === 0 && <p className="cm-status">No proxy scores match that chip filter.</p>}
        </section>

        {/* 2. Availability Table (FACT, city only where a source names one) */}
        <section className="cm-block" id="ic-availability" aria-labelledby="h-avail">
          <h2 id="h-avail">Live GPU Availability Table</h2>
          <p className="cm-note">
            <span className="sig-tag">FACT</span>
            Direct availability and rental quotes as of {formatPacificPT(data.fetched_at)}. City is shown only
            where a source explicitly names a city (Shadeform). Vast.ai, Akash, io.net, RunPod, Verda, and
            Spheron do not report verified city-level data centers.
          </p>

          {/* Shadeform frontier region ratio strip */}
          {shadeformFrontier.length > 0 && (
            <div className="ic-chip-strip" aria-label="Shadeform region availability summary">
              {shadeformFrontier.map((row) => (
                <div className="ic-mini-card" key={row.gpu_model}>
                  <span className="ic-mini-card__k">Shadeform {row.gpu_model}</span>
                  <span className="ic-mini-card__v">
                    {row.available_regions} / {row.total_regions} regions
                  </span>
                  <span className="ic-mini-card__sub">
                    {row.lowest_price_usd != null ? `Lowest ${formatUsd(row.lowest_price_usd)}/hr` : "Sold out"}
                  </span>
                </div>
              ))}
            </div>
          )}

          <div className="ic-controls">
            <label className="ic-field">
              <span>Chip family</span>
              <select
                value={availChip}
                onChange={(e) => {
                  setAvailChip(e.target.value);
                  setAvailLimit(40);
                }}
              >
                {CHIP_ORDER.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </label>
            <label className="ic-field">
              <span>Source</span>
              <select
                value={availSource}
                onChange={(e) => {
                  setAvailSource(e.target.value);
                  setAvailLimit(40);
                }}
              >
                {quoteSources.map((s) => (
                  <option key={s} value={s}>
                    {s}
                  </option>
                ))}
              </select>
            </label>
            <label className="ic-check">
              <input
                type="checkbox"
                checked={cityOnly}
                onChange={(e) => {
                  setCityOnly(e.target.checked);
                  setAvailLimit(40);
                }}
              />
              <span>City-named only (Shadeform)</span>
            </label>
          </div>

          <p className="cm-status">
            Showing {Math.min(availLimit, filteredQuotes.length)} of {filteredQuotes.length} matching rows.
          </p>

          <div className="sig-table-wrap">
            <table className="sig-table">
              <thead>
                <tr>
                  <th>Source</th>
                  <th>Provider</th>
                  <th>GPU</th>
                  <th>Billing</th>
                  <th>Stock / Count</th>
                  <th>Price / GPU-hr</th>
                  <th>City (named only)</th>
                  <th>Observed (PT)</th>
                </tr>
              </thead>
              <tbody>
                {filteredQuotes.slice(0, availLimit).map((q, i) => (
                  <tr key={`${q.source}-${q.provider}-${q.gpu_model}-${q.region ?? ""}-${q.billing_type}-${i}`}>
                    <td>
                      {q.source}
                      {q.unofficial && <span className="sig-tag ic-tag--unoff">UNOFFICIAL</span>}
                    </td>
                    <td>{q.provider}</td>
                    <td className="ic-mono">
                      {q.gpu_model}
                      {q.gpu_count > 1 ? ` (${q.gpu_count}x)` : ""}
                    </td>
                    <td>{q.billing_type}</td>
                    <td className="ic-mono">
                      {q.stock_status
                        ? `Stock: ${q.stock_status}`
                        : q.available_count != null && q.total_count != null
                          ? `${q.available_count} / ${q.total_count}`
                          : q.in_stock === true
                            ? q.listings_count
                              ? `In stock (${q.listings_count})`
                              : "In stock"
                            : q.in_stock === false
                              ? "Sold out"
                              : "List price only"}
                    </td>
                    <td className="ic-mono">{formatUsd(q.price_per_gpu_hour_usd)}</td>
                    <td>{q.city ? `${q.city}${q.country ? `, ${q.country}` : ""}` : "Not named"}</td>
                    <td className="ic-mono">{formatPacificPT(q.observed_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {availLimit < filteredQuotes.length && (
            <button
              type="button"
              className="cm-more"
              onClick={() => setAvailLimit((n) => n + 40)}
            >
              Show more availability rows
            </button>
          )}
        </section>

        {/* 3. Price Trends (each source as its own series, never averaged across sources) */}
        <section className="cm-block" id="ic-prices" aria-labelledby="h-prices">
          <h2 id="h-prices">Price Trends by Source</h2>
          <p className="cm-note">
            <span className="sig-tag">FACT</span>
            Each source is plotted as its own separate series in USD per GPU-hour. Ornn OCPI is a
            transaction-based daily index (90-day H100 history on the free tier). Sources are never averaged
            across units or providers.
          </p>

          <div className="cm-scrollchips" role="group" aria-label="Select GPU chip for price trends">
            {CHART_CHIPS.map((c) => (
              <button
                key={c}
                type="button"
                className="cm-range"
                aria-pressed={chartChip === c}
                onClick={() => setChartChip(c)}
              >
                {c}
              </button>
            ))}
          </div>

          <div className="cm-ranges" role="group" aria-label="Price chart time range">
            {IDLE_RANGES.map((r) => (
              <button
                key={r}
                type="button"
                className="cm-range"
                aria-pressed={chartRange === r}
                onClick={() => setChartRange(r)}
              >
                {r}
              </button>
            ))}
          </div>

          <article className="cm-chart-card">
            <h3>{chartChip} USD per GPU-hour (separate source series)</h3>
            <IdlePriceChart series={activePriceSeries} range={chartRange} chip={chartChip} />
          </article>

          {data.ornn_daily_index.length > 0 && (
            <div className="ic-subblock">
              <h3>Ornn OCPI Daily Transacted Index</h3>
              <p className="cm-note">
                <span className="sig-tag">FACT</span> Transaction-based daily index from Ornn OCPI
                (api.ornnai.com), fetched {formatPacificPT(data.fetched_at)}, kept separate from posted list
                prices.
              </p>
              <div className="ic-chip-strip">
                {data.ornn_daily_index.map((row) => (
                  <div className="ic-mini-card" key={row.series}>
                    <span className="ic-mini-card__k">Ornn OCPI {row.gpu_model}</span>
                    <span className="ic-mini-card__v">{formatUsd(row.value_usd)}/hr</span>
                    <span className="ic-mini-card__sub">
                      FACT | Index {formatPacificDatePT(row.date_utc)}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </section>

        {/* 4. Rent vs Revenue Calculator (FACT inputs, ESTIMATE outputs, separate output + input pieces) */}
        <section className="cm-block" id="ic-calc" aria-labelledby="h-calc">
          <h2 id="h-calc">Rent vs Revenue Calculator</h2>
          <p className="cm-note">
            <span className="sig-tag">FACT</span> inputs (hourly rent from Verda or Ornn OCPI, token prices
            from OpenRouter, throughput from SemiAnalysis InferenceX) produce{" "}
            <span className="sig-tag">ESTIMATE</span> outputs with output (decode) and input (prefill) revenue
            shown separately. As of {formatPacificPT(data.fetched_at)}.
          </p>
          <p className="ic-formula">
            <strong>Plain-English formula:</strong> Output revenue per GPU-hour = output tok/s x 3,600 /
            1,000,000 x output $/1M. Input tok/s = output tok/s x input:output ratio. Input revenue per
            GPU-hour = input tok/s x 3,600 / 1,000,000 x input $/1M. Total revenue at 100% = output revenue +
            input revenue. Break-even utilization (%) = (hourly rent / total revenue at 100%) x 100.
          </p>

          <div className="ic-calc-grid">
            <div className="ic-calc-panel">
              <h3>
                Inputs <span className="sig-tag">FACT</span>
              </h3>
              <label className="ic-field">
                <span>Rent preset (FACT anchor, fetched {formatPacificPT(data.fetched_at)})</span>
                <select
                  onChange={(e) => {
                    const hit = data.calculator_anchors.rent_presets.find(
                      (p) => p.id === e.target.value,
                    );
                    if (hit) {
                      setRentUsd(hit.usd_per_gpu_hour);
                      setRentSourceLabel(hit.source);
                    }
                  }}
                  defaultValue={data.calculator_anchors.rent_presets[0]?.id}
                >
                  {data.calculator_anchors.rent_presets.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.label} ({formatUsd(p.usd_per_gpu_hour)}/hr)
                    </option>
                  ))}
                </select>
              </label>

              <label className="ic-field">
                <span>GPU rent ($/GPU-hour) | Source: {rentSourceLabel}</span>
                <input
                  type="number"
                  min={0.01}
                  step={0.05}
                  value={rentUsd}
                  onChange={(e) => setRentUsd(Math.max(0, Number(e.target.value) || 0))}
                />
              </label>

              <label className="ic-field">
                <span>Throughput preset (InferenceX GB300 NVL72 DeepSeek R1)</span>
                <select
                  onChange={(e) => {
                    const hit = data.calculator_anchors.throughput_presets.find(
                      (p) => p.id === e.target.value,
                    );
                    if (hit) {
                      setOutputTokPerSec(hit.output_tok_s_per_gpu);
                      setThroughputSourceLabel(hit.source);
                    }
                  }}
                  defaultValue="gb300-peak"
                >
                  {data.calculator_anchors.throughput_presets.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.label}
                    </option>
                  ))}
                </select>
              </label>

              <label className="ic-field">
                <span>Output (decode) throughput (tok/s per GPU) | Source: {throughputSourceLabel}</span>
                <input
                  type="number"
                  min={0}
                  step={50}
                  value={outputTokPerSec}
                  onChange={(e) => setOutputTokPerSec(Math.max(0, Number(e.target.value) || 0))}
                />
              </label>

              {data.calculator_anchors.model_presets.length > 0 && (
                <label className="ic-field">
                  <span>Model token price preset (OpenRouter FACT, {formatPacificPT(data.fetched_at)})</span>
                  <select
                    onChange={(e) => {
                      const hit = data.calculator_anchors.model_presets.find(
                        (m) => m.id === e.target.value,
                      );
                      if (hit?.prompt_per_mtok != null && hit?.completion_per_mtok != null) {
                        setPromptPerMtok(hit.prompt_per_mtok);
                        setCompletionPerMtok(hit.completion_per_mtok);
                        setModelSourceLabel(`OpenRouter /api/v1/models (${hit.name})`);
                      }
                    }}
                    defaultValue={
                      data.calculator_anchors.model_presets.find((m) =>
                        m.id.includes("deepseek-r1"),
                      )?.id ?? data.calculator_anchors.model_presets[0]?.id
                    }
                  >
                    {data.calculator_anchors.model_presets.map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.name} ({formatMtok(m.prompt_per_mtok)} in / {formatMtok(m.completion_per_mtok)} out)
                      </option>
                    ))}
                  </select>
                </label>
              )}

              <div className="ic-two-col">
                <label className="ic-field">
                  <span>Input price ($/1M tok)</span>
                  <input
                    type="number"
                    min={0}
                    step={0.01}
                    value={promptPerMtok}
                    onChange={(e) => setPromptPerMtok(Math.max(0, Number(e.target.value) || 0))}
                  />
                </label>
                <label className="ic-field">
                  <span>Output price ($/1M tok)</span>
                  <input
                    type="number"
                    min={0}
                    step={0.01}
                    value={completionPerMtok}
                    onChange={(e) => setCompletionPerMtok(Math.max(0, Number(e.target.value) || 0))}
                  />
                </label>
              </div>
              <p className="cm-card__src">
                <span className="sig-tag">FACT</span> Token price source: {modelSourceLabel}
              </p>

              <div className="ic-two-col">
                <label className="ic-field">
                  <span>Input:Output ratio (derived input: {Math.round(calc.inputTokPerSec).toLocaleString()} tok/s)</span>
                  <input
                    type="number"
                    min={0}
                    step={1}
                    value={ioRatio}
                    onChange={(e) => setIoRatio(Math.max(0, Number(e.target.value) || 0))}
                  />
                </label>
                <label className="ic-field">
                  <span>Utilization: {utilPct}%</span>
                  <input
                    type="range"
                    min={0}
                    max={100}
                    step={1}
                    value={utilPct}
                    onChange={(e) => setUtilPct(Number(e.target.value))}
                  />
                </label>
              </div>
            </div>

            <div className="ic-calc-panel">
              <h3>
                Outputs <span className="sig-tag">ESTIMATE</span>
              </h3>
              <div className="ic-calc-stats">
                <div className="ic-mini-card">
                  <span className="ic-mini-card__k">Output (decode) rev at 100%</span>
                  <span className="ic-mini-card__v">{formatUsd(calc.outputRevenueAt100Pct)}/hr</span>
                  <span className="ic-mini-card__sub">
                    {Math.round(calc.outputTokPerSec).toLocaleString()} out tok/s | At {utilPct}%:{" "}
                    {formatUsd(calc.outputRevenueAtUtil)}/hr
                  </span>
                </div>
                <div className="ic-mini-card">
                  <span className="ic-mini-card__k">Input (prefill) rev at 100%</span>
                  <span className="ic-mini-card__v">{formatUsd(calc.inputRevenueAt100Pct)}/hr</span>
                  <span className="ic-mini-card__sub">
                    {Math.round(calc.inputTokPerSec).toLocaleString()} in tok/s | At {utilPct}%:{" "}
                    {formatUsd(calc.inputRevenueAtUtil)}/hr
                  </span>
                </div>
                <div className="ic-mini-card">
                  <span className="ic-mini-card__k">Combined gross rev at 100%</span>
                  <span className="ic-mini-card__v">{formatUsd(calc.revenueAt100Pct)}/hr</span>
                  <span className="ic-mini-card__sub">
                    At {utilPct}%: {formatUsd(calc.revenueAtUtil)}/hr (net{" "}
                    {calc.netMarginPerHour >= 0 ? "+" : "-"}
                    {formatUsd(Math.abs(calc.netMarginPerHour))}/hr)
                  </span>
                </div>
                <div className="ic-mini-card">
                  <span className="ic-mini-card__k">Break-even utilization</span>
                  <span className="ic-mini-card__v">
                    {calc.breakevenUtilPct == null
                      ? "N/A"
                      : calc.breakevenUtilPct > 100
                        ? `${calc.breakevenUtilPct.toFixed(0)}% (>100%)`
                        : `${calc.breakevenUtilPct.toFixed(1)}%`}
                  </span>
                  <span className="ic-mini-card__sub">
                    Output-only BE:{" "}
                    {calc.outputOnlyBreakevenUtilPct == null
                      ? "N/A"
                      : `${calc.outputOnlyBreakevenUtilPct.toFixed(1)}%`}
                  </span>
                </div>
              </div>

              <BreakevenChart
                rentPerGpuHour={rentUsd}
                outputRevenueAt100Pct={calc.outputRevenueAt100Pct}
                revenueAt100Pct={calc.revenueAt100Pct}
                utilizationPct={utilPct}
                breakevenUtilPct={calc.breakevenUtilPct}
              />
            </div>
          </div>

          {/* Primary-source InferenceX verification and reconciliation */}
          <div className="ic-notice">
            <p>
              <span className="sig-tag">FACT</span>{" "}
              <strong>Primary-source check on InferenceX GB300 NVL72 DeepSeek R1:</strong>{" "}
              <a
                href="https://inferencex.semianalysis.com/run/deepseek-r1-on-gb300-nvl72"
                target="_blank"
                rel="noopener noreferrer"
              >
                inferencex.semianalysis.com/run/deepseek-r1-on-gb300-nvl72
              </a>{" "}
              (run date Jun 17, 2026; verified Dec 1, 2026 PT). The headline 6,079 tokens/s figure is confirmed{" "}
              <strong>per GPU</strong> (not per rack or per node) and measures <strong>total tokens/s</strong>{" "}
              (8k input + 1k output = 9 parts total: InferenceX Table 1 shows $2.31/GPU-hr / 21.88M tokens/hr =
              $0.11 per 1M total tokens, and $5.00/GPU-hr = $0.23 per 1M total tokens). Splitting by 9 (8:1)
              gives 675.4 output tok/s + 5,403.6 input tok/s per GPU.
            </p>
          </div>

          <div className="sig-table-wrap">
            <table className="sig-table">
              <thead>
                <tr>
                  <th>Operating Point (R1 $0.50/$2.18 vs Verda $15.01)</th>
                  <th>Label</th>
                  <th>Out tok/s</th>
                  <th>In tok/s (8:1)</th>
                  <th>Out $/hr</th>
                  <th>In $/hr</th>
                  <th>Total $/hr</th>
                  <th>Break-even</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>InferenceX 50 tok/s/user (6,079 total tok/s/GPU)</td>
                  <td><span className="sig-tag">ESTIMATE</span></td>
                  <td className="ic-mono">675.4</td>
                  <td className="ic-mono">5,403.6</td>
                  <td className="ic-mono">$5.30</td>
                  <td className="ic-mono">$9.73</td>
                  <td className="ic-mono">$15.03</td>
                  <td className="ic-mono">99.9%</td>
                </tr>
                <tr>
                  <td>Morph / skeptrune ~$34/hr case (~13,750 total tok/s/GPU)</td>
                  <td><span className="sig-tag">CLAIM</span></td>
                  <td className="ic-mono">1,527.8</td>
                  <td className="ic-mono">12,222.2</td>
                  <td className="ic-mono">$11.99</td>
                  <td className="ic-mono">$22.00</td>
                  <td className="ic-mono">$33.99</td>
                  <td className="ic-mono">44.2%</td>
                </tr>
                <tr>
                  <td>InferenceX Peak batch (18,321 total tok/s/GPU, slow per-user)</td>
                  <td><span className="sig-tag">ESTIMATE</span></td>
                  <td className="ic-mono">2,035.7</td>
                  <td className="ic-mono">16,285.3</td>
                  <td className="ic-mono">$15.98</td>
                  <td className="ic-mono">$29.31</td>
                  <td className="ic-mono">$45.29</td>
                  <td className="ic-mono">33.1%</td>
                </tr>
                <tr>
                  <td>Sensitivity: if 6,079 were decode-only (54,711 total, 3x above InferenceX peak)</td>
                  <td><span className="sig-tag">ESTIMATE</span></td>
                  <td className="ic-mono">6,079.0</td>
                  <td className="ic-mono">48,632.0</td>
                  <td className="ic-mono">$47.71</td>
                  <td className="ic-mono">$87.54</td>
                  <td className="ic-mono">$135.25</td>
                  <td className="ic-mono">11.1%</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        {/* 5. Token Demand (OpenRouter Datasets behind OPENROUTER_API_KEY + key-not-set state) */}
        <section className="cm-block" id="ic-demand" aria-labelledby="h-demand">
          <h2 id="h-demand">Token Demand</h2>
          <p className="cm-note">
            <span className="sig-tag">FACT</span>
            Sanctioned token volume comes from the OpenRouter Datasets API (CC BY 4.0) behind{" "}
            <code>OPENROUTER_API_KEY</code>. Checked {formatPacificPT(data.fetched_at)}. OpenRouter web pages
            are never scraped.
          </p>

          {datasets.status === "key_not_set" ? (
            <div className="ic-notice">
              <p>
                <span className="sig-tag">KEY NOT SET</span>{" "}
                <strong>OPENROUTER_API_KEY is not set</strong>
              </p>
              <p className="cm-note">
                {datasets.message ||
                  "Set OPENROUTER_API_KEY in the pipeline environment to pull daily/weekly tokens for the top 50 models plus an other row from /api/v1/datasets/rankings-daily (HTTP 401 without key)."}
              </p>
              <p className="cm-note">
                License: {datasets.license || "CC BY 4.0"}. Citation: {datasets.citation || "Source: OpenRouter (openrouter.ai/rankings)"}.
              </p>
            </div>
          ) : datasets.status === "ok" && datasets.rows.length > 0 ? (
            <div className="sig-table-wrap">
              <table className="sig-table">
                <thead>
                  <tr>
                    <th>Model</th>
                    <th>Tokens</th>
                    <th>Share / Period</th>
                  </tr>
                </thead>
                <tbody>
                  {datasets.rows.slice(0, 20).map((row, idx) => (
                    <tr key={idx}>
                      <td className="ic-mono">{String(row.model ?? row.model_id ?? row.slug ?? "Unknown")}</td>
                      <td className="ic-mono">{String(row.tokens ?? row.total_tokens ?? "N/A")}</td>
                      <td>{String(row.date ?? row.period ?? "Latest")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="cm-status">OpenRouter Datasets error: {datasets.error || "No rows returned."}</p>
          )}

          {data.token_demand.earnings_reference_points.map((pt) => (
            <div className="cm-row" key={pt.source}>
              <span>
                <a href={pt.url} target="_blank" rel="noopener noreferrer">
                  {pt.source}
                </a>
              </span>
              <span>
                <span className="sig-tag">{pt.stated_label}</span> {pt.stated_metric}.{" "}
                <span className="sig-tag">{pt.derived_label}</span> {pt.derived_weekly_tokens}. {pt.note}
              </span>
            </div>
          ))}
        </section>

        {/* 6. Model Drops (OpenRouter created dates + Hugging Face) */}
        <section className="cm-block" id="ic-drops" aria-labelledby="h-drops">
          <h2 id="h-drops">Model Drops</h2>
          <p className="cm-note">
            <span className="sig-tag">FACT</span>
            Newest model releases from OpenRouter (/api/v1/models created dates) and Hugging Face Hub API.
            Fetched {formatPacificPT(data.fetched_at)}. Timestamps in PT.
          </p>

          <div className="cm-scrollchips" role="group" aria-label="Model drops feed selector">
            <button
              type="button"
              className="cm-range"
              aria-pressed={dropsTab === "openrouter"}
              onClick={() => setDropsTab("openrouter")}
            >
              OpenRouter Newest ({data.model_drops.openrouter.length})
            </button>
            <button
              type="button"
              className="cm-range"
              aria-pressed={dropsTab === "hf_trending"}
              onClick={() => setDropsTab("hf_trending")}
            >
              Hugging Face Trending ({data.model_drops.huggingface_trending.length})
            </button>
            <button
              type="button"
              className="cm-range"
              aria-pressed={dropsTab === "hf_recent"}
              onClick={() => setDropsTab("hf_recent")}
            >
              Hugging Face Newest ({data.model_drops.huggingface_recent.length})
            </button>
          </div>

          {dropsTab === "openrouter" ? (
            <div className="sig-table-wrap">
              <table className="sig-table">
                <thead>
                  <tr>
                    <th>Model</th>
                    <th>Created (PT)</th>
                    <th>Prompt / 1M</th>
                    <th>Completion / 1M</th>
                    <th>Context</th>
                  </tr>
                </thead>
                <tbody>
                  {data.model_drops.openrouter.slice(0, 20).map((m) => (
                    <tr key={m.id}>
                      <td>
                        <strong>{m.name}</strong>
                        <span className="sig-id">{m.id}</span>
                      </td>
                      <td className="ic-mono">{formatPacificDatePT(m.created_utc)}</td>
                      <td className="ic-mono">{formatMtok(m.prompt_per_mtok)}</td>
                      <td className="ic-mono">{formatMtok(m.completion_per_mtok)}</td>
                      <td className="ic-mono">
                        {m.context_length ? formatCompactCount(m.context_length) : "N/A"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="sig-table-wrap">
              <table className="sig-table">
                <thead>
                  <tr>
                    <th>Model (Hugging Face)</th>
                    <th>Created (PT)</th>
                    <th>Downloads</th>
                    <th>Likes</th>
                    <th>Task / Library</th>
                  </tr>
                </thead>
                <tbody>
                  {(dropsTab === "hf_trending"
                    ? data.model_drops.huggingface_trending
                    : data.model_drops.huggingface_recent
                  )
                    .slice(0, 20)
                    .map((m) => (
                      <tr key={m.id}>
                        <td>
                          <a href={m.url} target="_blank" rel="noopener noreferrer">
                            {m.id}
                          </a>
                        </td>
                        <td className="ic-mono">{formatPacificDatePT(m.created_utc)}</td>
                        <td className="ic-mono">{formatCompactCount(m.downloads)}</td>
                        <td className="ic-mono">{formatCompactCount(m.likes)}</td>
                        <td>{[m.pipeline_tag, m.library_name].filter(Boolean).join(" / ") || "Not tagged"}</td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        {/* 7. Where Models Run (provider and country only, explicit note: OpenRouter never names a data center) */}
        <section className="cm-block" id="ic-where" aria-labelledby="h-where">
          <h2 id="h-where">Where Models Run</h2>
          <div className="ic-notice">
            <p>
              <span className="sig-tag">FACT</span> Source: OpenRouter /api/v1/models/*/endpoints and
              /api/v1/providers, fetched {formatPacificPT(data.fetched_at)}. {data.where_models_run.note}
            </p>
          </div>

          <div className="ic-chip-strip" aria-label="OpenRouter providers by country code">
            {Object.entries(data.where_models_run.provider_countries)
              .slice(0, 8)
              .map(([cc, count]) => (
                <div className="ic-mini-card" key={cc}>
                  <span className="ic-mini-card__k">Country {cc}</span>
                  <span className="ic-mini-card__v">{count} providers</span>
                </div>
              ))}
          </div>

          <label className="cm-search-label" htmlFor="ic-where-search">
            Filter model endpoints by model, provider, or country code
          </label>
          <input
            id="ic-where-search"
            className="cm-search"
            type="search"
            value={whereQuery}
            onChange={(e) => {
              setWhereQuery(e.target.value);
              setWhereLimit(30);
            }}
            placeholder="e.g. deepseek, wafer, US, FI"
          />

          <p className="cm-status">
            Showing {Math.min(whereLimit, filteredWhere.length)} of {filteredWhere.length} tracked endpoints.
          </p>

          <div className="sig-table-wrap">
            <table className="sig-table">
              <thead>
                <tr>
                  <th>Model</th>
                  <th>Inference Provider</th>
                  <th>Region Tag</th>
                  <th>Countries</th>
                  <th>Quant</th>
                  <th>Blended / 1M</th>
                </tr>
              </thead>
              <tbody>
                {filteredWhere.slice(0, whereLimit).map((ep, idx) => (
                  <tr key={`${ep.model_id}-${ep.provider_name}-${ep.tag ?? ""}-${idx}`}>
                    <td>
                      {ep.model_name}
                      <span className="sig-id">{ep.model_id}</span>
                    </td>
                    <td>
                      {ep.provider_name}
                      {ep.hypergrid_overlap && <span className="sig-tag">HYPERGRID</span>}
                    </td>
                    <td className="ic-mono">{ep.tag || "Not tagged"}</td>
                    <td className="ic-mono">
                      {ep.countries.length > 0 ? ep.countries.join(", ") : "Not listed"}
                    </td>
                    <td className="ic-mono">{ep.quantization || "N/A"}</td>
                    <td className="ic-mono">{formatMtok(ep.blended_per_mtok)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {whereLimit < filteredWhere.length && (
            <button
              type="button"
              className="cm-more"
              onClick={() => setWhereLimit((n) => n + 30)}
            >
              Show more endpoints
            </button>
          )}
        </section>

        {/* 8. Epoch Lab-to-Campus Panel (linked to Hypergrid data.json row IDs, NO MW) */}
        <section className="cm-block" id="ic-epoch" aria-labelledby="h-epoch">
          <h2 id="h-epoch">Epoch AI Lab-to-Campus Map</h2>
          <p className="cm-note">
            <span className="sig-tag">FACT</span>
            Source: Epoch AI data_centers.csv (CC-BY), fetched {formatPacificPT(data.fetched_at)}.{" "}
            {data.epoch_campuses.note} ({data.epoch_campuses.links.length} matched campuses out of{" "}
            {data.epoch_campuses.total_epoch_rows} Epoch CSV rows). Each campus links directly to its verified
            Hypergrid atlas row ID. No MW figures are shown or imported.
          </p>

          <div className="sig-table-wrap">
            <table className="sig-table">
              <thead>
                <tr>
                  <th>Epoch Campus</th>
                  <th>Owner (Epoch)</th>
                  <th>Lab Users (Epoch confidence)</th>
                  <th>Hypergrid Row ID</th>
                  <th>Country</th>
                </tr>
              </thead>
              <tbody>
                {data.epoch_campuses.links.map((link) => (
                  <tr key={link.hypergrid_id}>
                    <td>
                      <strong>{link.epoch_campus}</strong>
                    </td>
                    <td>
                      {link.owner || "Unknown"}
                      {link.owner_confidence ? ` (${link.owner_confidence})` : ""}
                    </td>
                    <td>
                      {link.users.length > 0
                        ? link.users.map((u) => `${u.lab} (${u.confidence})`).join(", ")
                        : "Not tagged"}
                    </td>
                    <td className="ic-mono">
                      <a href={`/?row=${encodeURIComponent(link.hypergrid_id)}`}>{link.hypergrid_id}</a>
                    </td>
                    <td>{link.country || "N/A"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        {/* 9. Provider Tiers */}
        <section className="cm-block" id="ic-tiers" aria-labelledby="h-tiers">
          <h2 id="h-tiers">Inference Provider Tiers</h2>
          <p className="cm-note">
            <span className="sig-tag">FACT</span> Source: OpenRouter /endpoints, fetched{" "}
            {formatPacificPT(data.fetched_at)}. {data.provider_tiers.note}
          </p>

          <div className="sig-table-wrap">
            <table className="sig-table">
              <thead>
                <tr>
                  <th>Provider</th>
                  <th>Tier</th>
                  <th>Models Served</th>
                  <th>Tracked Share</th>
                  <th>Countries</th>
                  <th>Avg 1d Uptime</th>
                </tr>
              </thead>
              <tbody>
                {data.provider_tiers.providers.slice(0, 25).map((p) => (
                  <tr key={p.provider_name}>
                    <td>
                      <strong>{p.provider_name}</strong>
                      {p.hypergrid_overlap && <span className="sig-tag">HYPERGRID</span>}
                    </td>
                    <td>{p.tier}</td>
                    <td className="ic-mono">
                      {p.models_served} ({p.endpoints_count} eps)
                    </td>
                    <td className="ic-mono">{p.tracked_coverage_pct.toFixed(1)}%</td>
                    <td className="ic-mono">{p.countries.length > 0 ? p.countries.join(", ") : "N/A"}</td>
                    <td className="ic-mono">
                      {p.avg_uptime_1d != null ? `${p.avg_uptime_1d.toFixed(2)}%` : "N/A"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        {/* 10. Single-Provider Models */}
        <section className="cm-block" id="ic-single" aria-labelledby="h-single">
          <h2 id="h-single">Single-Provider Models (Supply Gaps)</h2>
          <p className="cm-note">
            <span className="sig-tag">FACT</span> Source: OpenRouter /endpoints, fetched{" "}
            {formatPacificPT(data.fetched_at)}. Tracked models currently served by only one inference provider
            on OpenRouter, indicating single-source concentration or onboarding opportunity.
          </p>

          <div className="sig-table-wrap">
            <table className="sig-table">
              <thead>
                <tr>
                  <th>Model</th>
                  <th>Sole Provider</th>
                  <th>Countries</th>
                  <th>Prompt / 1M</th>
                  <th>Completion / 1M</th>
                  <th>1d Uptime</th>
                </tr>
              </thead>
              <tbody>
                {data.single_provider_models.map((m) => (
                  <tr key={m.model_id}>
                    <td>
                      <strong>{m.model_name}</strong>
                      <span className="sig-id">{m.model_id}</span>
                    </td>
                    <td>{m.provider_name}</td>
                    <td className="ic-mono">{m.countries.length > 0 ? m.countries.join(", ") : "N/A"}</td>
                    <td className="ic-mono">{formatMtok(m.prompt_per_mtok)}</td>
                    <td className="ic-mono">{formatMtok(m.completion_per_mtok)}</td>
                    <td className="ic-mono">
                      {m.uptime_last_1d != null ? `${m.uptime_last_1d.toFixed(2)}%` : "N/A"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        {/* 11. Cheapest vs Median Price Spread */}
        <section className="cm-block" id="ic-spread" aria-labelledby="h-spread">
          <h2 id="h-spread">Cheapest vs Median Provider Price Spread</h2>
          <p className="cm-note">
            <span className="sig-tag">FACT</span> Source: OpenRouter /endpoints, fetched{" "}
            {formatPacificPT(data.fetched_at)}. Blended (8:1 input:output) token price spread across OpenRouter
            providers serving the same model.
          </p>

          <div className="sig-table-wrap">
            <table className="sig-table">
              <thead>
                <tr>
                  <th>Model</th>
                  <th>Providers</th>
                  <th>Cheapest Provider</th>
                  <th>Cheapest Blended</th>
                  <th>Median Blended</th>
                  <th>Discount vs Median</th>
                  <th>Max / Min</th>
                </tr>
              </thead>
              <tbody>
                {data.price_spreads.map((s) => (
                  <tr key={s.model_id}>
                    <td>
                      <strong>{s.model_name}</strong>
                      <span className="sig-id">{s.model_id}</span>
                    </td>
                    <td className="ic-mono">{s.provider_count}</td>
                    <td>{s.cheapest_provider}</td>
                    <td className="ic-mono">{formatMtok(s.cheapest_blended_per_mtok)}</td>
                    <td className="ic-mono">{formatMtok(s.median_blended_per_mtok)}</td>
                    <td className="ic-mono">-{s.cheapest_vs_median_discount_pct.toFixed(1)}%</td>
                    <td className="ic-mono">
                      {s.max_to_min_ratio != null ? `${s.max_to_min_ratio.toFixed(2)}x` : "N/A"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        {/* 12. Uptime Board */}
        <section className="cm-block" id="ic-uptime" aria-labelledby="h-uptime">
          <h2 id="h-uptime">Inference Endpoint Uptime Board</h2>
          <p className="cm-note">
            <span className="sig-tag">FACT</span> Source: OpenRouter /endpoints, fetched{" "}
            {formatPacificPT(data.fetched_at)}. Live 5-minute, 30-minute, and 1-day uptime readings sorted with
            lowest 30-minute uptime first as a stress signal. {degradedUptimeCount} of{" "}
            {data.uptime_board.length} tracked endpoints are below 99.9% uptime.
          </p>

          <div className="sig-table-wrap">
            <table className="sig-table">
              <thead>
                <tr>
                  <th>Model</th>
                  <th>Provider</th>
                  <th>Tag</th>
                  <th>5m Uptime</th>
                  <th>30m Uptime</th>
                  <th>1d Uptime</th>
                </tr>
              </thead>
              <tbody>
                {data.uptime_board.slice(0, uptimeLimit).map((u, idx) => (
                  <tr key={`${u.model_id}-${u.provider_name}-${u.tag ?? ""}-${idx}`}>
                    <td>{u.model_name}</td>
                    <td>{u.provider_name}</td>
                    <td className="ic-mono">{u.tag || "N/A"}</td>
                    <td className="ic-mono">
                      {u.uptime_last_5m != null ? `${u.uptime_last_5m.toFixed(1)}%` : "N/A"}
                    </td>
                    <td
                      className={`ic-mono ${
                        u.uptime_last_30m != null && u.uptime_last_30m < 99
                          ? "ic-warn"
                          : ""
                      }`}
                    >
                      {u.uptime_last_30m != null ? `${u.uptime_last_30m.toFixed(1)}%` : "N/A"}
                    </td>
                    <td
                      className={`ic-mono ${
                        u.uptime_last_1d != null && u.uptime_last_1d < 99 ? "ic-warn" : ""
                      }`}
                    >
                      {u.uptime_last_1d != null ? `${u.uptime_last_1d.toFixed(1)}%` : "N/A"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {uptimeLimit < data.uptime_board.length && (
            <button
              type="button"
              className="cm-more"
              onClick={() => setUptimeLimit((n) => n + 25)}
            >
              Show more uptime rows
            </button>
          )}
        </section>

        {/* 13. FreeInference Back-Test */}
        <section className="cm-block" id="ic-backtest" aria-labelledby="h-backtest">
          <h2 id="h-backtest">FreeInference Back-Test Correlation</h2>
          <p className="cm-note">
            <span className="sig-tag">ESTIMATE</span> Sources: FreeInference OpenInfra telemetry + Hypergrid
            compute-market history snapshots. Computed {formatPacificPT(data.fetched_at)}. {bt.method}
          </p>

          <div className="ic-kpi-grid">
            <article className="cm-kpi">
              <p className="cm-kpi__unit">Overlapping UTC Hours (n)</p>
              <p className="cm-kpi__value">{bt.sample_size}</p>
              <p className="cm-kpi__time">
                <span className="sig-tag">FACT</span>{" "}
                {bt.window_start_utc && bt.window_end_utc
                  ? `${formatPacificDatePT(bt.window_start_utc)} to ${formatPacificDatePT(bt.window_end_utc)}`
                  : "No overlapping window"}
              </p>
            </article>
            <article className="cm-kpi">
              <p className="cm-kpi__unit">Fleet Basket Pearson r</p>
              <p className="cm-kpi__value">
                {bt.pearson_r != null ? bt.pearson_r.toFixed(3) : "N/A"}
              </p>
              <p className="cm-kpi__time">
                <span className="sig-tag">ESTIMATE</span> Spearman rho:{" "}
                {bt.spearman_rho != null ? bt.spearman_rho.toFixed(3) : "N/A"}
              </p>
            </article>
            <article className="cm-kpi">
              <p className="cm-kpi__unit">H200 Proxy Pearson r</p>
              <p className="cm-kpi__value">
                {bt.h200_pearson_r != null ? bt.h200_pearson_r.toFixed(3) : "N/A"}
              </p>
              <p className="cm-kpi__time">
                <span className="sig-tag">ESTIMATE</span> Spearman rho:{" "}
                {bt.h200_spearman_rho != null ? bt.h200_spearman_rho.toFixed(3) : "N/A"} (n=
                {bt.h200_sample_size})
              </p>
            </article>
            <article className="cm-kpi">
              <p className="cm-kpi__unit">Live FreeInference Util</p>
              <p className="cm-kpi__value">
                {bt.freeinference_fleet?.avg_utilization_pct != null
                  ? `${bt.freeinference_fleet.avg_utilization_pct.toFixed(1)}%`
                  : "N/A"}
              </p>
              <p className="cm-kpi__time">
                <span className="sig-tag">FACT</span> FreeInference,{" "}
                {formatPacificPT(bt.freeinference_fleet?.generated_at_utc || data.fetched_at)} | Cache hit:{" "}
                {bt.freeinference_fleet?.cache_hit_rate != null
                  ? `${(bt.freeinference_fleet.cache_hit_rate * 100).toFixed(1)}%`
                  : "N/A"}
              </p>
            </article>
          </div>

          <ul className="ic-list">
            {bt.caveats.map((c, idx) => (
              <li key={idx}>{c}</li>
            ))}
          </ul>
        </section>

        {/* 14. Sources and Freshness Badges */}
        <section className="cm-block" id="ic-sources" aria-labelledby="h-sources">
          <h2 id="h-sources">Sources and Freshness</h2>
          <p className="cm-note">
            <span className="sig-tag">FACT</span>
            Every live connector and audited non-live source with its HTTP status, method, cadence, ToS status,
            and last successful fetch in PT. Data-quality gate:{" "}
            <strong>
              {data.quality_gate?.passed === false ? "FAILED" : "PASSED"}
            </strong>{" "}
            ({data.quality_gate?.checked_quotes ?? data.quotes.length} priced quotes and{" "}
            {data.quality_gate?.checked_indices ?? 0} index rows checked against per-GPU-class bounds;{" "}
            {data.quality_gate?.degraded_sources?.length ?? 0} degraded sources).
          </p>

          <div className="sig-table-wrap">
            <table className="sig-table">
              <thead>
                <tr>
                  <th>Source</th>
                  <th>Status</th>
                  <th>HTTP</th>
                  <th>Records</th>
                  <th>Method / Cadence</th>
                  <th>ToS</th>
                  <th>Last Fetched (PT)</th>
                  <th>Notes</th>
                </tr>
              </thead>
              <tbody>
                {data.sources_status.map((s) => (
                  <tr key={s.source}>
                    <td>
                      <a href={s.url} target="_blank" rel="noopener noreferrer">
                        {s.source}
                      </a>
                      {s.unofficial && <span className="sig-tag ic-tag--unoff">UNOFFICIAL</span>}
                    </td>
                    <td>
                      <span className={`ic-pill ic-pill--${s.status}`}>{s.status.replace("_", " ")}</span>
                    </td>
                    <td className="ic-mono">{s.http_status ?? "N/A"}</td>
                    <td className="ic-mono">{s.records_count}</td>
                    <td>
                      {s.method} / {s.cadence}
                    </td>
                    <td>{s.tos_status}</td>
                    <td className="ic-mono">
                      {s.last_successful_fetch ? formatPacificPT(s.last_successful_fetch) : "Not fetched"}
                    </td>
                    <td>{s.note || s.last_error || ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        {/* 15. Known Limitations */}
        <section className="cm-block" id="ic-limits" aria-labelledby="h-limits">
          <h2 id="h-limits">Known Limitations</h2>
          <ul className="ic-list">
            <li>
              <strong>Proxy is an ESTIMATE, not true idle compute:</strong> No public API reports private
              utilization inside hyperscalers or enterprise clusters. Proxy scores reflect public rental supply
              and pricing slack only.
            </li>
            <li>
              <strong>Never convert dollars to MW:</strong> GPU rental prices, token revenue estimates, and
              OpenRouter statistics stay in dollars and tokens. They never enter Hypergrid data.json commitment
              rows or MW totals.
            </li>
            <li>
              <strong>OpenRouter never names a data center:</strong> The Where Models Run panel stops strictly
              at provider name, region tag, and provider country codes.
            </li>
            <li>
              <strong>Unofficial endpoints may break:</strong> io.net and Spheron use undocumented public
              endpoints and are labeled UNOFFICIAL throughout the UI and data files.
            </li>
            <li>
              <strong>Cloudflare blocking varies by runner IP:</strong> Akash Console API returned HTTP 200 on
              this run, but Cloudflare may challenge GitHub Actions or curl clients on some IPs; the connector
              detects HTML challenges and fails gracefully.
            </li>
            <li>
              <strong>OpenRouter Datasets requires an API key:</strong> Weekly token totals stay in a clear key
              not set state until OPENROUTER_API_KEY is configured. Web pages on openrouter.ai are never scraped.
            </li>
            <li>
              <strong>FreeInference back-test is a small pilot:</strong> Current overlap is {bt.sample_size} UTC
              hours over 3 days against a 6-online-GPU academic fleet. Longer hourly history is needed before
              drawing statistical conclusions.
            </li>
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
