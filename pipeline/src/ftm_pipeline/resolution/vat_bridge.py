"""Stage 1: Consolidate FTS <-> CORDIS into a unified EU Recipient Pool (VAT bridge + Splink DuckDB)."""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import Any

import duckdb
from rapidfuzz import fuzz

from ftm_pipeline.config_loader import OverridesConfig
from ftm_pipeline.resolution.audit import MatchEvidence, is_blocked_pair
from ftm_pipeline.resolution.normalize import TokenIdfScorer, fold_ascii

logger = logging.getLogger(__name__)


def _norm_city(city: str | None) -> str:
    return fold_ascii(city or "").lower().strip()


def _run_splink_fts_cordis_candidates(
    unmatched_fts: list[dict[str, Any]],
    cordis_list: list[dict[str, Any]],
) -> dict[str, tuple[str, float, dict[str, float]]]:
    """Run Splink 5 Fellegi-Sunter linkage on DuckDB for non-VAT FTS <-> CORDIS rows using shared address/name cols."""
    if not unmatched_fts or not cordis_list:
        return {}
    try:
        import polars as pl
        import splink.comparison_library as cl
        from splink import DuckDBAPI, Linker, SettingsCreator, block_on

        fts_rows = [
            {
                "unique_id": r["fts_key"],
                "norm_name": r["norm_name"],
                "country": r["country"],
                "city": (r["city"] or "").lower().strip() or None,
                "postcode": (r["postcode"] or "").strip() or None,
                "prefix": r["norm_name"][:4],
            }
            for r in unmatched_fts
            if r["norm_name"] and r["country"]
        ]
        cordis_rows = [
            {
                "unique_id": c["pic"],
                "norm_name": c["norm_name"],
                "country": c["country"],
                "city": (c["city"] or "").lower().strip() or None,
                "postcode": (c["postcode"] or "").strip() or None,
                "prefix": c["norm_name"][:4],
            }
            for c in cordis_list
            if c["norm_name"] and c["country"]
        ]
        if not fts_rows or not cordis_rows:
            return {}

        schema = {
            "unique_id": pl.Utf8,
            "norm_name": pl.Utf8,
            "country": pl.Utf8,
            "city": pl.Utf8,
            "postcode": pl.Utf8,
            "prefix": pl.Utf8,
        }
        df_fts = pl.DataFrame(fts_rows, schema=schema)
        df_cordis = pl.DataFrame(cordis_rows, schema=schema)

        settings = SettingsCreator(
            link_type="link_only",
            probability_two_random_records_match=0.0005,
            blocking_rules_to_generate_predictions=[
                block_on("country", "prefix"),
                block_on("country", "postcode"),
            ],
            comparisons=[
                cl.JaroWinklerAtThresholds("norm_name", [0.95, 0.88]).configure(
                    m_probabilities=[0.55, 0.25, 0.15, 0.05],
                    u_probabilities=[0.0001, 0.0005, 0.002, 0.9974],
                ),
                cl.ExactMatch("city").configure(
                    m_probabilities=[0.75, 0.25],
                    u_probabilities=[0.005, 0.995],
                ),
                cl.ExactMatch("postcode").configure(
                    m_probabilities=[0.70, 0.30],
                    u_probabilities=[0.001, 0.999],
                ),
            ],
            retain_intermediate_calculation_columns=True,
        )
        db_api = DuckDBAPI(duckdb.connect(":memory:"))
        t_fts = db_api.register(df_fts.to_arrow(), table_name="a_fts")
        t_cordis = db_api.register(df_cordis.to_arrow(), table_name="b_cordis")
        linker = Linker([t_fts, t_cordis], settings, log_level="WARNING")
        # Estimate u probabilities from random sampling (fast & deterministic)
        linker.training.estimate_u_using_random_sampling(max_pairs=500_000, seed=42)
        preds = linker.inference.predict(threshold_match_probability=0.85).as_record_list()

        best: dict[str, tuple[str, float, dict[str, float]]] = {}
        for p in preds:
            if p.get("source_dataset_l") == "a_fts":
                fts_id = p["unique_id_l"]
                pic_id = p["unique_id_r"]
            else:
                fts_id = p["unique_id_r"]
                pic_id = p["unique_id_l"]
            prob = float(p["match_probability"])
            weights = {
                "name": round(float(p.get("mw_norm_name") or p.get("bf_norm_name") or 0.0), 3),
                "city": round(float(p.get("mw_city") or p.get("bf_city") or 0.0), 3),
                "postcode": round(float(p.get("mw_postcode") or p.get("bf_postcode") or 0.0), 3),
            }
            prev = best.get(fts_id)
            if prev is None or prob > prev[1]:
                best[fts_id] = (pic_id, prob, weights)
        return best
    except Exception as exc:  # pragma: no cover - graceful fallback to DuckDB/RapidFuzz
        logger.warning("Splink FTS<->CORDIS fell back to deterministic IDF matcher: %s", exc)
        return {}


