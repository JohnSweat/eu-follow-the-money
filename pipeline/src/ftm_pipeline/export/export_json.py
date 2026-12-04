"""Export validated, compact JSON graph core, hashed org shards, search index, rankings, and metadata."""

from __future__ import annotations

import gzip
import hashlib
import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ftm_pipeline.config_loader import PolicyLensesConfig
from ftm_pipeline.export.models import (
    AmountBreakdownItem,
    ClientItem,
    CordisProjectItem,
    CorporateGroupRollup,
    GraphCoreModel,
    GraphEdgeModel,
    GraphNodeModel,
    GroupMemberSummary,
    LensMetaModel,
    MatchEvidenceModel,
    MetaModel,
    OrgDossierModel,
    OrgShardModel,
    RankingItemModel,
    RankingsModel,
    SearchEntryModel,
    SearchIndexModel,
)

NUM_SHARDS = 32


def shard_name_for_id(entity_id: str, num_shards: int = NUM_SHARDS) -> str:
    digest = hashlib.sha1(entity_id.encode("utf-8")).digest()
    bucket = int.from_bytes(digest[:2], "big") % num_shards
    return f"shard-{bucket:02d}"


def _overlap_kind(e: dict[str, Any]) -> str:
    has_funding = e["has_cordis"] or e["has_fts"]
    if e["has_tr"] and has_funding:
        return "direct"
    if e.get("has_group_overlap"):
        return "group"
    if e["has_tr"]:
        return "tr_only"
    return "funding_only"


def _overlap_score(e: dict[str, Any], grp: dict[str, Any] | None) -> float:
    """Member-specific ranking score highlighting organizations with BOTH high lobbying AND high EU funding.

    - Direct overlap (individual lobbying > 0 AND individual funding > 0): geometric mean of log10 scales
      plus a small capped group-synergy bonus (<= 3.0) if part of a larger overlapping group.
    - Group-overlap member (only one side non-zero individually, while corporate group has both):
      member-specific baseline from the entity's OWN financial activity plus a capped group-synergy
      bonus (<= 12.0) weighted by the member's share in the group, so siblings never clone identical scores.
    - Zero-activity members always score 0.0.
    """
    indiv_lobby = float(e.get("tr_lobby_mid_eur") or 0.0)
    cordis_eur = float(e.get("cordis_total_eur") or 0.0)
    fts_non_horizon = float(e.get("fts_non_horizon_eur") or 0.0)
    fts_total = float(e.get("fts_total_eur") or 0.0)
    # Avoid double-counting Horizon when CORDIS is present; fall back to fts_total for FTS-only Horizon recipients
    indiv_funding = (cordis_eur + fts_non_horizon) if cordis_eur > 0 else max(fts_non_horizon, fts_total)

    if indiv_lobby > 0 and indiv_funding > 0:
        base = math.sqrt(math.log10(indiv_lobby + 1.0) * math.log10(indiv_funding + 1.0)) * 10.0
        bonus = 0.0
        if grp and grp.get("group_overlap"):
            grp_total = float(grp.get("total_lobby_mid_eur") or 0.0) + float(grp.get("total_cordis_eur") or 0.0) + float(
                grp.get("total_fts_all_eur") or 0.0
            )
            indiv_total = indiv_lobby + indiv_funding
            if grp_total > indiv_total:
                bonus = min(3.0, (math.log10(grp_total + 1.0) - math.log10(indiv_total + 1.0)) * 2.0)
        return round(base + bonus, 2)

    if grp and grp.get("group_overlap"):
        grp_lobby = float(grp.get("total_lobby_mid_eur") or 0.0)
        grp_funding = float(grp.get("total_cordis_eur") or 0.0) + float(grp.get("total_fts_all_eur") or 0.0)
        if grp_lobby <= 0 or grp_funding <= 0:
            return 0.0
        if indiv_lobby > 0:
            own_val = indiv_lobby
            own_pool = max(grp_lobby, own_val, 1.0)
            comp_val = grp_funding
        elif indiv_funding > 0:
            own_val = indiv_funding
            own_pool = max(grp_funding, own_val, 1.0)
            comp_val = grp_lobby
        else:
            return 0.0
        own_share = min(1.0, own_val / own_pool)
        indiv_term = math.log10(own_val + 1.0) * 6.5
        synergy_bonus = min(12.0, math.log10(comp_val + 1.0) * (1.0 + 0.6 * math.sqrt(own_share)))
        return round(indiv_term + synergy_bonus, 2)

    return 0.0


