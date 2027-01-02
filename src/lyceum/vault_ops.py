"""High-level vault operations: init, create, promote, merge, export/import packs."""
from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .assets import asset_dir
from .dag import SkillGraph
from .frontmatter import dump_yaml_mapping, parse_yaml_mapping
from .models import (
    SkillCard,
    Subskill,
    VaultConfig,
    extract_wikilink_target,
    parse_iso_date,
    to_wikilink,
)
from .packs import export_pack, import_pack, share_pack, sync_packs  # noqa: F401
from .policies import builtin_policy_names
from .prefs import read_preferences
from .render import update_study_map_and_roadmaps


def _detect_notes_dir(vault_root: Path) -> str:
    for candidate in ("Zettelkasten/Notes", "Notes", "notes"):
        if (vault_root / candidate).is_dir():
            return candidate
    return "Notes"


def _copy_tree_no_overwrite(src: Path, dst: Path) -> list[Path]:
    created: list[Path] = []
    dst.mkdir(parents=True, exist_ok=True)
    for item in sorted(src.rglob("*")):
        rel = item.relative_to(src)
        target = dst / rel
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)
            created.append(target)
    return created


def global_config_path() -> Path:
    override = os.environ.get("LYCEUM_CONFIG")
    if override:
        return Path(override).expanduser().resolve()
    return Path.home() / ".config" / "lyceum" / "config.json"


def load_global_config() -> dict[str, Any]:
    path = global_config_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_global_config(updates: dict[str, Any]) -> Path:
    path = global_config_path()
    data = load_global_config()
    data.update({k: v for k, v in updates.items() if v is not None})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path


def _install_agent_skills(
    vault_root: Path,
    targets: list[str],
    *,
    home_dir: Path | None = None,
) -> list[Path]:
    skills_root = asset_dir("skills")
    skill_dirs = sorted(p for p in skills_root.iterdir() if p.is_dir() and (p / "SKILL.md").exists())
    installed: list[Path] = []
    home = (home_dir or Path.home()).expanduser().resolve()
    vault_targets = {
        "claude": vault_root / ".claude" / "skills",
        "antigravity": vault_root / ".agent" / "skills",
    }
    global_targets = {
        "global-claude": home / ".claude" / "skills",
        "global-antigravity": home / ".gemini" / "config" / "skills",
    }
    all_targets = {**vault_targets, **global_targets}

    resolved_targets: list[str] = []
    for t in targets:
        if t == "all":
            resolved_targets.extend(vault_targets.keys())
        elif t == "global":
            resolved_targets.extend(global_targets.keys())
        elif t == "all+global":
            resolved_targets.extend(vault_targets.keys())
            resolved_targets.extend(global_targets.keys())
        elif t in all_targets:
            resolved_targets.append(t)
    for t in dict.fromkeys(resolved_targets):
        base = all_targets[t]
        for sdir in skill_dirs:
            dest = base / sdir.name / "SKILL.md"
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(sdir / "SKILL.md", dest)
            installed.append(dest)
    return installed


def _write_vendored_runner(vault_root: Path, learning_dir: str) -> Path:
    scripts_dir = vault_root / learning_dir / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    runner = scripts_dir / "lyceum_cli.py"
    pkg_parent = Path(__file__).resolve().parents[1]
    runner.write_text(
        "#!/usr/bin/env python3\n"
        '"""Local shim to invoke lyceum without needing it on PATH."""\n'
        "import sys\n\n"
        "try:\n"
        "    from lyceum.cli import main\n"
        "except ImportError:\n"
        f"    sys.path.insert(0, {str(pkg_parent)!r})\n"
        "    from lyceum.cli import main\n\n"
        'if __name__ == "__main__":\n'
        "    raise SystemExit(main())\n",
        encoding="utf-8",
    )
    return runner


