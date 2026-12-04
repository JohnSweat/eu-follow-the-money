import { useEffect, useImperativeHandle, useMemo, useRef, forwardRef } from "react";
import Graph from "graphology";
import Sigma from "sigma";
import {
  DACH_COUNTRIES,
  EDGE_META,
  SECTOR_META,
  type GraphCore,
  type GraphEdge,
  type GraphNode,
  type OrgDossier,
  type ShortestPathResult,
} from "@eu-ftm/core";

export type SizeMetric = "lobby" | "fts" | "cordis" | "betweenness";
export type FocusPreset = "all" | "overlap" | "represents" | "groups" | "dach";

export interface GraphCanvasHandle {
  flyToNode: (nodeId: string) => void;
  zoomIn: () => void;
  zoomOut: () => void;
  resetCamera: () => void;
}

interface GraphCanvasProps {
  core: GraphCore;
  activeLenses: Set<string>;
  preset: FocusPreset;
  sizeMetric: SizeMetric;
  excludeUmbrellas: boolean;
  showReviewMatches: boolean;
  selectedId: string | null;
  selectedDossier: OrgDossier | null;
  egoMode: boolean;
  pathResult: ShortestPathResult | null;
  onSelectNode: (id: string | null) => void;
  onVisibleCountsChange: (counts: { visibleNodes: number; visibleEdges: number }) => void;
}

const MIN_NODE_SIZE = 2.4;
const MAX_NODE_SIZE = 8.2;

function computeNodeSize(node: GraphNode, metric: SizeMetric): number {
  let raw = 0;
  if (metric === "lobby") raw = node.tr_lobby_mid_eur;
  else if (metric === "fts") raw = node.fts_annual_avg_eur;
  else if (metric === "cordis") raw = node.cordis_total_eur;
  else raw = node.betweenness * 1_000_000;

  if (raw <= 0) return MIN_NODE_SIZE;

  // Normalized logarithmic ramp spanning the graceful editorial range [2.4, 8.2]
  const norm =
    metric === "betweenness"
      ? Math.max(0, Math.min(1, (Math.log10(raw + 1) - 1.0) / 5.0))
      : Math.max(0, Math.min(1, (Math.log10(raw + 1) - 2.5) / 6.8));
  const exponent = metric === "betweenness" ? 1.2 : 1.35;
  const scaled = MIN_NODE_SIZE + Math.pow(norm, exponent) * (MAX_NODE_SIZE - MIN_NODE_SIZE);
  return Math.max(MIN_NODE_SIZE, Math.min(MAX_NODE_SIZE, scaled));
}

function getEdgeStyle(edge: GraphEdge): { color: string; size: number; zIndex: number } {
  const isReview = edge.confidence_tier === "review";
  if (edge.edge_type === "AFFILIATED_GROUP") {
    return {
      color: isReview ? EDGE_META.AFFILIATED_GROUP.reviewColor : "#DC2626",
      size: 1.8,
      zIndex: 3,
    };
  }
  if (edge.edge_type === "REPRESENTS") {
    return {
      color: isReview ? EDGE_META.REPRESENTS.reviewColor : "#D97706",
      size: 1.6,
      zIndex: 2,
    };
  }
  return {
    color: isReview ? "#E2E8F0" : "#CBD5E1",
    size: 0.7,
    zIndex: 1,
  };
}

