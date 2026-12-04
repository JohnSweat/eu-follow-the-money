import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Compass, Layers, LocateFixed, Minus, Plus, RotateCcw, X } from "lucide-react";
import {
  DACH_COUNTRIES,
  EDGE_META,
  SECTOR_META,
  findShortestPath,
  type EdgeType,
  type GraphNode,
  type OrgDossier,
  type SectorType,
} from "@eu-ftm/core";
import { loadInitialDataset, loadOrgDossier, type LoadedDataset } from "./data/loader";
import {
  GraphCanvas,
  type DensityTier,
  type FocusPreset,
  type GraphCanvasHandle,
  type SizeMetric,
} from "./components/GraphCanvas";
import { TopToolbar } from "./components/TopToolbar";
import { RankingDrawer } from "./components/RankingDrawer";
import { PathfinderBar } from "./components/PathfinderBar";
import { DetailInspector } from "./components/DetailInspector";
import { ErrorBoundary } from "./components/ErrorBoundary";

const ALL_SECTORS: readonly SectorType[] = [
  "corporate",
  "association",
  "ngo",
  "research",
  "consultancy",
  "public_other",
];

const LEGEND_EDGE_TYPES: readonly EdgeType[] = [
  "AFFILIATED_GROUP",
  "REPRESENTS",
  "CO_PARTICIPATES",
];

const DENSITY_LIMITS: Record<DensityTier, number> = {
  compact: 300,
  medium: 1000,
  all: Number.POSITIVE_INFINITY,
};

