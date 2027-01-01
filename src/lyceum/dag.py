"""Pure DAG discovery, lateral links, cycle detection, and vault linting."""
from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from pathlib import Path

from .models import (
    SkillCard,
    VALID_GROUNDINGS,
    VALID_PRIORITIES,
    VaultConfig,
    extract_wikilink_target,
)
from .policies import lint_policies


IGNORED_DIRS = {".git", ".obsidian", ".claude", ".agent", ".trash", "node_modules", "__pycache__"}


@dataclass
class LintIssue:
    severity: str  # "error" | "warning" | "info"
    skill: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"severity": self.severity, "skill": self.skill, "message": self.message}


@dataclass
class SkillGraph:
    config: VaultConfig
    skills: dict[str, SkillCard]  # canonical title -> SkillCard
    by_lower: dict[str, str] = field(default_factory=dict)
    prereqs: dict[str, list[str]] = field(default_factory=dict)  # directed: skill -> prereq titles
    unlocks: dict[str, list[str]] = field(default_factory=dict)  # reverse: skill -> dependent titles
    parents: dict[str, list[str]] = field(default_factory=dict)  # directed: skill -> part_of parent titles
    children: dict[str, list[str]] = field(default_factory=dict)  # reverse: parent -> member child titles
    related_skills: dict[str, list[str]] = field(default_factory=dict)  # undirected lateral links
    broken_depends: dict[str, list[str]] = field(default_factory=dict)
    broken_part_of: dict[str, list[str]] = field(default_factory=dict)
    broken_related: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def load(cls, config: VaultConfig) -> "SkillGraph":
        skills: dict[str, SkillCard] = {}
        by_lower: dict[str, str] = {}

        roots = [config.skills_path] if config.skills_path.exists() else []
        seen_paths: set[Path] = set()

        def _scan_dir(base: Path) -> None:
            for path in sorted(base.rglob("*.md")):
                if any(part in IGNORED_DIRS for part in path.relative_to(config.vault_root).parts):
                    continue
                if path in seen_paths:
                    continue
                seen_paths.add(path)
                card = SkillCard.from_file(path, config=config)
                if card is not None:
                    skills[card.title] = card
                    by_lower[card.title.lower()] = card.title

        for r in roots:
            _scan_dir(r)

        prereqs: dict[str, list[str]] = {t: [] for t in skills}
        unlocks: dict[str, list[str]] = {t: [] for t in skills}
        parents: dict[str, list[str]] = {t: [] for t in skills}
        children: dict[str, list[str]] = {t: [] for t in skills}
        related_skills: dict[str, list[str]] = {t: [] for t in skills}
        broken_depends: dict[str, list[str]] = {}
        broken_part_of: dict[str, list[str]] = {}
        broken_related: dict[str, list[str]] = {}

        for title, card in skills.items():
            for raw_dep in card.depends_on:
                dep_name = extract_wikilink_target(raw_dep)
                dep_stem = Path(dep_name).stem if "/" in dep_name else dep_name
                resolved = by_lower.get(dep_stem.lower())
                if resolved is None:
                    broken_depends.setdefault(title, []).append(dep_name)
                else:
                    if resolved not in prereqs[title]:
                        prereqs[title].append(resolved)
                    if title not in unlocks[resolved]:
                        unlocks[resolved].append(title)

            for raw_par in card.part_of:
                par_name = extract_wikilink_target(raw_par)
                par_stem = Path(par_name).stem if "/" in par_name else par_name
                resolved = by_lower.get(par_stem.lower())
                if resolved is None:
                    broken_part_of.setdefault(title, []).append(par_name)
                elif resolved != title:
                    if resolved not in parents[title]:
                        parents[title].append(resolved)
                    if title not in children[resolved]:
                        children[resolved].append(title)

            for raw_rel in card.related:
                rel_name = extract_wikilink_target(raw_rel)
                rel_stem = Path(rel_name).stem if "/" in rel_name else rel_name
                resolved = by_lower.get(rel_stem.lower())
                if resolved is None:
                    broken_related.setdefault(title, []).append(rel_name)
                elif resolved != title:
                    if resolved not in related_skills[title]:
                        related_skills[title].append(resolved)
                    if title not in related_skills[resolved]:
                        related_skills[resolved].append(title)

        return cls(
            config=config,
            skills=skills,
            by_lower=by_lower,
            prereqs=prereqs,
            unlocks=unlocks,
            parents=parents,
            children=children,
            related_skills=related_skills,
            broken_depends=broken_depends,
            broken_part_of=broken_part_of,
            broken_related=broken_related,
        )

    def resolve(self, name: str) -> SkillCard | None:
        clean = extract_wikilink_target(name)
        stem = Path(clean).stem if "/" in clean else clean
        canonical = self.by_lower.get(stem.lower())
        return self.skills.get(canonical) if canonical else None

    def descendants(self, title: str) -> set[str]:
        """Return all transitive child nodes under `title` via `part_of` edges."""
        seen: set[str] = set()
        stack = list(self.children.get(title, []))
        while stack:
            cur = stack.pop()
            if cur in seen or cur == title:
                continue
            seen.add(cur)
            stack.extend(self.children.get(cur, []))
        return seen

    def is_umbrella(self, title: str) -> bool:
        """True if node is a pure container/umbrella organizing child skills (no direct subskills/tests)."""
        card = self.skills.get(title)
        if not card:
            return False
        return bool(self.children.get(title)) and not card.subskills and card.last_tested is None

    def effective_progress_pct(self, title: str) -> int:
        """Progress % for any node; umbrella nodes automatically roll up from descendant leaves."""
        card = self.skills[title]
        if not self.is_umbrella(title):
            return card.progress_pct
        desc = self.descendants(title)
        leaves = [t for t in desc if not self.is_umbrella(t)]
        if not leaves:
            return card.progress_pct
        return round(sum(self.skills[t].progress_pct for t in leaves) / len(leaves))

    def blocking_prereqs(self, title: str) -> list[str]:
        threshold = self.config.prereq_ready_level
        blockers: list[str] = []
        for dep in self.prereqs.get(title, []):
            dep_card = self.skills[dep]
            needed = min(threshold, dep_card.target_level)
            if dep_card.mastery < needed:
                blockers.append(dep)
        return blockers

    def is_ready(self, title: str) -> bool:
        return len(self.blocking_prereqs(title)) == 0

    def find_cycles(self) -> list[list[str]]:
        return self._find_directed_cycles(self.prereqs)

    def find_part_of_cycles(self) -> list[list[str]]:
        return self._find_directed_cycles(self.parents)

    def _find_directed_cycles(self, adj: dict[str, list[str]]) -> list[list[str]]:
        state: dict[str, int] = {}
        stack: list[str] = []
        cycles: list[list[str]] = []

        def dfs(node: str) -> None:
            state[node] = 1
            stack.append(node)
            for nxt in adj.get(node, []):
                st = state.get(nxt, 0)
                if st == 1:
                    idx = stack.index(nxt)
                    cycles.append(stack[idx:] + [nxt])
                elif st == 0:
                    dfs(nxt)
            stack.pop()
            state[node] = 2

        for title in sorted(self.skills):
            if state.get(title, 0) == 0:
                dfs(title)
        return cycles

    def topological_order(self) -> list[str]:
        visited: set[str] = set()
        order: list[str] = []

        def visit(node: str, trail: set[str]) -> None:
            if node in visited or node in trail:
                return
            trail.add(node)
            for dep in self.prereqs.get(node, []):
                visit(dep, trail)
            trail.remove(node)
            visited.add(node)
            order.append(node)

        for title in sorted(self.skills):
            visit(title, set())
        return order

    def prerequisite_closure(self, seeds: list[str]) -> list[str]:
        wanted: set[str] = set()

        def collect(title: str) -> None:
            if title in wanted or title not in self.skills:
                return
            wanted.add(title)
            for dep in self.prereqs.get(title, []):
                collect(dep)

        for s in seeds:
            card = self.resolve(s)
            if card:
                collect(card.title)
        return [t for t in self.topological_order() if t in wanted]

    def _index_vault_notes(self) -> dict[str, Path]:
        index: dict[str, Path] = {}
        for path in self.config.vault_root.rglob("*.md"):
            if any(part in IGNORED_DIRS for part in path.relative_to(self.config.vault_root).parts):
                continue
            key = path.stem.lower()
            # Prefer notes inside notes_dir if duplicate names exist
            if key not in index or str(path).startswith(str(self.config.notes_path)):
                index[key] = path
        return index

    def lint(self) -> list[LintIssue]:
        issues: list[LintIssue] = []

        for cycle in self.find_cycles():
            chain = " -> ".join(cycle)
            issues.append(LintIssue("error", cycle[0], f"Prerequisite cycle detected: {chain}"))

        for cycle in self.find_part_of_cycles():
            chain = " -> ".join(cycle)
            issues.append(LintIssue("error", cycle[0], f"part_of hierarchy cycle detected: {chain}"))

        for title, missing_deps in self.broken_depends.items():
            for dep in missing_deps:
                issues.append(LintIssue("error", title, f"Unresolved depends_on skill: [[{dep}]]"))

        for title, missing_pars in self.broken_part_of.items():
            for par in missing_pars:
                issues.append(LintIssue("warning", title, f"Unresolved part_of parent: [[{par}]]"))

        for title, missing_rel in self.broken_related.items():
            for rel in missing_rel:
                issues.append(LintIssue("warning", title, f"Unresolved related skill: [[{rel}]]"))

        note_index = self._index_vault_notes()
        pedagogy_dir = self.config.policies_path / "pedagogy"
        notes_policy_dir = self.config.policies_path / "notes"

        for title, card in sorted(self.skills.items()):
            if card.priority not in VALID_PRIORITIES:
                issues.append(LintIssue("warning", title, f"Unknown priority '{card.priority}'"))
            if card.grounding not in VALID_GROUNDINGS:
                issues.append(LintIssue("warning", title, f"Unknown grounding '{card.grounding}'"))
            for raw_note in card.notes:
                target = extract_wikilink_target(raw_note)
                stem = Path(target).stem if "/" in target else target
                if stem.lower() not in note_index:
                    issues.append(LintIssue("warning", title, f"Linked note not found in vault: [[{target}]]"))
            if pedagogy_dir.exists() and not (pedagogy_dir / f"{card.learn_policy}.md").exists():
                issues.append(
                    LintIssue("warning", title, f"Learn policy file not found: {card.learn_policy}.md")
                )
            if (
                pedagogy_dir.exists()
                and card.review_policy != "none"
                and not (pedagogy_dir / f"{card.review_policy}.md").exists()
            ):
                issues.append(
                    LintIssue("warning", title, f"Review policy file not found: {card.review_policy}.md")
                )
            if notes_policy_dir.exists() and not (notes_policy_dir / f"{card.note_policy}.md").exists():
                issues.append(
                    LintIssue("warning", title, f"Note policy file not found: {card.note_policy}.md")
                )
            if len(card.subskills) > 7:
                issues.append(
                    LintIssue(
                        "warning",
                        title,
                        f"Has {len(card.subskills)} inline subskills (>7); consider splitting with `lyceum promote`.",
                    )
                )

        # Curation hygiene: domain spelling/casing drift
        domains_seen = sorted({c.domain for c in self.skills.values() if c.domain})
        for i, d1 in enumerate(domains_seen):
            for d2 in domains_seen[i + 1 :]:
                n1 = d1.lower().replace("-", " ").strip()
                n2 = d2.lower().replace("-", " ").strip()
                if n1 == n2 or difflib.SequenceMatcher(None, n1, n2).ratio() >= 0.85:
                    issues.append(
                        LintIssue(
                            "warning",
                            d2,
                            f"Possible duplicate domain spelling: '{d1}' vs '{d2}'.",
                        )
                    )

        # Curation hygiene: near-duplicate skill titles
        titles = sorted(self.skills.keys())
        for i, t1 in enumerate(titles):
            for t2 in titles[i + 1 :]:
                if difflib.SequenceMatcher(None, t1.lower(), t2.lower()).ratio() >= 0.86:
                    issues.append(
                        LintIssue(
                            "warning",
                            t2,
                            f"Very similar skill title to '{t1}'; consider `lyceum merge` if overlapping.",
                        )
                    )

        # Curation hygiene: redundant transitive depends_on shortcuts
        def _transitive_prereqs(start: str) -> set[str]:
            seen: set[str] = set()
            stack = list(self.prereqs.get(start, []))
            while stack:
                cur = stack.pop()
                if cur in seen:
                    continue
                seen.add(cur)
                stack.extend(self.prereqs.get(cur, []))
            return seen

        for title in titles:
            direct = self.prereqs.get(title, [])
            if len(direct) >= 2:
                for dep in direct:
                    other_reach: set[str] = set()
                    for other in direct:
                        if other != dep:
                            other_reach |= _transitive_prereqs(other)
                    if dep in other_reach:
                        issues.append(
                            LintIssue(
                                "info",
                                title,
                                f"Redundant transitive prerequisite [[{dep}]] (already implied via another prerequisite).",
                            )
                        )

        # Curation hygiene: isolated active skills
        for title in titles:
            card = self.skills[title]
            ch = self.children.get(title, [])
            if (
                len(titles) >= 4
                and card.priority in {"high", "normal"}
                and not self.parents.get(title)
                and not ch
                and not self.prereqs.get(title)
                and not self.unlocks.get(title)
                and not self.related_skills.get(title)
            ):
                issues.append(
                    LintIssue(
                        "info",
                        title,
                        "Isolated active skill (no part_of, depends_on, unlocks, or related links).",
                    )
                )

        # Policy hygiene: validate installed pedagogy & note policies
        for p_iss in lint_policies(self.config):
            issues.append(LintIssue(p_iss["severity"], p_iss["skill"], p_iss["message"]))

        return issues
