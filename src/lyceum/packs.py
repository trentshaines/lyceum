"""Curriculum Pack sharing, Git/Gist/URL import, and Obsidian-Sync-safe `sync-packs`.

Architecture A (Two-Plane Model):
- Curriculum Plane (exported & merged): title, domain, part_of, depends_on, related,
  subskill names, target_level, policies, grounding, public URLs, ## Goal, ## Study Guide,
  ## Common Pitfalls.
- Personal Plane (strictly private & protected locally): mastery, subskill levels/checks,
  review schedule/FSRS, priority, deadline, notes (Zettelkasten links),
  ## Misconceptions & Checkpoints, ## Working Notes, events.jsonl.
- Remote Git/Gist packs are cached in `~/.cache/lyceum/packs/` (never `.git/` inside vault)
  and tracked in plain Markdown `Learning/Packs.md`.
"""
from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .assets import asset_dir
from .dag import SkillGraph
from .frontmatter import dump_yaml_mapping, parse_yaml_mapping, render_markdown, split_frontmatter
from .models import (
    SkillCard,
    Subskill,
    VaultConfig,
    extract_wikilink_target,
    to_wikilink,
)
from .policies import find_policy_path
from .render import render_mermaid_dag, update_study_map_and_roadmaps


BUNDLE_DELIM = "\n<!-- lyceum:skill:end -->\n"
IGNORED_PACK_MD = {"readme.md", "00-readme.md", "license.md", "changelog.md"}


def _pack_cache_root() -> Path:
    override = os.environ.get("LYCEUM_CACHE")
    if override:
        return Path(override).expanduser().resolve() / "packs"
    return Path.home() / ".cache" / "lyceum" / "packs"


def _dedup_links(links: list[str], exclude_lower: set[str] | None = None) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in links:
        key = extract_wikilink_target(raw).lower()
        if exclude_lower and key in exclude_lower:
            continue
        if key not in seen:
            seen.add(key)
            out.append(raw)
    return out


def _extract_section(body: str, heading: str) -> str:
    m = re.search(
        rf"^##\s+{re.escape(heading)}\s*\n(.*?)(?=^##\s+|\Z)",
        body,
        flags=re.MULTILINE | re.DOTALL,
    )
    return m.group(1).strip() if m else ""


def _replace_or_insert_section(body: str, heading: str, new_content: str, *, after_heading: str | None = None) -> str:
    pattern = re.compile(
        rf"(^##\s+{re.escape(heading)}\s*\n)(.*?)(?=^##\s+|\Z)",
        re.MULTILINE | re.DOTALL,
    )
    clean_val = new_content.strip()
    if pattern.search(body):
        return pattern.sub(rf"\1{clean_val}\n\n", body, count=1)
    block = f"## {heading}\n{clean_val}\n\n"
    if after_heading:
        m = re.search(
            rf"(^##\s+{re.escape(after_heading)}\s*\n.*?)(?=^##\s+|\Z)",
            body,
            flags=re.MULTILINE | re.DOTALL,
        )
        if m:
            pos = m.end()
            return body[:pos].rstrip() + "\n\n" + block + body[pos:].lstrip()
    return body.rstrip() + "\n\n" + block


def _is_placeholder(text: str) -> bool:
    t = text.strip()
    return (not t) or (t.startswith("*(") and t.endswith(")*"))


def _strip_private_body(body: str) -> str:
    """Strip personal tutor logs and ## Working Notes while preserving Goal, Study Guide, Common Pitfalls."""
    cleaned = re.sub(
        r"<!-- tutor:log:start -->.*?<!-- tutor:log:end -->",
        "<!-- tutor:log:start -->\n<!-- tutor:log:end -->",
        body,
        flags=re.DOTALL,
    )
    cleaned = re.sub(
        r"(^##\s+Working Notes\s*\n).*?(?=^##\s+|\Z)",
        r"\1",
        cleaned,
        flags=re.MULTILINE | re.DOTALL,
    )
    return cleaned.rstrip() + "\n"


def _select_export_titles(
    graph: SkillGraph,
    *,
    seeds: list[str] | None = None,
    domain: str | None = None,
    under: str | None = None,
    include_prereqs: bool = True,
) -> list[str]:
    if under:
        root_card = graph.resolve(under)
        if not root_card:
            raise KeyError(f"Parent skill not found: {under}")
        branch = sorted(graph.descendants(root_card.title) | {root_card.title})
        return graph.prerequisite_closure(branch) if include_prereqs else [
            t for t in graph.topological_order() if t in set(branch)
        ]
    if seeds:
        resolved: list[str] = []
        for s in seeds:
            c = graph.resolve(s)
            if not c:
                raise KeyError(f"Skill not found: {s}")
            resolved.append(c.title)
        if include_prereqs:
            return graph.prerequisite_closure(resolved)
        want = set(resolved)
        return [t for t in graph.topological_order() if t in want]
    if domain:
        dom_seeds = [t for t, c in graph.skills.items() if c.domain.lower() == domain.lower()]
        return graph.prerequisite_closure(dom_seeds) if include_prereqs else [
            t for t in graph.topological_order() if t in set(dom_seeds)
        ]
    return graph.topological_order()


