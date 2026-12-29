"""Append-only learning & review event log (`Learning/events.jsonl`), analytics, and timeline snapshots."""
from __future__ import annotations

import datetime as dt
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .dag import SkillGraph


@dataclass
class ReviewEvent:
    ts: str  # ISO 8601 UTC timestamp
    date: str  # YYYY-MM-DD
    skill: str
    subskill: str | None
    kind: str  # "check" | "review" | "diagnostic" | "implicit"
    result: str  # "pass" | "fail" | "placed"
    rating: str  # "again" | "hard" | "good" | "easy" | "placed"
    unprompted: bool
    edge_case: bool
    prev_level: int
    new_level: int
    skill_mastery: int
    scheduler: str
    next_review: str | None
    interval: int | None
    policy: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def append_event(revlog_path: Path, event: ReviewEvent) -> None:
    revlog_path.parent.mkdir(parents=True, exist_ok=True)
    with revlog_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event.to_dict(), ensure_ascii=False) + "\n")


def read_events(
    revlog_path: Path,
    *,
    skill: str | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    if not revlog_path.exists():
        return []
    events: list[dict[str, Any]] = []
    for line in revlog_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if skill and str(obj.get("skill", "")).lower() != skill.lower():
            continue
        events.append(obj)
    if limit is not None and limit > 0:
        return events[-limit:]
    return events


def compute_stats(
    revlog_path: Path,
    *,
    today: dt.date | None = None,
    window_days: int = 30,
) -> dict[str, Any]:
    """Compute Anki-style review stats: total checks, retention rate, streak, daily activity."""
    today = today or dt.date.today()
    events = read_events(revlog_path)
    scored = [e for e in events if e.get("result") in {"pass", "fail"} and e.get("kind") != "implicit"]

    total = len(scored)
    passes = sum(1 for e in scored if e.get("result") == "pass")
    retention_pct = round((passes / total) * 100, 1) if total else None

    # Windowed stats
    cutoff = (today - dt.timedelta(days=window_days - 1)).isoformat()
    recent = [e for e in scored if str(e.get("date", "")) >= cutoff]
    recent_passes = sum(1 for e in recent if e.get("result") == "pass")
    recent_retention = round((recent_passes / len(recent)) * 100, 1) if recent else None

    # Daily counts and streak
    active_dates: set[str] = {str(e.get("date")) for e in events if e.get("date")}
    streak = 0
    cursor = today
    while cursor.isoformat() in active_dates:
        streak += 1
        cursor -= dt.timedelta(days=1)

    by_skill: dict[str, dict[str, int]] = {}
    for e in scored:
        sk = str(e.get("skill", ""))
        slot = by_skill.setdefault(sk, {"pass": 0, "fail": 0})
        slot[e["result"]] += 1

    hardest = sorted(
        (
            {
                "skill": sk,
                "attempts": counts["pass"] + counts["fail"],
                "fail_rate_pct": round((counts["fail"] / (counts["pass"] + counts["fail"])) * 100, 1),
            }
            for sk, counts in by_skill.items()
            if counts["fail"] > 0
        ),
        key=lambda x: (-x["fail_rate_pct"], -x["attempts"], x["skill"]),
    )[:5]

    return {
        "date": today.isoformat(),
        "total_events": len(events),
        "total_scored": total,
        "overall_retention_pct": retention_pct,
        "window_days": window_days,
        "recent_scored": len(recent),
        "recent_retention_pct": recent_retention,
        "streak_days": streak,
        "active_days": len(active_dates),
        "hardest_skills": hardest,
    }


def snapshot_at(
    graph: "SkillGraph",
    revlog_path: Path,
    *,
    as_of: dt.date | None = None,
) -> dict[str, Any]:
    """Reconstruct the non-hierarchical Skill Graph (both learn & review state) at any date."""
    events = read_events(revlog_path)
    all_dates: set[str] = set()
    first_event_date: dict[str, str] = {}

    for e in events:
        d = str(e.get("date") or "")
        sk = str(e.get("skill") or "")
        if d:
            all_dates.add(d)
            if sk and (sk not in first_event_date or d < first_event_date[sk]):
                first_event_date[sk] = d

    for title, card in graph.skills.items():
        if card.created:
            all_dates.add(card.created.isoformat())

    target_date = (as_of or dt.date.today()).isoformat()
    sorted_dates = sorted(all_dates)

    # Replay all learning & review events up to target_date
    mastery_at: dict[str, int] = {}
    subskills_at: dict[str, dict[str, int]] = {}
    last_event_at: dict[str, dict[str, Any]] = {}

    for e in events:
        d = str(e.get("date") or "")
        if not d or d > target_date:
            continue
        sk = str(e.get("skill") or "")
        if not sk:
            continue
        if "skill_mastery" in e and e["skill_mastery"] is not None:
            mastery_at[sk] = int(e["skill_mastery"])
        elif e.get("subskill") is None and e.get("new_level") is not None:
            mastery_at[sk] = int(e["new_level"])
        if e.get("subskill") and e.get("new_level") is not None:
            subskills_at.setdefault(sk, {})[str(e["subskill"])] = int(e["new_level"])
        last_event_at[sk] = e

    visible_titles: list[str] = []
    nodes: list[dict[str, Any]] = []
    for title in graph.topological_order():
        card = graph.skills[title]
        born = card.created.isoformat() if card.created else first_event_date.get(title)
        if born is not None and born > target_date:
            continue
        visible_titles.append(title)
        if title in mastery_at:
            lvl = mastery_at[title]
        elif title in subskills_at and subskills_at[title]:
            vals = list(subskills_at[title].values())
            lvl = min(vals) if min(vals) >= card.target_level else min(card.target_level - 1, sum(vals) // len(vals))
        else:
            lvl = 0 if events else card.mastery

        phase = (
            ("complete" if card.review_policy == "none" else "review")
            if lvl >= card.target_level
            else "learn"
        )
        last_ev = last_event_at.get(title)
        nodes.append(
            {
                "id": title,
                "domain": card.domain,
                "created": born,
                "mastery": lvl,
                "target_level": card.target_level,
                "phase": phase,
                "priority": card.priority,
                "learn_policy": card.learn_policy,
                "review_policy": card.review_policy,
                "last_event_date": last_ev.get("date") if last_ev else None,
                "last_event_kind": last_ev.get("kind") if last_ev else None,
                "subskills": subskills_at.get(title, {s.name: 0 for s in card.subskills}),
            }
        )

    visible_set = set(visible_titles)
    edges: list[dict[str, str]] = []
    for t in visible_titles:
        for dep in graph.prereqs.get(t, []):
            if dep in visible_set:
                edges.append({"source": dep, "target": t, "kind": "depends_on"})
        for par in graph.parents.get(t, []):
            if par in visible_set:
                edges.append({"source": par, "target": t, "kind": "part_of"})
    seen_rel: set[tuple[str, str]] = set()
    for t in visible_titles:
        for rel in graph.related_skills.get(t, []):
            if rel in visible_set:
                pair = tuple(sorted((t, rel)))
                if pair not in seen_rel:
                    seen_rel.add(pair)
                    edges.append({"source": pair[0], "target": pair[1], "kind": "related"})

    return {
        "as_of": target_date,
        "dates": sorted_dates,
        "node_count": len(nodes),
        "edge_count": len(edges),
        "nodes": nodes,
        "edges": edges,
    }
