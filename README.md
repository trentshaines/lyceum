<div align="center">

# Lyceum

**A personal school you build over time with your AI agent.**

<img src="assets/school-of-athens.jpg" alt="Raphael's The School of Athens" width="560" />

</div>

<br />

Lyceum is a configurable set of agent skills and a filesystem-native scaffold for **Obsidian** *(or any plain folder)* — inspired by Jane Street's Socratic tutor and Anki spaced review, built to adapt to how you learn.

Install it once, then talk to your AI agent to:

- **Shape curricula** grounded in papers, essays, or first principles
- **Drill concepts** until you can genuinely derive them
- **Run spaced reviews** that keep mastery sharp over time
- **Grow a living skill graph** in your own Markdown files

---

## Demos

*(Demo videos coming soon — currently in early beta.)*

- **Obsidian Skill Graph & Timeline Scrubber** — watch your mastery graph grow across learn and review sessions
- **Adaptive Teach & Socratic Quizzing** — calibration, live misconception logging, and ASCII mastery progress
- **Spaced Review & Progress Tracking** — daily due queue, generative recall bursts, and live Skill Card updates
- **Curriculum Shaping & Paper Grounding** — building and refactoring an arbitrary-depth skill graph from your notes or a paper

---

## Usage

Talk to your agent naturally — it handles state, scheduling, and graph updates behind the scenes:

- **Shape a curriculum:** *"Shape a skill map for ML Foundations"* · *"Ground this skill on this paper / essay"* · *"Explore X and add what matters"* (`lyceum-shape`)
- **Learn & drill:** *"Teach me Softmax stability"* · *"Drill me on KL Divergence"* (`lyceum-learn`)
- **Daily spaced review:** *"Review what's due"* · *"Quiz me"* (`lyceum-review`)
- **Capture anywhere:** *"Log that pitfall to Lyceum"* — works globally from any workspace once installed with `--install-skill all+global`.
- **Browse in Obsidian:** Open any Skill Card, `Learning/Study Map.canvas`, or the included **Obsidian Skill Graph** plugin (interactive graph/DAG + time-travel timeline scrubber).

---

## Quick Start

### Option 1: Let Your AI Agent Set It Up *(recommended)*

Copy and paste this into your AI agent:

```text
Install and set up Lyceum from https://github.com/trentshaines/lyceum. Install the CLI (uv tool install git+https://github.com/trentshaines/lyceum.git or pip install), ask whether I want to attach an existing Obsidian vault (--existing) or start a fresh folder (--new ~/MyStudy), run lyceum init ... --install-skill all+global --json, walk through setup_checklist (offer to install Obsidian if I don't have it yet, walk me through the options in lyceum prefs --setup including whether to enable spaced repetition by default, and save my choices with lyceum prefs --set), and help me pick my first skill.
```

### Option 2: Manual CLI *(Python 3.10+ stdlib only)*

```bash
uv tool install git+https://github.com/trentshaines/lyceum.git   # or: pip install git+...

# Attach to an existing Obsidian vault (leaves existing notes untouched, installs skills + Obsidian plugin):
lyceum init --existing /path/to/your/obsidian/vault --install-skill all+global

# Or start in any plain folder (opens directly as an Obsidian vault whenever you want):
lyceum init --new ~/MyStudy --with-example --install-skill all+global
```

`lyceum init` automatically installs and registers the **Obsidian Skill Graph** plugin in `.obsidian/plugins/lyceum/` (reload Obsidian with `Cmd+P → Reload app without saving` and click the graph icon in the left ribbon).

### Updating Lyceum

Run `lyceum upgrade` (or upgrade via your package manager — `uv tool upgrade lyceum`, `brew upgrade lyceum`, or `pip install -U ...`). Built-in policies always resolve live from the package, and any already-installed agent skills (`SKILL.md`) and Obsidian plugin auto-sync silently on the very next `lyceum` command.

---

## What It Adds to Your Vault

