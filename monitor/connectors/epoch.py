"""
Connector for Epoch AI frontier data centers CSV (CC-BY).

CSV: https://epoch.ai/data/data_centers/data_centers.csv
Joins Epoch lab-to-campus user tags (with Epoch confidence words) to verified
Hypergrid public/data.json row IDs.

HARD RULE: Epoch MW figures are NEVER extracted, emitted, or imported into
Hypergrid data.json or UI rows.
"""

import csv
import io
import json
import logging
import re
from pathlib import Path
from typing import Any, Optional
from monitor.connectors.base import BaseConnector, FetchResult
from monitor.lib.schema import EpochCampusLink


logger = logging.getLogger(__name__)


# Verified Epoch campus name (or substring match) -> Hypergrid public/data.json row id
EPOCH_TO_HYPERGRID_ID: list[tuple[str, str]] = [
    ("Colossus 2", "xai-colossus-2"),
    ("Colossus 1", "xai-colossus-1"),
    ("Stargate Abilene", "stargate-abilene-crusoe-lancium"),
    ("Anthropic-Amazon New Carlisle", "aws-indiana-11b-newcarlisle"),
    ("Meta Prometheus", "meta-prometheus-new-albany-1000"),
    ("Meta Hyperion", "meta-hyperion-richland-parish"),
    ("Fairwater Atlanta", "microsoft-fairwater-atlanta-superfactory"),
    ("Fairwater Wisconsin", "microsoft-fairwater-mount-pleasant"),
    ("Lake Mariner", "fluidstack-lake-mariner-it-378"),
    ("Barber Lake", "fluidstack-barber-lake-it-168"),
    ("Abernathy", "fluidstack-abernathy-it-168"),
    ("CoreWeave Denton", "coreweave-cs-denton-262"),
    ("Helios", "coreweave-galaxy-helios-phase1-it-133"),
    ("Ellendale", "coreweave-applied-digital-ellendale"),
    ("Dalton", "coreweave-cs-dalton-175"),
    ("Stargate UAE", "stargate-uae-phase1-200"),
    ("Madison", "aws-mississippi-10b-madison"),
]


def _parse_tagged_entity(raw: str) -> tuple[str, str]:
    """Parse Epoch tagged entry like 'Anthropic #confident' -> ('Anthropic', 'confident')."""
    match = re.search(r"#(confident|likely|speculative)", raw, flags=re.IGNORECASE)
    if match:
        conf = match.group(1).lower()
        name = re.sub(r"#(confident|likely|speculative)", "", raw, flags=re.IGNORECASE).strip(" ,;-")
        return name, conf
    return raw.strip(" ,;-"), "unspecified"


def _parse_users_field(raw: Optional[str]) -> list[dict[str, str]]:
    """Parse comma-separated Epoch Users string into [{lab, confidence}]."""
    if not raw:
        return []
    out: list[dict[str, str]] = []
    for part in raw.split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        lab, conf = _parse_tagged_entity(cleaned)
        if lab:
            out.append({"lab": lab, "confidence": conf})
    return out


