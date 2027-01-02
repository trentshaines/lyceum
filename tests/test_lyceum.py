"""Comprehensive test suite for Lyceum kernel, schedulers, renderers, policies, and CLI."""
from __future__ import annotations

import datetime as dt
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from lyceum.cli import main as cli_main
from lyceum.context import build_context
from lyceum.dag import SkillGraph
from lyceum.frontmatter import render_markdown, split_frontmatter
from lyceum.models import VaultConfig
from lyceum.policies import resolve_policy
from lyceum.render import (
    MAP_END,
    MAP_START,
    render_ascii_around,
    render_ascii_dag,
    render_canvas_dict,
    render_mermaid_dag,
    render_skill_ascii,
    render_status_tree_ascii,
)
from lyceum.revlog import compute_stats, read_events, snapshot_at
from lyceum.scan import scan_vault_notes
from lyceum.schedule import build_due_queue, record_attempt
from lyceum.vault_ops import (
    auto_sync_if_needed,
    create_skill,
    export_pack,
    import_pack,
    init_vault,
    log_entry,
    merge_skills,
    promote_subskill,
    sync_installed_assets,
    update_skill,
)


class TestFrontmatter(unittest.TestCase):
    def test_lossless_roundtrip_preserves_body_and_subskills(self) -> None:
        raw = (
            "---\n"
            "type: skill\n"
            "domain: ML Systems\n"
            "mastery: 2\n"
            "grounding: strict\n"
            "depends_on:\n"
            '  - "[[Attention Mechanism]]"\n'
            "related:\n"
            '  - "[[Hardware Memory]]"\n'
            "subskills:\n"
            '  - name: "O(n^2) decoding"\n'
            "    level: 4\n"
            "    checks: 2\n"
            "    unprompted: true\n"
            "custom_user_key: keep-me\n"
            "---\n\n"
            "# Skill: KV Cache\n\n"
            "Custom user prose with **math** $O(n^2)$.\n"
        )
        fm, body = split_frontmatter(raw)
        self.assertEqual(fm["domain"], "ML Systems")
        self.assertEqual(fm["grounding"], "strict")
        self.assertEqual(fm["related"], ["[[Hardware Memory]]"])
        self.assertEqual(fm["custom_user_key"], "keep-me")

        rerendered = render_markdown(fm, body)
        fm2, body2 = split_frontmatter(rerendered)
        self.assertEqual(body2, body)
        self.assertEqual(fm2["custom_user_key"], "keep-me")
        self.assertEqual(fm2["subskills"], fm["subskills"])


