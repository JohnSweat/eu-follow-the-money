import type { EdgeType, GraphCore, GraphEdge, GraphNode, SectorType } from "./schemas.js";

export const SECTOR_META: Record<
  SectorType,
  { label: string; color: string; bgTint: string }
> = {
  corporate: { label: "Unternehmen", color: "#1D4ED8", bgTint: "#EFF6FF" },
  association: { label: "Wirtschaftsverband", color: "#C2410C", bgTint: "#FFF7ED" },
  ngo: { label: "NGO / Zivilgesellschaft", color: "#047857", bgTint: "#ECFDF5" },
  research: { label: "Forschung & Hochschule", color: "#6D28D9", bgTint: "#F5F3FF" },
  consultancy: { label: "Beratung & Kanzlei", color: "#A16207", bgTint: "#FEFCE8" },
  public_other: { label: "Öffentlich / Sonstige", color: "#475569", bgTint: "#F1F5F9" },
};

export const EDGE_META: Record<EdgeType, { label: string; color: string; reviewColor: string }> = {
  CO_PARTICIPATES: {
    label: "Horizon-Konsortium (≥ 2)",
    color: "#94A3B8",
    reviewColor: "#CBD5E1",
  },
  AFFILIATED_GROUP: {
    label: "Konzernverbund / Tochter",
    color: "#DC2626",
    reviewColor: "#FCA5A5",
  },
  REPRESENTS: {
    label: "Lobby-Mandat (Kat. I → Client)",
    color: "#D97706",
    reviewColor: "#FCD34D",
  },
};

export interface ShortestPathResult {
  found: boolean;
  nodes: GraphNode[];
  edges: GraphEdge[];
  hops: number;
}

function edgeTypePriority(t: EdgeType): number {
  return t === "AFFILIATED_GROUP" ? 0 : t === "REPRESENTS" ? 1 : 2;
}

/**
 * Compute unweighted shortest path (BFS) over evidentiary Org<->Org backbone edges.
 * Supports optional edge-type / visibility filtering and preserves parallel multi-edges.
 */
export function findShortestPath(
  core: GraphCore,
  sourceId: string,
  targetId: string,
  allowedNodeIds?: Set<string>,
  allowedEdgeTypes?: Set<EdgeType>,
): ShortestPathResult {
  if (sourceId === targetId) {
    if (allowedNodeIds && !allowedNodeIds.has(sourceId)) {
      return { found: false, nodes: [], edges: [], hops: -1 };
    }
    const node = core.nodes.find((n) => n.id === sourceId);
    return node
      ? { found: true, nodes: [node], edges: [], hops: 0 }
      : { found: false, nodes: [], edges: [], hops: -1 };
  }

  if (allowedNodeIds && (!allowedNodeIds.has(sourceId) || !allowedNodeIds.has(targetId))) {
    return { found: false, nodes: [], edges: [], hops: -1 };
  }

  const nodeMap = new Map<string, GraphNode>();
  for (const n of core.nodes) {
    nodeMap.set(n.id, n);
  }
  if (!nodeMap.has(sourceId) || !nodeMap.has(targetId)) {
    return { found: false, nodes: [], edges: [], hops: -1 };
  }

  const adj = new Map<string, Array<{ next: string; edge: GraphEdge }>>();
  for (const edge of core.edges) {
    if (allowedEdgeTypes && !allowedEdgeTypes.has(edge.edge_type)) continue;
    if (allowedNodeIds && (!allowedNodeIds.has(edge.source) || !allowedNodeIds.has(edge.target))) {
      continue;
    }
    if (!adj.has(edge.source)) adj.set(edge.source, []);
    if (!adj.has(edge.target)) adj.set(edge.target, []);
    adj.get(edge.source)!.push({ next: edge.target, edge });
    adj.get(edge.target)!.push({ next: edge.source, edge });
  }

  // Deterministic ordering across parallel multi-edges: prioritize corporate/mandate links over consortium links
  for (const list of adj.values()) {
    list.sort((a, b) => {
      const dp = edgeTypePriority(a.edge.edge_type) - edgeTypePriority(b.edge.edge_type);
      if (dp !== 0) return dp;
      return b.edge.weight - a.edge.weight;
    });
  }

  const visited = new Set<string>([sourceId]);
  const prev = new Map<string, { parent: string; edge: GraphEdge }>();
  const queue: string[] = [sourceId];

  let head = 0;
  let reached = false;
  while (head < queue.length) {
    const cur = queue[head++]!;
    if (cur === targetId) {
      reached = true;
      break;
    }
    for (const step of adj.get(cur) ?? []) {
      if (!visited.has(step.next)) {
        visited.add(step.next);
        prev.set(step.next, { parent: cur, edge: step.edge });
        queue.push(step.next);
      }
    }
  }

  if (!reached) {
    return { found: false, nodes: [], edges: [], hops: -1 };
  }

  const pathNodes: GraphNode[] = [];
  const pathEdges: GraphEdge[] = [];
  let cursor = targetId;
  while (cursor !== sourceId) {
    const node = nodeMap.get(cursor);
    if (node) pathNodes.push(node);
    const link = prev.get(cursor);
    if (!link) break;
    pathEdges.push(link.edge);
    cursor = link.parent;
  }
  const startNode = nodeMap.get(sourceId);
  if (startNode) pathNodes.push(startNode);
  pathNodes.reverse();
  pathEdges.reverse();

  return {
    found: true,
    nodes: pathNodes,
    edges: pathEdges,
    hops: pathEdges.length,
  };
}

