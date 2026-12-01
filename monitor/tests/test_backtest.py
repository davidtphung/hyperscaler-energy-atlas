"""Unit tests for FreeInference back-test math and historical alignment."""

import json
from pathlib import Path
import pytest

from monitor.lib.backtest import pearson_r, run_freeinference_backtest, spearman_rho


def test_pearson_and_spearman_perfect_and_degenerate():
    assert pearson_r([1.0, 2.0, 3.0, 4.0], [10.0, 20.0, 30.0, 40.0]) == pytest.approx(1.0)
    assert pearson_r([1.0, 2.0, 3.0, 4.0], [40.0, 30.0, 20.0, 10.0]) == pytest.approx(-1.0)
    assert spearman_rho([1.0, 2.0, 3.0, 4.0], [1.0, 8.0, 27.0, 64.0]) == pytest.approx(1.0)
    # Constant series returns None
    assert pearson_r([5.0, 5.0, 5.0], [1.0, 2.0, 3.0]) is None
    assert spearman_rho([1.0, 2.0], [2.0, 3.0]) is None  # n < 3


def test_backtest_alignment_on_synthetic_history(tmp_path: Path):
    hist_dir = tmp_path / "cm_history"
    hist_dir.mkdir()

    # Build 5 synthetic compute-market runs spaced 12h apart
    runs = []
    # Lower price -> higher proxy score; pair with higher FreeInference idle %
    prices = [4.0, 3.8, 3.4, 3.0, 2.5]
    fi_utils = [85.0, 75.0, 55.0, 35.0, 15.0]  # idle = 15, 25, 45, 65, 85
    base_ts = 1_764_300_000  # arbitrary epoch sec aligned to hour
    base_ts = (base_ts // 3600) * 3600

    fi_history = []
    from datetime import datetime, timezone

    for i, (price, util) in enumerate(zip(prices, fi_utils)):
        ts = base_ts + i * 12 * 3600
        iso = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat().replace("+00:00", "Z")
        runs.append(
            {
                "fetched_at": iso,
                "records": [
                    {
                        "source": "Vast.ai",
                        "name": "H200",
                        "value": price,
                        "stale": False,
                    },
                    {
                        "source": "Vast.ai",
                        "name": "H100 SXM",
                        "value": price * 0.7,
                        "stale": False,
                    },
                ],
            }
        )
        fi_history.append(
            {
                "node_id": "h200b",
                "gpu_id": "h200b:0",
                "ts": ts * 1000,
                "utilization_pct": util,
            }
        )

    (hist_dir / "2026-11-28.json").write_text(
        json.dumps({"date": "2026-11-28", "runs": runs}), encoding="utf-8"
    )

    result = run_freeinference_backtest(
        freeinference_history=fi_history,
        compute_market_history_dir=hist_dir,
        fleet_summary={"gpus_online": 4},
    )
    assert result["status"] == "pilot_ok"
    assert result["sample_size"] == 5
    assert result["pearson_r"] is not None and result["pearson_r"] > 0.5
    assert result["spearman_rho"] is not None and result["spearman_rho"] > 0.5
    assert len(result["points"]) == 5


def test_backtest_handles_no_overlap_cleanly(tmp_path: Path):
    result = run_freeinference_backtest(
        freeinference_history=[],
        compute_market_history_dir=tmp_path / "missing",
    )
    assert result["status"] == "insufficient_data"
    assert result["sample_size"] == 0
    assert result["pearson_r"] is None
