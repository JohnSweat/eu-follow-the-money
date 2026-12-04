"""EU Transparency Register daily XML downloader and streaming parser."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import httpx

from ftm_pipeline.config_loader import PolicyLensesConfig
from ftm_pipeline.resolution.normalize import (
    extract_registrable_domain,
    normalize_country,
    normalize_name,
)

TR_LATEST_XML_URL = "https://transparency-register.europa.eu/odplastorganisationxml_en"
USER_AGENT = "eu-follow-the-money/0.1 (+https://github.com/JohnSweat/eu-follow-the-money)"

# Official EU TR XML contains illegal XML 1.0 control-char numeric refs (verified in Phase 0)
BAD_XML_REF_RE = re.compile(rb"&#(?:x0*[0-8bBcCeEfF]|x1[0-9a-fA-F]|0*[0-8]|1[124-9]|2[0-9]|3[01]);")


class _CleanXmlStream:
    """Streaming wrapper that strips illegal XML 1.0 character references on the fly."""

    def __init__(self, raw_file: Any) -> None:
        self._f = raw_file
        self._buf = b""

    def read(self, size: int = 256 * 1024) -> bytes:
        chunk = self._f.read(size)
        if not chunk:
            out = BAD_XML_REF_RE.sub(b"", self._buf)
            self._buf = b""
            return out
        data = self._buf + chunk
        amp = data.rfind(b"&")
        if amp != -1 and len(data) - amp <= 10 and b";" not in data[amp:]:
            self._buf = data[amp:]
            data = data[:amp]
        else:
            self._buf = b""
        return BAD_XML_REF_RE.sub(b"", data)


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _child_elem(parent: ET.Element, *names: str) -> ET.Element | None:
    cur: ET.Element | None = parent
    for n in names:
        if cur is None:
            return None
        found = None
        for c in cur:
            if _strip_ns(c.tag) == n:
                found = c
                break
        cur = found
    return cur


def _child_text(parent: ET.Element, *names: str) -> str:
    el = _child_elem(parent, *names)
    return (el.text or "").strip() if el is not None else ""


def _parse_float(raw: str) -> float | None:
    if not raw:
        return None
    cleaned = raw.replace(" ", "").replace(",", ".").strip()
    try:
        return float(cleaned)
    except ValueError:
        return None


def _parse_cost_range(el: ET.Element | None) -> tuple[float | None, float | None, float | None]:
    """Parse TR <costs>/<revenue> range or absoluteCost into (min, max, mid)."""
    if el is None:
        return None, None, None
    abs_val = _parse_float(_child_text(el, "absoluteCost"))
    if abs_val is not None:
        return abs_val, abs_val, abs_val
    rng = _child_elem(el, "range")
    if rng is not None:
        mn = _parse_float(_child_text(rng, "min"))
        mx = _parse_float(_child_text(rng, "max"))
        if mn is not None and mx is not None:
            return mn, mx, round((mn + mx) / 2.0, 2)
        if mx is not None:
            return 0.0, mx, round(mx / 2.0, 2)
        if mn is not None:
            return mn, mn, mn
    direct = _parse_float((el.text or "").strip())
    if direct is not None:
        return direct, direct, direct
    return None, None, None


def map_tr_category_to_sector(cat: str) -> tuple[str, str]:
    """Return (sector_key, tr_section_code) from official TR registrationCategory."""
    c = cat.lower()
    if "companies" in c:
        return "corporate", "II"
    if "trade and business" in c or "trade unions" in c:
        return "association", "II"
    if "non-governmental" in c or "churches" in c:
        return "ngo", "III"
    if "think tanks" in c or "academic" in c:
        return "research", "IV"
    if "consultancies" in c or "law firms" in c or "self-employed" in c:
        return "consultancy", "I"
    return "public_other", "VI"


def download_tr_xml(dest_path: Path, force: bool = False) -> Path:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if dest_path.exists() and dest_path.stat().st_size > 1_000_000 and not force:
        return dest_path
    with httpx.stream("GET", TR_LATEST_XML_URL, follow_redirects=True, timeout=180.0, headers={"User-Agent": USER_AGENT}) as resp:
        resp.raise_for_status()
        tmp = dest_path.with_suffix(".xml.tmp")
        with open(tmp, "wb") as out:
            for chunk in resp.iter_bytes(chunk_size=1024 * 128):
                out.write(chunk)
        tmp.replace(dest_path)
    return dest_path


def parse_tr_xml(xml_path: Path, lenses_cfg: PolicyLensesConfig) -> list[dict[str, Any]]:
    """Stream-parse EU Transparency Register XML into normalized organization records."""
    records: list[dict[str, Any]] = []
    with open(xml_path, "rb") as raw_f:
        context = ET.iterparse(_CleanXmlStream(raw_f), events=("end",))
        for _event, elem in context:
            if _strip_ns(elem.tag) != "interestRepresentative":
                continue

            tr_id = _child_text(elem, "identificationCode")
            name = _child_text(elem, "name", "originalName") or _child_text(elem, "name")
            if not tr_id or not name:
                elem.clear()
                continue

            acronym = _child_text(elem, "acronym")
            website = _child_text(elem, "webSiteURL")
            category = _child_text(elem, "registrationCategory")
            sector, tr_section = map_tr_category_to_sector(category)
            hq_country = normalize_country(_child_text(elem, "headOffice", "country"))
            hq_city = _child_text(elem, "headOffice", "city")
            eu_office_city = _child_text(elem, "EUOffice", "city")
            last_update = _child_text(elem, "lastUpdateDate")[:10]

            # Lobbyists FTE & EP accredited passes
            fte = _parse_float(_child_text(elem, "members", "membersFTE")) or 0.0
            ep_passes = int(_parse_float(_child_text(elem, "EPAccreditedNumber")) or 0)

            # Interests & Policy Lens mapping
            interests: list[str] = []
            interests_el = _child_elem(elem, "interests")
            if interests_el is not None:
                for item in interests_el:
                    t = (item.text or "").strip() or _child_text(item, "name")
                    if t:
                        interests.append(t)
            interests_lower = {i.lower() for i in interests}
            is_broad_umbrella = len(interests) >= lenses_cfg.umbrella_interest_threshold

            matched_lenses: list[str] = []
            for lens_id, lcfg in lenses_cfg.lenses.items():
                if any(ti in interests_lower for ti in lcfg.tr_interests):
                    matched_lenses.append(lens_id)

            # Financial data (closedYear) — category aware!
            closed_el = _child_elem(elem, "financialData", "closedYear")
            fin_start = _child_text(closed_el, "startDate")[:10] if closed_el is not None else ""
            fin_end = _child_text(closed_el, "endDate")[:10] if closed_el is not None else ""

            lobby_min: float | None = None
            lobby_max: float | None = None
            lobby_mid: float | None = None
            fin_kind = "lobby_cost"

            if closed_el is not None:
                costs_el = _child_elem(closed_el, "costs")
                rev_el = _child_elem(closed_el, "totalAnnualRevenue")
                budget_el = _child_elem(closed_el, "totalBudget")
                if costs_el is not None:
                    lobby_min, lobby_max, lobby_mid = _parse_cost_range(costs_el)
                    fin_kind = "lobby_cost"
                elif rev_el is not None:
                    lobby_min, lobby_max, lobby_mid = _parse_cost_range(rev_el)
                    fin_kind = "consultancy_revenue"
                elif budget_el is not None:
                    # NGO/Research <totalBudget> is overall institutional operating budget
                    # (e.g. Fraunhofer €3.56B, CNRS €4.22B, GIZ €3.7B), NOT EU lobbying spend.
                    # Keep lobby_min/max/mid_eur as None (0.0 in exported JSON) and flag fin_kind.
                    fin_kind = "ngo_total_budget"

            # Self-declared EU grants (for Cross-Check against FTS/CORDIS!)
            eu_grants_eur = 0.0
            if closed_el is not None:
                grants_el = _child_elem(closed_el, "grants")
                if grants_el is not None:
                    for sub in grants_el.iter():
                        if _strip_ns(sub.tag) in {"amount", "euGrants", "grantAmount"}:
                            val = _parse_float((sub.text or "").strip())
                            if val is not None and val > 0:
                                eu_grants_eur += val
                # Also check totalEuGrants if present
                direct_grant = _parse_float(_child_text(closed_el, "totalEuGrants"))
                if direct_grant and direct_grant > eu_grants_eur:
                    eu_grants_eur = direct_grant

            # Category I Clients (stored cleanly in dossier; strict matching later for REPRESENTS edges)
            clients: list[dict[str, Any]] = []
            seen_clients: set[str] = set()
            if closed_el is not None:
                for sub in closed_el.iter():
                    if _strip_ns(sub.tag) == "client":
                        cname = _child_text(sub, "name") or (sub.text or "").strip()
                        if not cname or cname.lower() in seen_clients:
                            continue
                        seen_clients.add(cname.lower())
                        c_min, c_max, c_mid = _parse_cost_range(_child_elem(sub, "revenue"))
                        proposal = _child_text(sub, "proposal")[:240]
                        clients.append(
                            {
                                "name": cname,
                                "norm_name": normalize_name(cname),
                                "revenue_min_eur": c_min,
                                "revenue_max_eur": c_max,
                                "revenue_mid_eur": c_mid,
                                "proposal": proposal,
                            }
                        )

            records.append(
                {
                    "tr_id": tr_id,
                    "name": name,
                    "norm_name": normalize_name(name),
                    "acronym": acronym,
                    "website": website,
                    "domain": extract_registrable_domain(website),
                    "category": category,
                    "sector": sector,
                    "tr_section": tr_section,
                    "hq_country": hq_country,
                    "hq_city": hq_city,
                    "eu_office_city": eu_office_city,
                    "last_update": last_update,
                    "fte": round(fte, 2),
                    "ep_passes": ep_passes,
                    "interests": interests,
                    "lenses": matched_lenses,
                    "is_broad_umbrella": is_broad_umbrella,
                    "fin_period": f"{fin_start}..{fin_end}" if fin_start or fin_end else "",
                    "fin_kind": fin_kind,
                    "lobby_min_eur": lobby_min,
                    "lobby_max_eur": lobby_max,
                    "lobby_mid_eur": lobby_mid,
                    "tr_eu_grants_eur": round(eu_grants_eur, 2),
                    "clients": clients,
                }
            )
            elem.clear()

    return records
