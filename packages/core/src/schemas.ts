import { z } from "zod";

export const SectorTypeSchema = z.enum([
  "corporate",
  "association",
  "ngo",
  "research",
  "consultancy",
  "public_other",
]);
export type SectorType = z.infer<typeof SectorTypeSchema>;

export const MatchTierSchema = z.enum(["exact", "high", "review", "none"]);
export type MatchTier = z.infer<typeof MatchTierSchema>;

export const EdgeTypeSchema = z.enum(["CO_PARTICIPATES", "AFFILIATED_GROUP", "REPRESENTS"]);
export type EdgeType = z.infer<typeof EdgeTypeSchema>;

export const OverlapKindSchema = z.enum(["direct", "group", "tr_only", "funding_only"]);
export type OverlapKind = z.infer<typeof OverlapKindSchema>;

export const MatchEvidenceSchema = z.object({
  source_pair: z.string(),
  tier: z.string(),
  rule: z.string(),
  probability: z.number(),
  bayes_weights: z.record(z.number()),
  matched_fields: z.array(z.string()),
  left_id: z.string(),
  right_id: z.string(),
  left_name: z.string(),
  right_name: z.string(),
});
export type MatchEvidence = z.infer<typeof MatchEvidenceSchema>;

export const GraphNodeSchema = z.object({
  id: z.string(),
  label: z.string(),
  acronym: z.string(),
  sector: SectorTypeSchema,
  country: z.string(),
  lenses: z.array(z.string()),
  is_broad_umbrella: z.boolean(),
  overlap_kind: OverlapKindSchema,
  match_tier: MatchTierSchema,
  match_probability: z.number(),
  corporate_group_id: z.string(),
  corporate_group_label: z.string(),
  has_tr: z.boolean(),
  has_fts: z.boolean(),
  has_cordis: z.boolean(),
  tr_lobby_mid_eur: z.number(),
  fts_annual_avg_eur: z.number(),
  fts_non_horizon_eur: z.number(),
  cordis_total_eur: z.number(),
  cordis_project_count: z.number(),
  community_id: z.number(),
  degree: z.number(),
  betweenness: z.number(),
  pagerank: z.number(),
  shard: z.string(),
  x: z.number(),
  y: z.number(),
});
export type GraphNode = z.infer<typeof GraphNodeSchema>;

export const GraphEdgeSchema = z.object({
  id: z.string(),
  source: z.string(),
  target: z.string(),
  edge_type: EdgeTypeSchema,
  weight: z.number(),
  confidence_tier: z.enum(["exact", "high", "review"]),
  label: z.string(),
  evidence: z.string(),
});
export type GraphEdge = z.infer<typeof GraphEdgeSchema>;

export const GraphCoreSchema = z.object({
  version: z.string(),
  generated_at: z.string(),
  layout_computed: z.boolean(),
  nodes: z.array(GraphNodeSchema),
  edges: z.array(GraphEdgeSchema),
});
export type GraphCore = z.infer<typeof GraphCoreSchema>;

export const AmountBreakdownSchema = z.object({
  name: z.string(),
  amount_eur: z.number(),
});

export const CordisProjectItemSchema = z.object({
  project_id: z.string(),
  acronym: z.string(),
  title: z.string(),
  role: z.string(),
  ec_contribution_eur: z.number(),
  start_date: z.string(),
  end_date: z.string(),
  lenses: z.array(z.string()),
});
export type CordisProjectItem = z.infer<typeof CordisProjectItemSchema>;

export const ClientItemSchema = z.object({
  name: z.string(),
  revenue_min_eur: z.number().nullable(),
  revenue_max_eur: z.number().nullable(),
  revenue_mid_eur: z.number().nullable(),
  proposal: z.string(),
  resolved_entity_id: z.string(),
});
export type ClientItem = z.infer<typeof ClientItemSchema>;

export const GroupMemberSummarySchema = z.object({
  id: z.string(),
  label: z.string(),
  country: z.string(),
  has_tr: z.boolean(),
  has_fts: z.boolean(),
  has_cordis: z.boolean(),
  tr_lobby_mid_eur: z.number(),
  fts_annual_avg_eur: z.number(),
  cordis_total_eur: z.number(),
});