**Filesystem-native** — plain Markdown and append-only JSONL that work cleanly with Git and Obsidian Sync *(enable Settings → Sync → Selective sync → **Sync all other types** so `events.jsonl` syncs across devices)*:

```text
Learning/
├── Config.md               # Vault defaults (scheduler, policies, mastery contract)
├── Learner Profile.md      # Your background & calm, askable tutoring/curriculum preferences
├── Skills/*.md             # Plain Markdown Skill Cards linked to your evergreen notes
├── events.jsonl            # Append-only learn & review history (powers stats + timeline)
├── Changelog.md            # Audit trail of structural refactors (with --reason)
├── Study Map.md / .canvas  # Auto-generated Obsidian mind map & Dataview tables
└── policies/               # Editable Markdown pedagogy & note-taking policies
```

Your existing evergreen notes stay untouched — Skill Cards link to them cleanly via `notes: ["[[Your Note]]"]`.

---

## Core Design

*(See [ARCHITECTURE.md](ARCHITECTURE.md) for the full design principles, primitives, and modularity boundaries.)*

- **Adaptive `teach ↔ drill`, fast gist & faithful Jane Street Socratic:**
  - `lyceum-default.md` calibrates quickly, explains concisely at `L0–L1` (`teach`), and requires strict unprompted Socratic checks (`drill`) to earn `L3–L5`.
  - `fast-gist.md` delivers a high-signal ~15 min/card mental-model sprint (`2/5` gist) with fluid depth on demand.
  - `jane-street-socratic.md` preserves Jane Street's strict original Socratic rules verbatim on Lyceum plumbing.
  - `anki-recall.md` runs brisk spaced reviews when opted in (spaced repetition is off by default so active learning stays guilt-free; enable per skill, via `--priority maintain`, or vault-wide with `lyceum prefs --set review_policy=anki-recall`).
  - All policies share one stateless **4-row Evidence Contract** (`prompted` ≤ `2/5`, `unprompted` ≤ `4/5`, `edge-case` ≤ `5/5`, `declared` ≤ `5/5`).
- **Declarative preferences (`lyceum prefs`):** Manage vault defaults (`Config.md`) and learning style (`Learner Profile.md` — `grounding`, `curriculum_style`, `interactive_coding`, `learn_while_coding`) through one validated CLI; preferences set to `ask` are gathered just-in-time, and durable patterns can be saved globally or on specific topic nodes.
- **Arbitrary-depth skill graph:** Connect skills with `part_of:` (multi-parent containment at any depth), `depends_on:` (prerequisites), and `related:` (lateral links), with fail-fast cycle/link checks and curation linting (`lyceum lint`).
- **Source grounding:** Attach papers, essays, textbooks, or clipped vault notes (`sources:`) with `grounding: strict | guided | open` so the tutor reads and cites the actual source.
- **Anki-grade scheduling:** Transparent `ladder` (`1, 3, 7, 21, 60`d default) or pure-Python **`fsrs`**, optional implicit prerequisite credit (FIRe), and deadline compression.
- **Procedural Learning Packs:** Share *how* to learn a topic (`export` / `import --merge`) — prerequisite chain, subskills, policies, and curated `## Common Pitfalls` — with personal mastery stripped.

---

<details>
<summary><strong>Under the Hood: CLI Reference (used automatically by your agent)</strong></summary>

You rarely need to run these directly — your agent calls them atomically (`--vault` and `--json` work on every command; `lyc` is a short alias for `lyceum`).

