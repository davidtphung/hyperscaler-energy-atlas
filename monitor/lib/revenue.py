"""
Rent versus token revenue.

Inputs that come from a measurement are FACT. The revenue and the break-even
utilization are ESTIMATE. Prices are never converted to MW.

revenue per GPU-hour at full utilization
  = tokens per second per GPU * 3600 * blended price per token

blended price uses 8 input tokens to 1 output token, the InferenceX mix:
  (8 * prompt + 1 * completion) / 9

break-even utilization = rent / revenue at full utilization
"""

from __future__ import annotations


def blend_per_token(prompt_per_token: float, completion_per_token: float) -> float:
    return (8 * prompt_per_token + completion_per_token) / 9


def revenue_per_gpu_hour(tokens_per_s: float, prompt_per_token: float, completion_per_token: float, utilization: float = 1.0) -> float:
    full = tokens_per_s * 3600 * blend_per_token(prompt_per_token, completion_per_token)
    return full * utilization


def breakeven_utilization(rent_per_gpu_hour: float, tokens_per_s: float, prompt_per_token: float, completion_per_token: float) -> float | None:
    full = revenue_per_gpu_hour(tokens_per_s, prompt_per_token, completion_per_token, 1.0)
    if full <= 0:
        return None
    return rent_per_gpu_hour / full
