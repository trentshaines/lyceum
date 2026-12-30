"""Data-driven Policy loader (pedagogy + note-taking) with lightweight {{param}} rendering and version hashing.

Strict separation of concerns:
- Mastery progression rules (what 0..5 means) live in VaultConfig (Config.md) so
  every pedagogy shares ONE coherent scoring contract.
- Pedagogy policies declare a tiny self-describing header (`policy_type`, `name`,
  `role`, `description`, `best_for_levels`, `default_record_kind`) plus optional
  `params:` substituted cleanly into `{{param}}` placeholders in the Markdown body.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .frontmatter import split_frontmatter
from .models import SkillCard, VaultConfig

_PARAM_PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")


def render_policy_body(body: str, params: dict[str, Any]) -> str:
    """Substitute {{key}} placeholders from policy frontmatter params (unknown placeholders stay literal)."""
    if not params:
        return body.strip()

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in params and params[key] is not None:
            return str(params[key])
        return match.group(0)

    return _PARAM_PLACEHOLDER_RE.sub(_replace, body).strip()


def compute_policy_hash(rendered_body: str) -> str:
    """Return a short deterministic content hash so events.jsonl records the exact policy revision."""
    return hashlib.sha256(rendered_body.encode("utf-8")).hexdigest()[:8]


def list_policy_metadata(config: VaultConfig, kind: str = "pedagogy") -> list[dict[str, Any]]:
    """Dynamically inspect all installed policy Markdown files in Learning/policies/<kind>/."""
    pol_dir = config.policies_path / kind
    if not pol_dir.is_dir():
        return []
    entries: list[dict[str, Any]] = []
    for path in sorted(pol_dir.glob("*.md")):
        try:
            fm, body = split_frontmatter(path.read_text(encoding="utf-8"))
        except OSError:
            continue
        name = str(fm.get("name") or path.stem).strip()
        role = str(fm.get("role") or "both").strip().lower()
        desc = str(fm.get("description") or f"Custom policy ({path.name})").strip()
        raw_params = fm.get("params")
        params = dict(raw_params) if isinstance(raw_params, dict) else {}
        rendered = render_policy_body(body, params)
        entries.append(
            {
                "name": name,
                "role": role,
                "description": desc,
                "params": params,
                "policy_hash": compute_policy_hash(rendered),
                "path": str(path),
            }
        )
    return entries


@dataclass
class ResolvedPolicy:
    learning_policy: str
    note_policy: str
    role: str = "both"
    description: str = ""
    best_for_levels: list[int] = field(default_factory=lambda: [0, 5])
    default_record_kind: str = "check"  # "check" | "review"
    params: dict[str, Any] = field(default_factory=dict)
    policy_hash: str | None = None
    pedagogy_path: Path | None = None
    note_policy_path: Path | None = None
    pedagogy_body: str = ""
    note_policy_body: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "learning_policy": self.learning_policy,
            "note_policy": self.note_policy,
            "role": self.role,
            "description": self.description,
            "best_for_levels": self.best_for_levels,
            "default_record_kind": self.default_record_kind,
            "params": self.params,
            "policy_hash": self.policy_hash,
            "pedagogy_path": str(self.pedagogy_path) if self.pedagogy_path else None,
            "note_policy_path": str(self.note_policy_path) if self.note_policy_path else None,
        }


def resolve_policy(
    config: VaultConfig,
    card: SkillCard | None = None,
    *,
    override: str | None = None,
) -> ResolvedPolicy:
    """Load and render the active pedagogy policy (learn_policy during acquisition, review_policy during maintenance)."""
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
    ped_raw_body = ""
    if ped_path.exists():
        ped_fm, ped_raw_body = split_frontmatter(ped_path.read_text(encoding="utf-8"))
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
    rendered_ped = render_policy_body(ped_raw_body, params)
    pol_hash = compute_policy_hash(rendered_ped) if rendered_ped else None

    return ResolvedPolicy(
        learning_policy=lp_name,
        note_policy=np_name,
        role=str(ped_fm.get("role") or "both").strip().lower(),
        description=str(ped_fm.get("description") or "").strip(),
        best_for_levels=best_for,
        default_record_kind=default_kind,
        params=params,
        policy_hash=pol_hash,
        pedagogy_path=ped_path,
        note_policy_path=note_path,
        pedagogy_body=rendered_ped,
        note_policy_body=note_body.strip(),
    )
