import {
  GraphCoreSchema,
  MetaSchema,
  OrgShardSchema,
  RankingsSchema,
  SearchIndexSchema,
  type GraphCore,
  type Meta,
  type OrgDossier,
  type Rankings,
  type SearchIndex,
} from "@eu-ftm/core";

export interface LoadedDataset {
  core: GraphCore;
  meta: Meta;
  rankings: Rankings;
  searchIndex: SearchIndex;
}

const shardCache = new Map<string, Record<string, OrgDossier>>();

export function buildDataUrl(relPath: string, base: string = "/"): string {
  const normalizedBase = base.trim() === "" ? "/" : `${base.replace(/\/+$/, "")}/`;
  const cleanRel = relPath.replace(/^\/+/, "");
  return `${normalizedBase}data/${cleanRel}`;
}

function dataUrl(relPath: string): string {
  const base = import.meta.env?.BASE_URL ?? "/";
  return buildDataUrl(relPath, base);
}

async function fetchJson<T>(relPath: string): Promise<T> {
  const res = await fetch(dataUrl(relPath));
  if (!res.ok) {
    throw new Error(`Fehler beim Laden von ${relPath} (HTTP ${res.status})`);
  }
  return (await res.json()) as T;
}

export async function loadInitialDataset(): Promise<LoadedDataset> {
  const [coreRaw, metaRaw, rankingsRaw, searchRaw] = await Promise.all([
    fetchJson<unknown>("graph-core.json"),
    fetchJson<unknown>("meta.json"),
    fetchJson<unknown>("rankings.json"),
    fetchJson<unknown>("search-index.json"),
  ]);
  return {
    core: GraphCoreSchema.parse(coreRaw),
    meta: MetaSchema.parse(metaRaw),
    rankings: RankingsSchema.parse(rankingsRaw),
    searchIndex: SearchIndexSchema.parse(searchRaw),
  };
}

export async function loadOrgDossier(id: string, shard: string): Promise<OrgDossier | null> {
  let bucket = shardCache.get(shard);
  if (!bucket) {
    const raw = await fetchJson<unknown>(`orgs/${shard}.json`);
    const parsed = OrgShardSchema.parse(raw);
    bucket = parsed.dossiers;
    shardCache.set(shard, bucket);
  }
  return bucket[id] ?? null;
}
