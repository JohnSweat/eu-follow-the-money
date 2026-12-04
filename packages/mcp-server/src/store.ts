import fs from "node:fs";
import path from "node:path";
import {
  GraphCoreSchema,
  MetaSchema,
  OrgShardSchema,
  RankingsSchema,
  SearchIndexSchema,
  findShortestPath,
  getEgoNeighborhood,
  type ClientItem,
  type CorporateGroupRollup,
  type CordisProjectItem,
  type EdgeType,
  type GraphCore,
  type GraphEdge,
  type GraphNode,
  type MatchEvidence,
  type MatchTier,
  type Meta,
  type OrgDossier,
  type OverlapKind,
  type RankingItem,
  type Rankings,
  type SearchIndex,
  type SectorType,
  type ShortestPathResult,
} from "@eu-ftm/core";

export const ENTITY_NOT_FOUND_MESSAGE = "Organisation nicht im Knowledge Graph gefunden.";

export const MAX_FIND_ENTITY_LIMIT = 30;
export const MAX_EGO_NEIGHBORS = 60;
export const MAX_TOP_OVERLAP_LIMIT = 50;

export interface EntityNotFoundResult {
  found: false;
  entity_id: string;
  message: string;
}

export interface FindEntityResultItem {
  id: string;
  label: string;
  acronym: string;
  country: string;
  sector: SectorType;
  overlap_kind: OverlapKind | "unknown";
  corporate_group: string;
  lenses: string[];
  tr_lobby_mid_eur: number;
  fts_annual_avg_eur: number;
  cordis_total_eur: number;
}

export interface EgoNeighborSummary {
  id: string;
  label: string;
  country: string;
  sector: SectorType;
  overlap_kind: OverlapKind;
  tr_lobby_mid_eur: number;
  cordis_total_eur: number;
}

export interface EgoGraphFoundResult {
  found: true;
  center: GraphNode;
  neighbors: EgoNeighborSummary[];
  edges: GraphEdge[];
  top_projects: CordisProjectItem[];
  top_fts_programmes: Array<{ name: string; amount_eur: number }>;
}

export type EgoGraphResult = EgoGraphFoundResult | EntityNotFoundResult;

export interface InspectMatchFoundResult {
  found: true;
  id: string;
  label: string;
  country: string;
  tr_id: string;
  pic: string;
  vat: string;
  ror_id: string;
  overlap_kind: OverlapKind;
  match_tier: MatchTier;
  match_probability: number;
  evidences: MatchEvidence[];
  time_horizons: {
    tr_last_closed_year: {
      period: string;
      kind: string;
      lobby_min_eur: number | null;
      lobby_max_eur: number | null;
      lobby_mid_eur: number;
      self_declared_eu_grants_eur: number;
    };
    fts_direct_management: {
      years: number[];
      annual_avg_eur: number;
      total_eur: number;
      horizon_eur: number;
      non_horizon_eur: number;
    };
    cordis_horizon_europe_2021_2027: {
      total_ec_contribution_eur: number;
      project_count: number;
      coordinator_count: number;
    };
  };
  corporate_group: CorporateGroupRollup | null;
}

export type InspectMatchResult = InspectMatchFoundResult | EntityNotFoundResult;

export interface RepresentedByConsultancy {
  consultancy_id: string;
  consultancy_label: string;
  evidence: string;
}

export interface ListClientsAndGroupsFoundResult {
  found: true;
  id: string;
  label: string;
  corporate_group: CorporateGroupRollup | null;
  declared_clients: ClientItem[];
  represents_graph_edges: GraphEdge[];
  represented_by_consultancies: RepresentedByConsultancy[];
}

export type ListClientsAndGroupsResult = ListClientsAndGroupsFoundResult | EntityNotFoundResult;

export interface GraphMetaLensSummary {
  id: string;
  label: string;
  short_label: string;
  node_count: number;
  overlap_count: number;
}

