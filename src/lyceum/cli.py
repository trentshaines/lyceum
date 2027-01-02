"""Command-line interface for Lyceum (`lyceum` / `lyc`)."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .context import build_context
from .dag import SkillGraph
from .models import VaultConfig
from .plugins import RENDERER_GROUP, SCHEDULER_GROUP, discover_plugins
from .policies import create_policy, list_policy_metadata, read_policy
from .prefs import read_preferences, render_preferences_text, set_preferences
from .render import (
    BUILTIN_RENDERERS,
    render_ascii_around,
    render_ascii_dag,
    render_canvas_dict,
    render_mermaid_dag,
    render_skill_ascii,
    render_status_tree_ascii,
    update_study_map_and_roadmaps,
)
from .revlog import compute_stats, read_events, snapshot_at
from .scan import scan_vault_notes
from .schedule import BUILTIN_SCHEDULERS, VALID_EVIDENCE, build_due_queue, record_attempt
from .vault_ops import (
    auto_sync_if_needed,
    compute_bundled_assets_hash,
    create_skill,
    export_pack,
    import_pack,
    init_vault,
    inspect_obsidian_env,
    load_global_config,
    log_entry,
    merge_skills,
    promote_subskill,
    save_global_config,
    share_pack,
    sync_packs,
    update_skill,
    upgrade_lyceum,
)


def _find_vault_root(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env_vault = os.environ.get("LYCEUM_VAULT")
    if env_vault:
        return Path(env_vault).expanduser().resolve()
    cwd = Path.cwd().resolve()
    for candidate in (cwd, *cwd.parents):
        if (candidate / "Learning" / "Config.md").exists() or (candidate / "Learning" / "config.yaml").exists():
            return candidate
    gcfg = load_global_config()
    default_vault = gcfg.get("default_vault")
    if isinstance(default_vault, str) and default_vault.strip():
        cand = Path(default_vault).expanduser().resolve()
        if cand.is_dir():
            return cand
    return cwd


def _emit(data: Any, as_json: bool, text: str) -> None:
    if as_json:
        print(json.dumps(data, indent=2))
    else:
        print(text)


def _cmd_init(args: argparse.Namespace) -> int:
    mode = "new" if args.new else "existing"
    target = Path(args.new or args.existing or ".").expanduser().resolve()
    skills = [args.install_skill] if args.install_skill and args.install_skill != "none" else []
    res = init_vault(
        target,
        mode=mode,
        notes_dir=args.notes_dir,
        scheduler=args.scheduler,
        with_example=args.with_example,
        install_skills=skills,
        install_plugin=not args.no_plugin,
        vendor_script=args.vendor_script,
    )
    if not args.no_default:
        gpath = save_global_config(
            {
                "default_vault": res["vault_root"],
                "synced_assets_hash": compute_bundled_assets_hash(),
                "synced_version": __version__,
                **({"sandbox_dir": str(Path(args.sandbox_dir).expanduser().resolve())} if args.sandbox_dir else {}),
            }
        )
        res["global_config"] = str(gpath)
    lines = [
        f"Initialized Lyceum ({res['mode']} mode) at {res['vault_root']}",
        f"  notes_dir:  {res['notes_dir']}",
        f"  skills_dir: {res['skills_dir']}",
        f"  scheduler:  {res['scheduler']}",
        f"  created:    {len(res['created_files'])} file(s)",
    ]
    if res["installed_skills"]:
        lines.append(f"  skills:     {', '.join(res['installed_skills'])}")
    if res.get("installed_plugin"):
        lines.append(f"  plugin:     .obsidian/plugins/lyceum/ (registered in community-plugins.json)")
    if res.get("warnings"):
        lines.append("\nObsidian Environment Notes:")
        for w in res["warnings"]:
            lines.append(f"  [!] {w['message']}")
    _emit(res, args.json, "\n".join(lines))
    return 0


def _cmd_context(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    graph = SkillGraph.load(cfg)
    ctx = build_context(
        graph,
        args.skill,
        mode=args.mode,
        brief=args.brief,
        max_note_chars=args.max_note_chars,
    )

    sk = ctx["skill"]
    nb = ctx["neighborhood"]
    pol = ctx["policy"]
    lines = [
        f"# Context Packet: {sk['title']} ({sk['domain']})",
        f"Mastery: {sk['mastery']}/{sk['target_level']} | Priority: {sk['priority']} | Status: {sk['status']}",
        f"Policy: {pol['learning_policy']} (mode={args.mode}, learn={sk['learn_policy']}, review={sk['review_policy']}) | Notes: {sk['note_policy']} | Grounding: {sk['grounding']}",
    ]
    if sk["deadline"]:
        lines.append(f"Deadline: {sk['deadline']}")
    if nb.get("part_of"):
        pars = ", ".join(f"{p['title']}" for p in nb["part_of"])
        lines.append(f"Part of: {pars}")
    if nb.get("children"):
        ch = ", ".join(f"{c['title']} ({c['mastery']}/{c['target_level']})" for c in nb["children"])
        lines.append(f"Contains: {ch}")
    if nb["depends_on"]:
        deps = ", ".join(f"{d['title']} ({d['mastery']}/{d['target_level']})" for d in nb["depends_on"])
        lines.append(f"Prerequisites: {deps}")
    if nb["blocking_prereqs"]:
        lines.append(f"Blocked by: {', '.join(nb['blocking_prereqs'])}")
    if nb["unlocks"]:
        unl = ", ".join(f"{u['title']} ({u['mastery']}/{u['target_level']})" for u in nb["unlocks"])
        lines.append(f"Unlocks: {unl}")
    if nb["related"]:
        rel = ", ".join(f"{r['title']} ({r['domain']})" for r in nb["related"])
        lines.append(f"Related: {rel}")
    if sk["sources"]:
        lines.append(f"Sources: {', '.join(sk['sources'])}")
    if ctx["linked_notes"]:
        lines.append(f"Linked Notes: {', '.join(n['title'] for n in ctx['linked_notes'])}")
    lines.append("\n" + render_skill_ascii(graph.skills[sk["title"]]))
    if ctx["body"]:
        lines.append("\n## Skill Card Body\n" + ctx["body"])
    _emit(ctx, args.json, "\n".join(lines))
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    graph = SkillGraph.load(cfg)

    if args.skill:
        card = graph.resolve(args.skill)
        if not card:
            print(f"Skill not found: {args.skill}", file=sys.stderr)
            return 1
        data = card.to_summary_dict()
        data["blocking_prereqs"] = graph.blocking_prereqs(card.title)
        data["unlocks"] = graph.unlocks.get(card.title, [])
        data["related_resolved"] = graph.related_skills.get(card.title, [])
        text = render_skill_ascii(card, focus=args.focus)
        if data["blocking_prereqs"]:
            text += f"\nBlocked by: {', '.join(data['blocking_prereqs'])}"
        _emit(data, args.json, text)
        return 0

    scoped_set: set[str] | None = None
    if args.under:
        rc = graph.resolve(args.under)
        if not rc:
            print(f"Parent skill not found: {args.under}", file=sys.stderr)
            return 1
        scoped_set = graph.descendants(rc.title) | {rc.title}

    cards = [
        graph.skills[t]
        for t in graph.topological_order()
        if (not args.domain or graph.skills[t].domain.lower() == args.domain.lower())
        and (scoped_set is None or t in scoped_set)
    ]
    summary = [c.to_summary_dict() for c in cards]
    if not cards:
        _emit({"skills": []}, args.json, "No skills found yet. Run `lyceum new <title>` to add one.")
        return 0

    tree_text = render_status_tree_ascii(graph, cards)
    _emit({"skills": summary}, args.json, tree_text)
    return 0


def _cmd_due(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    graph = SkillGraph.load(cfg)
    today = dt.date.fromisoformat(args.today) if args.today else dt.date.today()
    q = build_due_queue(graph, today=today, domain=args.domain, under=args.under)

    lines = [f"Study Queue ({q['date']} | scheduler: {q['scheduler']}):"]
    lines.append(f"\nDue for Review ({len(q['reviews_due'])}):")
    for item in q["reviews_due"]:
        lines.append(
            f"  - {item['title']} [{item['domain']}] {item['mastery']}/{item['target_level']} "
            f"(overdue {item['days_overdue']}d, {item['active_policy']}, priority: {item['priority']})"
        )
    lines.append(f"\nReady to Learn ({len(q['ready_to_learn'])}):")
    for item in q["ready_to_learn"]:
        lines.append(
            f"  - {item['title']} [{item['domain']}] {item['mastery']}/{item['target_level']} "
            f"({item['status']}, priority: {item['priority']})"
        )
    if q["blocked"]:
        lines.append(f"\nBlocked by Prerequisites ({len(q['blocked'])}):")
        for item in q["blocked"]:
            lines.append(f"  - {item['title']} <- needs {', '.join(item['blocking_prereqs'])}")
    _emit(q, args.json, "\n".join(lines))
    return 0


def _cmd_new(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    card = create_skill(
        cfg,
        args.title,
        domain=args.domain,
        part_of=args.part_of,
        depends_on=args.depends_on,
        related=args.related,
        notes=args.note,
        sources=args.source,
        subskills=args.subskill,
        priority=args.priority,
        target_level=args.target_level,
        learn_policy=args.learn_policy,
        review_policy=args.review_policy,
        note_policy=args.note_policy,
        grounding=args.grounding,
        deadline=args.deadline,
        goal=args.goal or "",
        reason=args.reason,
    )
    graph = SkillGraph.load(cfg)
    update_study_map_and_roadmaps(graph)
    _emit(card.to_summary_dict(), args.json, f"Created skill card: {card.path}")
    return 0


def _cmd_update(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    graph = SkillGraph.load(cfg)
    card = update_skill(
        graph,
        args.skill,
        domain=args.domain,
        priority=args.priority,
        target_level=args.target_level,
        learn_policy=args.learn_policy,
        review_policy=args.review_policy,
        note_policy=args.note_policy,
        grounding=args.grounding,
        deadline=args.deadline,
        goal=args.goal,
        add_parents=args.add_parent,
        remove_parents=args.remove_parent,
        add_deps=args.add_dep,
        remove_deps=args.remove_dep,
        add_related=args.add_related,
        remove_related=args.remove_related,
        add_notes=args.add_note,
        remove_notes=args.remove_note,
        add_sources=args.add_source,
        remove_sources=args.remove_source,
        add_subskills=args.add_subskill,
        remove_subskills=args.remove_subskill,
        allow_missing=args.allow_missing,
        reason=args.reason,
    )
    _emit(card.to_summary_dict(), args.json, f"Updated skill card: {card.path}")
    return 0


def _cmd_log(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    graph = SkillGraph.load(cfg)
    today = dt.date.fromisoformat(args.today) if args.today else dt.date.today()
    res = log_entry(graph, args.skill, args.message, pitfall=args.pitfall, today=today)
    _emit(res, args.json, f"Logged to {res['skill']} ({res['section']}): {res['entry']}")
    return 0


def _emit_record_outcome(
    cfg: VaultConfig,
    card: Any,
    outcome: Any,
    *,
    focus: str | None,
    as_json: bool,
) -> int:
    card.save()
    refreshed = SkillGraph.load(cfg)
    update_study_map_and_roadmaps(refreshed)

    lines = [outcome.note]
    if outcome.implicit_updates:
        credited = ", ".join(f"{u['skill']} (+{u['bonus_days']}d)" for u in outcome.implicit_updates)
        lines.append(f"Implicit prerequisite credit: {credited}")
    lines.append("\n" + render_skill_ascii(card, focus=focus))
    _emit(outcome.to_dict(), as_json, "\n".join(lines))
    return 0


def _cmd_record(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    graph = SkillGraph.load(cfg)
    card = graph.resolve(args.skill)
    if not card:
        print(f"Skill not found: {args.skill}", file=sys.stderr)
        return 1

    today = dt.date.fromisoformat(args.today) if args.today else dt.date.today()
    outcome = record_attempt(
        card,
        cfg,
        level=args.level,
        evidence=args.evidence,
        miss=args.miss,
        today=today,
        subskill_name=args.subskill,
        rating=args.rating,
        is_review=bool(args.rating),
        graph=graph,
    )
    return _emit_record_outcome(cfg, card, outcome, focus=args.subskill, as_json=args.json)


def _cmd_review(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    graph = SkillGraph.load(cfg)
    card = graph.resolve(args.skill)
    if not card:
        print(f"Skill not found: {args.skill}", file=sys.stderr)
        return 1

    today = dt.date.fromisoformat(args.today) if args.today else dt.date.today()
    outcome = record_attempt(
        card,
        cfg,
        today=today,
        subskill_name=args.subskill,
        rating=args.rating,
        is_review=True,
        graph=graph,
    )
    return _emit_record_outcome(cfg, card, outcome, focus=args.subskill, as_json=args.json)


def _cmd_map(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    graph = SkillGraph.load(cfg)
    if args.stdout or args.format == "ascii" or args.around:
        if args.around:
            print(render_ascii_around(graph, args.around))
        elif args.format == "canvas":
            print(json.dumps(render_canvas_dict(graph, domain=args.domain), indent=2))
        elif args.format == "ascii":
            print(render_ascii_dag(graph, domain=args.domain, under=args.under))
        else:
            print(render_mermaid_dag(graph, domain=args.domain))
        return 0
    renderers = [args.format] if args.format else None
    written = update_study_map_and_roadmaps(graph, renderer_names=renderers)
    data = {"updated_files": [str(p) for p in written]}
    _emit(data, args.json, "Updated mind maps:\n" + "\n".join(f"  - {p}" for p in written))
    return 0


def _cmd_lint(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    graph = SkillGraph.load(cfg)
    issues = graph.lint()
    env_warnings = inspect_obsidian_env(cfg.vault_root)
    data = {
        "issue_count": len(issues),
        "issues": [i.to_dict() for i in issues],
        "env_warnings": env_warnings,
    }
    if not issues and not env_warnings:
        _emit(data, args.json, f"OK: {len(graph.skills)} skill(s) checked, 0 issues found.")
        return 0
    lines: list[str] = []
    if issues:
        lines.append(f"Found {len(issues)} graph issue(s):")
        for iss in issues:
            lines.append(f"  [{iss.severity.upper()}] {iss.skill}: {iss.message}")
    else:
        lines.append(f"OK: {len(graph.skills)} skill(s) checked, 0 graph issues.")
    if env_warnings:
        lines.append("Obsidian Environment Notes:")
        for w in env_warnings:
            lines.append(f"  [!] {w['message']}")
    _emit(data, args.json, "\n".join(lines))
    return 1 if any(i.severity == "error" for i in issues) else 0


def _cmd_scan_notes(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    graph = SkillGraph.load(cfg)
    today = dt.date.fromisoformat(args.today) if args.today else dt.date.today()
    res = scan_vault_notes(
        cfg,
        graph,
        query=args.query,
        tag=args.tag,
        stale_days=args.stale_days,
        unlinked_only=args.unlinked_only,
        limit=args.limit,
        summary=args.summary,
        today=today,
    )
    if args.summary:
        lines = [
            f"Vault Summary ({res['notes_dir']} — {res['total_notes']} notes, {res['linked_notes_count']} linked to skills):",
            f"\nTop MOCs ({len(res['mocs'])}):",
        ]
        for m in res["mocs"][:10]:
            lines.append(f"  - {m['title']} (backlinks: {m['backlinks']}, links: {m['out_links']}, stale: {m['days_stale']}d)")
        lines.append(f"\nTop Tags ({len(res['top_tags'])}):")
        for t in res["top_tags"][:15]:
            lines.append(
                f"  - #{t['tag']}: {t['count']} notes ({t['stale_count']} stale, {t['linked_count']} linked, avg {t['avg_days_stale']}d)"
            )
        lines.append(f"\nStale Refresh Candidates ({len(res['stale_refresh_candidates'])}):")
        for c in res["stale_refresh_candidates"][:10]:
            lines.append(f"  - {c['title']} (backlinks: {c['backlinks']}, stale: {c['days_stale']}d, tags: {', '.join(c['tags'][:3])})")
        _emit(res, args.json, "\n".join(lines))
    else:
        lines = [f"Matched {res['matched_count']} / {res['total_notes']} notes in {res['notes_dir']}:"]
        for n in res["notes"]:
            linked = f" [skills: {', '.join(n['linked_skills'])}]" if n["linked_skills"] else ""
            lines.append(
                f"  - {n['title']} (backlinks: {n['backlinks']}, stale: {n['days_stale']}d, tags: {', '.join(n['tags'][:4])}){linked}"
            )
        _emit(res, args.json, "\n".join(lines))
    return 0


def _cmd_timeline(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    graph = SkillGraph.load(cfg)
    as_of = dt.date.fromisoformat(args.as_of) if args.as_of else dt.date.today()
    snap = snapshot_at(graph, cfg.revlog_path, as_of=as_of)
    lines = [f"Skill Graph Snapshot (as of {snap['as_of']} — {snap['node_count']} nodes, {snap['edge_count']} edges):"]
    for n in snap["nodes"]:
        lines.append(
            f"  - [{n['domain']}] {n['id']:<26} {n['mastery']}/{n['target_level']}  "
            f"({n['phase']}, created: {n['created'] or '-'})"
        )
    if snap["dates"]:
        lines.append(f"\nTimeline dates ({len(snap['dates'])}): {snap['dates'][0]} .. {snap['dates'][-1]}")
    _emit(snap, args.json, "\n".join(lines))
    return 0


def _cmd_promote(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    graph = SkillGraph.load(cfg)
    res = promote_subskill(
        graph,
        args.skill,
        args.subskill,
        new_title=args.new_title,
        direction=args.direction,
        reason=args.reason,
    )
    _emit(
        res,
        args.json,
        f"Promoted '{args.subskill}' from '{res['parent']}' -> '{res['promoted_skill']}' ({res['direction']}): {res['path']}",
    )
    return 0


def _cmd_merge(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    graph = SkillGraph.load(cfg)
    res = merge_skills(graph, args.source, args.target, reason=args.reason)
    rew = f" (rewired: {', '.join(res['rewired_skills'])})" if res["rewired_skills"] else ""
    _emit(res, args.json, f"Merged '{res['merged_source']}' into '{res['into_target']}'{rew}")
    return 0


def _cmd_history(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    events = read_events(cfg.revlog_path, skill=args.skill, limit=args.limit)
    if not events:
        _emit({"events": []}, args.json, "No review history recorded yet.")
        return 0
    lines = [f"Recent review events ({len(events)}):"]
    for e in events:
        sub = f" :: {e['subskill']}" if e.get("subskill") else ""
        lines.append(
            f"  {e['date']}  [{e['kind']:<10}] {e['skill']}{sub}  "
            f"{e['result']}/{e['rating']}  L{e['prev_level']}->L{e['new_level']}  (next: {e.get('next_review') or '-'})"
        )
    _emit({"events": events}, args.json, "\n".join(lines))
    return 0


def _cmd_stats(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    today = dt.date.fromisoformat(args.today) if args.today else dt.date.today()
    stats = compute_stats(cfg.revlog_path, today=today, window_days=args.window)
    lines = [
        f"Study Stats ({stats['date']}):",
        f"  Streak:           {stats['streak_days']} day(s) ({stats['active_days']} active days total)",
        f"  Scored checks:    {stats['total_scored']} total ({stats['recent_scored']} in last {stats['window_days']}d)",
        f"  Retention:        {stats['overall_retention_pct'] if stats['overall_retention_pct'] is not None else '-'}% overall | "
        f"{stats['recent_retention_pct'] if stats['recent_retention_pct'] is not None else '-'}% ({stats['window_days']}d)",
        f"  Activity (28d):   {stats['activity_heatmap_28d']}  (less ░▒▓█ more)",
        f"  Trend (14d):      {stats['activity_sparkline_14d']}",
    ]
    if stats["hardest_skills"]:
        lines.append("  Hardest skills:")
        for h in stats["hardest_skills"]:
            lines.append(f"    - {h['skill']}: {h['fail_rate_pct']}% miss rate ({h['attempts']} attempts)")
    _emit(stats, args.json, "\n".join(lines))
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    graph = SkillGraph.load(cfg)
    res = export_pack(
        graph,
        Path(args.out),
        seeds=args.skill,
        domain=args.domain,
        under=args.under,
        pack_name=args.name,
        include_policies=not args.no_policies,
        include_notes=args.include_notes,
        include_prereqs=not args.only,
    )
    extra = []
    if res["policies"]:
        extra.append(f"{len(res['policies'])} policy(ies)")
    if res["notes"]:
        extra.append(f"{len(res['notes'])} note(s)")
    suffix = f" (+ {', '.join(extra)})" if extra else ""
    _emit(
        res,
        args.json,
        f"Exported Learning Pack '{res['name']}' ({len(res['skills'])} skills{suffix}) -> {res['pack_dir']}\n"
        f"  README: {res['readme']}",
    )
    return 0


def _cmd_share(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    graph = SkillGraph.load(cfg)
    seeds = list(args.skills or [])
    res = share_pack(
        graph,
        seeds=seeds or None,
        under=args.under,
        domain=args.domain,
        policy=args.policy,
        pack_name=args.name,
        include_prereqs=not args.only,
        include_notes=args.include_notes,
        out_file=Path(args.out) if args.out else None,
        gist=args.gist,
        public=args.public,
    )
    if res["mode"] == "gist":
        what = f"policy '{res['name']}'" if res.get("kind") == "policy" else f"'{res['name']}' ({len(res['skills'])} skill(s))"
        text = (
            f"Published Gist for {what}:\n"
            f"  URL:    {res['url']}\n"
            f"  Import: {res['import_command']}"
        )
    elif res["mode"] == "file":
        what = f"policy '{res['name']}'" if res.get("kind") == "policy" else f"pack '{res['name']}' ({len(res['skills'])} skill(s))"
        text = f"Wrote shareable Markdown {what} -> {res['path']}"
    else:
        text = res["content"] or ""
    _emit(res, args.json, text)
    return 0


def _cmd_import(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    do_merge = not args.skip_existing
    res = import_pack(
        cfg,
        args.source,
        overwrite=args.overwrite,
        merge=do_merge,
        track=not args.no_track,
    )
    extras: list[str] = []
    if res.get("policies"):
        extras.append(f"{len(res['policies'])} policy(ies)")
    if res.get("notes"):
        extras.append(f"{len(res['notes'])} note(s)")
    extra_note = f", {', '.join(extras)}" if extras else ""
    lines = [
        f"Imported pack '{res['pack']}': {len(res['imported'])} added, {len(res['merged'])} merged, {len(res['skipped'])} skipped{extra_note}."
    ]
    if res.get("similar_existing"):
        lines.append("Possible near-duplicate existing skills:")
        for s in res["similar_existing"]:
            lines.append(f"  - Incoming '{s['incoming']}' is similar to existing '{s['existing']}' ({int(s['similarity']*100)}%)")
    _emit(res, args.json, "\n".join(lines))
    return 0


def _cmd_sync_packs(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    res = sync_packs(cfg, pack_filter=args.pack)
    lines: list[str] = []
    for s in res["synced"]:
        lines.append(
            f"Synced '{s['pack']}' ({s['prev_commit'] or 'new'} -> {s['new_commit']}): +{s['imported']} added, {s['merged']} merged"
        )
    if res["up_to_date"]:
        lines.append(f"Up to date: {', '.join(res['up_to_date'])}")
    for e in res["errors"]:
        lines.append(f"[ERROR] {e['pack']}: {e['error']}")
    if not lines:
        lines.append("No subscribed remote packs found in Learning/Packs.md.")
    _emit(res, args.json, "\n".join(lines))
    return 1 if res["errors"] else 0


def _cmd_prefs(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    has_writes = bool(args.set or args.strong is not None or args.building is not None or args.override is not None)
    if has_writes:
        updates: dict[str, str] = {}
        for item in args.set:
            if "=" not in item:
                raise ValueError(f"Expected key=value for --set, got '{item}'")
            k, v = item.split("=", 1)
            updates[k.strip()] = v.strip()
        res = set_preferences(
            cfg,
            updates,
            strong_foundations=args.strong,
            currently_building=args.building,
            override=args.override,
        )
        summary = ", ".join(f"{k}={v}" for k, v in res["applied"].items())
        _emit(res, args.json, f"Updated preferences: {summary}")
        return 0

    data = read_preferences(cfg, timing="setup" if args.setup else None)
    _emit(data, args.json, render_preferences_text(data, setup_only=args.setup))
    return 0


def _cmd_policies(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    ped_meta = list_policy_metadata(cfg, "pedagogy")
    note_meta = list_policy_metadata(cfg, "notes")
    ped = [p["name"] for p in ped_meta]
    notes = [p["name"] for p in note_meta]
    schedulers = sorted(set(BUILTIN_SCHEDULERS) | set(discover_plugins(SCHEDULER_GROUP)))
    renderers = sorted(set(BUILTIN_RENDERERS) | set(discover_plugins(RENDERER_GROUP)))
    data = {
        "default_learn_policy": cfg.default_learn_policy,
        "default_review_policy": cfg.default_review_policy,
        "default_note_policy": cfg.default_note_policy,
        "default_grounding": cfg.default_grounding,
        "scheduler": cfg.scheduler,
        "implicit_credit": cfg.implicit_credit,
        "renderers": cfg.renderers,
        "pedagogy_policies": ped,
        "note_policies": notes,
        "pedagogy_details": ped_meta,
        "note_details": note_meta,
        "available_schedulers": schedulers,
        "available_renderers": renderers,
    }
    lines = [f"Pedagogy policies (default learn: {cfg.default_learn_policy}, review: {cfg.default_review_policy}):"]
    if ped_meta:
        for p in ped_meta:
            lo, hi = p["best_for_levels"]
            src_tag = "vault" if p.get("source") == "vault" else "builtin"
            lines.append(f"  - {p['name']:<22} [{p['role']:<6} L{lo}-L{hi} · {src_tag:<7}]  {p['description']}")
    else:
        lines.append("  (none)")
    lines.append(f"\nNote policies (default: {cfg.default_note_policy}):")
    if note_meta:
        for p in note_meta:
            src_tag = "vault" if p.get("source") == "vault" else "builtin"
            lines.append(f"  - {p['name']:<22} [{src_tag:<7}]  {p['description']}")
    else:
        lines.append("  (none)")
    lines.append(f"\nGrounding default: {cfg.default_grounding} (strict | guided | open)")
    lines.append(f"Scheduler:         {cfg.scheduler} (available: {', '.join(schedulers)}; implicit_credit: {cfg.implicit_credit})")
    lines.append(f"Renderers:         {', '.join(cfg.renderers)} (available: {', '.join(renderers)})")
    _emit(data, args.json, "\n".join(lines))
    return 0


def _cmd_policy(args: argparse.Namespace) -> int:
    cfg = VaultConfig.load(_find_vault_root(args.vault))
    if args.policy_action == "show":
        res = read_policy(cfg, args.name, kind=args.kind)
        if args.raw:
            _emit(res, args.json, res["raw_text"].rstrip())
        else:
            header = f"# {res['name']} ({res['kind']} · {res['source']} · hash: {res['policy_hash']})"
            _emit(res, args.json, f"{header}\n\n{res['rendered_body']}")
        return 0

    if args.policy_action != "new":
        raise ValueError(f"Unknown policy action: {args.policy_action}")

    levels: tuple[int, int] | None = None
    if args.levels:
        parts = args.levels.replace("..", "-").split("-")
        if len(parts) != 2:
            raise ValueError(f"Invalid --levels '{args.levels}'. Expected format like 0-5 or 0-2.")
        levels = (int(parts[0]), int(parts[1]))

    body_text = args.body
    if args.body_file:
        body_text = Path(args.body_file).expanduser().read_text(encoding="utf-8")

    res = create_policy(
        cfg,
        args.name,
        kind=args.kind,
        role=args.role,
        description=args.description,
        best_for_levels=levels,
        from_policy=args.from_policy,
        body=body_text,
        overwrite=args.overwrite,
    )
    if args.set_default:
        pref_key = "note_policy" if args.kind == "notes" else ("review_policy" if res["role"] == "review" else "learn_policy")
        set_preferences(cfg, {pref_key: res["name"]})
        res["set_default"] = pref_key

    msg = f"Created {res['kind']} policy '{res['name']}' (hash: {res['policy_hash']}): {res['path']}"
    if res.get("set_default"):
        msg += f"\nSet as vault default ({res['set_default']}={res['name']})."
    _emit(res, args.json, msg)
    return 0


def _cmd_upgrade(args: argparse.Namespace) -> int:
    vault_root: Path | None = None
    if args.vault:
        vault_root = Path(args.vault).expanduser().resolve()
    else:
        try:
            vault_root = _find_vault_root(None)
        except Exception:
            vault_root = None

    res = upgrade_lyceum(
        vault_root,
        sync_only=args.sync_only,
        check_only=args.check,
        refresh_policies=args.refresh_policies,
    )
    sync = res["sync"]
    lines = [f"Lyceum v{sync['version']} (install: {res['install']['method']}, assets: {sync['assets_hash']})"]
    if res.get("mode") == "check":
        if sync["up_to_date"]:
            lines.append("  Installed agent skills & Obsidian plugin are up to date.")
        else:
            if sync["updated_skills"]:
                lines.append(f"  Outdated skills ({len(sync['updated_skills'])}): run `lyceum upgrade --sync-only`")
            if sync["updated_plugin"]:
                lines.append(f"  Outdated Obsidian plugin ({len(sync['updated_plugin'])} file(s)): run `lyceum upgrade --sync-only`")
    else:
        if not res.get("package_upgrade", {}).get("skipped", True):
            lines.append(f"  Package upgraded via: {res['package_upgrade']['command']}")
        if sync["updated_skills"]:
            lines.append(f"  Refreshed {len(sync['updated_skills'])} agent skill file(s).")
        if sync["updated_plugin"]:
            lines.append(f"  Refreshed Obsidian plugin ({len(sync['updated_plugin'])} file(s) — reload Obsidian to activate).")
        if sync["pruned_builtins"]:
            lines.append(f"  Switched {len(sync['pruned_builtins'])} built-in policy copy(ies) back to auto-updating package built-ins.")
        if sync["up_to_date"]:
            lines.append("  All installed skills and plugins are already up to date.")
    remaining_shadowed = [p for p in sync["shadowed_builtins"] if p not in sync["pruned_builtins"]]
    if remaining_shadowed:
        names = ", ".join(Path(p).name for p in remaining_shadowed)
        lines.append(
            f"  Note: Vault overrides built-in policy file(s): {names}. "
            "Run `lyceum upgrade --refresh-policies` to switch them back to auto-updating built-ins."
        )
    _emit(res, args.json, "\n".join(lines))
    return 0


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--vault",
        default=argparse.SUPPRESS,
        help="Path to Obsidian vault root (auto-detected from CWD if omitted)",
    )
    common.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Output machine-readable JSON",
    )

    p = argparse.ArgumentParser(
        prog="lyceum",
        description="Lyceum — Jane Street Socratic Tutor with Obsidian and Anki.",
        parents=[common],
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    sub = p.add_subparsers(dest="command", required=True)

    # init
    s_init = sub.add_parser("init", parents=[common], help="Bootstrap a new vault or attach to an existing Obsidian vault")
    grp = s_init.add_mutually_exclusive_group(required=True)
    grp.add_argument("--existing", metavar="VAULT_DIR", help="Attach cleanly to an existing vault")
    grp.add_argument("--new", metavar="VAULT_DIR", help="Bootstrap a brand-new Obsidian vault")
    s_init.add_argument("--notes-dir", help="Relative path to evergreen notes directory")
    s_init.add_argument("--scheduler", default="ladder", help="Default scheduler (ladder or fsrs)")
    s_init.add_argument("--with-example", action="store_true", help="Seed a small starter skill graph")
    s_init.add_argument(
        "--install-skill",
        choices=["claude", "antigravity", "all", "global", "all+global", "none"],
        default="all",
        help="Install portable SKILL.md into vault and/or global (~/.claude, ~/.gemini/config) folders (default: all)",
    )
    s_init.add_argument("--no-plugin", action="store_true", help="Skip installing the bundled Obsidian Skill Graph plugin")
    s_init.add_argument("--no-default", action="store_true", help="Do not save this vault as the global default vault")
    s_init.add_argument("--sandbox-dir", help="Optional scratch directory for interactive coding outside Obsidian (default: ~/lyceum-sandbox)")
    s_init.add_argument("--vendor-script", action="store_true", help="Also write Learning/scripts/lyceum_cli.py fallback")
    s_init.set_defaults(func=_cmd_init)

    # context
    s_ctx = sub.add_parser("context", parents=[common], help="Build a stateless local context packet for any skill node")
    s_ctx.add_argument("skill", help="Skill title")
    s_ctx.add_argument("--mode", choices=["auto", "learn", "review"], default="auto", help="Policy mode to resolve")
    s_ctx.add_argument("--brief", action="store_true", help="Compact card packet (omits policy prose, profile, and note bodies)")
    s_ctx.add_argument("--max-note-chars", type=int, default=3500, help="Max characters per linked evergreen note")
    s_ctx.set_defaults(func=_cmd_context)

    # status
    s_status = sub.add_parser("status", parents=[common], help="Show global mastery status or one skill's ASCII map")
    s_status.add_argument("skill", nargs="?", help="Optional skill title")
    s_status.add_argument("--domain", help="Filter by domain")
    s_status.add_argument("--under", help="Scope to descendants under a parent node (via part_of)")
    s_status.add_argument("--focus", help="Highlight current focus subskill")
    s_status.set_defaults(func=_cmd_status)

    # due
    s_due = sub.add_parser("due", parents=[common], help="Show prioritized spaced-review & ready-to-learn queue")
    s_due.add_argument("--domain", help="Filter by domain")
    s_due.add_argument("--under", help="Scope queue to descendants under a parent node (via part_of)")
    s_due.add_argument("--today", help="Override today's ISO date (YYYY-MM-DD)")
    s_due.set_defaults(func=_cmd_due)

    # new
    s_new = sub.add_parser("new", parents=[common], help="Create a new Skill Card")
    s_new.add_argument("title", help="Skill title")
    s_new.add_argument("--domain", default="General", help="Optional domain label")
    s_new.add_argument("--part-of", action="append", default=[], help="Parent topic/umbrella node (arbitrary depth, repeatable)")
    s_new.add_argument("--depends-on", action="append", default=[], help="Prerequisite skill title (repeatable)")
    s_new.add_argument("--related", action="append", default=[], help="Lateral related skill title (repeatable)")
    s_new.add_argument("--note", action="append", default=[], help="Linked evergreen note title (repeatable)")
    s_new.add_argument("--source", action="append", default=[], help="Grounding URL or local file path (repeatable)")
    s_new.add_argument("--subskill", action="append", default=[], help="Inline subskill name (repeatable)")
    s_new.add_argument("--priority", choices=["high", "normal", "maintain", "parked"], default="normal")
    s_new.add_argument("--target-level", type=int, choices=[1, 2, 3, 4, 5])
    s_new.add_argument("--learn-policy", "--learning-policy", dest="learn_policy", help="Pedagogy policy for acquisition/repair")
    s_new.add_argument("--review-policy", help="Pedagogy policy for spaced review (or 'none' for learn-only)")
    s_new.add_argument("--note-policy", choices=["ask", "auto", "manual"], help="Override note-taking policy")
    s_new.add_argument("--grounding", choices=["strict", "guided", "open"], help="Source grounding mode")
    s_new.add_argument("--deadline", help="Optional target exam/interview date (YYYY-MM-DD)")
    s_new.add_argument("--goal", help="Initial learning goal")
    s_new.add_argument("--reason", help="Optional rationale recorded in Learning/Changelog.md")
    s_new.set_defaults(func=_cmd_new)

    # update
    s_upd = sub.add_parser("update", parents=[common], help="Atomically update a Skill Card's metadata, links, subskills, or goal")
    s_upd.add_argument("skill", help="Skill title")
    s_upd.add_argument("--domain", help="Change domain")
    s_upd.add_argument("--priority", choices=["high", "normal", "maintain", "parked"])
    s_upd.add_argument("--target-level", type=int, choices=[1, 2, 3, 4, 5])
    s_upd.add_argument("--learn-policy", help="Set learn_policy")
    s_upd.add_argument("--review-policy", help="Set review_policy (or 'none')")
    s_upd.add_argument("--note-policy", choices=["ask", "auto", "manual"])
    s_upd.add_argument("--grounding", choices=["strict", "guided", "open"])
    s_upd.add_argument("--deadline", help="Set ISO date (YYYY-MM-DD) or 'none' to clear")
    s_upd.add_argument("--goal", help="Replace ## Goal text")
    s_upd.add_argument("--add-parent", action="append", default=[], help="Add part_of parent node")
    s_upd.add_argument("--remove-parent", action="append", default=[], help="Remove part_of parent node")
    s_upd.add_argument("--add-dep", action="append", default=[], help="Add prerequisite skill")
    s_upd.add_argument("--remove-dep", action="append", default=[], help="Remove prerequisite skill")
    s_upd.add_argument("--add-related", action="append", default=[], help="Add lateral related skill")
    s_upd.add_argument("--remove-related", action="append", default=[], help="Remove lateral related skill")
    s_upd.add_argument("--add-note", action="append", default=[], help="Link evergreen note")
    s_upd.add_argument("--remove-note", action="append", default=[], help="Unlink evergreen note")
    s_upd.add_argument("--add-source", action="append", default=[], help="Add grounding source URL/path")
    s_upd.add_argument("--remove-source", action="append", default=[], help="Remove grounding source")
    s_upd.add_argument("--add-subskill", action="append", default=[], help="Add inline subskill")
    s_upd.add_argument("--remove-subskill", action="append", default=[], help="Remove inline subskill")
    s_upd.add_argument("--allow-missing", action="store_true", help="Allow linking to skills that do not exist yet")
    s_upd.add_argument("--reason", help="Optional rationale recorded in Learning/Changelog.md")
    s_upd.set_defaults(func=_cmd_update)

    # log
    s_log = sub.add_parser("log", parents=[common], help="Atomically log a dated misconception/checkpoint or curated Common Pitfall")
    s_log.add_argument("skill", help="Skill title")
    s_log.add_argument("message", help="Concise misconception, checkpoint, or pitfall")
    s_log.add_argument("--pitfall", action="store_true", help="Add to curated ## Common Pitfalls (preserved when exporting)")
    s_log.add_argument("--today", help="Override ISO date (YYYY-MM-DD)")
    s_log.set_defaults(func=_cmd_log)

    # record
    s_rec = sub.add_parser(
        "record",
        parents=[common],
        help="Record an evidence-backed mastery assessment (--level + --evidence) or a missed check (--miss)",
    )
    s_rec.add_argument("skill", help="Skill title")
    s_rec.add_argument("--subskill", help="Specific inline subskill name")
    s_rec.add_argument("--level", type=int, choices=[0, 1, 2, 3, 4, 5], help="Assessed mastery level (0-5)")
    s_rec.add_argument(
        "--evidence",
        choices=list(VALID_EVIDENCE),
        default="unprompted",
        help="Evidence backing --level: prompted (<=2), unprompted (<=4), edge-case (<=5), declared (<=5)",
    )
    s_rec.add_argument("--miss", action="store_true", help="Record a missed check (2 consecutive misses demote by 1)")
    s_rec.add_argument("--rating", choices=["again", "hard", "good", "easy"], help="Shortcut for spaced review rating (see `lyceum review`)")
    s_rec.add_argument("--today", help="Override ISO date (YYYY-MM-DD)")
    s_rec.set_defaults(func=_cmd_record)

    # review
    s_rev = sub.add_parser("review", parents=[common], help="Record an Anki-style spaced review rating (again|hard|good|easy)")
    s_rev.add_argument("skill", help="Skill title")
    s_rev.add_argument("--rating", choices=["again", "hard", "good", "easy"], required=True, help="Spaced review rating")
    s_rev.add_argument("--subskill", help="Optional inline subskill name")
    s_rev.add_argument("--today", help="Override ISO date (YYYY-MM-DD)")
    s_rev.set_defaults(func=_cmd_review)

    # map
    s_map = sub.add_parser("map", parents=[common], help="Regenerate Study Map.md (Mermaid), Study Map.canvas, or print an ASCII DAG")
    s_map.add_argument("--domain", help="Scope stdout map to a single domain")
    s_map.add_argument("--under", help="Scope ASCII map to descendants under a parent node")
    s_map.add_argument("--around", help="Print a compact 1-hop local ego-graph around one skill")
    s_map.add_argument("--format", choices=["mermaid", "canvas", "ascii"], help="Limit to a single renderer (ascii prints to stdout)")
    s_map.add_argument("--stdout", action="store_true", help="Print map to stdout without writing files")
    s_map.set_defaults(func=_cmd_map)

    # lint
    s_lint = sub.add_parser("lint", parents=[common], help="Validate skill DAG (cycles, broken links, policies)")
    s_lint.set_defaults(func=_cmd_lint)

    # promote
    s_prom = sub.add_parser("promote", parents=[common], help="Split an inline subskill out into its own standalone Skill Card")
    s_prom.add_argument("skill", help="Parent skill title")
    s_prom.add_argument("subskill", help="Subskill name to promote")
    s_prom.add_argument("--new-title", help="Optional title for the new Skill Card")
    s_prom.add_argument("--direction", choices=["part", "child", "prereq"], default="part")
    s_prom.add_argument("--reason", help="Optional rationale recorded in Learning/Changelog.md")
    s_prom.set_defaults(func=_cmd_promote)

    # merge
    s_mrg = sub.add_parser("merge", parents=[common], help="Merge one Skill Card into another and rewire all incoming links")
    s_mrg.add_argument("source", help="Source skill title (will be merged and removed)")
    s_mrg.add_argument("target", help="Target skill title to keep")
    s_mrg.add_argument("--reason", help="Optional rationale recorded in Learning/Changelog.md")
    s_mrg.set_defaults(func=_cmd_merge)

    # history
    s_hist = sub.add_parser("history", parents=[common], help="Inspect recent append-only review log entries")
    s_hist.add_argument("skill", nargs="?", help="Optional filter by skill title")
    s_hist.add_argument("--limit", type=int, default=20, help="Max entries to show")
    s_hist.set_defaults(func=_cmd_history)

    # stats
    s_stats = sub.add_parser("stats", parents=[common], help="Show Anki-style retention rate, streak, and hardest skills")
    s_stats.add_argument("--window", type=int, default=30, help="Rolling window in days (default: 30)")
    s_stats.add_argument("--today", help="Override ISO date (YYYY-MM-DD)")
    s_stats.set_defaults(func=_cmd_stats)

    # scan-notes
    s_scan = sub.add_parser("scan-notes", parents=[common], help="Zero-token deterministic vault X-ray (MOCs, tags, backlinks, staleness)")
    s_scan.add_argument("--summary", action="store_true", help="Return whole-vault summary (MOCs, tag clusters, stale refresh candidates)")
    s_scan.add_argument("--query", help="Filter notes by title/tag terms")
    s_scan.add_argument("--tag", help="Filter notes by exact tag")
    s_scan.add_argument("--stale-days", type=int, default=180, help="Staleness threshold in days (default: 180)")
    s_scan.add_argument("--unlinked-only", action="store_true", help="Only return notes not yet linked to a Skill Card")
    s_scan.add_argument("--limit", type=int, default=25, help="Max items per section (default: 25)")
    s_scan.add_argument("--today", help="Override ISO date (YYYY-MM-DD)")
    s_scan.set_defaults(func=_cmd_scan_notes)

    # timeline
    s_tl = sub.add_parser("timeline", parents=[common], help="Reconstruct the Skill Graph (learn & review state) at any historical date")
    s_tl.add_argument("--as-of", help="ISO date (YYYY-MM-DD); defaults to today")
    s_tl.set_defaults(func=_cmd_timeline)

    # export
    s_exp = sub.add_parser("export", parents=[common], help="Export a GitHub-ready, progress-free procedural Learning Pack")
    s_exp.add_argument("out", help="Output directory for the Learning Pack")
    s_exp.add_argument("--domain", help="Export all skills in a domain (plus transitive prerequisites)")
    s_exp.add_argument("--under", help="Export all descendants under a parent umbrella node (via part_of)")
    s_exp.add_argument("--skill", action="append", default=[], help="Export specific skill(s) + prerequisites")
    s_exp.add_argument("--only", action="store_true", help="Exclude transitive prerequisites")
    s_exp.add_argument("--name", help="Pack display name")
    s_exp.add_argument("--no-policies", action="store_true", help="Exclude referenced pedagogy policy files")
    s_exp.add_argument("--include-notes", action="store_true", help="Also bundle linked evergreen notes")
    s_exp.set_defaults(func=_cmd_export)

    # share
    s_shr = sub.add_parser("share", parents=[common], help="Share skill(s) or a learning policy as a GitHub Gist or single Markdown file")
    s_shr.add_argument("skills", nargs="*", help="Skill title(s) to share (includes prereqs unless --only)")
    s_shr.add_argument("--under", help="Share all descendants under a parent umbrella node")
    s_shr.add_argument("--domain", help="Share all skills in a domain")
    s_shr.add_argument("--policy", help="Share a standalone pedagogy policy from Learning/policies/pedagogy/")
    s_shr.add_argument("--only", action="store_true", help="Share only the named skill(s) without prerequisites")
    s_shr.add_argument("--include-notes", action="store_true", help="Bundle linked evergreen explanation notes in the shared Gist")
    s_shr.add_argument("--name", help="Pack display name")
    s_shr.add_argument("--out", help="Write single shareable Markdown file to this path")
    s_shr.add_argument("--gist", action="store_true", help="Publish as a GitHub Gist via `gh` (unlisted by default)")
    s_shr.add_argument("--public", action="store_true", help="Make the GitHub Gist public")
    s_shr.set_defaults(func=_cmd_share)

    # import
    s_imp = sub.add_parser("import", parents=[common], help="Import a Learning Pack from a GitHub repo, Gist, raw URL, .md file, or folder")
    s_imp.add_argument("source", help="Local dir, single .md file, raw URL, GitHub Gist URL, or GitHub repo URL")
    s_imp.add_argument("--merge", action="store_true", help="Merge curriculum updates without touching personal mastery (default)")
    s_imp.add_argument("--skip-existing", action="store_true", help="Skip skills that already exist instead of merging")
    s_imp.add_argument("--overwrite", action="store_true", help="Overwrite existing Skill Cards outright")
    s_imp.add_argument("--no-track", action="store_true", help="Do not record remote pack subscription in Learning/Packs.md")
    s_imp.set_defaults(func=_cmd_import)

    # sync-packs
    s_sync = sub.add_parser("sync-packs", parents=[common], help="Pull latest upstream updates for subscribed packs in Learning/Packs.md")
    s_sync.add_argument("--pack", help="Optional filter by pack name or URL")
    s_sync.set_defaults(func=_cmd_sync_packs)

    # prefs
    s_prf = sub.add_parser("prefs", parents=[common], help="Inspect or atomically update Lyceum preferences (Config.md + Learner Profile.md)")
    s_prf.add_argument("--setup", action="store_true", help="Show only the onboarding setup preferences and options")
    s_prf.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="Set a preference atomically (repeatable)")
    s_prf.add_argument("--strong", help="Update 'Strong foundations' in Learner Profile.md")
    s_prf.add_argument("--building", help="Update 'Currently building' in Learner Profile.md")
    s_prf.add_argument("--override", help="Append a scoped override in Learner Profile.md")
    s_prf.set_defaults(func=_cmd_prefs)

    # policies
    s_pol = sub.add_parser("policies", parents=[common], help="List available pedagogy policies, note policies, schedulers, and renderers")
    s_pol.set_defaults(func=_cmd_policies)

    # policy
    s_pol_mgmt = sub.add_parser("policy", parents=[common], help="Inspect, create, or fork custom pedagogy/note policies")
    pol_sub = s_pol_mgmt.add_subparsers(dest="policy_action", required=True)
    s_pol_show = pol_sub.add_parser("show", parents=[common], help="Inspect a built-in or vault policy (with rendered {{params}})")
    s_pol_show.add_argument("name", help="Policy name (e.g., lyceum-default, fast-gist)")
    s_pol_show.add_argument("--kind", choices=["pedagogy", "notes"], default="pedagogy", help="Policy kind (default: pedagogy)")
    s_pol_show.add_argument("--raw", action="store_true", help="Print raw Markdown including YAML frontmatter")
    s_pol_show.set_defaults(func=_cmd_policy)

    s_pol_new = pol_sub.add_parser("new", parents=[common], help="Create or fork a validated Markdown policy in Learning/policies/")
    s_pol_new.add_argument("name", help="Policy slug (e.g., feynman-drill, interview-prep)")
    s_pol_new.add_argument("--kind", choices=["pedagogy", "notes"], default="pedagogy", help="Policy folder (default: pedagogy)")
    s_pol_new.add_argument("--role", choices=["learn", "review", "both"], help="Pedagogy role (default: learn, or inherited from --from)")
    s_pol_new.add_argument("--description", help="One-line description shown in `lyceum prefs` and `lyceum policies`")
    s_pol_new.add_argument("--levels", help="Target level range, e.g. 0-2 or 0-5")
    s_pol_new.add_argument("--from", dest="from_policy", help="Fork an existing policy (e.g., lyceum-default, fast-gist)")
    s_pol_new.add_argument("--body", help="Markdown body instructions for the policy")
    s_pol_new.add_argument("--body-file", help="Path to a Markdown file containing the policy body")
    s_pol_new.add_argument("--overwrite", action="store_true", help="Overwrite an existing policy with the same name")
    s_pol_new.add_argument("--set-default", action="store_true", help="Set this new policy as the vault default")
    s_pol_new.set_defaults(func=_cmd_policy)

    # upgrade
    s_upg = sub.add_parser("upgrade", parents=[common], help="Upgrade Lyceum and refresh installed agent skills & Obsidian plugin")
    s_upg.add_argument("--sync-only", action="store_true", help="Only refresh installed agent skills & Obsidian plugin (skip package manager)")
    s_upg.add_argument("--check", action="store_true", help="Check whether installed skills, plugin, or shadowed built-in policies need syncing")
    s_upg.add_argument("--refresh-policies", action="store_true", help="Remove vault copies of built-in policies so auto-updating package built-ins take over")
    s_upg.set_defaults(func=_cmd_upgrade)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    explicit_vault = hasattr(args, "vault") and args.vault is not None
    if not hasattr(args, "vault"):
        args.vault = None
    if not hasattr(args, "json"):
        args.json = False
    try:
        if args.command not in {"init", "upgrade"}:
            try:
                vroot = _find_vault_root(args.vault) if explicit_vault else None
                auto_sync_if_needed(vroot, explicit_vault=explicit_vault)
            except Exception:
                pass
        return args.func(args)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
