"""Core data models and Layer 0 open schema (schema_version: 1)."""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .frontmatter import dump_yaml_mapping, parse_yaml_mapping, render_markdown, split_frontmatter


SCHEMA_VERSION = 1
WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|[^\]]+)?\]\]")

SKILL_KEY_ORDER = [
    "type",
    "created",
    "domain",
    "mastery",
    "target_level",
    "priority",
    "status",
    "learn_policy",
    "review_policy",
    "note_policy",
    "grounding",
    "deadline",
    "part_of",
    "depends_on",
    "related",
    "notes",
    "sources",
    "last_tested",
    "next_review",
    "review_interval",
    "stability",
    "difficulty",
    "fail_streak",
    "checks_at_level",
    "declared",
    "subskills",
    "tags",
    "aliases",
]

VALID_PRIORITIES = ("high", "normal", "maintain", "parked")
VALID_STATUSES = ("active", "queued", "parked", "complete", "mastered")
VALID_GROUNDINGS = ("strict", "guided", "open")
VALID_INDEXING = ("focused", "full")


def extract_wikilink_target(raw: str) -> str:
    """Extract target name from `[[Target|Alias]]` or return trimmed string."""
    s = str(raw).strip()
    m = WIKILINK_RE.search(s)
    if m:
        return m.group(1).strip()
    return s


def to_wikilink(target: str) -> str:
    t = target.strip()
    if t.startswith("[[") and t.endswith("]]"):
        return t
    return f"[[{t}]]"


def parse_iso_date(val: Any) -> dt.date | None:
    if val is None or val == "":
        return None
    if isinstance(val, dt.date):
        return val
    m = re.match(r"(\d{4}-\d{2}-\d{2})", str(val).strip())
    if not m:
        return None
    return dt.date.fromisoformat(m.group(1))


def _opt_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


