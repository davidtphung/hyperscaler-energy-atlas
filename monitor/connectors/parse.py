"""
Pure parsers for recorded and live payloads.

Prices stay in USD per GPU-hour. Nothing here converts dollars to MW.
"""

from __future__ import annotations

import csv
import io
import json
import re
from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Optional

from monitor.lib.schema import BillingType, Quote


FORBIDDEN_EPOCH_FIELDS = {
    "Current H100 equivalents",
    "Current power (MW)",
    "Current total capital cost (2025 USD billions)",
}

# Epoch campus name -> Hypergrid commitment id. Exact, lowercased.
# Ids were checked against src/data/commitments.ts. Power columns are never copied.
EPOCH_HYPERGRID = {
    "colossus 2": "xai-colossus-2",
    "colossus 1": "xai-colossus-1",
    "openai stargate abilene": "stargate-abilene-crusoe-lancium",
    "anthropic-amazon new carlisle": "aws-indiana-11b-newcarlisle",
    "meta prometheus": "meta-prometheus-new-albany-1000",
    "meta hyperion": "meta-hyperion-richland-parish",
    "microsoft fairwater atlanta": "microsoft-fairwater-atlanta-superfactory",
    "microsoft fairwater wisconsin": "microsoft-fairwater-mount-pleasant",
    "anthropic lake mariner": "fluidstack-lake-mariner-it-378",
    "anthropic barber lake": "fluidstack-barber-lake-it-168",
    "anthropic abernathy": "fluidstack-abernathy-it-168",
    "coreweave denton tx": "coreweave-cs-denton-262",
    "coreweave helios": "coreweave-galaxy-helios-phase1-it-133",
    "coreweave ellendale nd": "coreweave-applied-digital-ellendale",
    "coreweave dalton 1 & 2": "coreweave-cs-dalton-175",
    "openai stargate uae": "stargate-uae-phase1-200",
    "amazon madison mega site": "aws-mississippi-10b-madison",
}

INFERENCEX_THROUGHPUT = [
    {
        "id": "50",
        "label": "50 tok/s per user",
        "tokens_per_s": 6079,
        "kind": "FACT",
        "source": "InferenceX, DeepSeek R1 on GB300 NVL72, 8k input and 1k output, prefix caching off",
        "url": "https://inferencex.semianalysis.com/run/deepseek-r1-on-gb300-nvl72",
    },
    {
        "id": "75",
        "label": "75 tok/s per user",
        "tokens_per_s": 5129,
        "kind": "FACT",
        "source": "InferenceX, DeepSeek R1 on GB300 NVL72, 8k input and 1k output, prefix caching off",
        "url": "https://inferencex.semianalysis.com/run/deepseek-r1-on-gb300-nvl72",
    },
    {
        "id": "100",
        "label": "100 tok/s per user",
        "tokens_per_s": 1576,
        "kind": "FACT",
        "source": "InferenceX, DeepSeek R1 on GB300 NVL72, 8k input and 1k output, prefix caching off",
        "url": "https://inferencex.semianalysis.com/run/deepseek-r1-on-gb300-nvl72",
    },
    {
        "id": "peak",
        "label": "Peak, slow per-user speed",
        "tokens_per_s": 18321,
        "kind": "FACT",
        "source": "InferenceX, DeepSeek R1 on GB300 NVL72, 8k input and 1k output, prefix caching off",
        "url": "https://inferencex.semianalysis.com/run/deepseek-r1-on-gb300-nvl72",
    },
]

GOOGLE_TOKEN_POINTS = [
    {
        "period": "Q1 2026",
        "tokens_per_minute_billions": 16,
        "kind": "FACT",
        "note": "Google said model APIs went from 16B to 22B tokens per minute from Q1 to Q2 2026. Dated remark, not interpolated.",
        "url": "https://blog.google/company-news/inside-google/message-ceo/alphabet-earnings-q2-2026/",
    },
    {
        "period": "Q2 2026",
        "tokens_per_minute_billions": 22,
        "kind": "FACT",
        "note": "About 22B tokens per minute, from Alphabet Q2 2026 remarks. Dated remark, not interpolated.",
        "url": "https://blog.google/company-news/inside-google/message-ceo/alphabet-earnings-q2-2026/",
    },
]


class _TitleParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self._in = False
        self.title = ""

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "title":
            self._in = True

    def handle_endtag(self, tag):
        if tag.lower() == "title":
            self._in = False

    def handle_data(self, data):
        if self._in:
            self.title += data


