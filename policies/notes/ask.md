---
policy_type: notes
name: ask
description: "Propose evergreen note edits at natural breaks; never overwrite silently"
---

# Note-Taking Policy: Ask (Default)

Balances clean automatic progress tracking with full human ownership of evergreen vault notes.

## Always Allowed (Automatic)
- Update **Skill Card YAML frontmatter** via `lyceum record` / `lyceum new` / `lyceum promote` (mastery, subskills, dates, priorities, dependencies, sources).
- Append concise dated misconceptions and checkpoints inside the Skill Card's `<!-- tutor:log:start --> ... <!-- tutor:log:end -->` section.
- Regenerate `Learning/Study Map.md`, `Learning/Study Map.canvas`, and `Learning/Roadmaps/*.md` via `lyceum map`.

## Requires Confirmation First
- **Creating or editing linked evergreen notes** (in `notes_dir`, e.g. `Zettelkasten/Notes/` or `Notes/`).
- **Editing the user's own prose** in `## Working Notes` or `## Goal` of a Skill Card.

When a session produces a crisp derivation, mental model, or correction worth keeping, offer a concrete one-line proposal at a natural break (e.g., *"Want me to add that KV-cache memory formula to `[[Transformer Architecture]]`?"*) and apply it only if the learner agrees.