def _merge_cordis_entry(primary: dict[str, Any], secondary: dict[str, Any]) -> None:
    """Merge a duplicate/shadow CORDIS PIC record into its canonical primary PIC record."""
    primary["total_ec_contrib_eur"] = round(
        primary["total_ec_contrib_eur"] + secondary["total_ec_contrib_eur"], 2
    )
    primary["coordinator_count"] += secondary["coordinator_count"]
    merged_pids = sorted(set(primary["project_ids"]) | set(secondary["project_ids"]))
    primary["project_ids"] = merged_pids
    primary["project_count"] = len(merged_pids)
    primary["lenses"] = sorted(set(primary["lenses"]) | set(secondary["lenses"]))
    existing_pids = {pe["project_id"] for pe in primary["project_entries"]}
    for pe in secondary["project_entries"]:
        if pe["project_id"] not in existing_pids:
            primary["project_entries"].append(pe)
            existing_pids.add(pe["project_id"])
    primary["project_entries"].sort(key=lambda p: -p["ec_contribution_eur"])

    alt_vats: set[str] = primary.setdefault("alt_vats", set())
    if not primary["vat"] and secondary["vat"]:
        primary["vat"] = secondary["vat"]
    elif secondary["vat"] and secondary["vat"] != primary["vat"]:
        alt_vats.add(secondary["vat"])
    alt_vats.update(secondary.get("alt_vats", ()))
    alt_vats.discard(primary["vat"])

    alt_pics: list[str] = primary.setdefault("alt_pics", [])
    for ap in [secondary["pic"], *secondary.get("alt_pics", [])]:
        if ap and ap != primary["pic"] and ap not in alt_pics:
            alt_pics.append(ap)

    if not primary["domain"] and secondary["domain"]:
        primary["domain"] = secondary["domain"]
        primary["website"] = secondary["website"]
    if not primary["short_name"] and secondary["short_name"]:
        primary["short_name"] = secondary["short_name"]
    if not primary["city"] and secondary["city"]:
        primary["city"] = secondary["city"]
    if not primary["postcode"] and secondary["postcode"]:
        primary["postcode"] = secondary["postcode"]