export interface GraphMetaSummary {
  version: string;
  generated_at: string;
  fts_years: number[];
  umbrella_interest_threshold: number;
  node_count: number;
  edge_count: number;
  direct_overlap_count: number;
  group_overlap_count: number;
  shard_count: number;
  lenses: GraphMetaLensSummary[];
  pipeline_stats: Record<string, number>;
}

function clampInt(value: number, min: number, max: number, fallback: number): number {
  if (!Number.isFinite(value)) return fallback;
  return Math.min(max, Math.max(min, Math.trunc(value)));
}

export class KnowledgeGraphStore {
  readonly dataDir: string;
  readonly core: GraphCore;
  readonly meta: Meta;
  readonly rankings: Rankings;
  readonly searchIndex: SearchIndex;
  private readonly nodeById = new Map<string, GraphNode>();
  private readonly representsOutBySource = new Map<string, GraphEdge[]>();
  private readonly representsInByTarget = new Map<string, GraphEdge[]>();
  private readonly shardCache = new Map<string, Record<string, OrgDossier>>();

  constructor(dataDir: string) {
    this.dataDir = path.resolve(dataDir);
    this.core = GraphCoreSchema.parse(
      JSON.parse(fs.readFileSync(path.join(this.dataDir, "graph-core.json"), "utf-8")),
    );
    this.meta = MetaSchema.parse(
      JSON.parse(fs.readFileSync(path.join(this.dataDir, "meta.json"), "utf-8")),
    );
    this.rankings = RankingsSchema.parse(
      JSON.parse(fs.readFileSync(path.join(this.dataDir, "rankings.json"), "utf-8")),
    );
    this.searchIndex = SearchIndexSchema.parse(
      JSON.parse(fs.readFileSync(path.join(this.dataDir, "search-index.json"), "utf-8")),
    );
    for (const node of this.core.nodes) {
      this.nodeById.set(node.id, node);
    }
    for (const edge of this.core.edges) {
      if (edge.edge_type !== "REPRESENTS") continue;
      let outEdges = this.representsOutBySource.get(edge.source);
      if (!outEdges) {
        outEdges = [];
        this.representsOutBySource.set(edge.source, outEdges);
      }
      outEdges.push(edge);

      let inEdges = this.representsInByTarget.get(edge.target);
      if (!inEdges) {
        inEdges = [];
        this.representsInByTarget.set(edge.target, inEdges);
      }
      inEdges.push(edge);
    }
  }

  private notFound(entityId: string): EntityNotFoundResult {
    return {
      found: false,
      entity_id: entityId,
      message: ENTITY_NOT_FOUND_MESSAGE,
    };
  }

  private getFinancialSignal(id: string): number {
    const node = this.nodeById.get(id);
    if (!node) return 0;
    return node.tr_lobby_mid_eur + node.cordis_total_eur + node.fts_annual_avg_eur;
  }

  private getDossier(id: string): OrgDossier | null {
    const node = this.nodeById.get(id);
    if (!node) return null;
    let bucket = this.shardCache.get(node.shard);
    if (!bucket) {
      const shardPath = path.join(this.dataDir, "orgs", `${node.shard}.json`);
      if (!fs.existsSync(shardPath)) return null;
      const parsed = OrgShardSchema.parse(JSON.parse(fs.readFileSync(shardPath, "utf-8")));
      bucket = parsed.dossiers;
      this.shardCache.set(node.shard, bucket);
    }
    return bucket[id] ?? null;
  }

