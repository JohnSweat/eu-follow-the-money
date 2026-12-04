# eu-follow-the-money

**Follow the Money · EU** verknüpft und visualisiert EU-Lobbyismus (**EU-Transparenzregister**) und EU-Fördermittel (**Financial Transparency System 2021–2025** & **CORDIS Horizon Europe 2021–2027**, angereichert über **ROR v2**) als interaktiven **Knowledge-Graph-Explorer** auf GitHub Pages — **ohne AI-Dependency und ohne API-Keys**.

## Highlights

- **0 AI, 100 % auditierbar:** 2-Ebenen-Entity-Resolution (`LegalEntity` vs. `CorporateGroup`) mit exakter VAT-Brücke (`FTS ↔ CORDIS`), IDF-gewichteter Namensähnlichkeit (Abwertung Brüsseler Sammelbegriffe), Fellegi-Sunter-Probabilistik (Splink/DuckDB), lokalem ROR-v2-Bulk-Dump, kuratierter `overrides.yml`, 5 Pydantic-generierten JSON Schemas (`schemas/`) sowie automatisiertem 64-Fälle-Golden-Evaluation-Set (`Precision ≥ 0.95`) und Live-Artefakt-Integritätstests.
- **Hairball-freies `Org ↔ Org`-Backbone (`igraph` + `leidenalg`, ohne NetworkX):** 5 EU-Politikfeld-Lenses als Knoten-Attribute & Filter, deterministische Leiden-Communities, PageRank & Betweenness-Zentralität, geprunte Konsortial- (`CO_PARTICIPATES` `≥ 2` gem. Horizon-Projekte, Top-8 pro Knoten), Konzernverbund- (`AFFILIATED_GROUP`) und strikte Mandats-Kanten (`REPRESENTS`). Projekte & FTS-Programme klappen on-demand im **1-Hop-Ego-Graph** auf.
- **Helles Editorial-UI (Sigma.js v3 WebGL + Graphology):** 60-FPS-Vollbildgraph mit vorberechnetem ForceAtlas2-Layout, Ranking-Drawer, MiniSearch, Pfadfinder („Follow the Money“), Konzern-Rollup, sauber getrennten Zeithorizonten und Match-Audit-Tab.
- **Lokaler TypeScript-Graph-MCP-Server (`packages/mcp-server`):** Liest direkt aus den kompakten JSON-Shards (`apps/web/public/data/`) und bietet **7** deterministische, schreibgeschützte Traversal- & Audit-Tools für externe MCP-Clients: `find_entity`, `ego_graph`, `shortest_path`, `inspect_match`, `top_overlap_by_lens`, `list_clients_and_groups` und `get_graph_meta`.

## Schnellstart

Aktuelle Graph-Snapshots liegen bereits vorgebaut unter `apps/web/public/data/` (monatliche Aktualisierung via GitHub Actions). Für lokale Exploration ist Schritt 3 optional.

```bash
# 1. Abhängigkeiten installieren (Python 3.12 + Node >= 22 / pnpm 12)
uv sync --extra dev
pnpm install

# 2. TypeScript-Pakete & Web-App bauen (erzeugt u. a. @eu-ftm/core und @eu-ftm/mcp-server)
pnpm build

# 3. Optional: Pipeline + ForceAtlas2-Layout neu ausführen (lädt TR, FTS 2021–2025, CORDIS & ROR)
pnpm run pipeline:run

# 4. Tests & Qualitätsprüfungen (Python Golden Eval + Artefakt-Integrität, TS Typecheck, Core & MCP Tests)
uv run pytest -v          # oder: pnpm run pipeline:test
pnpm typecheck
pnpm test
pnpm build:pages          # GitHub-Pages-Subpath-Build prüfen

# 5. Web-App lokal starten
pnpm dev

# 6. Lokalen Graph-MCP-Server starten (Stdio, benötigt vorheriges `pnpm build`)
pnpm run mcp:start
```

Details zu Architektur, Daten-Quirks und Methodik stehen in [ARCHITECTURE.md](./ARCHITECTURE.md).