def _consolidate_multi_pic_cordis(
    cordis_orgs: dict[str, dict[str, Any]],
    overrides: OverridesConfig,
) -> dict[str, dict[str, Any]]:
    """Consolidate true duplicate multi-PIC CORDIS records sharing identical (norm_name, country) or identical VAT."""
    # Shallow-clone records so caller's input dict is not mutated
    consolidated: dict[str, dict[str, Any]] = {
        pic: {
            **corg,
            "project_ids": list(corg["project_ids"]),
            "lenses": list(corg["lenses"]),
            "project_entries": list(corg["project_entries"]),
            "alt_vats": set(corg.get("alt_vats", ())),
            "alt_pics": list(corg.get("alt_pics", ())),
        }
        for pic, corg in cordis_orgs.items()
    }

    def _rank_key(pic: str) -> tuple[float, int, str]:
        c = consolidated[pic]
        return (-c["total_ec_contrib_eur"], -c["project_count"], pic)

    # Pass 1: Identical (norm_name, country) multi-PICs (unless conflicting non-zero VATs in different cities or blocked)
    by_nc: dict[tuple[str, str], list[str]] = defaultdict(list)
    for pic, c in consolidated.items():
        if c["norm_name"] and c["country"]:
            by_nc[(c["norm_name"], c["country"])].append(pic)

    dropped: set[str] = set()
    for _nc, pics in by_nc.items():
        if len(pics) < 2:
            continue
        pics.sort(key=_rank_key)
        primary_pic = pics[0]
        primary = consolidated[primary_pic]
        p_city = _norm_city(primary["city"])
        for sec_pic in pics[1:]:
            sec = consolidated[sec_pic]
            if is_blocked_pair(primary["norm_name"], sec["norm_name"], overrides.not_same_entity):
                continue
            same_or_empty_vat = (not primary["vat"]) or (not sec["vat"]) or (primary["vat"] == sec["vat"])
            s_city = _norm_city(sec["city"])
            # Re-VATted legal entities (e.g. Hungarian MTA -> HUN-REN research institutes) share exact long name + country + city
            same_city_long_name = bool(p_city and s_city and p_city == s_city and len(primary["norm_name"]) >= 12)
            if same_or_empty_vat or sec["total_ec_contrib_eur"] == 0.0 or same_city_long_name:
                _merge_cordis_entry(primary, sec)
                dropped.add(sec_pic)

    for pic in dropped:
        consolidated.pop(pic, None)

    # Pass 2: Identical VAT multi-PICs where secondary is same legal entity (high name match or €0 token-subset shadow)
    by_vat: dict[str, list[str]] = defaultdict(list)
    for pic, c in consolidated.items():
        if c["vat"]:
            by_vat[c["vat"]].append(pic)

    dropped_vat: set[str] = set()
    for _vat, pics in by_vat.items():
        if len(pics) < 2:
            continue
        pics.sort(key=_rank_key)
        primary_pic = pics[0]
        primary = consolidated[primary_pic]
        p_tokens = set(primary["norm_name"].split())
        if primary["short_name"]:
            p_tokens.add(primary["short_name"].lower().strip())
        for sec_pic in pics[1:]:
            sec = consolidated[sec_pic]
            if is_blocked_pair(primary["norm_name"], sec["norm_name"], overrides.not_same_entity):
                continue
            s_norm = sec["norm_name"]
            p_norm = primary["norm_name"]
            if not s_norm or not p_norm:
                continue
            sim = fuzz.token_sort_ratio(p_norm, s_norm)
            s_tokens = set(s_norm.split())
            is_zero_subset = sec["total_ec_contrib_eur"] == 0.0 and bool(s_tokens) and s_tokens.issubset(p_tokens)
            if p_norm == s_norm or sim >= 90 or is_zero_subset:
                _merge_cordis_entry(primary, sec)
                dropped_vat.add(sec_pic)

    for pic in dropped_vat:
        consolidated.pop(pic, None)

    return consolidated


def _merge_fts_entry(primary: dict[str, Any], secondary: dict[str, Any]) -> None:
    """Merge an empty-VAT or re-VATted duplicate FTS beneficiary record into its canonical primary FTS record."""
    primary["total_eur"] = round(primary["total_eur"] + secondary["total_eur"], 2)
    primary["annual_avg_eur"] = round(primary["annual_avg_eur"] + secondary["annual_avg_eur"], 2)
    primary["horizon_eur"] = round(primary["horizon_eur"] + secondary["horizon_eur"], 2)
    primary["non_horizon_eur"] = round(primary["non_horizon_eur"] + secondary["non_horizon_eur"], 2)

    by_year: dict[str, float] = defaultdict(float, primary["by_year"])
    for yr, val in secondary["by_year"].items():
        by_year[yr] += val
    primary["by_year"] = {k: round(v, 2) for k, v in sorted(by_year.items())}

    progs: dict[str, float] = defaultdict(float)
    for p in (*primary["top_programmes"], *secondary["top_programmes"]):
        progs[p["name"]] += p["amount_eur"]
    primary["top_programmes"] = [
        {"name": k, "amount_eur": round(v, 2)}
        for k, v in sorted(progs.items(), key=lambda kv: -kv[1])[:8]
    ]

    depts: dict[str, float] = defaultdict(float)
    for d in (*primary["top_departments"], *secondary["top_departments"]):
        depts[d["name"]] += d["amount_eur"]
    primary["top_departments"] = [
        {"name": k, "amount_eur": round(v, 2)}
        for k, v in sorted(depts.items(), key=lambda kv: -kv[1])[:8]
    ]

    primary["project_ids"] = sorted(set(primary["project_ids"]) | set(secondary["project_ids"]))
    primary["lenses"] = sorted(set(primary["lenses"]) | set(secondary["lenses"]))
    alt_norms = (
        set(primary.get("alt_norm_names", [])) | set(secondary.get("alt_norm_names", []))
    ) - {primary["norm_name"]}
    primary["alt_norm_names"] = sorted(alt_norms)[:6]
    primary["row_count"] = primary.get("row_count", 0) + secondary.get("row_count", 0)

    alt_vats: set[str] = primary.setdefault("alt_vats", set())
    if secondary["vat"] and secondary["vat"] != primary["vat"]:
        alt_vats.add(secondary["vat"])
    alt_vats.update(secondary.get("alt_vats", ()))
    alt_vats.discard(primary["vat"])

    merged_keys: list[str] = primary.setdefault("merged_fts_keys", [primary["fts_key"]])
    for fk in secondary.get("merged_fts_keys", [secondary["fts_key"]]):
        if fk and fk not in merged_keys:
            merged_keys.append(fk)

    if not primary["city"] and secondary["city"]:
        primary["city"] = secondary["city"]
    if not primary["postcode"] and secondary["postcode"]:
        primary["postcode"] = secondary["postcode"]


