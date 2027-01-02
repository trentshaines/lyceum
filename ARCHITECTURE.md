# Lyceum Architecture & Design Principles

Lyceum is a small deterministic kernel plus plain Markdown skills and policies that turn any AI agent into a persistent personal school. This document defines the core philosophy, primitives, and modularity boundaries so contributors, custom policies, and agents pull in the same direction.

---

## 1. Core Principles

1. **Filesystem-native & human-owned**
   Every piece of state lives as plain Markdown (YAML frontmatter + readable prose) or append-only JSONL inside the user's vault. No hidden database, no proprietary cloud format, and no `.git/` nested inside synced Obsidian vaults (remote pack repos are cached in `~/.cache/lyceum/packs/`).
2. **User-owned agent, not a walled-garden app**
   Lyceum never wraps an LLM behind a black-box UI or hijacks normal work. Your existing agent stays in control and calls atomic CLI commands (`lyceum` / `lyc`) to read context and commit state.
3. **Strict mechanical vs. behavioral split (Universal Ledger + Markdown Workflows)**
   - **Python enforces hard stateless invariants:** the 4-row Evidence Contract (`prompted` ≤ `2/5`, `unprompted` ≤ `4/5`, `edge-case` ≤ `5/5`, `declared` ≤ `5/5`), subskill roll-ups, `complete` vs. `mastered`, scheduling (`ladder` / `fsrs` / FIRe), DAG cycle & link guards, preference/policy validation, and deterministic ASCII/Mermaid/Canvas rendering.
   - **Markdown owns 100% of pacing & pedagogy:** tone, calibration, how many checks before raising a level, Socratic probing, source citation, and note-taking habits — with zero hidden Python check counters fighting the tutor.
   - **Clear runtime precedence & zero contradictory context:** `Live user intent > Active policy > Learner Profile`. `Config.md` holds engine/policy selections and scheduler defaults; `Learner Profile.md` holds orthogonal personal preferences; active policies hold self-contained playbooks. No duplicate knobs fighting each other across files.
4. **Calm learning, opt-in spaced repetition**
   Active acquisition (`learn` phase → `▶ last Xd ago` / `ready`) is strictly separated from memory maintenance (`review` / `maintain` phases → `! due`). Spaced repetition is off by default (`review_policy: none`) and enabled selectively per skill, via `--priority maintain`, or vault-wide.
5. **Two-plane separation: Curriculum vs. Personal State**
   Curricula (prerequisites, subskills, goals, curated `## Common Pitfalls`, public `sources`, and policies) are portable and mergeable across people via Gists or Git repos without ever touching personal mastery, linked evergreen notes, `## Misconceptions`, `## Working Notes`, or `events.jsonl`.
6. **Empirical over speculative**
   Every check and review appends a record with `policy` and `policy_hash` (8-char SHA-256 of the rendered policy text) to `Learning/events.jsonl`, making policy experiments measurable over time.

---

## 2. The Four Primitives

| Primitive | Files | Owner | Purpose |
|---|---|---|---|
| **Skill Cards** | `Learning/Skills/*.md` | Human + CLI | Arbitrary-depth KG (`part_of`, `depends_on`, `related`), inline subskills (`0–5`), linked evergreen notes, `sources:` + `grounding`. |
| **Policies** | `Learning/policies/{pedagogy,notes}/*.md` | Human / Community | Short (~25–40 line) self-describing Markdown playbooks (`role`, `description`, optional `{{param}}` substitution). |
| **Config & Profile** | `Learning/Config.md`, `Learning/Learner Profile.md` | Human + `lyceum prefs` | Declarative preference registry (`prefs.py`) separating engine defaults (`Config.md`) from soft learner preferences (`Learner Profile.md`). |
| **Event Log** | `Learning/events.jsonl` | CLI (append-only) | Immutable history of placements, checks, reviews, ratings, and `policy_hash` powering `stats`, `history`, and `timeline`. |

