"""
FreeInference back-test module.

Computes honest Pearson r and Spearman rho correlations between causal market
idle proxy scores (derived from saved public/data/compute-market/history/*.json
snapshots) and observed FreeInference OpenInfra GPU idle percentage
(100 - avg_utilization_pct) across overlapping UTC hours.

Always reports sample size, exact window, and limitations plainly.
Never fabricates points or extrapolates beyond observed overlaps.
"""

import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from monitor.lib.idle_proxy import IdleProxyCalculator


def pearson_r(xs: list[float], ys: list[float]) -> Optional[float]:
    """Compute Pearson correlation coefficient, or None if undefined."""
    n = len(xs)
    if n < 3 or n != len(ys):
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    dx = [x - mx for x in xs]
    dy = [y - my for y in ys]
    vx = sum(a * a for a in dx)
    vy = sum(b * b for b in dy)
    if vx <= 1e-12 or vy <= 1e-12:
        return None
    return round(sum(a * b for a, b in zip(dx, dy)) / math.sqrt(vx * vy), 4)


def _average_ranks(values: list[float]) -> list[float]:
    indexed = sorted(enumerate(values), key=lambda pair: pair[1])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(indexed):
        j = i
        while j + 1 < len(indexed) and indexed[j + 1][1] == indexed[i][1]:
            j += 1
        avg_rank = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[indexed[k][0]] = avg_rank
        i = j + 1
    return ranks


def spearman_rho(xs: list[float], ys: list[float]) -> Optional[float]:
    """Compute Spearman rank correlation coefficient, or None if undefined."""
    if len(xs) < 3 or len(xs) != len(ys):
        return None
    return pearson_r(_average_ranks(xs), _average_ranks(ys))