@dataclass
class VaultConfig:
    vault_root: Path
    schema_version: int = SCHEMA_VERSION
    learning_dir: str = "Learning"
    notes_dir: str = "Notes"
    skills_dir: str = "Learning/Skills"
    roadmaps_dir: str = "Learning/Roadmaps"
    policies_dir: str = "Learning/policies"
    study_map: str = "Learning/Study Map.md"
    study_canvas: str = "Learning/Study Map.canvas"
    revlog: str = "Learning/events.jsonl"
    learner_profile: str = "Learning/Learner Profile.md"
    # Defaults & configurable knobs
    scheduler: str = "ladder"  # "ladder" | "fsrs" | custom entry_point
    implicit_credit: bool = True  # FIRe: passing advanced skills refreshes prereqs
    implicit_credit_factor: float = 0.35
    default_learn_policy: str = "lyceum-default"
    default_review_policy: str = "none"  # opt-in spaced review ("none" default; set "anki-recall" for vault-wide SR)
    default_note_policy: str = "ask"
    default_grounding: str = "guided"  # "strict" | "guided" | "open"
    vault_indexing: str = "focused"  # "focused" | "full"
    default_target_level: int = 4
    prereq_ready_level: int = 3
    checks_to_advance: int = 2
    require_unprompted: bool = True
    require_edge_case_for_l5: bool = True
    review_ladder: list[int] = field(default_factory=lambda: [1, 3, 7, 21, 60])
    renderers: list[str] = field(default_factory=lambda: ["mermaid", "canvas"])

    @property
    def config_path(self) -> Path:
        md_path = self.vault_root / self.learning_dir / "Config.md"
        yaml_path = self.vault_root / self.learning_dir / "config.yaml"
        if md_path.exists() or not yaml_path.exists():
            return md_path
        return yaml_path

    @property
    def skills_path(self) -> Path:
        return self.vault_root / self.skills_dir

    @property
    def notes_path(self) -> Path:
        return self.vault_root / self.notes_dir

    @property
    def roadmaps_path(self) -> Path:
        return self.vault_root / self.roadmaps_dir

    @property
    def policies_path(self) -> Path:
        return self.vault_root / self.policies_dir

    @property
    def study_map_path(self) -> Path:
        return self.vault_root / self.study_map

    @property
    def study_canvas_path(self) -> Path:
        return self.vault_root / self.study_canvas

    @property
    def revlog_path(self) -> Path:
        return self.vault_root / self.revlog

    @property
    def learner_profile_path(self) -> Path:
        return self.vault_root / self.learner_profile

    @classmethod
    def load(cls, vault_root: Path, learning_dir: str = "Learning") -> "VaultConfig":
        md_path = vault_root / learning_dir / "Config.md"
        yaml_path = vault_root / learning_dir / "config.yaml"
        if md_path.exists():
            raw, _ = split_frontmatter(md_path.read_text(encoding="utf-8"))
        elif yaml_path.exists():
            raw = parse_yaml_mapping(yaml_path.read_text(encoding="utf-8"))
        else:
            return cls(vault_root=vault_root, learning_dir=learning_dir)
        ladder = raw.get("review_ladder")
        if not isinstance(ladder, list) or not all(isinstance(x, int) for x in ladder):
            ladder = [1, 3, 7, 21, 60]
        renderers = raw.get("renderers")
        if not isinstance(renderers, list) or not all(isinstance(x, str) for x in renderers):
            renderers = ["mermaid", "canvas"]
        return cls(
            vault_root=vault_root,
            schema_version=int(raw.get("schema_version") or SCHEMA_VERSION),
            learning_dir=learning_dir,
            notes_dir=str(raw.get("notes_dir") or "Notes"),
            skills_dir=str(raw.get("skills_dir") or f"{learning_dir}/Skills"),
            roadmaps_dir=str(raw.get("roadmaps_dir") or f"{learning_dir}/Roadmaps"),
            policies_dir=str(raw.get("policies_dir") or f"{learning_dir}/policies"),
            study_map=str(raw.get("study_map") or f"{learning_dir}/Study Map.md"),
            study_canvas=str(raw.get("study_canvas") or f"{learning_dir}/Study Map.canvas"),
            revlog=str(raw.get("revlog") or f"{learning_dir}/events.jsonl"),
            learner_profile=str(raw.get("learner_profile") or f"{learning_dir}/Learner Profile.md"),
            scheduler=str(raw.get("scheduler") or "ladder"),
            implicit_credit=bool(raw.get("implicit_credit", True)),
            implicit_credit_factor=float(raw.get("implicit_credit_factor") or 0.35),
            default_learn_policy=str(
                raw.get("default_learn_policy") or raw.get("default_learning_policy") or "lyceum-default"
            ),
            default_review_policy=str(raw.get("default_review_policy") or "none"),
            default_note_policy=str(raw.get("default_note_policy") or "ask"),
            default_grounding=str(raw.get("default_grounding") or "guided"),
            vault_indexing=str(raw.get("vault_indexing") or "focused"),
            default_target_level=int(raw.get("default_target_level") or 4),
            prereq_ready_level=int(raw.get("prereq_ready_level") or 3),
            checks_to_advance=int(raw.get("checks_to_advance") or 2),
            require_unprompted=bool(raw.get("require_unprompted", True)),
            require_edge_case_for_l5=bool(raw.get("require_edge_case_for_l5", True)),
            review_ladder=ladder,
            renderers=renderers,
        )

    def to_markdown(self) -> str:
        """Render Config.md (YAML frontmatter + concise Obsidian-readable guide)."""
        fm = {
            "type": "config",
            "schema_version": self.schema_version,
            "notes_dir": self.notes_dir,
            "scheduler": self.scheduler,
            "implicit_credit": self.implicit_credit,
            "default_learn_policy": self.default_learn_policy,
            "default_review_policy": self.default_review_policy,
            "default_note_policy": self.default_note_policy,
            "default_grounding": self.default_grounding,
            "vault_indexing": self.vault_indexing,
            "default_target_level": self.default_target_level,
            "checks_to_advance": self.checks_to_advance,
            "review_ladder": self.review_ladder,
            "renderers": self.renderers,
        }
        body = (
            "\n# Lyceum Config\n\n"
            "Edit the YAML properties above directly in Obsidian.\n\n"
            "- **`scheduler`**: `ladder` *(default)* or `fsrs` *(Anki-grade adaptive intervals)*\n"
            "- **`implicit_credit`**: `true` refreshes prerequisites when you pass an advanced skill\n"
            "- **`default_learn_policy`**: `lyceum-default` *(fork)* or `jane-street-socratic` *(original)*\n"
            "- **`default_review_policy`**: `none` *(default, opt-in per skill)* or `anki-recall` *(vault-wide spaced review after mastery)*\n"
            "- **`default_note_policy`**: `ask` *(default)*, `auto`, or `manual`\n"
            "- **`default_grounding`**: `strict`, `guided`, or `open`\n"
            "- **`vault_indexing`**: `focused` *(default)* or `full` *(deep whole-vault scan)*\n"
        )
        return render_markdown(fm, body)

    def to_yaml(self) -> str:
        """Emit raw YAML mapping (legacy/programmatic helper)."""
        return (
            "# Lyceum configuration (Layer 0 open schema)\n"
            + dump_yaml_mapping(
                {
                    "schema_version": self.schema_version,
                    "notes_dir": self.notes_dir,
                    "scheduler": self.scheduler,
                    "implicit_credit": self.implicit_credit,
                    "default_learn_policy": self.default_learn_policy,
                    "default_review_policy": self.default_review_policy,
                    "default_note_policy": self.default_note_policy,
                    "default_grounding": self.default_grounding,
                    "vault_indexing": self.vault_indexing,
                    "default_target_level": self.default_target_level,
                    "checks_to_advance": self.checks_to_advance,
                    "review_ladder": self.review_ladder,
                    "renderers": self.renderers,
                }
            )
            + "\n"
        )


