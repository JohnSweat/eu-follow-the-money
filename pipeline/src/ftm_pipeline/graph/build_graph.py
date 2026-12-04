"""Build hairball-free Org<->Org backbone graph with direct_overlap OR group_overlap selection."""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from ftm_pipeline.config_loader import PolicyLensesConfig

MIN_SHARED_PROJECTS = 2
MAX_CO_PARTICIPATION_EDGES_PER_NODE = 8
MAX_CORE_NODES = 3200
REPRESENTS_RESERVED_SLOTS = 250


def _financial_signal(e: dict[str, Any]) -> float:
    return float(
        e["tr_lobby_mid_eur"] * 5.0
        + e["cordis_total_eur"]
        + e["fts_annual_avg_eur"]
    )


def select_core_entities(
    entities: list[dict[str, Any]],
    groups_by_id: dict[str, dict[str, Any]],
    represents_edges: list[dict[str, Any]],
    lenses_cfg: PolicyLensesConfig,
    max_nodes: int = MAX_CORE_NODES,
    represents_reserved_slots: int = REPRESENTS_RESERVED_SLOTS,
) -> list[dict[str, Any]]:
    """
    Select high-signal core graph entities (Blueprint v3 Rule 1 — fixes Samsung/Airbus/Google bug!):
      1. Reserve explicit slots for REPRESENTS consultancies + clients (up to represents_reserved_slots)
         BEFORE Priority 1 fills all max_nodes slots, keeping "Agenturen & Mandate" rich and connected.
      2. Priority 1: Direct LegalEntity overlap (TR AND (FTS or CORDIS)) in >= 1 lens, plus
         CorporateGroup group_overlap members (capped at top 12 per group).
      3. Priority 3: Top lobbyists & top funded recipients per Policy Lens up to max_nodes cap.
    """
    by_id = {e["entity_id"]: e for e in entities}
    lens_ids = set(lenses_cfg.lenses.keys())

    # 1. Identify Priority 1 pool (direct overlap + group overlap)
    p1_set: set[str] = set()
    for e in entities:
        has_funding = e["has_cordis"] or e["has_fts"]
        if e["has_tr"] and has_funding:
            if any(l in lens_ids for l in e["lenses"]):
                p1_set.add(e["entity_id"])

    for grp in groups_by_id.values():
        if not grp["group_overlap"]:
            continue
        group_lenses: set[str] = set()
        for mid in grp["member_ids"]:
            if mid in by_id:
                group_lenses.update(by_id[mid]["lenses"])
        if not (group_lenses & lens_ids):
            continue
        # Cap giant groups at top 12 members by financial activity so one mega-group doesn't crowd out the graph
        for mid in grp["member_ids"][:12]:
            if mid in by_id:
                p1_set.add(mid)

    # 2. Reserve explicit slots for REPRESENTS consultancies + clients BEFORE Priority 1 fills max_nodes
    rep_slot_cap = min(represents_reserved_slots, max_nodes)
    if max_nodes < 1000:
        rep_slot_cap = min(rep_slot_cap, max(2, max_nodes // 3))

    valid_rep_edges = [
        edge
        for edge in represents_edges
        if edge["source"] in by_id and edge["target"] in by_id and edge["source"] != edge["target"]
    ]
    valid_rep_edges.sort(
        key=lambda edge: (
            0 if edge["target"] in p1_set else 1,
            -_financial_signal(by_id[edge["target"]]),
            -float(edge.get("weight") or 0.0),
            edge["source"],
            edge["target"],
        )
    )

    rep_reserved: set[str] = set()
    rep_non_p1_count = 0
    for edge in valid_rep_edges:
        s, t = edge["source"], edge["target"]
        added_nodes = [nid for nid in (s, t) if nid not in rep_reserved]
        added_non_p1 = sum(1 for nid in added_nodes if nid not in p1_set)
        if rep_non_p1_count + added_non_p1 > rep_slot_cap:
            continue
        if len(rep_reserved) + len(added_nodes) > max_nodes:
            continue
        for nid in added_nodes:
            rep_reserved.add(nid)
        rep_non_p1_count += added_non_p1

    # Assemble final node list: Reserved REPRESENTS pairs -> Priority 1 -> Priority 3
    final_ids: list[str] = []
    final_set: set[str] = set()

    def _extend_ranked(candidate_ids: set[str]) -> None:
        ordered = sorted(
            (eid for eid in candidate_ids if eid not in final_set),
            key=lambda eid: (-_financial_signal(by_id[eid]), eid),
        )
        for eid in ordered:
            if len(final_ids) >= max_nodes:
                break
            final_ids.append(eid)
            final_set.add(eid)

    _extend_ranked(rep_reserved)
    _extend_ranked(p1_set)

    # Priority 3: Top lobbyists (excluding broad umbrellas first) & top funded orgs per lens
    if len(final_ids) < max_nodes:
        p3_set: set[str] = set()
        per_lens_budget = max(40, (max_nodes - len(final_ids)) // max(len(lens_ids) * 2, 1))
        for lid in sorted(lens_ids):
            lens_tr = [
                e
                for e in entities
                if e["has_tr"] and lid in e["lenses"] and not e["is_broad_umbrella"] and e["tr_lobby_mid_eur"] > 0
            ]
            lens_tr.sort(key=lambda e: (-e["tr_lobby_mid_eur"], e["entity_id"]))
            for e in lens_tr[:per_lens_budget]:
                p3_set.add(e["entity_id"])

            lens_funded = [
                e
                for e in entities
                if (e["has_cordis"] or e["has_fts"]) and lid in e["lenses"]
            ]
            lens_funded.sort(key=lambda e: (-(e["cordis_total_eur"] + e["fts_non_horizon_eur"]), e["entity_id"]))
            for e in lens_funded[:per_lens_budget]:
                p3_set.add(e["entity_id"])
        _extend_ranked(p3_set)

    return [by_id[eid] for eid in final_ids]


def build_backbone_edges(
    core_entities: list[dict[str, Any]],
    cordis_projects: dict[str, dict[str, Any]],
    affiliated_edges: list[dict[str, Any]],
    represents_edges: list[dict[str, Any]],
    min_shared_projects: int = MIN_SHARED_PROJECTS,
    max_copart_per_node: int = MAX_CO_PARTICIPATION_EDGES_PER_NODE,
) -> list[dict[str, Any]]:
    """
    Build hairball-free Org<->Org backbone edges:
      - AFFILIATED_GROUP (all edges between core entities)
      - REPRESENTS (all strict edges between core entities)
      - CO_PARTICIPATES: ONLY >= min_shared_projects shared Horizon projects, pruned to top-K strongest per node!
    """
    core_ids = {e["entity_id"] for e in core_entities}
    pic_to_eid: dict[str, str] = {}
    for e in core_entities:
        if e["pic"]:
            pic_to_eid[e["pic"]] = e["entity_id"]
        for ap in e.get("alt_pics", ()):
            if ap:
                pic_to_eid.setdefault(ap, e["entity_id"])

    edges: list[dict[str, Any]] = []
    seen_typed: set[tuple[str, str, str]] = set()

    # 1. AFFILIATED_GROUP edges
    for edge in affiliated_edges:
        s, t = edge["source"], edge["target"]
        if s in core_ids and t in core_ids and s != t:
            a, b = sorted((s, t))
            key = (a, b, "AFFILIATED_GROUP")
            if key not in seen_typed:
                seen_typed.add(key)
                edges.append({**edge, "source": a, "target": b})

    # 2. REPRESENTS edges (directed Consultancy -> Client)
    for edge in represents_edges:
        s, t = edge["source"], edge["target"]
        if s in core_ids and t in core_ids and s != t:
            key = (s, t, "REPRESENTS")
            if key not in seen_typed:
                seen_typed.add(key)
                edges.append(edge)

    # 3. CO_PARTICIPATES backbone from CORDIS consortia (skip giant >60-partner umbrella projects to avoid clique noise)
    pair_counts: Counter[tuple[str, str]] = Counter()
    pair_sample_acronyms: dict[tuple[str, str], list[str]] = defaultdict(list)

    for proj in cordis_projects.values():
        participants = proj.get("participants", [])
        if len(participants) < 2 or len(participants) > 60:
            continue
        core_eids = sorted({pic_to_eid[pic] for pic, _role, _amt in participants if pic in pic_to_eid})
        if len(core_eids) < 2:
            continue
        acr = proj.get("acronym") or proj["project_id"]
        n = len(core_eids)
        for i in range(n):
            ei = core_eids[i]
            for j in range(i + 1, n):
                pair = (ei, core_eids[j])
                pair_counts[pair] += 1
                if len(pair_sample_acronyms[pair]) < 4:
                    pair_sample_acronyms[pair].append(acr)

    # Filter >= min_shared_projects and apply top-K backbone pruning per node
    qualified = [(pair, cnt) for pair, cnt in pair_counts.items() if cnt >= min_shared_projects]
    by_node: dict[str, list[tuple[tuple[str, str], int]]] = defaultdict(list)
    for pair, cnt in qualified:
        by_node[pair[0]].append((pair, cnt))
        by_node[pair[1]].append((pair, cnt))

    kept_pairs: set[tuple[str, str]] = set()
    for _eid, items in by_node.items():
        items.sort(key=lambda x: (-x[1], x[0]))
        for pair, _cnt in items[:max_copart_per_node]:
            kept_pairs.add(pair)

    for (a, b) in sorted(kept_pairs):
        cnt = pair_counts[(a, b)]
        samples = ", ".join(pair_sample_acronyms[(a, b)][:3])
        edges.append(
            {
                "source": a,
                "target": b,
                "edge_type": "CO_PARTICIPATES",
                "weight": float(cnt),
                "confidence_tier": "exact",
                "label": f"{cnt} gem. Horizon-Projekte ({samples})",
                "evidence": f"cordis_shared_projects:{cnt}",
            }
        )

    return edges
