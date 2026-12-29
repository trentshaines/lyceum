---
name: "lyceum-review"
description: "Run a brisk Anki-style generative spaced-review burst across due skills in your Lyceum vault. Trigger phrases: 'review due', 'daily review', 'quiz me', 'anki review', 'study due'."
---

# Lyceum: Review (Generative Spaced Review)

Run a brisk, cross-subject spaced-review burst over the user's Obsidian vault via `lyceum` (or `lyc`).

## Session Loop
1. **Load due queue:** Run `lyceum due --json` (and `lyceum stats` if asked). If nothing is due, report cleanly and offer to drill a ready skill (`lyceum-learn`).
2. **Load context efficiently (avoid repeating policy/profile prose):**
   - For the **first** due skill, run `lyceum context "<Skill>" --mode review --json` to load `pedagogy_instructions` (default: `anki-recall`) and `Learner Profile.md`.
   - For **subsequent** due skills using the same review policy, run `lyceum context "<Skill>" --mode review --brief --json` (~250 tokens per card).
3. **Follow `pedagogy_instructions` verbatim** and record every review atomically:
   `lyceum record "<Skill>" [--subskill "<Sub>"] --review --rating again|hard|good|easy`
   On a revealing miss, log it with `lyceum log "<Skill>" "<misconception>"`.
4. **Close the loop on misses:** If a failed review drops a skill below `target_level`, note it concisely and ask at the end of the burst whether to switch into `lyceum-learn` to repair it.
