"""Automated tests for normalization, XML 1.0 sanitizer, Golden Evaluation Set (Precision/Recall/F1), and graph invariants."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
import yaml

from ftm_pipeline.config_loader import load_overrides, load_policy_lenses
from ftm_pipeline.export.emit_schemas import emit_json_schemas
from ftm_pipeline.export.export_json import _overlap_score
from ftm_pipeline.graph.build_graph import (
    MAX_CO_PARTICIPATION_EDGES_PER_NODE,
    MIN_SHARED_PROJECTS,
    build_backbone_edges,
    select_core_entities,
)
from ftm_pipeline.ingest.cordis_zip import _classify_project_lenses
from ftm_pipeline.ingest.ror_dump import RorIndex
from ftm_pipeline.ingest.tr_xml import parse_tr_xml
from ftm_pipeline.resolution.group_edges import assign_corporate_groups_and_edges
from ftm_pipeline.resolution.normalize import (
    TokenIdfScorer,
    extract_registrable_domain,
    normalize_country,
    normalize_name,
    normalize_vat,
    split_bilingual_name,
)
from ftm_pipeline.resolution.splink_linker import (
    evaluate_pair_for_tests,
    link_tr_to_recipient_pool,
)
from ftm_pipeline.resolution.vat_bridge import (
    _run_splink_fts_cordis_candidates,
    build_recipient_pool,
)


TESTS_DIR = Path(__file__).parent


def test_normalization_helpers() -> None:
    assert normalize_name("Siemens AG") == "siemens"
    assert normalize_name("SIEMENS AKTIENGESELLSCHAFT") == "siemens"
    assert normalize_name("Fraunhofer-Gesellschaft zur Förderung der angewandten Forschung e.V.") == (
        "fraunhofer gesellschaft zur forderung der angewandten forschung"
    )
    assert normalize_vat(" DE-129 274 202 ") == "DE129274202"
    assert normalize_vat("-") == ""
    assert normalize_country("EL") == "GR"
    assert normalize_country("United Kingdom") == "GB"
    assert extract_registrable_domain("https://www.sub.siemens.com/en/about") == "siemens.com"
    assert extract_registrable_domain("https://www.linkedin.com/company/foo") == ""
    assert extract_registrable_domain("https://www.ox.ac.uk/research") == "ox.ac.uk"
    assert split_bilingual_name("COMMISSION EUROPEENNE*EUROPEAN COMMISSION") == [
        "COMMISSION EUROPEENNE",
        "EUROPEAN COMMISSION",
    ]


def test_tr_xml_sanitizer_handles_illegal_control_refs(tmp_path: Path) -> None:
    bad_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <ListOfInterestRepresentatives>
      <interestRepresentative>
        <identificationCode>123456789012-34</identificationCode>
        <name><originalName>Clean Energy Test &#x0; &#x1f; &#11; GmbH</originalName></name>
        <webSiteURL>https://www.cleanenergytest.de</webSiteURL>
        <registrationCategory>Companies &amp; groups</registrationCategory>
        <headOffice><country>GERMANY</country><city>Berlin</city></headOffice>
        <interests><interest>Energy</interest><interest>Climate action</interest></interests>
        <financialData>
          <closedYear>
            <startDate>2024-01-01</startDate>
            <endDate>2024-12-31</endDate>
            <costs><range><min>100000</min><max>199999</max></range></costs>
          </closedYear>
        </financialData>
      </interestRepresentative>
    </ListOfInterestRepresentatives>
    """
    xml_file = tmp_path / "dirty_tr.xml"
    xml_file.write_bytes(bad_xml)
    lenses_cfg = load_policy_lenses()
    records = parse_tr_xml(xml_file, lenses_cfg)
    assert len(records) == 1
    rec = records[0]
    assert rec["tr_id"] == "123456789012-34"
    assert rec["hq_country"] == "DE"
    assert rec["domain"] == "cleanenergytest.de"
    assert rec["lobby_mid_eur"] == 149999.5
    assert "energy_climate_mobility" in rec["lenses"]
    assert rec["is_broad_umbrella"] is False


def test_golden_evaluation_set_precision_and_recall() -> None:
    """Blueprint v3 Gate: Precision >= 0.95 on tier high+exact, Recall >= 0.85 across 64 golden cases."""
    raw = yaml.safe_load((TESTS_DIR / "golden_matches.yml").read_text(encoding="utf-8"))
    cases = raw["cases"]
    assert len(cases) >= 60

    overrides = load_overrides()

    # Build realistic IDF corpus from golden cases + Brussels noise
    corpus = []
    for c in cases:
        corpus.append(normalize_name(c["tr"]["name"]))
        corpus.append(normalize_name(c["rec"]["name"]))
    # Repeat typical Brussels umbrella words to reflect real corpus document frequencies
    corpus.extend(["european association digital energy health research institute alliance"] * 40)
    idf = TokenIdfScorer(corpus)

    tp = fp = fn = tn = 0
    failures: list[str] = []

    for c in cases:
        tr = {
            "name": c["tr"]["name"],
            "norm_name": normalize_name(c["tr"]["name"]),
            "hq_country": c["tr"]["hq_country"],
            "hq_city": c["tr"].get("hq_city", ""),
            "domain": c["tr"].get("domain", ""),
            "acronym": c["tr"].get("acronym", ""),
        }
        rec = {
            "name": c["rec"]["name"],
            "norm_name": normalize_name(c["rec"]["name"]),
            "alt_norm_names": [],
            "country": c["rec"]["country"],
            "city": c["rec"].get("city", ""),
            "domain": c["rec"].get("domain", ""),
            "short_name": c["rec"].get("short_name", ""),
        }
        tier, prob, rule, _w = evaluate_pair_for_tests(
            tr,
            rec,
            idf,
            overrides,
            tr_ror=c.get("tr_ror"),
            rec_ror=c.get("rec_ror"),
        )
        predicted_match = tier in ("exact", "high")
        if c["expected"] == "match":
            if predicted_match:
                tp += 1
            else:
                fn += 1
                failures.append(f"FN {c['id']}: got {tier} (p={prob:.3f}, rule={rule})")
        else:
            if predicted_match:
                fp += 1
                failures.append(f"FP {c['id']}: got {tier} (p={prob:.3f}, rule={rule})")
            else:
                tn += 1

    precision = tp / max(tp + fp, 1)
    recall = tp / max(tp + fn, 1)
    f1 = 2 * precision * recall / max(precision + recall, 1e-9)
    assert precision >= 0.95, f"Precision {precision:.3f} < 0.95 | failures={failures}"
    assert recall >= 0.85, f"Recall {recall:.3f} < 0.85 | failures={failures}"
    assert f1 >= 0.90, f"F1 {f1:.3f} < 0.90 | failures={failures}"