export function getEgoNeighborhood(
  core: GraphCore,
  centerId: string,
  maxNeighbors = 60,
): { center: GraphNode | null; neighbors: GraphNode[]; edges: GraphEdge[] } {
  const nodeMap = new Map<string, GraphNode>();
  for (const n of core.nodes) nodeMap.set(n.id, n);
  const center = nodeMap.get(centerId) ?? null;
  if (!center) return { center: null, neighbors: [], edges: [] };

  const incident = core.edges.filter((e) => e.source === centerId || e.target === centerId);
  // Prioritize AFFILIATED_GROUP & REPRESENTS first, then highest-weight CO_PARTICIPATES
  incident.sort((a, b) => {
    const dp = edgeTypePriority(a.edge_type) - edgeTypePriority(b.edge_type);
    if (dp !== 0) return dp;
    return b.weight - a.weight;
  });

  const safeMax = Number.isFinite(maxNeighbors) ? Math.max(0, Math.trunc(maxNeighbors)) : 60;
  const keptEdges = incident.slice(0, safeMax);
  const neighborIds = new Set<string>();
  for (const e of keptEdges) {
    const other = e.source === centerId ? e.target : e.source;
    neighborIds.add(other);
  }
  const neighbors: GraphNode[] = [];
  for (const nid of neighborIds) {
    const n = nodeMap.get(nid);
    if (n) neighbors.push(n);
  }
  return { center, neighbors, edges: keptEdges };
}

export function formatEurCompact(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value) || value === 0) return "–";
  const abs = Math.abs(value);
  const sign = value < 0 ? "-" : "";
  if (abs >= 1_000_000_000) return `${sign}€${(abs / 1_000_000_000).toFixed(2).replace(".", ",")} Mrd.`;
  if (abs >= 1_000_000) return `${sign}€${(abs / 1_000_000).toFixed(2).replace(".", ",")} Mio.`;
  if (abs >= 1_000) return `${sign}€${Math.round(abs / 1_000).toLocaleString("de-DE")} Tsd.`;
  return `${sign}€${Math.round(abs).toLocaleString("de-DE")}`;
}

/**
 * Format an optional EUR range (e.g. Transparency Register brackets or client revenue tiers)
 * cleanly in German compact notation without emitting broken "– – €10 Tsd." strings.
 */
export function formatEurRange(
  min: number | null | undefined,
  max: number | null | undefined,
  mid?: number | null,
): string {
  const validMin = min != null && Number.isFinite(min) ? min : null;
  const validMax = max != null && Number.isFinite(max) ? max : null;
  const validMid = mid != null && Number.isFinite(mid) && mid > 0 ? mid : null;

  const hasPosMin = validMin != null && validMin > 0;
  const hasPosMax = validMax != null && validMax > 0;

  if (!hasPosMin && !hasPosMax) {
    return validMid != null ? formatEurCompact(validMid) : "–";
  }
  if (!hasPosMin && hasPosMax) {
    return `< ${formatEurCompact(validMax)}`;
  }
  if (hasPosMin && !hasPosMax) {
    return `≥ ${formatEurCompact(validMin)}`;
  }

  const lo = Math.min(validMin!, validMax!);
  const hi = Math.max(validMin!, validMax!);
  const loFmt = formatEurCompact(lo);
  const hiFmt = formatEurCompact(hi);
  if (lo === hi || loFmt === hiFmt) {
    return loFmt;
  }
  return `${loFmt} – ${hiFmt}`;
}

export const DACH_COUNTRIES = new Set(["DE", "AT", "CH"]);