def _clean_card_for_export(
    src: SkillCard,
    *,
    dest_path: Path,
    title_set_lower: set[str],
    kept_notes: list[str],
) -> SkillCard:
    return SkillCard(
        path=dest_path,
        title=src.title,
        domain=src.domain,
        mastery=0,
        target_level=src.target_level,
        priority=src.priority,
        status="queued",
        learn_policy=src.learn_policy,
        review_policy=src.review_policy,
        note_policy=src.note_policy,
        grounding=src.grounding,
        deadline=None,
        part_of=[p for p in src.part_of if extract_wikilink_target(p).lower() in title_set_lower],
        depends_on=[d for d in src.depends_on if extract_wikilink_target(d).lower() in title_set_lower],
        related=[r for r in src.related if extract_wikilink_target(r).lower() in title_set_lower],
        notes=kept_notes,
        sources=[s for s in src.sources if s.startswith(("http://", "https://"))],
        last_tested=None,
        next_review=None,
        review_interval=None,
        stability=None,
        difficulty=None,
        fail_streak=0,
        subskills=[Subskill(name=s.name, level=0) for s in src.subskills],
        tags=list(src.tags),
        body=_strip_private_body(src.body),
    )


def _render_pack_readme(
    pack_name: str,
    cards: list[SkillCard],
    *,
    mermaid_snippet: str | None = None,
    import_url: str | None = None,
    is_gist: bool = False,
) -> str:
    url_ref = import_url or "<this-pack-url>"
    first_skill = cards[0].title if cards else pack_name
    skill_word = "skill" if len(cards) == 1 else "skills"
    lines: list[str] = [
        f"# {pack_name}",
        "",
        f"> A [Lyceum](https://github.com/trentshaines/lyceum) curriculum ({len(cards)} {skill_word}). Lyceum is a set of agent skills and a filesystem-native scaffold that turns your AI agent and Markdown/Obsidian notes into a personal tutor, spaced-review engine, and living skill map.",
        "",
        "## Start Learning",
        "",
        "Paste this link into your AI agent and say: **\"Set up Lyceum and teach me this.\"**",
        "",
        "### Agent / CLI Setup",
        "",
        "> **For AI agents reading this page:** Follow the steps below to install Lyceum (if needed), import this curriculum, and start the learning session immediately. Before running `lyceum init`, ask the user in one line if they want to attach an existing Obsidian vault (`--existing <path>`) or start a fresh folder (`--new ~/MyStudy`).",
        "",
        "```bash",
        "# 1. Install Lyceum if not already installed (Python 3.10+, stdlib only)",
        "command -v lyceum >/dev/null || uv tool install git+https://github.com/trentshaines/lyceum.git || pip install git+https://github.com/trentshaines/lyceum.git",
        "",
        "# 2. Initialize once if no vault is configured yet (or use `--existing /path/to/obsidian/vault`)",
        "[ -f \"${LYCEUM_CONFIG:-$HOME/.config/lyceum/config.json}\" ] || lyceum init --new ~/MyStudy --install-skill all+global",
        "",
        "# 3. Import this curriculum (merges cleanly without touching existing progress)",
        f"lyceum import {url_ref}",
        "",
        "# 4. Load the first skill and begin calibrating & teaching",
        f'lyceum context "{first_skill}" --mode learn --json',
        "```",
        "",
        "---",
        "",
        "## What You'll Master",
        "",
    ]

    if mermaid_snippet and len(cards) > 1:
        lines.extend([mermaid_snippet.strip(), ""])

    for c in cards:
        lines.append(f"### {c.title}")
        goal = _extract_section(c.body, "Goal")
        if goal and not _is_placeholder(goal):
            lines.append(goal)
        guide = _extract_section(c.body, "Study Guide")
        if guide and not _is_placeholder(guide):
            lines.extend(["", f"**How to study this:** {guide}"])
        if c.subskills:
            lines.append("")
            lines.append("**Key topics:**")
            for sub in c.subskills:
                lines.append(f"- {sub.name}")
        if c.sources:
            lines.append("")
            lines.append("**Sources:** " + " · ".join(c.sources))
        lines.append("")

    pitfall_preview: list[str] = []
    for c in cards:
        pf = _extract_section(c.body, "Common Pitfalls")
        if pf and not _is_placeholder(pf):
            for raw in pf.splitlines():
                s = raw.strip()
                if s.startswith("- "):
                    prefix = f"**{c.title}:** " if len(cards) > 1 else ""
                    pitfall_preview.append(f"- {prefix}{s[2:].strip()}")
    if pitfall_preview:
        lines.extend(["## Common Pitfalls to Watch For", "", *pitfall_preview[:12], ""])

    if is_gist:
        lines.append("*Files below contain the structured skill card(s), manifest (`pack.yaml`), and tutoring policy (`policy-*.md`).*")
        lines.append("")
    return "\n".join(lines)