def test_group_overlap_retains_subsidiaries_in_core_graph() -> None:
    """Verify Blueprint v3 Rule 1: Samsung/Airbus parent (TR) + EU subsidiary (CORDIS) both enter core graph."""
    lenses_cfg = load_policy_lenses()
    overrides = load_overrides()
    entities = [
        {
            "entity_id": "tr:samsung_eu",
            "name": "Samsung Electronics Europe",
            "norm_name": "samsung electronics europe",
            "acronym": "",
            "sector": "corporate",
            "country": "GB",
            "city": "Chertsey",
            "domain": "samsung.com",
            "website": "https://samsung.com",
            "tr_id": "samsung_eu",
            "pic": "",
            "vat": "",
            "ror_id": "",
            "has_tr": True,
            "has_fts": False,
            "has_cordis": False,
            "tr_lobby_mid_eur": 1_500_000.0,
            "fts_total_eur": 0.0,
            "fts_annual_avg_eur": 0.0,
            "fts_non_horizon_eur": 0.0,
            "cordis_total_eur": 0.0,
            "lenses": ["digital_ai_semiconductors"],
            "is_broad_umbrella": False,
            "clients": [],
        },
        {
            "entity_id": "pic:samsung_pl",
            "name": "SAMSUNG ELECTRONICS POLSKA SP Z OO",
            "norm_name": "samsung electronics polska",
            "acronym": "SRPOL",
            "sector": "corporate",
            "country": "PL",
            "city": "Warsaw",
            "domain": "samsung.com",
            "website": "https://samsung.com",
            "tr_id": "",
            "pic": "samsung_pl",
            "vat": "PL5261044039",
            "ror_id": "",
            "has_tr": False,
            "has_fts": False,
            "has_cordis": True,
            "tr_lobby_mid_eur": 0.0,
            "fts_total_eur": 0.0,
            "fts_annual_avg_eur": 0.0,
            "fts_non_horizon_eur": 0.0,
            "cordis_total_eur": 4_200_000.0,
            "lenses": ["digital_ai_semiconductors"],
            "is_broad_umbrella": False,
            "clients": [],
        },
    ]

    groups, aff_edges, rep_edges = assign_corporate_groups_and_edges(entities, RorIndex(), overrides)
    assert any(g["group_overlap"] for g in groups.values())
    assert len(aff_edges) == 1

    core = select_core_entities(entities, groups, rep_edges, lenses_cfg, max_nodes=10)
    core_ids = {e["entity_id"] for e in core}
    assert core_ids == {"tr:samsung_eu", "pic:samsung_pl"}

    edges = build_backbone_edges(core, {}, aff_edges, rep_edges)
    assert len(edges) == 1
    assert edges[0]["edge_type"] == "AFFILIATED_GROUP"


def test_emit_schemas_produces_valid_json(tmp_path: Path) -> None:
    paths = emit_json_schemas(tmp_path)
    assert len(paths) == 5
    for p in paths:
        assert p.exists() and p.stat().st_size > 100


def test_tr_xml_total_budget_does_not_pollute_lobby_mid_eur(tmp_path: Path) -> None:
    """Fix 1: NGO/Research <totalBudget> must NOT populate lobby_min/max/mid_eur."""
    xml_data = b"""<?xml version="1.0" encoding="UTF-8"?>
    <ListOfInterestRepresentatives>
      <interestRepresentative>
        <identificationCode>111111111111-01</identificationCode>
        <name><originalName>Fraunhofer-Gesellschaft</originalName></name>
        <registrationCategory>Think tanks and research institutions</registrationCategory>
        <headOffice><country>GERMANY</country><city>Munich</city></headOffice>
        <financialData>
          <closedYear>
            <startDate>2024-01-01</startDate>
            <endDate>2024-12-31</endDate>
            <totalBudget><absoluteCost>3563000000</absoluteCost></totalBudget>
          </closedYear>
        </financialData>
      </interestRepresentative>
      <interestRepresentative>
        <identificationCode>222222222222-02</identificationCode>
        <name><originalName>Research Org With Explicit Costs</originalName></name>
        <registrationCategory>Think tanks and research institutions</registrationCategory>
        <headOffice><country>FRANCE</country><city>Paris</city></headOffice>
        <financialData>
          <closedYear>
            <costs><range><min>50000</min><max>99999</max></range></costs>
            <totalBudget><absoluteCost>100000000</absoluteCost></totalBudget>
          </closedYear>
        </financialData>
      </interestRepresentative>
      <interestRepresentative>
        <identificationCode>333333333333-03</identificationCode>
        <name><originalName>Brussels Advisory Partners</originalName></name>
        <registrationCategory>Professional consultancies</registrationCategory>
        <headOffice><country>BELGIUM</country><city>Brussels</city></headOffice>
        <financialData>
          <closedYear>
            <totalAnnualRevenue><range><min>200000</min><max>299999</max></range></totalAnnualRevenue>
          </closedYear>
        </financialData>
      </interestRepresentative>
    </ListOfInterestRepresentatives>
    """
    xml_file = tmp_path / "budget_check.xml"
    xml_file.write_bytes(xml_data)
    records = {r["tr_id"]: r for r in parse_tr_xml(xml_file, load_policy_lenses())}

    fraunhofer = records["111111111111-01"]
    assert fraunhofer["fin_kind"] == "ngo_total_budget"
    assert fraunhofer["lobby_min_eur"] is None
    assert fraunhofer["lobby_max_eur"] is None
    assert fraunhofer["lobby_mid_eur"] is None

    explicit = records["222222222222-02"]
    assert explicit["fin_kind"] == "lobby_cost"
    assert explicit["lobby_mid_eur"] == 74999.5

    consultancy = records["333333333333-03"]
    assert consultancy["fin_kind"] == "consultancy_revenue"
    assert consultancy["lobby_mid_eur"] == 249999.5


