import { describe, expect, it } from "vitest";
import {
  findShortestPath,
  formatEurCompact,
  formatEurRange,
  getEgoNeighborhood,
} from "../src/graph-utils.js";
import type { EdgeType, GraphCore } from "../src/schemas.js";

const SAMPLE_CORE: GraphCore = {
  version: "3.0",
  generated_at: "2026-12-03T00:00:00Z",
  layout_computed: true,
  nodes: [
    {
      id: "tr:airbus",
      label: "Airbus",
      acronym: "",
      sector: "corporate",
      country: "NL",
      lenses: ["defense_security_space"],
      is_broad_umbrella: false,
      overlap_kind: "group",
      match_tier: "none",
      match_probability: 0,
      corporate_group_id: "grp:airbus",
      corporate_group_label: "Airbus SE",
      has_tr: true,
      has_fts: false,
      has_cordis: false,
      tr_lobby_mid_eur: 1_500_000,
      fts_annual_avg_eur: 0,
      fts_non_horizon_eur: 0,
      cordis_total_eur: 0,
      cordis_project_count: 0,
      community_id: 0,
      degree: 1,
      betweenness: 0.4,
      pagerank: 0.5,
      shard: "shard-00",
      x: 0,
      y: 0,
    },
    {
      id: "pic:airbus_de",
      label: "AIRBUS OPERATIONS GMBH",
      acronym: "AIRBUS DE",
      sector: "corporate",
      country: "DE",
      lenses: ["defense_security_space"],
      is_broad_umbrella: false,
      overlap_kind: "group",
      match_tier: "exact",
      match_probability: 1,
      corporate_group_id: "grp:airbus",
      corporate_group_label: "Airbus SE",
      has_tr: false,
      has_fts: true,
      has_cordis: true,
      tr_lobby_mid_eur: 0,
      fts_annual_avg_eur: 6_000_000,
      fts_non_horizon_eur: 500_000,
      cordis_total_eur: 33_240_000,
      cordis_project_count: 29,
      community_id: 0,
      degree: 2,
      betweenness: 0.8,
      pagerank: 0.7,
      shard: "shard-01",
      x: 10,
      y: 10,
    },
    {
      id: "tr:dlr",
      label: "DLR",
      acronym: "DLR",
      sector: "research",
      country: "DE",
      lenses: ["defense_security_space"],
      is_broad_umbrella: false,
      overlap_kind: "direct",
      match_tier: "exact",
      match_probability: 0.99,
      corporate_group_id: "",
      corporate_group_label: "",
      has_tr: true,
      has_fts: true,
      has_cordis: true,
      tr_lobby_mid_eur: 250_000,
      fts_annual_avg_eur: 15_000_000,
      fts_non_horizon_eur: 2_000_000,
      cordis_total_eur: 80_000_000,
      cordis_project_count: 110,
      community_id: 0,
      degree: 1,
      betweenness: 0.5,
      pagerank: 0.9,
      shard: "shard-02",
      x: 20,
      y: 20,
    },
  ],
  edges: [
    {
      id: "e0",
      source: "tr:airbus",
      target: "pic:airbus_de",
      edge_type: "AFFILIATED_GROUP",
      weight: 1,
      confidence_tier: "exact",
      label: "Konzernverbund (Airbus SE)",
      evidence: "curated_group_or_domain",
    },
    {
      id: "e1",
      source: "pic:airbus_de",
      target: "tr:dlr",
      edge_type: "CO_PARTICIPATES",
      weight: 12,
      confidence_tier: "exact",
      label: "12 gem. Horizon-Projekte",
      evidence: "cordis_shared_projects:12",
    },
  ],
};

