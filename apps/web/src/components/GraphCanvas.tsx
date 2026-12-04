import { useEffect, useImperativeHandle, useMemo, useRef, forwardRef } from "react";
import Graph from "graphology";
import Sigma from "sigma";
import {
  EDGE_META,
  SECTOR_META,
  type EdgeType,
  type GraphCore,
  type GraphEdge,
  type GraphNode,
  type OrgDossier,
  type ShortestPathResult,
} from "@eu-ftm/core";

export type SizeMetric = "lobby" | "fts" | "cordis" | "betweenness";
export type FocusPreset = "all" | "overlap" | "represents" | "groups" | "dach";
export type DensityTier = "compact" | "medium" | "all";

export interface GraphCanvasHandle {
  flyToNode: (nodeId: string) => void;
  zoomIn: () => void;
  zoomOut: () => void;
  resetCamera: () => void;
}

interface GraphCanvasProps {
  core: GraphCore;
  visibleNodeIds: Set<string>;
  activeEdgeTypes: Set<EdgeType>;
  densityTier: DensityTier;
  sizeMetric: SizeMetric;
  selectedId: string | null;
  selectedDossier: OrgDossier | null;
  egoMode: boolean;
  pathResult: ShortestPathResult | null;
  onSelectNode: (id: string | null) => void;
  onVisibleCountsChange: (counts: { visibleNodes: number; visibleEdges: number }) => void;
}

function computeNodeSize(node: GraphNode, metric: SizeMetric, compactBoost: boolean): number {
  const minSize = compactBoost ? 3.2 : 2.4;
  const maxSize = compactBoost ? 9.6 : 8.2;

  let raw = 0;
  if (metric === "lobby") raw = node.tr_lobby_mid_eur;
  else if (metric === "fts") raw = node.fts_annual_avg_eur;
  else if (metric === "cordis") raw = node.cordis_total_eur;
  else raw = node.betweenness * 1_000_000;

  if (raw <= 0) return minSize;

  const norm =
    metric === "betweenness"
      ? Math.max(0, Math.min(1, (Math.log10(raw + 1) - 1.0) / 5.0))
      : Math.max(0, Math.min(1, (Math.log10(raw + 1) - 2.5) / 6.8));
  const exponent = metric === "betweenness" ? 1.15 : 1.3;
  const scaled = minSize + Math.pow(norm, exponent) * (maxSize - minSize);
  return Math.max(minSize, Math.min(maxSize, scaled));
}

function getEdgeStyle(edge: GraphEdge): { color: string; size: number; zIndex: number } {
  const isReview = edge.confidence_tier === "review";
  if (edge.edge_type === "AFFILIATED_GROUP") {
    return {
      color: isReview ? EDGE_META.AFFILIATED_GROUP.reviewColor : "#DC2626",
      size: 1.9,
      zIndex: 3,
    };
  }
  if (edge.edge_type === "REPRESENTS") {
    return {
      color: isReview ? EDGE_META.REPRESENTS.reviewColor : "#D97706",
      size: 1.7,
      zIndex: 2,
    };
  }
  return {
    color: isReview ? "#E8EDF3" : "#DCE3EC",
    size: 0.55,
    zIndex: 1,
  };
}

function nodeProminence(node: GraphNode, metric: SizeMetric): number {
  const overlapBonus = node.overlap_kind === "direct" ? 1.4 : node.overlap_kind === "group" ? 1.25 : 0.8;
  if (metric === "lobby") {
    return (node.tr_lobby_mid_eur * 8 + node.fts_annual_avg_eur * 0.04 + node.cordis_total_eur * 0.03 + node.degree * 20_000) * overlapBonus;
  }
  if (metric === "fts") {
    return (node.fts_annual_avg_eur * 2 + node.tr_lobby_mid_eur * 2 + node.degree * 25_000) * overlapBonus;
  }
  if (metric === "cordis") {
    return (node.cordis_total_eur + node.tr_lobby_mid_eur * 2 + node.degree * 30_000) * overlapBonus;
  }
  return (node.betweenness * 100_000_000 + node.degree * 120_000 + node.tr_lobby_mid_eur) * overlapBonus;
}