class EpochConnector(BaseConnector):
    """Epoch AI frontier data centers lab-to-campus connector (no MW exported)."""

    CSV_URL = "https://epoch.ai/data/data_centers/data_centers.csv"

    def __init__(self, hypergrid_data_path: Optional[Path] = None):
        super().__init__(
            source_name="Epoch AI",
            source_url=self.CSV_URL,
            method="dataset",
            cadence="weekly",
            tos_status="cc-by",
            unofficial=False,
            rate_limit_per_minute=10,
        )
        self.hypergrid_data_path = (
            hypergrid_data_path
            or Path(__file__).resolve().parent.parent.parent / "public" / "data.json"
        )

    def _load_hypergrid_rows(self) -> dict[str, dict[str, Any]]:
        """Read-only lookup of valid Hypergrid public/data.json row IDs."""
        if not self.hypergrid_data_path.exists():
            return {}
        payload = json.loads(self.hypergrid_data_path.read_text(encoding="utf-8"))
        rows = payload.get("rows") if isinstance(payload, dict) else payload
        if not isinstance(rows, list):
            return {}
        return {str(r["id"]): r for r in rows if isinstance(r, dict) and r.get("id")}

    def parse_csv(
        self,
        csv_text: str,
        hypergrid_rows: Optional[dict[str, dict[str, Any]]] = None,
    ) -> tuple[list[EpochCampusLink], int]:
        """
        Parse Epoch data_centers.csv and join matched campuses to Hypergrid row IDs.

        Explicitly strips all power/MW columns.
        """
        if hypergrid_rows is None:
            hypergrid_rows = self._load_hypergrid_rows()

        reader = csv.DictReader(io.StringIO(csv_text))
        rows = list(reader)
        links: list[EpochCampusLink] = []
        matched_ids: set[str] = set()

        for row in rows:
            name = (row.get("Name") or "").strip()
            if not name:
                continue

            matched_hg_id: Optional[str] = None
            for needle, hg_id in EPOCH_TO_HYPERGRID_ID:
                if needle.lower() in name.lower():
                    # Avoid false match on short tokens like "Madison" unless AWS/Mississippi
                    if needle == "Madison" and "amazon" not in (
                        f"{name} {row.get('Owner', '')} {row.get('Users', '')}".lower()
                    ):
                        continue
                    if needle == "Dalton" and "coreweave" not in (
                        f"{name} {row.get('Owner', '')} {row.get('Project', '')}".lower()
                    ):
                        continue
                    matched_hg_id = hg_id
                    break

            if not matched_hg_id or matched_hg_id in matched_ids:
                continue
            # Only emit links whose Hypergrid ID exists in public/data.json (when loaded)
            if hypergrid_rows and matched_hg_id not in hypergrid_rows:
                logger.warning(f"Epoch match {name} -> {matched_hg_id} not found in data.json")
                continue

            matched_ids.add(matched_hg_id)
            owner_raw = (row.get("Owner") or "").strip()
            owner, owner_conf = _parse_tagged_entity(owner_raw) if owner_raw else (None, None)
            users = _parse_users_field(row.get("Users"))
            hg_row = hypergrid_rows.get(matched_hg_id, {})

            links.append(
                EpochCampusLink(
                    epoch_campus=name,
                    owner=owner,
                    owner_confidence=owner_conf,
                    users=users,
                    hypergrid_id=matched_hg_id,
                    hypergrid_project=hg_row.get("project"),
                    country=(row.get("Country") or "").strip() or None,
                    address=(row.get("Address") or "").strip() or None,
                )
            )

        return links, len(rows)

    async def fetch(self, run_id: str) -> FetchResult:
        """Fetch Epoch data_centers.csv and produce verified Hypergrid campus links (no MW)."""
        try:
            csv_text, status_code, _ = await self._get_text(self.CSV_URL)
            links, total_rows = self.parse_csv(csv_text)

            obs = self._now_utc()
            self.metadata.last_successful_fetch = obs
            self.metadata.last_error = None
            self.metadata.records_count = len(links)
            self.metadata.note = (
                f"{total_rows} Epoch rows fetched (CC-BY); {len(links)} matched to live "
                f"Hypergrid data.json row IDs. Epoch MW excluded."
            )
            logger.info(
                f"Epoch AI: {total_rows} campuses parsed, {len(links)} linked to Hypergrid IDs (no MW)"
            )
            return FetchResult(
                quotes=[],
                metadata=self.metadata,
                extra={
                    "total_epoch_rows": total_rows,
                    "campus_links": [link.model_dump() for link in links],
                    "note": (
                        "Epoch AI lab-to-campus tags (CC-BY) linked to Hypergrid data.json row IDs. "
                        "Epoch power/MW figures are never imported or displayed here."
                    ),
                },
                http_status=status_code,
            )
        except Exception as e:
            err = f"Epoch AI fetch failed: {e}"
            logger.error(err)
            self.metadata.last_error = err
            return FetchResult(
                [], self.metadata, error=err, http_status=self.metadata.http_status
            )
