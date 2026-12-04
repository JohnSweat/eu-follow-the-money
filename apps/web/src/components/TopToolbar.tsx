import { useEffect, useMemo, useRef, useState } from "react";
import MiniSearch from "minisearch";
import { Route, Search, X } from "lucide-react";
import { SECTOR_META, type Meta, type SearchEntry } from "@eu-ftm/core";
import type { DensityTier, FocusPreset, SizeMetric } from "./GraphCanvas";

interface TopToolbarProps {
  meta: Meta;
  searchEntries: SearchEntry[];
  activeLenses: Set<string>;
  onToggleLens: (lensId: string) => void;
  onResetLenses: () => void;
  preset: FocusPreset;
  onSelectPreset: (p: FocusPreset) => void;
  densityTier: DensityTier;
  onDensityTierChange: (d: DensityTier) => void;
  sizeMetric: SizeMetric;
  onSizeMetricChange: (m: SizeMetric) => void;
  excludeUmbrellas: boolean;
  onToggleUmbrellas: (v: boolean) => void;
  showReviewMatches: boolean;
  onToggleReviewMatches: (v: boolean) => void;
  pathfinderOpen: boolean;
  onTogglePathfinder: () => void;
  onPickSearchResult: (id: string) => void;
}

const PRESET_OPTIONS: Array<{ id: FocusPreset; label: string }> = [
  { id: "all", label: "Alle Akteure" },
  { id: "overlap", label: "Lobby + Förderung" },
  { id: "groups", label: "Konzern-Netzwerke" },
  { id: "represents", label: "Agenturen & Mandate" },
  { id: "dach", label: "DACH-Fokus" },
];

const DENSITY_OPTIONS: Array<{ id: DensityTier; label: string; title: string }> = [
  { id: "compact", label: "Top 300", title: "Kompakter Start-Kern: Top 300 vernetzte Schwergewichte ohne isolierten Außenring" },
  { id: "medium", label: "Top 1.000", title: "Erweiterter vernetzter Kern (bis 1.000 Akteure, ohne isolierten Außenring)" },
  { id: "all", label: "Alle 3.200", title: "Gesamter Export inkl. isolierter Organisationen im Außenring" },
];

