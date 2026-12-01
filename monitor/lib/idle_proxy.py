"""
Idle Capacity Proxy Calculator.

HONESTY CONSTRAINT: No public source reports true idle compute.
This module computes a PROXY SCORE (0-100) from observable market signals.

Formula:
  score = weighted sum of normalized components:
    - availability (30%): in_stock / listings_count percentile vs 30-day history
    - price_softness (25%): current price vs 7-day median (lower = more slack)
    - price_momentum (20%): 24h price change (negative = declining demand)
    - marketplace_slack (15%): offered vs rented ratio (Vast.ai when available)
    - demand_pressure (10%): inverse of token-sales trend from HF dataset

Each component is normalized to 0-1 scale, then weighted and summed.
Higher score = more likely idle capacity available.

Confidence score (0-1):
  - Full confidence (1.0) when 2+ sources, full history, all components
  - Reduced when: single source, short history, missing components
"""

import json
import logging
from dataclasses import dataclass
from decimal import Decimal
from datetime import datetime, timedelta, timezone
from typing import Optional
from monitor.lib.schema import IdleProxy


logger = logging.getLogger(__name__)


@dataclass
class ProxyComponents:
    """Individual components of the idle proxy score."""
    availability: Optional[float] = None
    price_softness: Optional[float] = None
    price_momentum: Optional[float] = None
    marketplace_slack: Optional[float] = None
    demand_pressure: Optional[float] = None
    
    def to_dict(self) -> dict:
        return {
            "availability": self.availability,
            "price_softness": self.price_softness,
            "price_momentum": self.price_momentum,
            "marketplace_slack": self.marketplace_slack,
            "demand_pressure": self.demand_pressure,
        }