  findEntity(query: string, limit = 10): FindEntityResultItem[] {
    const safeLimit = clampInt(limit, 1, MAX_FIND_ENTITY_LIMIT, 10);
    const tokens = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    if (tokens.length === 0) return [];
    const normalizedQuery = tokens.join(" ");

    const scored: Array<{
      score: number;
      financialSignal: number;
      entry: SearchIndex["entries"][number];
    }> = [];

    for (const entry of this.searchIndex.entries) {
      const idLower = entry.id.toLowerCase();
      const vatLower = entry.vat.toLowerCase();
      const picLower = entry.pic.toLowerCase();
      const rorLower = entry.ror_id.toLowerCase();
      const labelLower = entry.label.toLowerCase();
      const acronymLower = entry.acronym.toLowerCase();

      if (
        idLower === normalizedQuery ||
        (vatLower !== "" && vatLower === normalizedQuery) ||
        (picLower !== "" && picLower === normalizedQuery) ||
        (rorLower !== "" && rorLower === normalizedQuery)
      ) {
        scored.push({
          score: 100,
          financialSignal: this.getFinancialSignal(entry.id),
          entry,
        });
        continue;
      }

      if (
        labelLower === normalizedQuery ||
        (acronymLower !== "" && acronymLower === normalizedQuery)
      ) {
        scored.push({
          score: 95,
          financialSignal: this.getFinancialSignal(entry.id),
          entry,
        });
        continue;
      }

      const hay = [
        labelLower,
        acronymLower,
        vatLower,
        picLower,
        rorLower,
        entry.group.toLowerCase(),
        entry.projects.toLowerCase(),
        entry.country.toLowerCase(),
      ].join(" ");

      if (tokens.every((t) => hay.includes(t))) {
        const starts = labelLower.startsWith(normalizedQuery) ? 25 : 0;
        const inLabel = labelLower.includes(normalizedQuery) ? 15 : 0;
        scored.push({
          score: 40 + starts + inLabel,
          financialSignal: this.getFinancialSignal(entry.id),
          entry,
        });
      }
    }

    scored.sort(
      (a, b) =>
        b.score - a.score ||
        b.financialSignal - a.financialSignal ||
        a.entry.label.localeCompare(b.entry.label) ||
        a.entry.id.localeCompare(b.entry.id),
    );

    return scored.slice(0, safeLimit).map(({ entry }) => {
      const node = this.nodeById.get(entry.id);
      return {
        id: entry.id,
        label: entry.label,
        acronym: entry.acronym,
        country: entry.country,
        sector: entry.sector,
        overlap_kind: node?.overlap_kind ?? "unknown",
        corporate_group: entry.group,
        lenses: entry.lenses,
        tr_lobby_mid_eur: node?.tr_lobby_mid_eur ?? 0,
        fts_annual_avg_eur: node?.fts_annual_avg_eur ?? 0,
        cordis_total_eur: node?.cordis_total_eur ?? 0,
      };
    });
  }

  egoGraph(entityId: string, maxNeighbors = 25): EgoGraphResult {
    const normalizedId = entityId.trim();
    if (!normalizedId || !this.nodeById.has(normalizedId)) {
      return this.notFound(entityId);
    }
    const safeMaxNeighbors = clampInt(maxNeighbors, 1, MAX_EGO_NEIGHBORS, 25);
    const ego = getEgoNeighborhood(this.core, normalizedId, safeMaxNeighbors);
    if (!ego.center) {
      return this.notFound(entityId);
    }
    const dossier = this.getDossier(normalizedId);
    return {
      found: true,
      center: ego.center,
      neighbors: ego.neighbors.map((n) => ({
        id: n.id,
        label: n.label,
        country: n.country,
        sector: n.sector,
        overlap_kind: n.overlap_kind,
        tr_lobby_mid_eur: n.tr_lobby_mid_eur,
        cordis_total_eur: n.cordis_total_eur,
      })),
      edges: ego.edges,
      top_projects: dossier?.cordis_top_projects.slice(0, 8) ?? [],
      top_fts_programmes: dossier?.fts_top_programmes.slice(0, 6) ?? [],
    };
  }

  shortestPath(
    sourceId: string,
    targetId: string,
    edgeTypes?: readonly EdgeType[],
  ): ShortestPathResult {
    const normalizedSource = sourceId.trim();
    const normalizedTarget = targetId.trim();
    const allowedEdgeTypes =
      edgeTypes && edgeTypes.length > 0 ? new Set<EdgeType>(edgeTypes) : undefined;
    return findShortestPath(
      this.core,
      normalizedSource,
      normalizedTarget,
      undefined,
      allowedEdgeTypes,
    );
  }