export const GraphCanvas = forwardRef<GraphCanvasHandle, GraphCanvasProps>(function GraphCanvas(
  {
    core,
    activeLenses,
    preset,
    sizeMetric,
    excludeUmbrellas,
    showReviewMatches,
    selectedId,
    selectedDossier,
    egoMode,
    pathResult,
    onSelectNode,
    onVisibleCountsChange,
  },
  ref,
) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const sigmaRef = useRef<Sigma | null>(null);
  const graphRef = useRef<Graph | null>(null);
  const hoveredRef = useRef<string | null>(null);

  // Determine which base nodes satisfy active lenses + preset + toggles
  const visibleBaseIds = useMemo(() => {
    const representsParticipants = new Set<string>();
    if (preset === "represents") {
      for (const e of core.edges) {
        if (e.edge_type === "REPRESENTS") {
          representsParticipants.add(e.source);
          representsParticipants.add(e.target);
        }
      }
    }

    const set = new Set<string>();
    for (const n of core.nodes) {
      if (excludeUmbrellas && n.is_broad_umbrella) continue;
      if (!showReviewMatches && n.match_tier === "review") continue;

      if (activeLenses.size > 0 && activeLenses.size < 5) {
        const hitsLens = n.lenses.some((l) => activeLenses.has(l));
        if (!hitsLens) continue;
      }

      if (preset === "overlap" && n.overlap_kind !== "direct" && n.overlap_kind !== "group") continue;
      if (preset === "represents" && !representsParticipants.has(n.id)) continue;
      if (preset === "groups" && !n.corporate_group_id) continue;
      if (preset === "dach" && !DACH_COUNTRIES.has(n.country)) continue;

      set.add(n.id);
    }
    return set;
  }, [core, activeLenses, preset, excludeUmbrellas, showReviewMatches]);

  // Ego 1-hop neighborhood set when egoMode is active
  const egoSet = useMemo(() => {
    if (!egoMode || !selectedId) return null;
    const set = new Set<string>([selectedId]);
    for (const e of core.edges) {
      if (e.source === selectedId) set.add(e.target);
      else if (e.target === selectedId) set.add(e.source);
    }
    return set;
  }, [core.edges, egoMode, selectedId]);

  const pathNodeSet = useMemo(() => {
    if (!pathResult?.found) return null;
    return new Set(pathResult.nodes.map((n) => n.id));
  }, [pathResult]);

  const pathEdgeSet = useMemo(() => {
    if (!pathResult?.found) return null;
    return new Set(pathResult.edges.map((e) => e.id));
  }, [pathResult]);

  // Build Graphology MultiGraph instance once per core dataset so parallel edges are preserved 100%
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    const graph = new Graph({ multi: true, type: "undirected" });
    for (const n of core.nodes) {
      graph.addNode(n.id, {
        label: n.label,
        x: n.x,
        y: n.y,
        size: computeNodeSize(n, "lobby"),
        color: SECTOR_META[n.sector].color,
        nodeData: n,
        isVirtual: false,
      });
    }

    for (const e of core.edges) {
      if (
        !graph.hasNode(e.source) ||
        !graph.hasNode(e.target) ||
        e.source === e.target ||
        graph.hasEdge(e.id)
      ) {
        continue;
      }
      const style = getEdgeStyle(e);
      graph.addEdgeWithKey(e.id, e.source, e.target, {
        size: style.size,
        color: style.color,
        zIndex: style.zIndex,
        edgeData: e,
        isVirtual: false,
      });
    }

    graphRef.current = graph;

    const sigma = new Sigma(graph, container, {
      renderLabels: true,
      labelFont: "IBM Plex Sans, sans-serif",
      labelSize: 12,
      labelWeight: "600",
      labelColor: { color: "#181B22" },
      labelRenderedSizeThreshold: 11.5,
      labelDensity: 0.45,
      labelGridCellSize: 120,
      defaultEdgeColor: "#CBD5E1",
      defaultNodeColor: "#475569",
      minCameraRatio: 0.04,
      maxCameraRatio: 4,
      zIndex: true,
    });

    sigma.on("clickNode", ({ node }) => {
      if (node.startsWith("virt:")) return;
      onSelectNode(node);
    });

    sigma.on("clickStage", () => {
      onSelectNode(null);
    });

    sigma.on("enterNode", ({ node }) => {
      hoveredRef.current = node;
      container.style.cursor = "pointer";
      sigma.refresh();
    });

    sigma.on("leaveNode", () => {
      hoveredRef.current = null;
      container.style.cursor = "default";
      sigma.refresh();
    });

    sigmaRef.current = sigma;

    return () => {
      sigma.kill();
      sigmaRef.current = null;
      graphRef.current = null;
    };
  }, [core, onSelectNode]);

  // Inject on-demand virtual Project & FTS Programme nodes ONLY while 1-hop Ego-Graph mode is active!
  useEffect(() => {
    const graph = graphRef.current;
    const sigma = sigmaRef.current;
    if (!graph || !sigma) return;

    // Remove previous virtual nodes
    const existingVirtual = graph.filterNodes((id) => id.startsWith("virt:"));
    for (const vid of existingVirtual) {
      graph.dropNode(vid);
    }

    if (egoMode && selectedId && selectedDossier && graph.hasNode(selectedId)) {
      const centerAttr = graph.getNodeAttributes(selectedId);
      const cx = Number(centerAttr.x) || 0;
      const cy = Number(centerAttr.y) || 0;

      const virtualItems: Array<{ id: string; label: string; color: string; edgeColor: string }> = [];
      for (const proj of selectedDossier.cordis_top_projects.slice(0, 6)) {
        virtualItems.push({
          id: `virt:proj:${proj.project_id}`,
          label: `Projekt: ${proj.acronym || proj.project_id}`,
          color: "#0F766E",
          edgeColor: "#5EEAD4",
        });
      }
      selectedDossier.fts_top_programmes.slice(0, 4).forEach((prog, idx) => {
        virtualItems.push({
          id: `virt:prog:${idx}`,
          label: `FTS: ${prog.name.slice(0, 34)}`,
          color: "#B45309",
          edgeColor: "#FCD34D",
        });
      });

      // Scale virtual ring radius to local 1-hop neighbor spacing (floor 65) and alternate radii/angles
      // so project and FTS labels fan out cleanly around the selected organization without piling up.
      const neighborDists: number[] = [];
      graph.forEachNeighbor(selectedId, (nid, nattr) => {
        if (nattr.isVirtual) return;
        const d = Math.hypot((Number(nattr.x) || 0) - cx, (Number(nattr.y) || 0) - cy);
        if (d > 1) neighborDists.push(d);
      });
      neighborDists.sort((a, b) => a - b);
      const medianLocalDist =
        neighborDists.length > 0 ? neighborDists[Math.floor(neighborDists.length * 0.5)]! : 118;
      const baseRingR = Math.max(65, Math.min(130, medianLocalDist * 0.55));
      const baseAngle = -Math.PI / 2 + 0.28;

      virtualItems.forEach((item, idx) => {
        const count = Math.max(virtualItems.length, 1);
        const angleJitter = idx % 2 === 0 ? 0.08 : -0.08;
        const angle = baseAngle + (idx / count) * Math.PI * 2 + angleJitter;
        const r = idx % 2 === 0 ? baseRingR : baseRingR * 1.24;
        if (!graph.hasNode(item.id)) {
          graph.addNode(item.id, {
            label: item.label,
            x: cx + Math.cos(angle) * r,
            y: cy + Math.sin(angle) * r,
            size: 5.5,
            color: item.color,
            isVirtual: true,
          });
          graph.addEdgeWithKey(`ve:${item.id}`, selectedId, item.id, {
            size: 1.4,
            color: item.edgeColor,
            zIndex: 2,
            isVirtual: true,
          });
        }
      });
    }

    sigma.refresh();
  }, [egoMode, selectedId, selectedDossier]);

  // Update node/edge reducers whenever filters, sizing, egoMode, or pathResult change
  useEffect(() => {
    const sigma = sigmaRef.current;
    const graph = graphRef.current;
    if (!sigma || !graph) return;

    let visibleNodes = 0;
    let visibleEdges = 0;
    const activeIds = new Set<string>();

    graph.forEachNode((id, attr) => {
      if (attr.isVirtual) {
        if (egoMode) {
          activeIds.add(id);
          visibleNodes++;
        }
        return;
      }
      if (egoSet) {
        if (egoSet.has(id)) {
          activeIds.add(id);
          visibleNodes++;
        }
      } else if (visibleBaseIds.has(id)) {
        activeIds.add(id);
        visibleNodes++;
      }
    });

    graph.forEachEdge((_eid, attr, src, tgt) => {
      if (attr.isVirtual) {
        if (egoMode) visibleEdges++;
        return;
      }
      if (activeIds.has(src) && activeIds.has(tgt)) {
        visibleEdges++;
      }
    });

    onVisibleCountsChange({ visibleNodes, visibleEdges });

    sigma.setSetting("nodeReducer", (node, data) => {
      if (data.isVirtual) {
        return {
          ...data,
          hidden: !egoMode,
          forceLabel: egoMode,
          zIndex: 4,
        };
      }

      if (!activeIds.has(node)) {
        return { ...data, hidden: true };
      }

      const nd = data.nodeData as GraphNode;
      const size = computeNodeSize(nd, sizeMetric);
      const isSelected = node === selectedId;
      const isHovered = node === hoveredRef.current;

      // Pathfinder highlight mode
      if (pathNodeSet) {
        const onPath = pathNodeSet.has(node);
        return {
          ...data,
          size: onPath ? Math.max(size * 1.25, 7.2) : Math.max(size * 0.72, 2.0),
          color: onPath ? "#B91C1C" : "#DED9CE",
          forceLabel: onPath,
          zIndex: onPath ? 5 : 0,
        };
      }

      // Hover neighborhood highlight
      const hov = hoveredRef.current;
      if (hov && graph.hasNode(hov)) {
        const isNeighbor = hov === node || graph.areNeighbors(hov, node);
        if (!isNeighbor && !isSelected) {
          return {
            ...data,
            size: Math.max(size * 0.85, 2.2),
            color: "#DFD9CC",
            label: "",
            zIndex: 0,
          };
        }
      }

      // Review-tier matches styled with warm amber tint (WebGL-native clarity)
      const baseColor =
        nd.match_tier === "review" ? "#D97706" : SECTOR_META[nd.sector].color;

      return {
        ...data,
        size: isSelected ? Math.max(size * 1.3, 7.5) : size,
        color: isSelected ? "#181B22" : baseColor,
        forceLabel: isSelected || isHovered || (egoMode && egoSet?.has(node)),
        zIndex: isSelected ? 5 : isHovered ? 4 : nd.overlap_kind === "direct" ? 2 : 1,
      };
    });

    sigma.setSetting("edgeReducer", (edge, data) => {
      if (data.isVirtual) {
        return { ...data, hidden: !egoMode };
      }
      const src = graph.source(edge);
      const tgt = graph.target(edge);
      if (!activeIds.has(src) || !activeIds.has(tgt)) {
        return { ...data, hidden: true };
      }

      if (pathEdgeSet) {
        const onPath = pathEdgeSet.has(edge);
        return {
          ...data,
          color: onPath ? "#B91C1C" : "#EAE4D8",
          size: onPath ? 3.2 : 0.35,
          zIndex: onPath ? 4 : 0,
        };
      }

      const hov = hoveredRef.current;
      if (hov && src !== hov && tgt !== hov) {
        return { ...data, color: "#ECE7DC", size: 0.35, zIndex: 0 };
      }

      const ed = data.edgeData as GraphEdge;
      const style = getEdgeStyle(ed);
      const isSelectedEdge = Boolean(selectedId && (src === selectedId || tgt === selectedId));
      return {
        ...data,
        color:
          isSelectedEdge && ed.edge_type === "CO_PARTICIPATES" ? "#64748B" : style.color,
        size: isSelectedEdge ? Math.max(style.size * 1.45, 1.5) : style.size,
        zIndex: isSelectedEdge ? style.zIndex + 2 : style.zIndex,
      };
    });

    sigma.refresh();
  }, [
    visibleBaseIds,
    egoSet,
    egoMode,
    sizeMetric,
    selectedId,
    selectedDossier,
    pathNodeSet,
    pathEdgeSet,
    onVisibleCountsChange,
  ]);

  useImperativeHandle(
    ref,
    () => ({
      flyToNode(nodeId: string) {
        const sigma = sigmaRef.current;
        const graph = graphRef.current;
        if (!sigma || !graph || !graph.hasNode(nodeId)) return;
        const pos = sigma.getNodeDisplayData(nodeId);
        if (!pos) return;
        sigma.getCamera().animate(
          { x: pos.x, y: pos.y, ratio: 0.22 },
          { duration: 420 },
        );
      },
      zoomIn() {
        sigmaRef.current?.getCamera().animatedZoom({ duration: 220 });
      },
      zoomOut() {
        sigmaRef.current?.getCamera().animatedUnzoom({ duration: 220 });
      },
      resetCamera() {
        sigmaRef.current?.getCamera().animatedReset({ duration: 350 });
      },
    }),
    [],
  );

  return <div id="graph-canvas-host" ref={containerRef} className="sigma-host" />;
});
