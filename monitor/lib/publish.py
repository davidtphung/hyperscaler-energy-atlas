"""Build the static JSON snapshot the Idle Compute tab reads."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from monitor.connectors.parse import GOOGLE_TOKEN_POINTS, INFERENCEX_THROUGHPUT, model_family_match
from monitor.lib.idle_proxy import IdleProxyCalculator
from monitor.lib.schema import IdleProxy


LIMITATIONS = [
    "The idle proxy is an ESTIMATE. No public source reports true idle compute.",
    "A higher score means more slack in the signals we have. It is not a count of idle GPUs and it is not megawatts.",
    "Prices and dollars are never turned into MW and never written into Hypergrid commitment rows.",
    "City is filled only when the source names a city. Vast place strings, Spheron cluster codes, and OpenRouter country codes are not cities.",
    "OpenRouter names a provider and, through the providers API, country codes. It never names a data center.",
    "io.net and Spheron are unofficial endpoints and can change without notice.",
    "Akash is behind Cloudflare. Some clients get an HTML block page instead of JSON.",
    "Ornn's anonymous endpoint returns the latest index day, not the full history.",
    "Verda's instance-types feed is a list price. It does not say whether the SKU is in stock.",
    "RunPod stock words (High, Medium, Low) are mapped to a slack fraction only inside the proxy. The stock word itself is shown as FACT.",
    "Spheron prices on multi-GPU offers are divided by gpuCount. That per-GPU figure is labeled ESTIMATE. 1-GPU offers are labeled FACT.",
    "Price charts keep each source as its own series. The chart uses the lowest listed price from that source. Sources are not averaged together.",
    "One reading is not a trend. Older points appear only after later pipeline runs append them.",
    "OpenRouter Datasets (token demand) needs an API key. The rankings website is not scraped.",
    "Epoch power, capital cost, and H100-equivalent columns are not read. A campus line is a lab-to-campus tag with Epoch's confidence word, linked to a Hypergrid row id.",
    "FreeInference's utilization API was not found, so the proxy is not back-tested against a ground-truth utilization series.",
    "Provider tiers count models in the endpoints queried this run. Weekly tokens by provider are not public and are not estimated.",
]


def publish_snapshot(
    *,
    output_dir: Path,
    run_id: str,
    fetched_at: datetime,
    results: list,
    proxies: list[IdleProxy],
) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    history_path = output_dir / "price-history.json"
    status_path = output_dir / "source-status.json"

    rows = []
    summaries = []
    indices = []
    models = []
    hf_models = []
    providers = []
    endpoints = []
    campuses = []
    token_demand = {
        "status": "missing",
        "message": "OpenRouter did not return a datasets result.",
    }
    vidraft = None
    market = {
        "tiers": [],
        "single_provider_models": [],
        "price_spreads": [],
        "uptime": [],
        "queried_model_count": 0,
        "note": "OpenRouter never names a data center.",
    }
    backtest = {
        "status": "not_computed",
        "kind": "FACT",
        "reason": "FreeInference was not in this run.",
        "evidence": None,
    }

    for result in results:
        extras = result.extras or {}
        rows.extend(result.rows or [])
        summaries.extend(extras.get("summaries") or [])
        indices.extend(extras.get("indices") or [])
        if extras.get("models") and result.metadata.source == "OpenRouter":
            models = extras["models"]
            providers = extras.get("providers") or []
            endpoints = extras.get("endpoints") or []
            market = extras.get("market") or market
            token_demand = extras.get("token_demand") or token_demand
        if extras.get("models") and result.metadata.source == "Hugging Face":
            hf_models = extras["models"]
            vidraft = extras.get("vidraft")
        if extras.get("campuses"):
            campuses = extras["campuses"]

        if result.metadata.source == "FreeInference":
            backtest = {
                "status": "not_computed",
                "kind": "FACT",
                "reason": result.error,
                "evidence": result.evidence,
                "correlation": None,
            }

    sources = _source_table(results, status_path, fetched_at)
    if vidraft and not vidraft.get("ok"):
        sources.append({
            "source": "Hugging Face VIDraft",
            "url": "https://huggingface.co/datasets/VIDraft/ai-model-market-daily",
            "method": "dataset",
            "cadence": "daily",
            "tos_status": "CC BY 4.0 dataset, if the dataset server is up",
            "unofficial": False,
            "ok": False,
            "http_status": vidraft.get("http_status"),
            "error": "VIDraft rows endpoint did not return usable rows",
            "evidence": vidraft.get("evidence"),
            "records": 0,
            "freshness": "unavailable",
            "fetched_at": fetched_at.isoformat(),
        })

    series = _merge_series(history_path, _series_from_rows(rows, indices))
    proxy_payload = [
        {
            "provider": proxy.provider,
            "gpu_model": proxy.gpu_model,
            "score": float(proxy.score),
            "confidence": float(proxy.confidence),
            "explanation": proxy.explanation,
            "components": json.loads(proxy.components_json),
            "kind": "ESTIMATE",
        }
        for proxy in proxies
    ]
    proxy_payload.sort(key=lambda item: (-item["score"], item["gpu_model"], item["provider"]))

    drops = _model_drops(models)
    token_prices = _token_prices(models)
    rents = _rent_choices(rows)

    snapshot = {
        "fetched_at": fetched_at.isoformat(),
        "run_id": run_id,
        "quotes": rows,
        "summaries": summaries,
        "proxy_scores": proxy_payload,
        "price_series": series,
        "model_drops": {"openrouter": drops, "huggingface": hf_models[:30]},
        "token_prices": token_prices,
        "providers": providers,
        "endpoints": endpoints,
        "where_note": "Served by provider X in country Y. OpenRouter does not name a data center.",
        "tiers": market.get("tiers") or [],
        "single_provider_models": market.get("single_provider_models") or [],
        "price_spreads": market.get("price_spreads") or [],
        "uptime": market.get("uptime") or [],
        "market_note": market.get("note"),
        "queried_model_count": market.get("queried_model_count") or 0,
        "indices": indices,
        "campuses": campuses,
        "token_demand": token_demand,
        "google_token_points": GOOGLE_TOKEN_POINTS,
        "calculator": {
            "throughput": INFERENCEX_THROUGHPUT,
            "blend": "8 input tokens to 1 output token",
            "rents": rents,
        },
        "backtest": backtest,
        "sources": sources,
        "limitations": LIMITATIONS,
    }
    _write(output_dir / "latest.json", snapshot)
    day = fetched_at.astimezone(timezone.utc).date().isoformat()
    history_dir = output_dir / "history"
    history_dir.mkdir(parents=True, exist_ok=True)
    _write(history_dir / f"{day}.json", {"date": day, "fetched_at": snapshot["fetched_at"], "sources": sources, "series_count": len(series)})
    _write(output_dir / "providers.json", providers)
    _write(output_dir / "health.json", {
        "status": "ok" if any(s["ok"] for s in sources) else "degraded",
        "last_run": fetched_at.isoformat(),
        "quotes_count": len(rows),
        "proxies_count": len(proxy_payload),
        "sources_ok": sum(1 for s in sources if s["ok"]),
        "sources_failed": sum(1 for s in sources if not s["ok"]),
    })
    return snapshot


def compute_proxies(rows: list[dict], weights: dict, min_sources: int, min_history_days: int) -> list[IdleProxy]:
    calc = IdleProxyCalculator(weights=weights, min_sources=min_sources, min_history_days=min_history_days)
    groups: dict[tuple, list] = {}
    for row in rows:
        if row.get("kind") != "gpu_rent":
            continue
        if row.get("available_ratio") is None and row.get("in_stock") is None and not row.get("listings_count"):
            continue
        key = (row.get("source"), row.get("provider"), row.get("gpu_model"))
        groups.setdefault(key, []).append(row)
    proxies = []
    for (source, provider, gpu), group in groups.items():
        fact_prices = [
            row["price_per_gpu_hour_usd"]
            for row in group
            if row.get("price_per_gpu_hour_usd") is not None and row.get("price_label") == "FACT"
        ]
        any_prices = [row["price_per_gpu_hour_usd"] for row in group if row.get("price_per_gpu_hour_usd") is not None]
        prices = fact_prices or any_prices
        ratio = next((row.get("available_ratio") for row in group if row.get("available_ratio") is not None), None)
        hired = next((row.get("hired_count") for row in group if row.get("hired_count") is not None), None)
        total = next((row.get("total_count") for row in group if row.get("hired_count") is not None), None)
        current = {
            "num_sources": 1,
            "in_stock": any(row.get("in_stock") for row in group),
            "listings_count": sum(row.get("listings_count") or 0 for row in group) or None,
            "price_per_gpu_hour_usd": min(prices) if prices else None,
            "available_ratio": ratio,
            "offered": total,
            "rented": hired,
        }
        history = {"days_available": 0, "price_history_7d": [], "listings_count_history": []}
        try:
            proxy = calc.calculate(provider or source, gpu, current, history)
        except ValueError:
            continue
        proxy.explanation = f"ESTIMATE. {proxy.explanation} Source: {source}. Cheapest offer for this provider and GPU, not an average."
        proxies.append(proxy)
    return proxies


def _series_from_rows(rows: list[dict], indices: list[dict]) -> list[dict]:
    grouped = {}
    for row in rows:
        price = row.get("price_per_gpu_hour_usd")
        if price is None:
            continue
        key = (row.get("source"), row.get("gpu_model"), row.get("billing_type") or "on-demand")
        current = grouped.get(key)
        if current is None or price < current["v"]:
            grouped[key] = {
                "v": price,
                "t": row.get("observed_at"),
                "label": row.get("price_label") or "FACT",
                "provider": row.get("provider"),
            }
    series = []
    for (source, gpu, billing), point in grouped.items():
        series.append({
            "id": _slug(f"{source}-{gpu}-{billing}"),
            "source": source,
            "gpu_model": gpu,
            "billing_type": billing,
            "kind": point["label"],
            "note": f"Lowest listed price from {source} this run ({point['provider']}). Not an average across sources.",
            "points": [{"t": point["t"], "v": point["v"]}],
        })
    for index in indices:
        if index.get("index_value") is None:
            continue
        series.append({
            "id": _slug(f"ornn-{index.get('gpu_model')}"),
            "source": "Ornn OCPI",
            "gpu_model": index.get("gpu_model"),
            "billing_type": "transacted index",
            "kind": "FACT",
            "note": "Ornn transacted index for this GPU. Its own series.",
            "points": [{"t": index.get("date"), "v": index.get("index_value")}],
        })
    return series


def _merge_series(path: Path, fresh: list[dict]) -> list[dict]:
    prior = {}
    if path.exists():
        try:
            loaded = json.loads(path.read_text())
            for item in loaded.get("series") or []:
                prior[item["id"]] = item
        except (json.JSONDecodeError, OSError):
            prior = {}
    for item in fresh:
        existing = prior.get(item["id"])
        if not existing:
            prior[item["id"]] = item
            continue
        points = list(existing.get("points") or [])
        for point in item["points"]:
            points = [p for p in points if p.get("t") != point.get("t")]
            points.append(point)
        points.sort(key=lambda p: p.get("t") or "")
        existing["points"] = points
        existing["note"] = item["note"]
        existing["kind"] = item["kind"]
        prior[item["id"]] = existing
    series = sorted(prior.values(), key=lambda item: (item.get("gpu_model") or "", item.get("source") or ""))
    _write(path, {"series": series})
    return series


def _source_table(results: list, status_path: Path, fetched_at: datetime) -> list[dict]:
    prior = {}
    if status_path.exists():
        try:
            prior = json.loads(status_path.read_text()).get("sources") or {}
        except (json.JSONDecodeError, OSError):
            prior = {}
    rows = []
    now_state = {}
    for result in results:
        meta = result.metadata
        previous = prior.get(meta.source) or {}
        failures = 0 if result.success else int(previous.get("consecutive_failures") or 0) + 1
        if result.success:
            freshness = "fresh"
        elif failures >= 3:
            freshness = "stale"
        else:
            freshness = "unavailable"
        quote_count = len(result.quotes or [])
        row_count = len(result.rows or [])
        # Quotes and rows are the same offers. Count them once.
        record_count = quote_count if quote_count else row_count
        extras = result.extras or {}
        record_count += len(extras.get("models") or [])
        record_count += len(extras.get("indices") or [])
        record_count += len(extras.get("campuses") or [])
        rows.append({
            "source": meta.source,
            "url": meta.url,
            "method": meta.method,
            "cadence": meta.cadence,
            "tos_status": meta.tos_status,
            "unofficial": "unofficial" in (meta.source + meta.tos_status).lower(),
            "ok": result.success,
            "http_status": result.http_status,
            "error": result.error,
            "evidence": result.evidence,
            "records": record_count,
            "freshness": freshness,
            "fetched_at": fetched_at.isoformat(),
        })
        now_state[meta.source] = {
            "consecutive_failures": failures,
            "last_ok": fetched_at.isoformat() if result.success else previous.get("last_ok"),
            "last_error": None if result.success else result.error,
        }
    _write(status_path, {"sources": now_state})
    return rows


def _model_drops(models: list[dict]) -> list[dict]:
    ranked = sorted(
        [m for m in models if isinstance(m.get("id"), str) and not str(m["id"]).startswith("~")],
        key=lambda m: m.get("created") or 0,
        reverse=True,
    )
    drops = []
    for model in ranked[:30]:
        drops.append({
            "id": model.get("id"),
            "name": model.get("name"),
            "created": model.get("created"),
            "prompt_per_token": model.get("prompt_per_token"),
            "completion_per_token": model.get("completion_per_token"),
            "kind": "FACT",
        })
    return drops


def _token_prices(models: list[dict]) -> list[dict]:
    """Prices for the calculator. Priority families are kept even if they are older."""
    wanted = ("deepseek-r1", "deepseek-v3.2", "deepseek-v4", "gemini-4-neon")
    ranked = sorted(
        [
            m for m in models
            if isinstance(m.get("id"), str) and not m["id"].startswith("~") and ":" not in m["id"]
        ],
        key=lambda m: m.get("created") or 0,
        reverse=True,
    )
    picked = []
    seen = set()

    def add(model: dict) -> None:
        mid = model["id"]
        if mid in seen:
            return
        seen.add(mid)
        picked.append({
            "id": mid,
            "name": model.get("name"),
            "prompt_per_token": model.get("prompt_per_token"),
            "completion_per_token": model.get("completion_per_token"),
            "kind": "FACT",
        })

    for token in wanted:
        for model in ranked:
            if model_family_match(model["id"], token):
                add(model)
                break
    for model in ranked:
        if len(picked) >= 12:
            break
        add(model)
    return picked[:12]


def _rent_choices(rows: list[dict]) -> list[dict]:
    choices = []
    for row in rows:
        if row.get("source") != "Verda":
            continue
        if row.get("gpu_count") != 1:
            continue
        if row.get("gpu_model") not in {"GB300", "B300", "B200", "H100", "H200", "A100"}:
            continue
        choices.append({
            "source": "Verda",
            "gpu_model": row.get("gpu_model"),
            "billing_type": row.get("billing_type"),
            "price_per_gpu_hour_usd": row.get("price_per_gpu_hour_usd"),
            "kind": "FACT",
            "instance_type": row.get("instance_type"),
        })
    choices.sort(key=lambda item: (item["gpu_model"] or "", item["billing_type"] or ""))
    return choices


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:80]


def _write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, default=str) + "\n")
