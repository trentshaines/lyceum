"""Declarative preference registry and atomic read/write helpers across Config.md and Learner Profile.md.

Dynamic discovery:
- `learn_policy` / `review_policy` options come straight from `Learning/policies/pedagogy/*.md` (filtered by `role:`).
- `note_policy` options come straight from `Learning/policies/notes/*.md`.
- `scheduler` options include built-in (`ladder`, `fsrs`) plus any installed scheduler plugins.
- Clean short keys (`learn_policy`, `review_policy`, `note_policy`) map to `Config.md` (`default_*`) with aliases accepted.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .assets import asset_dir
from .frontmatter import render_markdown, split_frontmatter
from .models import VaultConfig
from .plugins import SCHEDULER_GROUP, discover_plugins
from .policies import list_policy_metadata


@dataclass(frozen=True)
class PrefSpec:
    key: str
    storage: str  # "config" | "profile"
    timing: str  # "setup" | "just_in_time" | "advanced"
    default: str
    question: str
    options: tuple[tuple[str, str], ...] = ()
    config_attr: str | None = None  # VaultConfig field name if different from key
    depends_on: str | None = None
    dynamic_source: str | None = None  # "learn_policy" | "review_policy" | "note_policy" | "scheduler"


PREF_SPECS: tuple[PrefSpec, ...] = (
    # --- Setup (asked briefly during onboarding; 100% orthogonal, zero overlap) ---
    PrefSpec(
        key="review_policy",
        config_attr="default_review_policy",
        storage="config",
        timing="setup",
        default="none",
        question="Do you want Anki-style spaced repetition on by default after mastering skills?",
        options=(("none", "Off by default (learn-only; opt in per skill or via --priority maintain)"),),
        dynamic_source="review_policy",
    ),
    PrefSpec(
        key="scheduler",
        storage="config",
        timing="setup",
        default="ladder",
        question="Which spaced-repetition scheduler do you prefer?",
        options=(
            ("ladder", "Simple predictable intervals (1 -> 3 -> 7 -> 21 -> 60 days)"),
            ("fsrs", "Anki-grade adaptive memory model (FSRS)"),
        ),
        depends_on="review_policy!=none",
        dynamic_source="scheduler",
    ),
    PrefSpec(
        key="learn_policy",
        config_attr="default_learn_policy",
        storage="config",
        timing="setup",
        default="lyceum-default",
        question="Which default tutoring policy should new skills use?",
        dynamic_source="learn_policy",
    ),
    # --- Just-in-time (quiet defaults; collected once when relevant) ---
    PrefSpec(
        key="grounding",
        storage="profile",
        timing="just_in_time",
        default="ask",
        question="When studying from a paper, book, or repo, how strictly should we stick to the source?",
        options=(
            ("ask", "Ask when attaching a source"),
            ("strict", "Strict: only teach/quiz claims verified in the source"),
            ("guided", "Guided: follow the source's arc, bridge gaps where helpful"),
            ("open", "Open: freeform first-principles exploration"),
        ),
    ),
    PrefSpec(
        key="curriculum_style",
        storage="profile",
        timing="just_in_time",
        default="ask",
        question="How do you like new skill trees structured?",
        options=(
            ("ask", "Ask when shaping a new domain"),
            ("top-down", "Top-down: big picture & intuition first, then drill into foundations"),
            ("bottom-up", "Bottom-up: strict prerequisites before advanced topics"),
            ("balanced", "Balanced: core foundations + immediate practical applications"),
        ),
    ),
    PrefSpec(
        key="interactive_coding",
        storage="profile",
        timing="just_in_time",
        default="ask",
        question="During coding/ML study sessions, should your tutor propose hands-on coding exercises?",
        options=(
            ("ask", "Ask when a coding exercise fits"),
            ("proactive", "Proactively suggest small hands-on exercises in ~/lyceum-sandbox"),
            ("off", "Keep sessions conceptual unless I ask to code"),
        ),
    ),
    PrefSpec(
        key="learn_while_coding",
        storage="profile",
        timing="just_in_time",
        default="explicit",
        question="Should Lyceum stay silent during normal coding unless invited?",
        options=(
            ("explicit", "Only log or quiz when I explicitly ask"),
            ("learning-repos", "Offer a quiet check/log inside repos listed in Learner Profile"),
            ("ask-per-repo", "Ask once per new repo"),
        ),
    ),
    PrefSpec(
        key="note_policy",
        config_attr="default_note_policy",
        storage="config",
        timing="just_in_time",
        default="ask",
        question="How should Lyceum update your linked evergreen Obsidian notes?",
        dynamic_source="note_policy",
    ),
    # --- Advanced (inspectable/configurable anytime; never interrupts setup) ---
    PrefSpec(
        key="implicit_credit",
        storage="config",
        timing="advanced",
        default="true",
        question="Should passing an advanced skill automatically refresh its prerequisites (FIRe)?",
        options=(
            ("true", "Yes (implicit prerequisite refresh)"),
            ("false", "No (review each skill independently)"),
        ),
    ),
)

PREF_BY_KEY: dict[str, PrefSpec] = {spec.key: spec for spec in PREF_SPECS}
KEY_ALIASES: dict[str, str] = {
    "default_review_policy": "review_policy",
    "default_learn_policy": "learn_policy",
    "default_note_policy": "note_policy",
    "default_grounding": "grounding",
}


def _resolve_options(config: VaultConfig, spec: PrefSpec) -> list[dict[str, str]]:
    opts: list[dict[str, str]] = [{"value": v, "description": d} for v, d in spec.options]
    seen = {v for v, _ in spec.options}

    if spec.dynamic_source == "learn_policy":
        for p in list_policy_metadata(config, "pedagogy"):
            if p["role"] in {"learn", "both"} and p["name"] not in seen:
                opts.append({"value": p["name"], "description": p["description"]})
                seen.add(p["name"])
        if not opts:
            opts.append({"value": "lyceum-default", "description": "Adaptive teach <-> drill tutor (default)"})
    elif spec.dynamic_source == "review_policy":
        for p in list_policy_metadata(config, "pedagogy"):
            if p["role"] in {"review", "both"} and p["name"] not in seen:
                opts.append({"value": p["name"], "description": p["description"]})
                seen.add(p["name"])
    elif spec.dynamic_source == "note_policy":
        for p in list_policy_metadata(config, "notes"):
            if p["name"] not in seen:
                opts.append({"value": p["name"], "description": p["description"]})
                seen.add(p["name"])
        if not opts:
            opts.extend(
                [
                    {"value": "ask", "description": "Propose evergreen note edits at natural breaks"},
                    {"value": "auto", "description": "Update linked evergreen notes automatically"},
                    {"value": "manual", "description": "Never touch evergreen notes"},
                ]
            )
    elif spec.dynamic_source == "scheduler":
        for name in sorted(discover_plugins(SCHEDULER_GROUP)):
            if name not in seen:
                opts.append({"value": name, "description": f"Installed scheduler plugin ({name})"})
                seen.add(name)

    return opts


def _read_profile_text(config: VaultConfig) -> str:
    if config.learner_profile_path.exists():
        return config.learner_profile_path.read_text(encoding="utf-8")
    tpl = asset_dir("templates") / "Learner Profile.md"
    if tpl.is_file():
        return tpl.read_text(encoding="utf-8")
    return "---\ntype: profile\ntags: [learning, profile]\n---\n\n# Learner Profile\n\n## Preferences\n"


def _extract_profile_pref(text: str, key: str) -> str | None:
    pat = re.compile(rf"^\s*-\s*\*\*`{re.escape(key)}`:?\*\*:?\s*`([^`]+)`", re.MULTILINE)
    m = pat.search(text)
    return m.group(1).strip() if m else None


def _extract_profile_field(text: str, label: str) -> str:
    pat = re.compile(rf"^\s*-\s*\*\*{re.escape(label)}:\*\*\s*(.*)$", re.MULTILINE)
    m = pat.search(text)
    return m.group(1).strip() if m else ""


def _config_value(config: VaultConfig, spec: PrefSpec) -> str:
    attr = spec.config_attr or spec.key
    val = getattr(config, attr)
    if isinstance(val, bool):
        return "true" if val else "false"
    return str(val)


def read_preferences(config: VaultConfig, *, timing: str | None = None) -> dict[str, Any]:
    """Return structured preferences, current values, valid options, and setup walkthrough."""
    profile_text = _read_profile_text(config)

    items: list[dict[str, Any]] = []
    for spec in PREF_SPECS:
        if timing and spec.timing != timing:
            continue
        if spec.storage == "config":
            current = _config_value(config, spec)
        else:
            current = _extract_profile_pref(profile_text, spec.key) or spec.default

        opts = _resolve_options(config, spec)
        items.append(
            {
                "key": spec.key,
                "value": current,
                "default": spec.default,
                "storage": spec.storage,
                "timing": spec.timing,
                "question": spec.question,
                "depends_on": spec.depends_on,
                "options": opts,
                "needs_answer": current == "ask",
            }
        )

    strong = _extract_profile_field(profile_text, "Strong foundations")
    building = _extract_profile_field(profile_text, "Currently building")
    overrides = _extract_profile_field(profile_text, "Overrides")

    return {
        "vault": str(config.vault_root),
        "config_path": str(config.config_path),
        "profile_path": str(config.learner_profile_path),
        "preferences": items,
        "profile": {
            "strong_foundations": strong,
            "currently_building": building,
            "overrides": overrides,
            "needs_personalization": "*(e.g.," in strong or "*(e.g.," in building,
        },
        "set_command_example": "lyceum prefs --set review_policy=none --set learn_policy=lyceum-default",
    }


def _update_config_md(config: VaultConfig, cfg_updates: dict[str, Any]) -> Path:
    path = config.config_path
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(config.to_markdown(), encoding="utf-8")

    if path.suffix.lower() == ".md":
        fm, body = split_frontmatter(path.read_text(encoding="utf-8"))
        for k, v in cfg_updates.items():
            fm[k] = v
        path.write_text(render_markdown(fm, body), encoding="utf-8")
    else:
        for k, v in cfg_updates.items():
            setattr(config, k, v)
        path.write_text(config.to_yaml(), encoding="utf-8")
    return path


def _upsert_profile_bullet(text: str, key: str, value: str, options_hint: str) -> str:
    pat = re.compile(rf"^(\s*-\s*\*\*`{re.escape(key)}`:?\*\*:?\s*)`[^`]+`(.*)$", re.MULTILINE)
    if pat.search(text):
        return pat.sub(rf"\1`{value}`\2", text, count=1)
    line = f"- **`{key}`:** `{value}` *(options: {options_hint})*\n"
    pref_hdr = re.search(r"^##\s+Preferences\s*\n", text, re.MULTILINE)
    if pref_hdr:
        idx = pref_hdr.end()
        return text[:idx] + line + text[idx:]
    return text.rstrip() + f"\n\n## Preferences\n{line}"


def _upsert_profile_label(text: str, label: str, value: str) -> str:
    pat = re.compile(rf"^(\s*-\s*\*\*{re.escape(label)}:\*\*\s*).*$", re.MULTILINE)
    if pat.search(text):
        return pat.sub(rf"\1{value}", text, count=1)
    return text.rstrip() + f"\n- **{label}:** {value}\n"


def set_preferences(
    config: VaultConfig,
    updates: dict[str, str],
    *,
    strong_foundations: str | None = None,
    currently_building: str | None = None,
    override: str | None = None,
) -> dict[str, Any]:
    """Validate and atomically persist preference updates to Config.md and/or Learner Profile.md."""
    cfg_updates: dict[str, Any] = {}
    prof_updates: dict[str, str] = {}
    applied: dict[str, str] = {}

    for raw_k, raw_v in updates.items():
        canon_key = KEY_ALIASES.get(raw_k.strip(), raw_k.strip())
        val = raw_v.strip()
        spec = PREF_BY_KEY.get(canon_key)
        if spec is None:
            valid_keys = ", ".join(PREF_BY_KEY.keys())
            raise ValueError(f"Unknown preference '{raw_k}'. Valid keys: {valid_keys}")

        opts = _resolve_options(config, spec)
        allowed = {o["value"] for o in opts}
        val_norm = val if spec.dynamic_source in {"learn_policy", "review_policy", "note_policy"} else val.lower()

        if val_norm not in allowed:
            raise ValueError(
                f"Invalid value '{val}' for '{canon_key}'. Allowed: {', '.join(sorted(allowed))}"
            )

        if spec.storage == "config":
            cfg_key = spec.config_attr or spec.key
            cfg_updates[cfg_key] = (val_norm == "true") if canon_key == "implicit_credit" else val_norm
        else:
            prof_updates[canon_key] = val_norm
            if canon_key == "grounding" and val_norm in {"strict", "guided", "open"}:
                cfg_updates["default_grounding"] = val_norm
        applied[canon_key] = val_norm

    updated_files: list[str] = []
    if cfg_updates:
        cpath = _update_config_md(config, cfg_updates)
        updated_files.append(str(cpath))

    if prof_updates or strong_foundations is not None or currently_building is not None or override is not None:
        ppath = config.learner_profile_path
        ppath.parent.mkdir(parents=True, exist_ok=True)
        text = _read_profile_text(config)
        for k, v in prof_updates.items():
            spec = PREF_BY_KEY[k]
            hint = " | ".join(f"`{o['value']}`" for o in _resolve_options(config, spec))
            text = _upsert_profile_bullet(text, k, v, hint)
        if strong_foundations is not None:
            text = _upsert_profile_label(text, "Strong foundations", strong_foundations.strip())
            applied["strong_foundations"] = strong_foundations.strip()
        if currently_building is not None:
            text = _upsert_profile_label(text, "Currently building", currently_building.strip())
            applied["currently_building"] = currently_building.strip()
        if override is not None:
            existing = _extract_profile_field(text, "Overrides")
            if not existing or existing.startswith("*(optional"):
                new_ov = override.strip()
            else:
                new_ov = f"{existing}; {override.strip()}"
            text = _upsert_profile_label(text, "Overrides", new_ov)
            applied["overrides"] = new_ov
        ppath.write_text(text, encoding="utf-8")
        updated_files.append(str(ppath))

    reloaded = VaultConfig.load(config.vault_root, learning_dir=config.learning_dir)
    return {
        "applied": applied,
        "updated_files": updated_files,
        "preferences": read_preferences(reloaded)["preferences"],
    }


def render_preferences_text(data: dict[str, Any], *, setup_only: bool = False) -> str:
    """Format preferences cleanly for terminal/chat display."""
    groups = [("setup", "Setup Preferences")]
    if not setup_only:
        groups.extend([("just_in_time", "Just-in-Time Preferences"), ("advanced", "Advanced")])

    lines: list[str] = ["Lyceum Preferences"]
    by_timing: dict[str, list[dict[str, Any]]] = {}
    for p in data["preferences"]:
        by_timing.setdefault(p["timing"], []).append(p)

    for key, heading in groups:
        items = by_timing.get(key, [])
        if not items:
            continue
        lines.append("")
        lines.append(f"── {heading} " + "─" * max(4, 52 - len(heading)))
        for p in items:
            dep = f"  (when {p['depends_on']})" if p.get("depends_on") else ""
            lines.append(f"  {p['key']:<18} = {p['value']}{dep}")
            for opt in p["options"]:
                mark = "●" if opt["value"] == p["value"] else "○"
                lines.append(f"      {mark} {opt['value']:<20} {opt['description']}")

    lines.append("")
    lines.append("Set any option: lyceum prefs --set <key>=<value> [--strong \"...\"] [--building \"...\"]")
    return "\n".join(lines)
