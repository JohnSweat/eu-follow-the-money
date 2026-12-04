"""Emit canonical JSON Schemas from Pydantic v2 models into schemas/."""

from __future__ import annotations

import json
from pathlib import Path

from ftm_pipeline.export.models import (
    GraphCoreModel,
    MetaModel,
    OrgShardModel,
    RankingsModel,
    SearchIndexModel,
)


def emit_json_schemas(schemas_dir: Path) -> list[Path]:
    schemas_dir.mkdir(parents=True, exist_ok=True)
    targets = {
        "graph-core.schema.json": GraphCoreModel,
        "org-shard.schema.json": OrgShardModel,
        "search-index.schema.json": SearchIndexModel,
        "rankings.schema.json": RankingsModel,
        "meta.schema.json": MetaModel,
    }
    written: list[Path] = []
    for filename, model in targets.items():
        path = schemas_dir / filename
        schema = model.model_json_schema()
        path.write_text(json.dumps(schema, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        written.append(path)
    return written