def test_splink_linker_tie_breaking_and_multi_pic_consolidation() -> None:
    """Fix 2: Prefer has_cordis=True & highest (cordis+fts) within 0.02 prob, and consolidate multi-PIC orgs."""
    overrides = load_overrides()
    idf = TokenIdfScorer(
        [
            "centre national de la recherche scientifique",
            "centre national de la recherche scientifique cnrs",
            "thales",
            "thales avs france",
            "acme biotech",
        ]
    )

    # Part A: TR -> Pool tie-breaking (within 0.02 prob: prefer has_cordis=True and highest cordis+fts)
    tr_orgs = [
        {
            "tr_id": "tr-cnrs",
            "name": "Centre National de la Recherche Scientifique",
            "norm_name": "centre national de la recherche scientifique",
            "acronym": "CNRS",
            "website": "https://www.cnrs.fr",
            "domain": "cnrs.fr",
            "category": "Think tanks and research institutions",
            "sector": "research",
            "tr_section": "IV",
            "hq_country": "FR",
            "hq_city": "Paris",
            "eu_office_city": "",
            "last_update": "2025-01-01",
            "fte": 5.0,
            "ep_passes": 2,
            "interests": [],
            "lenses": ["digital_ai_semiconductors"],
            "is_broad_umbrella": False,
            "fin_period": "2024..2024",
            "fin_kind": "ngo_total_budget",
            "lobby_min_eur": None,
            "lobby_max_eur": None,
            "lobby_mid_eur": None,
            "tr_eu_grants_eur": 200_000_000.0,
            "clients": [],
        },
        {
            "tr_id": "tr-acme",
            "name": "Acme Biotech",
            "norm_name": "acme biotech",
            "acronym": "ACME",
            "website": "https://acmebiotech.de",
            "domain": "acmebiotech.de",
            "category": "Companies & groups",
            "sector": "corporate",
            "tr_section": "II",
            "hq_country": "DE",
            "hq_city": "Munich",
            "eu_office_city": "",
            "last_update": "2025-01-01",
            "fte": 2.0,
            "ep_passes": 1,
            "interests": [],
            "lenses": ["health_pharma"],
            "is_broad_umbrella": False,
            "fin_period": "2024..2024",
            "fin_kind": "lobby_cost",
            "lobby_min_eur": 100_000.0,
            "lobby_max_eur": 199_999.0,
            "lobby_mid_eur": 149_999.5,
            "tr_eu_grants_eur": 0.0,
            "clients": [],
        },
    ]

    def _pool_rec(
        pool_id: str,
        name: str,
        norm_name: str,
        country: str,
        domain: str,
        has_cordis: bool,
        cordis_eur: float,
        fts_eur: float,
        pic: str = "",
    ) -> dict:
        return {
            "pool_id": pool_id,
            "name": name,
            "norm_name": norm_name,
            "alt_norm_names": [],
            "short_name": "",
            "vat": "",
            "pic": pic,
            "fts_keys": [],
            "domain": domain,
            "website": f"https://{domain}" if domain else "",
            "country": country,
            "city": "",
            "postcode": "",
            "activity_type": "REC" if has_cordis else "PRC",
            "is_sme": False,
            "has_cordis": has_cordis,
            "has_fts": fts_eur > 0,
            "cordis_total_eur": cordis_eur,
            "cordis_project_count": 10 if cordis_eur > 0 else 0,
            "cordis_coordinator_count": 0,
            "cordis_projects": [],
            "cordis_project_ids": [],
            "fts_total_eur": fts_eur,
            "fts_annual_avg_eur": fts_eur / 5.0,
            "fts_horizon_eur": 0.0,
            "fts_non_horizon_eur": fts_eur,
            "fts_by_year": {},
            "fts_top_programmes": [],
            "fts_top_departments": [],
            "lenses": ["digital_ai_semiconductors"],
            "evidences": [],
        }

    pool = [
        # Dummy €0 PIC with exact name match (prob=0.99)
        _pool_rec("pic:900000001", "Centre National de la Recherche Scientifique", "centre national de la recherche scientifique", "FR", "cnrs.fr", True, 0.0, 0.0, pic="900000001"),
        # Real €2.15B main CNRS PIC (prob=0.99 via exact_domain_entity)
        _pool_rec("pic:999997930", "CENTRE NATIONAL DE LA RECHERCHE SCIENTIFIQUE CNRS", "centre national de la recherche scientifique cnrs", "FR", "cnrs.fr", True, 1_114_000_000.0, 1_040_000_000.0, pic="999997930"),
        # FTS-only record with exact name (prob=0.99, has_cordis=False)
        _pool_rec("fts:name:acme biotech|DE", "ACME BIOTECH", "acme biotech", "DE", "", False, 0.0, 250_000.0),
        # CORDIS+FTS main record (prob=0.99 via domain+country, has_cordis=True)
        _pool_rec("pic:888000001", "ACME BIOTECH RESEARCH GMBH", "acme biotech research", "DE", "acmebiotech.de", True, 12_000_000.0, 5_000_000.0, pic="888000001"),
    ]

    entities, _stats = link_tr_to_recipient_pool(tr_orgs, pool, RorIndex(), overrides, idf)
    by_id = {e["entity_id"]: e for e in entities}
    assert by_id["tr:tr-cnrs"]["pic"] == "999997930"
    assert by_id["tr:tr-cnrs"]["cordis_total_eur"] == 1_114_000_000.0
    assert by_id["tr:tr-acme"]["pic"] == "888000001"
    assert by_id["tr:tr-acme"]["has_cordis"] is True

    # Part B: Multi-PIC CORDIS consolidation in vat_bridge.build_recipient_pool
    cordis_orgs = {
        "900000002": {
            "pic": "900000002",
            "name": "Universiteit Utrecht",
            "norm_name": "universiteit utrecht",
            "short_name": "UU",
            "vat": "",
            "domain": "uu.nl",
            "website": "https://uu.nl",
            "country": "NL",
            "city": "Utrecht",
            "postcode": "3584",
            "activity_type": "HES",
            "is_sme": False,
            "total_ec_contrib_eur": 0.0,
            "project_ids": ["P2"],
            "project_count": 1,
            "coordinator_count": 0,
            "lenses": ["health_pharma"],
            "project_entries": [{"project_id": "P2", "acronym": "B", "title": "B", "role": "participant", "ec_contribution_eur": 0.0, "start_date": "", "end_date": "", "lenses": ["health_pharma"]}],
        },
        "999985805": {
            "pic": "999985805",
            "name": "UNIVERSITEIT UTRECHT",
            "norm_name": "universiteit utrecht",
            "short_name": "UU",
            "vat": "NL001798650B01",
            "domain": "uu.nl",
            "website": "https://uu.nl",
            "country": "NL",
            "city": "Utrecht",
            "postcode": "3584",
            "activity_type": "HES",
            "is_sme": False,
            "total_ec_contrib_eur": 221_000_000.0,
            "project_ids": ["P1"],
            "project_count": 1,
            "coordinator_count": 1,
            "lenses": ["energy_climate_mobility"],
            "project_entries": [{"project_id": "P1", "acronym": "A", "title": "A", "role": "coordinator", "ec_contribution_eur": 221_000_000.0, "start_date": "", "end_date": "", "lenses": ["energy_climate_mobility"]}],
        },
        "876300038": {
            "pic": "876300038",
            "name": "CNRS",
            "norm_name": "cnrs",
            "short_name": "CNRS",
            "vat": "FR40180089013",
            "domain": "cnrs.fr",
            "website": "https://cnrs.fr",
            "country": "FR",
            "city": "Paris",
            "postcode": "75016",
            "activity_type": "REC",
            "is_sme": False,
            "total_ec_contrib_eur": 0.0,
            "project_ids": [],
            "project_count": 0,
            "coordinator_count": 0,
            "lenses": [],
            "project_entries": [],
        },
        "999997930": {
            "pic": "999997930",
            "name": "CENTRE NATIONAL DE LA RECHERCHE SCIENTIFIQUE CNRS",
            "norm_name": "centre national de la recherche scientifique cnrs",
            "short_name": "CNRS",
            "vat": "FR40180089013",
            "domain": "cnrs.fr",
            "website": "https://cnrs.fr",
            "country": "FR",
            "city": "Paris",
            "postcode": "75016",
            "activity_type": "REC",
            "is_sme": False,
            "total_ec_contrib_eur": 1_096_000_000.0,
            "project_ids": ["P3"],
            "project_count": 1,
            "coordinator_count": 1,
            "lenses": ["digital_ai_semiconductors"],
            "project_entries": [{"project_id": "P3", "acronym": "C", "title": "C", "role": "coordinator", "ec_contribution_eur": 1_096_000_000.0, "start_date": "", "end_date": "", "lenses": ["digital_ai_semiconductors"]}],
        },
    }
    pool_out, s1_stats = build_recipient_pool([], cordis_orgs, {}, overrides, idf)
    pool_pics = {p["pic"] for p in pool_out}
    assert pool_pics == {"999985805", "999997930"}
    assert s1_stats["cordis_total"] == 2
    uu = next(p for p in pool_out if p["pic"] == "999985805")
    assert set(uu["cordis_project_ids"]) == {"P1", "P2"}


