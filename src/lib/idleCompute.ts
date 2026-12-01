export interface IdleQuote {
  source: string;
  source_url: string;
  unofficial: boolean;
  provider: string;
  gpu_model: string;
  chip_family: string;
  gpu_count: number;
  region: string | null;
  city: string | null;
  country: string | null;
  billing_type: string;
  price_per_gpu_hour_usd: number | null;
  currency_original: string;
  in_stock: boolean | null;
  listings_count: number | null;
  total_count: number | null;
  available_count: number | null;
  hired_count: number | null;
  stock_status: string | null;
  observed_at: string;
  label: "FACT";
}

export interface IdleProxyRow {
  provider: string;
  gpu_model: string;
  score: number;
  confidence: number;
  components: {
    availability: number | null;
    price_softness: number | null;
    price_momentum: number | null;
    marketplace_slack: number | null;
    demand_pressure: number | null;
  };
  explanation: string | null;
  computed_at: string;
  label: "ESTIMATE";
}

export interface PriceSeriesPoint {
  t_utc: string;
  v: number;
}

export interface PriceSeries {
  id: string;
  name: string;
  chip_family: string;
  source: string;
  kind: string;
  unofficial: boolean;
  label: "FACT";
  unit: string;
  url: string;
  points: PriceSeriesPoint[];
}

export interface OrnnDailyRow {
  gpu_model: string;
  series: string;
  value_usd: number;
  date_utc: string;
  unit: string;
}

export interface OpenRouterModelDrop {
  id: string;
  name: string;
  author: string;
  is_alias: boolean;
  created_ts: number | null;
  created_utc: string | null;
  context_length: number | null;
  prompt_per_mtok: number | null;
  completion_per_mtok: number | null;
  cache_read_per_mtok: number | null;
  blended_per_mtok: number | null;
  hugging_face_id: string | null;
}

export interface HFModelDrop {
  id: string;
  author: string;
  created_utc: string | null;
  downloads: number;
  likes: number;
  trending_score: number | null;
  pipeline_tag: string | null;
  library_name: string | null;
  url: string;
  tags: string[];
}

export interface WhereModelRunsRow {
  model_id: string;
  model_name: string;
  provider_name: string;
  tag: string | null;
  countries: string[];
  headquarters: string | null;
  hypergrid_overlap: boolean;
  quantization: string | null;
  prompt_per_mtok: number | null;
  completion_per_mtok: number | null;
  blended_per_mtok: number | null;
  uptime_last_5m: number | null;
  uptime_last_30m: number | null;
  uptime_last_1d: number | null;
  latency_last_30m: number | null;
  throughput_last_30m: number | null;
  status: number | null;
}

export interface ProviderTierRow {
  provider_name: string;
  tier: string;
  models_served: number;
  endpoints_count: number;
  tracked_coverage_pct: number;
  countries: string[];
  hypergrid_overlap: boolean;
  avg_uptime_5m: number | null;
  avg_uptime_30m: number | null;
  avg_uptime_1d: number | null;
  degraded_endpoints: number;
}

export interface SingleProviderModelRow {
  model_id: string;
  model_name: string;
  provider_name: string;
  tag: string | null;
  countries: string[];
  prompt_per_mtok: number | null;
  completion_per_mtok: number | null;
  uptime_last_1d: number | null;
}

export interface PriceSpreadRow {
  model_id: string;
  model_name: string;
  provider_count: number;
  cheapest_provider: string;
  cheapest_blended_per_mtok: number;
  cheapest_prompt_per_mtok: number | null;
  cheapest_completion_per_mtok: number | null;
  median_blended_per_mtok: number;
  max_provider: string;
  max_blended_per_mtok: number;
  cheapest_vs_median_discount_pct: number;
  max_to_min_ratio: number | null;
}

export interface UptimeBoardRow {
  model_id: string;
  model_name: string;
  provider_name: string;
  tag: string | null;
  countries: string[];
  quantization: string | null;
  uptime_last_5m: number | null;
  uptime_last_30m: number | null;
  uptime_last_1d: number | null;
  latency_last_30m: number | null;
  throughput_last_30m: number | null;
  status: number | null;
}

export interface EpochCampusLinkRow {
  epoch_campus: string;
  owner: string | null;
  owner_confidence: string | null;
  users: Array<{ lab: string; confidence: string }>;
  hypergrid_id: string;
  hypergrid_project: string | null;
  country: string | null;
  address: string | null;
}

export interface SourceStatusRow {
  source: string;
  method: string;
  url: string;
  cadence: string;
  tos_status: string;
  unofficial: boolean;
  status: "ok" | "degraded" | "key_not_set" | "unavailable" | "secondary_skipped" | "pending";
  http_status: number | null;
  records_count: number;
  last_successful_fetch: string | null;
  last_error: string | null;
  note: string | null;
}

