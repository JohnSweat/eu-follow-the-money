import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { describe, expect, it } from "vitest";

const PKG_ROOT = path.resolve(import.meta.dirname, "..");
const DIST_ENTRY = path.join(PKG_ROOT, "dist", "index.js");
const DATA_DIR = path.resolve(PKG_ROOT, "../../apps/web/public/data");
const HAS_DATA = fs.existsSync(path.join(DATA_DIR, "graph-core.json"));

const AIRBUS_ID = "tr:2732167674-76";
const AIRBUS_OPS_SAS_ID = "pic:991247948";
const EXPECTED_TOOLS = [
  "ego_graph",
  "find_entity",
  "get_graph_meta",
  "inspect_match",
  "list_clients_and_groups",
  "shortest_path",
  "top_overlap_by_lens",
];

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

describe.skipIf(!HAS_DATA)("@eu-ftm/mcp-server real Stdio binary smoke", () => {
  it("spawns dist/index.js via StdioClientTransport, executes tools, and closes with zero stderr", async () => {
    expect(
      fs.existsSync(DIST_ENTRY),
      `Expected compiled MCP binary at ${DIST_ENTRY}. Run "pnpm --filter @eu-ftm/mcp-server build" first.`,
    ).toBe(true);

    const transport = new StdioClientTransport({
      command: process.execPath,
      args: [DIST_ENTRY],
      cwd: PKG_ROOT,
      env: {
        ...Object.fromEntries(
          Object.entries(process.env).filter((entry): entry is [string, string] => typeof entry[1] === "string"),
        ),
        FTM_DATA_DIR: DATA_DIR,
      },
      stderr: "pipe",
    });

    const stderrChunks: string[] = [];
    transport.stderr?.on("data", (chunk: Buffer | string) => {
      stderrChunks.push(chunk.toString());
    });

    const client = new Client({ name: "qa-stdio-smoke-client", version: "0.1.0" });
    const clientErrors: Error[] = [];
    client.onerror = (err) => {
      clientErrors.push(err);
    };

    await client.connect(transport);

    try {
      const listed = await client.listTools();
      const toolNames = listed.tools.map((t) => t.name).sort();
      expect(toolNames).toEqual(EXPECTED_TOOLS);
      for (const tool of listed.tools) {
        expect(tool.annotations?.readOnlyHint).toBe(true);
      }

      const metaRes = await client.callTool({ name: "get_graph_meta", arguments: {} });
      const meta = extractToolJson(metaRes) as {
        version: string;
        node_count: number;
        edge_count: number;
        lenses: Array<{ id: string }>;
      };
      expect(meta.version).toBeTruthy();
      expect(meta.node_count).toBeGreaterThan(1000);
      expect(meta.edge_count).toBeGreaterThan(1000);
      expect(meta.lenses.length).toBe(5);

      const findRes = await client.callTool({
        name: "find_entity",
        arguments: { query: "Airbus", limit: 10 },
      });
      const airbusHits = extractToolJson(findRes) as Array<{
        id: string;
        label: string;
        corporate_group: string;
      }>;
      expect(airbusHits.length).toBeGreaterThanOrEqual(2);
      expect(airbusHits[0]?.id).toBe(AIRBUS_ID);
      expect(airbusHits.some((h) => h.id === AIRBUS_OPS_SAS_ID)).toBe(true);

      const pathRes = await client.callTool({
        name: "shortest_path",
        arguments: {
          source_id: AIRBUS_ID,
          target_id: AIRBUS_OPS_SAS_ID,
          edge_types: ["AFFILIATED_GROUP"],
        },
      });
      const pathData = extractToolJson(pathRes) as {
        found: boolean;
        hops: number;
        nodes: Array<{ id: string }>;
        edges: Array<{ edge_type: string }>;
      };
      expect(pathData.found).toBe(true);
      expect(pathData.hops).toBe(1);
      expect(pathData.nodes.map((n) => n.id)).toEqual([AIRBUS_ID, AIRBUS_OPS_SAS_ID]);
      expect(pathData.edges.every((e) => e.edge_type === "AFFILIATED_GROUP")).toBe(true);
    } finally {
      await client.close();
    }

    expect(clientErrors).toEqual([]);
    expect(stderrChunks.join("")).toBe("");
  }, 20_000);

  it("emits strictly valid JSON-RPC 2.0 frames on stdout with zero contamination and exits 0 on stdin EOF", async () => {
    expect(fs.existsSync(DIST_ENTRY)).toBe(true);

    const child = spawn(process.execPath, [DIST_ENTRY], {
      cwd: PKG_ROOT,
      env: { ...process.env, FTM_DATA_DIR: DATA_DIR },
      stdio: ["pipe", "pipe", "pipe"],
    });

    const stdoutChunks: string[] = [];
    const stderrChunks: string[] = [];
    const receivedFrames: Array<Record<string, unknown>> = [];

    let lineBuffer = "";
    const responsesReady = new Promise<void>((resolve, reject) => {
      const timeout = setTimeout(() => {
        child.kill("SIGKILL");
        reject(new Error(`Timed out waiting for 5 JSON-RPC responses (got ${receivedFrames.length})`));
      }, 15_000);

      child.stdout.on("data", (chunk: Buffer) => {
        const text = chunk.toString("utf-8");
        stdoutChunks.push(text);
        lineBuffer += text;
        let nlIdx = lineBuffer.indexOf("\n");
        while (nlIdx !== -1) {
          const line = lineBuffer.slice(0, nlIdx).replace(/\r$/, "");
          lineBuffer = lineBuffer.slice(nlIdx + 1);
          if (line.length > 0) {
            try {
              const parsed = JSON.parse(line) as Record<string, unknown>;
              receivedFrames.push(parsed);
            } catch (err) {
              clearTimeout(timeout);
              reject(new Error(`Non-JSON stdout contamination detected: ${JSON.stringify(line)} (${String(err)})`));
              return;
            }
          }
          nlIdx = lineBuffer.indexOf("\n");
        }
        if (receivedFrames.length >= 5) {
          clearTimeout(timeout);
          resolve();
        }
      });

      child.on("error", (err) => {
        clearTimeout(timeout);
        reject(err);
      });
    });

    child.stderr.on("data", (chunk: Buffer) => {
      stderrChunks.push(chunk.toString("utf-8"));
    });

    const messages = [
      {
        jsonrpc: "2.0",
        id: 1,
        method: "initialize",
        params: {
          protocolVersion: "2024-11-05",
          capabilities: {},
          clientInfo: { name: "raw-stdio-audit", version: "0.1.0" },
        },
      },
      {
        jsonrpc: "2.0",
        method: "notifications/initialized",
      },
      {
        jsonrpc: "2.0",
        id: 2,
        method: "tools/list",
        params: {},
      },
      {
        jsonrpc: "2.0",
        id: 3,
        method: "tools/call",
        params: { name: "get_graph_meta", arguments: {} },
      },
      {
        jsonrpc: "2.0",
        id: 4,
        method: "tools/call",
        params: { name: "find_entity", arguments: { query: "Airbus", limit: 5 } },
      },
      {
        jsonrpc: "2.0",
        id: 5,
        method: "tools/call",
        params: {
          name: "shortest_path",
          arguments: { source_id: AIRBUS_ID, target_id: AIRBUS_OPS_SAS_ID },
        },
      },
    ];

    for (const msg of messages) {
      child.stdin.write(`${JSON.stringify(msg)}\n`);
    }

    await responsesReady;

    const exitPromise = new Promise<{ code: number | null; signal: NodeJS.Signals | null }>((resolve) => {
      child.once("close", (code, signal) => resolve({ code, signal }));
    });
    child.stdin.end();
    const { code, signal } = await exitPromise;

    expect(signal).toBeNull();
    expect(code).toBe(0);
    expect(stderrChunks.join("")).toBe("");
    expect(lineBuffer.trim()).toBe("");

    const rawStdout = stdoutChunks.join("");
    const nonEmptyLines = rawStdout.split(/\r?\n/).filter((l) => l.length > 0);
    expect(nonEmptyLines.length).toBe(5);

    const byId = new Map<number, Record<string, unknown>>();
    for (const line of nonEmptyLines) {
      const frame = JSON.parse(line) as Record<string, unknown>;
      expect(frame.jsonrpc).toBe("2.0");
      expect(frame.error).toBeUndefined();
      expect(typeof frame.id).toBe("number");
      byId.set(frame.id as number, frame);
    }

    expect([...byId.keys()].sort((a, b) => a - b)).toEqual([1, 2, 3, 4, 5]);
    const toolsResult = byId.get(2)?.result as { tools: Array<{ name: string }> };
    expect(toolsResult.tools.map((t) => t.name).sort()).toEqual(EXPECTED_TOOLS);
  }, 20_000);
});