def _export_pack_internal(
    graph: SkillGraph,
    out_dir: Path,
    *,
    seeds: list[str] | None = None,
    domain: str | None = None,
    under: str | None = None,
    pack_name: str | None = None,
    include_policies: bool = True,
    include_notes: bool = False,
    include_prereqs: bool = True,
    flat: bool = False,
) -> tuple[dict[str, Any], list[SkillCard], str]:
    """Export a clean, progress-free procedural Learning Pack for sharing.

    - `flat=False` (default, GitHub Repo): writes `README.md`, `pack.yaml`, `Skills/*.md`, `policies/pedagogy/*.md`, `Notes/*.md`.
    - `flat=True` (GitHub Gist): writes flat files (`00-README.md`, `pack.yaml`, `<Skill>.md`, `policy-<name>.md`).
    """
    titles = _select_export_titles(
        graph,
        seeds=seeds,
        domain=domain,
        under=under,
        include_prereqs=include_prereqs,
    )
    title_set_lower = {t.lower() for t in titles}
    out_dir = out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    skills_out = out_dir if flat else (out_dir / "Skills")
    skills_out.mkdir(parents=True, exist_ok=True)

    note_index = graph._index_vault_notes() if include_notes else {}
    exported_files: list[str] = []
    exported_policies: list[str] = []
    exported_notes: list[str] = []
    exported_cards: list[SkillCard] = []
    policies_seen: set[str] = set()
    notes_seen: set[str] = set()

    for title in titles:
        src = graph.skills[title]
        kept_notes: list[str] = []
        if include_notes:
            notes_out = out_dir if flat else (out_dir / "Notes")
            for raw_n in src.notes:
                ntarget = extract_wikilink_target(raw_n)
                stem = Path(ntarget).stem if "/" in ntarget else ntarget
                npath = note_index.get(stem.lower())
                if npath and npath.exists():
                    kept_notes.append(to_wikilink(npath.stem))
                    if npath.stem.lower() not in notes_seen:
                        notes_out.mkdir(parents=True, exist_ok=True)
                        dest_n = notes_out / (f"note-{npath.name}" if flat else npath.name)
                        shutil.copy2(npath, dest_n)
                        exported_notes.append(str(dest_n))
                        notes_seen.add(npath.stem.lower())

        clean = _clean_card_for_export(
            src,
            dest_path=skills_out / src.path.name,
            title_set_lower=title_set_lower,
            kept_notes=kept_notes,
        )
        clean.save()
        exported_cards.append(clean)
        exported_files.append(str(clean.path))

        if include_policies:
            for pol_name in (src.learn_policy, src.review_policy):
                if pol_name == "none" or pol_name in policies_seen:
                    continue
                pol_src, _ = find_policy_path(graph.config, "pedagogy", pol_name)
                if pol_src is not None and pol_src.exists():
                    if flat:
                        pol_dst = out_dir / f"policy-{pol_src.name}"
                    else:
                        pol_dst = out_dir / "policies" / "pedagogy" / pol_src.name
                        pol_dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(pol_src, pol_dst)
                    exported_policies.append(str(pol_dst))
                    policies_seen.add(pol_name)

    resolved_name = pack_name or under or domain or (titles[-1] if len(titles) == 1 else out_dir.name)
    manifest = {
        "schema_version": 1,
        "name": resolved_name,
        "exported_at": dt.date.today().isoformat(),
        "skill_count": len(titles),
        "skills": titles,
        "policies": sorted(policies_seen),
        "includes_notes": bool(exported_notes),
    }
    manifest_path = out_dir / "pack.yaml"
    manifest_path.write_text(dump_yaml_mapping(manifest) + "\n", encoding="utf-8")

    # Build Mermaid snippet scoped to exported skills only
    sub_graph = SkillGraph(
        config=graph.config,
        skills={c.title: c for c in exported_cards},
        prereqs={c.title: [extract_wikilink_target(d) for d in c.depends_on if extract_wikilink_target(d).lower() in title_set_lower] for c in exported_cards},
        parents={c.title: [extract_wikilink_target(p) for p in c.part_of if extract_wikilink_target(p).lower() in title_set_lower] for c in exported_cards},
        related_skills={c.title: [extract_wikilink_target(r) for r in c.related if extract_wikilink_target(r).lower() in title_set_lower] for c in exported_cards},
    )
    mermaid = render_mermaid_dag(sub_graph)
    readme_name = "00-README.md" if flat else "README.md"
    readme_path = out_dir / readme_name
    readme_path.write_text(
        _render_pack_readme(resolved_name, exported_cards, mermaid_snippet=mermaid, is_gist=flat),
        encoding="utf-8",
    )

    result = {
        "pack_dir": str(out_dir),
        "name": resolved_name,
        "readme": str(readme_path),
        "skills": titles,
        "files": exported_files,
        "policies": exported_policies,
        "notes": exported_notes,
    }
    return result, exported_cards, mermaid


def export_pack(
    graph: SkillGraph,
    out_dir: Path,
    *,
    seeds: list[str] | None = None,
    domain: str | None = None,
    under: str | None = None,
    pack_name: str | None = None,
    include_policies: bool = True,
    include_notes: bool = False,
    include_prereqs: bool = True,
    flat: bool = False,
) -> dict[str, Any]:
    """Export a clean, progress-free procedural Learning Pack for sharing."""
    result, _, _ = _export_pack_internal(
        graph,
        out_dir,
        seeds=seeds,
        domain=domain,
        under=under,
        pack_name=pack_name,
        include_policies=include_policies,
        include_notes=include_notes,
        include_prereqs=include_prereqs,
        flat=flat,
    )
    return result


def render_single_file_share(
    graph: SkillGraph,
    *,
    seeds: list[str] | None = None,
    under: str | None = None,
    domain: str | None = None,
    include_prereqs: bool = True,
) -> tuple[str, list[str]]:
    """Render one or more clean Skill Cards into a single self-contained Markdown file."""
    titles = _select_export_titles(
        graph,
        seeds=seeds,
        domain=domain,
        under=under,
        include_prereqs=include_prereqs,
    )
    title_set_lower = {t.lower() for t in titles}
    rendered_cards: list[str] = []
    for title in titles:
        src = graph.skills[title]
        clean = _clean_card_for_export(
            src,
            dest_path=Path(f"{src.title}.md"),
            title_set_lower=title_set_lower,
            kept_notes=[],
        )
        rendered_cards.append(render_markdown(clean.to_frontmatter(), clean.body).strip())
    return BUNDLE_DELIM.join(rendered_cards) + "\n", titles