  inspectMatch(entityId: string): InspectMatchResult {
    const normalizedId = entityId.trim();
    const dossier = normalizedId ? this.getDossier(normalizedId) : null;
    if (!dossier) {
      return this.notFound(entityId);
    }
    return {
      found: true,
      id: dossier.id,
      label: dossier.label,
      country: dossier.country,
      tr_id: dossier.tr_id,
      pic: dossier.pic,
      vat: dossier.vat,
      ror_id: dossier.ror_id,
      overlap_kind: dossier.overlap_kind,
      match_tier: dossier.match_tier,
      match_probability: dossier.match_probability,
      evidences: dossier.match_evidences,
      time_horizons: {
        tr_last_closed_year: {
          period: dossier.tr_fin_period,
          kind: dossier.tr_fin_kind,
          lobby_min_eur: dossier.tr_lobby_min_eur,
          lobby_max_eur: dossier.tr_lobby_max_eur,
          lobby_mid_eur: dossier.tr_lobby_mid_eur,
          self_declared_eu_grants_eur: dossier.tr_eu_grants_eur,
        },
        fts_direct_management: {
          years: dossier.fts_years,
          annual_avg_eur: dossier.fts_annual_avg_eur,
          total_eur: dossier.fts_total_eur,
          horizon_eur: dossier.fts_horizon_eur,
          non_horizon_eur: dossier.fts_non_horizon_eur,
        },
        cordis_horizon_europe_2021_2027: {
          total_ec_contribution_eur: dossier.cordis_total_eur,
          project_count: dossier.cordis_project_count,
          coordinator_count: dossier.cordis_coordinator_count,
        },
      },
      corporate_group: dossier.corporate_group,
    };
  }

  topOverlapByLens(lensId?: string, excludeUmbrellas = false, limit = 15): RankingItem[] {
    const safeLimit = clampInt(limit, 1, MAX_TOP_OVERLAP_LIMIT, 15);
    const normalizedLens = lensId?.trim();
    return this.rankings.items
      .filter((item) => {
        if (normalizedLens && !item.lenses.includes(normalizedLens)) return false;
        if (excludeUmbrellas && item.is_broad_umbrella) return false;
        return item.overlap_kind === "direct" || item.overlap_kind === "group";
      })
      .slice(0, safeLimit);
  }

  listClientsAndGroups(entityId: string): ListClientsAndGroupsResult {
    const normalizedId = entityId.trim();
    const dossier = normalizedId ? this.getDossier(normalizedId) : null;
    if (!dossier) {
      return this.notFound(entityId);
    }
    const representsOut = this.representsOutBySource.get(normalizedId) ?? [];
    const representedBy = this.representsInByTarget.get(normalizedId) ?? [];
    return {
      found: true,
      id: dossier.id,
      label: dossier.label,
      corporate_group: dossier.corporate_group,
      declared_clients: dossier.clients,
      represents_graph_edges: [...representsOut],
      represented_by_consultancies: representedBy.map((e) => ({
        consultancy_id: e.source,
        consultancy_label: this.nodeById.get(e.source)?.label ?? e.source,
        evidence: e.evidence,
      })),
    };
  }

  getMetaSummary(): GraphMetaSummary {
    return {
      version: this.meta.version,
      generated_at: this.meta.generated_at,
      fts_years: [...this.meta.fts_years],
      umbrella_interest_threshold: this.meta.umbrella_interest_threshold,
      node_count: this.meta.node_count,
      edge_count: this.meta.edge_count,
      direct_overlap_count: this.meta.direct_overlap_count,
      group_overlap_count: this.meta.group_overlap_count,
      shard_count: this.meta.shard_count,
      lenses: this.meta.lenses.map((lens) => ({
        id: lens.id,
        label: lens.label,
        short_label: lens.short_label,
        node_count: lens.node_count,
        overlap_count: lens.overlap_count,
      })),
      pipeline_stats: { ...this.meta.pipeline_stats },
    };
  }
}