def looks_like_html(text: str) -> bool:
    sample = text.lstrip()[:400].lower()
    return sample.startswith("<!doctype") or sample.startswith("<html") or "<html" in sample[:200]


def html_title(text: str) -> str:
    parser = _TitleParser()
    try:
        parser.feed(text[:8000])
    except Exception:
        return ""
    return " ".join(parser.title.split())[:180]


def evidence_snippet(text: str, limit: int = 240) -> str:
    if looks_like_html(text):
        title = html_title(text)
        if "cloudflare" in text[:2500].lower() or "attention required" in text[:2500].lower():
            return f"Cloudflare HTML page. Title: {title or 'unknown'}."
        if "just a moment" in text[:1500].lower():
            return f"Cloudflare challenge HTML. Title: {title or 'Just a moment'}."
        return f"HTML page, not a data payload. Title: {title or 'none'}."
    compact = " ".join(text.split())
    return compact[:limit]


def money(value) -> Optional[Decimal]:
    if value is None or value == "":
        return None
    try:
        amount = Decimal(str(value))
    except Exception:
        return None
    if amount.is_nan():
        return None
    return amount.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def per_gpu(total, count) -> Optional[Decimal]:
    price = money(total)
    if price is None:
        return None
    try:
        n = int(count)
    except (TypeError, ValueError):
        n = 1
    if n < 1:
        return None
    return (price / Decimal(n)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def make_quote(
    *,
    observed_at: datetime,
    run_id: str,
    raw_hash: str,
    source: str,
    source_url: str,
    provider: str,
    gpu_model: str,
    gpu_count: int,
    region: Optional[str],
    billing: BillingType,
    price: Optional[Decimal],
    in_stock: Optional[bool],
    listings: Optional[int],
    quote_id: str,
) -> Quote:
    quote = Quote(
        quote_id=quote_id,
        observed_at_utc=observed_at,
        source_timestamp=None,
        source=source,
        source_url=source_url,
        provider=provider,
        gpu_model=gpu_model,
        gpu_count=max(1, int(gpu_count or 1)),
        region=region,
        billing_type=billing,
        price_per_gpu_hour_usd=price,
        currency_original="USD",
        in_stock=in_stock,
        listings_count=listings,
        ingest_run_id=run_id,
        raw_payload_hash=raw_hash,
    )
    return quote


def split_shadeform_place(display: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """Return (city, country) only when Shadeform's display_name names them."""
    if not display:
        return None, None
    parts = [part.strip() for part in display.split(",") if part.strip()]
    if len(parts) >= 2:
        return parts[1], parts[0]
    return None, None


def parse_shadeform(data: dict, run_id: str, observed_at: datetime, raw_hash: str, source_url: str):
    types = data.get("instance_types") if isinstance(data, dict) else None
    if not isinstance(types, list):
        raise ValueError("Shadeform JSON has no instance_types list")

    quotes: list[Quote] = []
    rows: list[dict] = []
    by_gpu: dict[str, dict] = {}
    by_pair: dict[tuple[str, str], list] = {}

    for inst in types:
        cloud = inst.get("cloud")
        gpu = inst.get("gpu_type")
        num = inst.get("num_gpus") or 1
        if not cloud or not gpu:
            continue
        try:
            num_i = int(num)
        except (TypeError, ValueError):
            continue
        if num_i < 1:
            continue
        hourly = inst.get("hourly_price")
        per = None
        if hourly is not None:
            per = per_gpu(Decimal(str(hourly)) / Decimal(100), num_i)
        regions = inst.get("availability") or []
        if not isinstance(regions, list):
            continue
        bucket = by_gpu.setdefault(gpu, {"available": 0, "total": 0})
        pair_key = (str(cloud), str(gpu))
        for region in regions:
            if not isinstance(region, dict):
                continue
            bucket["total"] += 1
            available = bool(region.get("available"))
            if available:
                bucket["available"] += 1
            by_pair.setdefault(pair_key, []).append(available)
            if not available:
                continue
            rental = (region.get("rental_type") or "on_demand").lower()
            billing = BillingType.SPOT if rental == "spot" else BillingType.ON_DEMAND
            display = region.get("display_name")
            city, country = split_shadeform_place(display)
            place = display or region.get("region")
            qid = f"shadeform|{cloud}|{gpu}|{num_i}|{place}|{billing.value}|{region.get('region')}"
            quote = make_quote(
                observed_at=observed_at,
                run_id=run_id,
                raw_hash=raw_hash,
                source="Shadeform",
                source_url=source_url,
                provider=str(cloud),
                gpu_model=str(gpu),
                gpu_count=num_i,
                region=place,
                billing=billing,
                price=per,
                in_stock=True,
                listings=1,
                quote_id=qid,
            )
            quotes.append(quote)
            rows.append({
                "source": "Shadeform",
                "unofficial": False,
                "provider": str(cloud),
                "gpu_model": str(gpu),
                "gpu_count": num_i,
                "city": city,
                "country": country,
                "region": place,
                "billing_type": billing.value,
                "price_per_gpu_hour_usd": float(per) if per is not None else None,
                "price_label": "FACT",
                "price_note": "Shadeform hourly_price is cents for the instance. Divided by 100 and by GPU count.",
                "in_stock": True,
                "listings_count": 1,
                "kind": "gpu_rent",
                "observed_at": observed_at.isoformat(),
            })

    for row in rows:
        flags = by_pair.get((row["provider"], row["gpu_model"]), [])
        total = len(flags)
        avail = sum(1 for flag in flags if flag)
        row["available_count"] = avail
        row["total_count"] = total
        row["available_ratio"] = (avail / total) if total else None
        row["ratio_unit"] = "regions"

    summaries = [
        {
            "source": "Shadeform",
            "gpu_model": gpu,
            "available": counts["available"],
            "total": counts["total"],
            "unit": "regions",
            "kind": "FACT",
        }
        for gpu, counts in sorted(by_gpu.items())
    ]
    return quotes, rows, {"summaries": summaries}


def parse_ionet(data: dict, run_id: str, observed_at: datetime, raw_hash: str, source_url: str):
    if not isinstance(data, dict) or data.get("status") != "succeeded" or not isinstance(data.get("data"), list):
        raise ValueError("io.net JSON is missing status=succeeded and data")
    quotes = []
    rows = []
    summaries = []
    for item in data["data"]:
        name = item.get("hardware_name")
        if not name:
            continue
        total = item.get("total")
        hired = item.get("hired")
        idle = item.get("idle")
        price = money(item.get("price"))
        if price is not None and price == 0:
            price = None
            price_note = "Source sent price 0. Omitted rather than treated as a real $0 rate."
        else:
            price_note = None
        in_stock = None if idle is None else int(idle) > 0
        ratio = None
        if isinstance(total, (int, float)) and total:
            ratio = float(idle or 0) / float(total)
        qid = f"ionet|{name}"
        quotes.append(make_quote(
            observed_at=observed_at,
            run_id=run_id,
            raw_hash=raw_hash,
            source="io.net (unofficial)",
            source_url=source_url,
            provider="io.net",
            gpu_model=str(name),
            gpu_count=1,
            region=None,
            billing=BillingType.ON_DEMAND,
            price=price,
            in_stock=in_stock,
            listings=int(idle) if isinstance(idle, int) else None,
            quote_id=qid,
        ))
        rows.append({
            "source": "io.net (unofficial)",
            "unofficial": True,
            "provider": "io.net",
            "gpu_model": str(name),
            "gpu_count": 1,
            "city": None,
            "country": None,
            "region": None,
            "billing_type": "on-demand",
            "price_per_gpu_hour_usd": float(price) if price is not None else None,
            "price_label": "FACT" if price is not None else None,
            "price_note": price_note,
            "in_stock": in_stock,
            "listings_count": idle if isinstance(idle, int) else None,
            "available_count": idle if isinstance(idle, int) else None,
            "total_count": total if isinstance(total, int) else None,
            "hired_count": hired if isinstance(hired, int) else None,
            "available_ratio": ratio,
            "ratio_unit": "gpus",
            "kind": "gpu_rent",
            "observed_at": observed_at.isoformat(),
        })
        summaries.append({
            "source": "io.net (unofficial)",
            "gpu_model": str(name),
            "available": idle if isinstance(idle, int) else None,
            "total": total if isinstance(total, int) else None,
            "hired": hired if isinstance(hired, int) else None,
            "unit": "gpus",
            "kind": "FACT",
            "unofficial": True,
        })
    return quotes, rows, {"summaries": summaries}


def parse_spheron(data: dict, run_id: str, observed_at: datetime, raw_hash: str, source_url: str):
    items = data.get("data") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ValueError("Spheron JSON has no data list")
    quotes = []
    rows = []
    summaries = []
    for item in items:
        gpu = item.get("displayName") or item.get("gpuModel")
        if not gpu:
            continue
        summaries.append({
            "source": "Spheron (unofficial)",
            "gpu_model": str(gpu),
            "available": item.get("totalAvailable"),
            "total": item.get("totalAvailable"),
            "unit": "offers (available count from the API)",
            "kind": "FACT",
            "unofficial": True,
        })
        for offer in item.get("offers") or []:
            if not isinstance(offer, dict):
                continue
            count = offer.get("gpuCount") or 1
            try:
                count_i = int(count)
            except (TypeError, ValueError):
                count_i = 1
            raw_price = money(offer.get("price"))
            per = per_gpu(offer.get("price"), count_i)
            spot = offer.get("spot_price")
            name = (offer.get("name") or "").lower()
            is_spot = spot not in (None, 0, "0") and "spot" in name or (spot is not None and offer.get("price") == spot and "spot" in name)
            billing = BillingType.SPOT if "spot" in name else BillingType.ON_DEMAND
            provider = str(offer.get("provider") or "spheron")
            clusters = offer.get("clusters") or []
            region = ", ".join(str(c) for c in clusters) if clusters else None
            label = "FACT" if count_i == 1 else "ESTIMATE"
            note = None if count_i == 1 else "Per GPU figure is the offer price divided by gpuCount. The API does not label the unit. 1-GPU offers are used as printed."
            qid = f"spheron|{offer.get('offerId') or provider}|{gpu}|{billing.value}"
            if offer.get("available") is False:
                continue
            quotes.append(make_quote(
                observed_at=observed_at,
                run_id=run_id,
                raw_hash=raw_hash,
                source="Spheron (unofficial)",
                source_url=source_url,
                provider=provider,
                gpu_model=str(gpu),
                gpu_count=count_i,
                region=region,
                billing=billing,
                price=per,
                in_stock=True if offer.get("available") else None,
                listings=1,
                quote_id=qid,
            ))
            rows.append({
                "source": "Spheron (unofficial)",
                "unofficial": True,
                "provider": provider,
                "gpu_model": str(gpu),
                "gpu_count": count_i,
                "city": None,
                "country": None,
                "region": region,
                "billing_type": billing.value,
                "price_per_gpu_hour_usd": float(per) if per is not None else None,
                "raw_price": float(raw_price) if raw_price is not None else None,
                "price_label": label if per is not None else None,
                "price_note": note,
                "in_stock": bool(offer.get("available")),
                "listings_count": 1,
                "available_count": item.get("totalAvailable"),
                "total_count": item.get("totalAvailable"),
                "kind": "gpu_rent",
                "observed_at": observed_at.isoformat(),
            })
    return quotes, rows, {"summaries": summaries}


def parse_vast_offers(offers: list, run_id: str, observed_at: datetime, raw_hash: str, source_url: str):
    quotes = []
    rows = []
    seen = set()
    for offer in offers:
        if not isinstance(offer, dict):
            continue
        oid = offer.get("id")
        if oid in seen:
            continue
        seen.add(oid)
        gpu = offer.get("gpu_name")
        if not gpu:
            continue
        num = offer.get("num_gpus") or 1
        try:
            num_i = int(num)
        except (TypeError, ValueError):
            num_i = 1
        if num_i < 1:
            continue
        per = per_gpu(offer.get("dph_total"), num_i)
        place = offer.get("geolocation")
        if isinstance(place, str):
            place = place.strip(" ,") or None
        label = "FACT" if num_i == 1 else "ESTIMATE"
        note = None if num_i == 1 else "dph_total divided by num_gpus. Vast search with num_gpus=1 is used as printed."
        qid = f"vast|{oid}"
        quotes.append(make_quote(
            observed_at=observed_at,
            run_id=run_id,
            raw_hash=raw_hash,
            source="Vast.ai",
            source_url=source_url,
            provider="Vast.ai",
            gpu_model=str(gpu),
            gpu_count=num_i,
            region=place,
            billing=BillingType.ON_DEMAND,
            price=per,
            in_stock=True,
            listings=1,
            quote_id=qid,
        ))
        rows.append({
            "source": "Vast.ai",
            "unofficial": False,
            "provider": "Vast.ai",
            "gpu_model": str(gpu),
            "gpu_count": num_i,
            "city": None,
            "country": _vast_country(place),
            "region": place,
            "billing_type": "on-demand",
            "price_per_gpu_hour_usd": float(per) if per is not None else None,
            "price_label": label if per is not None else None,
            "price_note": note or "Place is the host geolocation string. It is not treated as a city.",
            "in_stock": True,
            "listings_count": 1,
            "kind": "gpu_rent",
            "observed_at": observed_at.isoformat(),
            "offer_id": oid,
        })
    return quotes, rows, {}


def _vast_country(place: Optional[str]) -> Optional[str]:
    if not place or "," not in place:
        return None
    return place.split(",")[-1].strip() or None


RUNPOD_STOCK_RATIO = {"High": 0.85, "Medium": 0.5, "Low": 0.2}


def parse_runpod(data: dict, run_id: str, observed_at: datetime, raw_hash: str, source_url: str):
    types = (((data or {}).get("data") or {}).get("gpuTypes")) if isinstance(data, dict) else None
    if not isinstance(types, list):
        raise ValueError("RunPod JSON has no data.gpuTypes list")
    quotes = []
    rows = []
    summaries = []
    for item in types:
        name = item.get("displayName") or item.get("id")
        if not name:
            continue
        lowest = item.get("lowestPrice") or {}
        price = money(lowest.get("uninterruptablePrice"))
        spot = money(lowest.get("minimumBidPrice"))
        stock = lowest.get("stockStatus")
        ratio = RUNPOD_STOCK_RATIO.get(stock) if isinstance(stock, str) else None
        in_stock = stock in RUNPOD_STOCK_RATIO if stock else None
        if price is None and stock is None and spot is None:
            continue
        qid = f"runpod|{item.get('id') or name}|on-demand"
        if price is not None or stock is not None:
            quotes.append(make_quote(
                observed_at=observed_at,
                run_id=run_id,
                raw_hash=raw_hash,
                source="RunPod",
                source_url=source_url,
                provider="RunPod",
                gpu_model=str(name),
                gpu_count=1,
                region=None,
                billing=BillingType.ON_DEMAND,
                price=price,
                in_stock=in_stock,
                listings=None,
                quote_id=qid,
            ))
            rows.append({
                "source": "RunPod",
                "unofficial": False,
                "provider": "RunPod",
                "gpu_model": str(name),
                "gpu_count": 1,
                "city": None,
                "country": None,
                "region": None,
                "billing_type": "on-demand",
                "price_per_gpu_hour_usd": float(price) if price is not None else None,
                "price_label": "FACT" if price is not None else None,
                "price_note": "lowestPrice.uninterruptablePrice. Stock status is a separate field.",
                "in_stock": in_stock,
                "stock_status": stock,
                "available_ratio": ratio,
                "ratio_unit": "stock status mapped for the proxy only",
                "kind": "gpu_rent",
                "observed_at": observed_at.isoformat(),
            })
            summaries.append({
                "source": "RunPod",
                "gpu_model": str(name),
                "available": None,
                "total": None,
                "unit": "stock status",
                "stock_status": stock,
                "kind": "FACT",
            })
        if spot is not None:
            rows.append({
                "source": "RunPod",
                "unofficial": False,
                "provider": "RunPod",
                "gpu_model": str(name),
                "gpu_count": 1,
                "city": None,
                "country": None,
                "region": None,
                "billing_type": "spot",
                "price_per_gpu_hour_usd": float(spot),
                "price_label": "FACT",
                "price_note": "lowestPrice.minimumBidPrice, the spot bid floor.",
                "in_stock": in_stock,
                "stock_status": stock,
                "kind": "gpu_rent",
                "observed_at": observed_at.isoformat(),
            })
    return quotes, rows, {"summaries": summaries}


def parse_openrouter_models(data: dict) -> list[dict]:
    items = data.get("data") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ValueError("OpenRouter models JSON has no data list")
    models = []
    for item in items:
        pricing = item.get("pricing") or {}
        created = item.get("created")
        models.append({
            "id": item.get("id"),
            "name": item.get("name"),
            "created": created,
            "hugging_face_id": item.get("hugging_face_id"),
            "prompt_per_token": _float_or_none(pricing.get("prompt")),
            "completion_per_token": _float_or_none(pricing.get("completion")),
            "kind": "FACT",
        })
    return models


def parse_openrouter_providers(data: dict) -> list[dict]:
    items = data.get("data") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ValueError("OpenRouter providers JSON has no data list")
    providers = []
    for item in items:
        centers = item.get("datacenters") or []
        if isinstance(centers, str):
            centers = [centers]
        providers.append({
            "name": item.get("name"),
            "slug": item.get("slug"),
            "headquarters": item.get("headquarters"),
            "country_codes": [c for c in centers if isinstance(c, str)],
        })
    return providers


def _norm_name(value: Optional[str]) -> str:
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


def match_provider_countries(provider_name: str, providers: list[dict]) -> list[str]:
    target = _norm_name(provider_name)
    if not target:
        return []
    for provider in providers:
        if _norm_name(provider.get("name")) == target or _norm_name(provider.get("slug")) == target:
            return list(provider.get("country_codes") or [])
    for provider in providers:
        name = _norm_name(provider.get("name"))
        if name and (name in target or target in name):
            return list(provider.get("country_codes") or [])
    return []


def parse_openrouter_endpoints(data: dict, providers: list[dict]) -> list[dict]:
    block = data.get("data") if isinstance(data, dict) else None
    if not isinstance(block, dict) or not isinstance(block.get("endpoints"), list):
        raise ValueError("OpenRouter endpoints JSON has no data.endpoints list")
    model_id = block.get("id")
    rows = []
    for endpoint in block["endpoints"]:
        pricing = endpoint.get("pricing") or {}
        provider_name = endpoint.get("provider_name") or ""
        countries = match_provider_countries(provider_name, providers)
        rows.append({
            "model_id": endpoint.get("model_id") or model_id,
            "model_name": endpoint.get("model_name") or block.get("name"),
            "provider_name": provider_name,
            "tag": endpoint.get("tag"),
            "quantization": endpoint.get("quantization"),
            "prompt_per_token": _float_or_none(pricing.get("prompt")),
            "completion_per_token": _float_or_none(pricing.get("completion")),
            "uptime_last_5m": endpoint.get("uptime_last_5m"),
            "uptime_last_30m": endpoint.get("uptime_last_30m"),
            "uptime_last_1d": endpoint.get("uptime_last_1d"),
            "country_codes": countries,
            "kind": "FACT",
            "place_note": "Provider and country only. OpenRouter does not name a data center. The tag is a provider label, not a campus.",
        })
    return rows


def parse_ornn(data: dict) -> list[dict]:
    if not isinstance(data, dict) or not data.get("success") or not isinstance(data.get("data"), list):
        raise ValueError("Ornn JSON is missing success and data")
    rows = []
    for item in data["data"]:
        value = money(item.get("index_value"))
        rows.append({
            "source": "Ornn OCPI",
            "gpu_model": item.get("gpu_type"),
            "region": item.get("region") or "global",
            "index_value": float(value) if value is not None else None,
            "date": item.get("date") or data.get("date"),
            "unit": "USD per GPU-hour, transacted index",
            "kind": "FACT",
            "note": "Anonymous /api/daily-index/all returns the latest day only. The paid host data.ornn.com requires a key for history.",
        })
    return rows


def parse_hf_models(data) -> list[dict]:
    if not isinstance(data, list):
        raise ValueError("Hugging Face models JSON is not a list")
    rows = []
    for item in data:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        rows.append({
            "id": item.get("id"),
            "created_at": item.get("createdAt"),
            "downloads": item.get("downloads"),
            "likes": item.get("likes"),
            "pipeline_tag": item.get("pipeline_tag"),
            "kind": "FACT",
        })
    return rows


def parse_akash(data: dict, run_id: str, observed_at: datetime, raw_hash: str, source_url: str):
    if not isinstance(data, dict) or not isinstance(data.get("models"), list):
        raise ValueError("Akash JSON has no models list")
    quotes = []
    rows = []
    summaries = []
    fleet = data.get("availability") or {}
    summaries.append({
        "source": "Akash",
        "gpu_model": "all models",
        "available": fleet.get("available"),
        "total": fleet.get("total"),
        "unit": "gpus",
        "kind": "FACT",
    })
    for item in data["models"]:
        model = item.get("model") or "unknown"
        ram = item.get("ram") or ""
        interface = item.get("interface") or ""
        label = " ".join(part for part in [str(model).upper(), str(ram), str(interface)] if part)
        avail = (item.get("availability") or {})
        available = avail.get("available")
        total = avail.get("total")
        price = None
        price_block = item.get("price") or {}
        if isinstance(price_block, dict):
            price = money(price_block.get("min"))
        ratio = None
        if isinstance(total, (int, float)) and total:
            ratio = float(available or 0) / float(total)
        in_stock = None if available is None else int(available) > 0
        qid = f"akash|{label}"
        quotes.append(make_quote(
            observed_at=observed_at,
            run_id=run_id,
            raw_hash=raw_hash,
            source="Akash",
            source_url=source_url,
            provider="Akash",
            gpu_model=label,
            gpu_count=1,
            region=None,
            billing=BillingType.ON_DEMAND,
            price=price,
            in_stock=in_stock,
            listings=available if isinstance(available, int) else None,
            quote_id=qid,
        ))
        rows.append({
            "source": "Akash",
            "unofficial": False,
            "provider": "Akash",
            "gpu_model": label,
            "gpu_count": 1,
            "city": None,
            "country": None,
            "region": None,
            "billing_type": "on-demand",
            "price_per_gpu_hour_usd": float(price) if price is not None else None,
            "price_label": "FACT" if price is not None else None,
            "price_note": "Minimum USD price from the console API. No city is provided.",
            "in_stock": in_stock,
            "available_count": available,
            "total_count": total,
            "available_ratio": ratio,
            "ratio_unit": "gpus",
            "listings_count": available if isinstance(available, int) else None,
            "kind": "gpu_rent",
            "observed_at": observed_at.isoformat(),
        })
        summaries.append({
            "source": "Akash",
            "gpu_model": label,
            "available": available,
            "total": total,
            "unit": "gpus",
            "kind": "FACT",
        })
    return quotes, rows, {"summaries": summaries, "fleet": fleet}


def parse_verda(data, run_id: str, observed_at: datetime, raw_hash: str, source_url: str):
    if not isinstance(data, list):
        raise ValueError("Verda instance-types JSON is not a list")
    quotes = []
    rows = []
    for item in data:
        gpu = item.get("gpu") or {}
        count = gpu.get("number_of_gpus") or 0
        try:
            count_i = int(count)
        except (TypeError, ValueError):
            continue
        if count_i < 1:
            continue
        model = item.get("model") or item.get("name") or item.get("instance_type")
        instance = item.get("instance_type")
        for field, billing, label in (
            ("price_per_hour", BillingType.ON_DEMAND, "on-demand"),
            ("spot_price", BillingType.SPOT, "spot"),
        ):
            per = per_gpu(item.get(field), count_i)
            if per is None:
                continue
            qid = f"verda|{instance}|{label}"
            quotes.append(make_quote(
                observed_at=observed_at,
                run_id=run_id,
                raw_hash=raw_hash,
                source="Verda",
                source_url=source_url,
                provider="Verda",
                gpu_model=str(model),
                gpu_count=count_i,
                region=None,
                billing=billing,
                price=per,
                in_stock=None,
                listings=None,
                quote_id=qid,
            ))
            rows.append({
                "source": "Verda",
                "unofficial": False,
                "provider": "Verda",
                "gpu_model": str(model),
                "instance_type": instance,
                "gpu_count": count_i,
                "city": None,
                "country": None,
                "region": None,
                "billing_type": label,
                "price_per_gpu_hour_usd": float(per),
                "price_label": "FACT",
                "price_note": "instance price_per_hour divided by number_of_gpus. Availability is not in this endpoint, so in_stock is empty.",
                "in_stock": None,
                "kind": "gpu_rent",
                "observed_at": observed_at.isoformat(),
            })
    return quotes, rows, {}


def _split_epoch_party(text: str) -> list[dict]:
    people = []
    if not text:
        return people
    for chunk in text.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "#" in chunk:
            name, confidence = chunk.rsplit("#", 1)
            people.append({"name": name.strip(), "confidence": confidence.strip()})
        else:
            people.append({"name": chunk, "confidence": None})
    return people


def parse_epoch_csv(text: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or "Name" not in reader.fieldnames:
        raise ValueError("Epoch CSV is missing the Name column")
    campuses = []
    for row in reader:
        name = (row.get("Name") or "").strip()
        hypergrid_id = EPOCH_HYPERGRID.get(name.lower())
        if not hypergrid_id:
            continue
        campus = {
            "epoch_name": name,
            "hypergrid_id": hypergrid_id,
            "owner": _split_epoch_party(row.get("Owner") or ""),
            "users": _split_epoch_party(row.get("Users") or ""),
            "country": row.get("Country") or None,
            "address": row.get("Address") or None,
            "kind": "FACT",
            "note": "Epoch user tags with Epoch's confidence word. This is not a claim that a model runs at the campus. Epoch power and H100-equivalent columns are not read.",
        }
        for forbidden in FORBIDDEN_EPOCH_FIELDS:
            if forbidden in campus:
                raise RuntimeError("epoch parser copied a forbidden column")
        campuses.append(campus)
    return campuses


def _float_or_none(value) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def model_family_match(model_id: str, token: str) -> bool:
    """True when token is a whole family name, not a prefix of a different id.

    deepseek-r1 matches deepseek-r1-0528. It does not match deepseek-r1t2-chimera.
    """
    start = 0
    while True:
        idx = model_id.find(token, start)
        if idx < 0:
            return False
        end = idx + len(token)
        if end == len(model_id) or model_id[end] in "-/.":
            return True
        start = idx + 1


def select_endpoint_models(models: list[dict], limit: int = 12) -> list[str]:
    """Pick real model ids for the endpoints API.

    Skip alias ids that start with ~ and variant ids that contain a colon
    (batch, extended). Take the newest id for each priority family first so
    a crowd of similarly named releases cannot crowd out DeepSeek R1.
    """
    wanted = ("deepseek-r1", "deepseek-v3.2", "deepseek-v4", "gemini-4-neon", "claude-opus")
    ranked = sorted(
        [
            m for m in models
            if isinstance(m.get("id"), str) and not m["id"].startswith("~") and ":" not in m["id"]
        ],
        key=lambda m: m.get("created") or 0,
        reverse=True,
    )
    chosen: list[str] = []
    for token in wanted:
        for model in ranked:
            if model_family_match(model["id"], token) and model["id"] not in chosen:
                chosen.append(model["id"])
                break
    for model in ranked:
        if len(chosen) >= limit:
            break
        if model["id"] not in chosen:
            chosen.append(model["id"])
    return chosen[:limit]


def build_market_structure(endpoints: list[dict]) -> dict:
    by_model: dict[str, list[dict]] = {}
    for endpoint in endpoints:
        by_model.setdefault(endpoint.get("model_id") or "", []).append(endpoint)
    by_model.pop("", None)
    model_count = len(by_model)
    provider_models: dict[str, set] = {}
    for model_id, group in by_model.items():
        for endpoint in group:
            provider_models.setdefault(endpoint.get("provider_name") or "unknown", set()).add(model_id)
    tiers = []
    for provider, models in sorted(provider_models.items(), key=lambda item: (-len(item[1]), item[0])):
        tiers.append({
            "provider": provider,
            "models_served": len(models),
            "share_of_queried_models": (len(models) / model_count) if model_count else None,
            "kind": "ESTIMATE",
            "note": "Count of queried models this provider serves. Weekly tokens by provider are not public and are not estimated.",
        })
    single = []
    spreads = []
    uptime = []
    for model_id, group in by_model.items():
        names = []
        for endpoint in group:
            name = endpoint.get("provider_name") or "unknown"
            if name not in names:
                names.append(name)
        if len(names) == 1:
            single.append({
                "model_id": model_id,
                "provider": names[0],
                "kind": "FACT",
                "note": "Among the models whose endpoints were queried this run, not the full catalog.",
            })
        priced = []
        for endpoint in group:
            prompt = endpoint.get("prompt_per_token")
            if prompt is None:
                continue
            priced.append((endpoint.get("provider_name") or "unknown", prompt * 1_000_000))
        if priced:
            priced.sort(key=lambda item: item[1])
            median = priced[len(priced) // 2][1]
            cheapest_name, cheapest = priced[0]
            spreads.append({
                "model_id": model_id,
                "cheapest_provider": cheapest_name,
                "cheapest_prompt_usd_per_million": cheapest,
                "median_prompt_usd_per_million": median,
                "spread_usd_per_million": median - cheapest,
                "provider_count": len(priced),
                "kind": "FACT",
                "note": "Cheapest and median provider prompt price for this model. Not an average across GPU rental sources.",
            })
        for endpoint in group:
            uptime.append({
                "model_id": model_id,
                "provider": endpoint.get("provider_name"),
                "tag": endpoint.get("tag"),
                "country_codes": endpoint.get("country_codes") or [],
                "uptime_last_5m": endpoint.get("uptime_last_5m"),
                "uptime_last_30m": endpoint.get("uptime_last_30m"),
                "uptime_last_1d": endpoint.get("uptime_last_1d"),
                "kind": "FACT",
            })
    return {
        "queried_model_count": model_count,
        "tiers": tiers,
        "single_provider_models": single,
        "price_spreads": spreads,
        "uptime": uptime,
        "note": "OpenRouter never names a data center. Country codes come from the providers API.",
    }


def loads_json(text: str):
    return json.loads(text)