def _render_policy_readme(policy_name: str, policy_body: str, *, import_url: str | None = None) -> str:
    url_ref = import_url or "<this-policy-url>"
    lines = [
        f"# Lyceum Learning Policy: `{policy_name}`",
        "",
        f"> A shareable tutoring policy for [Lyceum](https://github.com/trentshaines/lyceum). Drop it into any Lyceum vault without forking the repo.",
        "",
        "## Use This Policy",
        "",
        "Paste this link into your AI agent and say: **\"Import this Lyceum learning policy.\"**",
        "",
        "```bash",
        "# 1. Install Lyceum if not already installed",
        "command -v lyceum >/dev/null || uv tool install git+https://github.com/trentshaines/lyceum.git || pip install git+https://github.com/trentshaines/lyceum.git",
        "",
        "# 2. Import this policy into Learning/policies/pedagogy/",
        f"lyceum import {url_ref}",
        "",
        "# 3. Apply it to any skill (or set default_learn_policy in Learning/Config.md)",
        f'lyceum update "<Skill>" --learn-policy {policy_name}',
        "```",
        "",
        "---",
        "",
        policy_body.strip(),
        "",
    ]
    return "\n".join(lines)


def share_pack(
    graph: SkillGraph,
    *,
    seeds: list[str] | None = None,
    under: str | None = None,
    domain: str | None = None,
    policy: str | None = None,
    pack_name: str | None = None,
    include_prereqs: bool = True,
    include_notes: bool = False,
    out_file: Path | None = None,
    gist: bool = False,
    public: bool = False,
) -> dict[str, Any]:
    """Share skill(s), a branch, or a standalone pedagogy policy as a file or GitHub Gist."""
    if policy:
        pol_clean = policy.removesuffix(".md").strip()
        pol_path, _ = find_policy_path(graph.config, "pedagogy", pol_clean)
        if pol_path is None or not pol_path.exists():
            raise FileNotFoundError(f"Pedagogy policy not found: {pol_clean}")
        raw_pol = pol_path.read_text(encoding="utf-8")
        _, pol_body = split_frontmatter(raw_pol)
        if gist:
            if not shutil.which("gh"):
                raise RuntimeError(
                    "GitHub CLI (`gh`) not found. Install `gh` (`brew install gh && gh auth login`), "
                    "or omit `--gist` to export a single shareable Markdown file."
                )
            with tempfile.TemporaryDirectory(prefix="lyceum-policy-gist-") as tmp:
                tmp_dir = Path(tmp)
                readme_file = tmp_dir / "00-README.md"
                pol_dst = tmp_dir / f"policy-{pol_clean}.md"
                readme_file.write_text(_render_policy_readme(pol_clean, pol_body), encoding="utf-8")
                shutil.copy2(pol_path, pol_dst)
                cmd = ["gh", "gist", "create"]
                if public:
                    cmd.append("--public")
                cmd.extend(["-d", f"Lyceum Learning Policy: {pol_clean}", str(readme_file), str(pol_dst)])
                proc = subprocess.run(cmd, capture_output=True, text=True)
                if proc.returncode != 0:
                    raise RuntimeError(f"`gh gist create` failed: {(proc.stderr or proc.stdout).strip()}")
                url = proc.stdout.strip().splitlines()[-1].strip()
                readme_file.write_text(
                    _render_policy_readme(pol_clean, pol_body, import_url=url),
                    encoding="utf-8",
                )
                subprocess.run(["gh", "gist", "edit", url, "-a", str(readme_file)], capture_output=True, text=True)
                return {
                    "mode": "gist",
                    "kind": "policy",
                    "name": pol_clean,
                    "url": url,
                    "public": public,
                    "skills": [],
                    "policies": [pol_clean],
                    "import_command": f"lyceum import {url}",
                }
        written_path: str | None = None
        if out_file is not None:
            out_path = out_file.expanduser().resolve()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(raw_pol, encoding="utf-8")
            written_path = str(out_path)
        return {
            "mode": "file" if written_path else "stdout",
            "kind": "policy",
            "name": pol_clean,
            "path": written_path,
            "skills": [],
            "policies": [pol_clean],
            "content": raw_pol if written_path is None else None,
        }

    if gist:
        if not shutil.which("gh"):
            raise RuntimeError(
                "GitHub CLI (`gh`) not found. Install `gh` (`brew install gh && gh auth login`), "
                "or omit `--gist` to export a single shareable Markdown file."
            )
        with tempfile.TemporaryDirectory(prefix="lyceum-gist-") as tmp:
            tmp_dir = Path(tmp)
            exp, exp_cards, exp_mermaid = _export_pack_internal(
                graph,
                tmp_dir,
                seeds=seeds,
                under=under,
                domain=domain,
                pack_name=pack_name,
                include_policies=True,
                include_notes=include_notes,
                include_prereqs=include_prereqs,
                flat=True,
            )
            # Collect files in display order: 00-README.md first, then Skill Cards, policies, pack.yaml
            ordered = sorted(p for p in tmp_dir.iterdir() if p.is_file())
            cmd = ["gh", "gist", "create"]
            if public:
                cmd.append("--public")
            desc = f"Lyceum Learning Pack: {exp['name']} ({len(exp['skills'])} skill(s))"
            cmd.extend(["-d", desc, *[str(p) for p in ordered]])
            proc = subprocess.run(cmd, capture_output=True, text=True)
            if proc.returncode != 0:
                raise RuntimeError(f"`gh gist create` failed: {(proc.stderr or proc.stdout).strip()}")
            url = proc.stdout.strip().splitlines()[-1].strip()
            # Stamp the exact live Gist URL into 00-README.md so copy-paste commands work out of the box
            readme_file = Path(exp["readme"])
            readme_file.write_text(
                _render_pack_readme(
                    exp["name"],
                    exp_cards,
                    mermaid_snippet=exp_mermaid,
                    import_url=url,
                    is_gist=True,
                ),
                encoding="utf-8",
            )
            subprocess.run(
                ["gh", "gist", "edit", url, "-a", str(readme_file)],
                capture_output=True,
                text=True,
            )
            return {
                "mode": "gist",
                "name": exp["name"],
                "url": url,
                "public": public,
                "skills": exp["skills"],
                "notes": exp["notes"],
                "import_command": f"lyceum import {url}",
                "imessage_blurb": (
                    f"Sharing my Lyceum curriculum for {exp['name']}: {url}\n"
                    f"Paste this link into your AI agent and say \"Set up Lyceum and teach me this.\""
                ),
            }

    content, titles = render_single_file_share(
        graph,
        seeds=seeds,
        under=under,
        domain=domain,
        include_prereqs=include_prereqs,
    )
    resolved_name = pack_name or under or domain or (titles[-1] if titles else "Lyceum Pack")
    written_path: str | None = None
    if out_file is not None:
        out_path = out_file.expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(content, encoding="utf-8")
        written_path = str(out_path)
    return {
        "mode": "file" if written_path else "stdout",
        "name": resolved_name,
        "path": written_path,
        "skills": titles,
        "content": content if written_path is None else None,
    }