export const CorporateGroupRollupSchema = z.object({
  group_id: z.string(),
  label: z.string(),
  reason: z.string(),
  group_overlap: z.boolean(),
  total_lobby_mid_eur: z.number(),
  total_fts_annual_eur: z.number(),
  total_fts_all_eur: z.number(),
  total_cordis_eur: z.number(),
  members: z.array(GroupMemberSummarySchema),
});
export type CorporateGroupRollup = z.infer<typeof CorporateGroupRollupSchema>;

export const OrgDossierSchema = z.object({
  id: z.string(),
  label: z.string(),
  acronym: z.string(),
  sector: SectorTypeSchema,
  country: z.string(),
  city: z.string(),
  domain: z.string(),
  website: z.string(),
  tr_id: z.string(),
  pic: z.string(),
  vat: z.string(),
  ror_id: z.string(),
  lenses: z.array(z.string()),
  is_broad_umbrella: z.boolean(),
  overlap_kind: OverlapKindSchema,
  tr_category: z.string(),
  tr_section: z.string(),
  tr_fin_kind: z.string(),
  tr_fin_period: z.string(),
  tr_lobby_min_eur: z.number().nullable(),
  tr_lobby_max_eur: z.number().nullable(),
  tr_lobby_mid_eur: z.number(),
  tr_eu_grants_eur: z.number(),
  tr_fte: z.number(),
  tr_ep_passes: z.number(),
  tr_interests: z.array(z.string()),
  clients: z.array(ClientItemSchema),
  fts_years: z.array(z.number()),
  fts_total_eur: z.number(),
  fts_annual_avg_eur: z.number(),
  fts_horizon_eur: z.number(),
  fts_non_horizon_eur: z.number(),
  fts_by_year: z.record(z.number()),
  fts_top_programmes: z.array(AmountBreakdownSchema),
  fts_top_departments: z.array(AmountBreakdownSchema),
  cordis_total_eur: z.number(),
  cordis_project_count: z.number(),
  cordis_coordinator_count: z.number(),
  cordis_top_projects: z.array(CordisProjectItemSchema),
  corporate_group: CorporateGroupRollupSchema.nullable(),
  match_tier: MatchTierSchema,
  match_probability: z.number(),
  match_evidences: z.array(MatchEvidenceSchema),
});
export type OrgDossier = z.infer<typeof OrgDossierSchema>;

export const OrgShardSchema = z.object({
  shard: z.string(),
  dossiers: z.record(OrgDossierSchema),
});
export type OrgShard = z.infer<typeof OrgShardSchema>;

export const SearchEntrySchema = z.object({
  id: z.string(),
  label: z.string(),
  acronym: z.string(),
  country: z.string(),
  sector: SectorTypeSchema,
  vat: z.string(),
  pic: z.string(),
  ror_id: z.string(),
  group: z.string(),
  lenses: z.array(z.string()),
  projects: z.string(),
});
export type SearchEntry = z.infer<typeof SearchEntrySchema>;

export const SearchIndexSchema = z.object({
  version: z.string(),
  entries: z.array(SearchEntrySchema),
});
export type SearchIndex = z.infer<typeof SearchIndexSchema>;

export const RankingItemSchema = z.object({
  id: z.string(),
  label: z.string(),
  country: z.string(),
  sector: SectorTypeSchema,
  overlap_kind: OverlapKindSchema,
  is_broad_umbrella: z.boolean(),
  lenses: z.array(z.string()),
  tr_lobby_mid_eur: z.number(),
  fts_annual_avg_eur: z.number(),
  cordis_total_eur: z.number(),
  betweenness: z.number(),
  overlap_score: z.number(),
});
export type RankingItem = z.infer<typeof RankingItemSchema>;

export const RankingsSchema = z.object({
  version: z.string(),
  items: z.array(RankingItemSchema),
});
export type Rankings = z.infer<typeof RankingsSchema>;

export const LensMetaSchema = z.object({
  id: z.string(),
  label: z.string(),
  short_label: z.string(),
  color: z.string(),
  node_count: z.number(),
  overlap_count: z.number(),
});
export type LensMeta = z.infer<typeof LensMetaSchema>;

export const MetaSchema = z.object({
  version: z.string(),
  generated_at: z.string(),
  fts_years: z.array(z.number()),
  umbrella_interest_threshold: z.number(),
  node_count: z.number(),
  edge_count: z.number(),
  direct_overlap_count: z.number(),
  group_overlap_count: z.number(),
  shard_count: z.number(),
  lenses: z.array(LensMetaSchema),
  pipeline_stats: z.record(z.number()),
});
export type Meta = z.infer<typeof MetaSchema>;