def test_splink5_native_duckdb_fts_cordis_linkage(caplog: pytest.LogCaptureFixture) -> None:
    """Fix 3: Splink 5.0.0 runs natively on DuckDB with zero fallback warning and correct fts->pic orientation."""
    unmatched_fts = [
        {"fts_key": f"name:filler {i}|DE", "norm_name": f"filler company {i}", "country": "DE", "city": f"town{i}", "postcode": f"{10000 + i}"}
        for i in range(40)
    ] + [
        {"fts_key": "name:siemens energy|DE", "norm_name": "siemens energy", "country": "DE", "city": "Munich", "postcode": "80333"},
        {"fts_key": "name:no addr org|FR", "norm_name": "unique alpha org", "country": "FR", "city": "", "postcode": ""},
    ]
    cordis_list = [
        {"pic": f"90000{i:04d}", "norm_name": f"unrelated entity {i}", "country": "DE", "city": f"other{i}", "postcode": f"{20000 + i}"}
        for i in range(40)
    ] + [
        {"pic": "999999111", "norm_name": "siemens energy global", "country": "DE", "city": "Munich", "postcode": "80333"},
        {"pic": "999999222", "norm_name": "totally different lab", "country": "FR", "city": "", "postcode": ""},
    ]

    with caplog.at_level(logging.WARNING, logger="ftm_pipeline.resolution.vat_bridge"):
        hits = _run_splink_fts_cordis_candidates(unmatched_fts, cordis_list)

    assert not any("fell back" in rec.message for rec in caplog.records), f"Unexpected fallback warning: {caplog.records}"
    assert "name:siemens energy|DE" in hits
    pic_id, prob, weights = hits["name:siemens energy|DE"]
    assert pic_id == "999999111"
    assert prob >= 0.92
    assert "name" in weights
    # Empty city/postcode must NOT false-match unrelated French orgs
    assert "name:no addr org|FR" not in hits