function parseOrgIdFromHash(hash: string): string | null {
  const match = /(?:^#|&)org=([^&]+)/.exec(hash);
  if (!match?.[1]) return null;
  try {
    const decoded = decodeURIComponent(match[1]).trim();
    return decoded || null;
  } catch {
    return null;
  }
}

function rankNodeForCoreSlice(n: GraphNode): number {
  const overlapMult = n.overlap_kind === "direct" ? 1.5 : n.overlap_kind === "group" ? 1.35 : 0.7;
  const financial = n.tr_lobby_mid_eur * 4 + n.cordis_total_eur * 0.4 + n.fts_annual_avg_eur * 0.8;
  const structural = n.degree * 250_000 + n.betweenness * 5_000_000;
  return (financial + structural) * overlapMult;
}

export function App() {
  return (
    <ErrorBoundary>
      <AppWorkspace />
    </ErrorBoundary>
  );
}

function AppWorkspace() {
  const [dataset, setDataset] = useState<LoadedDataset | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [activeLenses, setActiveLenses] = useState<Set<string>>(new Set());
  const [preset, setPreset] = useState<FocusPreset>("all");
  const [densityTier, setDensityTier] = useState<DensityTier>("compact");
  const [sizeMetric, setSizeMetric] = useState<SizeMetric>("lobby");
  const [excludeUmbrellas, setExcludeUmbrellas] = useState(false);
  const [showReviewMatches, setShowReviewMatches] = useState(true);
  const [activeSectors, setActiveSectors] = useState<Set<SectorType>>(() => new Set(ALL_SECTORS));
  const [activeEdgeTypes, setActiveEdgeTypes] = useState<Set<EdgeType>>(
    () => new Set(LEGEND_EDGE_TYPES),
  );
  const [activeStoryId, setActiveStoryId] = useState<string | null>(null);
  const [storyStripDismissed, setStoryStripDismissed] = useState(false);

  const [rankingOpen, setRankingOpen] = useState(true);
  const [legendOpen, setLegendOpen] = useState<boolean>(() =>
    typeof window !== "undefined" ? window.innerWidth >= 1200 : true,
  );
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selectedDossier, setSelectedDossier] = useState<OrgDossier | null>(null);
  const [dossierLoading, setDossierLoading] = useState(false);
  const [egoMode, setEgoMode] = useState(false);

  const [pathfinderOpen, setPathfinderOpen] = useState(false);
  const [pathSourceId, setPathSourceId] = useState<string | null>(null);
  const [pathTargetId, setPathTargetId] = useState<string | null>(null);

  const [visibleCounts, setVisibleCounts] = useState({ visibleNodes: 0, visibleEdges: 0 });
  const canvasRef = useRef<GraphCanvasHandle | null>(null);
  const hashHydratedRef = useRef(false);
  const pendingFlyToIdRef = useRef<string | null>(null);

  useEffect(() => {
    let alive = true;
    loadInitialDataset()
      .then((data) => {
        if (!alive) return;
        const hashOrgId =
          typeof window !== "undefined" ? parseOrgIdFromHash(window.location.hash) : null;
        const initialId =
          hashOrgId && data.core.nodes.some((n) => n.id === hashOrgId) ? hashOrgId : null;
        if (initialId) {
          pendingFlyToIdRef.current = initialId;
          setSelectedId(initialId);
        }
        hashHydratedRef.current = true;
        setDataset(data);
        setActiveLenses(new Set(data.meta.lenses.map((l) => l.id)));
      })
      .catch((err: unknown) => {
        if (!alive) return;
        setError(err instanceof Error ? err.message : String(err));
      });
    return () => {
      alive = false;
    };
  }, []);

  const nodeMap = useMemo(() => {
    const map = new Map<string, GraphNode>();
    if (dataset) {
      for (const n of dataset.core.nodes) map.set(n.id, n);
    }
    return map;
  }, [dataset]);

  const representsParticipantIds = useMemo(() => {
    const set = new Set<string>();
    if (!dataset) return set;
    for (const e of dataset.core.edges) {
      if (e.edge_type === "REPRESENTS") {
        set.add(e.source);
        set.add(e.target);
      }
    }
    return set;
  }, [dataset]);

  const pathResult = useMemo(() => {
    if (!dataset || !pathfinderOpen || !pathSourceId || !pathTargetId) return null;
    return findShortestPath(dataset.core, pathSourceId, pathTargetId);
  }, [dataset, pathfinderOpen, pathSourceId, pathTargetId]);

  // Unified Single-Source-of-Truth visible node set shared by BOTH GraphCanvas & RankingDrawer
  const visibleNodeIds = useMemo(() => {
    const set = new Set<string>();
    if (!dataset) return set;
    const totalLenses = dataset.meta.lenses.length;
    const filterBySector = activeSectors.size > 0 && activeSectors.size < ALL_SECTORS.length;
    const requireConnected = densityTier !== "all";

    const matching: GraphNode[] = [];
    for (const n of dataset.core.nodes) {
      if (excludeUmbrellas && n.is_broad_umbrella) continue;
      if (!showReviewMatches && n.match_tier === "review") continue;
      if (filterBySector && !activeSectors.has(n.sector)) continue;

      if (activeLenses.size > 0 && activeLenses.size < totalLenses) {
        if (!n.lenses.some((l) => activeLenses.has(l))) continue;
      }

      if (preset === "overlap" && n.overlap_kind !== "direct" && n.overlap_kind !== "group") continue;
      if (preset === "represents" && !representsParticipantIds.has(n.id)) continue;
      if (preset === "groups" && !n.corporate_group_id) continue;
      if (preset === "dach" && !DACH_COUNTRIES.has(n.country)) continue;

      if (requireConnected && n.degree === 0) continue;

      matching.push(n);
    }

    const limit = DENSITY_LIMITS[densityTier];
    if (matching.length > limit) {
      matching.sort((a, b) => rankNodeForCoreSlice(b) - rankNodeForCoreSlice(a));
      matching.length = limit;
    }

    for (const n of matching) set.add(n.id);

    // Always keep currently selected node + its corporate group + active pathfinder hops visible
    if (selectedId && nodeMap.has(selectedId)) {
      set.add(selectedId);
      const sel = nodeMap.get(selectedId)!;
      if (sel.corporate_group_id) {
        for (const n of dataset.core.nodes) {
          if (n.corporate_group_id === sel.corporate_group_id) set.add(n.id);
        }
      }
    }
    if (pathResult?.found) {
      for (const n of pathResult.nodes) set.add(n.id);
    }

    return set;
  }, [
    dataset,
    activeLenses,
    preset,
    densityTier,
    excludeUmbrellas,
    showReviewMatches,
    activeSectors,
    representsParticipantIds,
    selectedId,
    nodeMap,
    pathResult,
  ]);

  const selectedNode = selectedId ? nodeMap.get(selectedId) ?? null : null;

  // Respond to external browser hashchange events (#org=<encoded-id>)
  useEffect(() => {
    if (!dataset || typeof window === "undefined") return;

    const onHashChange = () => {
      const hashOrgId = parseOrgIdFromHash(window.location.hash);
      if (hashOrgId && nodeMap.has(hashOrgId)) {
        setSelectedId(hashOrgId);
        requestAnimationFrame(() => {
          canvasRef.current?.flyToNode(hashOrgId);
        });
      } else if (!hashOrgId) {
        setSelectedId(null);
      }
    };

    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, [dataset, nodeMap]);

  // Execute deferred initial deep-link camera fly-to once GraphCanvas & Sigma have mounted
  useEffect(() => {
    if (!dataset || !pendingFlyToIdRef.current) return;
    const targetId = pendingFlyToIdRef.current;
    pendingFlyToIdRef.current = null;
    const timer = window.setTimeout(() => {
      canvasRef.current?.flyToNode(targetId);
    }, 80);
    return () => window.clearTimeout(timer);
  }, [dataset, selectedId]);

  // Sync selected organization into URL hash (#org=...) and clear hash when inspector closes
  useEffect(() => {
    if (!dataset || !hashHydratedRef.current || typeof window === "undefined") return;
    const baseHref = `${window.location.pathname}${window.location.search}`;
    if (selectedId) {
      const nextHash = `#org=${encodeURIComponent(selectedId)}`;
      if (window.location.hash !== nextHash) {
        window.history.replaceState(null, "", `${baseHref}${nextHash}`);
      }
    } else if (parseOrgIdFromHash(window.location.hash) !== null) {
      window.history.replaceState(null, "", baseHref);
    }
  }, [dataset, selectedId]);

  // Keyboard Escape dismissal: exit egoMode first, then close pathfinder, then close inspector
  useEffect(() => {
    if (typeof window === "undefined") return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      const active = document.activeElement;
      if (
        active instanceof HTMLElement &&
        (active.tagName === "INPUT" ||
          active.tagName === "SELECT" ||
          active.tagName === "TEXTAREA" ||
          active.isContentEditable)
      ) {
        return;
      }
      if (egoMode) {
        setEgoMode(false);
      } else if (pathfinderOpen) {
        setPathfinderOpen(false);
      } else if (selectedId) {
        setSelectedId(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [egoMode, pathfinderOpen, selectedId]);

  useEffect(() => {
    if (!selectedNode) {
      setSelectedDossier(null);
      setEgoMode(false);
      return;
    }
    let alive = true;
    setDossierLoading(true);
    loadOrgDossier(selectedNode.id, selectedNode.shard)
      .then((d) => {
        if (alive) setSelectedDossier(d);
      })
      .finally(() => {
        if (alive) setDossierLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [selectedNode]);

  const handleToggleLens = useCallback(
    (lensId: string) => {
      if (!dataset) return;
      setActiveStoryId(null);
      const allIds = dataset.meta.lenses.map((l) => l.id);
      setActiveLenses((prev) => {
        if (prev.size === allIds.length) {
          return new Set([lensId]);
        }
        const next = new Set(prev);
        if (next.has(lensId)) {
          next.delete(lensId);
          return next.size === 0 ? new Set(allIds) : next;
        }
        next.add(lensId);
        return next;
      });
    },
    [dataset],
  );

  const handleResetLenses = useCallback(() => {
    if (!dataset) return;
    setActiveStoryId(null);
    setActiveLenses(new Set(dataset.meta.lenses.map((l) => l.id)));
  }, [dataset]);

  const handleToggleSector = useCallback((sector: SectorType) => {
    setActiveStoryId(null);
    setActiveSectors((prev) => {
      if (prev.size === ALL_SECTORS.length) {
        return new Set([sector]);
      }
      const next = new Set(prev);
      if (next.has(sector)) {
        next.delete(sector);
        return next.size === 0 ? new Set(ALL_SECTORS) : next;
      }
      next.add(sector);
      return next;
    });
  }, []);

  const handleToggleEdgeType = useCallback((edgeType: EdgeType) => {
    setActiveStoryId(null);
    setActiveEdgeTypes((prev) => {
      const next = new Set(prev);
      if (next.has(edgeType)) {
        next.delete(edgeType);
        return next.size === 0 ? new Set(LEGEND_EDGE_TYPES) : next;
      }
      next.add(edgeType);
      return next;
    });
  }, []);

  const handleSelectAndFly = useCallback((id: string) => {
    setSelectedId(id);
    setTimeout(() => {
      canvasRef.current?.flyToNode(id);
    }, 50);
  }, []);

  const handleResetView = useCallback(() => {
    if (!dataset) return;
    setActiveStoryId(null);
    setActiveLenses(new Set(dataset.meta.lenses.map((l) => l.id)));
    setPreset("all");
    setDensityTier("compact");
    setExcludeUmbrellas(false);
    setShowReviewMatches(true);
    setActiveSectors(new Set(ALL_SECTORS));
    setActiveEdgeTypes(new Set(LEGEND_EDGE_TYPES));
    setEgoMode(false);
    setSelectedId(null);
    setTimeout(() => canvasRef.current?.resetCamera(), 50);
  }, [dataset]);

  const handleApplyStory = useCallback(
    (storyId: "defense_groups" | "lobby_agencies" | "energy_heavyweights") => {
      if (!dataset) return;
      const allLensIds = dataset.meta.lenses.map((l) => l.id);
      setActiveStoryId(storyId);
      setEgoMode(false);
      setPathfinderOpen(false);
      setActiveSectors(new Set(ALL_SECTORS));

      if (storyId === "defense_groups") {
        setActiveLenses(new Set(["defense_security_space"]));
        setPreset("groups");
        setDensityTier("medium");
        setExcludeUmbrellas(false);
        setActiveEdgeTypes(new Set<EdgeType>(["AFFILIATED_GROUP", "REPRESENTS"]));
        setSizeMetric("cordis");
        const airbus = dataset.core.nodes.find(
          (n) => n.corporate_group_label === "Airbus SE" && n.has_tr,
        );
        if (airbus) handleSelectAndFly(airbus.id);
      } else if (storyId === "lobby_agencies") {
        setActiveLenses(new Set(allLensIds));
        setPreset("represents");
        setDensityTier("medium");
        setExcludeUmbrellas(false);
        setActiveEdgeTypes(new Set<EdgeType>(["REPRESENTS", "AFFILIATED_GROUP"]));
        setSizeMetric("lobby");
        const agency = dataset.core.nodes.find((n) =>
          n.label.toLowerCase().includes("fleishman"),
        );
        if (agency) handleSelectAndFly(agency.id);
      } else {
        setActiveLenses(new Set(["energy_climate_mobility"]));
        setPreset("overlap");
        setDensityTier("compact");
        setExcludeUmbrellas(true);
        setActiveEdgeTypes(new Set(LEGEND_EDGE_TYPES));
        setSizeMetric("lobby");
        const energyLead = dataset.core.nodes.find(
          (n) => n.label.toLowerCase().includes("equinor") || n.label.toLowerCase().includes("rwe ag"),
        );
        if (energyLead) handleSelectAndFly(energyLead.id);
      }
    },
    [dataset, handleSelectAndFly],
  );

  if (error) {
    return (
      <div className="app-shell">
        <div className="center-state">
          <h2>Daten konnten nicht geladen werden</h2>
          <p>{error}</p>
        </div>
      </div>
    );
  }

  if (!dataset) {
    return (
      <div className="app-shell">
        <div className="center-state">
          <h2>Follow the Money · EU</h2>
          <p>Lade Knowledge Graph &amp; Entity-Resolution-Index…</p>
        </div>
      </div>
    );
  }

  const hasCustomFilters =
    activeStoryId !== null ||
    activeSectors.size < ALL_SECTORS.length ||
    activeEdgeTypes.size < LEGEND_EDGE_TYPES.length ||
    preset !== "all" ||
    activeLenses.size < dataset.meta.lenses.length ||
    excludeUmbrellas;

  return (
    <div className="app-shell">
      <TopToolbar
        meta={dataset.meta}
        searchEntries={dataset.searchIndex.entries}
        activeLenses={activeLenses}
        onToggleLens={handleToggleLens}
        onResetLenses={handleResetLenses}
        preset={preset}
        onSelectPreset={(p) => {
          setActiveStoryId(null);
          setPreset(p);
        }}
        densityTier={densityTier}
        onDensityTierChange={(d) => {
          setActiveStoryId(null);
          setDensityTier(d);
        }}
        sizeMetric={sizeMetric}
        onSizeMetricChange={setSizeMetric}
        excludeUmbrellas={excludeUmbrellas}
        onToggleUmbrellas={setExcludeUmbrellas}
        showReviewMatches={showReviewMatches}
        onToggleReviewMatches={setShowReviewMatches}
        pathfinderOpen={pathfinderOpen}
        onTogglePathfinder={() => setPathfinderOpen((v) => !v)}
        onPickSearchResult={handleSelectAndFly}
      />

      <main
        className={`workspace-stage${rankingOpen ? " ranking-open" : ""}${selectedNode ? " inspector-open" : ""}`}
      >
        <ErrorBoundary
          variant="stage"
          title="WebGL-Graph konnte nicht gerendert werden"
          description="Der interaktive Netzwerk-Canvas hat einen Render- oder WebGL-Kontextfehler gemeldet. Rangliste und Suche bleiben verfügbar, oder lade die Ansicht neu."
        >
          <GraphCanvas
            ref={canvasRef}
            core={dataset.core}
            visibleNodeIds={visibleNodeIds}
            activeEdgeTypes={activeEdgeTypes}
            densityTier={densityTier}
            sizeMetric={sizeMetric}
            selectedId={selectedId}
            selectedDossier={selectedDossier}
            egoMode={egoMode}
            pathResult={pathResult}
            onSelectNode={setSelectedId}
            onVisibleCountsChange={setVisibleCounts}
          />
        </ErrorBoundary>

        {!storyStripDismissed && !pathfinderOpen && !egoMode && (
          <div id="story-strip" className="story-strip" role="region" aria-label="Story-Einstiege">
            <span className="story-kicker">
              <Compass size={13} aria-hidden="true" />
              Einstiege:
            </span>
            <button
              id="story-defense-groups"
              type="button"
              className={`story-chip ${activeStoryId === "defense_groups" ? "active" : ""}`}
              onClick={() => handleApplyStory("defense_groups")}
            >
              Rüstung &amp; Raumfahrt-Konzerne
            </button>
            <button
              id="story-lobby-agencies"
              type="button"
              className={`story-chip ${activeStoryId === "lobby_agencies" ? "active" : ""}`}
              onClick={() => handleApplyStory("lobby_agencies")}
            >
              Brüsseler Lobby-Agenturen
            </button>
            <button
              id="story-energy-heavyweights"
              type="button"
              className={`story-chip ${activeStoryId === "energy_heavyweights" ? "active" : ""}`}
              onClick={() => handleApplyStory("energy_heavyweights")}
            >
              Energie &amp; Klima-Schwergewichte
            </button>
            {hasCustomFilters && (
              <button
                id="story-reset-view"
                type="button"
                className="story-chip story-reset"
                onClick={handleResetView}
                title="Alle Filter zurücksetzen"
              >
                <RotateCcw size={11} />
                Reset
              </button>
            )}
            <button
              id="dismiss-story-strip-btn"
              type="button"
              className="legend-close-btn"
              onClick={() => setStoryStripDismissed(true)}
              aria-label="Einstiegs-Leiste ausblenden"
            >
              <X size={13} />
            </button>
          </div>
        )}

        {egoMode && selectedNode && (
          <div id="ego-mode-banner" className="ego-banner">
            <span>1-Hop Ego-Graph: {selectedNode.label} (+ Projekte &amp; FTS-Programme)</span>
            <button type="button" onClick={() => setEgoMode(false)}>
              Zurück zum Gesamtgraph
            </button>
          </div>
        )}

        {pathfinderOpen && (
          <PathfinderBar
            sourceNode={pathSourceId ? nodeMap.get(pathSourceId) ?? null : null}
            targetNode={pathTargetId ? nodeMap.get(pathTargetId) ?? null : null}
            pathResult={pathResult}
            onClear={() => {
              setPathSourceId(null);
              setPathTargetId(null);
            }}
            onClose={() => setPathfinderOpen(false)}
            onFocusNode={handleSelectAndFly}
          />
        )}

        <RankingDrawer
          items={dataset.rankings.items}
          visibleNodeIds={visibleNodeIds}
          selectedId={selectedId}
          open={rankingOpen}
          onToggleOpen={() => setRankingOpen((v) => !v)}
          onSelectOrg={handleSelectAndFly}
        />

        <div className="canvas-bottom-bar">
          <div className="camera-controls">
            <button
              id="zoom-in-btn"
              type="button"
              className="camera-btn"
              onClick={() => canvasRef.current?.zoomIn()}
              aria-label="Hineinzoomen"
            >
              <Plus size={15} />
            </button>
            <button
              id="zoom-out-btn"
              type="button"
              className="camera-btn"
              onClick={() => canvasRef.current?.zoomOut()}
              aria-label="Herauszoomen"
            >
              <Minus size={15} />
            </button>
            <button
              id="zoom-reset-btn"
              type="button"
              className="camera-btn"
              onClick={() => canvasRef.current?.resetCamera()}
              aria-label="Ansicht zurücksetzen"
            >
              <LocateFixed size={15} />
            </button>
          </div>

          <div id="graph-status-pill" className="graph-status-pill">
            <span>{visibleCounts.visibleNodes.toLocaleString("de-DE")} Knoten</span>
            <span aria-hidden="true">·</span>
            <span>{visibleCounts.visibleEdges.toLocaleString("de-DE")} Kanten</span>
            <span className="status-pill-extra" aria-hidden="true">
              ·
            </span>
            <span className="status-pill-extra">
              {densityTier === "compact"
                ? "Top-300-Kern"
                : densityTier === "medium"
                  ? "Top-1.000-Kern"
                  : `${dataset.meta.direct_overlap_count.toLocaleString("de-DE")} Direkt- / ${dataset.meta.group_overlap_count.toLocaleString("de-DE")} Konzern-Overlap`}
            </span>
          </div>

          <div className="legend-anchor">
            {legendOpen && (
              <div id="graph-legend-card" className="graph-legend-card" role="region" aria-label="Graph-Legende">
                <div className="legend-header">
                  <div className="legend-title">Sektoren · Filter</div>
                  <div style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                    {activeSectors.size < ALL_SECTORS.length && (
                      <button
                        id="reset-sectors-btn"
                        type="button"
                        className="legend-reset-link"
                        onClick={() => setActiveSectors(new Set(ALL_SECTORS))}
                      >
                        Alle
                      </button>
                    )}
                    <button
                      id="close-legend-btn"
                      type="button"
                      className="legend-close-btn"
                      onClick={() => setLegendOpen(false)}
                      aria-label="Legende einklappen"
                    >
                      <X size={13} />
                    </button>
                  </div>
                </div>
                <div className="legend-grid">
                  {ALL_SECTORS.map((s) => {
                    const active = activeSectors.has(s);
                    return (
                      <button
                        key={s}
                        id={`legend-sector-${s}`}
                        type="button"
                        aria-pressed={active}
                        className={`legend-item-btn ${active ? "active" : "inactive"}`}
                        onClick={() => handleToggleSector(s)}
                      >
                        <span className="legend-dot" style={{ backgroundColor: SECTOR_META[s].color }} />
                        <span>{SECTOR_META[s].label.split(" ")[0]}</span>
                      </button>
                    );
                  })}
                </div>
                <div className="legend-edges">
                  <div className="legend-header" style={{ marginBottom: 2 }}>
                    <div className="legend-title">Kanten · An/Aus</div>
                    {activeEdgeTypes.size < LEGEND_EDGE_TYPES.length && (
                      <button
                        id="reset-edges-btn"
                        type="button"
                        className="legend-reset-link"
                        onClick={() => setActiveEdgeTypes(new Set(LEGEND_EDGE_TYPES))}
                      >
                        Alle
                      </button>
                    )}
                  </div>
                  {LEGEND_EDGE_TYPES.map((edgeType) => {
                    const active = activeEdgeTypes.has(edgeType);
                    return (
                      <button
                        key={edgeType}
                        id={`legend-edge-${edgeType}`}
                        type="button"
                        aria-pressed={active}
                        className={`legend-item-btn ${active ? "active" : "inactive"}`}
                        onClick={() => handleToggleEdgeType(edgeType)}
                      >
                        <span className="legend-line" style={{ backgroundColor: EDGE_META[edgeType].color }} />
                        <span>{EDGE_META[edgeType].label}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            <button
              id="toggle-legend-btn"
              type="button"
              className={`legend-toggle-btn ${legendOpen ? "active" : ""}`}
              aria-expanded={legendOpen}
              aria-controls="graph-legend-card"
              onClick={() => setLegendOpen((v) => !v)}
            >
              <Layers size={14} />
              <span>Legende</span>
            </button>
          </div>
        </div>

        {selectedNode && (
          <DetailInspector
            node={selectedNode}
            dossier={selectedDossier}
            loading={dossierLoading}
            egoMode={egoMode}
            onToggleEgoMode={() => setEgoMode((v) => !v)}
            onSetPathSource={(id) => {
              setPathSourceId(id);
              setPathfinderOpen(true);
            }}
            onSetPathTarget={(id) => {
              setPathTargetId(id);
              setPathfinderOpen(true);
            }}
            onJumpToOrg={handleSelectAndFly}
            onClose={() => setSelectedId(null)}
          />
        )}
      </main>
    </div>
  );
}
