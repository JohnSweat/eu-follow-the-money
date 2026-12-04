import { useEffect, useRef, useState } from "react";
import { Building2, ExternalLink, GitFork, Network, ShieldCheck, X } from "lucide-react";
import {
  SECTOR_META,
  formatEurCompact,
  formatEurRange,
  type GraphNode,
  type OrgDossier,
} from "@eu-ftm/core";

type InspectorTab = "overview" | "projects" | "audit";

interface DetailInspectorProps {
  node: GraphNode;
  dossier: OrgDossier | null;
  loading: boolean;
  egoMode: boolean;
  onToggleEgoMode: () => void;
  onSetPathSource: (id: string) => void;
  onSetPathTarget: (id: string) => void;
  onJumpToOrg: (id: string) => void;
  onClose: () => void;
}

const DEFAULT_FTS_YEARS = ["2021", "2022", "2023", "2024", "2025"] as const;

function pluralDe(count: number, singular: string, plural: string): string {
  return `${count} ${count === 1 ? singular : plural}`;
}

function toRorHref(rorId: string): string {
  if (/^https?:\/\//i.test(rorId)) return rorId;
  if (/^ror\.org\//i.test(rorId)) return `https://${rorId}`;
  return `https://ror.org/${rorId.replace(/^\/+/, "")}`;
}

function formatShortRor(rorId: string): string {
  const stripped = rorId.replace(/^https?:\/\//i, "").replace(/\/+$/, "");
  return stripped.startsWith("ror.org/") ? stripped : `ror.org/${stripped}`;
}

export function DetailInspector({
  node,
  dossier,
  loading,
  egoMode,
  onToggleEgoMode,
  onSetPathSource,
  onSetPathTarget,
  onJumpToOrg,
  onClose,
}: DetailInspectorProps) {
  const [tab, setTab] = useState<InspectorTab>("overview");
  const bodyRef = useRef<HTMLDivElement | null>(null);
  const sectorInfo = SECTOR_META[node.sector];

  useEffect(() => {
    const el = bodyRef.current;
    if (!el) return;
    if (typeof el.scrollTo === "function") {
      el.scrollTo({ top: 0, behavior: "smooth" });
    } else {
      el.scrollTop = 0;
    }
  }, [node.id, tab]);

  const ftsYearAxis = (() => {
    if (!dossier) return [...DEFAULT_FTS_YEARS];
    const baseYears =
      dossier.fts_years.length > 0
        ? dossier.fts_years.map((y) => String(y))
        : [...DEFAULT_FTS_YEARS];
    return Array.from(new Set([...baseYears, ...Object.keys(dossier.fts_by_year)])).sort(
      (a, b) => Number(a) - Number(b),
    );
  })();
  const ftsYearsEntries: Array<[string, number]> = dossier
    ? ftsYearAxis.map((yr) => [yr, dossier.fts_by_year[yr] ?? 0])
    : [];
  const maxYearAmt = ftsYearsEntries.reduce((m, [, v]) => Math.max(m, v), 1);
  const ftsTotal = dossier?.fts_total_eur ?? 0;
  const horizonPct = ftsTotal > 0 ? Math.min(100, ((dossier?.fts_horizon_eur ?? 0) / ftsTotal) * 100) : 0;

  return (
    <aside id="detail-inspector" className="detail-inspector" aria-label="Organisations-Dossier">
      <div className="inspector-header">
        <div className="inspector-badges">
          <span
            className="badge"
            style={{ backgroundColor: sectorInfo.bgTint, color: sectorInfo.color, borderColor: "transparent" }}
          >
            {sectorInfo.label}
          </span>
          <span className="badge">{node.country || "EU"}</span>
          <span className="badge">Cluster #{node.community_id}</span>
          {(node.overlap_kind === "direct" || node.overlap_kind === "group") && (
            <span className="badge badge-overlap">
              {node.overlap_kind === "direct" ? "Direkt-Overlap" : "Konzern-Overlap"}
            </span>
          )}
          {node.match_tier === "review" && (
            <span className="badge badge-review">Review-Match ({Math.round(node.match_probability * 100)}%)</span>
          )}
        </div>

        <div className="inspector-title-row">
          <h2 id="inspector-org-title" className="inspector-title">
            {node.label}
          </h2>
          <button
            id="close-inspector-btn"
            type="button"
            className="icon-btn"
            onClick={onClose}
            aria-label="Inspektor schließen"
          >
            <X size={17} />
          </button>
        </div>

        <div className="inspector-actions">
          <button
            id="toggle-ego-btn"
            type="button"
            className={`btn-editorial ${egoMode ? "active" : ""}`}
            onClick={onToggleEgoMode}
          >
            <Network size={13} />
            {egoMode ? "Ego-Graph beenden" : "1-Hop Ego-Graph"}
          </button>
          <button
            id="set-path-source-btn"
            type="button"
            className="btn-editorial"
            onClick={() => onSetPathSource(node.id)}
          >
            <GitFork size={13} />
            Als Start
          </button>
          <button
            id="set-path-target-btn"
            type="button"
            className="btn-editorial"
            onClick={() => onSetPathTarget(node.id)}
          >
            Als Ziel
          </button>
        </div>

        {dossier && (
          <div className="ext-links">
            {dossier.tr_id && (
              <a
                href={`https://transparency-register.europa.eu/searchregister-or-update/organisation-detail_en?id=${encodeURIComponent(dossier.tr_id)}`}
                target="_blank"
                rel="noreferrer"
              >
                Transparenzregister <ExternalLink size={11} />
              </a>
            )}
            {dossier.pic && (
              <a
                href={`https://cordis.europa.eu/search?q=contenttype%3D%27project%27%20AND%20frameworkProgramme%3D%27HORIZON%27%20AND%20%27${encodeURIComponent(dossier.pic)}%27`}
                target="_blank"
                rel="noreferrer"
              >
                CORDIS PIC {dossier.pic} <ExternalLink size={11} />
              </a>
            )}
            {dossier.ror_id && (
              <a href={dossier.ror_id} target="_blank" rel="noreferrer">
                ROR <ExternalLink size={11} />
              </a>
            )}
            {dossier.website && dossier.website.startsWith("http") && (
              <a href={dossier.website} target="_blank" rel="noreferrer">
                Website <ExternalLink size={11} />
              </a>
            )}
          </div>
        )}
      </div>

      <div className="inspector-tabs" role="tablist">
        <button
          id="tab-overview"
          type="button"
          role="tab"
          aria-selected={tab === "overview"}
          className={`inspector-tab ${tab === "overview" ? "active" : ""}`}
          onClick={() => setTab("overview")}
        >
          Geldflüsse &amp; Konzern
        </button>
        <button
          id="tab-projects"
          type="button"
          role="tab"
          aria-selected={tab === "projects"}
          className={`inspector-tab ${tab === "projects" ? "active" : ""}`}
          onClick={() => setTab("projects")}
        >
          Projekte &amp; Mandate
        </button>
        <button
          id="tab-audit"
          type="button"
          role="tab"
          aria-selected={tab === "audit"}
          className={`inspector-tab ${tab === "audit" ? "active" : ""}`}
          onClick={() => setTab("audit")}
        >
          Match-Audit
        </button>
      </div>

      <div ref={bodyRef} className="inspector-body">
        {loading && <div className="list-item-sub">Lade Organisations-Dossier…</div>}

        {!loading && dossier && tab === "overview" && (
          <>
            {/* Time Horizon 1: Transparency Register */}
            <section className="dossier-section">
              <div className="section-kicker">
                <span>1. Lobbying (TR · letztes Geschäftsjahr)</span>
                <span>{dossier.tr_fin_period || (dossier.tr_id ? "Aktiv" : "Nicht registriert")}</span>
              </div>
              {dossier.tr_id ? (
                <>
                  <div className="kpi-grid">
                    <div className="kpi-box">
                      <div className="kpi-label">
                        {dossier.tr_fin_kind === "consultancy_revenue"
                          ? "Lobby-Umsatz (Spanne)"
                          : dossier.tr_fin_kind === "ngo_total_budget"
                            ? "Gesamtbudget (TR)"
                            : "Lobby-Budget / Jahr"}
                      </div>
                      <div className="kpi-value">
                        {formatEurRange(
                          dossier.tr_lobby_min_eur,
                          dossier.tr_lobby_max_eur,
                          dossier.tr_lobby_mid_eur,
                        )}
                      </div>
                      <div className="kpi-sub">
                        {dossier.tr_fte > 0 ? `${dossier.tr_fte} FTE` : "FTE n/a"}
                        {dossier.tr_ep_passes > 0
                          ? ` · ${pluralDe(dossier.tr_ep_passes, "EP-Ausweis", "EP-Ausweise")}`
                          : ""}
                      </div>
                    </div>
                    <div className="kpi-box">
                      <div className="kpi-label">TR Selbstauskunft EU-Grants</div>
                      <div className="kpi-value">{formatEurCompact(dossier.tr_eu_grants_eur)}</div>
                      <div className="kpi-sub">Cross-Check vs. FTS/CORDIS</div>
                    </div>
                  </div>
                  {dossier.is_broad_umbrella && (
                    <div className="list-item-sub">
                      Hinweis: Dachverband / „Alles-Ankreuzer“ ({pluralDe(dossier.tr_interests.length, "Politikfeld", "Politikfelder")} im TR angegeben).
                    </div>
                  )}
                </>
              ) : (
                <div className="list-item-sub">
                  Diese Rechtseinheit ist nicht eigenständig im EU-Transparenzregister gemeldet
                  {dossier.corporate_group?.group_overlap
                    ? " — Lobbying erfolgt über eine verbundene Konzerngesellschaft (siehe unten)."
                    : "."}
                </div>
              )}
            </section>

            {/* Time Horizon 2: FTS Direct Management */}
            <section className="dossier-section">
              <div className="section-kicker">
                <span>2. EU-Haushalt Direktzahlungen (FTS)</span>
                <span>
                  {ftsYearAxis.length > 0
                    ? `${ftsYearAxis[0]}–${ftsYearAxis[ftsYearAxis.length - 1]}`
                    : "2021–2025"}
                </span>
              </div>
              <div className="kpi-grid">
                <div className="kpi-box">
                  <div className="kpi-label">FTS Ø / Jahr</div>
                  <div className="kpi-value">{formatEurCompact(dossier.fts_annual_avg_eur)}</div>
                  <div className="kpi-sub">Summe: {formatEurCompact(dossier.fts_total_eur)}</div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">Davon Nicht-Horizon (FTS)</div>
                  <div className="kpi-value">{formatEurCompact(dossier.fts_non_horizon_eur)}</div>
                  <div className="kpi-sub">Horizon in FTS: {formatEurCompact(dossier.fts_horizon_eur)}</div>
                </div>
              </div>
              {ftsTotal > 0 && (
                <>
                  <div className="split-bar-track" title="Anteil Horizon vs. übrige EU-Programme in FTS">
                    <div className="split-bar-horizon" style={{ width: `${horizonPct}%` }} />
                    <div className="split-bar-other" style={{ width: `${100 - horizonPct}%` }} />
                  </div>
                  <div className="sparkbars" aria-label="FTS Jahresverlauf">
                    {ftsYearsEntries.map(([yr, val]) => {
                      const isZero = val <= 0;
                      const heightPx = isZero ? 2 : Math.max(6, Math.round((val / maxYearAmt) * 36));
                      const tooltip = isZero ? `${yr}: €0` : `${yr}: ${formatEurCompact(val)}`;
                      return (
                        <div key={yr} className="sparkbar-col" title={tooltip}>
                          <div
                            className={`sparkbar-rect${isZero ? " sparkbar-rect-zero" : ""}`}
                            style={{ height: `${heightPx}px` }}
                          />
                          <span className="sparkbar-year">{yr}</span>
                        </div>
                      );
                    })}
                  </div>
                </>
              )}
            </section>

            {/* Time Horizon 3: CORDIS Horizon Europe */}
            <section className="dossier-section">
              <div className="section-kicker">
                <span>3. Forschung (CORDIS Horizon Europe)</span>
                <span>Laufzeit 2021–2027</span>
              </div>
              <div className="kpi-grid">
                <div className="kpi-box">
                  <div className="kpi-label">EC-Beitrag (Laufzeit)</div>
                  <div className="kpi-value">{formatEurCompact(dossier.cordis_total_eur)}</div>
                  <div className="kpi-sub">Getrennt von FTS ausgewiesen</div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">Horizon-Projekte</div>
                  <div className="kpi-value">{dossier.cordis_project_count}</div>
                  <div className="kpi-sub">davon {dossier.cordis_coordinator_count}× Koordinator</div>
                </div>
              </div>
            </section>

            {/* Level 2: CorporateGroup Rollup */}
            {dossier.corporate_group && (
              <section id="corporate-group-rollup" className="dossier-section">
                <div className="section-kicker">
                  <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
                    <Building2 size={12} />
                    Konzern-Verbund: {dossier.corporate_group.label}
                  </span>
                  <span>{pluralDe(dossier.corporate_group.members.length, "Einheit", "Einheiten")}</span>
                </div>
                <div className="kpi-grid">
                  <div className="kpi-box">
                    <div className="kpi-label">Verbund Lobby (TR/Jahr)</div>
                    <div className="kpi-value">{formatEurCompact(dossier.corporate_group.total_lobby_mid_eur)}</div>
                  </div>
                  <div className="kpi-box">
                    <div className="kpi-label">Verbund CORDIS (21–27)</div>
                    <div className="kpi-value">{formatEurCompact(dossier.corporate_group.total_cordis_eur)}</div>
                  </div>
                </div>
                <div className="list-stack">
                  {dossier.corporate_group.members.map((m) => (
                    <button
                      key={m.id}
                      type="button"
                      className="list-item-card list-item-clickable"
                      onClick={() => onJumpToOrg(m.id)}
                    >
                      <div className="list-item-top">
                        <span className="list-item-title">
                          {m.label} ({m.country || "EU"})
                        </span>
                        <span className="list-item-amount">
                          {m.cordis_total_eur > 0
                            ? formatEurCompact(m.cordis_total_eur)
                            : formatEurCompact(m.tr_lobby_mid_eur)}
                        </span>
                      </div>
                      <div className="list-item-sub">
                        {[
                          m.has_tr ? "TR Lobby" : null,
                          m.has_fts ? `FTS Ø ${formatEurCompact(m.fts_annual_avg_eur)}` : null,
                          m.has_cordis ? `CORDIS ${formatEurCompact(m.cordis_total_eur)}` : null,
                        ]
                          .filter(Boolean)
                          .join(" · ")}
                      </div>
                    </button>
                  ))}
                </div>
              </section>
            )}
          </>
        )}

        {!loading && dossier && tab === "projects" && (
          <>
            <section className="dossier-section">
              <div className="section-kicker">
                <span>Top Horizon-Europe-Projekte</span>
                <span>{dossier.cordis_project_count} gesamt</span>
              </div>
              {dossier.cordis_top_projects.length === 0 ? (
                <div className="list-item-sub">Keine Horizon-Europe-Projektbeteiligungen zugeordnet.</div>
              ) : (
                <div className="list-stack">
                  {dossier.cordis_top_projects.slice(0, 12).map((p) => (
                    <a
                      key={p.project_id}
                      href={`https://cordis.europa.eu/project/id/${encodeURIComponent(p.project_id)}`}
                      target="_blank"
                      rel="noreferrer"
                      className="list-item-card list-item-clickable"
                    >
                      <div className="list-item-top">
                        <span className="list-item-title">
                          {p.acronym || p.project_id} ({p.role}) <ExternalLink size={10} style={{ verticalAlign: "middle" }} />
                        </span>
                        <span className="list-item-amount">{formatEurCompact(p.ec_contribution_eur)}</span>
                      </div>
                      <div className="list-item-sub">{p.title}</div>
                    </a>
                  ))}
                </div>
              )}
            </section>

            <section className="dossier-section">
              <div className="section-kicker">
                <span>FTS-Programme</span>
                <span>{pluralDe(dossier.fts_top_programmes.length, "Top-Programm", "Top-Programme")}</span>
              </div>
              {dossier.fts_top_programmes.length === 0 ? (
                <div className="list-item-sub">Keine FTS-Direktzahlungen im Zeitraum zugeordnet.</div>
              ) : (
                <div className="list-stack">
                  {dossier.fts_top_programmes.map((p) => (
                    <div key={p.name} className="list-item-card">
                      <div className="list-item-top">
                        <span className="list-item-title">{p.name}</span>
                        <span className="list-item-amount">{formatEurCompact(p.amount_eur)}</span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>

            <section id="fts-departments-section" className="dossier-section">
              <div className="section-kicker">
                <span>EU-Generaldirektionen &amp; Agenturen (FTS)</span>
                <span>{pluralDe(dossier.fts_top_departments.length, "Top-GD", "Top-GDs")}</span>
              </div>
              {dossier.fts_top_departments.length === 0 ? (
                <div className="list-item-sub">Keine EU-Generaldirektionen im Zeitraum zugeordnet.</div>
              ) : (
                <div className="list-stack">
                  {dossier.fts_top_departments.map((dept) => (
                    <div key={dept.name} className="list-item-card">
                      <div className="list-item-top">
                        <span className="list-item-title">{dept.name}</span>
                        <span className="list-item-amount">{formatEurCompact(dept.amount_eur)}</span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>

            {dossier.clients.length > 0 && (
              <section className="dossier-section">
                <div className="section-kicker">
                  <span>TR Kategorie-I-Mandanten</span>
                  <span>{dossier.clients.length} gemeldet</span>
                </div>
                <div className="list-stack">
                  {dossier.clients.slice(0, 20).map((c) =>
                    c.resolved_entity_id ? (
                      <button
                        key={c.name}
                        type="button"
                        className="list-item-card list-item-clickable"
                        onClick={() => onJumpToOrg(c.resolved_entity_id)}
                      >
                        <div className="list-item-top">
                          <span className="list-item-title">{c.name} ↗</span>
                          <span className="list-item-amount">
                            {formatEurRange(c.revenue_min_eur, c.revenue_max_eur, c.revenue_mid_eur)}
                          </span>
                        </div>
                        {c.proposal && <div className="list-item-sub">{c.proposal}</div>}
                      </button>
                    ) : (
                      <div key={c.name} className="list-item-card">
                        <div className="list-item-top">
                          <span className="list-item-title">{c.name}</span>
                          <span className="list-item-amount">
                            {formatEurRange(c.revenue_min_eur, c.revenue_max_eur, c.revenue_mid_eur)}
                          </span>
                        </div>
                        {c.proposal && <div className="list-item-sub">{c.proposal}</div>}
                      </div>
                    ),
                  )}
                </div>
              </section>
            )}
          </>
        )}

        {!loading && dossier && tab === "audit" && (
          <>
            <section className="dossier-section">
              <div className="section-kicker">
                <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
                  <ShieldCheck size={13} />
                  Quell-Identifikatoren (0 AI)
                </span>
                <span>Tier: {dossier.match_tier}</span>
              </div>
              <div className="kpi-grid">
                <div className="kpi-box">
                  <div className="kpi-label">TR-ID</div>
                  <div className="kpi-value" style={{ fontSize: 12 }}>
                    {dossier.tr_id || "–"}
                  </div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">CORDIS PIC</div>
                  <div className="kpi-value" style={{ fontSize: 12 }}>
                    {dossier.pic || "–"}
                  </div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">USt-IdNr. (VAT)</div>
                  <div className="kpi-value" style={{ fontSize: 12 }}>
                    {dossier.vat || "–"}
                  </div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">Domain / ROR</div>
                  {dossier.domain || dossier.ror_id ? (
                    <>
                      <div className="kpi-value" style={{ fontSize: 12, wordBreak: "break-word" }}>
                        {dossier.domain || (
                          <a
                            href={toRorHref(dossier.ror_id)}
                            target="_blank"
                            rel="noreferrer"
                            className="audit-inline-link"
                          >
                            {formatShortRor(dossier.ror_id)}
                          </a>
                        )}
                      </div>
                      {dossier.domain && dossier.ror_id && (
                        <div className="kpi-sub">
                          <a
                            href={toRorHref(dossier.ror_id)}
                            target="_blank"
                            rel="noreferrer"
                            className="audit-inline-link"
                          >
                            {formatShortRor(dossier.ror_id)}
                          </a>
                        </div>
                      )}
                    </>
                  ) : (
                    <div className="kpi-value" style={{ fontSize: 12 }}>
                      –
                    </div>
                  )}
                </div>
              </div>
            </section>

            <section className="dossier-section">
              <div className="section-kicker">
                <span>Entity-Resolution-Beweiskette</span>
                <span>{pluralDe(dossier.match_evidences.length, "Nachweis", "Nachweise")}</span>
              </div>
              {dossier.match_evidences.length === 0 ? (
                <div className="list-item-sub">
                  Einzelquelle ohne direkten Rechtseinheiten-Merge (ggf. über Konzernverbund verknüpft).
                </div>
              ) : (
                <div className="list-stack">
                  {dossier.match_evidences.map((ev, i) => (
                    <div key={`${ev.source_pair}-${i}`} className="list-item-card">
                      <div className="list-item-top">
                        <span className="list-item-title">
                          {ev.source_pair} · {ev.rule}
                        </span>
                        <span className="list-item-amount">p = {(ev.probability * 100).toFixed(1)}%</span>
                      </div>
                      <div className="list-item-sub">
                        {ev.left_name} ↔ {ev.right_name}
                      </div>
                      <div className="audit-weights">
                        {Object.entries(ev.bayes_weights).map(([k, v]) => (
                          <span key={k} className="weight-pill">
                            {k}: {v}
                          </span>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>
          </>
        )}
      </div>
    </aside>
  );
}