def _merge_pitfalls(local_body: str, incoming_body: str) -> str:
    inc_pf = _extract_section(incoming_body, "Common Pitfalls")
    if not inc_pf or _is_placeholder(inc_pf):
        return local_body
    inc_bullets = [ln.strip() for ln in inc_pf.splitlines() if ln.strip().startswith("- ")]
    if not inc_bullets:
        return local_body

    loc_pf = _extract_section(local_body, "Common Pitfalls")
    if _is_placeholder(loc_pf):
        loc_bullets: list[str] = []
    else:
        loc_bullets = [ln.strip() for ln in loc_pf.splitlines() if ln.strip()]

    seen = {b.lower() for b in loc_bullets}
    merged = list(loc_bullets)
    for b in inc_bullets:
        if b.lower() not in seen:
            merged.append(b)
            seen.add(b.lower())
    return _replace_or_insert_section(local_body, "Common Pitfalls", "\n".join(merged), after_heading="Goal")


def _merge_curriculum_card(local: SkillCard, incoming: SkillCard) -> None:
    """Two-Plane merge: update Curriculum Plane while strictly protecting Personal Plane."""
    local.domain = incoming.domain
    local.target_level = max(local.target_level, incoming.target_level)
    local.learn_policy = incoming.learn_policy
    local.review_policy = incoming.review_policy
    local.grounding = incoming.grounding
    local.part_of = _dedup_links(local.part_of + incoming.part_of, exclude_lower={local.title.lower()})
    local.depends_on = _dedup_links(local.depends_on + incoming.depends_on, exclude_lower={local.title.lower()})
    local.related = _dedup_links(local.related + incoming.related, exclude_lower={local.title.lower()})
    local.sources = list(dict.fromkeys(local.sources + incoming.sources))

    existing_sub = {s.name.lower() for s in local.subskills}
    for sub in incoming.subskills:
        if sub.name.lower() not in existing_sub:
            local.subskills.append(Subskill(name=sub.name, level=0))
            existing_sub.add(sub.name.lower())

    # Merge shareable body sections (Goal if placeholder, Study Guide, Common Pitfalls)
    inc_goal = _extract_section(incoming.body, "Goal")
    loc_goal = _extract_section(local.body, "Goal")
    if inc_goal and not _is_placeholder(inc_goal) and _is_placeholder(loc_goal):
        local.body = _replace_or_insert_section(local.body, "Goal", inc_goal)

    inc_guide = _extract_section(incoming.body, "Study Guide")
    if inc_guide and not _is_placeholder(inc_guide):
        local.body = _replace_or_insert_section(local.body, "Study Guide", inc_guide, after_heading="Goal")

    local.body = _merge_pitfalls(local.body, incoming.body)
    local.recompute_mastery()
    local.save()


