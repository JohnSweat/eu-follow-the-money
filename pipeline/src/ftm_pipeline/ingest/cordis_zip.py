"""CORDIS Horizon Europe (2021-2027) bulk CSV ZIP downloader and parser."""

from __future__ import annotations

import csv
import io
import re
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx

from ftm_pipeline.config_loader import PolicyLensesConfig
from ftm_pipeline.resolution.normalize import (
    extract_registrable_domain,
    normalize_country,
    normalize_name,
    normalize_vat,
)

CORDIS_HORIZON_ZIP_URL = "https://cordis.europa.eu/data/cordis-HORIZONprojects-csv.zip"
USER_AGENT = "eu-follow-the-money/0.1 (+https://github.com/JohnSweat/eu-follow-the-money)"


def download_cordis_zip(dest_path: Path, force: bool = False) -> Path:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if dest_path.exists() and dest_path.stat().st_size > 1_000_000 and not force:
        return dest_path
    with httpx.stream("GET", CORDIS_HORIZON_ZIP_URL, follow_redirects=True, timeout=180.0, headers={"User-Agent": USER_AGENT}) as resp:
        resp.raise_for_status()
        tmp = dest_path.with_suffix(".zip.tmp")
        with open(tmp, "wb") as out:
            for chunk in resp.iter_bytes(chunk_size=1024 * 128):
                out.write(chunk)
        tmp.replace(dest_path)
    return dest_path


def _parse_eu_float(raw: str | None) -> float:
    if not raw:
        return 0.0
    s = raw.replace(" ", "").replace(",", ".").strip()
    try:
        return float(s)
    except ValueError:
        return 0.0


_TOPIC_TOKEN_SPLIT_RE = re.compile(r"[^A-Z0-9]+")


def _topic_matches_keyword(topics_up: str, topic_tokens: set[str], kw: str) -> bool:
    """Match hyphenated/multi-part topic patterns as substrings and single-token codes on token boundaries."""
    if not kw:
        return False
    if "-" in kw or "_" in kw or " " in kw:
        return kw in topics_up
    return kw in topic_tokens


def _classify_project_lenses(
    legal_basis: str,
    topics: str,
    euroscivoc_terms: list[str],
    lenses_cfg: PolicyLensesConfig,
) -> list[str]:
    lb_up = legal_basis.upper()
    topics_up = topics.upper()
    topic_tokens = {tok for tok in _TOPIC_TOKEN_SPLIT_RE.split(topics_up) if tok}
    esv_blob = " ".join(euroscivoc_terms).lower()

    matched: list[str] = []
    # Special precision rule: HORIZON.2.4 Space calls belong to defense_security_space rather than digital_ai
    is_space_call = "SPACE" in topic_tokens

    for lens_id, lcfg in lenses_cfg.lenses.items():
        hit = False
        if any(lb_up.startswith(pref) for pref in lcfg.cordis_legal_basis_prefixes):
            if not (lens_id == "digital_ai_semiconductors" and is_space_call):
                hit = True
        if not hit and any(_topic_matches_keyword(topics_up, topic_tokens, kw) for kw in lcfg.cordis_topic_keywords):
            if not (lens_id == "digital_ai_semiconductors" and is_space_call):
                hit = True
        if not hit and esv_blob and any(kw in esv_blob for kw in lcfg.euroscivoc_keywords):
            hit = True
        if hit:
            matched.append(lens_id)
    return matched


