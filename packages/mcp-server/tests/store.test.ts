import fs from "node:fs";
import path from "node:path";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { beforeAll, describe, expect, it } from "vitest";
import { createMcpServer } from "../src/index.js";
import {
  ENTITY_NOT_FOUND_MESSAGE,
  KnowledgeGraphStore,
  MAX_EGO_NEIGHBORS,
  MAX_FIND_ENTITY_LIMIT,
  MAX_TOP_OVERLAP_LIMIT,
} from "../src/store.js";

const DATA_DIR = path.resolve(import.meta.dirname, "../../../apps/web/public/data");
const HAS_DATA = fs.existsSync(path.join(DATA_DIR, "graph-core.json"));

const FRAUNHOFER_ID = "tr:35124436517-75";
const CNRS_ID = "tr:787054318177-33";
const AIRBUS_ID = "tr:2732167674-76";
const AIRBUS_OPS_SAS_ID = "pic:991247948";
const SAMSUNG_EU_ID = "tr:40471017282-57";
const SAMSUNG_UK_ID = "pic:999765712";
const FLEISHMAN_ID = "tr:56047191389-84";
const FTI_CONSULTING_ID = "tr:29896393398-67";
const UNKNOWN_ID = "tr:does-not-exist-999999";

describe.skipIf(!HAS_DATA)("@eu-ftm/mcp-server KnowledgeGraphStore integration", () => {
  let store: KnowledgeGraphStore;

  beforeAll(() => {
    store = new KnowledgeGraphStore(DATA_DIR);
  });

  describe("findEntity", () => {
    it("handles empty and whitespace-only queries safely", () => {
      expect(store.findEntity("")).toEqual([]);
      expect(store.findEntity("   \t\n  ")).toEqual([]);
    });

    it("clamps limit bounds deterministically", () => {
      expect(store.findEntity("a", 0).length).toBeLessThanOrEqual(1);
      expect(store.findEntity("a", -5).length).toBeLessThanOrEqual(1);
      expect(store.findEntity("a", 500).length).toBeLessThanOrEqual(MAX_FIND_ENTITY_LIMIT);
      expect(store.findEntity("a", Number.NaN).length).toBeLessThanOrEqual(10);
    });

    it("breaks score ties deterministically by combined financial signal", () => {
      const fraunhoferHits = store.findEntity("Fraunhofer", 5);
      expect(fraunhoferHits.length).toBeGreaterThanOrEqual(2);
      expect(fraunhoferHits[0]?.id).toBe(FRAUNHOFER_ID);

      const airbusHits = store.findEntity("Airbus", 10);
      expect(airbusHits.length).toBeGreaterThanOrEqual(5);
      // Exact label match ranks #1
      expect(airbusHits[0]?.id).toBe(AIRBUS_ID);
      // Prefix-matched subsidiaries rank by combined financial signal descending
      const subsidiaries = airbusHits.slice(1);
      const signals = subsidiaries.map(
        (h) => h.tr_lobby_mid_eur + h.cordis_total_eur + h.fts_annual_avg_eur,
      );
      expect(subsidiaries[0]?.id).toBe(AIRBUS_OPS_SAS_ID);
      for (let i = 1; i < signals.length; i += 1) {
        expect(signals[i - 1]!).toBeGreaterThanOrEqual(signals[i]!);
      }
    });

    it("resolves exact IDs, acronyms, and multi-whitespace queries", () => {
      const byId = store.findEntity(SAMSUNG_EU_ID, 5);
      expect(byId[0]?.id).toBe(SAMSUNG_EU_ID);

      const byAcronym = store.findEntity("CNRS", 5);
      expect(byAcronym[0]?.id).toBe(CNRS_ID);

      const spaced = store.findEntity("  airbus   defence  ", 5);
      expect(spaced.length).toBeGreaterThan(0);
      expect(spaced.every((h) => h.label.toLowerCase().includes("airbus"))).toBe(true);
    });
  });

  describe("egoGraph", () => {
    it("returns structured ego neighborhood with projects and programmes", () => {
      const ego = store.egoGraph(FRAUNHOFER_ID, 10);
      expect(ego.found).toBe(true);
      if (!ego.found) return;
      expect(ego.center.id).toBe(FRAUNHOFER_ID);
      expect(ego.neighbors.length).toBeGreaterThan(0);
      expect(ego.edges.length).toBeLessThanOrEqual(10);
      expect(ego.top_projects.length).toBeGreaterThan(0);
      expect(ego.top_fts_programmes.length).toBeGreaterThan(0);

      // Clamp excessive maxNeighbors safely
      const clamped = store.egoGraph(FRAUNHOFER_ID, 999);
      expect(clamped.found).toBe(true);
      if (!clamped.found) return;
      expect(clamped.edges.length).toBeLessThanOrEqual(MAX_EGO_NEIGHBORS);
    });

    it("returns structured not-found response for unknown entity_id", () => {
      const missing = store.egoGraph(UNKNOWN_ID, 10);
      expect(missing).toEqual({
        found: false,
        entity_id: UNKNOWN_ID,
        message: ENTITY_NOT_FOUND_MESSAGE,
      });
    });
  });

  describe("shortestPath", () => {
    it("finds shortest paths and enforces optional edgeTypes filter", () => {
      // Samsung EU <-> Samsung UK are linked via AFFILIATED_GROUP
      const groupPath = store.shortestPath(SAMSUNG_EU_ID, SAMSUNG_UK_ID, ["AFFILIATED_GROUP"]);
      expect(groupPath.found).toBe(true);
      expect(groupPath.hops).toBe(1);
      expect(groupPath.edges.every((e) => e.edge_type === "AFFILIATED_GROUP")).toBe(true);

      // Samsung EU has no CO_PARTICIPATES edges -> filtered path must not exist
      const copartOnly = store.shortestPath(SAMSUNG_EU_ID, SAMSUNG_UK_ID, ["CO_PARTICIPATES"]);
      expect(copartOnly.found).toBe(false);
      expect(copartOnly.hops).toBe(-1);

      // FTI Consulting Belgium -> Samsung EU is linked via REPRESENTS
      const repPath = store.shortestPath(FTI_CONSULTING_ID, SAMSUNG_EU_ID, ["REPRESENTS"]);
      expect(repPath.found).toBe(true);
      expect(repPath.hops).toBe(1);
      expect(repPath.edges[0]?.edge_type).toBe("REPRESENTS");

      // Restricting to AFFILIATED_GROUP should fail between consultancy and client
      const wrongFilter = store.shortestPath(FTI_CONSULTING_ID, SAMSUNG_EU_ID, [
        "AFFILIATED_GROUP",
      ]);
      expect(wrongFilter.found).toBe(false);
    });

    it("returns found: false for unknown nodes", () => {
      const res = store.shortestPath(UNKNOWN_ID, AIRBUS_ID);
      expect(res.found).toBe(false);
      expect(res.nodes).toEqual([]);
      expect(res.edges).toEqual([]);
    });
  });

  describe("inspectMatch", () => {
    it("verifies zero ngo_total_budget lobby inflation on Fraunhofer and CNRS", () => {
      for (const id of [FRAUNHOFER_ID, CNRS_ID]) {
        const res = store.inspectMatch(id);
        expect(res.found).toBe(true);
        if (!res.found) continue;

        expect(res.time_horizons.tr_last_closed_year.kind).toBe("ngo_total_budget");
        expect(res.time_horizons.tr_last_closed_year.lobby_min_eur).toBeNull();
        expect(res.time_horizons.tr_last_closed_year.lobby_max_eur).toBeNull();
        expect(res.time_horizons.tr_last_closed_year.lobby_mid_eur).toBe(0);
        expect(res.time_horizons.cordis_horizon_europe_2021_2027.project_count).toBeGreaterThan(
          100,
        );
        expect(
          res.time_horizons.cordis_horizon_europe_2021_2027.total_ec_contribution_eur,
        ).toBeGreaterThan(100_000_000);
      }
    });

    it("exposes Airbus corporate group rollup and Samsung group overlap cleanly", () => {
      const airbus = store.inspectMatch(AIRBUS_ID);
      expect(airbus.found).toBe(true);
      if (airbus.found) {
        expect(airbus.corporate_group).not.toBeNull();
        expect(airbus.corporate_group?.label).toBe("Airbus SE");
        expect(airbus.corporate_group?.group_overlap).toBe(true);
        expect(airbus.corporate_group?.members.length).toBeGreaterThanOrEqual(10);
        expect(airbus.corporate_group?.total_cordis_eur).toBeGreaterThan(100_000_000);
        expect(airbus.corporate_group?.total_lobby_mid_eur).toBeGreaterThan(1_000_000);
      }

      const samsung = store.inspectMatch(SAMSUNG_EU_ID);
      expect(samsung.found).toBe(true);
      if (samsung.found) {
        expect(samsung.overlap_kind).toBe("group");
        expect(samsung.corporate_group).not.toBeNull();
        expect(samsung.corporate_group?.label).toBe("Samsung Group");
        expect(samsung.corporate_group?.group_overlap).toBe(true);
        expect(samsung.corporate_group?.total_lobby_mid_eur).toBeGreaterThan(0);
        expect(samsung.corporate_group?.total_cordis_eur).toBeGreaterThan(0);
        expect(samsung.corporate_group?.members.some((m) => m.id === SAMSUNG_UK_ID)).toBe(true);
      }
    });

    it("returns structured not-found response for unknown entity_id", () => {
      const missing = store.inspectMatch(UNKNOWN_ID);
      expect(missing).toEqual({
        found: false,
        entity_id: UNKNOWN_ID,
        message: ENTITY_NOT_FOUND_MESSAGE,
      });
    });
  });

  describe("topOverlapByLens", () => {
    it("filters by lens, respects excludeUmbrellas, and clamps limit", () => {
      const topEnergyNoUmbrellas = store.topOverlapByLens("energy_climate_mobility", true, 15);
      expect(topEnergyNoUmbrellas.length).toBeGreaterThan(0);
      expect(topEnergyNoUmbrellas.length).toBeLessThanOrEqual(15);
      expect(
        topEnergyNoUmbrellas.every(
          (item) =>
            item.lenses.includes("energy_climate_mobility") &&
            !item.is_broad_umbrella &&
            (item.overlap_kind === "direct" || item.overlap_kind === "group"),
        ),
      ).toBe(true);

      const topWithUmbrellas = store.topOverlapByLens(undefined, false, 50);
      const topWithoutUmbrellas = store.topOverlapByLens(undefined, true, 50);
      expect(topWithUmbrellas.some((item) => item.is_broad_umbrella)).toBe(true);
      expect(topWithoutUmbrellas.every((item) => !item.is_broad_umbrella)).toBe(true);

      expect(store.topOverlapByLens(undefined, false, 500).length).toBeLessThanOrEqual(
        MAX_TOP_OVERLAP_LIMIT,
      );
      expect(store.topOverlapByLens(undefined, false, 0).length).toBe(1);
    });
  });

  describe("listClientsAndGroups", () => {
    it("uses pre-built REPRESENTS indexes for consultancies and represented clients", () => {
      const consultancy = store.listClientsAndGroups(FLEISHMAN_ID);
      expect(consultancy.found).toBe(true);
      if (consultancy.found) {
        const expectedOutCount = store.core.edges.filter(
          (e) => e.edge_type === "REPRESENTS" && e.source === FLEISHMAN_ID,
        ).length;
        expect(consultancy.represents_graph_edges.length).toBe(expectedOutCount);
        expect(consultancy.represents_graph_edges.length).toBeGreaterThan(10);
        expect(
          consultancy.represents_graph_edges.every(
            (e) => e.edge_type === "REPRESENTS" && e.source === FLEISHMAN_ID,
          ),
        ).toBe(true);
        expect(consultancy.declared_clients.length).toBeGreaterThan(0);
      }

      const client = store.listClientsAndGroups(SAMSUNG_EU_ID);
      expect(client.found).toBe(true);
      if (client.found) {
        expect(client.corporate_group?.label).toBe("Samsung Group");
        expect(client.represented_by_consultancies.length).toBeGreaterThan(0);
        expect(
          client.represented_by_consultancies.some(
            (c) => c.consultancy_id === FTI_CONSULTING_ID,
          ),
        ).toBe(true);
      }
    });

    it("returns Airbus corporate group members and structured not-found for unknown ID", () => {
      const airbus = store.listClientsAndGroups(AIRBUS_ID);
      expect(airbus.found).toBe(true);
      if (airbus.found) {
        expect(airbus.corporate_group?.label).toBe("Airbus SE");
        expect(airbus.corporate_group?.members.some((m) => m.id === AIRBUS_OPS_SAS_ID)).toBe(true);
      }

      const missing = store.listClientsAndGroups(UNKNOWN_ID);
      expect(missing).toEqual({
        found: false,
        entity_id: UNKNOWN_ID,
        message: ENTITY_NOT_FOUND_MESSAGE,
      });
    });
  });

  describe("getMetaSummary", () => {
    it("exposes dataset freshness, FTS years, lens stats, and pipeline_stats", () => {
      const meta = store.getMetaSummary();
      expect(meta.version).toBeTruthy();
      expect(Number.isNaN(Date.parse(meta.generated_at))).toBe(false);
      expect(meta.fts_years.length).toBeGreaterThanOrEqual(4);
      expect(meta.node_count).toBe(store.core.nodes.length);
      expect(meta.edge_count).toBe(store.core.edges.length);
      expect(meta.direct_overlap_count).toBeGreaterThan(0);
      expect(meta.group_overlap_count).toBeGreaterThan(0);
      expect(meta.lenses.length).toBe(5);
      for (const lens of meta.lenses) {
        expect(lens.id).toBeTruthy();
        expect(lens.node_count).toBeGreaterThan(0);
        expect(lens.overlap_count).toBeGreaterThan(0);
      }
      expect(meta.pipeline_stats.tr_orgs_total).toBeGreaterThan(10_000);
      expect(meta.pipeline_stats.fts_cordis_exact_vat).toBeGreaterThan(10_000);
      expect(meta.pipeline_stats.represents_edges_core).toBeGreaterThan(0);
    });
  });

  describe("createMcpServer", () => {
    function extractToolJson(result: Awaited<ReturnType<Client["callTool"]>>): unknown {
      if (!("content" in result) || !Array.isArray(result.content)) {
        throw new Error("Expected MCP CallToolResult with content array");
      }
      const first = result.content[0];
      if (!first || typeof first !== "object" || first.type !== "text" || typeof first.text !== "string") {
        throw new Error("Expected text content block from MCP tool");
      }
      return JSON.parse(first.text);
    }

    it("instantiates cleanly, registers all 7 tools, and serves requests over in-memory transport", async () => {
      const server = createMcpServer(DATA_DIR);
      expect(server).toBeDefined();

      const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair();
      const client = new Client({ name: "qa-test-client", version: "0.1.0" });

      await Promise.all([server.connect(serverTransport), client.connect(clientTransport)]);

      try {
        const listed = await client.listTools();
        const names = listed.tools.map((t) => t.name).sort();
        expect(names).toEqual([
          "ego_graph",
          "find_entity",
          "get_graph_meta",
          "inspect_match",
          "list_clients_and_groups",
          "shortest_path",
          "top_overlap_by_lens",
        ]);

        const metaResult = await client.callTool({ name: "get_graph_meta", arguments: {} });
        const parsedMeta = extractToolJson(metaResult) as {
          node_count: number;
          lenses: unknown[];
        };
        expect(parsedMeta.node_count).toBe(store.meta.node_count);
        expect(parsedMeta.lenses.length).toBe(5);

        const pathResult = await client.callTool({
          name: "shortest_path",
          arguments: {
            source_id: SAMSUNG_EU_ID,
            target_id: SAMSUNG_UK_ID,
            edge_types: ["AFFILIATED_GROUP"],
          },
        });
        expect(extractToolJson(pathResult)).toMatchObject({
          found: true,
          hops: 1,
        });

        const missingResult = await client.callTool({
          name: "inspect_match",
          arguments: { entity_id: UNKNOWN_ID },
        });
        expect(extractToolJson(missingResult)).toEqual({
          found: false,
          entity_id: UNKNOWN_ID,
          message: ENTITY_NOT_FOUND_MESSAGE,
        });
      } finally {
        await client.close();
        await server.close();
      }
    });
  });
});
