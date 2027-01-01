"""Pluggable spaced-repetition schedulers (ladder, pure-Python FSRS, FIRe, deadline compression)."""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, field
from typing import Any, Protocol

from .dag import SkillGraph
from .models import SkillCard, Subskill, VaultConfig
from .plugins import SCHEDULER_GROUP, load_plugin
from .policies import resolve_policy
from .revlog import ReviewEvent, append_event


PRIORITY_RANK = {"high": 0, "normal": 1, "maintain": 2, "parked": 3}
RATING_TO_GRADE = {"again": 1, "hard": 2, "good": 3, "easy": 4}


@dataclass
class ScheduleResult:
    interval: int
    next_review: dt.date
    stability: float | None = None
    difficulty: float | None = None


class Scheduler(Protocol):
    name: str

    def next_schedule(
        self,
        card: SkillCard,
        config: VaultConfig,
        *,
        rating: str,
        today: dt.date,
    ) -> ScheduleResult: ...


class LadderScheduler:
    """Simple, human-predictable review ladder (default: 1, 3, 7, 21, 60 days)."""

    name = "ladder"

    def next_schedule(
        self,
        card: SkillCard,
        config: VaultConfig,
        *,
        rating: str,
        today: dt.date,
    ) -> ScheduleResult:
        ladder = config.review_ladder or [1, 3, 7, 21, 60]
        if rating == "again":
            interval = ladder[0]
        elif card.review_interval is None:
            idx = 1 if (rating == "easy" and len(ladder) > 1) else 0
            interval = ladder[idx]
        else:
            rung = 0
            for i, days in enumerate(ladder):
                if days <= card.review_interval:
                    rung = i
            if rating == "hard":
                next_rung = rung
            elif rating == "easy":
                next_rung = min(len(ladder) - 1, rung + 2)
            else:
                next_rung = min(len(ladder) - 1, rung + 1)
            interval = ladder[next_rung]

        interval = _compress_for_deadline(interval, today, card.deadline)
        return ScheduleResult(
            interval=interval,
            next_review=today + dt.timedelta(days=interval),
            stability=card.stability,
            difficulty=card.difficulty,
        )


class FSRSScheduler:
    """Zero-dependency pure-Python FSRS scheduler (Anki-grade stability & difficulty)."""

    name = "fsrs"

    _INIT_S = {1: 0.4, 2: 1.2, 3: 3.1, 4: 10.0}
    _INIT_D = {1: 7.2, 2: 6.2, 3: 5.0, 4: 3.5}

    def next_schedule(
        self,
        card: SkillCard,
        config: VaultConfig,
        *,
        rating: str,
        today: dt.date,
    ) -> ScheduleResult:
        g = RATING_TO_GRADE.get(rating, 3)

        if card.stability is None or card.difficulty is None:
            s_new = self._INIT_S[g]
            d_new = self._INIT_D[g]
        else:
            s_old = max(0.2, float(card.stability))
            d_old = max(1.0, min(10.0, float(card.difficulty)))
            elapsed = (
                max(0, (today - card.last_tested).days)
                if card.last_tested is not None
                else (card.review_interval or 1)
            )
            retrievability = (1.0 + elapsed / (9.0 * s_old)) ** -1.0
            # Mean-reverting difficulty update
            d_new = max(1.0, min(10.0, d_old - 0.6 * (g - 3) + 0.05 * (5.0 - d_old)))
            if g == 1:
                s_new = max(1.0, s_old * 0.35)
            else:
                mod = {2: 0.65, 3: 1.0, 4: 1.45}[g]
                growth = math.exp(1.1) * (11.0 - d_new) * (s_old ** -0.15) * (
                    math.exp(0.8 * (1.0 - retrievability)) - 1.0
                )
                s_new = s_old * (1.0 + max(0.05, growth) * mod)
                if g >= 3:
                    s_new = max(s_new, s_old * 1.15)

        interval = max(1, round(s_new))
        interval = _compress_for_deadline(interval, today, card.deadline)
        return ScheduleResult(
            interval=interval,
            next_review=today + dt.timedelta(days=interval),
            stability=round(s_new, 2),
            difficulty=round(d_new, 2),
        )


