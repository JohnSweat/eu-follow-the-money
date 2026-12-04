# Architektur — `eu-follow-the-money`

## Leitprinzipien

1. **Zero-AI, Zero-API-Key, 100 % deterministisch & auditierbar:**
   Weder Pipeline noch Web-App noch lokaler MCP-Server benötigen LLM-SDKs oder API-Keys. Entity Resolution kombiniert harte Identifier-Brücken (`vatNumber`, `PIC`, `ROR`), IDF-gewichtete Namensähnlichkeit (Abwertung Brüsseler Sammelbegriffe), Fellegi-Sunter-Probabilistik (Splink auf DuckDB), den lokalen ROR-v2-Bulk-Dump sowie kuratierte `overrides.yml` — jeder Match trägt eine nachvollziehbare Beweiskette (`MatchAudit`).
2. **2-Ebenen-Entitätsmodell (`LegalEntity` vs. `CorporateGroup`):**
   Juristisch getrennte Konzerngesellschaften (z. B. `Airbus (NL)` im Transparenzregister vs. `Airbus Operations GmbH (DE)` in CORDIS/FTS) werden nicht stillschweigend verschmolzen, sondern als eigene `LegalEntity`-Knoten über explizite `AFFILIATED_GROUP`-Kanten verknüpft und im Inspektor als Konzern-Rollup aggregiert.
3. **Hairball-freies `Org ↔ Org`-Backbone & ehrliche Zeithorizonte:**
   Die 5 EU-Politikfeld-Lenses sind Knoten-Attribute/Filter statt Super-Hub-Knoten. Im Hauptgraph liegen nur geprunte Evidenz-Kanten (`CO_PARTICIPATES` ≥ 2 gemeinsame Projekte, Top-8 pro Knoten, `AFFILIATED_GROUP`, hochpräzise `REPRESENTS`); Projekte & EU-Programme werden on-demand im 1-Hop-Ego-Graph aufgeklappt. TR-Jahresbudgets, FTS-Jahresdurchschnitte (2021–2025, getrennt nach Horizon vs. Nicht-Horizon) und CORDIS-Projektlaufzeit-Grants (2021–2027) werden strikt getrennt ausgewiesen.
4. **JSON-Schema als Single Source of Truth + Option A (TS-MCP auf JSON-Shards):**
   Pydantic-Modelle in Python exportieren `schemas/*.schema.json`; `packages/core`, `packages/mcp-server` und `apps/web` konsumieren dieselben kompakten JSON-Artefakte aus `apps/web/public/data/`. Die Parquet-Caches und Roh-Downloads bleiben im lokalen Cache (`pipeline/.cache`, `.gitignore`); Splink läuft In-Memory auf DuckDB.

## Monorepo-Übersicht

```text
pipeline/             Python 3.12 (uv) · Ingest, 2-Ebenen Entity Resolution, igraph+leidenalg Analytics, Export
schemas/              Pydantic-generierte JSON Schemas (Contract Single Source of Truth)
packages/
  core/               TypeScript-Typen, Zod-Validatoren, Pathfinder, Ego-Graph, ForceAtlas2-Layout-CLI
  mcp-server/         Lokaler Stdio TS-Graph-MCP-Server (Option A, liest JSON-Shards)
apps/
  web/                React 19 + Vite + Sigma.js v3 (WebGL) + Graphology + MiniSearch (helles Editorial-UI)
```

## Verifizierte EU-Open-Data-Quellen & Besonderheiten (Phase-0-Befunde)

- **EU-Transparenzregister (`odplastorganisationxml_en`, ~115 MB XML, ~18.200 Org.):**
  - Enthält illegale XML-1.0-Steuerzeichen-Referenzen → Streaming-Sanitizer in `tr_xml.py`.
  - 96,4 % haben eine registrable Domain, ~19 % kreuzen ≥ 15 Politikfelder an (`is_broad_umbrella: true`).
  - Finanzfelder variieren nach Kategorie (Kat. I: Umsatz + `<clients>`, Kat. II: Lobbykosten-Spanne, Kat. III: Gesamtbudget + selbst gemeldete `euGrants`).
- **Financial Transparency System (`2021–2025_FTS_dataset_en.xlsx`, je 14–22 MB):**
  - Rust-basiertes `calamine`/`fastexcel`-Einlesen via Polars + unveränderlicher Parquet-Cache für abgeschlossene Jahre.
  - Enthält `Project ID` & `Call ID` → exakte Trennung von `fts_horizon_eur` und `fts_non_horizon_eur` ohne Doppelzählung mit CORDIS!
  - Spaltennamen enthalten typografischen Apostroph (`Beneficiary’s contracted amount (EUR)`), Namen nutzen `*` als Zweisprachen-Trenner, und `EU Institution & Bodies` (Eigenbuchungen der Kommission) werden herausgefiltert.
- **CORDIS Horizon Europe (`cordis-HORIZONprojects-csv.zip`, ~37 MB, ~24.400 Projekte, ~36.200 PICs):**
  - Semikolon-getrennt mit Dezimalkomma (`2073781,25`).
  - 82,9 % mit VAT (starke Brücke zu FTS), aber nur 17,5 % mit URL → Lücke wird über ROR v2 + IDF-Namens-Matching geschlossen.
  - Exakte Cluster-Zuordnung über `legalBasis` (`HORIZON.2.1`..`2.6`), `topics.csv` und `euroSciVoc.csv`.
- **ROR v2 Bulk Dump (Zenodo `communities=ror-data`, ~41 MB ZIP → 60 MB CSV, ~152.300 Org.):**
  - Vollständig offline als In-Memory-Lookup-Index (0 API-Rate-Limits) inkl. `domains`, `links.type.website`, `aliases`, `wikidata` und `relationships` (`parent`/`child`).