class IdleProxyCalculator:
    """
    Calculate idle capacity proxy scores from market data.
    """
    
    def __init__(
        self,
        weights: dict[str, float] = None,
        min_sources: int = 2,
        min_history_days: int = 7,
    ):
        """
        Initialize calculator with configurable weights.
        
        Args:
            weights: Component weights (must sum to 1.0)
            min_sources: Minimum sources for full confidence
            min_history_days: Minimum history days for reliable proxy
        """
        if weights is None:
            weights = {
                "availability": 0.30,
                "price_softness": 0.25,
                "price_momentum": 0.20,
                "marketplace_slack": 0.15,
                "demand_pressure": 0.10,
            }
        
        # Validate weights sum to 1.0
        total = sum(weights.values())
        if abs(total - 1.0) > 0.001:
            raise ValueError(f"Weights must sum to 1.0, got {total}")
        
        self.weights = weights
        self.min_sources = min_sources
        self.min_history_days = min_history_days
    
    def calculate(
        self,
        provider: str,
        gpu_model: str,
        current_data: dict,
        historical_data: dict,
    ) -> IdleProxy:
        """
        Calculate idle proxy score for a provider/GPU pair.
        
        Args:
            provider: Provider name
            gpu_model: GPU model
            current_data: Current market data (quotes, listings, etc.)
            historical_data: Historical data for comparison
        
        Returns:
            IdleProxy with score, confidence, and components
        """
        components = ProxyComponents()
        confidence_factors = []
        
        # Component 1: Availability
        availability = self._calc_availability(current_data, historical_data)
        if availability is not None:
            components.availability = availability
            confidence_factors.append(1.0)
        else:
            confidence_factors.append(0.0)
        
        # Component 2: Price Softness
        price_softness = self._calc_price_softness(current_data, historical_data)
        if price_softness is not None:
            components.price_softness = price_softness
            confidence_factors.append(1.0)
        else:
            confidence_factors.append(0.0)
        
        # Component 3: Price Momentum
        price_momentum = self._calc_price_momentum(current_data, historical_data)
        if price_momentum is not None:
            components.price_momentum = price_momentum
            confidence_factors.append(1.0)
        else:
            confidence_factors.append(0.0)
        
        # Component 4: Marketplace Slack (Vast.ai specific)
        marketplace_slack = self._calc_marketplace_slack(current_data)
        if marketplace_slack is not None:
            components.marketplace_slack = marketplace_slack
            confidence_factors.append(1.0)
        else:
            confidence_factors.append(0.5)  # Partial penalty - not all sources have this
        
        # Component 5: Demand Pressure (inverse of token sales trend)
        demand_pressure = self._calc_demand_pressure(historical_data)
        if demand_pressure is not None:
            components.demand_pressure = demand_pressure
            confidence_factors.append(1.0)
        else:
            confidence_factors.append(0.5)  # Partial penalty
        
        # Weighted score across the signals that exist.
        # Missing signals lower confidence. They are not filled with a neutral value
        # and they are not averaged in from another source.
        present = {
            name: value
            for name, value in components.to_dict().items()
            if value is not None
        }
        if not present:
            raise ValueError("no proxy components")
        weight_sum = sum(self.weights[name] for name in present)
        score = Decimal(0)
        for name, value in present.items():
            score += Decimal(str(value)) * Decimal(str(self.weights[name]))
        score = (score / Decimal(str(weight_sum))) * Decimal(100)
        if score < 0:
            score = Decimal(0)
        if score > 100:
            score = Decimal(100)
        score = score.quantize(Decimal("0.1"))
        
        # Calculate confidence
        num_sources = current_data.get("num_sources", 1)
        history_days = historical_data.get("days_available", 0)
        
        source_confidence = min(1.0, num_sources / self.min_sources)
        history_confidence = min(1.0, history_days / self.min_history_days)
        component_confidence = sum(confidence_factors) / len(confidence_factors)
        
        confidence = Decimal(str(
            (source_confidence * 0.4 + history_confidence * 0.3 + component_confidence * 0.3)
        ))
        
        # Generate explanation
        explanation = self._generate_explanation(
            provider, gpu_model, components, confidence, num_sources, history_days
        )
        
        return IdleProxy(
            provider=provider,
            gpu_model=gpu_model,
            score=score,
            confidence=confidence,
            components_json=json.dumps(components.to_dict()),
            computed_at=datetime.now(timezone.utc).replace(microsecond=0),
            explanation=explanation,
        )
    
    def _calc_availability(
        self, current: dict, history: dict
    ) -> Optional[float]:
        """
        Calculate availability component (0-1, higher = more available).
        
        Uses in_stock flags and listings_count, compared to 30-day history.
        """
        if current.get("available_ratio") is not None:
            ratio = float(current["available_ratio"])
            return max(0.0, min(1.0, ratio))

        in_stock = current.get("in_stock")
        listings_count = current.get("listings_count")
        
        if in_stock is None and listings_count is None:
            return None
        
        # Simple heuristic: if in_stock or listings > median
        availability_score = 0.0
        
        if in_stock is True:
            availability_score += 0.5
        
        if listings_count is not None:
            historical_listings = history.get("listings_count_history", [])
            if historical_listings:
                median_listings = sorted(historical_listings)[len(historical_listings) // 2]
                if listings_count >= median_listings:
                    availability_score += 0.5
            else:
                # No history, assume average
                availability_score += 0.25
        
        return min(1.0, availability_score)
    
    def _calc_price_softness(
        self, current: dict, history: dict
    ) -> Optional[float]:
        """
        Calculate price softness (0-1, higher = softer prices = more slack).
        
        Current price vs 7-day median. Lower current price = higher score.
        """
        current_price = current.get("price_per_gpu_hour_usd")
        if current_price is None:
            return None
        
        price_history = history.get("price_history_7d", [])
        if not price_history:
            return 0.5  # Neutral when no history
        
        median_price = sorted(price_history)[len(price_history) // 2]
        if median_price == 0:
            return 0.5
        
        # Lower current price = higher softness score
        ratio = float(current_price) / float(median_price)
        
        if ratio < 0.9:
            return 1.0  # 10%+ below median = very soft
        elif ratio < 1.0:
            return 0.7  # Slightly below median
        elif ratio < 1.1:
            return 0.5  # Around median
        elif ratio < 1.2:
            return 0.3  # Above median
        else:
            return 0.0  # 20%+ above median = tight
    
    def _calc_price_momentum(
        self, current: dict, history: dict
    ) -> Optional[float]:
        """
        Calculate price momentum (0-1, higher = declining prices = more slack).
        
        24h price change. Negative change = higher score.
        """
        price_24h_ago = history.get("price_24h_ago")
        current_price = current.get("price_per_gpu_hour_usd")
        
        if price_24h_ago is None or current_price is None:
            return None
        
        if price_24h_ago == 0:
            return 0.5
        
        # Calculate percent change
        pct_change = (float(current_price) - float(price_24h_ago)) / float(price_24h_ago)
        
        # Map to 0-1 scale (negative change = higher score)
        if pct_change < -0.10:
            return 1.0  # 10%+ drop
        elif pct_change < -0.05:
            return 0.8
        elif pct_change < 0:
            return 0.6
        elif pct_change < 0.05:
            return 0.4
        elif pct_change < 0.10:
            return 0.2
        else:
            return 0.0  # 10%+ increase
    
    def _calc_marketplace_slack(self, current: dict) -> Optional[float]:
        """
        Calculate marketplace slack (0-1, higher = more offered than rented).
        
        Vast.ai specific: ratio of offered to rented GPUs.
        """
        offered = current.get("offered")
        if offered is None:
            offered = current.get("vast_offered")
        rented = current.get("rented")
        if rented is None:
            rented = current.get("vast_rented")
        
        if offered is None or rented is None:
            return None
        
        if rented == 0:
            return 1.0  # Nothing rented = full slack
        
        ratio = offered / rented
        
        if ratio > 2.0:
            return 1.0  # 2x more offered than rented
        elif ratio > 1.5:
            return 0.8
        elif ratio > 1.0:
            return 0.6
        elif ratio > 0.75:
            return 0.4
        elif ratio > 0.5:
            return 0.2
        else:
            return 0.0  # Tight market
    
    def _calc_demand_pressure(self, history: dict) -> Optional[float]:
        """
        Calculate demand pressure (0-1, higher = declining demand = more slack).
        
        Inverse of token-sales trend from HuggingFace dataset.
        """
        token_volume_trend = history.get("token_volume_trend")
        
        if token_volume_trend is None:
            return None
        
        # Trend > 0 = increasing demand = lower slack
        # Trend < 0 = decreasing demand = higher slack
        
        if token_volume_trend < -0.10:
            return 1.0  # 10%+ decline
        elif token_volume_trend < -0.05:
            return 0.8
        elif token_volume_trend < 0:
            return 0.6
        elif token_volume_trend < 0.05:
            return 0.4
        elif token_volume_trend < 0.10:
            return 0.2
        else:
            return 0.0  # 10%+ growth
    
    def _generate_explanation(
        self,
        provider: str,
        gpu_model: str,
        components: ProxyComponents,
        confidence: Decimal,
        num_sources: int,
        history_days: int,
    ) -> str:
        """Generate human-readable explanation of the score."""
        parts = [
            f"Idle capacity proxy for {provider} {gpu_model}:",
        ]
        
        if components.availability is not None:
            parts.append(f"Availability {components.availability:.2f}")
        
        if components.price_softness is not None:
            parts.append(f"Price softness {components.price_softness:.2f}")
        
        if components.price_momentum is not None:
            parts.append(f"Price momentum {components.price_momentum:.2f}")
        
        if components.marketplace_slack is not None:
            parts.append(f"Marketplace slack {components.marketplace_slack:.2f}")
        
        if components.demand_pressure is not None:
            parts.append(f"Demand pressure {components.demand_pressure:.2f}")
        
        parts.append(
            f"Based on {num_sources} source(s) and {history_days} days of history. "
            f"Confidence: {float(confidence):.2f}."
        )
        
        return " ".join(parts)
