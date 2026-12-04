"""Configuration loaders for policy_lenses.yml and overrides.yml."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


@dataclass(frozen=True)
class LensConfig:
    id: str
    label: str
    short_label: str
    color: str
    tr_interests: tuple[str, ...]
    cordis_legal_basis_prefixes: tuple[str, ...]
    cordis_topic_keywords: tuple[str, ...]
    euroscivoc_keywords: tuple[str, ...]
    fts_programme_keywords: tuple[str, ...]
    fts_department_prefixes: tuple[str, ...]


@dataclass(frozen=True)
class PolicyLensesConfig:
    umbrella_interest_threshold: int
    lenses: dict[str, LensConfig]


@dataclass(frozen=True)
class CorporateGroupOverride:
    id: str
    label: str
    domains: tuple[str, ...]
    name_prefixes: tuple[str, ...]


@dataclass(frozen=True)
class OverridesConfig:
    force_matches: list[dict[str, Any]] = field(default_factory=list)
    not_same_entity: list[dict[str, str]] = field(default_factory=list)
    corporate_groups: dict[str, CorporateGroupOverride] = field(default_factory=dict)
    client_aliases: dict[str, str] = field(default_factory=dict)


def load_policy_lenses(config_dir: Path = DEFAULT_CONFIG_DIR) -> PolicyLensesConfig:
    raw = yaml.safe_load((config_dir / "policy_lenses.yml").read_text(encoding="utf-8"))
    lenses: dict[str, LensConfig] = {}
    for lens_id, cfg in raw.get("lenses", {}).items():
        lenses[lens_id] = LensConfig(
            id=lens_id,
            label=cfg["label"],
            short_label=cfg["short_label"],
            color=cfg["color"],
            tr_interests=tuple(s.lower() for s in cfg.get("tr_interests", [])),
            cordis_legal_basis_prefixes=tuple(s.upper() for s in cfg.get("cordis_legal_basis_prefixes", [])),
            cordis_topic_keywords=tuple(s.upper() for s in cfg.get("cordis_topic_keywords", [])),
            euroscivoc_keywords=tuple(s.lower() for s in cfg.get("euroscivoc_keywords", [])),
            fts_programme_keywords=tuple(s.lower() for s in cfg.get("fts_programme_keywords", [])),
            fts_department_prefixes=tuple(s.upper() for s in cfg.get("fts_department_prefixes", [])),
        )
    return PolicyLensesConfig(
        umbrella_interest_threshold=int(raw.get("umbrella_interest_threshold", 15)),
        lenses=lenses,
    )


def load_overrides(config_dir: Path = DEFAULT_CONFIG_DIR) -> OverridesConfig:
    raw = yaml.safe_load((config_dir / "overrides.yml").read_text(encoding="utf-8")) or {}
    groups: dict[str, CorporateGroupOverride] = {}
    for gid, gcfg in raw.get("corporate_groups", {}).items():
        groups[gid] = CorporateGroupOverride(
            id=gid,
            label=gcfg["label"],
            domains=tuple(d.lower().strip() for d in gcfg.get("domains", [])),
            name_prefixes=tuple(p.lower().strip() for p in gcfg.get("name_prefixes", [])),
        )
    return OverridesConfig(
        force_matches=list(raw.get("force_matches", []) or []),
        not_same_entity=list(raw.get("not_same_entity", []) or []),
        corporate_groups=groups,
        client_aliases={k.lower().strip(): v.lower().strip() for k, v in (raw.get("client_aliases") or {}).items()},
    )
