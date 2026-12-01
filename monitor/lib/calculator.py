"""
Rent vs Revenue calculator math (ESTIMATE from FACT inputs).

Explicitly decomposes GPU hourly revenue into separate output (decode) and
input (prefill) components:

    input_tok_s = output_tok_s * input_output_ratio
    output_revenue_100 = (output_tok_s * 3600 / 1_000_000) * output_price_per_1M
    input_revenue_100  = (input_tok_s  * 3600 / 1_000_000) * input_price_per_1M
    total_revenue_100  = output_revenue_100 + input_revenue_100
    breakeven_util_pct = (rent_per_gpu_hour / total_revenue_100) * 100

Primary-source InferenceX note (https://inferencex.semianalysis.com/run/deepseek-r1-on-gb300-nvl72,
run date 2026-06-17, verified 2026-12-01):
InferenceX's headline 6,079 tokens/s per GPU (50 tok/s per user) and 18,321 tokens/s per GPU
(peak) are verified per-GPU figures (not per rack or per node) and represent TOTAL tokens/s
(input + output combined on an 8k input / 1k output chat workload: $2.31/GPU-hr / 21.884M
tokens/hr = $0.11 per 1M total tokens). Dividing total tokens/s by (ratio + 1) = 9 yields
output (decode) tok/s per GPU (675.44 at 50 tok/s/user; 2,035.67 at peak).
"""

from dataclasses import dataclass
from typing import Optional


def output_tok_s_from_total(total_tok_s: float, input_output_ratio: float = 8.0) -> float:
    """Convert total (input + output) tok/s per GPU to output (decode) tok/s per GPU."""
    ratio = max(0.0, float(input_output_ratio))
    return max(0.0, float(total_tok_s)) / (ratio + 1.0)


@dataclass(frozen=True)
class RentVsRevenueResult:
    output_tok_s: float
    input_tok_s: float
    total_tok_s: float
    output_revenue_100: float
    input_revenue_100: float
    total_revenue_100: float
    output_revenue_at_util: float
    input_revenue_at_util: float
    total_revenue_at_util: float
    net_margin_per_hour: float
    breakeven_util_pct: Optional[float]
    output_only_breakeven_util_pct: Optional[float]


def calc_rent_vs_revenue(
    rent_per_gpu_hour: float,
    output_tok_s: float,
    input_price_per_mtok: float,
    output_price_per_mtok: float,
    input_output_ratio: float = 8.0,
    utilization_pct: float = 50.0,
) -> RentVsRevenueResult:
    """Calculate separate output and input GPU-hour revenues and break-even utilization."""
    rent = max(0.0, float(rent_per_gpu_hour))
    out_tps = max(0.0, float(output_tok_s))
    ratio = max(0.0, float(input_output_ratio))
    in_tps = out_tps * ratio
    tot_tps = out_tps + in_tps

    in_price = max(0.0, float(input_price_per_mtok))
    out_price = max(0.0, float(output_price_per_mtok))

    output_rev_100 = (out_tps * 3600.0 / 1_000_000.0) * out_price
    input_rev_100 = (in_tps * 3600.0 / 1_000_000.0) * in_price
    total_rev_100 = output_rev_100 + input_rev_100

    util_frac = max(0.0, min(100.0, float(utilization_pct))) / 100.0
    output_rev_u = output_rev_100 * util_frac
    input_rev_u = input_rev_100 * util_frac
    total_rev_u = output_rev_u + input_rev_u
    net_margin = total_rev_u - rent

    breakeven = (rent / total_rev_100) * 100.0 if total_rev_100 > 0 else None
    out_only_be = (rent / output_rev_100) * 100.0 if output_rev_100 > 0 else None

    return RentVsRevenueResult(
        output_tok_s=out_tps,
        input_tok_s=in_tps,
        total_tok_s=tot_tps,
        output_revenue_100=output_rev_100,
        input_revenue_100=input_rev_100,
        total_revenue_100=total_rev_100,
        output_revenue_at_util=output_rev_u,
        input_revenue_at_util=input_rev_u,
        total_revenue_at_util=total_rev_u,
        net_margin_per_hour=net_margin,
        breakeven_util_pct=breakeven,
        output_only_breakeven_util_pct=out_only_be,
    )
