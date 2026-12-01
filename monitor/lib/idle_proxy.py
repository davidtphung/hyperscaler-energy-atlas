"""
Idle Capacity Proxy Calculator.

HONESTY CONSTRAINT: No public source reports true idle compute across the market.
This module computes a clearly labeled ESTIMATE proxy score (0 to 100) from
observable public market signals.

Formula:
  Weighted average across available normalized components (each 0.0 to 1.0):
    - availability (0.30): available/total ratio (Akash, io.net, Shadeform),
      RunPod stockStatus, or in_stock + listings_count vs history median
    - price_softness (0.25): current price vs 7-day median (lower = more slack)
    - price_momentum (0.20): 24h price change (negative = softening demand)
    - marketplace_slack (0.15): offered/rented or idle/hired ratio
    - demand_pressure (0.10): inverse of token-volume or demand trend

  When some components are unavailable (for example on day 1 before 24h/7d
  history accumulates), the weighted score is normalized over active component
  weights so the 0 to 100 scale stays consistent, while the confidence score
  (0.00 to 1.00) is explicitly penalized for missing components, short history,
  and single-source coverage.
"""

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional
from monitor.lib.schema import IdleProxy


logger = logging.getLogger(__name__)


DEFAULT_WEIGHTS: dict[str, float] = {
    "availability": 0.30,
    "price_softness": 0.25,
    "price_momentum": 0.20,
    "marketplace_slack": 0.15,
    "demand_pressure": 0.10,
}

RUNPOD_STOCK_MAP: dict[str, float] = {
    "high": 0.85,
    "medium": 0.50,
    "low": 0.15,
    "out": 0.0,
    "none": 0.0,
}


@dataclass
class ProxyComponents:
    """Normalized components (0.0 to 1.0) of the idle capacity proxy."""

    availability: Optional[float] = None
    price_softness: Optional[float] = None
    price_momentum: Optional[float] = None
    marketplace_slack: Optional[float] = None
    demand_pressure: Optional[float] = None

    def to_dict(self) -> dict[str, Optional[float]]:
        return {
            "availability": (
                round(self.availability, 4) if self.availability is not None else None
            ),
            "price_softness": (
                round(self.price_softness, 4) if self.price_softness is not None else None
            ),
            "price_momentum": (
                round(self.price_momentum, 4) if self.price_momentum is not None else None
            ),
            "marketplace_slack": (
                round(self.marketplace_slack, 4)
                if self.marketplace_slack is not None
                else None
            ),
            "demand_pressure": (
                round(self.demand_pressure, 4) if self.demand_pressure is not None else None
            ),
        }


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2 == 1:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


