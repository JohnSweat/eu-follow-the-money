"""Live exported artifact & JSON Schema contract integrity tests.

Validates the actual static artifacts in ``apps/web/public/data/`` and JSON Schemas
in ``schemas/`` against the canonical Pydantic v2 models, referential integrity rules,
ForceAtlas2 layout sanity, and domain data-quality invariants.
"""

from __future__ import annotations

import gzip
import json
import math
from collections import Counter
from pathlib import Path

import pytest

from ftm_pipeline.export.models import (
    GraphCoreModel,
    MetaModel,
    OrgShardModel,
    RankingsModel,
    SearchIndexModel,
)
from ftm_pipeline.resolution.normalize import normalize_name

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "apps" / "web" / "public" / "data"
SCHEMAS_DIR = REPO_ROOT / "schemas"
GRAPH_CORE_PATH = DATA_DIR / "graph-core.json"

MAX_GZIPPED_BUNDLE_BYTES = 8 * 1024 * 1024  # 8.0 MiB

EXPECTED_SCHEMA_MODELS = {
    "graph-core.schema.json": GraphCoreModel,
    "meta.schema.json": MetaModel,
    "org-shard.schema.json": OrgShardModel,
    "rankings.schema.json": RankingsModel,
    "search-index.schema.json": SearchIndexModel,
}

requires_live_artifacts = pytest.mark.skipif(
    not GRAPH_CORE_PATH.exists(),
    reason=f"Live exported artifacts not found at {GRAPH_CORE_PATH}",
)