export function TopToolbar({
  meta,
  searchEntries,
  activeLenses,
  onToggleLens,
  onResetLenses,
  preset,
  onSelectPreset,
  densityTier,
  onDensityTierChange,
  sizeMetric,
  onSizeMetricChange,
  excludeUmbrellas,
  onToggleUmbrellas,
  showReviewMatches,
  onToggleReviewMatches,
  pathfinderOpen,
  onTogglePathfinder,
  onPickSearchResult,
}: TopToolbarProps) {
  const [query, setQuery] = useState("");
  const [focused, setFocused] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const blurTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (blurTimerRef.current !== null) {
        clearTimeout(blurTimerRef.current);
      }
    };
  }, []);

  const cancelPendingBlur = () => {
    if (blurTimerRef.current !== null) {
      clearTimeout(blurTimerRef.current);
      blurTimerRef.current = null;
    }
  };

  const miniSearch = useMemo(() => {
    const ms = new MiniSearch<SearchEntry>({
      fields: ["label", "acronym", "vat", "pic", "ror_id", "group", "projects", "country"],
      storeFields: ["id", "label", "acronym", "country", "sector", "group"],
      searchOptions: {
        boost: { label: 3, acronym: 2.5, group: 2, vat: 2, pic: 2 },
        prefix: true,
        fuzzy: 0.18,
        combineWith: "AND",
      },
    });
    ms.addAll(searchEntries);
    return ms;
  }, [searchEntries]);

  const results = useMemo(() => {
    const trimmed = query.trim();
    if (trimmed.length < 2) return [];
    return miniSearch.search(trimmed).slice(0, 12) as unknown as Array<SearchEntry>;
  }, [miniSearch, query]);

  const hasQuery = query.trim().length >= 2;
  const dropdownOpen = focused && hasQuery;

  const handleSelectResult = (item: SearchEntry) => {
    cancelPendingBlur();
    onPickSearchResult(item.id);
    setQuery(item.label);
    setFocused(false);
  };

  return (
    <header className="top-toolbar" role="banner">
      <div className="toolbar-row-primary">
        <div className="masthead">
          <h1>Follow the Money · EU</h1>
          <span className="masthead-subtitle">Lobby &amp; Förder-Graph · 0 AI</span>
        </div>

        <div className="search-box-wrap">
          <div className="search-input-shell">
            <Search size={14} color="#767D8C" aria-hidden="true" />
            <input
              ref={inputRef}
              id="global-entity-search"
              type="text"
              role="combobox"
              aria-expanded={dropdownOpen}
              aria-controls="search-results-list"
              aria-autocomplete="list"
              className="search-input"
              placeholder="Organisation, VAT, PIC, Konzern oder Projekt suchen…"
              value={query}
              onFocus={() => {
                cancelPendingBlur();
                setFocused(true);
              }}
              onBlur={() => {
                cancelPendingBlur();
                blurTimerRef.current = setTimeout(() => {
                  setFocused(false);
                  blurTimerRef.current = null;
                }, 180);
              }}
              onChange={(e) => {
                cancelPendingBlur();
                setQuery(e.target.value);
                setFocused(true);
              }}
              onKeyDown={(e) => {
                if (e.key === "Escape") {
                  cancelPendingBlur();
                  setFocused(false);
                } else if (e.key === "Enter" && dropdownOpen && results[0]) {
                  e.preventDefault();
                  handleSelectResult(results[0]);
                }
              }}
              aria-label="Organisationen im Knowledge Graph suchen"
            />
            {query && (
              <button
                type="button"
                className="search-clear-btn"
                onClick={() => {
                  setQuery("");
                  setFocused(true);
                  inputRef.current?.focus();
                }}
                aria-label="Suche leeren"
              >
                <X size={14} />
              </button>
            )}
          </div>
          {dropdownOpen && (
            <div id="search-results-list" className="search-results-dropdown" role="listbox">
              {results.length === 0 ? (
                <div className="search-result-meta" style={{ padding: "10px 12px" }}>
                  Keine passenden Organisationen gefunden.
                </div>
              ) : (
                results.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    role="option"
                    className="search-result-item"
                    onMouseDown={(e) => {
                      e.preventDefault();
                      handleSelectResult(item);
                    }}
                  >
                    <div>
                      <div className="search-result-name">{item.label}</div>
                      <div className="search-result-meta">
                        {SECTOR_META[item.sector]?.label}
                        {item.group ? ` · Verbund: ${item.group}` : ""}
                      </div>
                    </div>
                    <span className="badge">{item.country || "EU"}</span>
                  </button>
                ))
              )}
            </div>
          )}
        </div>

        <div className="toolbar-controls">
          <div className="density-segmented" role="group" aria-label="Detailgrad des Graphen">
            {DENSITY_OPTIONS.map((opt) => (
              <button
                key={opt.id}
                id={`density-${opt.id}`}
                type="button"
                title={opt.title}
                className={`density-btn ${densityTier === opt.id ? "active" : ""}`}
                onClick={() => onDensityTierChange(opt.id)}
              >
                {opt.label}
              </button>
            ))}
          </div>

          <label htmlFor="node-size-select" className="masthead-subtitle">
            Knotengröße
          </label>
          <select
            id="node-size-select"
            className="control-select"
            value={sizeMetric}
            onChange={(e) => onSizeMetricChange(e.target.value as SizeMetric)}
          >
            <option value="lobby">Lobby-Budget (TR/Jahr)</option>
            <option value="fts">FTS-Förderung (Ø/Jahr)</option>
            <option value="cordis">Horizon Europe (CORDIS)</option>
            <option value="betweenness">Zentralität (Betweenness)</option>
          </select>

          <button
            id="toggle-pathfinder-btn"
            type="button"
            className={`btn-editorial ${pathfinderOpen ? "accent-active" : ""}`}
            onClick={onTogglePathfinder}
          >
            <Route size={14} />
            Pfadfinder
          </button>
        </div>
      </div>

      <div className="toolbar-row-secondary">
        <div className="lens-strip" role="group" aria-label="5 EU-Themen-Lenses">
          {meta.lenses.map((lens) => {
            const isActive = activeLenses.has(lens.id);
            return (
              <button
                key={lens.id}
                id={`lens-chip-${lens.id}`}
                type="button"
                className={`lens-chip ${isActive ? "active" : ""}`}
                onClick={() => onToggleLens(lens.id)}
                title={`${lens.label} (${lens.overlap_count} Overlap-Akteure)`}
              >
                <span className="lens-dot" style={{ backgroundColor: lens.color }} />
                <span>{lens.short_label}</span>
                <span className="lens-count">{lens.node_count}</span>
              </button>
            );
          })}
          {activeLenses.size < meta.lenses.length && (
            <button type="button" className="preset-btn" onClick={onResetLenses}>
              Alle 5
            </button>
          )}
        </div>

        <div className="preset-strip" role="group" aria-label="Fokus-Presets">
          {PRESET_OPTIONS.map((opt) => (
            <button
              key={opt.id}
              id={`preset-${opt.id}`}
              type="button"
              className={`preset-btn ${preset === opt.id ? "active" : ""}`}
              onClick={() => onSelectPreset(opt.id)}
            >
              {opt.label}
            </button>
          ))}
        </div>

        <div className="toggle-strip">
          <label className="toggle-label" title={`Blendet Dachverbände mit ≥ ${meta.umbrella_interest_threshold} Politikfeldern aus`}>
            <input
              id="toggle-exclude-umbrellas"
              type="checkbox"
              checked={excludeUmbrellas}
              onChange={(e) => onToggleUmbrellas(e.target.checked)}
            />
            Ohne Alles-Ankreuzer
          </label>
          <label className="toggle-label" title="Zeigt unsichere Matches (p = 0,75–0,92) in Amber">
            <input
              id="toggle-review-matches"
              type="checkbox"
              checked={showReviewMatches}
              onChange={(e) => onToggleReviewMatches(e.target.checked)}
            />
            Review-Matches
          </label>
        </div>
      </div>
    </header>
  );
}