def parse_cordis_zip(
    zip_path: Path,
    lenses_cfg: PolicyLensesConfig,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Parse CORDIS ZIP into (projects_by_id, orgs_by_pic)."""
    projects: dict[str, dict[str, Any]] = {}
    euroscivoc_by_project: dict[str, list[str]] = defaultdict(list)

    with zipfile.ZipFile(zip_path) as zf:
        names = set(zf.namelist())

        # 1. EuroSciVoc science vocabulary per project (needed to classify ERC/MSCA projects into lenses)
        if "euroSciVoc.csv" in names:
            with zf.open("euroSciVoc.csv") as f:
                reader = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig"), delimiter=";")
                for row in reader:
                    pid = (row.get("projectID") or "").strip()
                    title = (row.get("euroSciVocTitle") or "").strip()
                    path = (row.get("euroSciVocPath") or "").strip()
                    if pid and (title or path):
                        euroscivoc_by_project[pid].append(f"{title} {path}".strip())

        # 2. Projects
        with zf.open("project.csv") as f:
            reader = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig"), delimiter=";")
            for row in reader:
                pid = (row.get("id") or "").strip()
                if not pid:
                    continue
                lb = (row.get("legalBasis") or "").strip()
                topics = (row.get("topics") or "").strip()
                lenses = _classify_project_lenses(lb, topics, euroscivoc_by_project.get(pid, []), lenses_cfg)
                projects[pid] = {
                    "project_id": pid,
                    "acronym": (row.get("acronym") or "").strip(),
                    "title": (row.get("title") or "").strip(),
                    "status": (row.get("status") or "").strip(),
                    "start_date": (row.get("startDate") or "").strip(),
                    "end_date": (row.get("endDate") or "").strip(),
                    "ec_max_contribution_eur": round(_parse_eu_float(row.get("ecMaxContribution")), 2),
                    "total_cost_eur": round(_parse_eu_float(row.get("totalCost")), 2),
                    "topics": topics,
                    "legal_basis": lb,
                    "funding_scheme": (row.get("fundingScheme") or "").strip(),
                    "lenses": lenses,
                    "participants": [],  # list of (pic, role, ec_contrib)
                }

        # 3. Organizations & participations
        orgs: dict[str, dict[str, Any]] = {}
        with zf.open("organization.csv") as f:
            reader = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig"), delimiter=";")
            for row in reader:
                pic = (row.get("organisationID") or "").strip()
                pid = (row.get("projectID") or "").strip()
                if not pic or not pid:
                    continue

                ec_contrib = _parse_eu_float(row.get("ecContribution"))
                if ec_contrib == 0.0:
                    ec_contrib = _parse_eu_float(row.get("netEcContribution"))
                role = (row.get("role") or "participant").strip().lower()

                org = orgs.get(pic)
                if org is None:
                    name = (row.get("name") or "").strip()
                    org = {
                        "pic": pic,
                        "name": name,
                        "norm_name": normalize_name(name),
                        "short_name": (row.get("shortName") or "").strip(),
                        "vat": normalize_vat(row.get("vatNumber")),
                        "domain": extract_registrable_domain(row.get("organizationURL")),
                        "website": (row.get("organizationURL") or "").strip(),
                        "country": normalize_country(row.get("country")),
                        "city": (row.get("city") or "").strip(),
                        "postcode": (row.get("postCode") or "").strip(),
                        "activity_type": (row.get("activityType") or "").strip(),
                        "is_sme": (row.get("SME") or "").strip().lower() == "true",
                        "total_ec_contrib_eur": 0.0,
                        "project_ids": set(),
                        "coordinator_count": 0,
                        "lenses": set(),
                        "project_entries": [],
                    }
                    orgs[pic] = org
                else:
                    # Backfill missing VAT/domain from subsequent participations
                    if not org["vat"]:
                        org["vat"] = normalize_vat(row.get("vatNumber"))
                    if not org["domain"]:
                        dom = extract_registrable_domain(row.get("organizationURL"))
                        if dom:
                            org["domain"] = dom
                            org["website"] = (row.get("organizationURL") or "").strip()

                org["total_ec_contrib_eur"] += ec_contrib
                org["project_ids"].add(pid)
                if role == "coordinator":
                    org["coordinator_count"] += 1

                proj = projects.get(pid)
                if proj is not None:
                    proj["participants"].append((pic, role, round(ec_contrib, 2)))
                    for lid in proj["lenses"]:
                        org["lenses"].add(lid)
                    org["project_entries"].append(
                        {
                            "project_id": pid,
                            "acronym": proj["acronym"],
                            "title": proj["title"][:180],
                            "role": role,
                            "ec_contribution_eur": round(ec_contrib, 2),
                            "start_date": proj["start_date"],
                            "end_date": proj["end_date"],
                            "lenses": proj["lenses"],
                        }
                    )

        # Finalize orgs
        for org in orgs.values():
            org["total_ec_contrib_eur"] = round(org["total_ec_contrib_eur"], 2)
            org["project_count"] = len(org["project_ids"])
            org["lenses"] = sorted(org["lenses"])
            org["project_entries"].sort(key=lambda p: -p["ec_contribution_eur"])
            org["project_ids"] = sorted(org["project_ids"])

    return projects, orgs