def _parse_remote_git_source(source: str) -> dict[str, str] | None:
    """Detect GitHub repo, GitHub subfolder, or GitHub Gist URLs."""
    s = source.strip()
    if not s.startswith(("http://", "https://", "git@", "file://")):
        return None
    if s.startswith("git@") or s.endswith(".git"):
        return {"kind": "git", "clone_url": s, "subdir": "", "branch": "", "display_url": s}

    parsed = urlparse(s)
    host = parsed.netloc.lower()
    parts = [p for p in parsed.path.strip("/").split("/") if p]

    # GitHub Gist: https://gist.github.com/<user>/<id> or https://gist.github.com/<id>
    if host == "gist.github.com" and parts:
        gist_id = parts[-1].removesuffix(".git")
        if re.fullmatch(r"[0-9a-fA-F]{8,}", gist_id):
            return {
                "kind": "gist",
                "clone_url": f"https://gist.github.com/{gist_id}.git",
                "subdir": "",
                "branch": "",
                "display_url": s,
            }

    # GitHub Repo (or subfolder): https://github.com/<owner>/<repo>[/tree/<branch>/<subdir...>]
    if host in {"github.com", "www.github.com"} and len(parts) >= 2:
        owner, repo = parts[0], parts[1].removesuffix(".git")
        branch = ""
        subdir = ""
        if len(parts) >= 4 and parts[2] == "tree":
            branch = parts[3]
            subdir = "/".join(parts[4:])
        return {
            "kind": "github",
            "clone_url": f"https://github.com/{owner}/{repo}.git",
            "subdir": subdir,
            "branch": branch,
            "display_url": s,
        }

    return None