def _write_json(path: Path, payload: Any) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    raw = text.encode("utf-8")
    path.write_bytes(raw)
    return len(gzip.compress(raw))


def export_static_artifacts(
    output_dir: Path,
    core_entities: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    analytics: dict[str, dict[str, Any]],
    groups_by_id: dict[str, dict[str, Any]],
    all_entities_by_id: dict[str, dict[str, Any]],
    lenses_cfg: PolicyLensesConfig,
    fts_years: list[int],
    pipeline_stats: dict[str, int],
) -> dict[str, Any]:
    """Validate via Pydantic and write compact web + MCP JSON artifacts into apps/web/public/data/."""
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    output_dir.mkdir(parents=True, exist_ok=True)
    orgs_dir = output_dir / "orgs"
    orgs_dir.mkdir(parents=True, exist_ok=True)
    # Clean stale shard files
    for old in orgs_dir.glob("shard-*.json"):
        old.unlink()

    nodes_out: list[GraphNodeModel] = []
    shards_buckets: dict[str, dict[str, OrgDossierModel]] = defaultdict(dict)
    search_entries: list[SearchEntryModel] = []
    ranking_items: list[RankingItemModel] = []

    lens_node_counts: dict[str, int] = {lid: 0 for lid in lenses_cfg.lenses}
    lens_overlap_counts: dict[str, int] = {lid: 0 for lid in lenses_cfg.lenses}
    direct_overlap_count = 0
    group_overlap_count = 0

    for idx, e in enumerate(core_entities):
        eid = e["entity_id"]
        m = analytics.get(eid, {"community_id": 0, "degree": 0, "betweenness": 0.0, "pagerank": 0.0})
        shard = shard_name_for_id(eid)
        okind = _overlap_kind(e)
        if okind == "direct":
            direct_overlap_count += 1
        elif okind == "group":
            group_overlap_count += 1

        for lid in e["lenses"]:
            if lid in lens_node_counts:
                lens_node_counts[lid] += 1
                if okind in ("direct", "group"):
                    lens_overlap_counts[lid] += 1

        # Deterministic initial circle coords (replaced by seeded ForceAtlas2 in Node layout step)
        angle = (idx / max(len(core_entities), 1)) * 2.0 * math.pi
        radius = 100.0 + (m["community_id"] % 12) * 18.0

        nodes_out.append(
            GraphNodeModel(
                id=eid,
                label=e["name"],
                acronym=e["acronym"],
                sector=e["sector"],
                country=e["country"],
                lenses=e["lenses"],
                is_broad_umbrella=e["is_broad_umbrella"],
                overlap_kind=okind,
                match_tier=e["match_tier"],
                match_probability=e["match_probability"],
                corporate_group_id=e.get("corporate_group_id", ""),
                corporate_group_label=e.get("corporate_group_label", ""),
                has_tr=e["has_tr"],
                has_fts=e["has_fts"],
                has_cordis=e["has_cordis"],
                tr_lobby_mid_eur=e["tr_lobby_mid_eur"],
                fts_annual_avg_eur=e["fts_annual_avg_eur"],
                fts_non_horizon_eur=e["fts_non_horizon_eur"],
                cordis_total_eur=e["cordis_total_eur"],
                cordis_project_count=e["cordis_project_count"],
                community_id=m["community_id"],
                degree=m["degree"],
                betweenness=m["betweenness"],
                pagerank=m["pagerank"],
                shard=shard,
                x=round(math.cos(angle) * radius, 3),
                y=round(math.sin(angle) * radius, 3),
            )
        )

        # Build CorporateGroup Rollup for Inspector
        gid = e.get("corporate_group_id", "")
        grp_raw = groups_by_id.get(gid) if gid else None
        grp_model: CorporateGroupRollup | None = None
        if grp_raw:
            members_summary: list[GroupMemberSummary] = []
            for mid in grp_raw["member_ids"][:20]:
                me = all_entities_by_id.get(mid)
                if not me:
                    continue
                members_summary.append(
                    GroupMemberSummary(
                        id=mid,
                        label=me["name"],
                        country=me["country"],
                        has_tr=me["has_tr"],
                        has_fts=me["has_fts"],
                        has_cordis=me["has_cordis"],
                        tr_lobby_mid_eur=me["tr_lobby_mid_eur"],
                        fts_annual_avg_eur=me["fts_annual_avg_eur"],
                        cordis_total_eur=me["cordis_total_eur"],
                    )
                )
            grp_model = CorporateGroupRollup(
                group_id=grp_raw["group_id"],
                label=grp_raw["label"],
                reason=grp_raw["reason"],
                group_overlap=grp_raw["group_overlap"],
                total_lobby_mid_eur=grp_raw["total_lobby_mid_eur"],
                total_fts_annual_eur=grp_raw["total_fts_annual_eur"],
                total_fts_all_eur=grp_raw["total_fts_all_eur"],
                total_cordis_eur=grp_raw["total_cordis_eur"],
                members=members_summary,
            )

        top_projects = [CordisProjectItem(**p) for p in e["cordis_projects"][:25]]
        clients_models = [
            ClientItem(
                name=c["name"],
                revenue_min_eur=c.get("revenue_min_eur"),
                revenue_max_eur=c.get("revenue_max_eur"),
                revenue_mid_eur=c.get("revenue_mid_eur"),
                proposal=c.get("proposal", ""),
                resolved_entity_id=c.get("resolved_entity_id", ""),
            )
            for c in e["clients"][:40]
        ]

        dossier = OrgDossierModel(
            id=eid,
            label=e["name"],
            acronym=e["acronym"],
            sector=e["sector"],
            country=e["country"],
            city=e["city"],
            domain=e["domain"],
            website=e["website"],
            tr_id=e["tr_id"],
            pic=e["pic"],
            vat=e["vat"],
            ror_id=e["ror_id"],
            lenses=e["lenses"],
            is_broad_umbrella=e["is_broad_umbrella"],
            overlap_kind=okind,
            tr_category=e["tr_category"],
            tr_section=e["tr_section"],
            tr_fin_kind=e["tr_fin_kind"],
            tr_fin_period=e["tr_fin_period"],
            tr_lobby_min_eur=e["tr_lobby_min_eur"],
            tr_lobby_max_eur=e["tr_lobby_max_eur"],
            tr_lobby_mid_eur=e["tr_lobby_mid_eur"],
            tr_eu_grants_eur=e["tr_eu_grants_eur"],
            tr_fte=e["tr_fte"],
            tr_ep_passes=e["tr_ep_passes"],
            tr_interests=e["tr_interests"][:35],
            clients=clients_models,
            fts_years=fts_years,
            fts_total_eur=e["fts_total_eur"],
            fts_annual_avg_eur=e["fts_annual_avg_eur"],
            fts_horizon_eur=e["fts_horizon_eur"],
            fts_non_horizon_eur=e["fts_non_horizon_eur"],
            fts_by_year=e["fts_by_year"],
            fts_top_programmes=[AmountBreakdownItem(**p) for p in e["fts_top_programmes"]],
            fts_top_departments=[AmountBreakdownItem(**d) for d in e["fts_top_departments"]],
            cordis_total_eur=e["cordis_total_eur"],
            cordis_project_count=e["cordis_project_count"],
            cordis_coordinator_count=e["cordis_coordinator_count"],
            cordis_top_projects=top_projects,
            corporate_group=grp_model,
            match_tier=e["match_tier"],
            match_probability=e["match_probability"],
            match_evidences=[MatchEvidenceModel(**ev) for ev in e["match_evidences"]],
        )
        shards_buckets[shard][eid] = dossier

        proj_acronyms = " ".join(p.acronym for p in top_projects[:8] if p.acronym)
        search_entries.append(
            SearchEntryModel(
                id=eid,
                label=e["name"],
                acronym=e["acronym"],
                country=e["country"],
                sector=e["sector"],
                vat=e["vat"],
                pic=e["pic"],
                ror_id=e["ror_id"],
                group=e.get("corporate_group_label", ""),
                lenses=e["lenses"],
                projects=proj_acronyms,
            )
        )

        ranking_items.append(
            RankingItemModel(
                id=eid,
                label=e["name"],
                country=e["country"],
                sector=e["sector"],
                overlap_kind=okind,
                is_broad_umbrella=e["is_broad_umbrella"],
                lenses=e["lenses"],
                tr_lobby_mid_eur=e["tr_lobby_mid_eur"],
                fts_annual_avg_eur=e["fts_annual_avg_eur"],
                cordis_total_eur=e["cordis_total_eur"],
                betweenness=m["betweenness"],
                overlap_score=_overlap_score(e, grp_raw),
            )
        )

    edges_out: list[GraphEdgeModel] = []
    for idx, edge in enumerate(edges):
        edges_out.append(
            GraphEdgeModel(
                id=f"e{idx}",
                source=edge["source"],
                target=edge["target"],
                edge_type=edge["edge_type"],
                weight=round(float(edge.get("weight", 1.0)), 2),
                confidence_tier=edge.get("confidence_tier", "exact"),
                label=edge.get("label", ""),
                evidence=edge.get("evidence", ""),
            )
        )

    graph_core = GraphCoreModel(
        generated_at=generated_at,
        layout_computed=False,
        nodes=nodes_out,
        edges=edges_out,
    )

    ranking_items.sort(key=lambda r: (-r.overlap_score, -(r.tr_lobby_mid_eur + r.cordis_total_eur)))
    rankings = RankingsModel(items=ranking_items)
    search_index = SearchIndexModel(entries=search_entries)

    lens_metas = [
        LensMetaModel(
            id=lid,
            label=lcfg.label,
            short_label=lcfg.short_label,
            color=lcfg.color,
            node_count=lens_node_counts[lid],
            overlap_count=lens_overlap_counts[lid],
        )
        for lid, lcfg in lenses_cfg.lenses.items()
    ]

    meta = MetaModel(
        generated_at=generated_at,
        fts_years=fts_years,
        umbrella_interest_threshold=lenses_cfg.umbrella_interest_threshold,
        node_count=len(nodes_out),
        edge_count=len(edges_out),
        direct_overlap_count=direct_overlap_count,
        group_overlap_count=group_overlap_count,
        shard_count=len(shards_buckets),
        lenses=lens_metas,
        pipeline_stats=pipeline_stats,
    )

    total_gzip_bytes = 0
    total_gzip_bytes += _write_json(output_dir / "graph-core.json", graph_core.model_dump())
    total_gzip_bytes += _write_json(output_dir / "rankings.json", rankings.model_dump())
    total_gzip_bytes += _write_json(output_dir / "search-index.json", search_index.model_dump())
    total_gzip_bytes += _write_json(output_dir / "meta.json", meta.model_dump())

    for shard_id, dossiers_map in sorted(shards_buckets.items()):
        shard_model = OrgShardModel(shard=shard_id, dossiers=dossiers_map)
        total_gzip_bytes += _write_json(orgs_dir / f"{shard_id}.json", shard_model.model_dump())

    return {
        "nodes": len(nodes_out),
        "edges": len(edges_out),
        "direct_overlap": direct_overlap_count,
        "group_overlap": group_overlap_count,
        "shards": len(shards_buckets),
        "total_gzip_mb": round(total_gzip_bytes / (1024 * 1024), 2),
    }
