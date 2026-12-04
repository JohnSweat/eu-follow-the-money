"""Pydantic v2 contract models — Single Source of Truth for Python pipeline, JSON Schemas, TS core, web, and MCP."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


SectorType = Literal["corporate", "association", "ngo", "research", "consultancy", "public_other"]
MatchTier = Literal["exact", "high", "review", "none"]
EdgeType = Literal["CO_PARTICIPATES", "AFFILIATED_GROUP", "REPRESENTS"]
OverlapKind = Literal["direct", "group", "tr_only", "funding_only"]


class MatchEvidenceModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_pair: str
    tier: str
    rule: str
    probability: float
    bayes_weights: dict[str, float] = Field(default_factory=dict)
    matched_fields: list[str] = Field(default_factory=list)
    left_id: str = ""
    right_id: str = ""
    left_name: str = ""
    right_name: str = ""


class GraphNodeModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    acronym: str = ""
    sector: SectorType
    country: str = ""
    lenses: list[str] = Field(default_factory=list)
    is_broad_umbrella: bool = False
    overlap_kind: OverlapKind
    match_tier: MatchTier = "none"
    match_probability: float = 0.0
    corporate_group_id: str = ""
    corporate_group_label: str = ""
    has_tr: bool = False
    has_fts: bool = False
    has_cordis: bool = False
    tr_lobby_mid_eur: float = 0.0
    fts_annual_avg_eur: float = 0.0
    fts_non_horizon_eur: float = 0.0
    cordis_total_eur: float = 0.0
    cordis_project_count: int = 0
    community_id: int = 0
    degree: int = 0
    betweenness: float = 0.0
    pagerank: float = 0.0
    shard: str
    x: float = 0.0
    y: float = 0.0


class GraphEdgeModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    source: str
    target: str
    edge_type: EdgeType
    weight: float = 1.0
    confidence_tier: Literal["exact", "high", "review"] = "exact"
    label: str = ""
    evidence: str = ""


class GraphCoreModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str = "3.0"
    generated_at: str
    layout_computed: bool = False
    nodes: list[GraphNodeModel]
    edges: list[GraphEdgeModel]


class AmountBreakdownItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    amount_eur: float


class CordisProjectItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str
    acronym: str = ""
    title: str
    role: str
    ec_contribution_eur: float
    start_date: str = ""
    end_date: str = ""
    lenses: list[str] = Field(default_factory=list)


class ClientItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    revenue_min_eur: float | None = None
    revenue_max_eur: float | None = None
    revenue_mid_eur: float | None = None
    proposal: str = ""
    resolved_entity_id: str = ""


class GroupMemberSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    country: str = ""
    has_tr: bool = False
    has_fts: bool = False
    has_cordis: bool = False
    tr_lobby_mid_eur: float = 0.0
    fts_annual_avg_eur: float = 0.0
    cordis_total_eur: float = 0.0


class CorporateGroupRollup(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group_id: str
    label: str
    reason: str
    group_overlap: bool
    total_lobby_mid_eur: float
    total_fts_annual_eur: float
    total_fts_all_eur: float
    total_cordis_eur: float
    members: list[GroupMemberSummary]


class OrgDossierModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    acronym: str = ""
    sector: SectorType
    country: str = ""
    city: str = ""
    domain: str = ""
    website: str = ""
    tr_id: str = ""
    pic: str = ""
    vat: str = ""
    ror_id: str = ""
    lenses: list[str] = Field(default_factory=list)
    is_broad_umbrella: bool = False
    overlap_kind: OverlapKind
    # Time Horizon 1: Transparency Register (last closed financial year)
    tr_category: str = ""
    tr_section: str = ""
    tr_fin_kind: str = ""
    tr_fin_period: str = ""
    tr_lobby_min_eur: float | None = None
    tr_lobby_max_eur: float | None = None
    tr_lobby_mid_eur: float = 0.0
    tr_eu_grants_eur: float = 0.0
    tr_fte: float = 0.0
    tr_ep_passes: int = 0
    tr_interests: list[str] = Field(default_factory=list)
    clients: list[ClientItem] = Field(default_factory=list)
    # Time Horizon 2: FTS (2021-2025 annual & cumulative, split Horizon vs non-Horizon)
    fts_years: list[int] = Field(default_factory=list)
    fts_total_eur: float = 0.0
    fts_annual_avg_eur: float = 0.0
    fts_horizon_eur: float = 0.0
    fts_non_horizon_eur: float = 0.0
    fts_by_year: dict[str, float] = Field(default_factory=dict)
    fts_top_programmes: list[AmountBreakdownItem] = Field(default_factory=list)
    fts_top_departments: list[AmountBreakdownItem] = Field(default_factory=list)
    # Time Horizon 3: CORDIS Horizon Europe (2021-2027 project duration grants)
    cordis_total_eur: float = 0.0
    cordis_project_count: int = 0
    cordis_coordinator_count: int = 0
    cordis_top_projects: list[CordisProjectItem] = Field(default_factory=list)
    # Level 2 Corporate Group Rollup
    corporate_group: CorporateGroupRollup | None = None
    # Match Audit Trail
    match_tier: MatchTier = "none"
    match_probability: float = 0.0
    match_evidences: list[MatchEvidenceModel] = Field(default_factory=list)


class OrgShardModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shard: str
    dossiers: dict[str, OrgDossierModel]


class SearchEntryModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    acronym: str = ""
    country: str = ""
    sector: SectorType
    vat: str = ""
    pic: str = ""
    ror_id: str = ""
    group: str = ""
    lenses: list[str] = Field(default_factory=list)
    projects: str = ""


class SearchIndexModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str = "3.0"
    entries: list[SearchEntryModel]


class RankingItemModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    country: str = ""
    sector: SectorType
    overlap_kind: OverlapKind
    is_broad_umbrella: bool = False
    lenses: list[str] = Field(default_factory=list)
    tr_lobby_mid_eur: float = 0.0
    fts_annual_avg_eur: float = 0.0
    cordis_total_eur: float = 0.0
    betweenness: float = 0.0
    overlap_score: float = 0.0


class RankingsModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str = "3.0"
    items: list[RankingItemModel]


class LensMetaModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    short_label: str
    color: str
    node_count: int
    overlap_count: int


class MetaModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str = "3.0"
    generated_at: str
    fts_years: list[int]
    umbrella_interest_threshold: int
    node_count: int
    edge_count: int
    direct_overlap_count: int
    group_overlap_count: int
    shard_count: int
    lenses: list[LensMetaModel]
    pipeline_stats: dict[str, int] = Field(default_factory=dict)