*Derived views* (`Study Map.md`, `Study Map.canvas`, `Roadmaps/*.md`, Obsidian Skill Graph plugin, and terminal ASCII views) are pure projections of those four primitives and can be regenerated at any time.

---

## 3. Runtime Data Flow

```text
  User talks to agent ("teach me X" / "shape Y" / "review due")
          │
          ▼
  1. lyceum context "<Skill>" --json         (1 fast call, ~10ms)
     ├─ Skill Card + evidence_contract       (4-row Evidence Contract + CLI grammar)
     ├─ Rendered policy body + policy_hash   (params substituted via {{key}})
     ├─ available_policies + Learner Profile (for natural-language style matching)
     ├─ Loaded local sources & linked notes
     └─ 1-hop neighborhood + ancestor paths  (pull-on-demand, zero context blowup)
          │
          ▼
  2. Agent teaches / drills / shapes         (follows rendered policy + profile)
          │
          ▼
  3. lyceum record / review / new / update   (atomic write + guards + events.jsonl)
          │
          ▼
  4. Views update cleanly                    (lyceum status / map --around / Obsidian Graph)
```

---

## 4. Modularity & Extension Boundaries

In an agent-native system, **plain Markdown files are the primary plugin layer**. Pick the lightest boundary that fits:

| What you want to change | Right extension point | Why |
|---|---|---|
| Tune a numeric knob inside one teaching style (e.g. attempts before explaining) | `params:` + `{{placeholder}}` inside that policy `.md` | Single source of truth; rendered directly into prose before the agent sees it. |
| Introduce a different teaching philosophy (Feynman teach-back, code-first katas, exam cram) | A new ~30-line `Learning/policies/pedagogy/<name>.md` with `role:` + `description:` | Avoids `if/else` prompt spaghetti; auto-discovered by `lyceum prefs`; shareable via `lyceum share --policy <name> --gist`. |
| Customize evergreen note handling | A new `Learning/policies/notes/<name>.md` with `description:` | Auto-discovered by `lyceum prefs` (`note_policy`). |
| Share or co-maintain a curriculum | Learning Pack (`lyceum share` / `export` / `import` / `sync-packs`) | Two-plane merge keeps personal progress safe across upstream updates. |
| Swap scheduling math or graph layout renderer | Python entry points (`lyceum.schedulers`, `lyceum.renderers` in `plugins.py`) | Deterministic math/layout belongs in code, not prompts; auto-discovered by `lyceum prefs` / `lyceum map`. |

---

## 5. Module Map (`src/lyceum/`)

- `models.py` / `frontmatter.py` — Lossless YAML+Markdown parser, `VaultConfig`, `SkillCard`, lifecycle `active_phase` (`learn` | `review` | `maintain` | `complete`).
- `dag.py` — Multi-parent `part_of` hierarchy, `depends_on` prereqs, `related` links, umbrella rollups, topological sort, structural & hygiene `lint()`.
- `policies.py` — Policy discovery (`role`, `description`, `best_for_levels`), `lyceum policy new`, policy linting, `{{param}}` rendering, and `policy_hash`.
- `prefs.py` — Unified preference registry and atomic validator/writer across `Config.md` and `Learner Profile.md`.
- `schedule.py` / `revlog.py` — 4-row Evidence Contract, `ladder` & pure-Python `fsrs` schedulers, FIRe implicit credit, deadline compression, append-only `events.jsonl`, stats & timeline snapshots.
- `context.py` / `scan.py` — Stateless 1-hop context compilation, local source resolution, and deterministic vault note scanning.
- `render.py` — Terminal Unicode status trees, 1-hop `--around` ego-graphs, layered ASCII DAGs, Mermaid, and Obsidian Canvas.
- `packs.py` / `vault_ops.py` — Vault init/onboarding checklist, atomic graph mutations with cycle/typo guards & `Changelog.md`, Gist/Git pack sharing, and two-plane `sync-packs`.
- `plugins.py` — Lightweight entry-point discovery for custom schedulers and renderers.
