"""Stage 3: Build CorporateGroup (AFFILIATED_GROUP) edges and strict high-precision REPRESENTS edges."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from ftm_pipeline.config_loader import OverridesConfig
from ftm_pipeline.ingest.ror_dump import RorIndex


def assign_corporate_groups_and_edges(
    entities: list[dict[str, Any]],
    ror_index: RorIndex,
    overrides: OverridesConfig,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Assign corporate_group_id to LegalEntities and build:
      1. groups_by_id: CorporateGroup metadata + group_overlap flag (fixes Samsung/Airbus/Google bug!)
      2. affiliated_edges: explicit AFFILIATED_GROUP edges between related LegalEntities
      3. represents_edges: strict, high-precision TR Section I Consultancy -> Client edges
    """
    by_id = {e["entity_id"]: e for e in entities}

    # Build curated domain/prefix maps from overrides.yml
    curated_domain_to_gid: dict[str, str] = {}
    for gid, gcfg in overrides.corporate_groups.items():
        for dom in gcfg.domains:
            curated_domain_to_gid[dom] = gid

    # Group membership buckets
    group_members: dict[str, set[str]] = defaultdict(set)
    group_labels: dict[str, str] = {}
    group_reasons: dict[str, str] = {}

    # 1. Curated corporate groups (domain OR explicit legal name prefix)
    for e in entities:
        eid = e["entity_id"]
        dom = e["domain"]
        nn = e["norm_name"]
        matched_gid = curated_domain_to_gid.get(dom) if dom else None
        if not matched_gid and nn:
            for gid, gcfg in overrides.corporate_groups.items():
                if any(nn == p or nn.startswith(p) for p in gcfg.name_prefixes):
                    matched_gid = gid
                    break
        if matched_gid:
            group_members[f"grp:{matched_gid}"].add(eid)
            group_labels[f"grp:{matched_gid}"] = overrides.corporate_groups[matched_gid].label
            group_reasons[f"grp:{matched_gid}"] = "curated_group_or_domain"

    # 2. Shared registrable domain across >= 2 entities (when not already in curated group)
    by_domain: dict[str, list[str]] = defaultdict(list)
    for e in entities:
        if e["domain"] and e["domain"] not in curated_domain_to_gid:
            by_domain[e["domain"]].append(e["entity_id"])

    for dom, eids in by_domain.items():
        if 2 <= len(eids) <= 25:  # cap huge university/gov shared portals
            gid = f"dom:{dom}"
            group_members[gid].update(eids)
            group_labels[gid] = dom
            group_reasons[gid] = "shared_registrable_domain"

    # 3. ROR parent/child hierarchy links (between entities present in our dataset)
    ror_to_eids: dict[str, list[str]] = defaultdict(list)
    for e in entities:
        if e["ror_id"]:
            ror_to_eids[e["ror_id"]].append(e["entity_id"])

    ror_parent_edges: set[tuple[str, str]] = set()
    for e in entities:
        rid = e["ror_id"]
        if not rid or rid not in ror_index.by_id:
            continue
        rinfo = ror_index.by_id[rid]
        for parent_rid in rinfo["parents"]:
            for parent_eid in ror_to_eids.get(parent_rid, []):
                if parent_eid != e["entity_id"]:
                    pair = tuple(sorted((e["entity_id"], parent_eid)))
                    ror_parent_edges.add(pair)
                    gid = f"ror:{parent_rid.rsplit('/', 1)[-1]}"
                    group_members[gid].add(e["entity_id"])
                    group_members[gid].add(parent_eid)
                    group_labels.setdefault(gid, ror_index.by_id.get(parent_rid, {}).get("display_name", parent_rid))
                    group_reasons.setdefault(gid, "ror_parent_child")

    # Assign primary corporate_group_id to each entity & compute group_overlap!
    groups_by_id: dict[str, dict[str, Any]] = {}
    affiliated_edges: list[dict[str, Any]] = []
    seen_aff_pairs: set[tuple[str, str]] = set()

    for gid, member_set in group_members.items():
        if len(member_set) < 2:
            continue
        members = sorted(
            member_set,
            key=lambda eid: (
                -(by_id[eid]["tr_lobby_mid_eur"] + by_id[eid]["cordis_total_eur"] + by_id[eid]["fts_total_eur"]),
                eid,
            ),
        )
        has_tr = any(by_id[eid]["has_tr"] for eid in members)
        has_funding = any(by_id[eid]["has_cordis"] or by_id[eid]["has_fts"] for eid in members)
        group_overlap = has_tr and has_funding

        groups_by_id[gid] = {
            "group_id": gid,
            "label": group_labels[gid],
            "reason": group_reasons[gid],
            "member_ids": members,
            "has_tr": has_tr,
            "has_funding": has_funding,
            "group_overlap": group_overlap,
            "total_lobby_mid_eur": round(sum(by_id[eid]["tr_lobby_mid_eur"] for eid in members), 2),
            "total_fts_annual_eur": round(sum(by_id[eid]["fts_annual_avg_eur"] for eid in members), 2),
            "total_fts_all_eur": round(sum(by_id[eid]["fts_total_eur"] for eid in members), 2),
            "total_cordis_eur": round(sum(by_id[eid]["cordis_total_eur"] for eid in members), 2),
        }

        # Pick hub anchor (highest TR lobby entity if present, else highest funded entity) -> star topology avoids clique bloat!
        tr_members = [eid for eid in members if by_id[eid]["has_tr"]]
        hub_id = tr_members[0] if tr_members else members[0]

        for eid in members:
            # Prefer curated group if entity belongs to multiple
            if not by_id[eid].get("corporate_group_id") or gid.startswith("grp:"):
                by_id[eid]["corporate_group_id"] = gid
                by_id[eid]["corporate_group_label"] = group_labels[gid]
                by_id[eid]["has_group_overlap"] = group_overlap

            if eid != hub_id:
                pair = tuple(sorted((hub_id, eid)))
                if pair not in seen_aff_pairs:
                    seen_aff_pairs.add(pair)
                    affiliated_edges.append(
                        {
                            "source": hub_id,
                            "target": eid,
                            "edge_type": "AFFILIATED_GROUP",
                            "weight": 1.0,
                            "confidence_tier": "exact",
                            "label": f"Konzernverbund ({group_labels[gid]})",
                            "evidence": group_reasons[gid],
                        }
                    )

    for a, b in sorted(ror_parent_edges):
        if (a, b) not in seen_aff_pairs:
            seen_aff_pairs.add((a, b))
            affiliated_edges.append(
                {
                    "source": a,
                    "target": b,
                    "edge_type": "AFFILIATED_GROUP",
                    "weight": 1.0,
                    "confidence_tier": "exact",
                    "label": "ROR Parent/Child",
                    "evidence": "ror_parent_child",
                }
            )

    # Ensure defaults on entities without group
    for e in entities:
        e.setdefault("corporate_group_id", "")
        e.setdefault("corporate_group_label", "")
        e.setdefault("has_group_overlap", False)

    # 4. Strict high-precision REPRESENTS edges (TR Section I Consultancy -> Client)
    # Blueprint v3 Rule 3: NEVER loose fuzzy match on free-text client strings! Only unique exact canonical name OR curated client_aliases!
    unique_norm_to_eid: dict[str, str] = {}
    norm_counts: dict[str, int] = defaultdict(int)
    for e in entities:
        if e["norm_name"]:
            norm_counts[e["norm_name"]] += 1
    # Prefer TR entity when exact canonical name matches
    for e in sorted(
        entities,
        key=lambda x: (not x["has_tr"], -(x["tr_lobby_mid_eur"] + x["cordis_total_eur"]), x["entity_id"]),
    ):
        nn = e["norm_name"]
        if nn and len(nn) >= 5 and nn not in unique_norm_to_eid:
            if norm_counts[nn] == 1 or e["has_tr"]:
                unique_norm_to_eid[nn] = e["entity_id"]

    represents_edges: list[dict[str, Any]] = []
    seen_rep_pairs: set[tuple[str, str]] = set()
    for e in entities:
        if not e["clients"]:
            continue
        src_id = e["entity_id"]
        for cl in e["clients"]:
            raw_norm = cl.get("norm_name") or ""
            if not raw_norm:
                continue
            target_norm = overrides.client_aliases.get(raw_norm, raw_norm)
            target_eid = unique_norm_to_eid.get(target_norm)
            if not target_eid or target_eid == src_id:
                continue
            # Require either curated alias OR exact unique match of >= 6 chars (prevents 'meta' -> random SME)
            if raw_norm not in overrides.client_aliases and len(raw_norm) < 6:
                continue
            key = (src_id, target_eid)
            if key in seen_rep_pairs:
                continue
            seen_rep_pairs.add(key)
            cl["resolved_entity_id"] = target_eid
            represents_edges.append(
                {
                    "source": src_id,
                    "target": target_eid,
                    "edge_type": "REPRESENTS",
                    "weight": float(cl.get("revenue_mid_eur") or 10_000.0),
                    "confidence_tier": "exact" if raw_norm in overrides.client_aliases else "high",
                    "label": f"Mandat ({cl['name']})",
                    "evidence": "tr_section1_client_alias" if raw_norm in overrides.client_aliases else "tr_section1_exact_name",
                }
            )

    return groups_by_id, affiliated_edges, represents_edges