def inspect_obsidian_env(vault_root: Path) -> list[dict[str, str]]:
    """Inspect .obsidian settings to emit actionable setup warnings for humans & agents."""
    obs_dir = vault_root / ".obsidian"
    if not obs_dir.is_dir():
        return []

    warnings: list[dict[str, str]] = []
    core_path = obs_dir / "core-plugins.json"
    if core_path.exists():
        try:
            core = json.loads(core_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            core = {}
        if isinstance(core, dict):
            if core.get("sync") is True:
                sync_json = obs_dir / "sync.json"
                all_other_enabled: bool | None = None
                if sync_json.exists():
                    try:
                        sdata = json.loads(sync_json.read_text(encoding="utf-8"))
                        if isinstance(sdata, dict) and "syncUnsupported" in sdata:
                            all_other_enabled = bool(sdata["syncUnsupported"])
                    except json.JSONDecodeError:
                        pass
                if all_other_enabled is False:
                    warnings.append(
                        {
                            "code": "obsidian_sync_jsonl_disabled",
                            "message": (
                                "Obsidian Sync is enabled, but 'Sync all other types' appears OFF — "
                                "Learning/events.jsonl will NOT sync across devices until you enable "
                                "Settings -> Sync -> Selective sync -> Sync all other types."
                            ),
                        }
                    )
                elif all_other_enabled is None:
                    warnings.append(
                        {
                            "code": "obsidian_sync_check_other_types",
                            "message": (
                                "Obsidian Sync is enabled. Confirm Settings -> Sync -> Selective sync -> "
                                "'Sync all other types' is ON so Learning/events.jsonl syncs across devices. "
                                "(Note: dotfolders like .claude/ and .agent/ never sync via Obsidian Sync; "
                                "run `lyceum init --existing <vault>` on other machines to install agent skills.)"
                            ),
                        }
                    )
            if core.get("canvas") is False:
                warnings.append(
                    {
                        "code": "obsidian_canvas_disabled",
                        "message": "Obsidian core plugin 'Canvas' is disabled; enable it to open Learning/Study Map.canvas.",
                    }
                )

    comm_path = obs_dir / "community-plugins.json"
    if comm_path.exists():
        try:
            comm = json.loads(comm_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            comm = []
        if isinstance(comm, list) and "dataview" not in comm:
            warnings.append(
                {
                    "code": "obsidian_dataview_missing",
                    "message": "Dataview community plugin not detected; install it in Obsidian for live tables in Learning/Study Map.md.",
                }
            )
    return warnings


def _install_obsidian_plugin(vault_root: Path) -> list[Path]:
    """Install and register the bundled Lyceum Skill Graph Obsidian plugin (zero Node/npm)."""
    src_dir = asset_dir("templates") / "obsidian-plugin"
    if not src_dir.is_dir() or not (src_dir / "main.js").exists():
        return []
    obs_dir = vault_root / ".obsidian"
    plugin_dir = obs_dir / "plugins" / "lyceum"
    plugin_dir.mkdir(parents=True, exist_ok=True)

    copied: list[Path] = []
    for fname in ("main.js", "manifest.json", "styles.css"):
        src = src_dir / fname
        if src.exists():
            dst = plugin_dir / fname
            shutil.copy2(src, dst)
            copied.append(dst)

    comm_path = obs_dir / "community-plugins.json"
    plugins_list: list[str] = []
    if comm_path.exists():
        try:
            loaded = json.loads(comm_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                plugins_list = [str(x) for x in loaded]
        except json.JSONDecodeError:
            plugins_list = []
    if "lyceum" not in plugins_list:
        plugins_list.append("lyceum")
        comm_path.write_text(json.dumps(plugins_list, indent=2) + "\n", encoding="utf-8")
        copied.append(comm_path)
    return copied


def _detect_obsidian_app() -> bool:
    if Path("/Applications/Obsidian.app").exists() or (Path.home() / "Applications" / "Obsidian.app").exists():
        return True
    if shutil.which("obsidian"):
        return True
    return False


def build_setup_checklist(
    vault_root: Path,
    config: VaultConfig,
    *,
    plugin_files: list[Path],
    env_warnings: list[dict[str, str]],
) -> list[dict[str, Any]]:
    """Structured setup checklist so an outer AI agent can guide zero-friction onboarding."""
    checklist: list[dict[str, Any]] = []

    has_obsidian = _detect_obsidian_app()
    checklist.append(
        {
            "id": "obsidian_app",
            "status": "ok" if has_obsidian else "optional",
            "check": "Obsidian desktop app",
            "fix_hint": (
                "Obsidian is installed. Open this folder as a vault to view the interactive Skill Graph."
                if has_obsidian
                else "Optional: install Obsidian (macOS: `brew install --cask obsidian`, or https://obsidian.md) and open this folder as a vault."
            ),
            "agent_can_fix": not has_obsidian and bool(shutil.which("brew")),
        }
    )

    plugin_ok = (vault_root / ".obsidian" / "plugins" / "lyceum" / "main.js").exists()
    checklist.append(
        {
            "id": "obsidian_plugin",
            "status": "ok" if plugin_ok else "optional",
            "check": "Lyceum Skill Graph Obsidian plugin",
            "fix_hint": (
                "Plugin installed & registered in .obsidian/community-plugins.json. In Obsidian, enable Community Plugins (if prompted) and reload (`Cmd+P -> Reload app without saving`)."
                if plugin_ok
                else "Re-run `lyceum init` without `--no-plugin` to install the bundled Skill Graph plugin."
            ),
            "agent_can_fix": not plugin_ok,
        }
    )

    for w in env_warnings:
        checklist.append(
            {
                "id": w["code"],
                "status": "action_needed" if "sync" in w["code"] else "optional",
                "check": w["code"].replace("_", " "),
                "fix_hint": w["message"],
                "agent_can_fix": False,
            }
        )

    setup_prefs = read_preferences(config, timing="setup")
    profile_needs_fill = setup_prefs["profile"]["needs_personalization"]
    checklist.append(
        {
            "id": "preferences_and_profile",
            "status": "action_needed" if profile_needs_fill else "ok",
            "check": "Preferences & Learner Profile walkthrough",
            "fix_hint": (
                "Walk the user briefly through the setup preferences (background/focus, whether to enable spaced repetition by default + scheduler, and default tutoring policy) using `lyceum prefs --setup --json`, then save their choices atomically via `lyceum prefs --set <key>=<value> --strong \"...\" --building \"...\"`."
                if profile_needs_fill
                else "Learner Profile is personalized. Run `lyceum prefs` anytime to inspect or adjust preferences."
            ),
            "setup_preferences": setup_prefs["preferences"],
            "agent_can_fix": True,
        }
    )

    has_skills = any(config.skills_path.glob("*.md"))
    checklist.append(
        {
            "id": "first_skill",
            "status": "ok" if has_skills else "action_needed",
            "check": "Initial skill or pack",
            "fix_hint": (
                "Skills already present in Learning/Skills/."
                if has_skills
                else "Ask what the user wants to learn first (or import a shared pack with `lyceum import <url>`)."
            ),
            "agent_can_fix": not has_skills,
        }
    )
    return checklist


def init_vault(
    vault_root: Path,
    *,
    mode: str = "existing",
    notes_dir: str | None = None,
    learning_dir: str = "Learning",
    scheduler: str = "ladder",
    with_example: bool = False,
    install_skills: list[str] | None = None,
    install_plugin: bool = True,
    vendor_script: bool = False,
) -> dict[str, Any]:
    """Initialize Lyceum inside an existing or brand-new Obsidian vault."""
    vault_root = vault_root.expanduser().resolve()
    vault_root.mkdir(parents=True, exist_ok=True)

    created: list[Path] = []

    if mode == "new":
        new_vault_tpl = asset_dir("templates") / "new-vault"
        if new_vault_tpl.is_dir():
            for item in sorted(new_vault_tpl.rglob("*")):
                rel = item.relative_to(new_vault_tpl)
                parts = list(rel.parts)
                if parts and parts[0] == "obsidian":
                    parts[0] = ".obsidian"
                target = vault_root.joinpath(*parts)
                if item.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                elif not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(item, target)
                    created.append(target)
        resolved_notes = notes_dir or "Notes"
        (vault_root / resolved_notes).mkdir(parents=True, exist_ok=True)
    else:
        resolved_notes = notes_dir or _detect_notes_dir(vault_root)

    config = VaultConfig(
        vault_root=vault_root,
        learning_dir=learning_dir,
        notes_dir=resolved_notes,
        skills_dir=f"{learning_dir}/Skills",
        roadmaps_dir=f"{learning_dir}/Roadmaps",
        policies_dir=f"{learning_dir}/policies",
        study_map=f"{learning_dir}/Study Map.md",
        study_canvas=f"{learning_dir}/Study Map.canvas",
        revlog=f"{learning_dir}/events.jsonl",
        learner_profile=f"{learning_dir}/Learner Profile.md",
        scheduler=scheduler,
    )

    config.skills_path.mkdir(parents=True, exist_ok=True)
    config.roadmaps_path.mkdir(parents=True, exist_ok=True)
    # Vault policies/ holds custom policies & explicit overrides; built-in policies resolve live from the package.
    (config.policies_path / "pedagogy").mkdir(parents=True, exist_ok=True)
    (config.policies_path / "notes").mkdir(parents=True, exist_ok=True)

    # Write Learning/Config.md if neither Config.md nor legacy config.yaml exists
    if not (vault_root / learning_dir / "Config.md").exists() and not (vault_root / learning_dir / "config.yaml").exists():
        cfg_md = vault_root / learning_dir / "Config.md"
        cfg_md.write_text(config.to_markdown(), encoding="utf-8")
        created.append(cfg_md)

    if not config.study_map_path.exists():
        study_map_tpl = asset_dir("templates") / "Study Map.md"
        study_map_text = study_map_tpl.read_text(encoding="utf-8").replace(
            "{{SKILLS_DIR}}", config.skills_dir
        )
        config.study_map_path.write_text(study_map_text, encoding="utf-8")
        created.append(config.study_map_path)

    if not config.learner_profile_path.exists():
        lp_tpl = asset_dir("templates") / "Learner Profile.md"
        if lp_tpl.exists():
            shutil.copy2(lp_tpl, config.learner_profile_path)
            created.append(config.learner_profile_path)

    tpl_dest_dir = (
        vault_root / "Templates"
        if (vault_root / "Templates").is_dir()
        else (vault_root / learning_dir / "templates")
    )
    tpl_dest_dir.mkdir(parents=True, exist_ok=True)
    skill_tpl_dest = tpl_dest_dir / "Skill Card Template.md"
    if not skill_tpl_dest.exists():
        shutil.copy2(asset_dir("templates") / "Skill Card.md", skill_tpl_dest)
        created.append(skill_tpl_dest)

    if with_example:
        example_pack = asset_dir("templates") / "example-pack"
        if example_pack.is_dir():
            imported = import_pack(config, example_pack, overwrite=False)
            created.extend(Path(p) for p in imported["imported"])

    installed_skills: list[Path] = []
    if install_skills:
        installed_skills = _install_agent_skills(vault_root, install_skills)

    installed_plugin: list[Path] = []
    if install_plugin:
        installed_plugin = _install_obsidian_plugin(vault_root)

    vendored: Path | None = None
    if vendor_script:
        vendored = _write_vendored_runner(vault_root, learning_dir)
        created.append(vendored)

    # Reload config in case an existing config.yaml was preserved
    active_cfg = VaultConfig.load(vault_root, learning_dir=learning_dir)
    graph = SkillGraph.load(active_cfg)
    update_study_map_and_roadmaps(graph)

    env_warnings = inspect_obsidian_env(vault_root)
    setup_checklist = build_setup_checklist(
        vault_root,
        active_cfg,
        plugin_files=installed_plugin,
        env_warnings=env_warnings,
    )

    return {
        "vault_root": str(vault_root),
        "mode": mode,
        "notes_dir": active_cfg.notes_dir,
        "skills_dir": active_cfg.skills_dir,
        "scheduler": active_cfg.scheduler,
        "created_files": [str(p) for p in created],
        "installed_skills": [str(p) for p in installed_skills],
        "installed_plugin": [str(p) for p in installed_plugin],
        "vendored_script": str(vendored) if vendored else None,
        "warnings": env_warnings,
        "setup_checklist": setup_checklist,
    }


def _safe_filename(title: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', "_", title).strip()


def append_changelog(
    config: VaultConfig,
    action: str,
    summary: str,
    *,
    reason: str | None = None,
    today: dt.date | None = None,
) -> Path:
    """Append a concise human-readable structural curation entry to Learning/Changelog.md."""
    changelog_path = config.vault_root / config.learning_dir / "Changelog.md"
    changelog_path.parent.mkdir(parents=True, exist_ok=True)
    if not changelog_path.exists():
        changelog_path.write_text(
            "# Lyceum Curriculum Changelog\n\n"
            "> Audit trail of structural skill graph edits (`new`, `update`, `promote`, `merge`).\n\n",
            encoding="utf-8",
        )
    day = (today or dt.date.today()).isoformat()
    reason_suffix = f" — *{reason.strip()}*" if reason and reason.strip() else ""
    line = f"- **{day}** `[{action}]` {summary}{reason_suffix}\n"
    with changelog_path.open("a", encoding="utf-8") as fh:
        fh.write(line)
    return changelog_path


def _normalize_domain(graph: SkillGraph, domain: str) -> str:
    """Reuse canonical casing if an existing domain matches case-insensitively."""
    clean = domain.strip()
    if not clean:
        return "General"
    norm = clean.lower().replace("-", " ")
    for card in graph.skills.values():
        if card.domain.lower().replace("-", " ") == norm:
            return card.domain
    return clean


def _resolve_target_or_raise(graph: SkillGraph, raw: str, *, allow_missing: bool = False) -> str:
    """Resolve link target to canonical skill title or fail fast with close-match suggestions."""
    target = extract_wikilink_target(raw)
    card = graph.resolve(target)
    if card is not None:
        return to_wikilink(card.title)
    if allow_missing:
        return to_wikilink(target)
    suggestions = difflib.get_close_matches(target, list(graph.skills.keys()), n=3, cutoff=0.55)
    hint = f" Did you mean: {', '.join(suggestions)}?" if suggestions else ""
    raise ValueError(f"Target skill not found: '{target}'.{hint} (Pass --allow-missing to force.)")


def _would_create_cycle(adj: dict[str, list[str]], src: str, dst: str) -> bool:
    """Return True if adding directed edge src -> dst introduces a cycle."""
    if src == dst:
        return True
    seen: set[str] = set()
    stack = [dst]
    while stack:
        cur = stack.pop()
        if cur == src:
            return True
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(adj.get(cur, []))
    return False


def create_skill(
    config: VaultConfig,
    title: str,
    *,
    domain: str = "General",
    part_of: list[str] | None = None,
    depends_on: list[str] | None = None,
    related: list[str] | None = None,
    notes: list[str] | None = None,
    sources: list[str] | None = None,
    subskills: list[str] | None = None,
    priority: str = "normal",
    target_level: int | None = None,
    learn_policy: str | None = None,
    review_policy: str | None = None,
    note_policy: str | None = None,
    grounding: str | None = None,
    deadline: str | dt.date | None = None,
    goal: str = "",
    reason: str | None = None,
) -> SkillCard:
    """Create a new Skill Card inside Learning/Skills/."""
    filename = f"{_safe_filename(title)}.md"
    path = config.skills_path / filename
    if path.exists():
        raise FileExistsError(f"Skill card already exists: {path}")

    existing_graph = SkillGraph.load(config)
    canonical_domain = _normalize_domain(existing_graph, domain)

    def _canon_link(raw: str) -> str:
        t = extract_wikilink_target(raw)
        c = existing_graph.resolve(t)
        return to_wikilink(c.title if c else t)

    src_list = list(sources or [])
    eff_grounding = grounding or (config.default_grounding if src_list else "open")

    body = (
        f"\n# Skill: {title}\n\n"
        f"## Goal\n"
        f"{goal or '*(Shape what you want to be able to derive, explain, or build.)*'}\n\n"
        f"## Common Pitfalls\n"
        f"*(Curated misconceptions & traps worth probing — preserved when sharing.)*\n\n"
        f"## Misconceptions & Checkpoints\n"
        f"<!-- tutor:log:start -->\n"
        f"<!-- tutor:log:end -->\n\n"
        f"## Working Notes\n"
    )

    card = SkillCard(
        path=path,
        title=title,
        created=dt.date.today(),
        domain=canonical_domain,
        mastery=0,
        target_level=target_level or config.default_target_level,
        priority=priority,
        status="queued" if priority != "parked" else "parked",
        learn_policy=learn_policy or config.default_learn_policy,
        review_policy=(
            review_policy
            if review_policy is not None
            else ("anki-recall" if priority.lower() == "maintain" else config.default_review_policy)
        ),
        note_policy=note_policy or config.default_note_policy,
        grounding=eff_grounding,
        deadline=parse_iso_date(deadline),
        part_of=[_canon_link(p) for p in (part_of or [])],
        depends_on=[_canon_link(d) for d in (depends_on or [])],
        related=[_canon_link(r) for r in (related or [])],
        notes=[to_wikilink(n) for n in (notes or [])],
        sources=src_list,
        subskills=[Subskill(name=s.strip()) for s in (subskills or []) if s.strip()],
        tags=["skill", canonical_domain.lower().replace(" ", "-")],
        body=body,
    )
    card.recompute_mastery()
    card.save()
    if reason:
        append_changelog(config, "new", f"Created [[{card.title}]] ({card.domain})", reason=reason)
    return card


def _replace_section_body(body: str, heading: str, new_content: str) -> str:
    pattern = re.compile(
        rf"(^##\s+{re.escape(heading)}\s*\n)(.*?)(?=^##\s+|\Z)",
        re.MULTILINE | re.DOTALL,
    )
    if pattern.search(body):
        return pattern.sub(rf"\1{new_content.strip()}\n\n", body, count=1)
    return body.rstrip() + f"\n\n## {heading}\n{new_content.strip()}\n"


def update_skill(
    graph: SkillGraph,
    skill_title: str,
    *,
    domain: str | None = None,
    priority: str | None = None,
    target_level: int | None = None,
    learn_policy: str | None = None,
    review_policy: str | None = None,
    note_policy: str | None = None,
    grounding: str | None = None,
    deadline: str | None = None,
    goal: str | None = None,
    add_parents: list[str] | None = None,
    remove_parents: list[str] | None = None,
    add_deps: list[str] | None = None,
    remove_deps: list[str] | None = None,
    add_related: list[str] | None = None,
    remove_related: list[str] | None = None,
    add_notes: list[str] | None = None,
    remove_notes: list[str] | None = None,
    add_sources: list[str] | None = None,
    remove_sources: list[str] | None = None,
    add_subskills: list[str] | None = None,
    remove_subskills: list[str] | None = None,
    allow_missing: bool = False,
    reason: str | None = None,
) -> SkillCard:
    """Atomically mutate Skill Card metadata, edges, subskills, or goal with cycle/link guards."""
    card = graph.resolve(skill_title)
    if card is None:
        raise KeyError(f"Skill not found: {skill_title}")

    # Fail-fast validation BEFORE mutating card on disk
    resolved_parents: list[str] = []
    if add_parents:
        sim_parents = {k: list(v) for k, v in graph.parents.items()}
        for raw_p in add_parents:
            link = _resolve_target_or_raise(graph, raw_p, allow_missing=allow_missing)
            target_title = extract_wikilink_target(link)
            if target_title.lower() == card.title.lower():
                raise ValueError(f"Cannot set [[{card.title}]] as part_of itself.")
            if target_title in graph.skills and _would_create_cycle(sim_parents, card.title, target_title):
                raise ValueError(
                    f"Cannot add part_of [[{target_title}]] to [[{card.title}]]: would create a hierarchy cycle."
                )
            sim_parents.setdefault(card.title, []).append(target_title)
            resolved_parents.append(link)

    resolved_deps: list[str] = []
    if add_deps:
        sim_prereqs = {k: list(v) for k, v in graph.prereqs.items()}
        for raw_d in add_deps:
            link = _resolve_target_or_raise(graph, raw_d, allow_missing=allow_missing)
            target_title = extract_wikilink_target(link)
            if target_title.lower() == card.title.lower():
                raise ValueError(f"Cannot set [[{card.title}]] as a prerequisite of itself.")
            if target_title in graph.skills and _would_create_cycle(sim_prereqs, card.title, target_title):
                raise ValueError(
                    f"Cannot add depends_on [[{target_title}]] to [[{card.title}]]: would create a prerequisite cycle."
                )
            sim_prereqs.setdefault(card.title, []).append(target_title)
            resolved_deps.append(link)

    resolved_related: list[str] = []
    if add_related:
        for raw_r in add_related:
            link = _resolve_target_or_raise(graph, raw_r, allow_missing=allow_missing)
            resolved_related.append(link)

    changes: list[str] = []
    if domain is not None:
        old_dom = card.domain
        card.domain = _normalize_domain(graph, domain)
        if card.domain != old_dom:
            changes.append(f"domain '{old_dom}' -> '{card.domain}'")
    if priority is not None:
        card.priority = priority.lower()
        changes.append(f"priority={card.priority}")
        if card.priority == "maintain" and review_policy is None and card.review_policy == "none":
            card.review_policy = "anki-recall"
            changes.append("review_policy=anki-recall")
    if target_level is not None:
        card.target_level = max(1, min(5, int(target_level)))
        changes.append(f"target={card.target_level}")
    if learn_policy is not None:
        card.learn_policy = learn_policy
        changes.append(f"learn_policy={card.learn_policy}")
    if review_policy is not None:
        card.review_policy = review_policy.lower()
        changes.append(f"review_policy={card.review_policy}")
    if note_policy is not None:
        card.note_policy = note_policy.lower()
        changes.append(f"note_policy={card.note_policy}")
    if grounding is not None:
        card.grounding = grounding.lower()
        changes.append(f"grounding={card.grounding}")
    if deadline is not None:
        card.deadline = None if deadline.lower() in {"none", "clear", ""} else parse_iso_date(deadline)
        changes.append(f"deadline={card.deadline.isoformat() if card.deadline else 'none'}")
    if goal is not None:
        card.body = _replace_section_body(card.body, "Goal", goal)
        changes.append("updated goal")

    if resolved_parents:
        card.part_of = _dedup_links(
            card.part_of + resolved_parents,
            exclude_lower={card.title.lower()},
        )
        changes.append(f"+part_of {', '.join(resolved_parents)}")
    if remove_parents:
        rem = {extract_wikilink_target(p).lower() for p in remove_parents}
        card.part_of = [x for x in card.part_of if extract_wikilink_target(x).lower() not in rem]
        changes.append(f"-part_of {', '.join(remove_parents)}")

    if resolved_deps:
        card.depends_on = _dedup_links(
            card.depends_on + resolved_deps,
            exclude_lower={card.title.lower()},
        )
        changes.append(f"+depends_on {', '.join(resolved_deps)}")
    if remove_deps:
        rem = {extract_wikilink_target(d).lower() for d in remove_deps}
        card.depends_on = [x for x in card.depends_on if extract_wikilink_target(x).lower() not in rem]
        changes.append(f"-depends_on {', '.join(remove_deps)}")

    if resolved_related:
        card.related = _dedup_links(
            card.related + resolved_related,
            exclude_lower={card.title.lower()},
        )
        changes.append(f"+related {', '.join(resolved_related)}")
    if remove_related:
        rem = {extract_wikilink_target(r).lower() for r in remove_related}
        card.related = [x for x in card.related if extract_wikilink_target(x).lower() not in rem]
        changes.append(f"-related {', '.join(remove_related)}")

    if add_notes:
        card.notes = _dedup_links(card.notes + [to_wikilink(n) for n in add_notes])
        changes.append(f"+notes ({len(add_notes)})")
    if remove_notes:
        rem = {extract_wikilink_target(n).lower() for n in remove_notes}
        card.notes = [x for x in card.notes if extract_wikilink_target(x).lower() not in rem]
        changes.append(f"-notes ({len(remove_notes)})")

    if add_sources:
        card.sources = list(dict.fromkeys(card.sources + list(add_sources)))
        changes.append(f"+sources ({len(add_sources)})")
    if remove_sources:
        rem = set(remove_sources)
        card.sources = [s for s in card.sources if s not in rem]
        changes.append(f"-sources ({len(remove_sources)})")

    if add_subskills:
        existing = {s.name.lower() for s in card.subskills}
        for name in add_subskills:
            clean = name.strip()
            if clean and clean.lower() not in existing:
                card.subskills.append(Subskill(name=clean))
                existing.add(clean.lower())
        changes.append(f"+subskills ({len(add_subskills)})")
    if remove_subskills:
        rem = {n.strip().lower() for n in remove_subskills}
        card.subskills = [s for s in card.subskills if s.name.lower() not in rem]
        changes.append(f"-subskills ({len(remove_subskills)})")

    card.recompute_mastery()
    if card.mastery >= card.target_level and card.review_policy == "none":
        card.next_review = None
        card.review_interval = None
    card.save()

    if reason:
        desc = ", ".join(changes) if changes else "updated metadata"
        append_changelog(graph.config, "update", f"[[{card.title}]]: {desc}", reason=reason)

    refreshed = SkillGraph.load(graph.config)
    update_study_map_and_roadmaps(refreshed)
    return card


def log_entry(
    graph: SkillGraph,
    skill_title: str,
    message: str,
    *,
    pitfall: bool = False,
    today: dt.date | None = None,
) -> dict[str, Any]:
    """Atomically append a dated misconception/checkpoint or curated Common Pitfall."""
    card = graph.resolve(skill_title)
    if card is None:
        raise KeyError(f"Skill not found: {skill_title}")

    msg = message.strip()
    if not msg:
        raise ValueError("Log entry message cannot be empty.")

    today = today or dt.date.today()

    if pitfall:
        bullet = f"- {msg}"
        pattern = re.compile(r"(^##\s+Common Pitfalls\s*\n)(.*?)(?=^##\s+|\Z)", re.MULTILINE | re.DOTALL)
        m = pattern.search(card.body)
        if m:
            existing_block = m.group(2).strip()
            if existing_block.startswith("*(") and existing_block.endswith(")*"):
                new_block = bullet
            elif existing_block:
                new_block = existing_block + "\n" + bullet
            else:
                new_block = bullet
            card.body = pattern.sub(rf"\1{new_block}\n\n", card.body, count=1)
        else:
            card.body = card.body.rstrip() + f"\n\n## Common Pitfalls\n{bullet}\n"
        section = "Common Pitfalls"
    else:
        entry = f"- **{today.isoformat()}:** {msg}"
        if "<!-- tutor:log:end -->" in card.body:
            card.body = card.body.replace("<!-- tutor:log:end -->", f"{entry}\n<!-- tutor:log:end -->", 1)
        else:
            card.body = (
                card.body.rstrip()
                + f"\n\n## Misconceptions & Checkpoints\n<!-- tutor:log:start -->\n{entry}\n<!-- tutor:log:end -->\n"
            )
        section = "Misconceptions & Checkpoints"

    card.save()
    return {
        "skill": card.title,
        "section": section,
        "entry": msg,
        "date": today.isoformat(),
        "path": str(card.path),
    }


def promote_subskill(
    graph: SkillGraph,
    parent_title: str,
    subskill_name: str,
    *,
    new_title: str | None = None,
    direction: str = "part",
    reason: str | None = None,
) -> dict[str, Any]:
    """Split an inline subskill out into its own standalone Skill Card and rewire DAG edges."""
    parent = graph.resolve(parent_title)
    if parent is None:
        raise KeyError(f"Skill not found: {parent_title}")

    low = subskill_name.strip().lower()
    idx: int | None = None
    for i, s in enumerate(parent.subskills):
        if s.name.lower() == low or low in s.name.lower():
            idx = i
            break
    if idx is None:
        raise KeyError(f"Subskill '{subskill_name}' not found in '{parent.title}'")

    sub = parent.subskills.pop(idx)
    promoted_title = (new_title or sub.name).strip()

    new_depends = [to_wikilink(parent.title)] if direction == "child" else []
    new_part_of = [to_wikilink(parent.title)] if direction == "part" else list(parent.part_of)
    new_card = create_skill(
        graph.config,
        promoted_title,
        domain=parent.domain,
        part_of=new_part_of,
        depends_on=new_depends,
        notes=list(parent.notes),
        sources=list(parent.sources),
        priority=parent.priority,
        target_level=parent.target_level,
        learn_policy=parent.learn_policy,
        review_policy=parent.review_policy,
        note_policy=parent.note_policy,
        grounding=parent.grounding,
        deadline=parent.deadline,
        goal=f"Split from [[{parent.title}]] subskill: {sub.name}",
    )
    new_card.mastery = sub.level
    new_card.declared = sub.declared
    new_card.recompute_mastery()
    new_card.save()

    if direction == "prereq":
        link = to_wikilink(new_card.title)
        if link not in parent.depends_on:
            parent.depends_on.append(link)

    parent.recompute_mastery()
    parent.save()

    append_changelog(
        graph.config,
        "promote",
        f"Split `{sub.name}` from [[{parent.title}]] -> [[{new_card.title}]] (`{direction}`)",
        reason=reason,
    )

    refreshed = SkillGraph.load(graph.config)
    update_study_map_and_roadmaps(refreshed)

    return {
        "parent": parent.title,
        "promoted_skill": new_card.title,
        "direction": direction,
        "path": str(new_card.path),
    }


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


def merge_skills(
    graph: SkillGraph,
    source_title: str,
    target_title: str,
    *,
    reason: str | None = None,
) -> dict[str, Any]:
    """Merge source Skill Card into target Skill Card and rewire all incoming DAG/related links."""
    src = graph.resolve(source_title)
    dst = graph.resolve(target_title)
    if src is None:
        raise KeyError(f"Source skill not found: {source_title}")
    if dst is None:
        raise KeyError(f"Target skill not found: {target_title}")
    if src.title == dst.title:
        raise ValueError("Cannot merge a skill into itself.")

    # Merge subskills (if source had no subskills, fold source itself as a subskill)
    existing_names = {s.name.lower() for s in dst.subskills}
    if src.subskills:
        for s in src.subskills:
            if s.name.lower() not in existing_names:
                dst.subskills.append(s)
                existing_names.add(s.name.lower())
    elif src.title.lower() not in existing_names:
        dst.subskills.append(Subskill(name=src.title, level=src.mastery, declared=src.declared))

    exclude = {dst.title.lower(), src.title.lower()}
    dst.part_of = _dedup_links(dst.part_of + src.part_of, exclude_lower=exclude)
    dst.depends_on = _dedup_links(dst.depends_on + src.depends_on, exclude_lower=exclude)
    dst.related = _dedup_links(dst.related + src.related, exclude_lower=exclude)
    dst.notes = _dedup_links(dst.notes + src.notes)
    dst.sources = list(dict.fromkeys(dst.sources + src.sources))

    # Append note about merged content without losing source prose
    dst.body = (
        dst.body.rstrip()
        + f"\n\n### Merged from {src.title}\n"
        + src.body.strip()
        + "\n"
    )
    dst.recompute_mastery()
    dst.save()

    # Rewire incoming links in all other Skill Cards
    rewired: list[str] = []
    src_low = src.title.lower()
    dst_link = to_wikilink(dst.title)
    for title, card in graph.skills.items():
        if title in {src.title, dst.title}:
            continue
        changed = False
        new_deps: list[str] = []
        for raw in card.depends_on:
            if extract_wikilink_target(raw).lower() == src_low:
                new_deps.append(dst_link)
                changed = True
            else:
                new_deps.append(raw)
        new_pars: list[str] = []
        for raw in card.part_of:
            if extract_wikilink_target(raw).lower() == src_low:
                new_pars.append(dst_link)
                changed = True
            else:
                new_pars.append(raw)
        new_rels: list[str] = []
        for raw in card.related:
            if extract_wikilink_target(raw).lower() == src_low:
                new_rels.append(dst_link)
                changed = True
            else:
                new_rels.append(raw)
        if changed:
            card.part_of = _dedup_links(new_pars, exclude_lower={card.title.lower()})
            card.depends_on = _dedup_links(new_deps, exclude_lower={card.title.lower()})
            card.related = _dedup_links(new_rels, exclude_lower={card.title.lower()})
            card.save()
            rewired.append(card.title)

    src.path.unlink()

    append_changelog(
        graph.config,
        "merge",
        f"Merged `{src.title}` into [[{dst.title}]]" + (f" (rewired {len(rewired)})" if rewired else ""),
        reason=reason,
    )

    refreshed = SkillGraph.load(graph.config)
    update_study_map_and_roadmaps(refreshed)

    return {
        "merged_source": src.title,
        "into_target": dst.title,
        "rewired_skills": rewired,
        "target_path": str(dst.path),
    }


def compute_bundled_assets_hash() -> str:
    """Fast deterministic fingerprint of CLI version + bundled skills + Obsidian plugin assets."""
    h = hashlib.sha256()
    h.update(__version__.encode("utf-8"))
    skills_root = asset_dir("skills")
    if skills_root.is_dir():
        for p in sorted(skills_root.rglob("SKILL.md")):
            h.update(str(p.relative_to(skills_root)).encode("utf-8"))
            h.update(p.read_bytes())
    plugin_root = asset_dir("templates") / "obsidian-plugin"
    if plugin_root.is_dir():
        for fname in ("main.js", "manifest.json", "styles.css"):
            p = plugin_root / fname
            if p.exists():
                h.update(fname.encode("utf-8"))
                h.update(p.read_bytes())
    return h.hexdigest()[:12]


def detect_install_method() -> dict[str, Any]:
    """Detect how `lyceum` was installed so `lyceum upgrade` can pick the right updater."""
    exe = str(Path(sys.executable).resolve())
    pkg_dir = Path(__file__).resolve()
    repo_root = pkg_dir.parents[2] if len(pkg_dir.parents) >= 3 else None

    if repo_root is not None and (repo_root / ".git").exists() and (repo_root / "pyproject.toml").exists():
        return {
            "method": "editable",
            "command": ["git", "-C", str(repo_root), "pull", "--ff-only"],
            "hint": f"git -C {repo_root} pull --ff-only",
        }
    if any(marker in exe for marker in ("/opt/homebrew/", "/usr/local/Cellar/", "/home/linuxbrew/")):
        return {
            "method": "homebrew",
            "command": ["brew", "upgrade", "lyceum"],
            "hint": "brew upgrade lyceum",
        }
    if "/uv/tools/" in exe or "\\uv\\tools\\" in exe:
        return {
            "method": "uv",
            "command": ["uv", "tool", "upgrade", "lyceum"],
            "fallback_command": ["uv", "tool", "install", "--reinstall", "git+https://github.com/trentshaines/lyceum.git"],
            "hint": "uv tool upgrade lyceum",
        }
    return {
        "method": "pip",
        "command": [sys.executable, "-m", "pip", "install", "--upgrade", "lyceum"],
        "fallback_command": [sys.executable, "-m", "pip", "install", "--upgrade", "git+https://github.com/trentshaines/lyceum.git"],
        "hint": "pip install --upgrade lyceum",
    }


def _copy_if_changed(src: Path, dst: Path, *, dry_run: bool = False) -> bool:
    src_bytes = src.read_bytes()
    if dst.exists():
        try:
            if dst.read_bytes() == src_bytes:
                return False
        except OSError:
            pass
    if not dry_run:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    return True


def sync_installed_assets(
    vault_root: Path | None = None,
    *,
    home_dir: Path | None = None,
    include_global: bool = True,
    prune_stale_builtins: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Refresh already-installed agent skills and Obsidian plugin without touching user content."""
    skills_root = asset_dir("skills")
    skill_dirs = sorted(p for p in skills_root.iterdir() if p.is_dir() and (p / "SKILL.md").exists())
    skill_names = {p.name for p in skill_dirs}

    candidate_skill_bases: list[Path] = []
    if vault_root is not None:
        vroot = vault_root.expanduser().resolve()
        candidate_skill_bases.extend([vroot / ".claude" / "skills", vroot / ".agent" / "skills"])
    if include_global:
        home = (home_dir or Path.home()).expanduser().resolve()
        candidate_skill_bases.extend([home / ".claude" / "skills", home / ".gemini" / "config" / "skills"])

    updated_skills: list[str] = []
    for base in candidate_skill_bases:
        # Only refresh directories where Lyceum skills are already installed
        if not any((base / name / "SKILL.md").exists() for name in skill_names):
            continue
        for sdir in skill_dirs:
            dst = base / sdir.name / "SKILL.md"
            if _copy_if_changed(sdir / "SKILL.md", dst, dry_run=dry_run):
                updated_skills.append(str(dst))

    updated_plugin: list[str] = []
    shadowed_builtins: list[str] = []
    pruned_builtins: list[str] = []

    if vault_root is not None:
        vroot = vault_root.expanduser().resolve()
        plugin_dst = vroot / ".obsidian" / "plugins" / "lyceum"
        plugin_src = asset_dir("templates") / "obsidian-plugin"
        if (plugin_dst / "main.js").exists() and plugin_src.is_dir():
            for fname in ("main.js", "manifest.json", "styles.css"):
                sfile = plugin_src / fname
                if sfile.exists() and _copy_if_changed(sfile, plugin_dst / fname, dry_run=dry_run):
                    updated_plugin.append(str(plugin_dst / fname))

        cfg = VaultConfig.load(vroot)
        for kind in ("pedagogy", "notes"):
            builtins = builtin_policy_names(kind)
            pol_dir = cfg.policies_path / kind
            if not pol_dir.is_dir():
                continue
            for p in sorted(pol_dir.glob("*.md")):
                if p.stem in builtins:
                    shadowed_builtins.append(str(p))
                    if prune_stale_builtins:
                        if not dry_run:
                            p.unlink()
                        pruned_builtins.append(str(p))

    assets_hash = compute_bundled_assets_hash()
    return {
        "version": __version__,
        "assets_hash": assets_hash,
        "updated_skills": updated_skills,
        "updated_plugin": updated_plugin,
        "shadowed_builtins": shadowed_builtins,
        "pruned_builtins": pruned_builtins,
        "up_to_date": not (updated_skills or updated_plugin or pruned_builtins),
    }


def auto_sync_if_needed(
    vault_root: Path | None = None,
    *,
    explicit_vault: bool = False,
    home_dir: Path | None = None,
) -> dict[str, Any] | None:
    """Silently sync already-installed skills & Obsidian plugin on the first CLI run after an upgrade."""
    if os.environ.get("LYCEUM_NO_AUTO_SYNC") == "1":
        return None
    current_hash = compute_bundled_assets_hash()
    gcfg = load_global_config()
    default_vault_str = gcfg.get("default_vault")
    default_vault = Path(str(default_vault_str)).expanduser().resolve() if default_vault_str else None
    resolved_vault = vault_root.expanduser().resolve() if vault_root is not None else default_vault

    # Never touch global ~/.claude or ~/.gemini when running against a different explicit --vault (e.g. tests)
    touches_global = (not explicit_vault) or (default_vault is not None and resolved_vault == default_vault)

    if touches_global and gcfg.get("synced_assets_hash") == current_hash:
        return None

    res = sync_installed_assets(
        resolved_vault,
        home_dir=home_dir,
        include_global=touches_global,
        prune_stale_builtins=False,
        dry_run=False,
    )
    if touches_global:
        save_global_config({"synced_assets_hash": current_hash, "synced_version": __version__})
    return res


def upgrade_lyceum(
    vault_root: Path | None = None,
    *,
    sync_only: bool = False,
    check_only: bool = False,
    refresh_policies: bool = False,
    home_dir: Path | None = None,
) -> dict[str, Any]:
    """Upgrade the Lyceum binary (unless --sync-only/--check) and refresh installed vault/global assets."""
    install_info = detect_install_method()
    gcfg = load_global_config()
    resolved_vault = vault_root.expanduser().resolve() if vault_root is not None else (
        Path(str(gcfg["default_vault"])).expanduser().resolve() if gcfg.get("default_vault") else None
    )

    if check_only:
        sync_res = sync_installed_assets(
            resolved_vault,
            home_dir=home_dir,
            include_global=True,
            prune_stale_builtins=refresh_policies,
            dry_run=True,
        )
        return {
            "mode": "check",
            "install": install_info,
            "sync": sync_res,
        }

    pkg_upgrade: dict[str, Any] = {"skipped": True}
    if not sync_only:
        cmd = list(install_info["command"])
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0 and install_info.get("fallback_command"):
            cmd = list(install_info["fallback_command"])
            proc = subprocess.run(cmd, capture_output=True, text=True)
        pkg_upgrade = {
            "skipped": False,
            "method": install_info["method"],
            "command": " ".join(cmd),
            "returncode": proc.returncode,
            "output": (proc.stdout or proc.stderr or "").strip(),
        }
        if proc.returncode != 0:
            raise RuntimeError(
                f"Package upgrade failed (`{' '.join(cmd)}`): {(proc.stderr or proc.stdout).strip()}"
            )

        # Re-run `--sync-only` using the newly upgraded binary on PATH so new bundled assets get copied
        lyceum_bin = shutil.which("lyceum")
        if lyceum_bin:
            sub_cmd = [lyceum_bin, "upgrade", "--sync-only", "--json"]
            if resolved_vault is not None:
                sub_cmd.extend(["--vault", str(resolved_vault)])
            if refresh_policies:
                sub_cmd.append("--refresh-policies")
            sub_proc = subprocess.run(sub_cmd, capture_output=True, text=True)
            if sub_proc.returncode == 0:
                try:
                    sub_data = json.loads(sub_proc.stdout)
                    sub_data["package_upgrade"] = pkg_upgrade
                    return sub_data
                except json.JSONDecodeError:
                    pass

    sync_res = sync_installed_assets(
        resolved_vault,
        home_dir=home_dir,
        include_global=True,
        prune_stale_builtins=refresh_policies,
        dry_run=False,
    )
    save_global_config({"synced_assets_hash": sync_res["assets_hash"], "synced_version": __version__})
    return {
        "mode": "sync_only" if sync_only else "upgrade",
        "install": install_info,
        "package_upgrade": pkg_upgrade,
        "sync": sync_res,
    }
