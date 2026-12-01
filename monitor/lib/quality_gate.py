"""
Data-quality gate for the GPU Idle Compute pipeline.

Enforces two mandatory accuracy checks before publishing static JSON:
1. Per-GPU-class sane USD/GPU-hour bounds: fails pipeline publish
   (raises DataQualityGateError) if ANY priced quote or index value falls
   outside sane bounds for its GPU class (catches uncapped cents, un-divided
   8x node totals, placeholder $0.50 prices, or corrupted scrapes).
2. >80% record-count drop detection vs the previous published health.json:
   when a live source that previously reported >=5 records drops by more than
   80% (cur < 0.20 * prev), marks that source `degraded`, records the reason,
   and excludes its potentially truncated rows from publication instead of
   publishing partial junk.
"""

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional
from monitor.lib.schema import IndexValue, Quote, SourceMetadata


logger = logging.getLogger(__name__)


# Sane USD per GPU-hour bounds per canonical GPU class.
# Wide enough to allow real spot discounts and Tier-1 on-demand premiums,
# tight enough to catch unit bugs (cents, un-divided 8x nodes, $0.50 placeholders).
GPU_PRICE_BOUNDS_USD: dict[str, tuple[float, float]] = {
    "GB300": (2.50, 40.00),
    "GB200": (2.00, 35.00),
    "B300": (2.50, 35.00),
    "B200": (2.00, 30.00),
    "GH200": (1.00, 20.00),
    "H200": (1.25, 20.00),
    "H100": (0.60, 15.00),
    "MI300X": (0.80, 15.00),
    "A100": (0.35, 10.00),
    "L40S": (0.30, 8.00),
    "RTX PRO 6000": (0.60, 10.00),
    "RTX 5090": (0.20, 6.00),
    "RTX 4090": (0.10, 4.00),
    "Other": (0.02, 30.00),
}


def canonical_chip(gpu_model: str) -> str:
    """Map raw GPU model name to canonical chip family without mutating raw labels."""
    upper = " ".join(gpu_model.upper().replace("_", " ").replace("-", " ").split())
    # Fractional MIG partitions stay in Other so they never distort full-GPU classes
    if " MIG " in f" {upper} ":
        return "Other"
    if "GB300" in upper:
        return "GB300"
    if "GB200" in upper:
        return "GB200"
    if "B300" in upper:
        return "B300"
    if "B200" in upper:
        return "B200"
    if "GH200" in upper:
        return "GH200"
    if "H200" in upper:
        return "H200"
    if "H100" in upper:
        return "H100"
    if "A100" in upper:
        return "A100"
    if "L40S" in upper:
        return "L40S"
    if "MI300" in upper:
        return "MI300X"
    if "PRO 6000" in upper or "PRO6000" in upper:
        return "RTX PRO 6000"
    if "5090" in upper:
        return "RTX 5090"
    if "4090" in upper:
        return "RTX 4090"
    return "Other"


class DataQualityGateError(RuntimeError):
    """Raised when the data-quality gate rejects publication."""

    def __init__(self, message: str, violations: Optional[list[dict[str, Any]]] = None):
        super().__init__(message)
        self.violations = violations or []


@dataclass
class QualityGateReport:
    """Summary returned when the data-quality gate completes."""

    passed: bool
    checked_quotes: int
    checked_indices: int
    degraded_sources: list[str] = field(default_factory=list)
    price_violations: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "checked_quotes": self.checked_quotes,
            "checked_indices": self.checked_indices,
            "degraded_sources": self.degraded_sources,
            "price_violations": self.price_violations,
        }