| Command | What it does |
|---|---|
| `lyceum init --existing <dir>` / `--new <dir>` | Attach to an existing vault or bootstrap a new one (`--install-skill all\|global\|all+global`) |
| `lyceum context <skill>` | Compile a stateless 1-hop context packet (`--mode auto\|learn\|review`, `--brief`) |
| `lyceum due [--domain ...] [--under ...]` | Prioritized spaced-review & ready-to-learn queue |
| `lyceum scan-notes` | Deterministic vault scan (`--summary`, `--query`, `--tag`, `--stale-days`) |
| `lyceum status [skill]` | Global progress list or ASCII subskill bar chart (`--domain`, `--under`, `--focus`) |
| `lyceum new <title> ...` | Create a Skill Card (`--part-of`, `--depends-on`, `--related`, `--note`, `--source`, `--grounding`, `--subskill`, `--reason`) |
| `lyceum update <skill> ...` | Atomically update metadata, links, subskills, or goal with cycle/typo guards (`--reason`) |
| `lyceum log <skill> <msg>` | Log a dated misconception/checkpoint (or `--pitfall` for curated `## Common Pitfalls`) |
| `lyceum record <skill> ...` | Record an evidence-backed assessment (`--level 0-5 --evidence prompted\|unprompted\|edge-case\|declared`) or `--miss` |
| `lyceum review <skill> --rating ...` | Record an Anki-style spaced review rating (`again\|hard\|good\|easy`) |
| `lyceum promote <skill> <subskill>` | Split a subskill into its own Skill Card (`--direction part\|child\|prereq`, `--reason`) |
| `lyceum merge <source> <target>` | Merge two Skill Cards and rewire all incoming links (`--reason`) |
| `lyceum lint` | Check cycles, broken links, subskill bloat, domain drift, and redundant edges |
| `lyceum map [--around <skill> \| --format ascii]` | Render a 1-hop ego-graph, layered ASCII DAG, or regenerate `Study Map.md` / `.canvas` / `Roadmaps/*.md` |
| `lyceum prefs [--setup] [--set k=v]` | Inspect or atomically update preferences across `Config.md` and `Learner Profile.md` |
| `lyceum history [skill]` / `lyceum stats` | Inspect `events.jsonl`, retention rate, streak, and hardest skills |
| `lyceum timeline [--as-of YYYY-MM-DD]` | Reconstruct the full Skill Graph at any historical date |
| `lyceum share <skill> \| --policy <name>` | Share skill(s) or a learning policy as a GitHub Gist (`--gist`) or single Markdown file (`--out`) |
| `lyceum export <dir> [--under\|--skill ...]` | Export a GitHub-ready Learning Pack (`README.md`, `pack.yaml`, `Skills/`, `policies/`) |
| `lyceum import <url\|gist\|file\|dir>` | Import & non-destructively merge a Learning Pack from GitHub, Gist, URL, `.md`, or folder |
| `lyceum sync-packs` | Pull upstream updates for subscribed packs in `Learning/Packs.md` without touching personal progress |
| `lyceum policies` / `lyceum policy new\|show <name>` | List active policies, inspect rendered policies, or create/fork a custom policy (`--from <base>`) |
| `lyceum upgrade [--sync-only \| --check]` | Upgrade Lyceum and refresh installed agent skills & Obsidian plugin (`--refresh-policies` clears shadowed built-ins) |

Custom schedulers and renderers can also be plugged in via Python entry points (`lyceum.schedulers`, `lyceum.renderers`).

</details>

---

## Beta, Custom Policies & Sharing

Lyceum is in **early beta** — you don't need to fork the repo to invent or share new ways of learning:

- **Create a policy in your vault:** Drop any Markdown file into `Learning/policies/pedagogy/` (or ask your agent to draft one), apply it via `lyceum update "<Skill>" --learn-policy <name>`, and keep the shared `0–5` mastery contract automatically.
- **Share policies or curricula in one command:** `lyceum share --policy <name> --gist` or `lyceum share "<Skill>" --gist` — friends load either with `lyceum import <url>`.
- See [CONTRIBUTING.md](CONTRIBUTING.md) for the policy template, sharing workflows, and core PR setup.

---

## Attribution & License

`jane-street-socratic.md` is faithfully adapted from [Jane Street's open-source `socratic-tutor` skill](https://github.com/janestreet/agent_skills) (MIT License), and `lyceum-default.md` is an explicit fork building on its principles.

Banner: Raphael's *The School of Athens* (1509–1511), public domain via Wikimedia Commons.

Released under the [MIT License](LICENSE).