export const GraphCanvas = forwardRef<GraphCanvasHandle, GraphCanvasProps>(function GraphCanvas(
  {
    core,
    visibleNodeIds,
    activeEdgeTypes,
    densityTier,
    sizeMetric,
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
  const densityTierRef = useRef<DensityTier>(densityTier);
  densityTierRef.current = densityTier;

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

  // Select up to 18 spatially well-separated top anchor labels using horizontal-aware spacing
  // (labels extend horizontally to the right, so x-clearance must be much wider than y-clearance).
  const anchorLabelIds = useMemo(() => {
    const candidates = core.nodes
      .filter((n) => visibleNodeIds.has(n.id))
      .sort((a, b) => nodeProminence(b, sizeMetric) - nodeProminence(a, sizeMetric));

    const chosen: GraphNode[] = [];
    const minDx = densityTier === "compact" ? 215 : 240;
    const minDy = densityTier === "compact" ? 58 : 66;
    const maxLabels = densityTier === "compact" ? 18 : 14;

    for (const n of candidates) {
      if (chosen.length >= maxLabels) break;
      let tooClose = false;
      for (const c of chosen) {
        const dx = Math.abs(n.x - c.x);
        const dy = Math.abs(n.y - c.y);
        if (dx < minDx && dy < minDy) {
          tooClose = true;
          break;
        }
      }
      if (!tooClose) chosen.push(n);
    }
    return new Set(chosen.map((n) => n.id));
  }, [core.nodes, visibleNodeIds, sizeMetric, densityTier]);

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
        size: computeNodeSize(n, "lobby", true),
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
      labelRenderedSizeThreshold: 11.2,
      labelDensity: 0.35,
      labelGridCellSize: 160,
      defaultEdgeColor: "#DCE3EC",
      defaultNodeColor: "#475569",
      minCameraRatio: 0.04,
      maxCameraRatio: 4,
      zIndex: true,
    });

    // Frame the connected core generously when starting in compact/medium mode (without outer halo)
    if (densityTierRef.current !== "all") {
      sigma.getCamera().setState({ x: 0.5, y: 0.485, ratio: 0.85 });
    }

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

  // Adjust framing gently ONLY when densityTier actually changes between halo ("all") and core-only ("compact"/"medium")
  const prevDensityRef = useRef<DensityTier>(densityTier);
  useEffect(() => {
    if (prevDensityRef.current === densityTier) return;
    prevDensityRef.current = densityTier;
    const sigma = sigmaRef.current;
    if (!sigma || selectedId || egoMode) return;
    const targetRatio = densityTier === "all" ? 1.0 : 0.85;
    const targetY = densityTier === "all" ? 0.5 : 0.485;
    sigma.getCamera().animate({ x: 0.5, y: targetY, ratio: targetRatio }, { duration: 320 });
  }, [densityTier, selectedId, egoMode]);

  // Inject on-demand virtual Project & FTS Programme nodes ONLY while 1-hop Ego-Graph mode is active!
  useEffect(() => {
    const graph = graphRef.current;
    const sigma = sigmaRef.current;
    if (!graph || !sigma) return;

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

      const neighborDists: number[] = [];
      graph.forEachNeighbor(selectedId, (_nid, nattr) => {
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
            size: 5.8,
            color: item.color,
            isVirtual: true,
          });
          graph.addEdgeWithKey(`ve:${item.id}`, selectedId, item.id, {
            size: 1.5,
            color: item.edgeColor,
            zIndex: 2,
            isVirtual: true,
          });
        }
      });
    }

    sigma.refresh();
  }, [egoMode, selectedId, selectedDossier]);

  // Update node/edge reducers whenever filters, density, sizing, egoMode, or pathResult change
  useEffect(() => {
    const sigma = sigmaRef.current;
    const graph = graphRef.current;
    if (!sigma || !graph) return;

    const compactBoost = densityTier !== "all";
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
      } else if (visibleNodeIds.has(id)) {
        activeIds.add(id);
        visibleNodes++;
      }
    });

    graph.forEachEdge((eid, attr, src, tgt) => {
      if (attr.isVirtual) {
        if (egoMode) visibleEdges++;
        return;
      }
      if (!activeIds.has(src) || !activeIds.has(tgt)) return;
      const ed = attr.edgeData as GraphEdge;
      const onPath = pathEdgeSet?.has(eid) ?? false;
      if (!egoMode && !onPath && !activeEdgeTypes.has(ed.edge_type)) return;
      visibleEdges++;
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
      const size = computeNodeSize(nd, sizeMetric, compactBoost);
      const isSelected = node === selectedId;
      const isHovered = node === hoveredRef.current;

      if (pathNodeSet) {
        const onPath = pathNodeSet.has(node);
        return {
          ...data,
          size: onPath ? Math.max(size * 1.25, 7.6) : Math.max(size * 0.72, 2.0),
          color: onPath ? "#B91C1C" : "#DED9CE",
          forceLabel: onPath,
          zIndex: onPath ? 5 : 0,
        };
      }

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

      const baseColor =
        nd.match_tier === "review" ? "#D97706" : SECTOR_META[nd.sector].color;

      const showAnchorLabel = !hov && !egoMode && anchorLabelIds.has(node);
      const displayLabel =
        isSelected || isHovered || egoMode || nd.label.length <= 32
          ? nd.label
          : `${nd.label.slice(0, 30).trimEnd()}…`;

      return {
        ...data,
        label: displayLabel,
        size: isSelected ? Math.max(size * 1.3, 8.2) : size,
        color: isSelected ? "#181B22" : baseColor,
        forceLabel: isSelected || isHovered || (egoMode && egoSet?.has(node)) || showAnchorLabel,
        zIndex: isSelected ? 5 : isHovered ? 4 : showAnchorLabel ? 3 : nd.overlap_kind === "direct" ? 2 : 1,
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

      const ed = data.edgeData as GraphEdge;
      const onPath = pathEdgeSet?.has(edge) ?? false;
      if (!egoMode && !onPath && !activeEdgeTypes.has(ed.edge_type)) {
        return { ...data, hidden: true };
      }

      if (pathEdgeSet) {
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
    visibleNodeIds,
    activeEdgeTypes,
    densityTier,
    anchorLabelIds,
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
        const targetRatio = densityTierRef.current === "all" ? 1.0 : 0.85;
        const targetY = densityTierRef.current === "all" ? 0.5 : 0.485;
        sigmaRef.current?.getCamera().animate({ x: 0.5, y: targetY, ratio: targetRatio }, { duration: 350 });
      },
    }),
    [],
  );

  return <div id="graph-canvas-host" ref={containerRef} className="sigma-host" />;
});
