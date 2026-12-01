"""Unit tests for the decomposed Rent vs Revenue calculator."""

import pytest
from monitor.lib.calculator import calc_rent_vs_revenue, output_tok_s_from_total


def test_sanity_check_6079_output_tok_s_r1():
    """
    Sanity check from spec:
    DeepSeek R1 at $2.18/1M out, $0.50/1M in, 8:1 input:output ratio, 6,079 output tok/s/GPU
    vs Verda GB300 $15.01/GPU-hr:
      - Output revenue at 100% = 6,079 * 3600 / 1e6 * 2.18 = $47.708/hr (~$47.7/hr)
      - Input tok/s = 6,079 * 8 = 48,632 tok/s/GPU
      - Input revenue at 100% = 48,632 * 3600 / 1e6 * 0.50 = $87.538/hr
      - Combined revenue at 100% = $135.246/hr
      - Break-even utilization = 15.01 / 135.246 * 100 = 11.10%
    """
    res = calc_rent_vs_revenue(
        rent_per_gpu_hour=15.01,
        output_tok_s=6079,
        input_price_per_mtok=0.50,
        output_price_per_mtok=2.18,
        input_output_ratio=8.0,
        utilization_pct=100.0,
    )
    assert res.output_tok_s == pytest.approx(6079.0)
    assert res.input_tok_s == pytest.approx(48632.0)
    assert res.total_tok_s == pytest.approx(54711.0)
    assert res.output_revenue_100 == pytest.approx(47.708, abs=0.01)
    assert res.input_revenue_100 == pytest.approx(87.538, abs=0.01)
    assert res.total_revenue_100 == pytest.approx(135.246, abs=0.01)
    assert res.breakeven_util_pct == pytest.approx(11.10, abs=0.05)
    assert res.output_only_breakeven_util_pct == pytest.approx(31.46, abs=0.05)
    assert res.net_margin_per_hour == pytest.approx(120.236, abs=0.02)


def test_inferencex_verified_total_to_decode_50tps_and_peak():
    """
    Primary-source InferenceX run page (8k in / 1k out, total tok/s/GPU):
    - 50 tok/s/user: 6,079 total -> 675.44 output + 5,403.56 input -> $5.30 + $9.73 = $15.03/hr
    - Peak batch: 18,321 total -> 2,035.67 output + 16,285.33 input -> $15.98 + $29.31 = $45.29/hr
    """
    out_50 = output_tok_s_from_total(6079, 8.0)
    r50 = calc_rent_vs_revenue(15.01, out_50, 0.50, 2.18, 8.0, 50.0)
    assert out_50 == pytest.approx(675.444, abs=0.01)
    assert r50.output_revenue_100 == pytest.approx(5.301, abs=0.01)
    assert r50.input_revenue_100 == pytest.approx(9.726, abs=0.01)
    assert r50.total_revenue_100 == pytest.approx(15.027, abs=0.01)
    assert r50.breakeven_util_pct == pytest.approx(99.89, abs=0.1)

    out_peak = output_tok_s_from_total(18321, 8.0)
    rpeak = calc_rent_vs_revenue(15.01, out_peak, 0.50, 2.18, 8.0, 50.0)
    assert out_peak == pytest.approx(2035.667, abs=0.01)
    assert rpeak.output_revenue_100 == pytest.approx(15.976, abs=0.01)
    assert rpeak.input_revenue_100 == pytest.approx(29.314, abs=0.01)
    assert rpeak.total_revenue_100 == pytest.approx(45.290, abs=0.01)
    assert rpeak.breakeven_util_pct == pytest.approx(33.14, abs=0.1)
    assert rpeak.total_revenue_at_util == pytest.approx(22.645, abs=0.01)
    assert rpeak.net_margin_per_hour == pytest.approx(7.635, abs=0.01)


def test_morph_34_claim_reconciliation_and_edge_cases():
    out_34 = output_tok_s_from_total(13750, 8.0)
    r34 = calc_rent_vs_revenue(15.01, out_34, 0.50, 2.18, 8.0, 100.0)
    assert r34.total_revenue_100 == pytest.approx(33.99, abs=0.05)
    assert r34.breakeven_util_pct == pytest.approx(44.16, abs=0.1)

    # Zero throughput -> break-even is None
    r0 = calc_rent_vs_revenue(15.01, 0.0, 0.50, 2.18, 8.0, 50.0)
    assert r0.total_revenue_100 == 0.0
    assert r0.breakeven_util_pct is None
    assert r0.net_margin_per_hour == pytest.approx(-15.01)