BUILTIN_SCHEDULERS: dict[str, Any] = {
    "ladder": LadderScheduler,
    "fsrs": FSRSScheduler,
}


def get_scheduler(name: str) -> Scheduler:
    return load_plugin(SCHEDULER_GROUP, name, BUILTIN_SCHEDULERS)


def _compress_for_deadline(interval: int, today: dt.date, deadline: dt.date | None) -> int:
    """Keep reviews landing before an upcoming exam/interview deadline."""
    if deadline is None or deadline <= today:
        return interval
    days_left = (deadline - today).days
    buffer = 2 if days_left > 3 else 1
    max_allowed = max(1, days_left - buffer)
    return min(interval, max_allowed)


@dataclass
class RecordOutcome:
    skill: str
    subskill: str | None
    previous_level: int
    new_level: int
    skill_mastery: int
    checks: int
    rating: str
    scheduler: str
    next_review: dt.date | None
    review_interval: int | None
    kind: str = "check"
    declared: bool = False
    implicit_updates: list[dict[str, Any]] = field(default_factory=list)
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill": self.skill,
            "subskill": self.subskill,
            "previous_level": self.previous_level,
            "new_level": self.new_level,
            "skill_mastery": self.skill_mastery,
            "checks": self.checks,
            "kind": self.kind,
            "declared": self.declared,
            "rating": self.rating,
            "scheduler": self.scheduler,
            "next_review": self.next_review.isoformat() if self.next_review else None,
            "review_interval": self.review_interval,
            "implicit_updates": self.implicit_updates,
            "note": self.note,
        }


def _find_or_create_subskill(card: SkillCard, name: str) -> Subskill:
    low = name.strip().lower()
    for s in card.subskills:
        if s.name.lower() == low:
            return s
    matches = [s for s in card.subskills if low in s.name.lower()]
    if len(matches) == 1:
        return matches[0]
    created = Subskill(name=name.strip(), level=0, checks=0, unprompted=False)
    card.subskills.append(created)
    return created


def _apply_implicit_credit(
    card: SkillCard,
    graph: SkillGraph,
    config: VaultConfig,
    *,
    today: dt.date,
    scheduler_name: str,
) -> list[dict[str, Any]]:
    """FIRe-style implicit repetition: passing an advanced skill refreshes prerequisite due dates."""
    if not config.implicit_credit or not card.review_interval:
        return []
    updates: list[dict[str, Any]] = []
    # BFS over prerequisites with exponential decay
    queue: list[tuple[str, float]] = [(dep, config.implicit_credit_factor) for dep in graph.prereqs.get(card.title, [])]
    visited: set[str] = {card.title}

    while queue:
        dep_title, weight = queue.pop(0)
        if dep_title in visited or weight < 0.1 or dep_title not in graph.skills:
            continue
        visited.add(dep_title)
        dep_card = graph.skills[dep_title]
        if dep_card.next_review is not None and dep_card.mastery > 0:
            bonus = max(1, round(card.review_interval * weight))
            base = max(today, dep_card.next_review)
            cap = max(2, (dep_card.review_interval or 1) * 2)
            new_interval = min(cap, (dep_card.review_interval or 1) + bonus)
            new_interval = _compress_for_deadline(new_interval, today, dep_card.deadline)
            new_next = max(base, today + dt.timedelta(days=new_interval))
            if new_next > dep_card.next_review:
                dep_card.next_review = new_next
                dep_card.review_interval = new_interval
                if dep_card.stability is not None:
                    dep_card.stability = round(dep_card.stability + bonus * 0.5, 2)
                dep_card.save()
                updates.append(
                    {
                        "skill": dep_title,
                        "bonus_days": bonus,
                        "next_review": new_next.isoformat(),
                    }
                )
                append_event(
                    config.revlog_path,
                    ReviewEvent(
                        ts=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                        date=today.isoformat(),
                        skill=dep_title,
                        subskill=None,
                        kind="implicit",
                        result="pass",
                        rating="good",
                        unprompted=True,
                        edge_case=False,
                        prev_level=dep_card.mastery,
                        new_level=dep_card.mastery,
                        skill_mastery=dep_card.mastery,
                        scheduler=scheduler_name,
                        next_review=new_next.isoformat(),
                        interval=new_interval,
                        policy=dep_card.active_policy,
                    ),
                )
        for next_dep in graph.prereqs.get(dep_title, []):
            queue.append((next_dep, weight * config.implicit_credit_factor))

    return updates