def load_prior_source_counts(health_path: Optional[Path]) -> dict[str, int]:
    """Read previous per-source record counts from health.json if available."""
    if not health_path or not health_path.exists():
        return {}
    try:
        payload = json.loads(health_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    counts: dict[str, int] = {}
    for entry in payload.get("sources", []):
        name = entry.get("source")
        status = entry.get("status")
        cnt = entry.get("records_count")
        if name and status == "ok" and isinstance(cnt, int) and cnt > 0:
            counts[str(name)] = cnt
    return counts


def evaluate_quality_gate(
    quotes: list[Quote],
    indices: list[IndexValue],
    sources_status: list[SourceMetadata],
    prior_counts: Optional[dict[str, int]] = None,
    drop_threshold: float = 0.80,
    min_prior_for_drop: int = 5,
) -> tuple[list[Quote], list[IndexValue], QualityGateReport]:
    """
    Validate live pipeline outputs before publish.

    1. Detects any live source whose record count dropped more than `drop_threshold`
       (default 80%) vs `prior_counts` (when prior >= `min_prior_for_drop`):
       marks that source `degraded` and excludes its quotes/indices from publish.
    2. Checks every remaining priced quote and index against GPU_PRICE_BOUNDS_USD:
       raises DataQualityGateError (aborting publish) if any price is out of bounds.

    Returns (filtered_quotes, filtered_indices, QualityGateReport).
    """
    prior = prior_counts or {}
    degraded_sources: set[str] = set()

    for meta in sources_status:
        if meta.status != "ok":
            continue
        prev = prior.get(meta.source)
        if prev is not None and prev >= min_prior_for_drop:
            min_allowed = prev * (1.0 - drop_threshold)
            if meta.records_count < min_allowed:
                drop_pct = ((prev - meta.records_count) / prev) * 100.0
                meta.status = "degraded"
                meta.last_error = (
                    f"Record count dropped {drop_pct:.1f}% vs last run "
                    f"({prev} -> {meta.records_count}); marked degraded and excluded from publish."
                )
                meta.note = meta.last_error
                degraded_sources.add(meta.source)
                logger.warning(f"Quality gate degraded {meta.source}: {meta.last_error}")

    filtered_quotes = [q for q in quotes if q.source not in degraded_sources]
    filtered_indices = [
        idx
        for idx in indices
        if not ("Ornn OCPI" in degraded_sources and idx.series.startswith("Ornn"))
    ]

    violations: list[dict[str, Any]] = []
    checked_quotes = 0
    for q in filtered_quotes:
        if q.price_per_gpu_hour_usd is None:
            continue
        checked_quotes += 1
        price = float(q.price_per_gpu_hour_usd)
        chip = canonical_chip(q.gpu_model)
        lo, hi = GPU_PRICE_BOUNDS_USD.get(chip, GPU_PRICE_BOUNDS_USD["Other"])
        if price < lo or price > hi:
            violations.append(
                {
                    "kind": "quote",
                    "source": q.source,
                    "provider": q.provider,
                    "gpu_model": q.gpu_model,
                    "chip_family": chip,
                    "billing_type": q.billing_type.value,
                    "price_usd": price,
                    "expected_min_usd": lo,
                    "expected_max_usd": hi,
                }
            )

    checked_indices = 0
    for idx in filtered_indices:
        checked_indices += 1
        price = float(idx.value)
        chip = canonical_chip(idx.gpu_model or idx.series)
        lo, hi = GPU_PRICE_BOUNDS_USD.get(chip, GPU_PRICE_BOUNDS_USD["Other"])
        if price < lo or price > hi:
            violations.append(
                {
                    "kind": "index",
                    "source": "Ornn OCPI",
                    "series": idx.series,
                    "gpu_model": idx.gpu_model or idx.series,
                    "chip_family": chip,
                    "price_usd": price,
                    "expected_min_usd": lo,
                    "expected_max_usd": hi,
                }
            )

    if violations:
        sample = "; ".join(
            f"{v['source']} {v['gpu_model']} (${v['price_usd']:.4f} outside "
            f"${v['expected_min_usd']:.2f}-${v['expected_max_usd']:.2f})"
            for v in violations[:5]
        )
        raise DataQualityGateError(
            f"Data-quality gate aborted publish: {len(violations)} out-of-bounds price(s): {sample}",
            violations=violations,
        )

    report = QualityGateReport(
        passed=True,
        checked_quotes=checked_quotes,
        checked_indices=checked_indices,
        degraded_sources=sorted(degraded_sources),
        price_violations=[],
    )
    return filtered_quotes, filtered_indices, report
