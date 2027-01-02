# Custom Learning Policies, Sharing & Contributing

You don't need to fork Lyceum to experiment with new teaching methods or share curricula — policies and packs are plain Markdown files that load and share directly through the CLI. See [ARCHITECTURE.md](ARCHITECTURE.md) for the core principles and modularity boundaries.

---

## 1. Create & Share a Custom Learning Policy (Zero Forking)

Every skill uses a plain Markdown policy file in `Learning/policies/pedagogy/`. Your policy owns **100% of pacing and pedagogy** (how to teach, probe, and decide when to raise a level), while the kernel enforces **one shared 4-row Evidence Contract** across every policy:

| `--evidence` | Meaning | Max `--level` |
|---|---|---|
| `prompted` | Answered right after explanation | `0–2` (Gist) |
| `unprompted` | Independent recall / derivation | `0–4` (Independent) |
| `edge-case` | Survived adversarial / teachable probe | `0–5` (Teachable) |
| `declared` | User explicitly asked to self-declare | `0–5` *(tagged in metadata)* |

**What your policy calls:**
- Assess / confirm / jump: `lyceum record "<Skill>" --subskill "<Sub>" --level <0-5> --evidence prompted|unprompted|edge-case|declared`
- Miss: `lyceum record "<Skill>" --subskill "<Sub>" --miss` *(2 consecutive misses demote by 1)*
- Spaced review: `lyceum review "<Skill>" [--subskill "<Sub>"] --rating again|hard|good|easy`

Create one in one command (or fork an existing policy) — or drop a `.md` file straight into `Learning/policies/pedagogy/`:

```bash
lyceum policy new feynman-drill --from lyceum-default --description "Explain simply as if teaching a sharp peer, then probe gaps"
```

Or drop `Learning/policies/pedagogy/feynman-drill.md` directly:

```markdown
---
policy_type: pedagogy
name: feynman-drill
role: learn
description: "Explain simply as if teaching a sharp peer, then probe gaps"
best_for_levels: [0, 5]
params:
  max_attempts_before_explain: 2
---

# Learning Policy: Feynman Teach-Back

1. Ask the learner to explain the concept simply as if teaching a sharp peer, with one concrete example.
2. Spot the exact point where hand-waving or hidden assumptions appear and probe just that gap (explain directly after {{max_attempts_before_explain}} failed attempts).
3. Keep each turn short (1 question at a time) and record progress with `lyceum record "<Skill>" --subskill "<Sub>" --level <0-5> --evidence prompted|unprompted|edge-case|declared` (or `--miss`).
```

Any `{{param}}` placeholder in the Markdown body is rendered automatically from `params:` before the agent sees it, `role` (`learn` | `review` | `both`) + `description` make the policy appear automatically in `lyceum prefs`, `lyceum policies`, and `lyceum context`, and `lyceum lint` validates all policy files.

Attach it to any skill (or make it your default with `lyceum prefs --set learn_policy=feynman-drill`):

```bash
lyceum update "<Skill>" --learn-policy feynman-drill
```

Share the standalone policy directly — or share a skill that uses it (custom policies are bundled automatically):

```bash
lyceum share --policy feynman-drill --gist     # Share just the policy (friends run: lyceum import <url>)
lyceum share "<Skill>" --gist                  # Share skill + prerequisites + bundled policy together
```

---

## 2. Share a Curriculum Pack

- **Quick link (GitHub Gist):** `lyceum share "<Skill>" --gist` (or `--under "<Parent>" --gist`).
- **Collaborative repo (with PRs):** `lyceum export ~/git/my-pack --under "<Parent>"` → `git push`.

Personal mastery, review dates, linked notes, `## Misconceptions & Checkpoints`, and `## Working Notes` are automatically stripped on export; `## Goal`, optional `## Study Guide`, `## Common Pitfalls`, public `sources`, and bundled policies are preserved.

---

## 3. Local Development & Tests

Python core (stdlib only, Python 3.10+):
```bash
uv tool install -e .
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Obsidian Skill Graph plugin (`obsidian-plugin/`):
```bash
cd obsidian-plugin
npm install
npm test
npm run build
# Refresh bundled plugin inside Python package:
cp main.js manifest.json styles.css ../templates/obsidian-plugin/
```

Pull requests for new pedagogy experiments, Obsidian plugin UX improvements, schedulers, and bug fixes are very welcome.
