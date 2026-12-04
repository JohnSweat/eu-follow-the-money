#!/usr/bin/env node
/**
 * Local Stdio Graph-MCP-Server (Option A: zero AI dependencies, reads static JSON graph + org shards).
 * Exposes deterministic graph-traversal & match-audit tools for external MCP clients (GraphRAG-ready).
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { EdgeTypeSchema } from "@eu-ftm/core";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { z } from "zod";
import {
  KnowledgeGraphStore,
  MAX_EGO_NEIGHBORS,
  MAX_FIND_ENTITY_LIMIT,
  MAX_TOP_OVERLAP_LIMIT,
} from "./store.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FALLBACK_DATA_DIR = path.resolve(__dirname, "../../../apps/web/public/data");

function resolveDefaultDataDir(): string {
  const envDir = process.env.FTM_DATA_DIR?.trim();
  return envDir ? envDir : FALLBACK_DATA_DIR;
}

const READ_ONLY_TOOL_ANNOTATIONS = {
  readOnlyHint: true,
  idempotentHint: true,
  openWorldHint: false,
} as const;

function jsonToolResponse(payload: unknown) {
  return {
    content: [{ type: "text" as const, text: JSON.stringify(payload, null, 2) }],
  };
}

function isMainModule(): boolean {
  const entryArg = process.argv[1];
  if (!entryArg) return false;
  const selfPath = fileURLToPath(import.meta.url);
  try {
    return fs.realpathSync(entryArg) === fs.realpathSync(selfPath);
  } catch {
    return path.resolve(entryArg) === selfPath;
  }
}

export function createMcpServer(dataDir = resolveDefaultDataDir()): McpServer {
  const store = new KnowledgeGraphStore(dataDir);
  const server = new McpServer({
    name: "eu-follow-the-money-graph",
    version: "0.1.0",
  });

  server.registerTool(
    "find_entity",
    {
      description:
        "Suche Organisationen im EU-Follow-the-Money-Knowledge-Graph nach Name, Akronym, VAT, PIC, ROR-ID, Konzern oder Projekt-Akronym.",
      inputSchema: {
        query: z.string().trim().min(1),
        limit: z.number().int().min(1).max(MAX_FIND_ENTITY_LIMIT).default(10),
      },
      annotations: READ_ONLY_TOOL_ANNOTATIONS,
    },
    async ({ query, limit }) => jsonToolResponse(store.findEntity(query, limit)),
  );

  server.registerTool(
    "ego_graph",
    {
      description:
        "Liefere den 1-Hop-Ego-Graph einer Organisation inkl. Konsortialpartner, Konzerngesellschaften, Mandanten sowie Top-Horizon-Projekten und FTS-Programmen.",
      inputSchema: {
        entity_id: z.string().trim().min(1),
        max_neighbors: z.number().int().min(1).max(MAX_EGO_NEIGHBORS).default(25),
      },
      annotations: READ_ONLY_TOOL_ANNOTATIONS,
    },
    async ({ entity_id, max_neighbors }) =>
      jsonToolResponse(store.egoGraph(entity_id, max_neighbors)),
  );

  server.registerTool(
    "shortest_path",
    {
      description:
        "Finde den kürzesten Evidenz-Pfad („Follow the Money“) zwischen zwei Organisationen über Konsortien, Konzernverbünde und Lobby-Mandate (optional gefiltert nach Kantentypen).",
      inputSchema: {
        source_id: z.string().trim().min(1),
        target_id: z.string().trim().min(1),
        edge_types: z
          .array(EdgeTypeSchema)
          .min(1)
          .optional()
          .describe(
            "Optionale Filterung auf Kantentypen (CO_PARTICIPATES, AFFILIATED_GROUP, REPRESENTS).",
          ),
      },
      annotations: READ_ONLY_TOOL_ANNOTATIONS,
    },
    async ({ source_id, target_id, edge_types }) =>
      jsonToolResponse(store.shortestPath(source_id, target_id, edge_types)),
  );

  server.registerTool(
    "inspect_match",
    {
      description:
        "Prüfe die vollständige Entity-Resolution-Beweiskette (VAT, Domain, ROR, Fellegi-Sunter Bayes-Gewichte) sowie die sauber getrennten Zeithorizonte (TR vs. FTS vs. CORDIS).",
      inputSchema: {
        entity_id: z.string().trim().min(1),
      },
      annotations: READ_ONLY_TOOL_ANNOTATIONS,
    },
    async ({ entity_id }) => jsonToolResponse(store.inspectMatch(entity_id)),
  );

  server.registerTool(
    "top_overlap_by_lens",
    {
      description:
        "Liefere Top-Organisationen mit Lobby- und Förder-Overlap (direkt oder auf Konzernebene), optional gefiltert nach Themen-Lens und ohne Dachverbands-Umbrellas.",
      inputSchema: {
        lens_id: z.string().trim().min(1).optional(),
        exclude_umbrellas: z.boolean().default(false),
        limit: z.number().int().min(1).max(MAX_TOP_OVERLAP_LIMIT).default(15),
      },
      annotations: READ_ONLY_TOOL_ANNOTATIONS,
    },
    async ({ lens_id, exclude_umbrellas, limit }) =>
      jsonToolResponse(store.topOverlapByLens(lens_id, exclude_umbrellas, limit)),
  );

  server.registerTool(
    "list_clients_and_groups",
    {
      description:
        "Zeige Konzernverbund (Mutter-/Tochtergesellschaften) sowie TR-Kategorie-I-Mandantenbeziehungen (REPRESENTS) einer Organisation.",
      inputSchema: {
        entity_id: z.string().trim().min(1),
      },
      annotations: READ_ONLY_TOOL_ANNOTATIONS,
    },
    async ({ entity_id }) => jsonToolResponse(store.listClientsAndGroups(entity_id)),
  );

  server.registerTool(
    "get_graph_meta",
    {
      description:
        "Liefere Metadaten zum Knowledge Graph: Datenstand (generated_at), FTS-Jahre, Themen-Lenses mit Knoten-/Overlap-Zahlen sowie Pipeline-Entity-Resolution-Statistiken.",
      annotations: READ_ONLY_TOOL_ANNOTATIONS,
    },
    async () => jsonToolResponse(store.getMetaSummary()),
  );

  return server;
}

if (isMainModule()) {
  const server = createMcpServer();
  const transport = new StdioServerTransport();
  await server.connect(transport);
}