def test_policy_lenses_are_genuinely_discriminative() -> None:
    """Fix 4: Policy lenses must exclude generic cross-cutting TR interests and overly broad CORDIS topic substrings."""
    cfg = load_policy_lenses()
    banned_generic_tr = {
        "research and innovation",
        "single market",
        "competition",
        "regional policy",
        "consumers",
        "justice and fundamental rights",
        "environment",
    }
    for lens_id, lcfg in cfg.lenses.items():
        overlap = set(lcfg.tr_interests) & banned_generic_tr
        assert not overlap, f"Lens {lens_id} still contains generic TR interests: {overlap}"

    defense_cfg = cfg.lenses["defense_security_space"]
    assert "INFRA-202" not in defense_cfg.cordis_topic_keywords
    assert "BM" not in defense_cfg.cordis_topic_keywords
    assert "security" not in defense_cfg.euroscivoc_keywords

    # Research infrastructure project must NOT be tagged defense_security_space
    assert "defense_security_space" not in _classify_project_lenses(
        "HORIZON.1.3", "HORIZON-INFRA-2023-DEV-01-02", ["open science"], cfg
    )
    # HORIZON.2.4 Space call must ONLY map to defense_security_space, NOT digital_ai_semiconductors
    space_lenses = _classify_project_lenses("HORIZON.2.4", "HORIZON-CL4-2023-SPACE-01-12", [], cfg)
    assert space_lenses == ["defense_security_space"]
    # Biomedical HLTH project containing BIO substring must NOT tag agri_food_environment or defense
    hlth_lenses = _classify_project_lenses("HORIZON.2.1", "HORIZON-HLTH-2023-BIOMARKERS-01", ["oncology"], cfg)
    assert hlth_lenses == ["health_pharma"]
    # Food security EuroSciVoc term must NOT tag defense_security_space
    food_sec_lenses = _classify_project_lenses("HORIZON.2.6", "HORIZON-CL6-2023-FARM2FORK-01", ["food security"], cfg)
    assert "defense_security_space" not in food_sec_lenses
    assert "agri_food_environment" in food_sec_lenses


def test_normalize_country_non_eu_and_unknown_fallback() -> None:
    """Fix 5: Major non-EU countries map to accurate ISO-2 codes and unknown multi-char names return ''."""
    assert normalize_country("SOUTH AFRICA") == "ZA"
    assert normalize_country("New Zealand") == "NZ"
    assert normalize_country("Mexico") == "MX"
    assert normalize_country("Argentina") == "AR"
    assert normalize_country("Colombia") == "CO"
    assert normalize_country("Chile") == "CL"
    assert normalize_country("Kenya") == "KE"
    assert normalize_country("Egypt") == "EG"
    assert normalize_country("Morocco") == "MA"
    assert normalize_country("Tunisia") == "TN"
    assert normalize_country("Ghana") == "GH"
    assert normalize_country("Nigeria") == "NG"
    assert normalize_country("Ethiopia") == "ET"
    assert normalize_country("Taiwan") == "TW"
    assert normalize_country("Hong Kong") == "HK"
    assert normalize_country("Thailand") == "TH"
    assert normalize_country("Vietnam") == "VN"
    assert normalize_country("Indonesia") == "ID"
    assert normalize_country("Malaysia") == "MY"
    assert normalize_country("Philippines") == "PH"
    assert normalize_country("Saudi Arabia") == "SA"
    assert normalize_country("United Arab Emirates") == "AE"
    assert normalize_country("Qatar") == "QA"
    assert normalize_country("Russia, Federation of") == "RU"
    assert normalize_country("Belarus") == "BY"
    assert normalize_country("Georgia") == "GE"
    assert normalize_country("Moldova, Republic of") == "MD"
    assert normalize_country("Albania") == "AL"
    assert normalize_country("Bosnia-Herzegovina") == "BA"
    assert normalize_country("North Macedonia") == "MK"
    assert normalize_country("Montenegro") == "ME"
    assert normalize_country("Kosovo (*)") == "XK"
    # Never fall back to c[:2] for unknown multi-char names!
    assert normalize_country("ATLANTIS") == ""
    assert normalize_country("REPUBL") == ""
    assert normalize_country("UNKNOWN TERRITORY") == ""


