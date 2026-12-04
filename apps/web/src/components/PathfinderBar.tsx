import { ArrowRight, Route, X } from "lucide-react";
import type { GraphNode, ShortestPathResult } from "@eu-ftm/core";

interface PathfinderBarProps {
  sourceNode: GraphNode | null;
  targetNode: GraphNode | null;
  pathResult: ShortestPathResult | null;
  onClear: () => void;
  onClose: () => void;
  onFocusNode: (id: string) => void;
}

export function PathfinderBar({
  sourceNode,
  targetNode,
  pathResult,
  onClear,
  onClose,
  onFocusNode,
}: PathfinderBarProps) {
  return (
    <section id="pathfinder-bar" className="pathfinder-bar" aria-label="Pfadfinder Follow the Money">
      <div className="pathfinder-header">
        <h2 className="pathfinder-title">
          <Route size={15} color="#B91C1C" />
          Pfadfinder („Follow the Money“)
        </h2>
        <button
          id="close-pathfinder-btn"
          type="button"
          className="icon-btn"
          onClick={onClose}
          aria-label="Pfadfinder schließen"
        >
          <X size={15} />
        </button>
      </div>

      <div className="pathfinder-inputs">
        <div className="pathfinder-slot">
          <span className="pathfinder-slot-label">Startknoten</span>
          <span id="pathfinder-source-label" className="pathfinder-slot-val">
            {sourceNode ? `${sourceNode.label} (${sourceNode.country || "EU"})` : "Knoten wählen → „Als Start“"}
          </span>
        </div>
        <div className="pathfinder-slot">
          <span className="pathfinder-slot-label">Zielknoten</span>
          <span id="pathfinder-target-label" className="pathfinder-slot-val">
            {targetNode ? `${targetNode.label} (${targetNode.country || "EU"})` : "Zweiten Knoten wählen → „Als Ziel“"}
          </span>
        </div>
        <button id="clear-pathfinder-btn" type="button" className="btn-editorial" onClick={onClear}>
          Reset
        </button>
      </div>

      {sourceNode && targetNode && pathResult && (
        <div id="pathfinder-result" className="pathfinder-hops">
          {pathResult.found ? (
            <>
              <span className="badge badge-overlap">
                {pathResult.hops} {pathResult.hops === 1 ? "Hop" : "Hops"}
              </span>
              {pathResult.nodes.map((n, i) => (
                <span key={n.id} style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                  <button
                    type="button"
                    className="hop-node-btn"
                    onClick={() => onFocusNode(n.id)}
                  >
                    {n.label}
                  </button>
                  {i < pathResult.edges.length && (
                    <>
                      <ArrowRight size={12} color="#767D8C" />
                      <span className="hop-edge-tag" title={pathResult.edges[i]?.label}>
                        {pathResult.edges[i]?.edge_type === "AFFILIATED_GROUP"
                          ? "Konzernverbund"
                          : pathResult.edges[i]?.edge_type === "REPRESENTS"
                            ? "Mandat"
                            : (() => {
                                const count = pathResult.edges[i]?.weight ?? 0;
                                return `${count} ${count === 1 ? "gem. Projekt" : "gem. Projekte"}`;
                              })()}
                      </span>
                      <ArrowRight size={12} color="#767D8C" />
                    </>
                  )}
                </span>
              ))}
            </>
          ) : (
            <span className="list-item-sub">
              Kein direkter Evidenz-Pfad im aktuellen Backbone-Graph gefunden.
            </span>
          )}
        </div>
      )}
    </section>
  );
}