def _consolidate_fts_records(
    fts_records: list[dict[str, Any]],
    overrides: OverridesConfig,
) -> list[dict[str, Any]]:
    """Consolidate empty-VAT and same-city re-VATted FTS rows sharing identical (norm_name, country)."""
    cloned: list[dict[str, Any]] = [
        {
            **r,
            "alt_norm_names": list(r.get("alt_norm_names", [])),
            "by_year": dict(r.get("by_year", {})),
            "top_programmes": list(r.get("top_programmes", [])),
            "top_departments": list(r.get("top_departments", [])),
            "project_ids": list(r.get("project_ids", [])),
            "lenses": list(r.get("lenses", [])),
            "alt_vats": set(r.get("alt_vats", ())),
            "merged_fts_keys": [r["fts_key"]],
        }
        for r in fts_records
    ]

    by_nc: dict[tuple[str, str], list[int]] = defaultdict(list)
    for idx, rec in enumerate(cloned):
        if rec["norm_name"] and rec["country"]:
            by_nc[(rec["norm_name"], rec["country"])].append(idx)

    dropped: set[int] = set()
    for (norm_name, _country), idxs in by_nc.items():
        if len(idxs) < 2:
            continue
        vat_idxs = [i for i in idxs if cloned[i]["vat"]]
        novat_idxs = [i for i in idxs if not cloned[i]["vat"]]
        if not vat_idxs:
            continue

        # 1. Consolidate re-VATted entities sharing identical (norm_name >= 12, country, city)
        #    (e.g. Pécsi Tudományegyetem, Universiteit Leiden, Atos Belgium, Miljødirektoratet)
        if len(vat_idxs) >= 2 and len(norm_name) >= 12:
            by_city: dict[str, list[int]] = defaultdict(list)
            for i in vat_idxs:
                nc = _norm_city(cloned[i]["city"])
                if nc:
                    by_city[nc].append(i)
            for city_idxs in by_city.values():
                if len(city_idxs) < 2:
                    continue
                city_idxs.sort(key=lambda i: (-cloned[i]["total_eur"], cloned[i]["fts_key"]))
                p_idx = city_idxs[0]
                for s_idx in city_idxs[1:]:
                    if is_blocked_pair(cloned[p_idx]["norm_name"], cloned[s_idx]["norm_name"], overrides.not_same_entity):
                        continue
                    _merge_fts_entry(cloned[p_idx], cloned[s_idx])
                    dropped.add(s_idx)

        active_vat_idxs = [i for i in vat_idxs if i not in dropped]
        if not active_vat_idxs or not novat_idxs:
            continue

        # 2. Consolidate empty-VAT FTS records (e.g. Expertise France name-only rows) into matching VAT-keyed record
        active_vat_idxs.sort(key=lambda i: (-cloned[i]["total_eur"], cloned[i]["fts_key"]))
        for nv_idx in novat_idxs:
            nv = cloned[nv_idx]
            target_idx: int | None = None
            if len(active_vat_idxs) == 1:
                target_idx = active_vat_idxs[0]
            else:
                nv_city = _norm_city(nv["city"])
                if nv_city:
                    city_matches = [i for i in active_vat_idxs if _norm_city(cloned[i]["city"]) == nv_city]
                    if city_matches:
                        target_idx = city_matches[0]
            if target_idx is None:
                continue
            if is_blocked_pair(cloned[target_idx]["norm_name"], nv["norm_name"], overrides.not_same_entity):
                continue
            _merge_fts_entry(cloned[target_idx], nv)
            dropped.add(nv_idx)

    return [rec for idx, rec in enumerate(cloned) if idx not in dropped]


