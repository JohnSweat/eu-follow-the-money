import { describe, expect, it } from "vitest";
import { buildDataUrl } from "../src/data/loader";

describe("buildDataUrl", () => {
  it("resolves root base '/' cleanly", () => {
    expect(buildDataUrl("graph-core.json", "/")).toBe("/data/graph-core.json");
    expect(buildDataUrl("orgs/shard-00.json", "/")).toBe("/data/orgs/shard-00.json");
  });

  it("resolves GitHub Pages subpath '/eu-follow-the-money/' cleanly", () => {
    expect(buildDataUrl("graph-core.json", "/eu-follow-the-money/")).toBe(
      "/eu-follow-the-money/data/graph-core.json",
    );
    expect(buildDataUrl("meta.json", "/eu-follow-the-money/")).toBe(
      "/eu-follow-the-money/data/meta.json",
    );
    expect(buildDataUrl("orgs/shard-1f.json", "/eu-follow-the-money/")).toBe(
      "/eu-follow-the-money/data/orgs/shard-1f.json",
    );
  });

  it("handles missing and duplicate trailing slashes on base path", () => {
    expect(buildDataUrl("graph-core.json", "/eu-follow-the-money")).toBe(
      "/eu-follow-the-money/data/graph-core.json",
    );
    expect(buildDataUrl("rankings.json", "/eu-follow-the-money///")).toBe(
      "/eu-follow-the-money/data/rankings.json",
    );
    expect(buildDataUrl("search-index.json", "///")).toBe("/data/search-index.json");
  });

  it("handles empty, default, and relative base paths", () => {
    expect(buildDataUrl("graph-core.json")).toBe("/data/graph-core.json");
    expect(buildDataUrl("graph-core.json", "")).toBe("/data/graph-core.json");
    expect(buildDataUrl("graph-core.json", "   ")).toBe("/data/graph-core.json");
    expect(buildDataUrl("graph-core.json", "./")).toBe("./data/graph-core.json");
    expect(buildDataUrl("graph-core.json", ".")).toBe("./data/graph-core.json");
  });

  it("strips leading slashes on relPath to prevent double slashes", () => {
    expect(buildDataUrl("/graph-core.json", "/")).toBe("/data/graph-core.json");
    expect(buildDataUrl("///orgs/shard-02.json", "/eu-follow-the-money/")).toBe(
      "/eu-follow-the-money/data/orgs/shard-02.json",
    );
    expect(buildDataUrl("/orgs/shard-02.json", "/eu-follow-the-money")).toBe(
      "/eu-follow-the-money/data/orgs/shard-02.json",
    );
  });
});
