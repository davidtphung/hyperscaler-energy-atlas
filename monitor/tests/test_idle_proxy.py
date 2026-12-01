"""Unit tests for the IdleProxyCalculator formula and confidence scoring."""

import json
from datetime import datetime, timezone
import pytest

from monitor.lib.idle_proxy import IdleProxyCalculator

NOW = datetime(2026, 12, 1, 9, 0, 0, tzinfo=timezone.utc)


def test_weights_validation_rejects_bad_sum_and_negative():
    with pytest.raises(ValueError):
        IdleProxyCalculator(weights={"availability": 0.5, "price_softness": 0.2})

    with pytest.raises(ValueError):
        IdleProxyCalculator(
            weights={
                "availability": 1.2,
                "price_softness": -0.2,
            }
        )


def test_full_slack_vs_full_tight_bounds():
    calc = IdleProxyCalculator(min_sources=2, min_history_days=7)

    tight = calc.calculate(
        provider="Akash",
        gpu_model="B300",
        current_data={
            "num_sources": 3,
            "available_count": 0,
            "total_count": 16,
            "hired_count": 16,
            "price_per_gpu_hour_usd": 12.0,
        },
        historical_data={
            "days_available": 14,
            "price_history_7d": [9.0, 9.5, 9.2],
            "price_24h_ago": 9.0,
            "token_volume_trend": 0.30,
        },
        computed_at=NOW,
    )

    slack = calc.calculate(
        provider="Akash",
        gpu_model="A100",
        current_data={
            "num_sources": 3,
            "available_count": 16,
            "total_count": 16,
            "hired_count": 0,
            "price_per_gpu_hour_usd": 0.70,
        },
        historical_data={
            "days_available": 14,
            "price_history_7d": [1.0, 1.05, 1.0],
            "price_24h_ago": 1.0,
            "token_volume_trend": -0.25,
        },
        computed_at=NOW,
    )

    assert float(tight.score) == pytest.approx(0.0, abs=0.01)
    assert float(slack.score) == pytest.approx(100.0, abs=0.01)
    assert float(tight.confidence) == pytest.approx(1.0, abs=0.01)
    assert float(slack.confidence) == pytest.approx(1.0, abs=0.01)
    # Never emit em or en dashes in explanations
    assert "\u2014" not in (tight.explanation or "")
    assert "\u2013" not in (tight.explanation or "")


def test_runpod_stock_status_ordering():
    calc = IdleProxyCalculator()
    scores = {}
    for status in ("Low", "Medium", "High"):
        res = calc.calculate(
            provider="RunPod",
            gpu_model="H100",
            current_data={"num_sources": 2, "stock_status": status},
            historical_data={"days_available": 1},
            computed_at=NOW,
        )
        scores[status] = float(res.score)

    assert scores["Low"] < scores["Medium"] < scores["High"]


def test_missing_history_penalizes_confidence_not_score_scale():
    calc = IdleProxyCalculator(min_sources=2, min_history_days=7)

    day1 = calc.calculate(
        provider="Shadeform",
        gpu_model="H100",
        current_data={
            "num_sources": 1,
            "available_count": 5,
            "total_count": 100,
            "hired_count": 95,
        },
        historical_data={"days_available": 1},
        computed_at=NOW,
    )
    day14 = calc.calculate(
        provider="Shadeform",
        gpu_model="H100",
        current_data={
            "num_sources": 3,
            "available_count": 5,
            "total_count": 100,
            "hired_count": 95,
            "price_per_gpu_hour_usd": 3.5,
        },
        historical_data={
            "days_available": 14,
            "price_history_7d": [3.5, 3.5, 3.5],
            "price_24h_ago": 3.5,
            "token_volume_trend": 0.0,
        },
        computed_at=NOW,
    )

    assert float(day1.score) == pytest.approx(5.0, abs=0.1)
    assert float(day1.confidence) < float(day14.confidence)
    comps = json.loads(day1.components_json)
    assert comps["availability"] == pytest.approx(0.05, abs=0.001)
    assert comps["price_softness"] is None
    assert comps["price_momentum"] is None


def test_no_signals_defaults_neutral_with_low_confidence():
    calc = IdleProxyCalculator()
    res = calc.calculate(
        provider="Unknown",
        gpu_model="H100",
        current_data={"num_sources": 1},
        historical_data={"days_available": 0},
        computed_at=NOW,
    )
    assert float(res.score) == 50.0
    assert float(res.confidence) <= 0.20
