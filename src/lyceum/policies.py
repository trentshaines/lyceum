"""Data-driven Policy loader (pedagogy + note-taking) with lightweight {{param}} rendering and version hashing.

Strict separation of concerns:
- The 4-row Evidence Contract (`prompted<=2`, `unprompted<=4`, `edge-case<=5`, `declared<=5`)
  lives in `schedule.py` so every pedagogy shares ONE coherent scoring ledger.
- Pedagogy policies declare a tiny self-describing header (`policy_type`, `name`,
  `role`, `description`, `best_for_levels`) plus optional `params:` substituted
  cleanly into `{{param}}` placeholders in the Markdown body.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .assets import asset_dir
from .frontmatter import render_markdown, split_frontmatter
from .models import SkillCard, VaultConfig

_PARAM_PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")
_POLICY_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
VALID_POLICY_ROLES = ("learn", "review", "both")
VALID_POLICY_KINDS = ("pedagogy", "notes")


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


def find_policy_path(config: VaultConfig, kind: str, name: str) -> tuple[Path | None, str]:
    """Resolve a policy path with layered lookup: vault override first, then bundled built-in."""
    clean = name.removesuffix(".md").strip()
    if not clean:
        return None, "missing"
    vault_path = config.policies_path / kind / f"{clean}.md"
    if vault_path.exists():
        return vault_path, "vault"
    builtin_path = asset_dir("policies") / kind / f"{clean}.md"
    if builtin_path.exists():
        return builtin_path, "builtin"
    return None, "missing"


def builtin_policy_names(kind: str = "pedagogy") -> set[str]:
    """Return the set of bundled built-in policy stems for a given kind."""
    bdir = asset_dir("policies") / kind
    if not bdir.is_dir():
        return set()
    return {p.stem for p in bdir.glob("*.md")}


def list_policy_metadata(config: VaultConfig, kind: str = "pedagogy") -> list[dict[str, Any]]:
    """Inspect bundled built-in policies overlaid with custom/override files in Learning/policies/<kind>/."""
    discovered: dict[str, tuple[Path, str]] = {}
    builtin_dir = asset_dir("policies") / kind
    if builtin_dir.is_dir():
        for path in sorted(builtin_dir.glob("*.md")):
            discovered[path.stem] = (path, "builtin")
    vault_dir = config.policies_path / kind
    if vault_dir.is_dir():
        for path in sorted(vault_dir.glob("*.md")):
            discovered[path.stem] = (path, "vault")

    entries: list[dict[str, Any]] = []
    for stem in sorted(discovered):
        path, source = discovered[stem]
        try:
            fm, body = split_frontmatter(path.read_text(encoding="utf-8"))
        except OSError:
            continue
        name = str(fm.get("name") or path.stem).strip()
        role = str(fm.get("role") or "both").strip().lower()
        desc = str(fm.get("description") or f"Custom policy ({path.name})").strip()
        raw_levels = fm.get("best_for_levels")
        if (
            isinstance(raw_levels, list)
            and len(raw_levels) == 2
            and all(isinstance(x, int) for x in raw_levels)
        ):
            best_for = raw_levels
        else:
            best_for = [0, 5]
        raw_params = fm.get("params")
        params = dict(raw_params) if isinstance(raw_params, dict) else {}
        rendered = render_policy_body(body, params)
        entries.append(
            {
                "name": name,
                "role": role,
                "description": desc,
                "best_for_levels": best_for,
                "params": params,
                "policy_hash": compute_policy_hash(rendered),
                "source": source,
                "path": str(path),
            }
        )
    return entries


def read_policy(config: VaultConfig, name: str, *, kind: str = "pedagogy") -> dict[str, Any]:
    """Read a built-in or vault policy with metadata and rendered body (for `lyceum policy show`)."""
    if kind not in VALID_POLICY_KINDS:
        raise ValueError(f"Invalid policy kind '{kind}'. Expected one of: {', '.join(VALID_POLICY_KINDS)}")
    path, source = find_policy_path(config, kind, name)
    if path is None:
        raise FileNotFoundError(f"Policy not found ({kind}): {name}")
    raw_text = path.read_text(encoding="utf-8")
    fm, body = split_frontmatter(raw_text)
    raw_params = fm.get("params")
    params = dict(raw_params) if isinstance(raw_params, dict) else {}
    rendered = render_policy_body(body, params)
    raw_levels = fm.get("best_for_levels")
    best_for = (
        raw_levels
        if isinstance(raw_levels, list) and len(raw_levels) == 2 and all(isinstance(x, int) for x in raw_levels)
        else [0, 5]
    )
    return {
        "name": str(fm.get("name") or path.stem).strip(),
        "kind": kind,
        "source": source,
        "role": str(fm.get("role") or ("notes" if kind == "notes" else "both")).strip().lower(),
        "description": str(fm.get("description") or "").strip(),
        "best_for_levels": best_for,
        "params": params,
        "policy_hash": compute_policy_hash(rendered),
        "path": str(path),
        "rendered_body": rendered,
        "raw_text": raw_text,
    }


def create_policy(
    config: VaultConfig,
    name: str,
    *,
    kind: str = "pedagogy",
    role: str | None = None,
    description: str | None = None,
    best_for_levels: tuple[int, int] | None = None,
    from_policy: str | None = None,
    body: str | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Create a validated pedagogy or note policy Markdown file in Learning/policies/<kind>/."""
    if kind not in VALID_POLICY_KINDS:
        raise ValueError(f"Invalid policy kind '{kind}'. Expected one of: {', '.join(VALID_POLICY_KINDS)}")

    slug = name.strip().lower().replace("_", "-").replace(" ", "-")
    if not _POLICY_SLUG_RE.match(slug):
        raise ValueError(f"Invalid policy name '{name}'. Use lowercase letters, digits, and hyphens.")

    target_dir = config.policies_path / kind
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / f"{slug}.md"
    if target_path.exists() and not overwrite:
        raise FileExistsError(f"Policy already exists: {target_path}")

    base_fm: dict[str, Any] = {}
    base_body = ""
    if from_policy:
        base_path, _ = find_policy_path(config, kind, from_policy)
        if base_path is None:
            raise FileNotFoundError(f"Base policy not found ({kind}): {from_policy}")
        base_fm, base_body = split_frontmatter(base_path.read_text(encoding="utf-8"))

    if kind == "pedagogy":
        eff_role = (role or str(base_fm.get("role") or "learn")).strip().lower()
        if eff_role not in VALID_POLICY_ROLES:
            raise ValueError(f"Invalid policy role '{eff_role}'. Expected one of: {', '.join(VALID_POLICY_ROLES)}")

        if best_for_levels is not None:
            lo, hi = int(best_for_levels[0]), int(best_for_levels[1])
            if not (0 <= lo <= hi <= 5):
                raise ValueError(f"Invalid best_for_levels {best_for_levels}; expected 0 <= lo <= hi <= 5.")
            eff_levels = [lo, hi]
        elif (
            isinstance(base_fm.get("best_for_levels"), list)
            and len(base_fm["best_for_levels"]) == 2
            and all(isinstance(x, int) for x in base_fm["best_for_levels"])
        ):
            eff_levels = list(base_fm["best_for_levels"])
        else:
            eff_levels = [0, 5]

        eff_desc = (description or str(base_fm.get("description") or f"Custom {eff_role} policy ({slug})")).strip()

        fm: dict[str, Any] = {
            "policy_type": "pedagogy",
            "name": slug,
            "role": eff_role,
            "description": eff_desc,
            "best_for_levels": eff_levels,
        }
        if from_policy:
            fm["forked_from"] = from_policy.strip()
        if isinstance(base_fm.get("params"), dict) and base_fm["params"]:
            fm["params"] = dict(base_fm["params"])

        title = slug.replace("-", " ").title()
        eff_body = (
            body.strip()
            if body is not None and body.strip()
            else (
                base_body.strip()
                if base_body.strip()
                else (
                    f"# Learning Policy: {title}\n\n"
                    f"1. Describe how the tutor should introduce concepts, probe understanding, and pace checks.\n"
                    f"2. Keep each turn concise (one focused question at a time) and adapt to `Learner Profile.md`.\n"
                    f"3. Record progress via `lyceum record \"<Skill>\" --subskill \"<Sub>\" --level <0-5> --evidence prompted|unprompted|edge-case|declared` (or `--miss`).\n"
                )
            )
        )
    else:
        eff_role = "notes"
        eff_levels = [0, 5]
        eff_desc = (description or str(base_fm.get("description") or f"Custom note policy ({slug})")).strip()
        fm = {
            "policy_type": "notes",
            "name": slug,
            "description": eff_desc,
        }
        if from_policy:
            fm["forked_from"] = from_policy.strip()
        title = slug.replace("-", " ").title()
        eff_body = (
            body.strip()
            if body is not None and body.strip()
            else (
                base_body.strip()
                if base_body.strip()
                else f"# Note Policy: {title}\n\nDescribe when and how linked evergreen notes should be updated.\n"
            )
        )

    target_path.write_text(render_markdown(fm, eff_body + "\n"), encoding="utf-8")
    rendered = render_policy_body(eff_body, fm.get("params", {}) if isinstance(fm.get("params"), dict) else {})
    return {
        "name": slug,
        "kind": kind,
        "role": eff_role,
        "description": eff_desc,
        "best_for_levels": eff_levels,
        "policy_hash": compute_policy_hash(rendered),
        "path": str(target_path),
    }