def test_graph_connectivity_represents_reservation_and_overlap_score_diversity() -> None:
    """Fix 6: MIN_SHARED_PROJECTS=2, MAX_COPART=8, REPRESENTS slot reservation, and diverse member overlap scores."""
    assert MIN_SHARED_PROJECTS == 2
    assert MAX_CO_PARTICIPATION_EDGES_PER_NODE == 8

    # 6a. Co-participation edge formed at 2 shared projects (and not at 1)
    core_mini = [
        {"entity_id": "e1", "pic": "p1"},
        {"entity_id": "e2", "pic": "p2"},
        {"entity_id": "e3", "pic": "p3"},
    ]
    projects = {
        "101": {"project_id": "101", "acronym": "PRJ1", "participants": [("p1", "coordinator", 100.0), ("p2", "participant", 100.0), ("p3", "participant", 100.0)]},
        "102": {"project_id": "102", "acronym": "PRJ2", "participants": [("p1", "participant", 100.0), ("p2", "coordinator", 100.0)]},
    }
    edges = build_backbone_edges(core_mini, projects, [], [])
    copart_pairs = {(e["source"], e["target"]) for e in edges if e["edge_type"] == "CO_PARTICIPATES"}
    assert ("e1", "e2") in copart_pairs
    assert ("e1", "e3") not in copart_pairs

    # 6b. REPRESENTS consultancies+clients survive even when Priority 1 exceeds max_nodes
    lenses_cfg = load_policy_lenses()
    p1_entities = [
        {
            "entity_id": f"tr:p1_{i}",
            "name": f"Overlap Corp {i}",
            "has_tr": True,
            "has_cordis": True,
            "has_fts": False,
            "tr_lobby_mid_eur": 500_000.0 + i * 10_000.0,
            "cordis_total_eur": 5_000_000.0,
            "fts_annual_avg_eur": 0.0,
            "fts_non_horizon_eur": 0.0,
            "lenses": ["energy_climate_mobility"],
            "is_broad_umbrella": False,
        }
        for i in range(15)
    ]
    consultancy = {
        "entity_id": "tr:agency_1",
        "name": "Top EU Public Affairs Agency",
        "has_tr": True,
        "has_cordis": False,
        "has_fts": False,
        "tr_lobby_mid_eur": 400_000.0,
        "cordis_total_eur": 0.0,
        "fts_annual_avg_eur": 0.0,
        "fts_non_horizon_eur": 0.0,
        "lenses": ["energy_climate_mobility"],
        "is_broad_umbrella": False,
    }
    rep_edges = [
        {
            "source": "tr:agency_1",
            "target": "tr:p1_14",
            "edge_type": "REPRESENTS",
            "weight": 150_000.0,
            "confidence_tier": "exact",
            "label": "Mandat (Overlap Corp 14)",
            "evidence": "tr_section1_exact_name",
        }
    ]
    core_sel = select_core_entities(p1_entities + [consultancy], {}, rep_edges, lenses_cfg, max_nodes=10)
    core_ids = {e["entity_id"] for e in core_sel}
    assert len(core_ids) == 10
    assert "tr:agency_1" in core_ids
    assert "tr:p1_14" in core_ids

    # 6c. Member-specific _overlap_score prevents identical cloned scores across group siblings
    helmholtz_grp = {
        "group_overlap": True,
        "total_lobby_mid_eur": 600_000.0,
        "total_cordis_eur": 300_000_000.0,
        "total_fts_all_eur": 60_000_000.0,
    }
    gfz = {"tr_lobby_mid_eur": 0.0, "cordis_total_eur": 71_000_000.0, "fts_non_horizon_eur": 2_000_000.0, "fts_total_eur": 60_000_000.0}
    geomar = {"tr_lobby_mid_eur": 0.0, "cordis_total_eur": 45_000_000.0, "fts_non_horizon_eur": 1_000_000.0, "fts_total_eur": 48_000_000.0}
    hereon = {"tr_lobby_mid_eur": 0.0, "cordis_total_eur": 26_000_000.0, "fts_non_horizon_eur": 500_000.0, "fts_total_eur": 27_000_000.0}
    empty_member = {"tr_lobby_mid_eur": 0.0, "cordis_total_eur": 0.0, "fts_non_horizon_eur": 0.0, "fts_total_eur": 0.0}
    direct_giant = {"tr_lobby_mid_eur": 2_500_000.0, "cordis_total_eur": 95_000_000.0, "fts_non_horizon_eur": 5_000_000.0, "fts_total_eur": 50_000_000.0}

    s_gfz = _overlap_score(gfz, helmholtz_grp)
    s_geomar = _overlap_score(geomar, helmholtz_grp)
    s_hereon = _overlap_score(hereon, helmholtz_grp)
    s_empty = _overlap_score(empty_member, helmholtz_grp)
    s_direct = _overlap_score(direct_giant, None)

    assert s_gfz > s_geomar > s_hereon > 0.0
    assert s_empty == 0.0
    assert s_direct > s_gfz


def _make_ror_index_with_entries(entries: list[dict]) -> RorIndex:
    """Helper to build an in-memory RorIndex for unit tests."""
    idx = RorIndex()
    for e in entries:
        rid = e["ror_id"]
        idx.by_id[rid] = e
        ctry = e["country"]
        for nn in e["all_norm_names"]:
            if ctry:
                idx.by_name_country[(nn, ctry)].append(rid)
        for dom in e["domains"]:
            idx.by_domain[dom].append(rid)
            if ctry:
                idx.by_domain_country[(dom, ctry)].append(rid)
    return idx


def test_ror_lookup_isolates_company_subsidiaries_and_prioritizes_exact_name() -> None:
    """Round 2 Fix: Company ROR entries must not match differently named subsidiaries via domain-only fallback."""
    ror = _make_ror_index_with_entries(
        [
            {
                "ror_id": "https://ror.org/01fe0jt45",
                "display_name": "Robert Bosch (Germany)",
                "country": "DE",
                "all_norm_names": {"robert bosch germany", "robert bosch"},
                "domains": ["bosch.com"],
                "parents": [],
                "children": [],
                "wikidata": "",
                "types": "company",
            },
            {
                "ror_id": "https://ror.org/04emwm605",
                "display_name": "Thales (France)",
                "country": "FR",
                "all_norm_names": {"thales france", "thales"},
                "domains": ["thalesgroup.com"],
                "parents": [],
                "children": [],
                "wikidata": "",
                "types": "company",
            },
            {
                "ror_id": "https://ror.org/027bh9e22",
                "display_name": "Leiden University",
                "country": "NL",
                "all_norm_names": {"leiden university", "universiteit leiden"},
                "domains": ["leidenuniv.nl"],
                "parents": [],
                "children": [],
                "wikidata": "",
                "types": "education",
            },
            {
                "ror_id": "https://ror.org/00obs0001",
                "display_name": "Leiden Observatory",
                "country": "NL",
                "all_norm_names": {"leiden observatory"},
                "domains": ["universiteitleiden.nl"],
                "parents": [],
                "children": [],
                "wikidata": "",
                "types": "facility",
            },
            {
                "ror_id": "https://ror.org/02tyrky19",
                "display_name": "Trinity College Dublin",
                "country": "IE",
                "all_norm_names": {"trinity college dublin"},
                "domains": ["tcd.ie"],
                "parents": [],
                "children": [],
                "wikidata": "",
                "types": "education",
            },
        ]
    )

    # Parent companies match via country-stripped name + country
    assert ror.lookup("robert bosch", "DE", "bosch.com") == "https://ror.org/01fe0jt45"
    assert ror.lookup("thales", "FR", "thalesgroup.com") == "https://ror.org/04emwm605"
    # Distinct subsidiaries sharing parent corporate domain must NOT inherit parent ROR ID
    assert ror.lookup("robert bosch car multimedia", "DE", "bosch.com") is None
    assert ror.lookup("thales six gts france", "FR", "thalesgroup.com") is None
    # Exact (norm_name, country) beats child-facility domain collision
    assert ror.lookup("universiteit leiden", "NL", "universiteitleiden.nl") == "https://ror.org/027bh9e22"
    # Non-company legal-name variation still resolves via unique (domain, country)
    assert ror.lookup("the provost fellows foundation scholars trinity dublin", "IE", "tcd.ie") == "https://ror.org/02tyrky19"


