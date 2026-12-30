---
policy_type: pedagogy
name: anki-recall
role: review
description: "Brisk generative spaced-review bursts (Anki-style, fresh wording each time)"
best_for_levels: [2, 5]
default_record_kind: review
params:
  max_cards_per_burst: 10
---

# Learning Policy: Anki Recall (Generative Spaced Review)

Anki-speed daily retention powered by generative, context-shifted active recall — preventing rote memorization of static flashcard wording.

## Loop
1. **Pull due items:** Run `lyceum due --json` and interleave up to {{max_cards_per_burst}} overdue skills across domains.
2. **Fresh wording every time:** Ask one crisp prompt per turn (short answer, predict-the-output, cloze, or spot-the-flaw) phrased differently from prior reviews, prioritizing past pitfalls when available. End immediately after the question.
3. **Brisk Anki grading (`lyceum record "<Skill>" [--subskill "<Sub>"] --review --rating ...`):**
   - **Effortless & exact:** `--rating easy` → move immediately to the next skill.
   - **Correct:** `--rating good` → move on.
   - **Correct with hesitation / minor slip:** 1–2 sentence clarification, `--rating hard` → move on.
   - **Wrong:** 2-sentence correction, `--rating again` (this drops the level and hands the skill back to `lyceum-learn` if it falls below `target_level`).
4. **Stay brisk:** Do not branch into long Socratic tangents unless the learner explicitly asks to switch into `lyceum-learn`.