def record_attempt(
    card: SkillCard,
    config: VaultConfig,
    *,
    passed: bool,
    today: dt.date | None = None,
    subskill_name: str | None = None,
    unprompted: bool = True,
    edge_case: bool = False,
    high_confidence: bool = False,
    rating: str | None = None,
    is_review: bool = False,
    set_level: int | None = None,
    force: bool = False,
    graph: SkillGraph | None = None,
    log_event: bool = True,
) -> RecordOutcome:
    """Apply a diagnostic placement, jump, user-declared override, or tutoring check."""
    today = today or dt.date.today()
    checks_needed = max(1, config.checks_to_advance)
    req_unprompted = config.require_unprompted
    req_edge_l5 = config.require_edge_case_for_l5
    scheduler = get_scheduler(config.scheduler)

    # Derive Anki-compatible rating if not explicitly supplied
    if set_level is not None:
        eff_rating = "declared" if force else "placed"
    elif rating in RATING_TO_GRADE:
        eff_rating = rating
        passed = rating != "again"
    else:
        eff_rating = ("easy" if high_confidence else "good") if passed else "again"

    target_sub: Subskill | None = None
    if subskill_name:
        target_sub = _find_or_create_subskill(card, subskill_name)
        prev_level = target_sub.level
    else:
        prev_level = card.mastery

    note = ""
    implicit_updates: list[dict[str, Any]] = []
    event_kind = "review" if is_review else "check"
    result_str = "pass" if passed else "fail"
    is_declared = False

    if set_level is not None:
        clamped = max(0, min(5, int(set_level)))
        if clamped == 5 and not force:
            raise ValueError(
                "Level 5 (teachable / edge-case tested) cannot be skipped to directly. "
                "Place at 4/5 and pass an unprompted --edge-case check, or pass --force only "
                "when the user explicitly asks to declare 5/5."
            )
        if not unprompted and clamped > 2 and not force:
            raise ValueError(
                "Prompted placement (--prompted) caps at 2/5 (gist). "
                "Levels 3-4 require unprompted evidence, or pass --force only when the user "
                "explicitly asks to declare this level."
            )

        if force:
            event_kind = "user_declared"
            result_str = "declared"
            is_declared = True
            note = f"User-declared at level {clamped}/5 (untested)."
        elif prev_level > 0 and clamped > prev_level:
            event_kind = "jump"
            result_str = "placed"
            note = f"Holistic jump from {prev_level}/5 to {clamped}/5."
        else:
            event_kind = "diagnostic"
            result_str = "placed"
            note = f"Placed directly at level {clamped}/5."

        if target_sub is not None:
            target_sub.level = clamped
            target_sub.checks = 0
            target_sub.unprompted = False
            target_sub.declared = is_declared
        else:
            card.mastery = clamped
            card.checks_at_level = 0
            card.declared = is_declared
        card.last_tested = today
        if clamped > 0 and card.review_interval is None and card.review_policy != "none":
            sched = scheduler.next_schedule(card, config, rating="good", today=today)
            card.review_interval = sched.interval
            card.next_review = sched.next_review
            card.stability = sched.stability
            card.difficulty = sched.difficulty
    elif passed:
        card.fail_streak = 0
        card.last_tested = today
        if card.review_policy != "none":
            sched = scheduler.next_schedule(card, config, rating=eff_rating, today=today)
            card.review_interval = sched.interval
            card.next_review = sched.next_review
            card.stability = sched.stability
            card.difficulty = sched.difficulty

        if target_sub is not None:
            target_sub.declared = False
            target_sub.checks += 1
            if unprompted:
                target_sub.unprompted = True
            if target_sub.level < 2:
                # Orientation / gist tier (L0->L1->L2): 1 check suffices, prompted allowed
                target_sub.level += 1
                target_sub.checks = 0
                target_sub.unprompted = False
                note = f"Promoted '{target_sub.name}' to {target_sub.level}/5."
            else:
                unprompted_ok = (not req_unprompted) or target_sub.unprompted
                can_promote = target_sub.level < 5 and target_sub.checks >= checks_needed and unprompted_ok
                if target_sub.level == 4 and req_edge_l5 and not edge_case:
                    can_promote = False
                    note = (
                        f"Passed check ({target_sub.checks}/{checks_needed}) at 4/5. "
                        "Level 5 requires passing an edge-case/adversarial check (--edge-case)."
                    )
                elif can_promote:
                    target_sub.level += 1
                    target_sub.checks = 0
                    target_sub.unprompted = False
                    note = f"Promoted '{target_sub.name}' to {target_sub.level}/5."
                else:
                    remaining = max(0, checks_needed - target_sub.checks)
                    if remaining > 0:
                        note = f"Check {target_sub.checks}/{checks_needed} recorded; needs {remaining} more independent check(s) to advance."
                    elif not unprompted_ok:
                        note = "Prompted checks cap at 2/5 (gist) — needs at least 1 unprompted recall check to advance."
                    else:
                        note = f"Maintained mastery at {target_sub.level}/5."
        else:
            card.declared = False
            card.checks_at_level += 1
            if card.mastery < 2:
                card.mastery += 1
                card.checks_at_level = 0
                note = f"Promoted '{card.title}' to {card.mastery}/5."
            else:
                unprompted_ok = (not req_unprompted) or unprompted
                can_promote = card.mastery < 5 and card.checks_at_level >= checks_needed and unprompted_ok
                if card.mastery == 4 and req_edge_l5 and not edge_case:
                    can_promote = False
                    note = "Level 5 requires passing an edge-case/adversarial check (--edge-case)."
                elif can_promote:
                    card.mastery += 1
                    card.checks_at_level = 0
                    note = f"Promoted '{card.title}' to {card.mastery}/5."
                else:
                    if not unprompted_ok and card.checks_at_level >= checks_needed:
                        note = "Prompted checks cap at 2/5 (gist) — needs at least 1 unprompted recall check to advance."
                    else:
                        note = f"Check {card.checks_at_level}/{checks_needed} recorded at {card.mastery}/5."

        if graph is not None:
            implicit_updates = _apply_implicit_credit(
                card, graph, config, today=today, scheduler_name=scheduler.name
            )
    else:
        card.fail_streak += 1
        card.last_tested = today
        if card.review_policy != "none" or is_review:
            sched = scheduler.next_schedule(card, config, rating="again", today=today)
            card.review_interval = sched.interval
            card.next_review = sched.next_review
            card.stability = sched.stability
            card.difficulty = sched.difficulty

        demote = is_review or card.fail_streak >= 2
        if target_sub is not None:
            target_sub.declared = False
            target_sub.checks = 0
            target_sub.unprompted = False
            if demote and target_sub.level > 0:
                target_sub.level -= 1
                card.fail_streak = 0
                note = f"Demoted '{target_sub.name}' to {target_sub.level}/5 after {'failed review' if is_review else 'repeated misses'}."
            else:
                note = f"Miss recorded on '{target_sub.name}' (fail streak: {card.fail_streak})."
        else:
            card.declared = False
            card.checks_at_level = 0
            if demote and card.mastery > 0:
                card.mastery -= 1
                card.fail_streak = 0
                note = f"Demoted '{card.title}' to {card.mastery}/5."
            else:
                note = f"Miss recorded on '{card.title}' (fail streak: {card.fail_streak})."

    card.recompute_mastery()
    # Learn-only mode (review_policy: none): stop scheduling spaced reviews once target mastery is earned
    if card.mastery >= card.target_level and card.review_policy == "none":
        card.next_review = None
        card.review_interval = None

    new_level = target_sub.level if target_sub is not None else card.mastery
    checks = target_sub.checks if target_sub is not None else card.checks_at_level

    if log_event:
        pol = resolve_policy(config, card)
        append_event(
            config.revlog_path,
            ReviewEvent(
                ts=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                date=today.isoformat(),
                skill=card.title,
                subskill=target_sub.name if target_sub else None,
                kind=event_kind,
                result=result_str,
                rating=eff_rating,
                unprompted=unprompted,
                edge_case=edge_case,
                prev_level=prev_level,
                new_level=new_level,
                skill_mastery=card.mastery,
                scheduler=scheduler.name,
                next_review=card.next_review.isoformat() if card.next_review else None,
                interval=card.review_interval,
                policy=card.active_policy,
                policy_hash=pol.policy_hash,
            ),
        )

    return RecordOutcome(
        skill=card.title,
        subskill=target_sub.name if target_sub else None,
        previous_level=prev_level,
        new_level=new_level,
        skill_mastery=card.mastery,
        checks=checks,
        kind=event_kind,
        declared=is_declared,
        rating=eff_rating,
        scheduler=scheduler.name,
        next_review=card.next_review,
        review_interval=card.review_interval,
        implicit_updates=implicit_updates,
        note=note,
    )


