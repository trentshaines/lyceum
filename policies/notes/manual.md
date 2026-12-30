---
policy_type: notes
name: manual
description: "Never touch evergreen notes; track mastery metadata only"
---

# Note-Taking Policy: Manual

Strict separation: the tutor tracks mastery metadata only; all knowledge notes are written by the human.

## Allowed Automatically
- Update Skill Card YAML frontmatter via `lyceum record` / `lyceum map`.
- Append brief dated misconception entries inside `<!-- tutor:log:start --> ... <!-- tutor:log:end -->`.

## Never Modify
- Never create or edit evergreen notes in `notes_dir`.
- Never edit `## Working Notes` in a Skill Card.
- If the learner asks for a summary to copy, print it in chat without writing to note files.
