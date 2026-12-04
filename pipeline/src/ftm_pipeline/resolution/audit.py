"""Audit-trail structures and match quality diagnostics."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class MatchEvidence:
    source_pair: str  # e.g. "fts_cordis", "tr_pool", "ror"
    tier: str  # "exact" | "high" | "review" | "override"
    rule: str  # e.g. "exact_vat", "exact_ror", "exact_domain_entity", "splink_idf_high", "splink_idf_review"
    probability: float
    bayes_weights: dict[str, float] = field(default_factory=dict)
    matched_fields: list[str] = field(default_factory=list)
    left_id: str = ""
    right_id: str = ""
    left_name: str = ""
    right_name: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_pair": self.source_pair,
            "tier": self.tier,
            "rule": self.rule,
            "probability": round(self.probability, 4),
            "bayes_weights": {k: round(v, 3) for k, v in self.bayes_weights.items()},
            "matched_fields": self.matched_fields,
            "left_id": self.left_id,
            "right_id": self.right_id,
            "left_name": self.left_name,
            "right_name": self.right_name,
        }


def is_blocked_pair(norm_a: str, norm_b: str, not_same_rules: list[dict[str, str]]) -> str | None:
    """Return reason string if (norm_a, norm_b) matches a curated negative non-match rule."""
    if not norm_a or not norm_b:
        return None
    for rule in not_same_rules:
        left = (rule.get("left") or "").lower().strip()
        right = (rule.get("right") or "").lower().strip()
        if not left or not right:
            continue
        cond1 = (norm_a == left or norm_a.startswith(left + " ")) and (norm_b == right or norm_b.startswith(right + " "))
        cond2 = (norm_b == left or norm_b.startswith(left + " ")) and (norm_a == right or norm_a.startswith(right + " "))
        if cond1 or cond2:
            # Ensure we don't block identical names (e.g. 'siemens energy' vs 'siemens energy')
            if norm_a == norm_b:
                continue
            return rule.get("reason") or "curated_not_same_entity"
    return None