def lint_policies(config: VaultConfig) -> list[dict[str, str]]:
    """Validate installed pedagogy and note policy files for frontmatter and {{param}} hygiene."""
    issues: list[dict[str, str]] = []
    for kind in VALID_POLICY_KINDS:
        pol_dir = config.policies_path / kind
        if not pol_dir.is_dir():
            continue
        for path in sorted(pol_dir.glob("*.md")):
            label = f"policy:{kind}/{path.stem}"
            try:
                fm, body = split_frontmatter(path.read_text(encoding="utf-8"))
            except OSError as exc:
                issues.append({"severity": "error", "skill": label, "message": f"Cannot read policy file: {exc}"})
                continue

            if not fm:
                issues.append({"severity": "warning", "skill": label, "message": "Missing YAML frontmatter."})
                continue

            ptype = str(fm.get("policy_type") or "").strip().lower()
            if ptype and ptype != kind:
                issues.append(
                    {
                        "severity": "warning",
                        "skill": label,
                        "message": f"policy_type '{ptype}' does not match folder '{kind}'.",
                    }
                )

            if not str(fm.get("description") or "").strip():
                issues.append(
                    {
                        "severity": "warning",
                        "skill": label,
                        "message": "Missing 'description' in frontmatter (used by `lyceum prefs` and `lyceum policies`).",
                    }
                )

            if kind == "pedagogy":
                role = str(fm.get("role") or "both").strip().lower()
                if role not in VALID_POLICY_ROLES:
                    issues.append(
                        {
                            "severity": "error",
                            "skill": label,
                            "message": f"Invalid role '{role}' (expected one of: {', '.join(VALID_POLICY_ROLES)}).",
                        }
                    )
                raw_levels = fm.get("best_for_levels")
                if raw_levels is not None:
                    valid_levels = (
                        isinstance(raw_levels, list)
                        and len(raw_levels) == 2
                        and all(isinstance(x, int) for x in raw_levels)
                        and 0 <= raw_levels[0] <= raw_levels[1] <= 5
                    )
                    if not valid_levels:
                        issues.append(
                            {
                                "severity": "error",
                                "skill": label,
                                "message": f"Invalid best_for_levels '{raw_levels}' (expected [lo, hi] within 0..5).",
                            }
                        )

            raw_params = fm.get("params")
            params = dict(raw_params) if isinstance(raw_params, dict) else {}
            rendered = render_policy_body(body, params)
            unresolved = sorted(set(_PARAM_PLACEHOLDER_RE.findall(rendered)))
            if unresolved:
                issues.append(
                    {
                        "severity": "warning",
                        "skill": label,
                        "message": f"Unresolved template placeholder(s) not defined in params: {', '.join(unresolved)}.",
                    }
                )
    return issues