def build_due_queue(
    graph: SkillGraph,
    today: dt.date | None = None,
    domain: str | None = None,
    under: str | None = None,
) -> dict[str, Any]:
    """Build deterministic review and study recommendations across actionable skills."""
    today = today or dt.date.today()
    reviews_due: list[tuple[tuple[int, int, str], dict[str, Any]]] = []
    ready_to_learn: list[tuple[tuple[int, int, str], dict[str, Any]]] = []
    blocked: list[dict[str, Any]] = []
    parked: list[dict[str, Any]] = []

    scoped_set: set[str] | None = None
    if under:
        root_card = graph.resolve(under)
        if root_card is None:
            raise KeyError(f"Parent skill not found: {under}")
        scoped_set = graph.descendants(root_card.title) | {root_card.title}

    for title, card in graph.skills.items():
        if domain and card.domain.lower() != domain.lower():
            continue
        if scoped_set is not None and title not in scoped_set:
            continue
        # Skip pure umbrella/container nodes (they roll up descendants rather than being drilled directly)
        if graph.is_umbrella(title):
            continue
        if card.priority == "parked" or card.status == "parked":
            parked.append({"title": title, "domain": card.domain, "mastery": card.mastery})
            continue

        blockers = graph.blocking_prereqs(title)
        days_overdue: int | None = None
        if card.next_review is not None:
            days_overdue = (today - card.next_review).days

        entry = {
            "title": title,
            "domain": card.domain,
            "mastery": card.mastery,
            "target_level": card.target_level,
            "priority": card.priority,
            "status": card.status,
            "active_phase": card.active_phase,
            "active_policy": card.active_policy,
            "deadline": card.deadline.isoformat() if card.deadline else None,
            "next_review": card.next_review.isoformat() if card.next_review else None,
            "days_overdue": days_overdue,
            "blocking_prereqs": blockers,
        }

        review_enabled = card.active_phase in {"review", "maintain"}
        if review_enabled and days_overdue is not None and days_overdue >= 0:
            sort_key = (PRIORITY_RANK.get(card.priority, 1), -days_overdue, title.lower())
            reviews_due.append((sort_key, entry))
        elif card.priority == "maintain":
            # Maintain-only skills never enter active ready_to_learn; they only surface when due for refresh
            continue
        elif blockers:
            blocked.append(entry)
        elif card.mastery < card.target_level:
            in_prog = 0 if card.mastery > 0 else 1
            sort_key = (PRIORITY_RANK.get(card.priority, 1), in_prog, title.lower())
            ready_to_learn.append((sort_key, entry))

    reviews_due.sort(key=lambda x: x[0])
    ready_to_learn.sort(key=lambda x: x[0])
    blocked.sort(key=lambda x: (PRIORITY_RANK.get(x["priority"], 1), x["title"].lower()))
    parked.sort(key=lambda x: x["title"].lower())

    return {
        "date": today.isoformat(),
        "scheduler": graph.config.scheduler,
        "reviews_due": [x[1] for x in reviews_due],
        "ready_to_learn": [x[1] for x in ready_to_learn],
        "blocked": blocked,
        "parked": parked,
    }
