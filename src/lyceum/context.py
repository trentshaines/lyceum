"""Stateless local context compiler for AI agents (`lyceum context`).

Decoupled from `dag.py` so graph topology stays pure while agents can pull
either a full cold-start context packet or a compact `--brief` card packet.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .dag import SkillGraph
from .models import extract_wikilink_target
from .policies import list_policy_metadata, resolve_policy
from .revlog import read_events
from .vault_ops import load_global_config

TEXT_SOURCE_EXTS = {".md", ".txt", ".rst", ".py", ".ts", ".js", ".cpp", ".h", ".c", ".rs", ".sql", ".sh", ".yaml", ".yml", ".json"}


def _resolve_sources(
    graph: SkillGraph,
    note_index: dict[str, Path],
    sources: list[str],
    *,
    brief: bool,
    max_chars: int,
) -> list[dict[str, Any]]:
    resolved: list[dict[str, Any]] = []
    for raw in sources:
        src = raw.strip()
        if not src:
            continue
        if src.startswith(("http://", "https://")):
            resolved.append({"source": src, "kind": "url", "path": None})
            continue
        target = extract_wikilink_target(src)
        candidate: Path | None = None
        if src.startswith("[[") or target.lower() in note_index:
            stem = Path(target).stem if "/" in target else target
            candidate = note_index.get(stem.lower())
        if candidate is None:
            p = Path(target).expanduser()
            if not p.is_absolute():
                p = graph.config.vault_root / p
            if p.exists() and p.is_file():
                candidate = p
        if candidate and candidate.exists():
            entry: dict[str, Any] = {
                "source": src,
                "kind": "text" if candidate.suffix.lower() in TEXT_SOURCE_EXTS else "file",
                "path": str(candidate),
            }
            if not brief and entry["kind"] == "text":
                try:
                    text = candidate.read_text(encoding="utf-8")
                    truncated = len(text) > max_chars
                    entry["content"] = text[:max_chars] + ("\n...[truncated]" if truncated else "")
                except OSError:
                    pass
            resolved.append(entry)
        else:
            resolved.append({"source": src, "kind": "unresolved", "path": None})
    return resolved


def build_context(
    graph: SkillGraph,
    skill_name: str,
    *,
    mode: str = "auto",  # "auto" | "learn" | "review"
    brief: bool = False,
    max_note_chars: int = 3500,
) -> dict[str, Any]:
    """Compile a stateless, history-free context packet for any node in the graph."""
    card = graph.resolve(skill_name)
    if card is None:
        raise KeyError(f"Skill not found: {skill_name}")

    if mode == "learn":
        policy_override = card.learn_policy
    elif mode == "review":
        policy_override = card.review_policy if card.review_policy != "none" else "anki-recall"
    else:
        policy_override = None

    note_index = graph._index_vault_notes()
    linked_notes: list[dict[str, Any]] = []
    for raw_n in card.notes:
        target = extract_wikilink_target(raw_n)
        stem = Path(target).stem if "/" in target else target
        npath = note_index.get(stem.lower())
        if npath and npath.exists():
            if brief:
                linked_notes.append({"title": target, "path": str(npath)})
            else:
                content = npath.read_text(encoding="utf-8")
                truncated = len(content) > max_note_chars
                linked_notes.append(
                    {
                        "title": target,
                        "path": str(npath),
                        "content": content[:max_note_chars] + ("\n...[truncated]" if truncated else ""),
                    }
                )
        else:
            linked_notes.append({"title": target, "path": None})

    def _brief_node(t: str) -> dict[str, Any]:
        c = graph.skills[t]
        return {
            "title": c.title,
            "domain": c.domain,
            "mastery": c.mastery,
            "target_level": c.target_level,
            "status": c.status,
            "path": str(c.path),
        }

    # Lightweight pointers to higher part_of ancestors (pull-on-demand by agent; no prose dump)
    ancestors: list[dict[str, str]] = []
    seen_anc: set[str] = {card.title, *graph.parents.get(card.title, [])}
    queue = [p for p in graph.parents.get(card.title, [])]
    while queue:
        cur = queue.pop(0)
        for par in graph.parents.get(cur, []):
            if par not in seen_anc and par in graph.skills:
                seen_anc.add(par)
                ancestors.append({"title": par, "path": str(graph.skills[par].path)})
                queue.append(par)

    policy = resolve_policy(graph.config, card, override=policy_override)
    recent_reviews = read_events(graph.config.revlog_path, skill=card.title, limit=5)
    loaded_sources = _resolve_sources(
        graph,
        note_index,
        card.sources,
        brief=brief,
        max_chars=max_note_chars,
    )
    gcfg = load_global_config()
    sandbox_dir = str(
        Path(str(gcfg.get("sandbox_dir") or (Path.home() / "lyceum-sandbox"))).expanduser()
    )

    packet: dict[str, Any] = {
        "mode": mode,
        "skill": card.to_summary_dict(),
        "body": card.body.strip(),
        "sandbox_dir": sandbox_dir,
        "mastery_contract": {
            "checks_to_advance": graph.config.checks_to_advance,
            "require_unprompted": graph.config.require_unprompted,
            "require_edge_case_for_l5": graph.config.require_edge_case_for_l5,
            "prereq_ready_level": graph.config.prereq_ready_level,
            "scheduler": graph.config.scheduler,
        },
        "neighborhood": {
            "part_of": [_brief_node(t) for t in graph.parents.get(card.title, [])],
            "ancestors": ancestors,
            "children": [_brief_node(t) for t in graph.children.get(card.title, [])],
            "depends_on": [_brief_node(t) for t in graph.prereqs.get(card.title, [])],
            "blocking_prereqs": graph.blocking_prereqs(card.title),
            "unlocks": [_brief_node(t) for t in graph.unlocks.get(card.title, [])],
            "related": [_brief_node(t) for t in graph.related_skills.get(card.title, [])],
        },
        "linked_notes": linked_notes,
        "loaded_sources": loaded_sources,
        "policy": policy.to_dict(),
        "recent_reviews": recent_reviews,
    }

    if not brief:
        profile_text = ""
        if graph.config.learner_profile_path.exists():
            profile_text = graph.config.learner_profile_path.read_text(encoding="utf-8").strip()
        packet["pedagogy_instructions"] = policy.pedagogy_body
        packet["note_policy_instructions"] = policy.note_policy_body
        packet["learner_profile"] = profile_text
        packet["available_policies"] = [
            {
                "name": p["name"],
                "role": p["role"],
                "best_for_levels": p["best_for_levels"],
                "description": p["description"],
            }
            for p in list_policy_metadata(graph.config, "pedagogy")
        ]

    return packet