def test_no_residual_duplicates_for_thales_bosch_and_re_vatted_entities() -> None:
    """Round 2 Fix: Eliminate THALES, Robert Bosch GmbH, Expertise France, Pécsi, and HUN-REN residual duplicates."""
    overrides = load_overrides()
    ror = _make_ror_index_with_entries(
        [
            {
                "ror_id": "https://ror.org/01fe0jt45",
                "display_name": "Robert Bosch (Germany)",
                "country": "DE",
                "all_norm_names": {"robert bosch germany", "robert bosch"},
                "domains": ["bosch.com"],
                "parents": [],
                "children": [],
                "wikidata": "",
                "types": "company",
            },
            {
                "ror_id": "https://ror.org/04emwm605",
                "display_name": "Thales (France)",
                "country": "FR",
                "all_norm_names": {"thales france", "thales"},
                "domains": ["thalesgroup.com"],
                "parents": [],
                "children": [],
                "wikidata": "",
                "types": "company",
            },
        ]
    )

    def _fts(
        fts_key: str,
        name: str,
        country: str,
        vat: str,
        city: str,
        total_eur: float,
        alt_norm_names: list[str] | None = None,
    ) -> dict:
        return {
            "fts_key": fts_key,
            "name": name,
            "alt_names": [],
            "norm_name": normalize_name(name),
            "alt_norm_names": alt_norm_names or [],
            "vat": vat,
            "country": country,
            "city": city,
            "postcode": "",
            "beneficiary_type": "Private Company",
            "is_ngo": False,
            "total_eur": total_eur,
            "annual_avg_eur": round(total_eur / 5.0, 2),
            "horizon_eur": 0.0,
            "non_horizon_eur": total_eur,
            "by_year": {"2024": total_eur},
            "top_programmes": [{"name": "Horizon Europe", "amount_eur": total_eur}],
            "top_departments": [{"name": "RTD", "amount_eur": total_eur}],
            "project_ids": [],
            "lenses": ["defense_security_space"],
            "row_count": 1,
        }

    def _cordis(
        pic: str,
        name: str,
        country: str,
        vat: str,
        domain: str,
        city: str,
        eur: float,
        project_id: str,
    ) -> dict:
        return {
            "pic": pic,
            "name": name,
            "norm_name": normalize_name(name),
            "short_name": "",
            "vat": vat,
            "domain": domain,
            "website": f"https://{domain}" if domain else "",
            "country": country,
            "city": city,
            "postcode": "",
            "activity_type": "PRC",
            "is_sme": False,
            "total_ec_contrib_eur": eur,
            "project_ids": [project_id],
            "project_count": 1,
            "coordinator_count": 0,
            "lenses": ["defense_security_space"],
            "project_entries": [
                {
                    "project_id": project_id,
                    "acronym": project_id,
                    "title": project_id,
                    "role": "participant",
                    "ec_contribution_eur": eur,
                    "start_date": "",
                    "end_date": "",
                    "lenses": ["defense_security_space"],
                }
            ],
        }

    cordis_orgs = {
        # THALES parent vs French subsidiary (higher combined funding on subsidiary!)
        "999751938": _cordis("999751938", "THALES", "FR", "FR54552059024", "thalesgroup.com", "MEUDON", 38_961_815.0, "P_TH1"),
        "999971934": _cordis("999971934", "THALES SIX GTS FRANCE SAS", "FR", "FR01383470937", "thalesgroup.com", "Gennevilliers", 13_611_557.0, "P_TH2"),
        # Robert Bosch Car Multimedia subsidiary in DE (must NOT merge with TR Robert Bosch GmbH)
        "999908787": _cordis("999908787", "ROBERT BOSCH CAR MULTIMEDIA GMBH", "DE", "DE262821775", "bosch.com", "Hildesheim", 33_581_823.0, "P_RB1"),
        # Re-VATted HUN-REN institute in same city (Budapest) -> MUST consolidate into single PIC
        "954721919": _cordis("954721919", "HUN-REN ENERGIATUDOMANYI KUTATOKOZPONT", "HU", "HU15327040", "mta.hu", "Budapest", 4_820_760.0, "P_HR1"),
        "867046044": _cordis("867046044", "HUN-REN Energiatudomanyi Kutatokozpont", "HU", "HU19426196", "", "BUDAPEST", 2_886_354.0, "P_HR2"),
        # Two genuinely distinct Italian SMEs named INNOVA in DIFFERENT cities -> MUST stay separate
        "999787052": _cordis("999787052", "INNOVA SPA", "IT", "IT05066661009", "innova-eu.net", "Roma", 5_449_131.0, "P_IN1"),
        "905209821": _cordis("905209821", "INNOVA SRL", "IT", "IT01827470228", "", "Storo", 677_688.0, "P_IN2"),
        # University of Pécs with old VAT in CORDIS
        "999889872": _cordis("999889872", "PECSI TUDOMANYEGYETEM - UNIVERSITY OF PECS", "HU", "HU17783941", "pte.hu", "PECS", 1_598_224.0, "P_PTE"),
    }

    fts_records = [
        _fts("name:thales|FR", "THALES", "FR", "", "COURBEVOIE", 45_232_521.0),
        _fts("vat:FR01383470937", "THALES SIX GTS FRANCE SAS", "FR", "FR01383470937", "GENNEVILLIERS", 70_772_743.0),
        _fts("vat:DE811128135", "ROBERT BOSCH GMBH", "DE", "DE811128135", "GERLINGEN", 70_092_060.0),
        # Expertise France split across VAT-keyed and empty-VAT rows
        _fts("vat:FR36808734792", "EXPERTISE FRANCE", "FR", "FR36808734792", "PARIS", 952_379_612.0),
        _fts("name:expertise france|FR", "EXPERTISE FRANCE", "FR", "", "PARIS", 153_661_468.0),
        # Re-VATted HUN-REN FTS rows (old + new VAT must BOTH bridge to consolidated PIC)
        _fts("vat:HU15327040", "ENERGIATUDOMANYI KUTATOKOZPONT", "HU", "HU15327040", "BUDAPEST", 9_451_693.0),
        _fts("vat:HU19426196", "HUN-REN ENERGIATUDOMANYI KUTATOKOZPONT", "HU", "HU19426196", "BUDAPEST", 1_674_374.0),
        # Re-VATted Pécsi Tudományegyetem FTS rows in same city (old + new VAT -> consolidated & bridged via alt_vats)
        _fts("vat:HU17783941", "PECSI TUDOMANYEGYETEM", "HU", "HU17783941", "PECS", 67_894.0, ["pte university of pecs"]),
        _fts("vat:HU19308681", "PECSI TUDOMANYEGYETEM", "HU", "HU19308681", "PECS", 3_002_056.0, ["pte university of pecs"]),
    ]

    idf = TokenIdfScorer([c["norm_name"] for c in cordis_orgs.values()] + [f["norm_name"] for f in fts_records])
    pool, _s1 = build_recipient_pool(fts_records, cordis_orgs, {}, overrides, idf)
    pool_by_id = {p["pool_id"]: p for p in pool}

    # HUN-REN consolidated into single PIC with combined CORDIS + combined FTS (both VATs bridged!) + alt_pics preserved
    assert "pic:954721919" in pool_by_id
    assert "pic:867046044" not in pool_by_id
    hunren = pool_by_id["pic:954721919"]
    assert hunren["cordis_total_eur"] == 7_707_114.0
    assert hunren["fts_total_eur"] == 11_126_067.0
    assert "867046044" in hunren["alt_pics"]

    # Distinct INNOVA Italian SMEs in different cities stayed separate
    assert "pic:999787052" in pool_by_id
    assert "pic:905209821" in pool_by_id

    # Expertise France empty-VAT row merged into VAT-keyed row (single pool entry with full €1.106B)
    ef_entries = [p for p in pool if p["norm_name"] == "expertise france"]
    assert len(ef_entries) == 1
    assert ef_entries[0]["fts_total_eur"] == 1_106_041_080.0

    # Pécsi Tudományegyetem new-VAT FTS merged with old-VAT FTS and bridged to CORDIS PIC
    pte_entries = [p for p in pool if "pecsi tudomanyegyetem" in p["norm_name"]]
    assert len(pte_entries) == 1
    assert pte_entries[0]["pic"] == "999889872"
    assert pte_entries[0]["fts_total_eur"] == 3_069_950.0

    # Stage 2: Link TR THALES + TR Robert Bosch GmbH
    def _tr(tr_id: str, name: str, country: str, domain: str, city: str, lobby: float) -> dict:
        return {
            "tr_id": tr_id,
            "name": name,
            "norm_name": normalize_name(name),
            "acronym": "",
            "website": f"https://{domain}",
            "domain": domain,
            "category": "Companies & groups",
            "sector": "corporate",
            "tr_section": "II",
            "hq_country": country,
            "hq_city": city,
            "eu_office_city": "",
            "last_update": "2025-01-01",
            "fte": 5.0,
            "ep_passes": 2,
            "interests": [],
            "lenses": ["defense_security_space"],
            "is_broad_umbrella": False,
            "fin_period": "2024..2024",
            "fin_kind": "lobby_cost",
            "lobby_min_eur": lobby,
            "lobby_max_eur": lobby,
            "lobby_mid_eur": lobby,
            "tr_eu_grants_eur": 0.0,
            "clients": [],
        }

    tr_orgs = [
        _tr("91711831031-23", "THALES", "FR", "thalesgroup.com", "Meudon", 749_999.5),
        _tr("8999533555-91", "Robert Bosch GmbH", "DE", "bosch.com", "Gerlingen", 2_374_999.5),
    ]

    entities, _s2 = link_tr_to_recipient_pool(tr_orgs, pool, ror, overrides, idf)
    by_id = {e["entity_id"]: e for e in entities}

    # THALES TR matched parent pic:999751938 (NOT subsidiary THALES SIX GTS FRANCE SAS!)
    assert by_id["tr:91711831031-23"]["pic"] == "999751938"
    assert by_id["tr:91711831031-23"]["cordis_total_eur"] == 38_961_815.0
    assert by_id["tr:91711831031-23"]["fts_total_eur"] == 45_232_521.0
    assert "pic:999751938" not in by_id
    assert "pic:999971934" in by_id  # Subsidiary remains distinct LegalEntity

    # Robert Bosch GmbH TR matched FTS ROBERT BOSCH GMBH (NOT subsidiary Car Multimedia!)
    assert by_id["tr:8999533555-91"]["vat"] == "DE811128135"
    assert by_id["tr:8999533555-91"]["fts_total_eur"] == 70_092_060.0
    assert by_id["tr:8999533555-91"]["has_cordis"] is False
    assert "fts:vat:DE811128135" not in by_id
    assert "pic:999908787" in by_id  # Car Multimedia remains distinct LegalEntity

    # Zero duplicate (norm_name, country) among THALES FR and Robert Bosch DE
    thales_fr = [e for e in entities if e["norm_name"] == "thales" and e["country"] == "FR"]
    bosch_de = [e for e in entities if e["norm_name"] == "robert bosch" and e["country"] == "DE"]
    assert len(thales_fr) == 1
    assert len(bosch_de) == 1

    # Merged alt_pics preserve CO_PARTICIPATES edges in build_backbone_edges
    projects_for_copart = {
        "P1": {"project_id": "P1", "acronym": "P1", "participants": [("954721919", "participant", 100.0), ("999751938", "participant", 100.0)]},
        "P2": {"project_id": "P2", "acronym": "P2", "participants": [("867046044", "participant", 100.0), ("999751938", "participant", 100.0)]},
    }
    edges = build_backbone_edges([by_id["pic:954721919"], by_id["tr:91711831031-23"]], projects_for_copart, [], [])
    assert any(e["edge_type"] == "CO_PARTICIPATES" and e["weight"] == 2.0 for e in edges)


