"""Stage 2: Link Transparency Register <-> Recipient Pool + ROR Bulk Dump with IDF-weighted Fellegi-Sunter scoring."""

from __future__ import annotations

import csv
import math
from collections import defaultdict
from pathlib import Path
from typing import Any

from rapidfuzz import fuzz

from ftm_pipeline.config_loader import OverridesConfig
from ftm_pipeline.ingest.ror_dump import RorIndex
from ftm_pipeline.resolution.audit import MatchEvidence, is_blocked_pair
from ftm_pipeline.resolution.normalize import TokenIdfScorer

HIGH_THRESHOLD = 0.92
REVIEW_THRESHOLD = 0.75


def _score_tr_pool_pair(
    tr: dict[str, Any],
    rec: dict[str, Any],
    idf_scorer: TokenIdfScorer,
    tr_ror: str | None,
    rec_ror: str | None,
) -> tuple[float, str, dict[str, float], list[str]]:
    """Compute Fellegi-Sunter log-odds probability & Bayes weights for a (TR, Recipient) LegalEntity pair."""
    # Check exact ROR agreement first
    if tr_ror and rec_ror and tr_ror == rec_ror:
        return (
            1.0,
            "exact_ror",
            {"ror_exact": 80.0},
            ["ror_id"],
        )

    tr_norm = tr["norm_name"]
    rec_norms = [rec["norm_name"], *rec.get("alt_norm_names", [])]
    best_idf = 0.0
    best_rf = 0.0
    exact_name_hit = False
    for rn in rec_norms:
        if not rn:
            continue
        if tr_norm == rn:
            exact_name_hit = True
            best_idf = 1.0
            best_rf = 1.0
            break
        idf_s = idf_scorer.weighted_jaccard(tr_norm, rn)
        rf_s = fuzz.token_sort_ratio(tr_norm, rn) / 100.0
        if (idf_s * 0.6 + rf_s * 0.4) > (best_idf * 0.6 + best_rf * 0.4):
            best_idf = idf_s
            best_rf = rf_s

    same_country = bool(tr["hq_country"] and rec["country"] and tr["hq_country"] == rec["country"])
    same_domain = bool(tr["domain"] and rec["domain"] and tr["domain"] == rec["domain"])
    same_city = bool(
        tr["hq_city"]
        and rec["city"]
        and tr["hq_city"].lower().strip() == rec["city"].lower().strip()
    )
    acronym_hit = bool(
        tr["acronym"]
        and rec["short_name"]
        and len(tr["acronym"]) >= 3
        and tr["acronym"].lower().strip() == rec["short_name"].lower().strip()
    )

    # Blueprint v3 Rule 2/4: Domain ONLY merges LegalEntity when country AND name/acronym agree!
    # Cross-country same-domain (e.g. Airbus NL <-> Airbus Operations DE) MUST stay separate LegalEntities
    # and get an explicit AFFILIATED_GROUP edge in Stage 3!
    if same_domain and same_country and (best_rf >= 0.80 or best_idf >= 0.72 or acronym_hit):
        return (
            0.99,
            "exact_domain_entity",
            {"domain_exact": 28.0, "country_exact": 4.0, "idf_name": round(best_idf * 10.0, 2)},
            ["domain", "country", "norm_name"],
        )

    if exact_name_hit and same_country:
        return (
            0.99,
            "exact_name_country",
            {"name_exact": 32.0, "country_exact": 4.0},
            ["norm_name", "country"],
        )

    # Strict guard against Brussels stopword false positives: require meaningful IDF overlap!
    if best_idf < 0.55 and not (same_domain and same_country and best_rf >= 0.75):
        return 0.0, "no_match", {}, []

    # Fellegi-Sunter calibrated log-odds model (prior p0 = 0.015 -> log-odds ≈ -4.18)
    log_odds = -4.18
    weights: dict[str, float] = {}
    matched_fields: list[str] = []

    # IDF-weighted name similarity (primary discriminator)
    if best_idf >= 0.90:
        w = 4.6
    elif best_idf >= 0.80:
        w = 3.5
    elif best_idf >= 0.70:
        w = 2.4
    else:
        w = 1.1
    log_odds += w
    weights["idf_name"] = w
    matched_fields.append("idf_name")

    # RapidFuzz token-sort agreement
    if best_rf >= 0.93:
        w_rf = 2.6
    elif best_rf >= 0.86:
        w_rf = 1.6
    elif best_rf >= 0.78:
        w_rf = 0.7
    else:
        w_rf = -1.2
    log_odds += w_rf
    weights["rapidfuzz_name"] = w_rf

    # Head-Office Country (Blueprint v3: Head-Office country, NOT Brussels EU-office!)
    if same_country:
        log_odds += 1.6
        weights["hq_country"] = 1.6
        matched_fields.append("hq_country")
    elif tr["hq_country"] and rec["country"]:
        # Strong penalty for cross-country merges (keeps subsidiaries separate for AFFILIATED_GROUP!)
        log_odds -= 3.2
        weights["hq_country"] = -3.2

    # Same domain bonus (only if not already short-circuited)
    if same_domain:
        log_odds += 2.2
        weights["domain"] = 2.2
        matched_fields.append("domain")

    if same_city:
        log_odds += 0.9
        weights["city"] = 0.9
        matched_fields.append("city")

    if acronym_hit:
        log_odds += 1.4
        weights["acronym"] = 1.4
        matched_fields.append("acronym")

    # Convert log-odds to posterior probability
    prob = 1.0 / (1.0 + math.exp(-max(-20.0, min(20.0, log_odds))))
    if prob >= HIGH_THRESHOLD:
        rule = "splink_idf_high"
    elif prob >= REVIEW_THRESHOLD:
        rule = "splink_idf_review"
    else:
        rule = "no_match"
    return prob, rule, weights, matched_fields


