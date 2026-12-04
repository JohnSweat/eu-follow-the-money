import { useMemo, useState } from "react";
import { ChevronLeft, ListOrdered } from "lucide-react";
import { SECTOR_META, formatEurCompact, type RankingItem } from "@eu-ftm/core";

type SortKey = "overlap_score" | "tr_lobby_mid_eur" | "fts_annual_avg_eur" | "cordis_total_eur" | "betweenness";

interface RankingDrawerProps {
  items: RankingItem[];
  visibleNodeIds: Set<string>;
  selectedId: string | null;
  open: boolean;
  onToggleOpen: () => void;
  onSelectOrg: (id: string) => void;
}

export function RankingDrawer({
  items,
  visibleNodeIds,
  selectedId,
  open,
  onToggleOpen,
  onSelectOrg,
}: RankingDrawerProps) {
  const [sortKey, setSortKey] = useState<SortKey>("overlap_score");

  const { filtered, totalCount } = useMemo(() => {
    const out = items.filter((item) => visibleNodeIds.has(item.id));
    out.sort((a, b) => b[sortKey] - a[sortKey]);
    return {
      filtered: out.slice(0, 60),
      totalCount: out.length,
    };
  }, [items, visibleNodeIds, sortKey]);

  if (!open) {
    return (
      <button
        id="open-ranking-drawer-btn"
        type="button"
        className="btn-editorial drawer-reopen-btn"
        onClick={onToggleOpen}
      >
        <ListOrdered size={14} />
        Top-Akteure
      </button>
    );
  }

  function formatMetric(item: RankingItem): string {
    if (sortKey === "overlap_score") return item.overlap_score > 0 ? `${item.overlap_score.toFixed(1)} Pkt.` : "–";
    if (sortKey === "tr_lobby_mid_eur") return formatEurCompact(item.tr_lobby_mid_eur);
    if (sortKey === "fts_annual_avg_eur") return formatEurCompact(item.fts_annual_avg_eur);
    if (sortKey === "cordis_total_eur") return formatEurCompact(item.cordis_total_eur);
    return item.betweenness.toFixed(3);
  }

  return (
    <aside id="ranking-drawer" className="ranking-drawer" aria-label="Top-Akteure Ranking">
      <div className="drawer-header">
        <div className="drawer-title-row">
          <h2
            className="drawer-title"
            title={
              totalCount > filtered.length
                ? `Top ${filtered.length} von ${totalCount.toLocaleString("de-DE")} gefilterten Akteuren`
                : undefined
            }
          >
            Top-Akteure ({totalCount.toLocaleString("de-DE")})
          </h2>
          <button
            id="close-ranking-drawer-btn"
            type="button"
            className="icon-btn"
            onClick={onToggleOpen}
            aria-label="Ranking-Leiste schließen"
          >
            <ChevronLeft size={16} />
          </button>
        </div>

        <select
          id="ranking-sort-select"
          className="control-select"
          value={sortKey}
          onChange={(e) => setSortKey(e.target.value as SortKey)}
          aria-label="Ranking sortieren nach"
        >
          <option value="overlap_score">Overlap-Score (Lobby × Förderung)</option>
          <option value="tr_lobby_mid_eur">Lobby-Budget (TR · letztes Jahr)</option>
          <option value="fts_annual_avg_eur">FTS-Zahlungen (Ø/Jahr)</option>
          <option value="cordis_total_eur">CORDIS Horizon Europe (2021–27)</option>
          <option value="betweenness">Netzwerk-Zentralität</option>
        </select>
      </div>

      <div className="ranking-list">
        {filtered.length === 0 ? (
          <div className="ranking-empty">Keine Akteure für die aktuellen Filter.</div>
        ) : (
          filtered.map((item, idx) => (
            <button
              key={item.id}
              type="button"
              className={`ranking-row ${selectedId === item.id ? "selected" : ""}`}
              onClick={() => onSelectOrg(item.id)}
            >
              <div className="ranking-row-top">
                <span className="ranking-rank">{idx + 1}.</span>
                <span className="ranking-name" title={item.label}>
                  {item.label}
                </span>
                <span className="ranking-metric">{formatMetric(item)}</span>
              </div>
              <div className="ranking-row-sub">
                <span
                  className="legend-dot"
                  style={{ backgroundColor: SECTOR_META[item.sector].color }}
                />
                <span>{item.country || "EU"}</span>
                <span>·</span>
                <span>
                  {item.overlap_kind === "direct"
                    ? "Direkt-Overlap"
                    : item.overlap_kind === "group"
                      ? "Konzern-Overlap"
                      : item.overlap_kind === "tr_only"
                        ? "Nur Lobby (TR)"
                        : "Nur Förderung"}
                </span>
              </div>
            </button>
          ))
        )}
      </div>
    </aside>
  );
}
