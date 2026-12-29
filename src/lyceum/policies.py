"""Data-driven Policy loader (pedagogy + note-taking).

Strict separation of concerns:
- Mastery progression rules (what 0..5 means) live in VaultConfig (config.yaml) so
  every pedagogy shares ONE coherent scoring contract.
- Pedagogy policies declare only a tiny universal header (`policy_type`, `name`,
  `best_for_levels`, `default_record_kind`) plus opaque policy-specific `params:`
  passed straight through to the tutor via `lyceum context`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .frontmatter import split_frontmatter
from .models import SkillCard, VaultConfig


@dataclass
class ResolvedPolicy:
    learning_policy: str
    note_policy: str
    best_for_levels: list[int] = field(default_factory=lambda: [0, 5])
    default_record_kind: str = "check"  # "check" | "review"
    params: dict[str, Any] = field(default_factory=dict)
    pedagogy_path: Path | None = None
    note_policy_path: Path | None = None
    pedagogy_body: str = ""
    note_policy_body: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "learning_policy": self.learning_policy,
            "note_policy": self.note_policy,
            "best_for_levels": self.best_for_levels,
            "default_record_kind": self.default_record_kind,
            "params": self.params,
            "pedagogy_path": str(self.pedagogy_path) if self.pedagogy_path else None,
            "note_policy_path": str(self.note_policy_path) if self.note_policy_path else None,
        }


def resolve_policy(
    config: VaultConfig,
    card: SkillCard | None = None,
    *,
    override: str | None = None,
) -> ResolvedPolicy:
    """Load the active pedagogy policy (learn_policy during acquisition, review_policy during maintenance)."""
    if override:
        lp_name = override
    elif card is not None:
        lp_name = card.active_policy
    else:
        lp_name = config.default_learn_policy
    np_name = card.note_policy if card else config.default_note_policy

    ped_path = config.policies_path / "pedagogy" / f"{lp_name}.md"
    note_path = config.policies_path / "notes" / f"{np_name}.md"

    ped_fm: dict[str, Any] = {}
    ped_body = ""
    if ped_path.exists():
        ped_fm, ped_body = split_frontmatter(ped_path.read_text(encoding="utf-8"))
    else:
        ped_path = None

    note_body = ""
    if note_path.exists():
        _, note_body = split_frontmatter(note_path.read_text(encoding="utf-8"))
    else:
        note_path = None

    raw_levels = ped_fm.get("best_for_levels")
    if isinstance(raw_levels, list) and len(raw_levels) == 2 and all(isinstance(x, int) for x in raw_levels):
        best_for = raw_levels
    else:
        best_for = [0, 5]

    default_kind = str(ped_fm.get("default_record_kind") or "check")
    raw_params = ped_fm.get("params")
    params = dict(raw_params) if isinstance(raw_params, dict) else {}

    return ResolvedPolicy(
        learning_policy=lp_name,
        note_policy=np_name,
        best_for_levels=best_for,
        default_record_kind=default_kind,
        params=params,
        pedagogy_path=ped_path,
        note_policy_path=note_path,
        pedagogy_body=ped_body.strip(),
        note_policy_body=note_body.strip(),
    )