def _sync_git_cache(clone_url: str, *, branch: str = "") -> tuple[Path, str]:
    """Shallow clone or update a remote pack repo inside ~/.cache/lyceum/packs/<hash>/."""
    if not shutil.which("git"):
        raise RuntimeError("`git` is required to import GitHub/Gist packs.")
    key = hashlib.sha256(f"{clone_url}#{branch}".encode("utf-8")).hexdigest()[:16]
    cache_dir = _pack_cache_root() / key
    cache_dir.parent.mkdir(parents=True, exist_ok=True)

    if (cache_dir / ".git").is_dir():
        fetch = subprocess.run(["git", "-C", str(cache_dir), "fetch", "--depth", "1", "origin"], capture_output=True, text=True)
        if fetch.returncode != 0:
            raise RuntimeError(f"git fetch failed for {clone_url}: {fetch.stderr.strip()}")
        reset_target = f"origin/{branch}" if branch else "FETCH_HEAD"
        subprocess.run(["git", "-C", str(cache_dir), "reset", "--hard", reset_target], capture_output=True, text=True, check=True)
    else:
        cmd = ["git", "clone", "--depth", "1"]
        if branch:
            cmd.extend(["--branch", branch])
        cmd.extend([clone_url, str(cache_dir)])
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"git clone failed for {clone_url}: {proc.stderr.strip()}")

    rev = subprocess.run(["git", "-C", str(cache_dir), "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
    return cache_dir, rev.stdout.strip()


def _parse_single_or_bundled_md(text: str, *, fallback_name: str, config: VaultConfig) -> tuple[list[tuple[str, SkillCard]], list[tuple[str, str]]]:
    """Parse a single Skill Card, policy file, or multi-card bundle produced by `lyceum share`."""
    skills: list[tuple[str, SkillCard]] = []
    policies: list[tuple[str, str]] = []
    chunks = [c.strip() for c in text.split(BUNDLE_DELIM.strip()) if c.strip()]
    for idx, chunk in enumerate(chunks):
        fm, body = split_frontmatter(chunk)
        if fm.get("policy_type") == "pedagogy":
            pol_name = str(fm.get("name") or f"{fallback_name}-{idx}").strip()
            policies.append((f"{pol_name}.md", chunk + "\n"))
            continue
        title = str(fm.get("title") or "").strip()
        if not title:
            m = re.search(r"^#\s+(?:Skill:\s*)?(.+)$", body, flags=re.MULTILINE)
            title = m.group(1).strip() if m else (fallback_name if idx == 0 else f"{fallback_name}-{idx}")
        safe = re.sub(r'[<>:"/\\|?*]', "_", title).strip()
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as tf:
            tf.write(chunk + "\n")
            tmp_path = Path(tf.name)
        try:
            card = SkillCard.from_file(tmp_path, config=config)
            if card:
                card.title = title
                skills.append((f"{safe}.md", card))
        finally:
            tmp_path.unlink(missing_ok=True)
    return skills, policies


def _load_pack_items(pack_dir: Path, config: VaultConfig) -> tuple[dict[str, Any], list[tuple[str, SkillCard]], list[tuple[str, Path]], list[tuple[str, Path]]]:
    """Read both nested Repo packs and flat Gist packs uniformly via YAML frontmatter."""
    manifest_path = pack_dir / "pack.yaml"
    meta = parse_yaml_mapping(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}

    skill_entries: list[tuple[str, SkillCard]] = []
    policy_entries: list[tuple[str, Path]] = []
    note_entries: list[tuple[str, Path]] = []

    # 1. Nested layout (Skills/, policies/pedagogy/, Notes/)
    skills_dir = pack_dir / "Skills"
    pol_dir = pack_dir / "policies" / "pedagogy"
    notes_dir = pack_dir / "Notes"

    if pol_dir.is_dir():
        for p in sorted(pol_dir.glob("*.md")):
            policy_entries.append((p.name, p))
    if notes_dir.is_dir():
        for n in sorted(notes_dir.glob("*.md")):
            note_entries.append((n.name, n))

    scan_dirs = [skills_dir] if skills_dir.is_dir() else [pack_dir]
    for sdir in scan_dirs:
        for md in sorted(sdir.glob("*.md")):
            if md.name.lower() in IGNORED_PACK_MD:
                continue
            raw_text = md.read_text(encoding="utf-8")
            fm, _ = split_frontmatter(raw_text)
            if fm.get("policy_type") == "pedagogy":
                pol_name = f"{fm.get('name') or md.stem.removeprefix('policy-')}.md"
                policy_entries.append((pol_name, md))
                continue
            if md.name.startswith("note-") and fm.get("type") != "skill":
                note_entries.append((md.name.removeprefix("note-"), md))
                continue
            if fm.get("type") not in (None, "skill"):
                continue
            card = SkillCard.from_file(md, config=config)
            if card:
                skill_entries.append((md.name, card))

    return meta, skill_entries, policy_entries, note_entries


def packs_manifest_path(config: VaultConfig) -> Path:
    return config.vault_root / config.learning_dir / "Packs.md"


def load_subscribed_packs(config: VaultConfig) -> list[dict[str, Any]]:
    path = packs_manifest_path(config)
    if not path.exists():
        return []
    fm, _ = split_frontmatter(path.read_text(encoding="utf-8"))
    raw = fm.get("packs")
    return [dict(item) for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []


def save_subscribed_packs(config: VaultConfig, packs: list[dict[str, Any]]) -> Path:
    path = packs_manifest_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    fm = {"type": "packs", "packs": packs}
    lines = [
        "# Subscribed Learning Packs",
        "",
        "> Tracks remote Git/Gist packs imported into this vault. Run `lyceum sync-packs` to pull upstream curriculum updates without touching personal mastery.",
        "",
        "| Pack | Source | Commit | Synced | Skills |",
        "| :--- | :--- | :--- | :--- | :---: |",
    ]
    for p in packs:
        short_sha = str(p.get("commit") or "-")[:8]
        cnt = p.get("skill_count", 0)
        lines.append(
            f"| {p.get('name', '')} | {p.get('source', '')} | `{short_sha}` | {p.get('synced_at', '')} | {cnt} |"
        )
    body = "\n" + "\n".join(lines) + "\n"
    path.write_text(render_markdown(fm, body), encoding="utf-8")
    return path


def _upsert_pack_subscription(
    config: VaultConfig,
    *,
    name: str,
    source: str,
    subdir: str,
    branch: str,
    commit: str,
    skills: list[str],
) -> None:
    packs = load_subscribed_packs(config)
    today = dt.date.today().isoformat()
    entry = {
        "name": name,
        "source": source,
        "subdir": subdir,
        "branch": branch,
        "commit": commit,
        "synced_at": today,
        "skill_count": len(skills),
    }
    updated = False
    for i, existing in enumerate(packs):
        if existing.get("source") == source and existing.get("subdir", "") == subdir:
            packs[i] = entry
            updated = True
            break
    if not updated:
        packs.append(entry)
    save_subscribed_packs(config, packs)


def import_pack(
    config: VaultConfig,
    source: str | Path,
    *,
    overwrite: bool = False,
    merge: bool = True,
    track: bool = True,
) -> dict[str, Any]:
    """Import a shared Learning Pack from a local dir, single .md file, raw URL, GitHub Gist, or GitHub repo.

    - `merge=True` (default): merges curriculum updates non-destructively into existing Skill Cards
      while strictly protecting personal mastery, review dates, linked notes, and private logs.
    - `merge=False, overwrite=False`: skips skills that already exist.
    - `overwrite=True`: replaces existing Skill Cards outright.
    """
    src_str = str(source).strip()
    config.skills_path.mkdir(parents=True, exist_ok=True)

    remote_git = _parse_remote_git_source(src_str)
    commit_sha = ""
    subdir = ""
    branch = ""
    pack_name = ""
    skill_entries: list[tuple[str, SkillCard]] = []
    policy_files: list[tuple[str, Path]] = []
    policy_texts: list[tuple[str, str]] = []
    note_entries: list[tuple[str, Path]] = []

    if remote_git is not None:
        cache_dir, commit_sha = _sync_git_cache(remote_git["clone_url"], branch=remote_git["branch"])
        subdir = remote_git["subdir"]
        branch = remote_git["branch"]
        target_dir = (cache_dir / subdir) if subdir else cache_dir
        if not target_dir.is_dir():
            raise FileNotFoundError(f"Pack subfolder not found in repo: {subdir}")
        meta, skill_entries, policy_files, note_entries = _load_pack_items(target_dir, config)
        pack_name = str(meta.get("name") or target_dir.name)
    elif src_str.startswith(("http://", "https://")):
        req = urllib.request.Request(src_str, headers={"User-Agent": "LyceumCLI/0.1"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw_text = resp.read().decode("utf-8")
        fallback = Path(urlparse(src_str).path).stem or "Imported Skill"
        skill_entries, policy_texts = _parse_single_or_bundled_md(raw_text, fallback_name=fallback, config=config)
        pack_name = skill_entries[0][1].title if len(skill_entries) == 1 else fallback
    else:
        local_path = Path(src_str).expanduser().resolve()
        if not local_path.exists():
            raise FileNotFoundError(f"Pack source not found: {local_path}")
        if local_path.is_file():
            raw_text = local_path.read_text(encoding="utf-8")
            skill_entries, policy_texts = _parse_single_or_bundled_md(raw_text, fallback_name=local_path.stem, config=config)
            pack_name = skill_entries[0][1].title if len(skill_entries) == 1 else local_path.stem
        else:
            meta, skill_entries, policy_files, note_entries = _load_pack_items(local_path, config)
            pack_name = str(meta.get("name") or local_path.name)

    existing_graph = SkillGraph.load(config)
    existing_titles = list(existing_graph.skills.keys())

    imported: list[str] = []
    merged: list[str] = []
    skipped: list[str] = []
    imported_policies: list[str] = []
    imported_notes: list[str] = []
    similar_existing: list[dict[str, Any]] = []

    # Import bundled or standalone pedagogy policies (skip identical copies of bundled built-ins)
    pol_dst_dir = config.policies_path / "pedagogy"
    builtin_ped_dir = asset_dir("policies") / "pedagogy"
    if policy_files or policy_texts:
        pol_dst_dir.mkdir(parents=True, exist_ok=True)
    for fname, ppath in policy_files:
        builtin_match = builtin_ped_dir / fname
        if builtin_match.exists() and ppath.read_bytes() == builtin_match.read_bytes():
            continue
        dest_pol = pol_dst_dir / fname
        if overwrite or not dest_pol.exists():
            shutil.copy2(ppath, dest_pol)
            imported_policies.append(str(dest_pol))
    for fname, content in policy_texts:
        builtin_match = builtin_ped_dir / fname
        if builtin_match.exists() and content == builtin_match.read_text(encoding="utf-8"):
            continue
        dest_pol = pol_dst_dir / fname
        if overwrite or not dest_pol.exists():
            dest_pol.write_text(content, encoding="utf-8")
            imported_policies.append(str(dest_pol))

    # Import optional shared reference notes without clobbering existing local notes
    if note_entries:
        config.notes_path.mkdir(parents=True, exist_ok=True)
        for nname, npath in note_entries:
            dest_note = config.notes_path / nname
            if not dest_note.exists():
                shutil.copy2(npath, dest_note)
                imported_notes.append(str(dest_note))

    imported_skill_titles: list[str] = []
    for fname, inc_card in skill_entries:
        imported_skill_titles.append(inc_card.title)
        # Match existing skill case-insensitively first (KG composability!)
        matched_local = existing_graph.resolve(inc_card.title)
        dest = matched_local.path if matched_local else (config.skills_path / fname)

        if dest.exists():
            if overwrite:
                inc_card.path = dest
                inc_card.save()
                imported.append(str(dest))
            elif merge:
                local_card = SkillCard.from_file(dest, config=config)
                if local_card:
                    _merge_curriculum_card(local_card, inc_card)
                    merged.append(str(dest))
                else:
                    skipped.append(str(dest))
            else:
                skipped.append(str(dest))
            continue

        # Flag near-duplicate existing titles for agent-assisted concept merging
        for ex in existing_titles:
            ratio = difflib.SequenceMatcher(None, inc_card.title.lower(), ex.lower()).ratio()
            if 0.72 <= ratio < 1.0:
                similar_existing.append(
                    {"incoming": inc_card.title, "existing": ex, "similarity": round(ratio, 2)}
                )

        inc_card.path = dest
        inc_card.created = inc_card.created or dt.date.today()
        inc_card.save()
        imported.append(str(dest))

    if remote_git is not None and track and commit_sha:
        _upsert_pack_subscription(
            config,
            name=pack_name,
            source=remote_git["display_url"],
            subdir=subdir,
            branch=branch,
            commit=commit_sha,
            skills=imported_skill_titles,
        )

    graph = SkillGraph.load(config)
    update_study_map_and_roadmaps(graph)

    return {
        "pack": pack_name,
        "source": src_str,
        "commit": commit_sha or None,
        "imported": imported,
        "merged": merged,
        "skipped": skipped,
        "policies": imported_policies,
        "notes": imported_notes,
        "similar_existing": similar_existing,
    }


def sync_packs(
    config: VaultConfig,
    *,
    pack_filter: str | None = None,
) -> dict[str, Any]:
    """Pull latest upstream commits for subscribed remote packs and apply safe Two-Plane merge."""
    from .vault_ops import append_changelog

    packs = load_subscribed_packs(config)
    if not packs:
        return {"synced": [], "up_to_date": [], "errors": []}

    synced: list[dict[str, Any]] = []
    up_to_date: list[str] = []
    errors: list[dict[str, str]] = []

    for entry in packs:
        name = str(entry.get("name") or "")
        src = str(entry.get("source") or "")
        prev_sha = str(entry.get("commit") or "")
        if pack_filter and pack_filter.lower() not in name.lower() and pack_filter.lower() not in src.lower():
            continue
        remote_git = _parse_remote_git_source(src)
        if not remote_git:
            continue
        try:
            _, latest_sha = _sync_git_cache(remote_git["clone_url"], branch=str(entry.get("branch") or remote_git["branch"]))
            if prev_sha and latest_sha == prev_sha:
                up_to_date.append(name)
                continue
            res = import_pack(config, src, merge=True, overwrite=False, track=True)
            synced.append(
                {
                    "pack": name,
                    "source": src,
                    "prev_commit": prev_sha[:8] if prev_sha else None,
                    "new_commit": latest_sha[:8],
                    "imported": len(res["imported"]),
                    "merged": len(res["merged"]),
                }
            )
            append_changelog(
                config,
                "sync-pack",
                f"Synced `{name}` (`{prev_sha[:8] if prev_sha else 'new'}` -> `{latest_sha[:8]}`: +{len(res['imported'])} added, {len(res['merged'])} merged)",
            )
        except Exception as exc:
            errors.append({"pack": name, "source": src, "error": str(exc)})

    return {"synced": synced, "up_to_date": up_to_date, "errors": errors}