@dataclass
class ResolvedPolicy:
    learning_policy: str
    note_policy: str
    role: str = "both"
    description: str = ""
    best_for_levels: list[int] = field(default_factory=lambda: [0, 5])
    params: dict[str, Any] = field(default_factory=dict)
    policy_hash: str | None = None
    source: str = "builtin"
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
            "params": self.params,
            "policy_hash": self.policy_hash,
            "source": self.source,
            "pedagogy_path": str(self.pedagogy_path) if self.pedagogy_path else None,
            "note_policy_path": str(self.note_policy_path) if self.note_policy_path else None,
        }


def resolve_policy(
    config: VaultConfig,
    card: SkillCard | None = None,
    *,
    override: str | None = None,
) -> ResolvedPolicy:
    """Load and render the active pedagogy policy (vault override first, then bundled built-in)."""
    if override:
        lp_name = override
    elif card is not None:
        lp_name = card.active_policy
    else:
        lp_name = config.default_learn_policy
    np_name = card.note_policy if card else config.default_note_policy

    ped_path, ped_source = find_policy_path(config, "pedagogy", lp_name)
    note_path, _ = find_policy_path(config, "notes", np_name)

    ped_fm: dict[str, Any] = {}
    ped_raw_body = ""
    if ped_path is not None:
        ped_fm, ped_raw_body = split_frontmatter(ped_path.read_text(encoding="utf-8"))

    note_body = ""
    if note_path is not None:
        _, note_body = split_frontmatter(note_path.read_text(encoding="utf-8"))

    raw_levels = ped_fm.get("best_for_levels")
    if isinstance(raw_levels, list) and len(raw_levels) == 2 and all(isinstance(x, int) for x in raw_levels):
        best_for = raw_levels
    else:
        best_for = [0, 5]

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
        params=params,
        policy_hash=pol_hash,
        source=ped_source,
        pedagogy_path=ped_path,
        note_policy_path=note_path,
        pedagogy_body=rendered_ped,
        note_policy_body=note_body.strip(),
    )