class TestVaultLifecycle(unittest.TestCase):
    def test_init_new_with_example_canvas_and_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "MyVault"
            res = init_vault(root, mode="new", with_example=True, install_skills=["all"], vendor_script=True)
            self.assertEqual(res["notes_dir"], "Notes")
            self.assertTrue((root / "Learning" / "Config.md").exists())
            self.assertTrue((root / "Learning" / "Study Map.md").exists())
            self.assertTrue((root / "Learning" / "Study Map.canvas").exists())
            self.assertTrue((root / "Learning" / "Learner Profile.md").exists())
            # Built-in policies resolve live from the package without copying stale copies into the vault
            self.assertTrue((root / "Learning" / "policies" / "pedagogy").is_dir())
            self.assertFalse((root / "Learning" / "policies" / "pedagogy" / "lyceum-default.md").exists())
            self.assertEqual(resolve_policy(VaultConfig.load(root)).source, "builtin")
            self.assertTrue((root / "Learning" / "scripts" / "lyceum_cli.py").exists())
            for skill_name in ("lyceum-shape", "lyceum-learn", "lyceum-review"):
                self.assertTrue((root / ".claude" / "skills" / skill_name / "SKILL.md").exists())
                self.assertTrue((root / ".agent" / "skills" / skill_name / "SKILL.md").exists())
            self.assertTrue((root / ".obsidian" / "graph.json").exists())

            cfg = VaultConfig.load(root)
            self.assertEqual(cfg.schema_version, 1)
            cfg_md = (root / "Learning" / "Config.md").read_text(encoding="utf-8")
            self.assertNotIn("skills_dir:", cfg_md)  # derived automatically, zero boilerplate
            self.assertNotIn("roadmaps_dir:", cfg_md)
            graph = SkillGraph.load(cfg)
            self.assertEqual(graph.lint(), [])
            self.assertFalse(graph.is_ready("KV Cache"))
            self.assertEqual(graph.blocking_prereqs("KV Cache"), ["Attention Mechanism"])

            canvas = json.loads((root / "Learning" / "Study Map.canvas").read_text(encoding="utf-8"))
            file_nodes = [n for n in canvas["nodes"] if n["type"] == "file"]
            self.assertEqual(len(file_nodes), 2)
            self.assertEqual(len(canvas["edges"]), 1)

    def test_init_existing_preserves_zettelkasten_notes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Vault"
            notes = root / "Zettelkasten" / "Notes"
            notes.mkdir(parents=True)
            sample_note = notes / "Transformer Architecture.md"
            original_content = "# Transformer Architecture\n\nMy sacred evergreen note.\n"
            sample_note.write_text(original_content, encoding="utf-8")

            (root / ".obsidian").mkdir(parents=True, exist_ok=True)
            (root / ".obsidian" / "core-plugins.json").write_text('{"sync": true, "canvas": true}', encoding="utf-8")
            (root / ".obsidian" / "community-plugins.json").write_text('["dataview"]', encoding="utf-8")

            res = init_vault(root, mode="existing", install_skills=["claude"])
            self.assertEqual(res["notes_dir"], "Zettelkasten/Notes")
            self.assertEqual(sample_note.read_text(encoding="utf-8"), original_content)
            self.assertTrue(any(w["code"] == "obsidian_sync_check_other_types" for w in res["warnings"]))
            self.assertTrue((root / ".obsidian" / "plugins" / "lyceum" / "main.js").exists())
            comm_plugins = json.loads((root / ".obsidian" / "community-plugins.json").read_text(encoding="utf-8"))
            self.assertIn("dataview", comm_plugins)
            self.assertIn("lyceum", comm_plugins)
            self.assertTrue(any(c["id"] == "obsidian_plugin" and c["status"] == "ok" for c in res["setup_checklist"]))

            cfg = VaultConfig.load(root)
            create_skill(
                cfg,
                "Attention",
                domain="ML",
                notes=["Transformer Architecture"],
                sources=["https://arxiv.org/abs/1706.03762"],
                grounding="strict",
                subskills=["QKV math", "Causal mask"],
            )
            graph = SkillGraph.load(cfg)
            self.assertEqual(graph.lint(), [])

            # Stateless context packet pulls linked evergreen note, policy, and profile
            ctx = build_context(graph, "Attention")
            self.assertEqual(ctx["skill"]["grounding"], "strict")
            self.assertEqual(len(ctx["linked_notes"]), 1)
            self.assertIn("sacred evergreen note", ctx["linked_notes"][0]["content"])
            self.assertIn("Lyceum Default", ctx["pedagogy_instructions"])
            self.assertIn("Learner Profile", ctx["learner_profile"])

            # Mode override & --brief compactness
            ctx_rev_brief = build_context(graph, "Attention", mode="review", brief=True)
            self.assertEqual(ctx_rev_brief["policy"]["learning_policy"], "anki-recall")
            self.assertNotIn("pedagogy_instructions", ctx_rev_brief)
            self.assertNotIn("learner_profile", ctx_rev_brief)
            self.assertNotIn("content", ctx_rev_brief["linked_notes"][0])
            self.assertLess(len(json.dumps(ctx_rev_brief)), len(json.dumps(ctx)) // 2)

            # Atomic update & log via CLI
            for argv in (
                [
                    "--vault", str(root), "--json", "update", "Attention",
                    "--priority", "high",
                    "--deadline", "2027-02-01",
                    "--add-subskill", "FlashAttention tiling",
                    "--remove-subskill", "Causal mask",
                    "--goal", "Derive scaled dot-product and tiling memory math.",
                ],
                ["--vault", str(root), "--json", "log", "Attention", "Forgot 1/sqrt(d_k) variance proof", "--today", "2026-12-26"],
                ["--vault", str(root), "--json", "log", "Attention", "Confusing softmax axis", "--pitfall"],
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    self.assertEqual(cli_main(argv), 0)
                json.loads(buf.getvalue())

            updated = SkillGraph.load(cfg).skills["Attention"]
            self.assertEqual(updated.priority, "high")
            self.assertEqual(updated.deadline, dt.date(2027, 2, 1))
            self.assertEqual([s.name for s in updated.subskills], ["QKV math", "FlashAttention tiling"])
            self.assertIn("Derive scaled dot-product", updated.body)
            self.assertIn("**2026-12-26:** Forgot 1/sqrt(d_k) variance proof", updated.body)
            self.assertIn("- Confusing softmax axis", updated.body)
            self.assertNotIn("*(Curated misconceptions", updated.body)

            # Clear deadline atomically
            update_skill(SkillGraph.load(cfg), "Attention", deadline="none")
            self.assertIsNone(SkillGraph.load(cfg).skills["Attention"].deadline)


class TestSchedulersRevlogAndFire(unittest.TestCase):
    def test_earned_levels_policy_knobs_and_revlog(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_vault(root, mode="new", install_skills=[])
            cfg = VaultConfig.load(root)
            card = create_skill(cfg, "Options", domain="Quant", subskills=["Put-Call Parity", "Greeks"])
            today = dt.date(2026, 12, 26)

            pol = resolve_policy(cfg, card)
            self.assertEqual(pol.learning_policy, "lyceum-default")
            self.assertEqual(pol.best_for_levels, [0, 5])
            self.assertEqual(pol.params["max_attempts_before_explain"], 3)
            self.assertIn("explain after 3 failed attempts", pol.pedagogy_body)
            self.assertNotIn("{{max_attempts_before_explain}}", pol.pedagogy_body)

            # Original faithful Jane Street policy also resolves cleanly
            js_card = create_skill(cfg, "OrigJS", domain="General", learn_policy="jane-street-socratic")
            js_pol = resolve_policy(cfg, js_card)
            self.assertEqual(js_pol.learning_policy, "jane-street-socratic")
            self.assertIn("Jane Street Socratic (Original)", js_pol.pedagogy_body)

            # Verify another pedagogy renders {{param}} cleanly & keeps policy-local params
            anki_card = create_skill(cfg, "Vocab", domain="General", learn_policy="anki-recall", review_policy="anki-recall")
            anki_pol = resolve_policy(cfg, anki_card)
            self.assertEqual(anki_pol.best_for_levels, [2, 5])
            self.assertEqual(anki_pol.params["max_cards_per_burst"], 10)
            self.assertIn("up to 10 overdue skills", anki_pol.pedagogy_body)
            self.assertNotIn("{{max_cards_per_burst}}", anki_pol.pedagogy_body)
            self.assertIsNotNone(anki_pol.policy_hash)
            self.assertNotIn("devils_advocate", anki_pol.params)

            # 4-row stateless Evidence Contract:
            # prompted <= 2, unprompted <= 4, edge-case <= 5, declared <= 5
            r0 = record_attempt(card, cfg, level=2, evidence="prompted", today=today, subskill_name="Put-Call Parity")
            self.assertEqual(r0.new_level, 2)
            self.assertEqual(r0.evidence, "prompted")

            with self.assertRaises(ValueError):
                record_attempt(card, cfg, level=3, evidence="prompted", today=today, subskill_name="Put-Call Parity")

            # Unprompted check confirms or raises up to 4/5
            r_conf = record_attempt(card, cfg, level=3, evidence="unprompted", today=today, subskill_name="Put-Call Parity")
            self.assertEqual(r_conf.new_level, 3)
            r_prom = record_attempt(card, cfg, level=4, evidence="unprompted", today=today, subskill_name="Put-Call Parity")
            self.assertEqual(r_prom.new_level, 4)
            self.assertLess(card.mastery, 4)  # Greeks still 0

            # Level 5 requires edge-case (or declared)
            with self.assertRaises(ValueError):
                record_attempt(card, cfg, level=5, evidence="unprompted", today=today, subskill_name="Put-Call Parity")
            r_edge = record_attempt(card, cfg, level=5, evidence="edge-case", today=today, subskill_name="Put-Call Parity")
            self.assertEqual(r_edge.new_level, 5)
            self.assertEqual(r_edge.evidence, "edge-case")

            # Two consecutive misses demote by 1
            r_m1 = record_attempt(card, cfg, miss=True, today=today, subskill_name="Put-Call Parity")
            self.assertEqual(r_m1.new_level, 5)
            r_m2 = record_attempt(card, cfg, miss=True, today=today, subskill_name="Put-Call Parity")
            self.assertEqual(r_m2.new_level, 4)

            # Failing a spaced review drops level by 1 immediately
            r_fail = record_attempt(
                card, cfg, today=today + dt.timedelta(days=5), subskill_name="Put-Call Parity", rating="again", is_review=True
            )
            self.assertEqual(r_fail.new_level, 3)
            self.assertEqual(r_fail.review_interval, 1)

            # Verify append-only revlog + stats
            events = read_events(cfg.revlog_path, skill="Options")
            self.assertEqual(len(events), 7)
            self.assertEqual(events[0]["evidence"], "prompted")
            self.assertEqual(events[3]["evidence"], "edge-case")
            stats = compute_stats(cfg.revlog_path, today=today + dt.timedelta(days=5))
            self.assertEqual(stats["total_scored"], 7)
            self.assertEqual(stats["streak_days"], 1)
            self.assertEqual(stats["hardest_skills"][0]["skill"], "Options")

    def test_learn_review_lifecycle_and_learn_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_vault(root, mode="new", install_skills=[])
            cfg = VaultConfig.load(root)
            today = dt.date(2026, 12, 26)

            # Default vault is learn-only (opt-in spaced repetition): zero surprise Anki backlog
            default_card = create_skill(cfg, "OneOff", domain="CS", subskills=["Core"], target_level=4)
            self.assertEqual(default_card.review_policy, "none")
            record_attempt(default_card, cfg, level=2, evidence="prompted", today=today, subskill_name="Core")
            default_card.save()
            self.assertIsNone(default_card.next_review)
            status_in_prog = render_status_tree_ascii(
                SkillGraph.load(cfg), [default_card], today=today + dt.timedelta(days=3)
            )
            self.assertIn("▶ OneOff", status_in_prog)
            self.assertIn("last 3d ago", status_in_prog)
            self.assertNotIn("overdue", status_in_prog)

            record_attempt(default_card, cfg, level=4, evidence="unprompted", today=today, subskill_name="Core")
            default_card.save()
            self.assertEqual(default_card.active_phase, "complete")
            self.assertIsNone(default_card.next_review)
            q_future = build_due_queue(SkillGraph.load(cfg), today=today + dt.timedelta(days=30))
            self.assertNotIn("OneOff", [r["title"] for r in q_future["reviews_due"]])

            # Opt-in spaced review: Learn (lyceum-default) -> Retain (anki-recall) -> Repair (lyceum-default on miss)
            loop_card = create_skill(
                cfg, "LoopSkill", domain="CS", subskills=["Core"], target_level=4, review_policy="anki-recall"
            )
            self.assertEqual(loop_card.active_policy, "lyceum-default")
            self.assertEqual(loop_card.active_phase, "learn")
            record_attempt(loop_card, cfg, level=4, evidence="unprompted", today=today, subskill_name="Core")
            self.assertEqual(loop_card.active_policy, "anki-recall")
            self.assertEqual(loop_card.active_phase, "review")
            record_attempt(
                loop_card, cfg, today=today + dt.timedelta(days=2), subskill_name="Core", rating="again", is_review=True
            )
            self.assertEqual(loop_card.mastery, 3)
            self.assertEqual(loop_card.active_policy, "lyceum-default")
            self.assertEqual(loop_card.active_phase, "learn")

    def test_timeline_snapshot_tracks_learn_and_review_over_time(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_vault(root, mode="new", install_skills=[])
            cfg = VaultConfig.load(root)

            a = create_skill(
                cfg, "Attention", domain="ML", subskills=["QKV"], target_level=4, review_policy="anki-recall"
            )
            a.created = dt.date(2026, 12, 1)
            a.save()

            b = create_skill(cfg, "KV Cache", domain="ML", depends_on=["Attention"], subskills=["Mem"], target_level=4)
            b.created = dt.date(2026, 12, 10)
            b.save()

            # Dec 1: Attention placed at 2 (learn)
            record_attempt(a, cfg, level=2, evidence="prompted", today=dt.date(2026, 12, 1), subskill_name="QKV")
            a.save()
            # Dec 5: Attention reaches 4 (transitions to review phase)
            record_attempt(a, cfg, level=4, evidence="unprompted", today=dt.date(2026, 12, 5), subskill_name="QKV")
            a.save()
            # Dec 12: Attention fails spaced review -> drops back to 3 (learn phase); KV Cache starts at 1
            record_attempt(a, cfg, today=dt.date(2026, 12, 12), subskill_name="QKV", rating="again", is_review=True)
            a.save()
            record_attempt(b, cfg, level=1, evidence="prompted", today=dt.date(2026, 12, 12), subskill_name="Mem")
            b.save()

            graph = SkillGraph.load(cfg)

            snap_dec2 = snapshot_at(graph, cfg.revlog_path, as_of=dt.date(2026, 12, 2))
            self.assertEqual([n["id"] for n in snap_dec2["nodes"]], ["Attention"])
            self.assertEqual(snap_dec2["nodes"][0]["mastery"], 2)
            self.assertEqual(snap_dec2["nodes"][0]["phase"], "learn")

            snap_dec6 = snapshot_at(graph, cfg.revlog_path, as_of=dt.date(2026, 12, 6))
            self.assertEqual(snap_dec6["nodes"][0]["mastery"], 4)
            self.assertEqual(snap_dec6["nodes"][0]["phase"], "review")

            snap_dec12 = snapshot_at(graph, cfg.revlog_path, as_of=dt.date(2026, 12, 12))
            by_id = {n["id"]: n for n in snap_dec12["nodes"]}
            self.assertEqual(set(by_id), {"Attention", "KV Cache"})
            self.assertEqual(by_id["Attention"]["mastery"], 3)
            self.assertEqual(by_id["Attention"]["phase"], "learn")
            self.assertEqual(by_id["KV Cache"]["mastery"], 1)
            self.assertEqual(len(snap_dec12["edges"]), 1)

            # Verify CLI timeline --json
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(cli_main(["--vault", str(root), "--json", "timeline", "--as-of", "2026-12-06"]), 0)
            cli_snap = json.loads(buf.getvalue())
            self.assertEqual(cli_snap["node_count"], 1)
            self.assertEqual(cli_snap["nodes"][0]["mastery"], 4)

    def test_maintain_priority_and_scan_notes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_vault(root, mode="new", install_skills=[])
            cfg = VaultConfig.load(root)
            today = dt.date(2026, 12, 26)

            # Seed sample evergreen notes with tags, MOC, and backlinks
            (cfg.notes_path / "ML MOC.md").write_text(
                "---\ntype: moc\ntags: [ml, moc]\n---\n# ML\n- [[Backprop]]\n- [[Gradient Descent]]\n",
                encoding="utf-8",
            )
            (cfg.notes_path / "Backprop.md").write_text(
                "---\ntype: note\ntags: [ml]\n---\n# Backprop\nUses [[Gradient Descent]] and chain rule. " + ("x" * 200),
                encoding="utf-8",
            )
            (cfg.notes_path / "Gradient Descent.md").write_text(
                "---\ntype: note\ntags: [ml, optimization]\n---\n# GD\nStep opposite the gradient. " + ("y" * 200),
                encoding="utf-8",
            )

            # Maintain-only skill: excluded from ready_to_learn, included in reviews_due when due
            maint = create_skill(
                cfg,
                "Backprop",
                domain="ML",
                priority="maintain",
                notes=["Backprop"],
                subskills=["Chain rule"],
                target_level=4,
            )
            self.assertEqual(maint.active_phase, "maintain")
            self.assertEqual(maint.active_policy, "anki-recall")
            record_attempt(maint, cfg, level=3, evidence="unprompted", today=today, subskill_name="Chain rule")
            maint.save()

            graph = SkillGraph.load(cfg)
            q_today = build_due_queue(graph, today=today)
            self.assertNotIn("Backprop", [r["title"] for r in q_today["ready_to_learn"]])
            q_tomorrow = build_due_queue(graph, today=today + dt.timedelta(days=2))
            self.assertIn("Backprop", [r["title"] for r in q_tomorrow["reviews_due"]])

            # Deterministic scan-notes --summary & --query
            summary = scan_vault_notes(cfg, graph, summary=True, stale_days=0, today=today)
            self.assertEqual(summary["total_notes"], 3)
            self.assertEqual(summary["linked_notes_count"], 1)
            self.assertEqual(summary["mocs"][0]["title"], "ML MOC")
            self.assertEqual(summary["top_hubs"][0]["title"], "Gradient Descent")

            queried = scan_vault_notes(cfg, graph, query="backprop", today=today)
            self.assertEqual(queried["matched_count"], 1)
            self.assertEqual(queried["notes"][0]["linked_skills"], ["Backprop"])

    def test_arbitrary_depth_part_of_dag_and_umbrella_rollup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_vault(root, mode="new", install_skills=[])
            cfg = VaultConfig.load(root)
            today = dt.date(2026, 12, 26)

            # 4-level multi-parent DAG: Math -> Probability -> Information Theory -> KL Divergence (+ ML Losses)
            create_skill(cfg, "Mathematics", domain="Math")
            create_skill(cfg, "ML Losses", domain="ML")
            create_skill(cfg, "Probability", domain="Math", part_of=["Mathematics"])
            create_skill(cfg, "Information Theory", domain="Math", part_of=["Probability"])
            kl = create_skill(
                cfg,
                "KL Divergence",
                domain="ML",
                part_of=["Information Theory", "ML Losses"],
                subskills=["Forward vs Reverse KL"],
            )
            record_attempt(kl, cfg, level=4, evidence="unprompted", today=today, subskill_name="Forward vs Reverse KL")
            kl.save()

            graph = SkillGraph.load(cfg)
            self.assertEqual(graph.lint(), [])
            self.assertTrue(graph.is_umbrella("Mathematics"))
            self.assertTrue(graph.is_umbrella("Information Theory"))
            self.assertFalse(graph.is_umbrella("KL Divergence"))
            self.assertEqual(graph.effective_progress_pct("Mathematics"), 80)  # 4/5 = 80%
            self.assertIn("KL Divergence", graph.descendants("Mathematics"))
            self.assertIn("KL Divergence", graph.descendants("ML Losses"))

            # Agent-pilled pointer map: neighborhood nodes include paths and higher part_of ancestors
            ctx_kl = build_context(graph, "KL Divergence", mode="learn")
            self.assertTrue(all("path" in n for n in ctx_kl["neighborhood"]["part_of"]))
            anc_titles = {a["title"] for a in ctx_kl["neighborhood"]["ancestors"]}
            self.assertIn("Probability", anc_titles)
            self.assertIn("Mathematics", anc_titles)

            # Pure umbrella nodes are skipped by lyceum due; --under scopes to any branch
            q = build_due_queue(graph, today=today)
            ready_titles = [r["title"] for r in q["ready_to_learn"]]
            self.assertNotIn("Mathematics", ready_titles)
            self.assertNotIn("Information Theory", ready_titles)

            # Promote with --direction part wires part_of cleanly
            sub_parent = create_skill(cfg, "Softmax", domain="ML", part_of=["ML Losses"], subskills=["Log-Sum-Exp", "Temperature"])
            res = promote_subskill(SkillGraph.load(cfg), "Softmax", "Log-Sum-Exp", direction="part")
            self.assertEqual(res["promoted_skill"], "Log-Sum-Exp")
            g2 = SkillGraph.load(cfg)
            self.assertEqual(g2.parents["Log-Sum-Exp"], ["Softmax"])

            q_ml = build_due_queue(g2, today=today, under="ML Losses")
            self.assertIn("Log-Sum-Exp", [r["title"] for r in q_ml["ready_to_learn"]])

    def test_fsrs_fire_and_deadline_compression(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_vault(root, mode="new", scheduler="fsrs", install_skills=[])
            cfg = VaultConfig.load(root)
            self.assertEqual(cfg.scheduler, "fsrs")

            today = dt.date(2026, 12, 26)
            prereq = create_skill(cfg, "Attention", domain="ML", subskills=["QKV"], review_policy="anki-recall")
            child = create_skill(
                cfg,
                "KV Cache",
                domain="ML",
                depends_on=["Attention"],
                deadline="2027-01-05",
                subskills=["Memory math"],
                review_policy="anki-recall",
            )

            # Place prereq at 3/5 (sets initial FSRS stability & next_review)
            record_attempt(prereq, cfg, level=3, evidence="unprompted", today=today, subskill_name="QKV")
            prereq.save()
            self.assertIsNotNone(prereq.stability)
            prereq_due_before = prereq.next_review

            # Pass child with FSRS 'easy' -> deadline (Jan 5) compresses interval <= Jan 3 AND FIRe refreshes prereq!
            graph = SkillGraph.load(cfg)
            child_card = graph.skills["KV Cache"]
            out = record_attempt(
                child_card,
                cfg,
                today=today,
                subskill_name="Memory math",
                rating="easy",
                is_review=True,
                graph=graph,
            )
            child_card.save()

            self.assertEqual(out.scheduler, "fsrs")
            self.assertLessEqual(out.next_review, dt.date(2027, 1, 3))
            self.assertEqual(len(out.implicit_updates), 1)
            self.assertEqual(out.implicit_updates[0]["skill"], "Attention")

            # Reload prereq from disk and confirm FIRe extended its next_review
            refreshed = SkillGraph.load(cfg)
            self.assertGreater(refreshed.skills["Attention"].next_review, prereq_due_before)

            # Confirm FSRS stability drops on lapse ('again')
            s_before = child_card.stability
            out_fail = record_attempt(
                child_card,
                cfg,
                today=today + dt.timedelta(days=2),
                subskill_name="Memory math",
                rating="again",
                is_review=True,
            )
            self.assertLess(child_card.stability, s_before)
            self.assertEqual(out_fail.rating, "again")


class TestGraphRefactoringAndPacks(unittest.TestCase):
    def test_cycle_detection_and_related_links(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_vault(root, mode="new", install_skills=[])
            cfg = VaultConfig.load(root)
            create_skill(cfg, "A", domain="Math", depends_on=["B"])
            create_skill(cfg, "B", domain="Math", depends_on=["A"])
            create_skill(cfg, "C", domain="Philosophy", related=["A"])

            graph = SkillGraph.load(cfg)
            self.assertTrue(len(graph.find_cycles()) >= 1)
            self.assertIn("A", graph.related_skills["C"])
            self.assertIn("C", graph.related_skills["A"])

            mermaid = render_mermaid_dag(graph)
            self.assertIn("-.-", mermaid)
            canvas = render_canvas_dict(graph)
            self.assertTrue(any(e.get("label") == "related" for e in canvas["edges"]))

    def test_promote_merge_and_procedural_export_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "AuthorVault"
            init_vault(root, mode="new", install_skills=[])
            cfg = VaultConfig.load(root)

            base = create_skill(
                cfg,
                "KV Cache",
                domain="ML Systems",
                sources=["https://arxiv.org/abs/1706.03762", "Files/private.pdf"],
                subskills=["Memory math", "GQA tradeoffs"],
                priority="high",
            )
            record_attempt(base, cfg, level=4, evidence="unprompted", today=dt.date(2026, 12, 26), subskill_name="Memory math")
            base.body = base.body.replace(
                "<!-- tutor:log:end -->",
                "- **2026-12-26:** Private misconception.\n<!-- tutor:log:end -->",
            )
            base.save()

            # Promote "GQA tradeoffs" into its own child Skill Card
            graph = SkillGraph.load(cfg)
            pres = promote_subskill(graph, "KV Cache", "GQA tradeoffs", direction="child")
            self.assertEqual(pres["promoted_skill"], "GQA tradeoffs")

            # Add a downstream skill depending on GQA tradeoffs, then test merging GQA tradeoffs back into KV Cache
            create_skill(cfg, "PagedAttention", domain="ML Systems", depends_on=["GQA tradeoffs"])
            graph2 = SkillGraph.load(cfg)
            self.assertEqual(graph2.prereqs["PagedAttention"], ["GQA tradeoffs"])

            mres = merge_skills(graph2, "GQA tradeoffs", "KV Cache")
            self.assertIn("PagedAttention", mres["rewired_skills"])
            graph3 = SkillGraph.load(cfg)
            self.assertNotIn("GQA tradeoffs", graph3.skills)
            self.assertEqual(graph3.prereqs["PagedAttention"], ["KV Cache"])

            # Export procedural Learning Pack (progress + private misconceptions + local files stripped)
            pack_dir = Path(tmp) / "SharedPack"
            exp = export_pack(graph3, pack_dir, domain="ML Systems")
            self.assertEqual(set(exp["skills"]), {"KV Cache", "PagedAttention"})

            # Import into friend's vault
            friend_vault = Path(tmp) / "FriendVault"
            init_vault(friend_vault, mode="new", install_skills=[])
            friend_cfg = VaultConfig.load(friend_vault)
            imp = import_pack(friend_cfg, pack_dir)
            self.assertEqual(len(imp["imported"]), 2)

            friend_graph = SkillGraph.load(friend_cfg)
            friend_kv = friend_graph.skills["KV Cache"]
            self.assertEqual(friend_kv.mastery, 0)
            self.assertIsNone(friend_kv.last_tested)
            self.assertNotIn("Private misconception", friend_kv.body)
            self.assertEqual(friend_kv.sources, ["https://arxiv.org/abs/1706.03762"])

            # Verify CLI endpoints (--json & --vault work both BEFORE and AFTER subcommand)
            study_map = friend_cfg.study_map_path
            study_map.write_text(
                study_map.read_text(encoding="utf-8") + "\n## My Personal Note\nKeep me!\n",
                encoding="utf-8",
            )
            for argv in (
                ["--vault", str(friend_vault), "--json", "map"],
                ["context", "KV Cache", "--vault", str(friend_vault), "--json"],
                ["--vault", str(friend_vault), "due", "--today", "2026-12-26", "--json"],
                ["stats", "--json", "--vault", str(friend_vault)],
                ["--json", "policies", "--vault", str(friend_vault)],
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = cli_main(argv)
                self.assertEqual(rc, 0, f"CLI failed for {argv}")
                json.loads(buf.getvalue())

            updated_text = study_map.read_text(encoding="utf-8")
            self.assertIn("Keep me!", updated_text)
            self.assertIn(MAP_START, updated_text)
            self.assertIn(MAP_END, updated_text)
            self.assertIn("Skill: KV Cache", render_skill_ascii(friend_kv))

    def test_rich_pack_export_policies_notes_and_nondestructive_merge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            author = Path(tmp) / "Author"
            friend = Path(tmp) / "Friend"
            init_vault(author, mode="new", install_skills=[])
            init_vault(friend, mode="new", install_skills=[])
            acfg = VaultConfig.load(author)
            fcfg = VaultConfig.load(friend)

            # Author creates custom pedagogy policy + evergreen note + skill with Common Pitfalls
            (acfg.policies_path / "pedagogy" / "proof-drill.md").write_text(
                "---\npolicy_type: pedagogy\nname: proof-drill\n---\n# Proof Drill\n",
                encoding="utf-8",
            )
            (acfg.notes_path / "SVD Intuition.md").write_text("# SVD Intuition\n\nRotate, scale, rotate.\n", encoding="utf-8")
            sk = create_skill(
                acfg,
                "SVD",
                domain="Linear Algebra",
                notes=["SVD Intuition"],
                sources=["https://example.org/svd"],
                learn_policy="proof-drill",
                review_policy="none",
                subskills=["Geometric picture"],
            )
            sk.body = sk.body.replace(
                "*(Curated misconceptions & traps worth probing — preserved when sharing.)*",
                "- Confusing U and V^T order",
            )
            sk.save()

            # Export v1 pack with policies + notes
            pack_v1 = Path(tmp) / "PackV1"
            exp1 = export_pack(SkillGraph.load(acfg), pack_v1, seeds=["SVD"], include_policies=True, include_notes=True)
            self.assertEqual(len(exp1["policies"]), 1)
            self.assertEqual(len(exp1["notes"]), 1)

            # Friend imports v1 and earns level 3 on "Geometric picture"
            imp1 = import_pack(fcfg, pack_v1)
            self.assertEqual(len(imp1["policies"]), 1)
            self.assertEqual(len(imp1["notes"]), 1)
            self.assertTrue((fcfg.policies_path / "pedagogy" / "proof-drill.md").exists())
            self.assertTrue((fcfg.notes_path / "SVD Intuition.md").exists())

            fgraph = SkillGraph.load(fcfg)
            fsvd = fgraph.skills["SVD"]
            self.assertIn("Confusing U and V^T order", fsvd.body)
            record_attempt(fsvd, fcfg, level=3, evidence="unprompted", today=dt.date(2026, 12, 26), subskill_name="Geometric picture")
            fsvd.save()

            # Author updates curriculum (adds a second subskill + new source) and re-exports v2
            sk_refreshed = SkillGraph.load(acfg).skills["SVD"]
            sk_refreshed.subskills.append(type(sk_refreshed.subskills[0])(name="Low-rank approximation"))
            sk_refreshed.sources.append("https://example.org/eckart-young")
            sk_refreshed.save()
            pack_v2 = Path(tmp) / "PackV2"
            export_pack(SkillGraph.load(acfg), pack_v2, seeds=["SVD"])

            # Friend merges v2 -> gets new subskill & source WITHOUT losing level 3 on "Geometric picture"!
            imp2 = import_pack(fcfg, pack_v2, merge=True)
            self.assertEqual(len(imp2["merged"]), 1)
            fsvd_after = SkillGraph.load(fcfg).skills["SVD"]
            sub_map = {s.name: s.level for s in fsvd_after.subskills}
            self.assertEqual(sub_map["Geometric picture"], 3)
            self.assertEqual(sub_map["Low-rank approximation"], 0)
            self.assertIn("https://example.org/eckart-young", fsvd_after.sources)

    def test_write_guards_changelog_and_curation_lint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_vault(root, mode="new", install_skills=[])
            cfg = VaultConfig.load(root)

            a = create_skill(cfg, "Probability", domain="ML Foundations", reason="Seed math foundation")
            b = create_skill(cfg, "Information Theory", domain="ml foundations", depends_on=["Probability"], part_of=["Probability"])
            # Case-insensitive domain normalization reuses canonical domain spelling
            self.assertEqual(b.domain, "ML Foundations")

            # Fail-fast cycle guard rejects adding Probability depends_on Information Theory
            with self.assertRaises(ValueError) as ctx_cyc:
                update_skill(SkillGraph.load(cfg), "Probability", add_deps=["Information Theory"])
            self.assertIn("cycle", str(ctx_cyc.exception).lower())

            # Fail-fast cycle guard rejects adding Probability part_of Information Theory
            with self.assertRaises(ValueError) as ctx_pcyc:
                update_skill(SkillGraph.load(cfg), "Probability", add_parents=["Information Theory"])
            self.assertIn("cycle", str(ctx_pcyc.exception).lower())

            # Fail-fast typo guard rejects nonexistent target with close-match suggestion
            with self.assertRaises(ValueError) as ctx_typo:
                update_skill(SkillGraph.load(cfg), "Information Theory", add_deps=["Probabilty"])
            self.assertIn("Probability", str(ctx_typo.exception))

            # Valid update with --reason appends to Learning/Changelog.md (not events.jsonl)
            create_skill(
                cfg,
                "KL Divergence",
                domain="ML Foundations",
                depends_on=["Probability", "Information Theory"],
                subskills=[f"Check {i}" for i in range(8)],
            )
            update_skill(
                SkillGraph.load(cfg),
                "KL Divergence",
                add_parents=["Information Theory"],
                reason="Belongs under Information Theory umbrella",
            )
            changelog = (cfg.vault_root / cfg.learning_dir / "Changelog.md").read_text(encoding="utf-8")
            self.assertIn("Seed math foundation", changelog)
            self.assertIn("Belongs under Information Theory umbrella", changelog)
            self.assertEqual(read_events(cfg.revlog_path), [])

            # Curation-hygiene lint detects >7 subskills bloat & redundant transitive prerequisite
            issues = SkillGraph.load(cfg).lint()
            messages = [i.message for i in issues]
            self.assertTrue(any(">7" in m for m in messages), messages)
            self.assertTrue(any("Redundant transitive prerequisite" in m for m in messages), messages)

    def test_global_default_vault_and_inline_local_sources(self) -> None:
        import os
        from lyceum.cli import _find_vault_root
        from lyceum.vault_ops import _install_agent_skills, save_global_config

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "MyVault"
            outside_repo = Path(tmp) / "learning-pt"
            fake_home = Path(tmp) / "fake_home"
            gcfg_file = Path(tmp) / "global_config.json"
            outside_repo.mkdir()
            fake_home.mkdir()

            init_vault(root, mode="new", install_skills=[])
            cfg = VaultConfig.load(root)

            # Local Markdown source note + external URL source
            (cfg.notes_path / "GRPO Paper Clip.md").write_text(
                "# DeepSeekMath GRPO\n\nSection 4.1 drops the value critic via group normalization.\n",
                encoding="utf-8",
            )
            create_skill(
                cfg,
                "GRPO",
                domain="Post-Training",
                sources=["[[GRPO Paper Clip]]", "https://arxiv.org/abs/2402.03300"],
                grounding="strict",
                subskills=["Group relative advantage (Section 4.1)"],
            )

            ctx = build_context(SkillGraph.load(cfg), "GRPO", mode="learn")
            src_by_kind = {s["kind"]: s for s in ctx["loaded_sources"]}
            self.assertIn("text", src_by_kind)
            self.assertIn("drops the value critic", src_by_kind["text"]["content"])
            self.assertIn("url", src_by_kind)
            self.assertIn("sandbox_dir", ctx)

            # Global default vault resolves cleanly even when CWD is an unrelated coding repo
            old_env = os.environ.get("LYCEUM_CONFIG")
            old_cwd = Path.cwd()
            try:
                os.environ["LYCEUM_CONFIG"] = str(gcfg_file)
                save_global_config({"default_vault": str(root), "sandbox_dir": str(Path(tmp) / "sb")})
                os.chdir(outside_repo)
                self.assertEqual(_find_vault_root(None), root.resolve())
            finally:
                os.chdir(old_cwd)
                if old_env is None:
                    os.environ.pop("LYCEUM_CONFIG", None)
                else:
                    os.environ["LYCEUM_CONFIG"] = old_env

            # Global skill install writes to both ~/.claude/skills and ~/.gemini/config/skills
            installed = _install_agent_skills(root, ["global"], home_dir=fake_home)
            self.assertTrue((fake_home / ".claude" / "skills" / "lyceum-learn" / "SKILL.md").exists())
            self.assertTrue((fake_home / ".gemini" / "config" / "skills" / "lyceum-learn" / "SKILL.md").exists())
            self.assertGreaterEqual(len(installed), 6)

    def test_stage1_sharing_single_file_flat_gist_and_git_sync_packs(self) -> None:
        import os
        import subprocess
        from lyceum.models import Subskill
        from lyceum.packs import load_subscribed_packs, share_pack, sync_packs

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            author = t / "Author"
            friend = t / "Friend"
            cache = t / "cache"
            remote_bare = t / "cph-pack.git"
            work_repo = t / "cph-work"

            init_vault(author, mode="new", install_skills=[])
            init_vault(friend, mode="new", install_skills=[])
            acfg = VaultConfig.load(author)
            fcfg = VaultConfig.load(friend)

            # Author builds a CPH branch with Study Guide, Common Pitfalls, AND private Working Notes
            create_skill(acfg, "Competitive Programming", domain="CP")
            dp = create_skill(
                acfg,
                "Dynamic Programming",
                domain="CP",
                part_of=["Competitive Programming"],
                sources=["https://cses.fi/book/book.pdf"],
                grounding="guided",
                subskills=["State transitions", "Knapsack"],
                goal="Solve standard DP problems cold.",
            )
            dp.body = (
                dp.body.replace(
                    "## Common Pitfalls",
                    "## Study Guide\nDraw the state transition DAG by hand before coding.\n\n## Common Pitfalls",
                )
                .replace(
                    "*(Curated misconceptions & traps worth probing — preserved when sharing.)*",
                    "- Confusing coin combinations order vs unordered loops",
                )
                + "My super secret personal scratch note that must NEVER leak.\n"
            )
            dp.save()
            create_skill(
                acfg,
                "Bitmask DP",
                domain="CP",
                part_of=["Competitive Programming"],
                depends_on=["Dynamic Programming"],
                subskills=["Subset iteration"],
            )

            # 1. Single-file share strips private Working Notes, keeps Study Guide & Common Pitfalls, imports cleanly
            share_md = t / "bitmask-share.md"
            sres = share_pack(SkillGraph.load(acfg), seeds=["Bitmask DP"], out_file=share_md)
            self.assertEqual(set(sres["skills"]), {"Dynamic Programming", "Bitmask DP"})
            shared_text = share_md.read_text(encoding="utf-8")
            self.assertIn("Draw the state transition DAG", shared_text)
            self.assertIn("Confusing coin combinations", shared_text)
            self.assertNotIn("super secret personal scratch note", shared_text)

            # 2. Flat-Gist export layout (00-README.md + flat files + bundled note-*.md) imports cleanly
            (acfg.notes_path / "DP Intuition.md").write_text("# DP Intuition\n\nThink in DAGs.\n", encoding="utf-8")
            dp_with_note = SkillGraph.load(acfg).skills["Dynamic Programming"]
            dp_with_note.notes.append("[[DP Intuition]]")
            dp_with_note.save()
            flat_dir = t / "flat-gist"
            fexp = export_pack(
                SkillGraph.load(acfg),
                flat_dir,
                under="Competitive Programming",
                flat=True,
                include_notes=True,
            )
            self.assertTrue((flat_dir / "00-README.md").exists())
            self.assertTrue((flat_dir / "note-DP Intuition.md").exists())
            self.assertIn("```mermaid", (flat_dir / "00-README.md").read_text(encoding="utf-8"))
            self.assertEqual(len(fexp["skills"]), 3)
            self.assertEqual(len(fexp["notes"]), 1)

            flat_friend = t / "FlatFriend"
            init_vault(flat_friend, mode="new", install_skills=[])
            ffcfg = VaultConfig.load(flat_friend)
            fimp = import_pack(ffcfg, flat_dir)
            self.assertEqual(len(fimp["notes"]), 1)
            self.assertTrue((ffcfg.notes_path / "DP Intuition.md").exists())

            # 3. GitHub-style Git repo publish -> friend imports -> author pushes v2 -> friend runs sync-packs
            subprocess.run(["git", "init", "--bare", str(remote_bare)], check=True, capture_output=True)
            subprocess.run(["git", "clone", str(remote_bare), str(work_repo)], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(work_repo), "config", "user.email", "test@lyceum.dev"], check=True)
            subprocess.run(["git", "-C", str(work_repo), "config", "user.name", "Lyceum Test"], check=True)

            export_pack(SkillGraph.load(acfg), work_repo, under="Competitive Programming", pack_name="CPH")
            self.assertTrue((work_repo / "README.md").exists())
            subprocess.run(["git", "-C", str(work_repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(work_repo), "commit", "-m", "v1"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(work_repo), "push", "origin", "HEAD"], check=True, capture_output=True)

            old_cache = os.environ.get("LYCEUM_CACHE")
            try:
                os.environ["LYCEUM_CACHE"] = str(cache)
                imp = import_pack(fcfg, f"file://{remote_bare}")
                self.assertEqual(len(imp["imported"]), 3)
                # Zero .git inside friend's Obsidian vault!
                self.assertFalse((friend / ".git").exists())
                self.assertFalse((friend / "Learning" / ".git").exists())
                self.assertEqual(len(load_subscribed_packs(fcfg)), 1)

                # Friend studies Dynamic Programming (earns level 3, adds personal note & working notes)
                f_dp = SkillGraph.load(fcfg).skills["Dynamic Programming"]
                record_attempt(f_dp, fcfg, level=3, evidence="unprompted", today=dt.date(2026, 12, 29), subskill_name="State transitions")
                f_dp.notes.append("[[My Personal DP Note]]")
                f_dp.body += "Friend private note must survive sync-packs.\n"
                f_dp.save()

                # Author pushes v2 with a new subskill + new pitfall + new skill "Tree DP"
                a_dp = SkillGraph.load(acfg).skills["Dynamic Programming"]
                a_dp.subskills.append(Subskill(name="LIS O(n log n)"))
                a_dp.body = a_dp.body.replace(
                    "- Confusing coin combinations order vs unordered loops",
                    "- Confusing coin combinations order vs unordered loops\n- Forgetting base case for empty set",
                )
                a_dp.save()
                create_skill(acfg, "Tree DP", domain="CP", part_of=["Competitive Programming"], depends_on=["Dynamic Programming"])
                export_pack(SkillGraph.load(acfg), work_repo, under="Competitive Programming", pack_name="CPH")
                subprocess.run(["git", "-C", str(work_repo), "add", "."], check=True)
                subprocess.run(["git", "-C", str(work_repo), "commit", "-m", "v2"], check=True, capture_output=True)
                subprocess.run(["git", "-C", str(work_repo), "push", "origin", "HEAD"], check=True, capture_output=True)

                # Friend runs sync-packs -> gets Tree DP, new subskill, new pitfall WITHOUT losing personal progress/notes!
                sres = sync_packs(fcfg)
                self.assertEqual(len(sres["synced"]), 1)
                self.assertEqual(sres["errors"], [])

                g_after = SkillGraph.load(fcfg)
                self.assertIn("Tree DP", g_after.skills)
                dp_after = g_after.skills["Dynamic Programming"]
                sub_levels = {s.name: s.level for s in dp_after.subskills}
                self.assertEqual(sub_levels["State transitions"], 3)
                self.assertEqual(sub_levels["LIS O(n log n)"], 0)
                self.assertIn("[[My Personal DP Note]]", dp_after.notes)
                self.assertIn("Friend private note must survive sync-packs.", dp_after.body)
                self.assertIn("Forgetting base case for empty set", dp_after.body)

                # Second sync-packs is a no-op (up_to_date)
                sres2 = sync_packs(fcfg)
                self.assertEqual(sres2["synced"], [])
                self.assertEqual(sres2["up_to_date"], ["CPH"])

                # 4. Standalone learning policy share -> import into friend vault (zero forking)
                custom_pol = acfg.policies_path / "pedagogy" / "feynman-drill.md"
                custom_pol.write_text(
                    "---\npolicy_type: pedagogy\nname: feynman-drill\n---\n# Feynman Drill\nTeach it simply.\n",
                    encoding="utf-8",
                )
                pol_file = t / "feynman-drill.md"
                pshr = share_pack(SkillGraph.load(acfg), policy="feynman-drill", out_file=pol_file)
                self.assertEqual(pshr["kind"], "policy")
                pimp = import_pack(fcfg, pol_file)
                self.assertEqual(len(pimp["policies"]), 1)
                self.assertTrue((fcfg.policies_path / "pedagogy" / "feynman-drill.md").exists())
            finally:
                if old_cache is None:
                    os.environ.pop("LYCEUM_CACHE", None)
                else:
                    os.environ["LYCEUM_CACHE"] = old_cache

    def test_ascii_status_around_and_dag_visuals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Vault"
            init_vault(root, mode="new", with_example=True, install_skills=[], vendor_script=False)
            cfg = VaultConfig.load(root)
            create_skill(
                cfg,
                "FlashAttention",
                domain="ML Systems",
                depends_on=["KV Cache"],
                related=["Attention Mechanism"],
            )
            graph = SkillGraph.load(cfg)

            status_txt = render_status_tree_ascii(graph, list(graph.skills.values()), today=dt.date(2026, 6, 1))
            self.assertIn("▶ Attention Mechanism", status_txt)
            self.assertIn("· KV Cache", status_txt)
            self.assertIn("! due   ▶ ready   ✓ mastered   · locked/parked", status_txt)

            around_txt = render_ascii_around(graph, "KV Cache", today=dt.date(2026, 6, 1))
            self.assertIn("Prerequisites:", around_txt)
            self.assertIn("Attention Mechanism", around_txt)
            self.assertIn("╔══", around_txt)
            self.assertIn("Unlocks:", around_txt)
            self.assertIn("FlashAttention", around_txt)

            dag_txt = render_ascii_dag(graph, domain="ML Systems", today=dt.date(2026, 6, 1))
            self.assertIn("Foundations", dag_txt)
            self.assertIn("Layer 1", dag_txt)
            self.assertIn("! due   ▶ ready   ✓ mastered   · locked/parked", dag_txt)

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(["map", "--around", "KV Cache", "--vault", str(root)])
            self.assertEqual(rc, 0)
            self.assertIn("FlashAttention", buf.getvalue())

    def test_prefs_registry_setup_walkthrough_and_atomic_updates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Vault"
            init_res = init_vault(root, mode="new", install_skills=[], vendor_script=False)
            checklist_by_id = {c["id"]: c for c in init_res["setup_checklist"]}
            self.assertIn("preferences_and_profile", checklist_by_id)
            setup_keys = [p["key"] for p in checklist_by_id["preferences_and_profile"]["setup_preferences"]]
            self.assertEqual(setup_keys, ["review_policy", "scheduler", "learn_policy"])

            # Drop a custom learn policy with role/description/{{param}} -> auto-discovered by lyceum prefs!
            cfg0 = VaultConfig.load(root)
            (cfg0.policies_path / "pedagogy" / "feynman-drill.md").write_text(
                "---\n"
                "policy_type: pedagogy\n"
                "name: feynman-drill\n"
                "role: learn\n"
                'description: "Explain simply, then probe gaps"\n'
                "params:\n"
                "  max_attempts_before_explain: 2\n"
                "---\n"
                "# Feynman Drill\nExplain after {{max_attempts_before_explain}} misses.\n",
                encoding="utf-8",
            )

            # Inspect via CLI (--setup --json)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(["prefs", "--setup", "--json", "--vault", str(root)])
            self.assertEqual(rc, 0)
            data = json.loads(buf.getvalue())
            by_key = {p["key"]: p for p in data["preferences"]}
            self.assertEqual(by_key["review_policy"]["value"], "none")
            self.assertEqual(by_key["learn_policy"]["value"], "lyceum-default")
            learn_opts = {o["value"]: o["description"] for o in by_key["learn_policy"]["options"]}
            self.assertEqual(learn_opts["feynman-drill"], "Explain simply, then probe gaps")
            self.assertNotIn("anki-recall", learn_opts)  # role: review stays out of learn_policy
            rev_opts = {o["value"] for o in by_key["review_policy"]["options"]}
            self.assertNotIn("feynman-drill", rev_opts)  # role: learn stays out of review_policy

            # Atomically set config + profile prefs + background + override (including default_* alias)
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = cli_main(
                    [
                        "prefs",
                        "--vault",
                        str(root),
                        "--set",
                        "default_review_policy=anki-recall",
                        "--set",
                        "scheduler=fsrs",
                        "--set",
                        "learn_policy=feynman-drill",
                        "--set",
                        "grounding=strict",
                        "--strong",
                        "C++, algorithms",
                        "--building",
                        "LLM systems",
                        "--override",
                        "ML: interactive_coding=proactive",
                        "--json",
                    ]
                )
            self.assertEqual(rc2, 0)

            cfg = VaultConfig.load(root)
            self.assertEqual(cfg.default_review_policy, "anki-recall")
            self.assertEqual(cfg.scheduler, "fsrs")
            self.assertEqual(cfg.default_learn_policy, "feynman-drill")
            self.assertEqual(cfg.default_grounding, "strict")
            pol = resolve_policy(cfg)
            self.assertIn("Explain after 2 misses.", pol.pedagogy_body)
            self.assertIsNotNone(pol.policy_hash)

            # Policy hash is logged into events.jsonl for empirical version tracking
            c = create_skill(cfg, "Vectors", domain="Math", subskills=["Dot product"])
            record_attempt(c, cfg, level=2, evidence="prompted", today=dt.date(2026, 6, 1), subskill_name="Dot product")
            ev = read_events(cfg.revlog_path, skill="Vectors")[-1]
            self.assertEqual(ev["policy"], "feynman-drill")
            self.assertEqual(ev["policy_hash"], pol.policy_hash)

            ptxt = cfg.learner_profile_path.read_text(encoding="utf-8")
            self.assertIn("- **`grounding`:** `strict`", ptxt)
            self.assertIn("C++, algorithms", ptxt)
            self.assertIn("LLM systems", ptxt)
            self.assertIn("ML: interactive_coding=proactive", ptxt)

            # Invalid value fails fast cleanly
            buf_err = io.StringIO()
            with redirect_stdout(buf_err):
                rc_bad = cli_main(["prefs", "--vault", str(root), "--set", "scheduler=bogus"])
            self.assertEqual(rc_bad, 1)

    def test_evidence_ledger_fast_gist_review_cli_and_policy_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_vault(root, mode="new", install_skills=[])
            cfg = VaultConfig.load(root)
            today = dt.date(2026, 12, 31)

            # 1. Built-in fast-gist policy resolves live from package, renders, and surfaces in context & policies
            self.assertFalse((root / "Learning" / "policies" / "pedagogy" / "fast-gist.md").exists())
            card = create_skill(
                cfg,
                "Storage Engines",
                domain="Databases",
                target_level=2,
                learn_policy="fast-gist",
                subskills=["Disk vs RAM", "B+Trees vs LSM"],
            )
            graph = SkillGraph.load(cfg)
            self.assertEqual(graph.lint(), [])

            pol = resolve_policy(cfg, card)
            self.assertEqual(pol.learning_policy, "fast-gist")
            self.assertEqual(pol.best_for_levels, [0, 2])
            self.assertIn("~15 minutes per skill card", pol.pedagogy_body)
            self.assertNotIn("{{target_minutes_per_card}}", pol.pedagogy_body)

            ctx = build_context(graph, "Storage Engines")
            avail_names = {p["name"] for p in ctx["available_policies"]}
            self.assertTrue({"fast-gist", "lyceum-default", "jane-street-socratic", "anki-recall"}.issubset(avail_names))
            self.assertEqual(
                ctx["evidence_contract"]["evidence_max_level"],
                {"prompted": 2, "unprompted": 4, "edge-case": 5, "declared": 5},
            )

            # 2. Fast-gist flow via CLI `lyceum record --level 2 --evidence prompted` -> status 'complete' (NOT 'mastered')
            for sub_name in ("Disk vs RAM", "B+Trees vs LSM"):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = cli_main(
                        [
                            "record",
                            "Storage Engines",
                            "--vault",
                            str(root),
                            "--subskill",
                            sub_name,
                            "--level",
                            "2",
                            "--evidence",
                            "prompted",
                            "--today",
                            today.isoformat(),
                        ]
                    )
                self.assertEqual(rc, 0)

            card = SkillGraph.load(cfg).skills["Storage Engines"]
            self.assertEqual(card.mastery, 2)
            self.assertEqual(card.status, "complete")

            ascii_card = render_skill_ascii(card)
            self.assertIn("style: fast-gist · goal: 2/5 (gist) · status: complete", ascii_card)
            tree_txt = render_status_tree_ascii(SkillGraph.load(cfg), list(SkillGraph.load(cfg).skills.values()), today=today)
            self.assertIn("complete (2/5)", tree_txt)

            # 3. Fluid depth on demand: unprompted checks climb past L2 even on a fast-gist card
            r_deep = record_attempt(card, cfg, level=4, evidence="unprompted", today=today, subskill_name="B+Trees vs LSM")
            self.assertEqual(r_deep.new_level, 4)
            self.assertEqual(r_deep.evidence, "unprompted")

            # 4. Evidence Contract enforcement: prompted >2 and unprompted == 5 rejected
            with self.assertRaises(ValueError):
                record_attempt(card, cfg, level=3, evidence="prompted", today=today, subskill_name="Disk vs RAM")
            with self.assertRaises(ValueError):
                record_attempt(card, cfg, level=5, evidence="unprompted", today=today, subskill_name="Disk vs RAM")

            # 5. User-declared metadata via `--evidence declared`, kept out of `lyceum status` text, cleared on real check
            buf_decl = io.StringIO()
            with redirect_stdout(buf_decl):
                rc_d = cli_main(
                    [
                        "record",
                        "Storage Engines",
                        "--vault",
                        str(root),
                        "--subskill",
                        "B+Trees vs LSM",
                        "--level",
                        "5",
                        "--evidence",
                        "declared",
                        "--today",
                        today.isoformat(),
                    ]
                )
            self.assertEqual(rc_d, 0)
            self.assertIn("User-declared", buf_decl.getvalue())
            self.assertNotIn("includes user-declared", buf_decl.getvalue())

            reloaded = SkillGraph.load(cfg).skills["Storage Engines"]
            b_sub = next(s for s in reloaded.subskills if s.name == "B+Trees vs LSM")
            self.assertTrue(b_sub.declared)
            ev_decl = read_events(cfg.revlog_path, skill="Storage Engines")[-1]
            self.assertEqual(ev_decl["kind"], "user_declared")
            self.assertEqual(ev_decl["evidence"], "declared")
            self.assertEqual(ev_decl["result"], "declared")

            # Real edge-case check clears declared metadata cleanly
            record_attempt(reloaded, cfg, level=5, evidence="edge-case", today=today, subskill_name="B+Trees vs LSM")
            reloaded.save()
            b_sub_verified = next(s for s in SkillGraph.load(cfg).skills["Storage Engines"].subskills if s.name == "B+Trees vs LSM")
            self.assertFalse(b_sub_verified.declared)
            self.assertNotIn("declared:", reloaded.path.read_text(encoding="utf-8"))

            # 6. Dedicated `lyceum review <skill> --rating ...` CLI command
            buf_rev = io.StringIO()
            with redirect_stdout(buf_rev):
                rc_rev = cli_main(
                    [
                        "review",
                        "Storage Engines",
                        "--vault",
                        str(root),
                        "--subskill",
                        "B+Trees vs LSM",
                        "--rating",
                        "again",
                        "--today",
                        today.isoformat(),
                    ]
                )
            self.assertEqual(rc_rev, 0)
            self.assertEqual(
                next(s for s in SkillGraph.load(cfg).skills["Storage Engines"].subskills if s.name == "B+Trees vs LSM").level,
                4,
            )

            # 7. CLI `lyceum policy new` (fork + set-default) & `lyceum policies` output & policy lint
            buf_p = io.StringIO()
            with redirect_stdout(buf_p):
                rc_p = cli_main(
                    [
                        "policy",
                        "new",
                        "feynman-sprint",
                        "--vault",
                        str(root),
                        "--from",
                        "fast-gist",
                        "--description",
                        "Teach-back sprint with sharp tradeoff probes",
                        "--levels",
                        "0-3",
                        "--set-default",
                        "--json",
                    ]
                )
            self.assertEqual(rc_p, 0)
            p_res = json.loads(buf_p.getvalue())
            self.assertEqual(p_res["name"], "feynman-sprint")
            self.assertEqual(p_res["best_for_levels"], [0, 3])
            self.assertEqual(VaultConfig.load(root).default_learn_policy, "feynman-sprint")

            buf_list = io.StringIO()
            with redirect_stdout(buf_list):
                rc_list = cli_main(["policies", "--vault", str(root)])
            self.assertEqual(rc_list, 0)
            self.assertIn("feynman-sprint", buf_list.getvalue())
            self.assertIn("Teach-back sprint with sharp tradeoff probes", buf_list.getvalue())

            # Policy lint catches invalid role and unresolved {{param}}
            bad_pol = root / "Learning" / "policies" / "pedagogy" / "broken-style.md"
            bad_pol.write_text(
                "---\npolicy_type: pedagogy\nname: broken-style\nrole: invalid\nbest_for_levels: [4, 2]\n---\nUse {{missing_knob}}.\n",
                encoding="utf-8",
            )
            lint_msgs = [i.message for i in SkillGraph.load(VaultConfig.load(root)).lint()]
            self.assertTrue(any("Invalid role" in m for m in lint_msgs))
            self.assertTrue(any("Invalid best_for_levels" in m for m in lint_msgs))
            self.assertTrue(any("missing_knob" in m for m in lint_msgs))

    def test_layered_policies_policy_show_upgrade_and_auto_sync(self) -> None:
        import os

        with tempfile.TemporaryDirectory() as tmp:
            base_tmp = Path(tmp).resolve()
            root = base_tmp / "Vault"
            fake_home = base_tmp / "Home"
            fake_cfg = base_tmp / "global_config.json"
            init_vault(root, mode="new", install_skills=["claude"], install_plugin=True)
            cfg = VaultConfig.load(root)

            # 1. `lyceum policy show` reads built-in policy cleanly; vault file overrides it
            buf_show = io.StringIO()
            with redirect_stdout(buf_show):
                rc_show = cli_main(["policy", "show", "fast-gist", "--vault", str(root), "--json"])
            self.assertEqual(rc_show, 0)
            show_data = json.loads(buf_show.getvalue())
            self.assertEqual(show_data["source"], "builtin")
            self.assertIn("~15 minutes per skill card", show_data["rendered_body"])

            # Vault override shadows built-in cleanly; custom policy stays untouched
            override_path = cfg.policies_path / "pedagogy" / "fast-gist.md"
            override_path.write_text(
                "---\npolicy_type: pedagogy\nname: fast-gist\nrole: learn\ndescription: Custom override\nbest_for_levels: [0, 2]\n---\n# Custom Fast Gist\n",
                encoding="utf-8",
            )
            custom_path = cfg.policies_path / "pedagogy" / "my-custom.md"
            custom_path.write_text(
                "---\npolicy_type: pedagogy\nname: my-custom\nrole: learn\ndescription: Keep me\nbest_for_levels: [0, 5]\n---\n# Keep\n",
                encoding="utf-8",
            )
            self.assertEqual(resolve_policy(cfg, override="fast-gist").source, "vault")

            # 2. Simulate outdated installed skill (vault + global) and outdated Obsidian plugin
            vault_skill = root / ".claude" / "skills" / "lyceum-learn" / "SKILL.md"
            vault_skill.write_text("OLD VAULT SKILL", encoding="utf-8")
            global_skill = fake_home / ".claude" / "skills" / "lyceum-learn" / "SKILL.md"
            global_skill.parent.mkdir(parents=True, exist_ok=True)
            global_skill.write_text("OLD GLOBAL SKILL", encoding="utf-8")
            plugin_js = root / ".obsidian" / "plugins" / "lyceum" / "main.js"
            plugin_js.write_text("OLD PLUGIN", encoding="utf-8")

            # Dry-run check detects outdated skills, plugin, and shadowed built-in
            chk = sync_installed_assets(root, home_dir=fake_home, include_global=True, dry_run=True)
            self.assertFalse(chk["up_to_date"])
            self.assertIn(str(vault_skill), chk["updated_skills"])
            self.assertIn(str(global_skill), chk["updated_skills"])
            self.assertIn(str(plugin_js), chk["updated_plugin"])
            self.assertIn(str(override_path), chk["shadowed_builtins"])
            self.assertNotIn(str(custom_path), chk["shadowed_builtins"])
            # Uninstalled target (.agent/) must NOT be created
            self.assertFalse((root / ".agent" / "skills" / "lyceum-learn" / "SKILL.md").exists())

            # 3. Auto-sync silently heals skills & plugin once when synced_assets_hash is stale
            prev_env = os.environ.get("LYCEUM_CONFIG")
            try:
                os.environ["LYCEUM_CONFIG"] = str(fake_cfg)
                fake_cfg.write_text(
                    json.dumps({"default_vault": str(root), "synced_assets_hash": "oldhash"}),
                    encoding="utf-8",
                )
                synced = auto_sync_if_needed(root, explicit_vault=False, home_dir=fake_home)
                self.assertIsNotNone(synced)
                self.assertNotEqual(vault_skill.read_text(encoding="utf-8"), "OLD VAULT SKILL")
                self.assertNotEqual(global_skill.read_text(encoding="utf-8"), "OLD GLOBAL SKILL")
                self.assertNotEqual(plugin_js.read_text(encoding="utf-8"), "OLD PLUGIN")
                self.assertFalse((root / ".agent" / "skills" / "lyceum-learn" / "SKILL.md").exists())

                # Second run is a fast no-op
                self.assertIsNone(auto_sync_if_needed(root, explicit_vault=False, home_dir=fake_home))

                # 4. `lyceum upgrade --sync-only --refresh-policies` prunes shadowed built-in but preserves custom policy
                buf_upg = io.StringIO()
                with redirect_stdout(buf_upg):
                    rc_u = cli_main(["upgrade", "--vault", str(root), "--sync-only", "--refresh-policies", "--json"])
                self.assertEqual(rc_u, 0)
                upg_data = json.loads(buf_upg.getvalue())
                self.assertIn(str(override_path), upg_data["sync"]["pruned_builtins"])
                self.assertFalse(override_path.exists())
                self.assertTrue(custom_path.exists())
                self.assertEqual(resolve_policy(cfg, override="fast-gist").source, "builtin")
            finally:
                if prev_env is None:
                    os.environ.pop("LYCEUM_CONFIG", None)
                else:
                    os.environ["LYCEUM_CONFIG"] = prev_env


if __name__ == "__main__":
    unittest.main()