@pytest.fixture(scope="module")
def meta_model() -> MetaModel:
    return MetaModel.model_validate_json((DATA_DIR / "meta.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def graph_core_model() -> GraphCoreModel:
    return GraphCoreModel.model_validate_json(GRAPH_CORE_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def rankings_model() -> RankingsModel:
    return RankingsModel.model_validate_json((DATA_DIR / "rankings.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def search_index_model() -> SearchIndexModel:
    return SearchIndexModel.model_validate_json((DATA_DIR / "search-index.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def org_shards() -> dict[str, OrgShardModel]:
    shard_paths = sorted((DATA_DIR / "orgs").glob("shard-*.json"))
    assert shard_paths, f"No org shard files found in {DATA_DIR / 'orgs'}"
    shards: dict[str, OrgShardModel] = {}
    for path in shard_paths:
        model = OrgShardModel.model_validate_json(path.read_text(encoding="utf-8"))
        assert model.shard == path.stem, f"Shard filename {path.name} does not match payload shard {model.shard!r}"
        shards[model.shard] = model
    return shards


def test_all_five_json_schemas_exist_and_match_pydantic_models() -> None:
    """All 5 schema files exist in schemas/, are valid JSON Schema objects, and stay in sync with Pydantic."""
    for filename, model_cls in EXPECTED_SCHEMA_MODELS.items():
        schema_path = SCHEMAS_DIR / filename
        assert schema_path.exists(), f"Missing JSON Schema file: {schema_path}"
        parsed = json.loads(schema_path.read_text(encoding="utf-8"))
        assert isinstance(parsed, dict), f"{filename} must be a JSON object"
        assert parsed.get("type") == "object", f"{filename} root schema must have type='object'"
        assert isinstance(parsed.get("title"), str) and parsed["title"], f"{filename} missing non-empty title"
        assert isinstance(parsed.get("properties"), dict) and parsed["properties"], f"{filename} missing properties"
        assert parsed == model_cls.model_json_schema(), (
            f"Schema drift detected in {filename}: run `uv run ftm-pipeline emit-schemas --schemas schemas`"
        )


@requires_live_artifacts
def test_live_artifacts_validate_against_pydantic_v2_models(
    meta_model: MetaModel,
    graph_core_model: GraphCoreModel,
    rankings_model: RankingsModel,
    search_index_model: SearchIndexModel,
    org_shards: dict[str, OrgShardModel],
) -> None:
    """graph-core.json, meta.json, rankings.json, search-index.json, and ALL orgs/shard-*.json validate cleanly."""
    assert isinstance(meta_model, MetaModel)
    assert isinstance(graph_core_model, GraphCoreModel)
    assert isinstance(rankings_model, RankingsModel)
    assert isinstance(search_index_model, SearchIndexModel)

    assert len(graph_core_model.nodes) > 0
    assert len(graph_core_model.edges) > 0
    assert len(rankings_model.items) > 0
    assert len(search_index_model.entries) > 0
    assert len(org_shards) > 0
    assert all(isinstance(shard, OrgShardModel) for shard in org_shards.values())


@requires_live_artifacts
def test_referential_integrity_across_meta_core_edges_shards_and_indexes(
    meta_model: MetaModel,
    graph_core_model: GraphCoreModel,
    rankings_model: RankingsModel,
    search_index_model: SearchIndexModel,
    org_shards: dict[str, OrgShardModel],
) -> None:
    """Verify counts, layout_computed, 100% edge endpoints, 100% shard membership, and index alignment."""
    nodes = graph_core_model.nodes
    edges = graph_core_model.edges

    assert meta_model.node_count == len(nodes)
    assert meta_model.edge_count == len(edges)
    assert meta_model.shard_count == len(org_shards)
    assert graph_core_model.layout_computed is True

    # Unique node & edge IDs
    node_ids = [n.id for n in nodes]
    node_id_set = set(node_ids)
    assert len(node_id_set) == len(node_ids), "Duplicate node IDs found in graph-core.json"

    edge_ids = [e.id for e in edges]
    assert len(set(edge_ids)) == len(edge_ids), "Duplicate edge IDs found in graph-core.json"

    # 100% of edge endpoints exist in nodes and no self-loops
    missing_sources = [e.source for e in edges if e.source not in node_id_set]
    missing_targets = [e.target for e in edges if e.target not in node_id_set]
    self_loops = [e.id for e in edges if e.source == e.target]
    assert not missing_sources, f"Edges with missing source nodes: {missing_sources[:10]}"
    assert not missing_targets, f"Edges with missing target nodes: {missing_targets[:10]}"
    assert not self_loops, f"Self-loop edges found: {self_loops[:10]}"

    # 100% of node.shard files exist and contain node.id; no orphan dossiers
    for node in nodes:
        assert node.shard in org_shards, f"Node {node.id} references missing shard {node.shard}"
        assert node.id in org_shards[node.shard].dossiers, (
            f"Node {node.id} missing from referenced shard {node.shard}"
        )

    all_dossier_ids = {did for shard in org_shards.values() for did in shard.dossiers}
    assert all_dossier_ids == node_id_set, "Mismatch between org shard dossier IDs and graph-core node IDs"

    # Rankings and search index cover exact same entity set
    assert {r.id for r in rankings_model.items} == node_id_set
    assert {s.id for s in search_index_model.entries} == node_id_set

    # Meta overlap and lens counts match graph-core
    assert meta_model.direct_overlap_count == sum(1 for n in nodes if n.overlap_kind == "direct")
    assert meta_model.group_overlap_count == sum(1 for n in nodes if n.overlap_kind == "group")
    for lens in meta_model.lenses:
        actual_nodes = sum(1 for n in nodes if lens.id in n.lenses)
        actual_overlap = sum(
            1 for n in nodes if lens.id in n.lenses and n.overlap_kind in ("direct", "group")
        )
        assert lens.node_count == actual_nodes, f"Lens {lens.id} node_count mismatch"
        assert lens.overlap_count == actual_overlap, f"Lens {lens.id} overlap_count mismatch"


@requires_live_artifacts
def test_layout_coordinates_are_finite_and_non_degenerate(graph_core_model: GraphCoreModel) -> None:
    """Every node has finite x/y coordinates (no NaN/Inf) with non-degenerate layout spread."""
    bad_coords = [
        (n.id, n.x, n.y)
        for n in graph_core_model.nodes
        if not (math.isfinite(n.x) and math.isfinite(n.y))
    ]
    assert not bad_coords, f"Non-finite coordinates detected: {bad_coords[:10]}"

    xs = [n.x for n in graph_core_model.nodes]
    ys = [n.y for n in graph_core_model.nodes]
    assert (max(xs) - min(xs)) > 10.0, "Degenerate x-coordinate spread"
    assert (max(ys) - min(ys)) > 10.0, "Degenerate y-coordinate spread"


@requires_live_artifacts
def test_zero_duplicate_normalized_name_country_buckets(graph_core_model: GraphCoreModel) -> None:
    """No duplicate (norm_name, country) legal entity buckets exist in graph-core.json."""
    buckets = Counter(
        (normalize_name(n.label), n.country)
        for n in graph_core_model.nodes
        if normalize_name(n.label)
    )
    duplicates = {k: v for k, v in buckets.items() if v > 1}
    assert not duplicates, f"Duplicate (norm_name, country) buckets in core.nodes: {list(duplicates.items())[:10]}"


@requires_live_artifacts
def test_ngo_total_budget_dossiers_never_have_nonzero_lobby_mid_eur(
    graph_core_model: GraphCoreModel,
    org_shards: dict[str, OrgShardModel],
) -> None:
    """Section III ngo_total_budget dossiers must strictly have tr_lobby_mid_eur == 0.0."""
    node_by_id = {n.id: n for n in graph_core_model.nodes}
    offending_dossiers: list[tuple[str, str, float]] = []
    offending_nodes: list[tuple[str, str, float]] = []

    for shard in org_shards.values():
        for dossier in shard.dossiers.values():
            if dossier.tr_fin_kind == "ngo_total_budget":
                if dossier.tr_lobby_mid_eur != 0.0:
                    offending_dossiers.append((dossier.id, dossier.label, dossier.tr_lobby_mid_eur))
                node = node_by_id.get(dossier.id)
                if node is not None and node.tr_lobby_mid_eur != 0.0:
                    offending_nodes.append((node.id, node.label, node.tr_lobby_mid_eur))

    assert not offending_dossiers, (
        f"ngo_total_budget dossiers with non-zero tr_lobby_mid_eur: {offending_dossiers[:10]}"
    )
    assert not offending_nodes, (
        f"Graph nodes for ngo_total_budget dossiers with non-zero tr_lobby_mid_eur: {offending_nodes[:10]}"
    )


@requires_live_artifacts
def test_total_gzipped_bundle_size_under_8mb() -> None:
    """Total gzipped JSON payload under apps/web/public/data/ stays strictly below 8.0 MiB."""
    json_files = sorted(DATA_DIR.rglob("*.json"))
    assert json_files, f"No JSON artifacts found under {DATA_DIR}"
    total_gzipped = sum(len(gzip.compress(path.read_bytes())) for path in json_files)
    assert total_gzipped < MAX_GZIPPED_BUNDLE_BYTES, (
        f"Total gzipped data bundle size {total_gzipped / (1024 * 1024):.2f} MiB exceeds 8.0 MiB budget"
    )


@requires_live_artifacts
def test_airbus_and_samsung_groups_present_with_group_overlap(
    org_shards: dict[str, OrgShardModel],
) -> None:
    """Airbus SE and Samsung Group must both be present in exported artifacts with group_overlap == True."""
    found_groups: dict[str, list[bool]] = {"Airbus SE": [], "Samsung Group": []}

    for shard in org_shards.values():
        for dossier in shard.dossiers.values():
            grp = dossier.corporate_group
            if grp is None:
                continue
            if grp.label in found_groups:
                found_groups[grp.label].append(grp.group_overlap)
                assert grp.total_lobby_mid_eur > 0, f"{grp.label} should have >0 group lobbying"
                assert (grp.total_cordis_eur + grp.total_fts_all_eur) > 0, (
                    f"{grp.label} should have >0 group EU funding"
                )

    for group_label, overlap_flags in found_groups.items():
        assert overlap_flags, f"Expected corporate group {group_label!r} not found in exported dossiers"
        assert all(overlap_flags), f"Expected group_overlap == True for all {group_label!r} dossiers"


@requires_live_artifacts
def test_backbone_edge_invariants(graph_core_model: GraphCoreModel) -> None:
    """CO_PARTICIPATES edges obey >= 2 shared projects threshold and all 3 edge types exist."""
    edge_types = {e.edge_type for e in graph_core_model.edges}
    assert edge_types == {"CO_PARTICIPATES", "AFFILIATED_GROUP", "REPRESENTS"}

    copart_weights = [e.weight for e in graph_core_model.edges if e.edge_type == "CO_PARTICIPATES"]
    assert copart_weights, "Expected CO_PARTICIPATES edges in live graph"
    assert min(copart_weights) >= 2.0, f"Found CO_PARTICIPATES edge below threshold 2: {min(copart_weights)}"
