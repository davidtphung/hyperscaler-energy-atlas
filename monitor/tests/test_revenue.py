"""Rent versus revenue. The $15 case from the 1 Dec 2026 brief."""

from monitor.lib.revenue import breakeven_utilization, revenue_per_gpu_hour


# DeepSeek R1-0528 prices cited from the OpenRouter models API on 1 Dec 2026.
R1_PROMPT = 0.50 / 1_000_000
R1_COMPLETION = 2.18 / 1_000_000


def test_r1_at_6079_tokens_is_about_15_dollars():
    revenue = revenue_per_gpu_hour(6079, R1_PROMPT, R1_COMPLETION, 1)
    assert revenue == pytest_approx(15.03)


def test_breakeven_against_verda_rent():
    point = breakeven_utilization(15.01, 6079, R1_PROMPT, R1_COMPLETION)
    assert point == pytest_approx(15.01 / 15.03, rel=0.01)
    assert 0.9 < point < 1.1


def test_peak_clears_a_higher_revenue_than_the_slow_user_point():
    peak = revenue_per_gpu_hour(18321, R1_PROMPT, R1_COMPLETION, 1)
    slow = revenue_per_gpu_hour(1576, R1_PROMPT, R1_COMPLETION, 1)
    assert peak > 40
    assert slow < 5


def test_zero_throughput_has_no_breakeven():
    assert breakeven_utilization(15.01, 0, R1_PROMPT, R1_COMPLETION) is None


def pytest_approx(value, rel=0.01):
    import pytest
    return pytest.approx(value, rel=rel)
