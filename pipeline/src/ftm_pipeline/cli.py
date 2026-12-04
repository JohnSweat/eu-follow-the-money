"""CLI entrypoint for the eu-follow-the-money zero-AI pipeline."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from ftm_pipeline.config_loader import load_overrides, load_policy_lenses
from ftm_pipeline.export.emit_schemas import emit_json_schemas
from ftm_pipeline.export.export_json import export_static_artifacts
from ftm_pipeline.graph.analytics import compute_graph_analytics
from ftm_pipeline.graph.build_graph import build_backbone_edges, select_core_entities
from ftm_pipeline.ingest.cordis_zip import download_cordis_zip, parse_cordis_zip
from ftm_pipeline.ingest.fts_xlsx import FTS_YEARS, ingest_fts
from ftm_pipeline.ingest.ror_dump import download_ror_dump, load_ror_index
from ftm_pipeline.ingest.tr_xml import download_tr_xml, parse_tr_xml
from ftm_pipeline.resolution.group_edges import assign_corporate_groups_and_edges
from ftm_pipeline.resolution.normalize import TokenIdfScorer
from ftm_pipeline.resolution.splink_linker import link_tr_to_recipient_pool
from ftm_pipeline.resolution.vat_bridge import build_recipient_pool

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("ftm_pipeline")


def run_pipeline(
    cache_dir: Path,
    output_dir: Path,
    schemas_dir: Path,
    force_download: bool = False,
    max_nodes: int = 3200,
) -> dict[str, object]:
    raw_dir = cache_dir / "raw"
    parquet_dir = cache_dir / "parquet"
    lenses_cfg = load_policy_lenses()
    overrides = load_overrides()

    logger.info("1/6 Emitting JSON Schemas to %s", schemas_dir)
    emit_json_schemas(schemas_dir)

    logger.info("2/6 Ingesting EU Open Data & ROR bulk dump (cache=%s)", cache_dir)
    tr_path = download_tr_xml(raw_dir / "tr_latest.xml", force=force_download)
    cordis_path = download_cordis_zip(raw_dir / "cordis_horizon.zip", force=force_download)
    ror_path = download_ror_dump(raw_dir / "ror_latest.zip", force=force_download)

    tr_orgs = parse_tr_xml(tr_path, lenses_cfg)
    logger.info("  TR parsed: %d orgs", len(tr_orgs))

    cordis_projects, cordis_orgs = parse_cordis_zip(cordis_path, lenses_cfg)
    logger.info("  CORDIS parsed: %d projects, %d unique PICs", len(cordis_projects), len(cordis_orgs))

    fts_records, fts_years = ingest_fts(
        raw_dir,
        parquet_dir,
        lenses_cfg,
        years=FTS_YEARS,
        force_refresh_latest=force_download,
    )
    logger.info("  FTS parsed: %d unique beneficiaries across years %s", len(fts_records), fts_years)

    ror_index = load_ror_index(ror_path)
    logger.info("  ROR v2 index loaded: %d active orgs", len(ror_index.by_id))

    logger.info("3/6 Building IDF token corpus & Stage 1 FTS <-> CORDIS VAT/Splink bridge")
    corpus_names = (
        [o["norm_name"] for o in tr_orgs]
        + [o["norm_name"] for o in cordis_orgs.values()]
        + [r["norm_name"] for r in fts_records]
    )
    idf_scorer = TokenIdfScorer(corpus_names)

    recipient_pool, s1_stats = build_recipient_pool(fts_records, cordis_orgs, cordis_projects, overrides, idf_scorer)
    logger.info("  Stage 1 stats: %s", s1_stats)

    logger.info("4/6 Stage 2 TR <-> Recipient Pool IDF/Fellegi-Sunter + ROR linkage")
    entities, s2_stats = link_tr_to_recipient_pool(
        tr_orgs,
        recipient_pool,
        ror_index,
        overrides,
        idf_scorer,
        review_csv_path=cache_dir / "review_queue.csv",
    )
    logger.info("  Stage 2 stats: %s", s2_stats)

    logger.info("5/6 Stage 3 CorporateGroup (AFFILIATED_GROUP) & strict REPRESENTS edges")
    groups_by_id, affiliated_edges, represents_edges = assign_corporate_groups_and_edges(entities, ror_index, overrides)
    group_overlap_groups = sum(1 for g in groups_by_id.values() if g["group_overlap"])
    logger.info(
        "  Corporate groups: %d (%d with TR+Funding overlap), affiliated_edges=%d, represents_edges=%d",
        len(groups_by_id),
        group_overlap_groups,
        len(affiliated_edges),
        len(represents_edges),
    )

    logger.info("6/6 Building hairball-free backbone graph, Leiden analytics & exporting JSON artifacts")
    core_entities = select_core_entities(entities, groups_by_id, represents_edges, lenses_cfg, max_nodes=max_nodes)
    edges = build_backbone_edges(core_entities, cordis_projects, affiliated_edges, represents_edges)
    analytics = compute_graph_analytics(core_entities, edges)

    all_by_id = {e["entity_id"]: e for e in entities}
    pipeline_stats = {
        "tr_orgs_total": len(tr_orgs),
        "cordis_projects_total": len(cordis_projects),
        "cordis_orgs_total": len(cordis_orgs),
        "fts_beneficiaries_total": len(fts_records),
        "ror_orgs_total": len(ror_index.by_id),
        "fts_cordis_exact_vat": s1_stats["matched_exact_vat"],
        "fts_cordis_splink_high": s1_stats["matched_splink_high"],
        "tr_pool_exact": s2_stats["matched_exact"],
        "tr_pool_high": s2_stats["matched_high"],
        "tr_pool_review": s2_stats["matched_review"],
        "corporate_groups_overlap": group_overlap_groups,
        "affiliated_edges_core": sum(1 for e in edges if e["edge_type"] == "AFFILIATED_GROUP"),
        "represents_edges_core": sum(1 for e in edges if e["edge_type"] == "REPRESENTS"),
        "copart_edges_core": sum(1 for e in edges if e["edge_type"] == "CO_PARTICIPATES"),
    }

    summary = export_static_artifacts(
        output_dir=output_dir,
        core_entities=core_entities,
        edges=edges,
        analytics=analytics,
        groups_by_id=groups_by_id,
        all_entities_by_id=all_by_id,
        lenses_cfg=lenses_cfg,
        fts_years=fts_years,
        pipeline_stats=pipeline_stats,
    )
    logger.info("Pipeline complete: %s", summary)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="eu-follow-the-money zero-AI pipeline")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="Run full ingest, entity resolution, graph analytics, and JSON export")
    p_run.add_argument("--cache", type=Path, default=Path("pipeline/.cache"))
    p_run.add_argument("--output", type=Path, default=Path("apps/web/public/data"))
    p_run.add_argument("--schemas", type=Path, default=Path("schemas"))
    p_run.add_argument("--force-download", action="store_true")
    p_run.add_argument("--max-nodes", type=int, default=3200)

    p_schemas = sub.add_parser("emit-schemas", help="Only emit JSON Schemas from Pydantic models")
    p_schemas.add_argument("--schemas", type=Path, default=Path("schemas"))

    args = parser.parse_args()
    if args.cmd == "emit-schemas":
        paths = emit_json_schemas(args.schemas)
        logger.info("Emitted %d schemas: %s", len(paths), [p.name for p in paths])
    elif args.cmd == "run":
        run_pipeline(
            cache_dir=args.cache,
            output_dir=args.output,
            schemas_dir=args.schemas,
            force_download=args.force_download,
            max_nodes=args.max_nodes,
        )


if __name__ == "__main__":
    main()
