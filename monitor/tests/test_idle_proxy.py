"""Idle proxy formula. The score is an ESTIMATE and stays on a 0 to 100 scale."""

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from monitor.lib.idle_proxy import IdleProxyCalculator


def calc():
    return IdleProxyCalculator()


def test_weights_sum_to_one():
    weights = calc().weights
    assert sum(weights.values()) == pytest.approx(1.0)


def test_full_signals_score_100_and_zero():
    proxy = calc().calculate(
        "Example",
        "H100",
        {
            "num_sources": 2,
            "in_stock": True,
            "available_ratio": 1,
            "price_per_gpu_hour_usd": 2,
            "offered": 10,
            "rented": 0,
        },
        {
            "days_available": 7,
            "price_history_7d": [3, 3, 3],
            "price_24h_ago": 3,
            "token_volume_trend": -0.2,
        },
    )
    assert float(proxy.score) == pytest.approx(100.0)
    assert 0 <= float(proxy.confidence) <= 1

    tight = calc().calculate(
        "Example",
        "H100",
        {
            "num_sources": 2,
            "available_ratio": 0,
            "price_per_gpu_hour_usd": 5,
            "offered": 1,
            "rented": 10,
        },
        {
            "days_available": 7,
            "price_history_7d": [3, 3, 3],
            "price_24h_ago": 3,
            "token_volume_trend": 0.2,
        },
    )
    assert float(tight.score) == pytest.approx(0.0)


def test_missing_signals_are_not_treated_as_neutral_fills():
    """A single present signal of 1 scores 100, with confidence pulled down."""
    proxy = calc().calculate(
        "Example",
        "H100",
        {"num_sources": 1, "available_ratio": 1, "price_per_gpu_hour_usd": None},
        {"days_available": 0},
    )
    assert float(proxy.score) == pytest.approx(100.0)
    assert float(proxy.confidence) < 0.8


def test_price_softness_and_momentum_directions():
    calculator = calc()
    soft = calculator._calc_price_softness(
        {"price_per_gpu_hour_usd": 2.6},
        {"price_history_7d": [3, 3, 3]},
    )
    tight = calculator._calc_price_softness(
        {"price_per_gpu_hour_usd": 3.7},
        {"price_history_7d": [3, 3, 3]},
    )
    assert soft == 1.0
    assert tight == 0.0
    falling = calculator._calc_price_momentum(
        {"price_per_gpu_hour_usd": 2.5},
        {"price_24h_ago": 3},
    )
    rising = calculator._calc_price_momentum(
        {"price_per_gpu_hour_usd": 3.4},
        {"price_24h_ago": 3},
    )
    assert falling == 1.0
    assert rising == 0.0


def test_score_stays_inside_bounds():
    proxy = calc().calculate(
        "Example",
        "A100",
        {"num_sources": 1, "available_ratio": 0.31, "price_per_gpu_hour_usd": 1.5, "offered": 4, "rented": 2},
        {"days_available": 1, "price_history_7d": [1.4], "price_24h_ago": 1.45, "token_volume_trend": 0.01},
    )
    assert 0 <= float(proxy.score) <= 100
    assert 0 <= float(proxy.confidence) <= 1
    assert proxy.computed_at <= datetime.now(timezone.utc)
    Decimal(proxy.score)