const MULTI_EDGE_CORE: GraphCore = {
  ...SAMPLE_CORE,
  edges: [
    // Deliberately list CO_PARTICIPATES before AFFILIATED_GROUP on the same pair
    {
      id: "e_co",
      source: "tr:airbus",
      target: "pic:airbus_de",
      edge_type: "CO_PARTICIPATES",
      weight: 8,
      confidence_tier: "exact",
      label: "8 gem. Horizon-Projekte",
      evidence: "cordis_shared_projects:8",
    },
    {
      id: "e_grp",
      source: "tr:airbus",
      target: "pic:airbus_de",
      edge_type: "AFFILIATED_GROUP",
      weight: 1,
      confidence_tier: "exact",
      label: "Konzernverbund (Airbus SE)",
      evidence: "curated_group_or_domain",
    },
    {
      id: "e_co_dlr",
      source: "pic:airbus_de",
      target: "tr:dlr",
      edge_type: "CO_PARTICIPATES",
      weight: 12,
      confidence_tier: "exact",
      label: "12 gem. Horizon-Projekte",
      evidence: "cordis_shared_projects:12",
    },
  ],
};

describe("@eu-ftm/core graph utilities", () => {
  it("finds shortest follow-the-money path across group + consortium edges", () => {
    const res = findShortestPath(SAMPLE_CORE, "tr:airbus", "tr:dlr");
    expect(res.found).toBe(true);
    expect(res.hops).toBe(2);
    expect(res.nodes.map((n) => n.id)).toEqual(["tr:airbus", "pic:airbus_de", "tr:dlr"]);
    expect(res.edges.map((e) => e.edge_type)).toEqual(["AFFILIATED_GROUP", "CO_PARTICIPATES"]);
  });

  it("handles parallel multi-edges in pathfinding and respects edge-type filters", () => {
    // Unfiltered: prioritizes AFFILIATED_GROUP over CO_PARTICIPATES even when CO_PARTICIPATES appears first
    const unfiltered = findShortestPath(MULTI_EDGE_CORE, "tr:airbus", "pic:airbus_de");
    expect(unfiltered.found).toBe(true);
    expect(unfiltered.hops).toBe(1);
    expect(unfiltered.edges.map((e) => e.id)).toEqual(["e_grp"]);

    // Filtered to CO_PARTICIPATES only: traverses the parallel consortium edge cleanly
    const consortiumOnly = findShortestPath(
      MULTI_EDGE_CORE,
      "tr:airbus",
      "tr:dlr",
      undefined,
      new Set<EdgeType>(["CO_PARTICIPATES"]),
    );
    expect(consortiumOnly.found).toBe(true);
    expect(consortiumOnly.hops).toBe(2);
    expect(consortiumOnly.edges.map((e) => e.id)).toEqual(["e_co", "e_co_dlr"]);

    // Filtered to AFFILIATED_GROUP only: reaches direct subsidiary but not DLR
    const groupOnlyDirect = findShortestPath(
      MULTI_EDGE_CORE,
      "tr:airbus",
      "pic:airbus_de",
      undefined,
      new Set<EdgeType>(["AFFILIATED_GROUP"]),
    );
    expect(groupOnlyDirect.found).toBe(true);
    expect(groupOnlyDirect.edges[0]?.id).toBe("e_grp");

    const groupOnlyToDlr = findShortestPath(
      MULTI_EDGE_CORE,
      "tr:airbus",
      "tr:dlr",
      undefined,
      new Set<EdgeType>(["AFFILIATED_GROUP"]),
    );
    expect(groupOnlyToDlr.found).toBe(false);
    expect(groupOnlyToDlr.hops).toBe(-1);
  });

  it("handles same-node, missing-node, and allowedNodeIds edge cases in findShortestPath", () => {
    const sameExisting = findShortestPath(SAMPLE_CORE, "tr:airbus", "tr:airbus");
    expect(sameExisting.found).toBe(true);
    expect(sameExisting.hops).toBe(0);
    expect(sameExisting.nodes.map((n) => n.id)).toEqual(["tr:airbus"]);
    expect(sameExisting.edges).toEqual([]);

    const sameMissing = findShortestPath(SAMPLE_CORE, "tr:unknown", "tr:unknown");
    expect(sameMissing).toEqual({ found: false, nodes: [], edges: [], hops: -1 });

    const sameDisallowed = findShortestPath(
      SAMPLE_CORE,
      "tr:airbus",
      "tr:airbus",
      new Set(["tr:dlr"]),
    );
    expect(sameDisallowed).toEqual({ found: false, nodes: [], edges: [], hops: -1 });

    const blockedBridge = findShortestPath(
      SAMPLE_CORE,
      "tr:airbus",
      "tr:dlr",
      new Set(["tr:airbus", "tr:dlr"]),
    );
    expect(blockedBridge).toEqual({ found: false, nodes: [], edges: [], hops: -1 });
  });

  it("extracts 1-hop ego neighborhood prioritizing group links and preserving parallel edges", () => {
    const ego = getEgoNeighborhood(SAMPLE_CORE, "pic:airbus_de");
    expect(ego.center?.id).toBe("pic:airbus_de");
    expect(ego.neighbors.length).toBe(2);
    expect(ego.edges[0]?.edge_type).toBe("AFFILIATED_GROUP");

    const multiEgo = getEgoNeighborhood(MULTI_EDGE_CORE, "tr:airbus");
    expect(multiEgo.neighbors.map((n) => n.id)).toEqual(["pic:airbus_de"]);
    expect(multiEgo.edges.map((e) => e.id)).toEqual(["e_grp", "e_co"]);

    const clampedNegative = getEgoNeighborhood(MULTI_EDGE_CORE, "tr:airbus", -3);
    expect(clampedNegative.center?.id).toBe("tr:airbus");
    expect(clampedNegative.edges).toEqual([]);
    expect(clampedNegative.neighbors).toEqual([]);
  });

  it("formats EUR figures compactly in German locale", () => {
    expect(formatEurCompact(0)).toBe("–");
    expect(formatEurCompact(1_500_000)).toBe("€1,50 Mio.");
    expect(formatEurCompact(2_340_000_000)).toBe("€2,34 Mrd.");
  });

  it("formats EUR ranges cleanly across all bracket edge cases", () => {
    // Lower bound 0 or null with positive upper bound -> "< max"
    expect(formatEurRange(0, 10_000)).toBe("< €10 Tsd.");
    expect(formatEurRange(null, 10_000)).toBe("< €10 Tsd.");
    expect(formatEurRange(0, 9_999)).toBe("< €10 Tsd.");

    // Identical bounds or bounds rounding to identical compact label -> single value
    expect(formatEurRange(50_000, 50_000)).toBe("€50 Tsd.");
    expect(formatEurRange(1_500_000, 1_500_000)).toBe("€1,50 Mio.");
    expect(formatEurRange(10_000, 10_001)).toBe("€10 Tsd.");

    // Standard positive interval
    expect(formatEurRange(100_000, 200_000)).toBe("€100 Tsd. – €200 Tsd.");
    expect(formatEurRange(100_000, 199_999)).toBe("€100 Tsd. – €200 Tsd.");
    expect(formatEurRange(1_000_000, 2_500_000)).toBe("€1,00 Mio. – €2,50 Mio.");

    // Reversed bounds normalized gracefully
    expect(formatEurRange(200_000, 100_000)).toBe("€100 Tsd. – €200 Tsd.");

    // Open-ended upper bracket (min > 0, max missing or 0)
    expect(formatEurRange(10_000_000, null)).toBe("≥ €10,00 Mio.");
    expect(formatEurRange(10_000_000, 0)).toBe("≥ €10,00 Mio.");

    // Midpoint fallback when both bounds are missing or zero
    expect(formatEurRange(null, null, 250_000)).toBe("€250 Tsd.");
    expect(formatEurRange(0, 0, 50_000)).toBe("€50 Tsd.");

    // All missing / zero / non-finite -> em-dash placeholder
    expect(formatEurRange(null, null)).toBe("–");
    expect(formatEurRange(0, 0, 0)).toBe("–");
    expect(formatEurRange(undefined, undefined, null)).toBe("–");
    expect(formatEurRange(Number.NaN, Number.POSITIVE_INFINITY, null)).toBe("–");
  });
});
