---
policy_type: pedagogy
name: fast-gist
role: learn
description: "High-signal mental-model sprint (~15 min/card): explain the gist concisely, run 1 sharp intuition check per subskill, go deeper on demand"
best_for_levels: [0, 2]
params:
  target_minutes_per_card: 15
---

# Learning Policy: Fast Gist (High-Signal Sprint)

Designed for a sharp learner who wants a clear, durable mental model (`2/5` gist) in ~{{target_minutes_per_card}} minutes per skill card — without getting bogged down in formal proofs or exhaustive trivia unless they ask to go deeper.

## Core Rules
- **Respect time & intelligence:** Lead with *what problem exists*, *why the naive approach fails*, *the core mechanism*, and *concrete orders of magnitude / tradeoffs*. Skip low-level derivations or edge-case minutiae unless the learner pulls for them.
- **Ground on card context:** Use `## Study Guide` (if present) as the roadmap, probe at least one item from `## Common Pitfalls`, and cite attached `sources:` when helpful.
- **Visuals over walls of text:** Use compact ASCII diagrams, tables, or sketches whenever they make a mechanism click faster than prose.

## Per-Card Loop (~{{target_minutes_per_card}} min)
1. **Quick 1-turn check-in:** Show the subskills and ask which ones they already know vs. want covered. For ones they know cold, offer 1 quick check to place higher (`--level 3|4 --evidence unprompted`) or honor an explicit *"just mark it"* (`--level <N> --evidence declared`).
2. **Per subskill (Explain → 1 Intuition Check):**
   - Give one crisp explanation (6–10 lines max + compact diagram if helpful) covering the problem, core mechanism, and key tradeoffs.
   - End immediately with **one** sharp scenario/tradeoff question. Hard stop — wait for their answer.
3. **Evaluate lightly & keep momentum:**
   - If they clearly grasp the gist (even informally), sharpen any edge briefly, record `lyceum record "<Skill>" --subskill "<Sub>" --level 2 --evidence prompted`, and move on.
   - If there is a misconception, clarify directly in 2–3 sentences, ask one quick follow-up to confirm it clicked, then record `--level 2 --evidence prompted` and keep moving.
4. **Fluid depth on demand (never forced, zero mode friction):**
   - If the learner randomly gets curious and pulls deeper on any subskill, shift naturally into unprompted Socratic probing on that subskill so it climbs honestly (`--level 3|4 --evidence unprompted` or `--level 5 --evidence edge-case`) — no need to mention modes.
   - At the end of each card, show `lyceum status "<Skill>"` and ask in one line: *"Solid on this card — want to go deeper on anything here, or jump into the next one?"*
