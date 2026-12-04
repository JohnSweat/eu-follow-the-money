#!/usr/bin/env node
/**
 * Deterministic ForceAtlas2 layout builder using graphology-layout-forceatlas2.
 * Reads graph-core.json, computes seeded community-initialized ForceAtlas2 coordinates,
 * and writes back layout_computed: true cleanly.
 */
import fs from "node:fs";
import path from "node:path";
import Graph from "graphology";
import forceAtlas2 from "graphology-layout-forceatlas2";
import { GraphCoreSchema } from "./schemas.js";

import type { GraphNode, SectorType } from "./schemas.js";

const SECTOR_ORDER: SectorType[] = [
  "corporate",
  "association",
  "research",
  "ngo",
  "consultancy",
  "public_other",
];

function mulberry32(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function percentile(sorted: number[], p: number): number {
  if (sorted.length === 0) return 0;
  const idx = Math.min(sorted.length - 1, Math.max(0, Math.floor(sorted.length * p)));
  return sorted[idx]!;
}

function main(): void {
  const targetArg = process.argv[2] ?? "apps/web/public/data/graph-core.json";
  const filePath = path.resolve(process.cwd(), targetArg);
  if (!fs.existsSync(filePath)) {
    console.error(`graph-core.json not found at ${filePath}`);
    process.exit(1);
  }

  const raw = JSON.parse(fs.readFileSync(filePath, "utf-8"));
  const core = GraphCoreSchema.parse(raw);

  // Compute incident degree strictly from valid non-self-loop core edges
  const nodeIds = new Set(core.nodes.map((n) => n.id));
  const degreeMap = new Map<string, number>();
  for (const n of core.nodes) degreeMap.set(n.id, 0);

  const validEdges = core.edges.filter(
    (e) => nodeIds.has(e.source) && nodeIds.has(e.target) && e.source !== e.target,
  );
  for (const e of validEdges) {
    degreeMap.set(e.source, (degreeMap.get(e.source) ?? 0) + 1);
    degreeMap.set(e.target, (degreeMap.get(e.target) ?? 0) + 1);
  }

  const connectedNodes: GraphNode[] = [];
  const isolatedNodes: GraphNode[] = [];
  for (const n of core.nodes) {
    if ((degreeMap.get(n.id) ?? 0) > 0) connectedNodes.push(n);
    else isolatedNodes.push(n);
  }

  const coords = new Map<string, { x: number; y: number }>();
  const rand = mulberry32(42);
  const goldenAngle = Math.PI * (3 - Math.sqrt(5));

  // 1. Run ForceAtlas2 exclusively on connected nodes (degree > 0) for crisp, airy separation
  const connectedGraph = new Graph({ multi: true, type: "undirected" });
  const connectedCommOrder = new Map<number, number>();
  for (const n of connectedNodes) {
    if (!connectedCommOrder.has(n.community_id)) {
      connectedCommOrder.set(n.community_id, connectedCommOrder.size);
    }
  }

  for (const n of connectedNodes) {
    const commIdx = connectedCommOrder.get(n.community_id) ?? 0;
    const commAngle = commIdx * goldenAngle;
    const commRadius = 110 + Math.sqrt(commIdx + 1) * 85;
    const jitterAngle = rand() * Math.PI * 2;
    const jitterR = 14 + rand() * 44;
    connectedGraph.addNode(n.id, {
      x: Math.cos(commAngle) * commRadius + Math.cos(jitterAngle) * jitterR,
      y: Math.sin(commAngle) * commRadius + Math.sin(jitterAngle) * jitterR,
    });
  }

  for (const e of validEdges) {
    const w =
      e.edge_type === "AFFILIATED_GROUP"
        ? 4.0
        : e.edge_type === "REPRESENTS"
          ? 2.5
          : Math.min(Math.log2(e.weight + 1), 4.0);
    connectedGraph.addEdge(e.source, e.target, { weight: w });
  }

  if (connectedGraph.order > 1 && connectedGraph.size > 0) {
    const inferred = forceAtlas2.inferSettings(connectedGraph);
    forceAtlas2.assign(connectedGraph, {
      iterations: 220,
      settings: {
        ...inferred,
        barnesHutOptimize: true,
        barnesHutTheta: 0.6,
        gravity: 0.25,
        scalingRatio: 20,
        edgeWeightInfluence: 0.5,
        strongGravityMode: false,
        linLogMode: true,
        slowDown: 1.5,
      },
    });
  }

  // Center connected network around its median position and gently pull extreme small-component
  // outliers so the giant component retains generous visual area inside CORE_TARGET_RADIUS.
  const CORE_TARGET_RADIUS = isolatedNodes.length > 0 ? 415 : 490;
  if (connectedNodes.length > 0) {
    const rawXs = connectedNodes.map((n) => Number(connectedGraph.getNodeAttribute(n.id, "x")) || 0);
    const rawYs = connectedNodes.map((n) => Number(connectedGraph.getNodeAttribute(n.id, "y")) || 0);
    const sortedXs = [...rawXs].sort((a, b) => a - b);
    const sortedYs = [...rawYs].sort((a, b) => a - b);
    const centerX = percentile(sortedXs, 0.5);
    const centerY = percentile(sortedYs, 0.5);

    const centered = connectedNodes.map((n, idx) => {
      const dx = rawXs[idx]! - centerX;
      const dy = rawYs[idx]! - centerY;
      return { id: n.id, dx, dy, r: Math.hypot(dx, dy) };
    });

    const sortedR = centered.map((c) => c.r).sort((a, b) => a - b);
    const p95R = Math.max(percentile(sortedR, 0.95), 1);
    const softCapR = p95R * 1.15;

    let maxR = 1;
    const adjusted = centered.map((c) => {
      if (c.r > softCapR && c.r > 0) {
        // Compress extreme peripheral satellite components smoothly into [p95R, softCapR * 1.08]
        const excess = Math.log1p((c.r - softCapR) / p95R) * (p95R * 0.1);
        const nr = softCapR + excess;
        const factor = nr / c.r;
        const ax = c.dx * factor;
        const ay = c.dy * factor;
        if (nr > maxR) maxR = nr;
        return { id: c.id, x: ax, y: ay };
      }
      if (c.r > maxR) maxR = c.r;
      return { id: c.id, x: c.dx, y: c.dy };
    });

    const coreScale = CORE_TARGET_RADIUS / maxR;
    const pts = adjusted.map((pt) => ({
      id: pt.id,
      x: pt.x * coreScale,
      y: pt.y * coreScale,
    }));

    // Deterministic post-FA2 overlap relaxation on connected nodes: keeps global FA2 topology
    // intact while ensuring tightly linked subsidiaries/consortium members never stack on one pixel.
    const MIN_SEP = 6.2;
    const MIN_SEP_SQ = MIN_SEP * MIN_SEP;
    const MAX_R_CLAMP = CORE_TARGET_RADIUS + 10;
    for (let iter = 0; iter < 32; iter++) {
      let moved = false;
      for (let i = 0; i < pts.length; i++) {
        const a = pts[i]!;
        for (let j = i + 1; j < pts.length; j++) {
          const b = pts[j]!;
          let dx = b.x - a.x;
          let dy = b.y - a.y;
          const distSq = dx * dx + dy * dy;
          if (distSq >= MIN_SEP_SQ) continue;
          moved = true;
          let dist = Math.sqrt(distSq);
          if (dist < 1e-4) {
            const ang = ((i * 31 + j * 17) % 360) * (Math.PI / 180);
            dx = Math.cos(ang) * 0.01;
            dy = Math.sin(ang) * 0.01;
            dist = 0.01;
          }
          const push = (MIN_SEP - dist) * 0.42;
          const nx = dx / dist;
          const ny = dy / dist;
          a.x -= nx * push;
          a.y -= ny * push;
          b.x += nx * push;
          b.y += ny * push;
        }
      }
      // Keep relaxed points softly inside the connected core disk so they never encroach on the halo
      for (const p of pts) {
        const r = Math.hypot(p.x, p.y);
        if (r > MAX_R_CLAMP) {
          const f = MAX_R_CLAMP / r;
          p.x *= f;
          p.y *= f;
        }
      }
      if (!moved) break;
    }

    for (const pt of pts) {
      coords.set(pt.id, { x: pt.x, y: pt.y });
    }
  }

  // 2. Arrange degree-0 isolated nodes on a clean, non-overlapping concentric outer halo
  // grouped into angular wedges by sector and ordered by Leiden community & country.
  if (isolatedNodes.length > 0) {
    const HALO_INNER_R = 460;
    const HALO_OUTER_R = 545;
    const numRings = Math.max(1, Math.min(10, Math.ceil(isolatedNodes.length / 240)));
    const ringRadii: number[] = [];
    for (let k = 0; k < numRings; k++) {
      const t = numRings === 1 ? 0.5 : k / (numRings - 1);
      ringRadii.push(HALO_INNER_R + t * (HALO_OUTER_R - HALO_INNER_R));
    }

    const bySector = new Map<SectorType, GraphNode[]>();
    for (const s of SECTOR_ORDER) bySector.set(s, []);
    for (const n of isolatedNodes) {
      const bucket = bySector.get(n.sector) ?? [];
      bucket.push(n);
      bySector.set(n.sector, bucket);
    }

    const activeSectors = SECTOR_ORDER.filter((s) => (bySector.get(s)?.length ?? 0) > 0);
    for (const s of activeSectors) {
      bySector.get(s)!.sort((a, b) => {
        if (a.community_id !== b.community_id) return a.community_id - b.community_id;
        if (a.country !== b.country) return a.country.localeCompare(b.country);
        return a.id.localeCompare(b.id);
      });
    }

    const sectorGap = activeSectors.length > 1 ? 0.036 : 0;
    const usableAngle = Math.max(0.5, Math.PI * 2 - activeSectors.length * sectorGap);
    const totalRadiusWeight = ringRadii.reduce((acc, r) => acc + r, 0);

    let cursorAngle = -Math.PI / 2;
    for (const sector of activeSectors) {
      const nodesInSector = bySector.get(sector)!;
      const sectorSpan = (nodesInSector.length / isolatedNodes.length) * usableAngle;

      // Distribute nodes across concentric rings proportionally to each ring's circumference
      const ringCounts = ringRadii.map((r) =>
        Math.floor((nodesInSector.length * r) / totalRadiusWeight),
      );
      let assigned = ringCounts.reduce((acc, c) => acc + c, 0);
      let ringIdx = numRings - 1;
      while (assigned < nodesInSector.length) {
        ringCounts[ringIdx]! += 1;
        assigned += 1;
        ringIdx = (ringIdx - 1 + numRings) % numRings;
      }

      let offset = 0;
      for (let k = 0; k < numRings; k++) {
        const count = ringCounts[k]!;
        if (count === 0) continue;
        const r = ringRadii[k]!;
        for (let j = 0; j < count; j++) {
          const node = nodesInSector[offset++]!;
          // Offset half a slot on alternating rings for honeycomb-like visual airiness
          const frac = (j + 0.5) / count;
          const angle = cursorAngle + frac * sectorSpan;
          coords.set(node.id, {
            x: Math.cos(angle) * r,
            y: Math.sin(angle) * r,
          });
        }
      }

      cursorAngle += sectorSpan + sectorGap;
    }
  }

  for (const n of core.nodes) {
    const pt = coords.get(n.id) ?? { x: 0, y: 0 };
    n.x = Math.round(pt.x * 100) / 100;
    n.y = Math.round(pt.y * 100) / 100;
  }
  core.layout_computed = true;

  fs.writeFileSync(filePath, JSON.stringify(core), "utf-8");
  console.log(
    `Computed deterministic ForceAtlas2 layout (${connectedNodes.length} connected nodes, ${isolatedNodes.length} halo nodes, ${validEdges.length} edges) -> ${filePath}`,
  );
}

main();
