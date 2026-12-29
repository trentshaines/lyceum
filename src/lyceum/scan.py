"""Zero-token deterministic vault X-ray (`lyceum scan-notes`).

Scans `notes_dir` metadata (frontmatter tags, type, created, backlinks, mtime staleness,
and existing Skill Card coverage) so outer agents and sidecar subagents can organize
large vaults cheaply without reading hundreds of raw files blindly.
"""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Any

from .dag import IGNORED_DIRS, SkillGraph
from .frontmatter import split_frontmatter
from .models import VaultConfig, extract_wikilink_target


WIKILINK_ALL_RE = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|[^\]]+)?\]\]")


def _extract_tags(fm: dict[str, Any]) -> list[str]:
    raw = fm.get("tags")
    if isinstance(raw, list):
        return [str(x).strip().lstrip("#").lower() for x in raw if x is not None and str(x).strip()]
    if isinstance(raw, str) and raw.strip():
        return [t.strip().lstrip("#").lower() for t in re.split(r"[,\s]+", raw) if t.strip()]
    return []


def scan_vault_notes(
    config: VaultConfig,
    graph: SkillGraph | None = None,
    *,
    query: str | None = None,
    tag: str | None = None,
    stale_days: int = 180,
    unlinked_only: bool = False,
    limit: int = 30,
    summary: bool = False,
    today: dt.date | None = None,
) -> dict[str, Any]:
    """Scan notes_dir deterministically and return either a compact vault summary or filtered notes."""
    today = today or dt.date.today()
    notes_root = config.notes_path
    if not notes_root.is_dir():
        return {
            "notes_dir": config.notes_dir,
            "total_notes": 0,
            "mocs": [],
            "top_tags": [],
            "notes": [],
        }

    # Build map of evergreen note stem -> list of Skill Card titles referencing it
    skill_links: dict[str, list[str]] = {}
    if graph is not None:
        for title, card in graph.skills.items():
            for raw_n in card.notes:
                target = extract_wikilink_target(raw_n)
                stem = Path(target).stem if "/" in target else target
                skill_links.setdefault(stem.lower(), []).append(title)

    records: list[dict[str, Any]] = []
    backlink_counts: dict[str, int] = {}

    for path in sorted(notes_root.rglob("*.md")):
        if any(part in IGNORED_DIRS for part in path.relative_to(config.vault_root).parts):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        fm, body = split_frontmatter(text)
        note_type = str(fm.get("type") or "note").strip().lower()
        tags = _extract_tags(fm)
        out_links = {
            (Path(m.group(1).strip()).stem if "/" in m.group(1) else m.group(1).strip()).lower()
            for m in WIKILINK_ALL_RE.finditer(text)
        }
        for target_low in out_links:
            if target_low and target_low != path.stem.lower():
                backlink_counts[target_low] = backlink_counts.get(target_low, 0) + 1

        mtime_date = dt.date.fromtimestamp(path.stat().st_mtime)
        days_stale = max(0, (today - mtime_date).days)
        linked = sorted(skill_links.get(path.stem.lower(), []))
        records.append(
            {
                "title": path.stem,
                "path": path.relative_to(config.vault_root).as_posix(),
                "type": note_type,
                "tags": tags,
                "out_links": len(out_links),
                "backlinks": 0,  # populated in second pass
                "modified": mtime_date.isoformat(),
                "days_stale": days_stale,
                "is_stale": days_stale >= stale_days,
                "linked_skills": linked,
                "chars": len(body.strip()),
            }
        )

    for rec in records:
        rec["backlinks"] = backlink_counts.get(rec["title"].lower(), 0)

    if summary:
        mocs = sorted(
            (r for r in records if r["type"] == "moc" or "moc" in r["tags"]),
            key=lambda r: (-r["backlinks"], -r["out_links"], r["title"].lower()),
        )[:limit]

        tag_stats: dict[str, dict[str, Any]] = {}
        for r in records:
            for t in r["tags"]:
                if t in {"moc", "note"}:
                    continue
                slot = tag_stats.setdefault(
                    t, {"tag": t, "count": 0, "stale_count": 0, "linked_count": 0, "total_stale": 0}
                )
                slot["count"] += 1
                slot["total_stale"] += r["days_stale"]
                if r["is_stale"]:
                    slot["stale_count"] += 1
                if r["linked_skills"]:
                    slot["linked_count"] += 1

        top_tags = []
        for slot in sorted(tag_stats.values(), key=lambda x: (-x["count"], x["tag"]))[:25]:
            top_tags.append(
                {
                    "tag": slot["tag"],
                    "count": slot["count"],
                    "stale_count": slot["stale_count"],
                    "linked_count": slot["linked_count"],
                    "avg_days_stale": round(slot["total_stale"] / slot["count"]),
                }
            )

        hubs = sorted(records, key=lambda r: (-r["backlinks"], -r["out_links"], r["title"].lower()))[:limit]
        stale_hubs = sorted(
            (r for r in records if r["is_stale"] and not r["linked_skills"] and r["chars"] >= 150),
            key=lambda r: (-r["backlinks"], -r["out_links"], -r["days_stale"]),
        )[:limit]

        return {
            "notes_dir": config.notes_dir,
            "total_notes": len(records),
            "linked_notes_count": sum(1 for r in records if r["linked_skills"]),
            "stale_threshold_days": stale_days,
            "mocs": [
                {"title": r["title"], "path": r["path"], "backlinks": r["backlinks"], "out_links": r["out_links"], "days_stale": r["days_stale"]}
                for r in mocs
            ],
            "top_tags": top_tags,
            "top_hubs": [
                {"title": r["title"], "tags": r["tags"], "backlinks": r["backlinks"], "days_stale": r["days_stale"], "linked_skills": r["linked_skills"]}
                for r in hubs
            ],
            "stale_refresh_candidates": [
                {"title": r["title"], "tags": r["tags"], "backlinks": r["backlinks"], "days_stale": r["days_stale"]}
                for r in stale_hubs
            ],
        }

    # Filtered query mode
    filtered = records
    if query:
        terms = [t.lower() for t in re.split(r"\s+", query.strip()) if t]
        filtered = [
            r
            for r in filtered
            if all(
                (term in r["title"].lower()) or any(term in tg for tg in r["tags"])
                for term in terms
            )
        ]
    if tag:
        tg_low = tag.strip().lstrip("#").lower()
        filtered = [r for r in filtered if tg_low in r["tags"]]
    if unlinked_only:
        filtered = [r for r in filtered if not r["linked_skills"]]

    filtered.sort(key=lambda r: (-r["backlinks"], r["days_stale"], r["title"].lower()))
    return {
        "notes_dir": config.notes_dir,
        "total_notes": len(records),
        "matched_count": len(filtered),
        "notes": filtered[:limit],
    }
