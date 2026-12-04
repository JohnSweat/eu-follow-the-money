"""ROR v2 Zenodo bulk dump downloader and local offline index (zero API rate limits)."""

from __future__ import annotations

import csv
import io
import re
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx

from ftm_pipeline.resolution.normalize import (
    extract_registrable_domain,
    normalize_country,
    normalize_name,
)

ROR_ZENODO_QUERY = "https://zenodo.org/api/records?communities=ror-data&sort=mostrecent&size=1"
USER_AGENT = "eu-follow-the-money/0.1 (+https://github.com/JohnSweat/eu-follow-the-money)"

LANG_PREFIX_RE = re.compile(r"^(?:[a-z]{2,3}|no_lang_code):\s*", re.IGNORECASE)
TRAILING_PAREN_RE = re.compile(r"^(.*?)\s*\(([^()]+)\)\s*$")


def download_ror_dump(dest_path: Path, force: bool = False) -> Path:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if dest_path.exists() and dest_path.stat().st_size > 1_000_000 and not force:
        return dest_path
    resp = httpx.get(ROR_ZENODO_QUERY, timeout=30.0, headers={"User-Agent": USER_AGENT})
    resp.raise_for_status()
    hits = resp.json().get("hits", {}).get("hits", [])
    if not hits:
        raise RuntimeError("No ROR data record found on Zenodo")
    zip_file = next((f for f in hits[0].get("files", []) if f.get("key", "").endswith(".zip")), None)
    if not zip_file:
        raise RuntimeError("No ZIP asset found in latest ROR Zenodo record")
    dl_url = zip_file["links"]["self"]
    with httpx.stream("GET", dl_url, follow_redirects=True, timeout=180.0, headers={"User-Agent": USER_AGENT}) as dl:
        dl.raise_for_status()
        tmp = dest_path.with_suffix(".zip.tmp")
        with open(tmp, "wb") as out:
            for chunk in dl.iter_bytes(chunk_size=1024 * 128):
                out.write(chunk)
        tmp.replace(dest_path)
    return dest_path


def _split_ror_list(raw: str) -> list[str]:
    if not raw:
        return []
    out: list[str] = []
    for part in raw.split(";"):
        cleaned = LANG_PREFIX_RE.sub("", part.strip()).strip()
        if cleaned:
            out.append(cleaned)
    return out


def _parse_relationships(raw: str) -> tuple[list[str], list[str]]:
    """Extract (parent_ids, child_ids) from ROR CSV relationships column."""
    parents: list[str] = []
    children: list[str] = []
    if not raw:
        return parents, children
    for segment in raw.split(";"):
        seg = segment.strip()
        if ":" not in seg:
            continue
        rel_type, ids_str = seg.split(":", 1)
        rel_type = rel_type.strip().lower()
        ids = [i.strip() for i in ids_str.split(",") if i.strip().startswith("https://ror.org/")]
        if rel_type == "parent":
            parents.extend(ids)
        elif rel_type == "child":
            children.extend(ids)
    return parents, children


class RorIndex:
    """Fast in-memory lookup index built from the local ROR v2 CSV bulk dump."""

    def __init__(self) -> None:
        self.by_id: dict[str, dict[str, Any]] = {}
        self.by_name_country: dict[tuple[str, str], list[str]] = defaultdict(list)
        self.by_domain_country: dict[tuple[str, str], list[str]] = defaultdict(list)
        self.by_domain: dict[str, list[str]] = defaultdict(list)

    def lookup(self, norm_name: str, country: str, domain: str = "") -> str | None:
        # 1. Exact (norm_name, country) first so universities/institutes don't collide with child labs sharing a domain
        if norm_name and country:
            cands = self.by_name_country.get((norm_name, country), [])
            if len(cands) == 1:
                return cands[0]
            if len(cands) > 1 and domain:
                dom_hits = [cid for cid in cands if domain in self.by_id[cid]["domains"]]
                if len(dom_hits) == 1:
                    return dom_hits[0]
        # 2. (domain, country): exact name match among candidates, or single non-company ROR entry.
        # Never blindly assign a corporate parent's ROR ID to a differently named subsidiary sharing its domain
        # (e.g. Robert Bosch Car Multimedia GmbH vs Robert Bosch GmbH, Thales Six GTS France SAS vs Thales)!
        if domain and country:
            cands = self.by_domain_country.get((domain, country), [])
            if norm_name:
                for cid in cands:
                    if norm_name in self.by_id[cid]["all_norm_names"]:
                        return cid
            if len(cands) == 1:
                entry = self.by_id[cands[0]]
                if "company" not in (entry.get("types") or "").lower():
                    return cands[0]
        # 3. Domain + exact name fallback when country is missing or differs
        if domain and norm_name:
            cands = self.by_domain.get(domain, [])
            for cid in cands:
                if norm_name in self.by_id[cid]["all_norm_names"]:
                    return cid
        return None


def load_ror_index(zip_path: Path) -> RorIndex:
    idx = RorIndex()
    with zipfile.ZipFile(zip_path) as zf:
        csv_name = next((n for n in zf.namelist() if n.endswith(".csv")), None)
        if not csv_name:
            raise RuntimeError(f"No CSV file inside ROR dump {zip_path}")
        with zf.open(csv_name) as f:
            reader = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig"))
            for row in reader:
                if (row.get("status") or "").strip().lower() != "active":
                    continue
                ror_id = (row.get("id") or "").strip()
                if not ror_id:
                    continue
                country = normalize_country(row.get("locations.geonames_details.country_code"))
                display = (row.get("names.types.ror_display") or "").strip()

                names: list[str] = [display] if display else []
                names.extend(_split_ror_list(row.get("names.types.label") or ""))
                names.extend(_split_ror_list(row.get("names.types.alias") or ""))
                norm_names = {normalize_name(n) for n in names if normalize_name(n)}
                # ROR corporate display names append "(Country)" (e.g. "Robert Bosch (Germany)", "Thales (France)").
                # Also index the country-stripped canonical name when the parenthetical matches the entry's country.
                if display and country:
                    m = TRAILING_PAREN_RE.match(display)
                    if m and normalize_country(m.group(2)) == country:
                        base_norm = normalize_name(m.group(1))
                        if base_norm:
                            norm_names.add(base_norm)

                domains: set[str] = set()
                for d in (row.get("domains") or "").split(";"):
                    dom = extract_registrable_domain(d)
                    if dom:
                        domains.add(dom)
                for w in (row.get("links.type.website") or "").split(";"):
                    dom = extract_registrable_domain(w)
                    if dom:
                        domains.add(dom)

                parents, children = _parse_relationships(row.get("relationships") or "")
                wikidata = (row.get("external_ids.type.wikidata.preferred") or row.get("external_ids.type.wikidata.all") or "").split(";")[0].strip()

                idx.by_id[ror_id] = {
                    "ror_id": ror_id,
                    "display_name": display,
                    "country": country,
                    "all_norm_names": norm_names,
                    "domains": sorted(domains),
                    "parents": parents,
                    "children": children,
                    "wikidata": wikidata,
                    "types": (row.get("types") or "").strip(),
                }
                for nn in norm_names:
                    if country:
                        idx.by_name_country[(nn, country)].append(ror_id)
                for dom in domains:
                    idx.by_domain[dom].append(ror_id)
                    if country:
                        idx.by_domain_country[(dom, country)].append(ror_id)
    return idx