def _pick_best_vat_pic(
    fts: dict[str, Any],
    pics: list[str],
    cordis_orgs: dict[str, dict[str, Any]],
) -> str:
    """Choose the best-matching PIC inside a multi-PIC shared-VAT bucket (e.g. UK VAT groups, public-sector VATs)."""
    if len(pics) == 1:
        return pics[0]
    fts_norms = [fts["norm_name"], *fts.get("alt_norm_names", [])]
    for pic in pics:
        if cordis_orgs[pic]["norm_name"] in fts_norms:
            return pic
    best_pic = pics[0]
    best_sim = -1.0
    for pic in pics:
        sim = max(fuzz.token_sort_ratio(fn, cordis_orgs[pic]["norm_name"]) for fn in fts_norms if fn)
        if sim > best_sim:
            best_sim = sim
            best_pic = pic
    return best_pic if best_sim >= 75 else pics[0]


def build_recipient_pool(
    fts_records: list[dict[str, Any]],
    cordis_orgs: dict[str, dict[str, Any]],
    cordis_projects: dict[str, dict[str, Any]],
    overrides: OverridesConfig,
    idf_scorer: TokenIdfScorer,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Bridge FTS <-> CORDIS (VAT exact first, then Splink + IDF name/country) into unified LegalEntity recipients."""
    cordis_orgs = _consolidate_multi_pic_cordis(cordis_orgs, overrides)
    fts_records = _consolidate_fts_records(fts_records, overrides)

    stats = {
        "fts_total": len(fts_records),
        "cordis_total": len(cordis_orgs),
        "matched_exact_vat": 0,
        "matched_exact_name_country": 0,
        "matched_splink_high": 0,
        "blocked_by_override": 0,
    }

    # Index CORDIS orgs by all VATs (primary + merged alt_vats) and (norm_name, country)
    cordis_by_vat: dict[str, list[str]] = defaultdict(list)
    cordis_by_name_country: dict[tuple[str, str], list[str]] = defaultdict(list)
    for pic, corg in cordis_orgs.items():
        vats = [v for v in [corg["vat"], *sorted(corg.get("alt_vats", ()))] if v]
        for v in vats:
            if pic not in cordis_by_vat[v]:
                cordis_by_vat[v].append(pic)
        if corg["norm_name"] and corg["country"]:
            cordis_by_name_country[(corg["norm_name"], corg["country"])].append(pic)

    # Sort multi-PIC VAT and (norm_name, country) buckets by highest CORDIS contribution so canonical PIC is primary
    for pics in cordis_by_vat.values():
        pics.sort(key=lambda p: (-cordis_orgs[p]["total_ec_contrib_eur"], -cordis_orgs[p]["project_count"], p))
    for pics in cordis_by_name_country.values():
        pics.sort(key=lambda p: (-cordis_orgs[p]["total_ec_contrib_eur"], -cordis_orgs[p]["project_count"], p))

    fts_to_pic: dict[str, tuple[str, MatchEvidence]] = {}
    unmatched_fts: list[dict[str, Any]] = []

    for fts in fts_records:
        # 1a. Exact VAT bridge (gold standard: 8,600+ unique VATs, including consolidated alt_vats!)
        matched_vat = next(
            (v for v in [fts["vat"], *sorted(fts.get("alt_vats", ()))] if v and v in cordis_by_vat),
            None,
        )
        if matched_vat:
            pic = _pick_best_vat_pic(fts, cordis_by_vat[matched_vat], cordis_orgs)
            corg = cordis_orgs[pic]
            reason = is_blocked_pair(fts["norm_name"], corg["norm_name"], overrides.not_same_entity)
            if reason is None:
                fts_to_pic[fts["fts_key"]] = (
                    pic,
                    MatchEvidence(
                        source_pair="fts_cordis",
                        tier="exact",
                        rule="exact_vat",
                        probability=1.0,
                        bayes_weights={"vat_exact": 100.0},
                        matched_fields=["vatNumber"],
                        left_id=fts["fts_key"],
                        right_id=pic,
                        left_name=fts["name"],
                        right_name=corg["name"],
                    ),
                )
                stats["matched_exact_vat"] += 1
                continue
            stats["blocked_by_override"] += 1

        # 1b. Exact canonical name + country (including bilingual alt names)
        exact_pic = None
        for nm in [fts["norm_name"], *fts["alt_norm_names"]]:
            cands = cordis_by_name_country.get((nm, fts["country"]), [])
            if cands:
                exact_pic = cands[0]
                break
        if exact_pic:
            corg = cordis_orgs[exact_pic]
            reason = is_blocked_pair(fts["norm_name"], corg["norm_name"], overrides.not_same_entity)
            if reason is None:
                fts_to_pic[fts["fts_key"]] = (
                    exact_pic,
                    MatchEvidence(
                        source_pair="fts_cordis",
                        tier="exact",
                        rule="exact_name_country",
                        probability=0.98,
                        bayes_weights={"name_exact": 25.0, "country_exact": 4.0},
                        matched_fields=["norm_name", "country"],
                        left_id=fts["fts_key"],
                        right_id=exact_pic,
                        left_name=fts["name"],
                        right_name=corg["name"],
                    ),
                )
                stats["matched_exact_name_country"] += 1
                continue
            stats["blocked_by_override"] += 1

        unmatched_fts.append(fts)

    # 1c. Splink probabilistic linkage for high-value unmatched FTS records (>= €100k)
    significant_unmatched = [f for f in unmatched_fts if f["total_eur"] >= 100_000]
    splink_hits = _run_splink_fts_cordis_candidates(significant_unmatched, list(cordis_orgs.values()))

    for fts in significant_unmatched:
        hit = splink_hits.get(fts["fts_key"])
        if not hit:
            continue
        pic, prob, weights = hit
        corg = cordis_orgs[pic]
        if is_blocked_pair(fts["norm_name"], corg["norm_name"], overrides.not_same_entity):
            stats["blocked_by_override"] += 1
            continue
        # Guard against Brussels stopword false positives via IDF weighted Jaccard + RapidFuzz
        idf_sim = idf_scorer.weighted_jaccard(fts["norm_name"], corg["norm_name"])
        rf_sim = fuzz.token_sort_ratio(fts["norm_name"], corg["norm_name"]) / 100.0
        if idf_sim >= 0.72 and rf_sim >= 0.88 and prob >= 0.92:
            fts_to_pic[fts["fts_key"]] = (
                pic,
                MatchEvidence(
                    source_pair="fts_cordis",
                    tier="high",
                    rule="splink_fts_cordis_high",
                    probability=min(prob, 0.96),
                    bayes_weights={**weights, "idf_jaccard": round(idf_sim, 3)},
                    matched_fields=["norm_name", "country", "city/postcode"],
                    left_id=fts["fts_key"],
                    right_id=pic,
                    left_name=fts["name"],
                    right_name=corg["name"],
                ),
            )
            stats["matched_splink_high"] += 1

    # Assemble unified EU Recipient Pool (one entry per CORDIS PIC + unmatched FTS beneficiaries)
    fts_by_pic: dict[str, list[tuple[dict[str, Any], MatchEvidence]]] = defaultdict(list)
    matched_fts_keys: set[str] = set()
    for fts in fts_records:
        m = fts_to_pic.get(fts["fts_key"])
        if m:
            pic, ev = m
            fts_by_pic[pic].append((fts, ev))
            matched_fts_keys.add(fts["fts_key"])

    pool: list[dict[str, Any]] = []

    # CORDIS-anchored entities (with merged FTS totals where bridged)
    for pic, corg in cordis_orgs.items():
        linked_fts = fts_by_pic.get(pic, [])
        fts_total = sum(f["total_eur"] for f, _ in linked_fts)
        fts_annual = sum(f["annual_avg_eur"] for f, _ in linked_fts)
        fts_horizon = sum(f["horizon_eur"] for f, _ in linked_fts)
        fts_non_horizon = sum(f["non_horizon_eur"] for f, _ in linked_fts)
        fts_by_year: dict[str, float] = defaultdict(float)
        fts_progs: dict[str, float] = defaultdict(float)
        fts_depts: dict[str, float] = defaultdict(float)
        lenses = set(corg["lenses"])
        evidences = [ev for _, ev in linked_fts]

        for f, _ in linked_fts:
            for yr, val in f["by_year"].items():
                fts_by_year[yr] += val
            for p in f["top_programmes"]:
                fts_progs[p["name"]] += p["amount_eur"]
            for d in f["top_departments"]:
                fts_depts[d["name"]] += d["amount_eur"]
            lenses.update(f["lenses"])
            # Also map FTS project IDs via CORDIS project lenses!
            for pid in f["project_ids"]:
                if pid in cordis_projects:
                    lenses.update(cordis_projects[pid]["lenses"])

        pool.append(
            {
                "pool_id": f"pic:{pic}",
                "name": corg["name"],
                "norm_name": corg["norm_name"],
                "alt_norm_names": [],
                "short_name": corg["short_name"],
                "vat": corg["vat"],
                "pic": pic,
                "alt_pics": list(corg.get("alt_pics", [])),
                "fts_keys": [fk for f, _ in linked_fts for fk in f.get("merged_fts_keys", [f["fts_key"]])],
                "domain": corg["domain"],
                "website": corg["website"],
                "country": corg["country"],
                "city": corg["city"],
                "postcode": corg["postcode"],
                "activity_type": corg["activity_type"],
                "is_sme": corg["is_sme"],
                "has_cordis": True,
                "has_fts": len(linked_fts) > 0,
                "cordis_total_eur": corg["total_ec_contrib_eur"],
                "cordis_project_count": corg["project_count"],
                "cordis_coordinator_count": corg["coordinator_count"],
                "cordis_projects": corg["project_entries"],
                "cordis_project_ids": corg["project_ids"],
                "fts_total_eur": round(fts_total, 2),
                "fts_annual_avg_eur": round(fts_annual, 2),
                "fts_horizon_eur": round(fts_horizon, 2),
                "fts_non_horizon_eur": round(fts_non_horizon, 2),
                "fts_by_year": {k: round(v, 2) for k, v in sorted(fts_by_year.items())},
                "fts_top_programmes": [
                    {"name": k, "amount_eur": round(v, 2)}
                    for k, v in sorted(fts_progs.items(), key=lambda kv: -kv[1])[:8]
                ],
                "fts_top_departments": [
                    {"name": k, "amount_eur": round(v, 2)}
                    for k, v in sorted(fts_depts.items(), key=lambda kv: -kv[1])[:8]
                ],
                "lenses": sorted(lenses),
                "evidences": evidences,
            }
        )

    # FTS-only beneficiaries (keep those with >= €50k total or in any of the 5 lenses)
    for fts in fts_records:
        if fts["fts_key"] in matched_fts_keys:
            continue
        lenses = set(fts["lenses"])
        for pid in fts["project_ids"]:
            if pid in cordis_projects:
                lenses.update(cordis_projects[pid]["lenses"])
        if fts["total_eur"] < 50_000 and not lenses:
            continue
        pool.append(
            {
                "pool_id": f"fts:{fts['fts_key']}",
                "name": fts["name"],
                "norm_name": fts["norm_name"],
                "alt_norm_names": fts["alt_norm_names"],
                "short_name": "",
                "vat": fts["vat"],
                "pic": "",
                "alt_pics": [],
                "fts_keys": list(fts.get("merged_fts_keys", [fts["fts_key"]])),
                "domain": "",
                "website": "",
                "country": fts["country"],
                "city": fts["city"],
                "postcode": fts["postcode"],
                "activity_type": "NGO" if fts["is_ngo"] else fts["beneficiary_type"],
                "is_sme": False,
                "has_cordis": False,
                "has_fts": True,
                "cordis_total_eur": 0.0,
                "cordis_project_count": 0,
                "cordis_coordinator_count": 0,
                "cordis_projects": [],
                "cordis_project_ids": [],
                "fts_total_eur": fts["total_eur"],
                "fts_annual_avg_eur": fts["annual_avg_eur"],
                "fts_horizon_eur": fts["horizon_eur"],
                "fts_non_horizon_eur": fts["non_horizon_eur"],
                "fts_by_year": fts["by_year"],
                "fts_top_programmes": fts["top_programmes"],
                "fts_top_departments": fts["top_departments"],
                "lenses": sorted(lenses),
                "evidences": [],
            }
        )

    return pool, stats