def evaluate_pair_for_tests(
    tr: dict[str, Any],
    rec: dict[str, Any],
    idf_scorer: TokenIdfScorer,
    overrides: OverridesConfig,
    tr_ror: str | None = None,
    rec_ror: str | None = None,
) -> tuple[str, float, str, dict[str, float]]:
    """Public deterministic pair evaluator used by both production linker and Golden Evaluation pytest suite."""
    blocked = is_blocked_pair(tr["norm_name"], rec["norm_name"], overrides.not_same_entity)
    if blocked is not None:
        return "blocked", 0.0, f"blocked:{blocked}", {}
    prob, rule, weights, _fields = _score_tr_pool_pair(tr, rec, idf_scorer, tr_ror, rec_ror)
    if prob >= 0.985:
        return "exact", prob, rule, weights
    if prob >= HIGH_THRESHOLD:
        return "high", prob, rule, weights
    if prob >= REVIEW_THRESHOLD:
        return "review", prob, rule, weights
    return "no_match", prob, rule, weights


def link_tr_to_recipient_pool(
    tr_orgs: list[dict[str, Any]],
    recipient_pool: list[dict[str, Any]],
    ror_index: RorIndex,
    overrides: OverridesConfig,
    idf_scorer: TokenIdfScorer,
    review_csv_path: Path | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Link Transparency Register entities to the consolidated FTS+CORDIS pool and emit unified LegalEntity nodes."""
    # Pre-enrich both sides with offline ROR IDs
    tr_ror_map: dict[str, str] = {}
    for tr in tr_orgs:
        rid = ror_index.lookup(tr["norm_name"], tr["hq_country"], tr["domain"])
        if rid:
            tr_ror_map[tr["tr_id"]] = rid

    pool_by_id: dict[str, dict[str, Any]] = {}
    pool_ror_map: dict[str, str] = {}
    pool_by_ror: dict[str, list[str]] = defaultdict(list)
    pool_by_domain: dict[str, list[str]] = defaultdict(list)
    pool_by_norm: dict[str, list[str]] = defaultdict(list)
    pool_by_country_token: dict[tuple[str, str], list[str]] = defaultdict(list)

    for rec in recipient_pool:
        pid = rec["pool_id"]
        pool_by_id[pid] = rec
        rid = ror_index.lookup(rec["norm_name"], rec["country"], rec["domain"])
        if rid:
            pool_ror_map[pid] = rid
            pool_by_ror[rid].append(pid)
            # Backfill missing CORDIS/FTS domain from ROR! (Phase 0 fix: only 17.5% of CORDIS orgs have URLs!)
            if not rec["domain"] and ror_index.by_id[rid]["domains"]:
                rec["domain"] = ror_index.by_id[rid]["domains"][0]
        if rec["domain"]:
            pool_by_domain[rec["domain"]].append(pid)
        for nm in [rec["norm_name"], *rec.get("alt_norm_names", [])]:
            if nm:
                pool_by_norm[nm].append(pid)
                for tok in idf_scorer.distinctive_tokens(nm)[:3]:
                    if rec["country"]:
                        pool_by_country_token[(rec["country"], tok)].append(pid)

    stats = {
        "tr_total": len(tr_orgs),
        "pool_total": len(recipient_pool),
        "tr_with_ror": len(tr_ror_map),
        "pool_with_ror": len(pool_ror_map),
        "matched_exact": 0,
        "matched_high": 0,
        "matched_review": 0,
        "blocked_by_override": 0,
    }

    # Index forced manual overrides
    force_by_tr: dict[str, str] = {}
    for fm in overrides.force_matches:
        if fm.get("tr_id") and fm.get("pool_id"):
            force_by_tr[fm["tr_id"]] = fm["pool_id"]

    tr_matches: dict[str, tuple[str, MatchEvidence]] = {}
    claimed_pool_ids: set[str] = set()
    review_rows: list[dict[str, Any]] = []

    # Sort TR orgs by lobbying budget, declared EU grants, and FTE descending so highest-signal entities get first pick
    tr_sorted = sorted(
        tr_orgs,
        key=lambda t: (
            -(t.get("lobby_mid_eur") or 0.0),
            -(t.get("tr_eu_grants_eur") or 0.0),
            -(t.get("fte") or 0.0),
            t["tr_id"],
        ),
    )

    for tr in tr_sorted:
        tr_id = tr["tr_id"]
        tr_ror = tr_ror_map.get(tr_id)

        if tr_id in force_by_tr and force_by_tr[tr_id] in pool_by_id:
            target_pid = force_by_tr[tr_id]
            tr_matches[tr_id] = (
                target_pid,
                MatchEvidence(
                    source_pair="tr_pool",
                    tier="exact",
                    rule="curated_override",
                    probability=1.0,
                    bayes_weights={"override": 100.0},
                    matched_fields=["overrides.yml"],
                    left_id=tr_id,
                    right_id=target_pid,
                    left_name=tr["name"],
                    right_name=pool_by_id[target_pid]["name"],
                ),
            )
            claimed_pool_ids.add(target_pid)
            stats["matched_exact"] += 1
            continue

        # Gather candidate pool IDs via multi-key blocking
        cands: set[str] = set()
        if tr_ror:
            cands.update(pool_by_ror.get(tr_ror, []))
        if tr["domain"]:
            cands.update(pool_by_domain.get(tr["domain"], []))
        if tr["norm_name"]:
            cands.update(pool_by_norm.get(tr["norm_name"], []))
            if tr["hq_country"]:
                for tok in idf_scorer.distinctive_tokens(tr["norm_name"])[:3]:
                    cands.update(pool_by_country_token.get((tr["hq_country"], tok), []))

        if not cands:
            continue

        scored_cands: list[tuple[float, dict[str, Any], str, str, dict[str, float], list[str]]] = []

        for pid in sorted(cands):
            if pid in claimed_pool_ids:
                continue
            rec = pool_by_id[pid]
            if is_blocked_pair(tr["norm_name"], rec["norm_name"], overrides.not_same_entity):
                stats["blocked_by_override"] += 1
                continue
            prob, rule, weights, fields = _score_tr_pool_pair(
                tr, rec, idf_scorer, tr_ror, pool_ror_map.get(pid)
            )
            if prob >= REVIEW_THRESHOLD:
                scored_cands.append((prob, rec, pid, rule, weights, fields))

        if not scored_cands:
            continue

        # Candidate tie-breaking: when probabilities are within 0.02 of the top match,
        # prefer CORDIS-anchored candidates (has_cordis=True), then funded exact canonical name matches,
        # then highest (cordis_total_eur + fts_total_eur) so main org records (e.g. CNRS, THALES, Bosch)
        # are never shadowed by smaller/empty records or differently named subsidiaries.
        max_prob = max(item[0] for item in scored_cands)
        near_top = [item for item in scored_cands if item[0] >= max_prob - 0.02]
        best_prob, _best_rec, best_pid, best_rule, best_weights, best_fields = max(
            near_top,
            key=lambda item: (
                1 if item[1]["has_cordis"] else 0,
                1
                if (
                    item[1]["norm_name"] == tr["norm_name"]
                    and (float(item[1]["cordis_total_eur"]) + float(item[1]["fts_total_eur"])) > 0.0
                )
                else 0,
                float(item[1]["cordis_total_eur"]) + float(item[1]["fts_total_eur"]),
                item[0],
                item[2],
            ),
        )

        if best_prob >= 0.985:
            tier = "exact"
            stats["matched_exact"] += 1
        elif best_prob >= HIGH_THRESHOLD:
            tier = "high"
            stats["matched_high"] += 1
        else:
            tier = "review"
            stats["matched_review"] += 1
            review_rows.append(
                {
                    "tr_id": tr_id,
                    "tr_name": tr["name"],
                    "tr_country": tr["hq_country"],
                    "pool_id": best_pid,
                    "pool_name": pool_by_id[best_pid]["name"],
                    "pool_country": pool_by_id[best_pid]["country"],
                    "probability": round(best_prob, 4),
                    "rule": best_rule,
                }
            )

        tr_matches[tr_id] = (
            best_pid,
            MatchEvidence(
                source_pair="tr_pool",
                tier=tier,
                rule=best_rule,
                probability=best_prob,
                bayes_weights=best_weights,
                matched_fields=best_fields,
                left_id=tr_id,
                right_id=best_pid,
                left_name=tr["name"],
                right_name=pool_by_id[best_pid]["name"],
            ),
        )
        claimed_pool_ids.add(best_pid)

    if review_csv_path is not None:
        review_csv_path.parent.mkdir(parents=True, exist_ok=True)
        with open(review_csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(
                f,
                fieldnames=["tr_id", "tr_name", "tr_country", "pool_id", "pool_name", "pool_country", "probability", "rule"],
            )
            writer.writeheader()
            writer.writerows(review_rows)

    # Build unified LegalEntity list (TR-anchored + unmatched Recipient Pool entities)
    entities: list[dict[str, Any]] = []

    for tr in tr_orgs:
        tr_id = tr["tr_id"]
        matched = tr_matches.get(tr_id)
        rec = pool_by_id[matched[0]] if matched else None
        evidences: list[MatchEvidence] = []
        match_tier = "none"
        match_prob = 0.0
        if matched:
            evidences.append(matched[1])
            match_tier = matched[1].tier
            match_prob = matched[1].probability
        if rec:
            evidences.extend(rec["evidences"])

        ror_id = tr_ror_map.get(tr_id) or (pool_ror_map.get(rec["pool_id"]) if rec else "") or ""
        lenses = sorted(set(tr["lenses"]) | (set(rec["lenses"]) if rec else set()))

        entities.append(
            {
                "entity_id": f"tr:{tr_id}",
                "name": tr["name"],
                "norm_name": tr["norm_name"],
                "acronym": tr["acronym"] or (rec["short_name"] if rec else ""),
                "sector": tr["sector"],
                "country": tr["hq_country"] or (rec["country"] if rec else ""),
                "city": tr["hq_city"] or (rec["city"] if rec else ""),
                "domain": tr["domain"] or (rec["domain"] if rec else ""),
                "website": tr["website"] or (rec["website"] if rec else ""),
                "tr_id": tr_id,
                "pic": rec["pic"] if rec else "",
                "alt_pics": list(rec.get("alt_pics", [])) if rec else [],
                "vat": rec["vat"] if rec else "",
                "ror_id": ror_id,
                "has_tr": True,
                "has_fts": bool(rec and rec["has_fts"]),
                "has_cordis": bool(rec and rec["has_cordis"]),
                "tr_category": tr["category"],
                "tr_section": tr["tr_section"],
                "tr_fin_kind": tr["fin_kind"],
                "tr_fin_period": tr["fin_period"],
                "tr_lobby_min_eur": tr["lobby_min_eur"],
                "tr_lobby_max_eur": tr["lobby_max_eur"],
                "tr_lobby_mid_eur": tr["lobby_mid_eur"] or 0.0,
                "tr_eu_grants_eur": tr["tr_eu_grants_eur"],
                "tr_fte": tr["fte"],
                "tr_ep_passes": tr["ep_passes"],
                "tr_interests": tr["interests"],
                "is_broad_umbrella": tr["is_broad_umbrella"],
                "clients": tr["clients"],
                "fts_total_eur": rec["fts_total_eur"] if rec else 0.0,
                "fts_annual_avg_eur": rec["fts_annual_avg_eur"] if rec else 0.0,
                "fts_horizon_eur": rec["fts_horizon_eur"] if rec else 0.0,
                "fts_non_horizon_eur": rec["fts_non_horizon_eur"] if rec else 0.0,
                "fts_by_year": rec["fts_by_year"] if rec else {},
                "fts_top_programmes": rec["fts_top_programmes"] if rec else [],
                "fts_top_departments": rec["fts_top_departments"] if rec else [],
                "cordis_total_eur": rec["cordis_total_eur"] if rec else 0.0,
                "cordis_project_count": rec["cordis_project_count"] if rec else 0,
                "cordis_coordinator_count": rec["cordis_coordinator_count"] if rec else 0,
                "cordis_projects": rec["cordis_projects"] if rec else [],
                "cordis_project_ids": rec["cordis_project_ids"] if rec else [],
                "lenses": lenses,
                "match_tier": match_tier,
                "match_probability": round(match_prob, 4),
                "match_evidences": [e.to_dict() for e in evidences],
            }
        )

    # Unmatched Recipient Pool entities (CORDIS / FTS only — essential for CorporateGroup daughters like Airbus Operations GmbH!)
    for rec in recipient_pool:
        pid = rec["pool_id"]
        if pid in claimed_pool_ids:
            continue
        ror_id = pool_ror_map.get(pid, "")
        act = (rec.get("activity_type") or "").upper()
        if act in {"HES", "REC"}:
            sector = "research"
        elif act == "PRC":
            sector = "corporate"
        elif act == "NGO":
            sector = "ngo"
        else:
            sector = "public_other"

        entities.append(
            {
                "entity_id": pid,
                "name": rec["name"],
                "norm_name": rec["norm_name"],
                "acronym": rec["short_name"],
                "sector": sector,
                "country": rec["country"],
                "city": rec["city"],
                "domain": rec["domain"],
                "website": rec["website"],
                "tr_id": "",
                "pic": rec["pic"],
                "alt_pics": list(rec.get("alt_pics", [])),
                "vat": rec["vat"],
                "ror_id": ror_id,
                "has_tr": False,
                "has_fts": rec["has_fts"],
                "has_cordis": rec["has_cordis"],
                "tr_category": "",
                "tr_section": "",
                "tr_fin_kind": "",
                "tr_fin_period": "",
                "tr_lobby_min_eur": None,
                "tr_lobby_max_eur": None,
                "tr_lobby_mid_eur": 0.0,
                "tr_eu_grants_eur": 0.0,
                "tr_fte": 0.0,
                "tr_ep_passes": 0,
                "tr_interests": [],
                "is_broad_umbrella": False,
                "clients": [],
                "fts_total_eur": rec["fts_total_eur"],
                "fts_annual_avg_eur": rec["fts_annual_avg_eur"],
                "fts_horizon_eur": rec["fts_horizon_eur"],
                "fts_non_horizon_eur": rec["fts_non_horizon_eur"],
                "fts_by_year": rec["fts_by_year"],
                "fts_top_programmes": rec["fts_top_programmes"],
                "fts_top_departments": rec["fts_top_departments"],
                "cordis_total_eur": rec["cordis_total_eur"],
                "cordis_project_count": rec["cordis_project_count"],
                "cordis_coordinator_count": rec["cordis_coordinator_count"],
                "cordis_projects": rec["cordis_projects"],
                "cordis_project_ids": rec["cordis_project_ids"],
                "lenses": rec["lenses"],
                "match_tier": rec["evidences"][0].tier if rec["evidences"] else "none",
                "match_probability": rec["evidences"][0].probability if rec["evidences"] else 0.0,
                "match_evidences": [e.to_dict() for e in rec["evidences"]],
            }
        )

    return entities, stats