@dataclass
class Subskill:
    name: str
    level: int = 0
    checks: int = 0
    unprompted: bool = False
    declared: bool = False

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "level": max(0, min(5, int(self.level))),
            "checks": max(0, int(self.checks)),
            "unprompted": bool(self.unprompted),
        }
        if self.declared:
            out["declared"] = True
        return out

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Subskill":
        return cls(
            name=str(d.get("name") or "").strip(),
            level=max(0, min(5, int(d.get("level") or 0))),
            checks=max(0, int(d.get("checks") or 0)),
            unprompted=bool(d.get("unprompted", False)),
            declared=bool(d.get("declared", False)),
        )


@dataclass
class SkillCard:
    path: Path
    title: str
    created: dt.date | None = None
    domain: str = "General"
    mastery: int = 0
    target_level: int = 4
    priority: str = "normal"
    status: str = "active"
    learn_policy: str = "lyceum-default"
    review_policy: str = "anki-recall"  # "anki-recall" | "lyceum-default" | "jane-street-socratic" | "none"
    note_policy: str = "ask"
    grounding: str = "guided"
    deadline: dt.date | None = None
    part_of: list[str] = field(default_factory=list)
    depends_on: list[str] = field(default_factory=list)
    related: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    last_tested: dt.date | None = None
    next_review: dt.date | None = None
    review_interval: int | None = None
    stability: float | None = None
    difficulty: float | None = None
    fail_streak: int = 0
    checks_at_level: int = 0
    declared: bool = False
    subskills: list[Subskill] = field(default_factory=list)
    tags: list[str] = field(default_factory=lambda: ["skill"])
    body: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def active_policy(self) -> str:
        """Select review_policy for mastered or maintain-only skills; learn_policy during active acquisition."""
        if self.review_policy != "none" and (self.mastery >= self.target_level or self.priority == "maintain"):
            return self.review_policy
        return self.learn_policy

    @property
    def active_phase(self) -> str:
        if self.priority == "maintain":
            return "maintain"
        if self.mastery >= self.target_level:
            return "complete" if self.review_policy == "none" else "review"
        return "learn"

    @property
    def progress_pct(self) -> int:
        if self.subskills:
            total = sum(s.level for s in self.subskills)
            return round((total / (5 * len(self.subskills))) * 100)
        return round((self.mastery / 5) * 100)

    @property
    def has_declared(self) -> bool:
        return self.declared or any(s.declared for s in self.subskills)

    def recompute_mastery(self) -> None:
        """Roll up overall mastery from subskills; cannot hit target_level until all subskills do."""
        if not self.subskills:
            self.mastery = max(0, min(5, int(self.mastery)))
        else:
            levels = [s.level for s in self.subskills]
            min_lvl = min(levels)
            avg_floor = sum(levels) // len(levels)
            if min_lvl >= self.target_level:
                self.mastery = min_lvl
            else:
                self.mastery = min(max(0, self.target_level - 1), avg_floor)
        if self.priority == "parked":
            self.status = "parked"
        elif self.mastery >= self.target_level:
            self.status = "mastered" if self.mastery >= 4 else "complete"
        elif self.mastery == 0 and self.last_tested is None:
            self.status = "queued"
        else:
            self.status = "active"

    @classmethod
    def from_file(cls, path: Path, config: VaultConfig | None = None) -> "SkillCard | None":
        text = path.read_text(encoding="utf-8")
        fm, body = split_frontmatter(text)
        if str(fm.get("type") or "").strip().lower() != "skill" and not fm.get("skill"):
            return None

        def _str_list(key: str) -> list[str]:
            val = fm.get(key)
            if isinstance(val, list):
                return [str(x) for x in val if x is not None and str(x).strip()]
            if isinstance(val, str) and val.strip():
                return [val.strip()]
            return []

        raw_sub = fm.get("subskills")
        subskills: list[Subskill] = []
        if isinstance(raw_sub, list):
            for item in raw_sub:
                if isinstance(item, dict) and item.get("name"):
                    subskills.append(Subskill.from_dict(item))

        known = set(SKILL_KEY_ORDER) | {"skill", "learning_policy"}
        extra = {k: v for k, v in fm.items() if k not in known}

        default_lp = config.default_learn_policy if config else "lyceum-default"
        default_rp = config.default_review_policy if config else "anki-recall"
        default_np = config.default_note_policy if config else "ask"
        default_gr = config.default_grounding if config else "guided"
        default_tl = config.default_target_level if config else 4

        ri = fm.get("review_interval")
        review_interval = int(ri) if isinstance(ri, int) or (isinstance(ri, str) and ri.isdigit()) else None

        sources = _str_list("sources")
        grounding_val = fm.get("grounding")
        grounding = str(grounding_val).lower() if grounding_val else (default_gr if sources else "open")

        priority_val = str(fm.get("priority") or "normal").lower()
        learn_pol = str(fm.get("learn_policy") or fm.get("learning_policy") or default_lp)
        rev_pol_raw = fm.get("review_policy")
        if rev_pol_raw is not None and str(rev_pol_raw).strip():
            review_pol = str(rev_pol_raw).lower()
        elif priority_val == "maintain":
            review_pol = "anki-recall"
        else:
            review_pol = default_rp

        return cls(
            path=path,
            title=path.stem,
            created=parse_iso_date(fm.get("created")),
            domain=str(fm.get("domain") or "General"),
            mastery=max(0, min(5, int(fm.get("mastery") or 0))),
            target_level=max(1, min(5, int(fm.get("target_level") or default_tl))),
            priority=priority_val,
            status=str(fm.get("status") or "active").lower(),
            learn_policy=learn_pol,
            review_policy=review_pol,
            note_policy=str(fm.get("note_policy") or default_np),
            grounding=grounding,
            deadline=parse_iso_date(fm.get("deadline")),
            part_of=_str_list("part_of"),
            depends_on=_str_list("depends_on"),
            related=_str_list("related"),
            notes=_str_list("notes"),
            sources=sources,
            last_tested=parse_iso_date(fm.get("last_tested")),
            next_review=parse_iso_date(fm.get("next_review")),
            review_interval=review_interval,
            stability=_opt_float(fm.get("stability")),
            difficulty=_opt_float(fm.get("difficulty")),
            fail_streak=max(0, int(fm.get("fail_streak") or 0)),
            checks_at_level=max(0, int(fm.get("checks_at_level") or 0)),
            declared=bool(fm.get("declared", False)),
            subskills=subskills,
            tags=_str_list("tags") or ["skill"],
            body=body,
            extra=extra,
        )

    def to_frontmatter(self) -> dict[str, Any]:
        fm: dict[str, Any] = {
            "type": "skill",
            "created": self.created.isoformat() if self.created else None,
            "domain": self.domain,
            "mastery": self.mastery,
            "target_level": self.target_level,
            "priority": self.priority,
            "status": self.status,
            "learn_policy": self.learn_policy,
            "review_policy": self.review_policy,
            "note_policy": self.note_policy,
            "grounding": self.grounding,
            "deadline": self.deadline.isoformat() if self.deadline else None,
            "part_of": self.part_of,
            "depends_on": self.depends_on,
            "related": self.related,
            "notes": self.notes,
            "sources": self.sources,
            "last_tested": self.last_tested.isoformat() if self.last_tested else None,
            "next_review": self.next_review.isoformat() if self.next_review else None,
            "review_interval": self.review_interval,
            "stability": round(self.stability, 2) if self.stability is not None else None,
            "difficulty": round(self.difficulty, 2) if self.difficulty is not None else None,
            "fail_streak": self.fail_streak,
            "checks_at_level": self.checks_at_level,
            "subskills": [s.to_dict() for s in self.subskills],
            "tags": self.tags,
        }
        if self.declared:
            fm["declared"] = True
        fm.update(self.extra)
        return fm

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        content = render_markdown(self.to_frontmatter(), self.body, key_order=SKILL_KEY_ORDER)
        self.path.write_text(content, encoding="utf-8")

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "path": str(self.path),
            "created": self.created.isoformat() if self.created else None,
            "domain": self.domain,
            "mastery": self.mastery,
            "target_level": self.target_level,
            "progress_pct": self.progress_pct,
            "priority": self.priority,
            "status": self.status,
            "declared": self.has_declared,
            "learn_policy": self.learn_policy,
            "review_policy": self.review_policy,
            "active_policy": self.active_policy,
            "active_phase": self.active_phase,
            "note_policy": self.note_policy,
            "grounding": self.grounding,
            "deadline": self.deadline.isoformat() if self.deadline else None,
            "part_of": [extract_wikilink_target(x) for x in self.part_of],
            "depends_on": [extract_wikilink_target(x) for x in self.depends_on],
            "related": [extract_wikilink_target(x) for x in self.related],
            "notes": [extract_wikilink_target(x) for x in self.notes],
            "sources": self.sources,
            "last_tested": self.last_tested.isoformat() if self.last_tested else None,
            "next_review": self.next_review.isoformat() if self.next_review else None,
            "review_interval": self.review_interval,
            "stability": self.stability,
            "difficulty": self.difficulty,
            "fail_streak": self.fail_streak,
            "subskills": [s.to_dict() for s in self.subskills],
        }