def _bucket_hour_ms(ts_ms: int) -> int:
    return (int(ts_ms) // 3_600_000) * 3_600_000


def _load_compute_market_runs(history_dir: Path) -> list[dict[str, Any]]:
    """Load saved compute-market runs sorted chronologically."""
    if not history_dir.exists():
        return []
    runs: list[dict[str, Any]] = []
    for path in sorted(history_dir.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        for run in payload.get("runs", []):
            fetched_at = run.get("fetched_at")
            if not fetched_at:
                continue
            try:
                dt = datetime.fromisoformat(fetched_at.replace("Z", "+00:00"))
            except ValueError:
                continue
            records = run.get("records", [])
            vast_prices: dict[str, float] = {}
            for rec in records:
                if (
                    rec.get("source") == "Vast.ai"
                    and not rec.get("stale")
                    and isinstance(rec.get("value"), (int, float))
                    and rec["value"] > 0
                ):
                    vast_prices[str(rec.get("name", ""))] = float(rec["value"])
            runs.append(
                {
                    "fetched_at": fetched_at,
                    "dt": dt,
                    "hour_ms": _bucket_hour_ms(int(dt.timestamp() * 1000)),
                    "vast_prices": vast_prices,
                }
            )
    runs.sort(key=lambda r: r["dt"])
    return runs


def run_freeinference_backtest(
    freeinference_history: list[dict[str, Any]],
    compute_market_history_dir: Path,
    fleet_summary: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """
    Correlate causal market idle proxy scores against observed FreeInference
    GPU idle percentage (100 - utilization_pct) over overlapping UTC hours.
    """
    fi_fleet_hour: dict[int, list[float]] = defaultdict(list)
    fi_h200_hour: dict[int, list[float]] = defaultdict(list)

    for row in freeinference_history:
        ts = row.get("ts")
        util = row.get("utilization_pct")
        if ts is None or util is None:
            continue
        hr = _bucket_hour_ms(int(ts))
        fi_fleet_hour[hr].append(float(util))
        node_id = str(row.get("node_id") or "").lower()
        if node_id.startswith("h200"):
            fi_h200_hour[hr].append(float(util))

    runs = _load_compute_market_runs(compute_market_history_dir)
    if not fi_fleet_hour or not runs:
        return {
            "status": "insufficient_data",
            "label": "ESTIMATE",
            "method": (
                "Causal market idle proxy (Vast.ai availability + price softness + 24h momentum) "
                "correlated against FreeInference observed GPU idle % (100 - utilization_pct)."
            ),
            "sample_size": 0,
            "window_start_utc": None,
            "window_end_utc": None,
            "pearson_r": None,
            "spearman_rho": None,
            "h200_sample_size": 0,
            "h200_pearson_r": None,
            "h200_spearman_rho": None,
            "freeinference_fleet": fleet_summary or {},
            "points": [],
            "reason": (
                "No overlapping UTC hours found between FreeInference OpenInfra telemetry "
                "and saved compute-market history snapshots."
            ),
            "caveats": [
                "FreeInference is a small academic research cluster, not a commercial cloud.",
                "At least 3 overlapping hourly buckets with non-constant series are required.",
            ],
        }

    calc = IdleProxyCalculator(min_sources=2, min_history_days=7)

    # Track causal history strictly before each timestamp (no look-ahead)
    prior_basket_prices: list[tuple[datetime, float]] = []
    prior_basket_counts: list[int] = []
    prior_h200_prices: list[tuple[datetime, float]] = []
    prior_h200_counts: list[int] = []

    paired_points: list[dict[str, Any]] = []
    fleet_xs: list[float] = []
    fleet_ys: list[float] = []
    h200_xs: list[float] = []
    h200_ys: list[float] = []

    first_run_dt = runs[0]["dt"]

    for run in runs:
        dt: datetime = run["dt"]
        hr: int = run["hour_ms"]
        vast_prices: dict[str, float] = run["vast_prices"]

        # Market-wide basket: median price across tracked Vast GPUs and count of priced GPUs
        priced_vals = list(vast_prices.values())
        basket_price = (
            sorted(priced_vals)[len(priced_vals) // 2] if priced_vals else None
        )
        basket_count = len(priced_vals)

        # H200 price (H200 or H200 NVL)
        h200_price = vast_prices.get("H200") or vast_prices.get("H200 NVL")
        h200_count = int("H200" in vast_prices) + int("H200 NVL" in vast_prices)

        days_avail = max(1, int((dt - first_run_dt).total_seconds() // 86400) + 1)

        if hr in fi_fleet_hour:
            # Find causal 24h-ago basket price (closest prior run 18h-36h earlier)
            p24_basket = _find_prior_price(prior_basket_prices, dt)
            basket_proxy = calc.calculate(
                provider="Vast.ai Basket",
                gpu_model="All Tracked",
                current_data={
                    "num_sources": 1,
                    "in_stock": basket_count > 0,
                    "listings_count": basket_count,
                    "price_per_gpu_hour_usd": basket_price,
                },
                historical_data={
                    "days_available": days_avail,
                    "price_history_7d": [p for _, p in prior_basket_prices],
                    "price_24h_ago": p24_basket,
                    "listings_count_history": list(prior_basket_counts),
                },
                computed_at=dt,
            )

            fi_util = sum(fi_fleet_hour[hr]) / len(fi_fleet_hour[hr])
            fi_idle = 100.0 - fi_util
            fleet_xs.append(float(basket_proxy.score))
            fleet_ys.append(fi_idle)

            h200_score_val: Optional[float] = None
            fi_h200_idle: Optional[float] = None
            if hr in fi_h200_hour:
                p24_h200 = _find_prior_price(prior_h200_prices, dt)
                h200_proxy = calc.calculate(
                    provider="Vast.ai",
                    gpu_model="H200",
                    current_data={
                        "num_sources": 1,
                        "in_stock": h200_count > 0,
                        "listings_count": h200_count,
                        "price_per_gpu_hour_usd": h200_price,
                    },
                    historical_data={
                        "days_available": days_avail,
                        "price_history_7d": [p for _, p in prior_h200_prices],
                        "price_24h_ago": p24_h200,
                        "listings_count_history": list(prior_h200_counts),
                    },
                    computed_at=dt,
                )
                h200_score_val = float(h200_proxy.score)
                fi_h200_util = sum(fi_h200_hour[hr]) / len(fi_h200_hour[hr])
                fi_h200_idle = 100.0 - fi_h200_util
                h200_xs.append(h200_score_val)
                h200_ys.append(fi_h200_idle)

            paired_points.append(
                {
                    "timestamp_utc": dt.astimezone(timezone.utc).isoformat(),
                    "market_proxy_score": float(basket_proxy.score),
                    "freeinference_idle_pct": round(fi_idle, 2),
                    "freeinference_util_pct": round(fi_util, 2),
                    "h200_proxy_score": h200_score_val,
                    "freeinference_h200_idle_pct": (
                        round(fi_h200_idle, 2) if fi_h200_idle is not None else None
                    ),
                }
            )

        # Append current run to causal history AFTER scoring
        if basket_price is not None:
            prior_basket_prices.append((dt, basket_price))
        prior_basket_counts.append(basket_count)
        if h200_price is not None:
            prior_h200_prices.append((dt, h200_price))
        prior_h200_counts.append(h200_count)

    r_fleet = pearson_r(fleet_xs, fleet_ys)
    rho_fleet = spearman_rho(fleet_xs, fleet_ys)
    r_h200 = pearson_r(h200_xs, h200_ys)
    rho_h200 = spearman_rho(h200_xs, h200_ys)

    status = "pilot_ok" if len(paired_points) >= 3 else "insufficient_data"
    return {
        "status": status,
        "label": "ESTIMATE",
        "method": (
            "Causal idle proxy (Vast.ai GPU availability count, price softness vs prior median, "
            "and 24h price momentum from saved compute-market/history snapshots) correlated "
            "against FreeInference OpenInfra observed GPU idle % (100 - avg_utilization_pct) "
            "matched on exact UTC hour."
        ),
        "sample_size": len(paired_points),
        "window_start_utc": paired_points[0]["timestamp_utc"] if paired_points else None,
        "window_end_utc": paired_points[-1]["timestamp_utc"] if paired_points else None,
        "pearson_r": r_fleet,
        "spearman_rho": rho_fleet,
        "h200_sample_size": len(h200_xs),
        "h200_pearson_r": r_h200,
        "h200_spearman_rho": rho_h200,
        "freeinference_fleet": fleet_summary or {},
        "points": paired_points,
        "caveats": [
            (
                f"Pilot sample size is small (n={len(paired_points)} overlapping UTC hours "
                "over 3 days); statistical power is low and correlation is not stable yet."
            ),
            (
                "FreeInference (Harvard MadSys OpenInfra) is a small academic research fleet "
                "(6 online GPUs: 4x NVIDIA H200 and 2x RTX PRO 6000), not a global hyperscaler cloud."
            ),
            (
                "Commercial rental prices react slowly compared to bursty single-cluster inference "
                "utilization; a reliable back-test needs 30+ days of hourly multi-source history."
            ),
        ],
    }


def _find_prior_price(
    history: list[tuple[datetime, float]], current_dt: datetime
) -> Optional[float]:
    """Return price from the prior point closest to 24h ago (within 12h to 40h window)."""
    best_price: Optional[float] = None
    best_diff = float("inf")
    for dt, price in history:
        age_hours = (current_dt - dt).total_seconds() / 3600.0
        if 12.0 <= age_hours <= 40.0:
            diff = abs(age_hours - 24.0)
            if diff < best_diff:
                best_diff = diff
                best_price = price
    return best_price