export interface FreeInferenceBacktest {
  status: string;
  label: string;
  method: string;
  sample_size: number;
  window_start_utc: string | null;
  window_end_utc: string | null;
  pearson_r: number | null;
  spearman_rho: number | null;
  h200_sample_size: number;
  h200_pearson_r: number | null;
  h200_spearman_rho: number | null;
  freeinference_fleet: {
    generated_at_utc?: string;
    fleet_status?: string;
    nodes_total?: number;
    nodes_online?: number;
    gpus_total?: number;
    gpus_online?: number;
    online_gpu_models?: Record<string, number>;
    avg_utilization_pct?: number | null;
    avg_idle_pct?: number | null;
    running_reqs?: number | null;
    queue_reqs?: number | null;
    gen_throughput_tps?: number | null;
    cache_hit_rate?: number | null;
    history_rows_count?: number;
  };
  points: Array<{
    timestamp_utc: string;
    market_proxy_score: number;
    freeinference_idle_pct: number;
    freeinference_util_pct: number;
    h200_proxy_score: number | null;
    freeinference_h200_idle_pct: number | null;
  }>;
  caveats: string[];
  reason?: string;
}

export interface IdleComputeData {
  fetched_at: string;
  run_id: string;
  honesty_note: string;
  quotes: IdleQuote[];
  proxy_scores: IdleProxyRow[];
  availability_summary: {
    shadeform_by_gpu: Array<{
      gpu_model: string;
      available_regions: number;
      total_regions: number;
      lowest_price_usd: number | null;
      clouds_available: string[];
    }>;
    akash_overall: {
      total_gpus: number | null;
      available_gpus: number | null;
      models: Array<{
        gpu_model: string;
        total: number;
        available: number;
        hired: number;
        price_median_usd: number | null;
      }>;
    };
    ionet_unofficial: {
      unofficial: boolean;
      total_gpus: number | null;
      idle_gpus: number | null;
      hired_gpus: number | null;
      models: Array<{
        gpu_model: string;
        total: number;
        hired: number;
        idle: number;
        price_usd: number | null;
      }>;
    };
    runpod_stock: Array<{
      id: string;
      gpu_model: string;
      memory_gb: number | null;
      stock_status: string | null;
      secure_price_usd: number | null;
      community_price_usd: number | null;
      spot_bid_usd: number | null;
    }>;
    vast_by_gpu: Array<{
      gpu_model: string;
      offers_count: number;
      gpus_available: number;
      cheapest_price_usd?: number;
      median_price_usd?: number;
    }>;
    vast_country_gpus: Record<string, number>;
  };
  price_series: PriceSeries[];
  ornn_daily_index: OrnnDailyRow[];
  calculator_anchors: {
    rent_presets: Array<{
      id: string;
      label: string;
      gpu: string;
      usd_per_gpu_hour: number;
      source: string;
      evidence: string;
    }>;
    throughput_presets: Array<{
      id: string;
      label: string;
      output_tok_s_per_gpu: number;
      total_tok_s_per_gpu: number;
      basis: string;
      source: string;
      url?: string;
      evidence: string;
    }>;
    model_presets: OpenRouterModelDrop[];
  };
  token_demand: {
    openrouter_datasets: {
      status: string;
      env_var?: string;
      url?: string;
      http_status_without_key?: number;
      license?: string;
      citation?: string;
      message?: string;
      error?: string;
      rows: Array<Record<string, unknown>>;
    };
    earnings_reference_points: Array<{
      source: string;
      url: string;
      stated_metric: string;
      stated_label: string;
      derived_weekly_tokens: string;
      derived_label: string;
      note: string;
    }>;
  };
  model_drops: {
    openrouter: OpenRouterModelDrop[];
    huggingface_recent: HFModelDrop[];
    huggingface_trending: HFModelDrop[];
    vidraft_summary: {
      date: string;
      built?: string;
      top_downloads_count?: number;
      note?: string;
    } | null;
  };
  where_models_run: {
    note: string;
    endpoints: WhereModelRunsRow[];
    provider_countries: Record<string, number>;
    hypergrid_overlap_providers: Array<{
      name: string;
      slug: string;
      countries: string[];
    }>;
  };
  provider_tiers: {
    note: string;
    tracked_models_count: number;
    providers: ProviderTierRow[];
  };
  single_provider_models: SingleProviderModelRow[];
  price_spreads: PriceSpreadRow[];
  uptime_board: UptimeBoardRow[];
  epoch_campuses: {
    note: string;
    total_epoch_rows: number;
    links: EpochCampusLinkRow[];
  };
  freeinference_backtest: FreeInferenceBacktest;
  sources_status: SourceStatusRow[];
  data_quality: {
    run_id: string;
    computed_at: string;
    total_quotes: number;
    unique_providers: number;
    unique_gpus: number;
    provider_gpu_pairs: number;
    null_rate_price: number;
    null_rate_in_stock: number;
    null_rate_listings: number;
    outlier_count: number;
    duplicate_count: number;
    stale_sources: string[];
    degraded_sources?: string[];
    quality_gate_passed?: boolean;
    proxy_utilization_correlation: number | null;
  };
  quality_gate?: {
    passed: boolean;
    checked_quotes: number;
    checked_indices: number;
    degraded_sources: string[];
    price_violations: Array<Record<string, unknown>>;
  };
}