class IdleProxyCalculator:
    """Calculate idle capacity proxy scores (ESTIMATE) from observable market data."""

    def __init__(
        self,
        weights: Optional[dict[str, float]] = None,
        min_sources: int = 2,
        min_history_days: int = 7,
    ):
        self.weights = dict(weights) if weights is not None else dict(DEFAULT_WEIGHTS)
        total = sum(self.weights.values())
        if abs(total - 1.0) > 0.001:
            raise ValueError(f"Weights must sum to 1.0, got {total}")
        for name, weight in self.weights.items():
            if weight < 0:
                raise ValueError(f"Weight for {name} cannot be negative: {weight}")

        self.min_sources = max(1, min_sources)
        self.min_history_days = max(1, min_history_days)

    def calculate(
        self,
        provider: str,
        gpu_model: str,
        current_data: dict,
        historical_data: dict,
        computed_at: Optional[datetime] = None,
    ) -> IdleProxy:
        """
        Calculate idle proxy score (0 to 100) and confidence (0 to 1).
        """
        components = ProxyComponents(
            availability=self._calc_availability(current_data, historical_data),
            price_softness=self._calc_price_softness(current_data, historical_data),
            price_momentum=self._calc_price_momentum(current_data, historical_data),
            marketplace_slack=self._calc_marketplace_slack(current_data),
            demand_pressure=self._calc_demand_pressure(historical_data),
        )

        weighted_sum = 0.0
        active_weight = 0.0
        for name, weight in self.weights.items():
            value = getattr(components, name, None)
            if value is not None:
                weighted_sum += _clamp01(value) * weight
                active_weight += weight

        if active_weight > 0:
            raw_score = (weighted_sum / active_weight) * 100.0
        else:
            raw_score = 50.0

        score = Decimal(str(max(0.0, min(100.0, raw_score)))).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

        num_sources = max(1, int(current_data.get("num_sources") or 1))
        history_days = max(0, int(historical_data.get("days_available") or 0))

        source_conf = min(1.0, num_sources / self.min_sources)
        history_conf = min(1.0, history_days / self.min_history_days)
        component_conf = _clamp01(active_weight)

        raw_conf = source_conf * 0.35 + history_conf * 0.30 + component_conf * 0.35
        if active_weight == 0:
            raw_conf = min(raw_conf, 0.15)
        confidence = Decimal(str(_clamp01(raw_conf))).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

        explanation = self._generate_explanation(
            provider=provider,
            gpu_model=gpu_model,
            components=components,
            score=score,
            confidence=confidence,
            num_sources=num_sources,
            history_days=history_days,
            active_weight=active_weight,
        )

        ts = computed_at or datetime.now(timezone.utc).replace(microsecond=0)
        return IdleProxy(
            provider=provider,
            gpu_model=gpu_model,
            score=score,
            confidence=confidence,
            components_json=json.dumps(components.to_dict()),
            computed_at=ts,
            explanation=explanation,
        )

    def _calc_availability(
        self, current: dict, history: dict
    ) -> Optional[float]:
        """
        Availability signal (0 to 1, higher = more apparent idle capacity).

        Priority order:
        1. Explicit available_count / total_count ratio (Akash, io.net, Shadeform regions)
        2. RunPod categorical stock_status (High, Medium, Low)
        3. in_stock boolean + listings_count vs historical median
        """
        available_count = current.get("available_count")
        total_count = current.get("total_count")
        if available_count is not None and total_count is not None and total_count > 0:
            return _clamp01(float(available_count) / float(total_count))

        stock_status = current.get("stock_status")
        if isinstance(stock_status, str) and stock_status.strip().lower() in RUNPOD_STOCK_MAP:
            return RUNPOD_STOCK_MAP[stock_status.strip().lower()]

        in_stock = current.get("in_stock")
        listings_count = current.get("listings_count")
        if in_stock is None and listings_count is None:
            return None

        if in_stock is False and (listings_count is None or listings_count == 0):
            return 0.0

        score = 0.0
        if in_stock is True:
            score += 0.45

        if listings_count is not None:
            hist_listings = [
                float(x) for x in history.get("listings_count_history", []) if x is not None
            ]
            if hist_listings:
                med = _median(hist_listings)
                if med > 0:
                    ratio = float(listings_count) / med
                    score += _clamp01(ratio / 2.0) * 0.55
                else:
                    score += 0.55 if listings_count > 0 else 0.0
            else:
                # Saturating log-like ramp when no 30-day history exists yet
                if listings_count == 0:
                    score += 0.0
                elif listings_count <= 2:
                    score += 0.15
                elif listings_count <= 10:
                    score += 0.30
                elif listings_count <= 25:
                    score += 0.45
                else:
                    score += 0.55

        return _clamp01(score)

    def _calc_price_softness(
        self, current: dict, history: dict
    ) -> Optional[float]:
        """
        Price softness (0 to 1, higher = current price below 7-day median = more slack).

        Falls back to cross-provider peer median if provided and 7d history is empty.
        """
        current_price = current.get("price_per_gpu_hour_usd")
        if current_price is None or float(current_price) <= 0:
            return None

        price_history = [
            float(p) for p in history.get("price_history_7d", []) if p is not None and float(p) > 0
        ]
        if price_history:
            baseline = _median(price_history)
        else:
            peer_median = current.get("peer_median_price_usd")
            if peer_median is not None and float(peer_median) > 0:
                baseline = float(peer_median)
            else:
                return None

        if baseline <= 0:
            return None

        ratio = float(current_price) / baseline
        # Linear map: ratio <= 0.80 -> 1.0 (very soft), 1.00 -> 0.5 (neutral), >= 1.20 -> 0.0 (tight)
        return _clamp01(0.5 + (1.0 - ratio) * 2.5)

    def _calc_price_momentum(
        self, current: dict, history: dict
    ) -> Optional[float]:
        """
        24h price momentum (0 to 1, negative 24h price change = softer market = higher score).
        """
        price_24h_ago = history.get("price_24h_ago")
        current_price = current.get("price_per_gpu_hour_usd")
        if price_24h_ago is None or current_price is None:
            return None
        if float(price_24h_ago) <= 0 or float(current_price) <= 0:
            return None

        pct_change = (float(current_price) - float(price_24h_ago)) / float(price_24h_ago)
        # -15% or more -> 1.0, 0% -> 0.5, +15% or more -> 0.0
        return _clamp01(0.5 - (pct_change / 0.30))

    def _calc_marketplace_slack(self, current: dict) -> Optional[float]:
        """
        Marketplace slack (0 to 1, higher = more unrented/idle supply vs rented/hired).
        """
        offered = current.get("vast_offered")
        rented = current.get("vast_rented")
        if offered is None and rented is None:
            offered = current.get("available_count")
            rented = current.get("hired_count")

        if offered is None or rented is None:
            return None

        total = float(offered) + float(rented)
        if total <= 0:
            return None
        return _clamp01(float(offered) / total)

    def _calc_demand_pressure(self, history: dict) -> Optional[float]:
        """
        Inverse demand pressure (0 to 1, falling token/download trend = higher slack).
        """
        trend = history.get("token_volume_trend")
        if trend is None:
            return None
        # -20% trend -> 1.0, 0% -> 0.5, +20% -> 0.0
        return _clamp01(0.5 - (float(trend) / 0.40))

    def _generate_explanation(
        self,
        provider: str,
        gpu_model: str,
        components: ProxyComponents,
        score: Decimal,
        confidence: Decimal,
        num_sources: int,
        history_days: int,
        active_weight: float,
    ) -> str:
        """Generate plain-English explanation with no em or en dashes."""
        parts = [f"ESTIMATE for {provider} {gpu_model}: score {float(score):.1f}/100."]
        active = []
        if components.availability is not None:
            active.append(f"availability {components.availability:.2f}")
        if components.price_softness is not None:
            active.append(f"price softness {components.price_softness:.2f}")
        if components.price_momentum is not None:
            active.append(f"24h momentum {components.price_momentum:.2f}")
        if components.marketplace_slack is not None:
            active.append(f"marketplace slack {components.marketplace_slack:.2f}")
        if components.demand_pressure is not None:
            active.append(f"demand pressure {components.demand_pressure:.2f}")
        if active:
            parts.append("Signals: " + ", ".join(active) + ".")
        else:
            parts.append("No active signals; defaulted to neutral 50.0.")
        parts.append(
            f"Weight coverage {active_weight * 100:.0f}%, {num_sources} source(s), "
            f"{history_days} day(s) of history, confidence {float(confidence):.2f}."
        )
        return " ".join(parts)