export function formatPacificPT(iso: string | null | undefined): string {
  if (!iso) return "Time unavailable (PT)";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "Time unavailable (PT)";
  const formatted = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/Los_Angeles",
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZoneName: "short",
  }).format(date);
  return formatted.includes("PT") || formatted.includes("PST") || formatted.includes("PDT")
    ? formatted
    : `${formatted} PT`;
}

export function formatPacificDatePT(iso: string | null | undefined): string {
  if (!iso) return "Date unavailable";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "Date unavailable";
  return (
    new Intl.DateTimeFormat("en-US", {
      timeZone: "America/Los_Angeles",
      month: "short",
      day: "numeric",
      year: "numeric",
    }).format(date) + " PT"
  );
}

export function formatUsd(val: number | null | undefined, digits = 2): string {
  if (val == null || !Number.isFinite(val)) return "Not listed";
  return `$${val.toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: Math.max(digits, val < 1 ? 4 : digits),
  })}`;
}

export function formatMtok(val: number | null | undefined): string {
  if (val == null || !Number.isFinite(val)) return "N/A";
  const maxD = val < 0.1 ? 4 : val < 1 ? 3 : 2;
  return `$${val.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: maxD,
  })}/1M`;
}

export function formatCompactCount(val: number | null | undefined): string {
  if (val == null || !Number.isFinite(val)) return "N/A";
  if (val >= 1_000_000) return `${(val / 1_000_000).toFixed(1)}M`;
  if (val >= 1_000) return `${(val / 1_000).toFixed(1)}K`;
  return String(Math.round(val));
}

export interface RentVsRevenueResult {
  outputTokPerSec: number;
  inputTokPerSec: number;
  totalTokPerSec: number;
  outputRevenueAt100Pct: number;
  inputRevenueAt100Pct: number;
  revenueAt100Pct: number;
  outputRevenueAtUtil: number;
  inputRevenueAtUtil: number;
  revenueAtUtil: number;
  netMarginPerHour: number;
  breakevenUtilPct: number | null;
  outputOnlyBreakevenUtilPct: number | null;
}

export function outputFromTotalTokPerSec(totalTokPerSec: number, inputOutputRatio = 8): number {
  const ratio = Math.max(0, inputOutputRatio);
  return Math.max(0, totalTokPerSec) / (ratio + 1);
}

/**
 * Decomposed Rent vs Revenue model (ESTIMATE from FACT inputs):
 *   input_tok_s        = output_tok_s * input_output_ratio
 *   output_revenue_100 = (output_tok_s * 3,600 / 1,000,000) * output_price_per_1M
 *   input_revenue_100  = (input_tok_s  * 3,600 / 1,000,000) * input_price_per_1M
 *   total_revenue_100  = output_revenue_100 + input_revenue_100
 *   breakeven_util_pct = (rent_per_gpu_hour / total_revenue_100) * 100
 */
export function calcRentVsRevenue(params: {
  rentPerGpuHour: number;
  outputTokPerSec: number;
  promptPerMtok: number;
  completionPerMtok: number;
  inputOutputRatio: number;
  utilizationPct: number;
}): RentVsRevenueResult {
  const rent = Math.max(0, params.rentPerGpuHour);
  const outputTokPerSec = Math.max(0, params.outputTokPerSec);
  const ratio = Math.max(0, params.inputOutputRatio);
  const inputTokPerSec = outputTokPerSec * ratio;
  const totalTokPerSec = outputTokPerSec + inputTokPerSec;

  const outputRevenueAt100Pct = ((outputTokPerSec * 3600) / 1_000_000) * Math.max(0, params.completionPerMtok);
  const inputRevenueAt100Pct = ((inputTokPerSec * 3600) / 1_000_000) * Math.max(0, params.promptPerMtok);
  const revenueAt100Pct = outputRevenueAt100Pct + inputRevenueAt100Pct;

  const utilFrac = Math.max(0, Math.min(100, params.utilizationPct)) / 100;
  const outputRevenueAtUtil = outputRevenueAt100Pct * utilFrac;
  const inputRevenueAtUtil = inputRevenueAt100Pct * utilFrac;
  const revenueAtUtil = outputRevenueAtUtil + inputRevenueAtUtil;
  const netMarginPerHour = revenueAtUtil - rent;

  const breakevenUtilPct = revenueAt100Pct > 0 ? (rent / revenueAt100Pct) * 100 : null;
  const outputOnlyBreakevenUtilPct = outputRevenueAt100Pct > 0 ? (rent / outputRevenueAt100Pct) * 100 : null;

  return {
    outputTokPerSec,
    inputTokPerSec,
    totalTokPerSec,
    outputRevenueAt100Pct,
    inputRevenueAt100Pct,
    revenueAt100Pct,
    outputRevenueAtUtil,
    inputRevenueAtUtil,
    revenueAtUtil,
    netMarginPerHour,
    breakevenUtilPct,
    outputOnlyBreakevenUtilPct,
  };
}
