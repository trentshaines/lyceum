"""Pluggable mind-map renderers: ASCII bars, Mermaid DAG, and native Obsidian JSON Canvas."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Protocol

from .dag import SkillGraph
from .models import SkillCard
from .plugins import RENDERER_GROUP, load_plugin


MAP_START = "<!-- lyceum:map:start -->"
MAP_END = "<!-- lyceum:map:end -->"

MASTERY_HEX = {
    0: "#4b5563",
    1: "#6b7280",
    2: "#b45309",
    3: "#d97706",
    4: "#2563eb",
    5: "#16a34a",
}


class Renderer(Protocol):
    name: str

    def render_vault(self, graph: SkillGraph) -> list[Path]: ...


def ascii_bar(level: int, max_level: int = 5, width: int = 10) -> str:
    clamped = max(0, min(max_level, level))
    filled = round((clamped / max_level) * width)
    return ("█" * filled) + ("░" * (width - filled))


def ascii_pct_bar(pct: int, width: int = 10) -> str:
    clamped = max(0, min(100, pct))
    filled = round((clamped / 100) * width)
    return ("█" * filled) + ("░" * (width - filled))


def render_skill_ascii(card: SkillCard, focus: str | None = None) -> str:
    """Render Jane Street–style ASCII progress table for one Skill Card."""
    header = f"Skill: {card.title} ({card.domain})"
    overall = f"overall: {ascii_pct_bar(card.progress_pct)} {card.progress_pct}%"
    width = max(65, len(header) + len(overall) + 4)
    pad = max(2, width - len(header) - len(overall))
    sep = "-" * width

    lines = [f"{header}{' ' * pad}{overall}", sep]
    if card.subskills:
        name_w = max(22, min(40, max(len(s.name) for s in card.subskills) + 2))
        for s in card.subskills:
            marker = ""
            if focus and focus.lower() == s.name.lower():
                marker = "  <- current focus"
            elif s.level >= 5:
                marker = "  * mastered"
            elif s.level >= 4:
                marker = "  * independent"
            label = s.name if len(s.name) <= name_w else s.name[: name_w - 1] + "…"
            lines.append(f"{label:<{name_w}}  [{ascii_bar(s.level)}]  {s.level}/5{marker}")
    else:
        lines.append(f"{card.title:<24}  [{ascii_bar(card.mastery)}]  {card.mastery}/5")
    lines.append(sep)
    return "\n".join(lines)


def _node_id(title: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_]", "_", title)
    if not slug or slug[0].isdigit():
        slug = "s_" + slug
    return slug


def _escape_label(text: str) -> str:
    return text.replace('"', "'").replace("\n", " ")


def _mastery_class(card: SkillCard) -> str:
    if card.priority == "parked" or card.status == "parked":
        return "parked"
    return f"lvl{max(0, min(5, card.mastery))}"


def render_mermaid_dag(graph: SkillGraph, domain: str | None = None, direction: str = "LR") -> str:
    """Render a color-coded Mermaid DAG (solid prerequisite edges + dotted lateral edges)."""
    selected = [
        t
        for t in graph.topological_order()
        if domain is None or graph.skills[t].domain.lower() == domain.lower()
    ]
    if not selected:
        return '```mermaid\nflowchart LR\n  empty["No skills tracked yet"]\n```'

    selected_set = set(selected)
    external: list[str] = []
    if domain is not None:
        for t in selected:
            for dep in graph.prereqs.get(t, []):
                if dep not in selected_set and dep not in external:
                    external.append(dep)

    all_nodes = external + selected
    domains_present = sorted({graph.skills[t].domain for t in selected})
    use_subgraphs = domain is None and len(domains_present) > 1

    lines: list[str] = ["```mermaid", f"flowchart {direction}"]

    if use_subgraphs:
        for dom in domains_present:
            dom_id = _node_id(f"dom_{dom}")
            lines.append(f'  subgraph {dom_id}["{_escape_label(dom)}"]')
            for t in selected:
                card = graph.skills[t]
                if card.domain != dom:
                    continue
                nid = _node_id(t)
                label = _escape_label(f"{t} ({card.mastery}/{card.target_level})")
                lines.append(f'    {nid}["{label}"]:::{_mastery_class(card)}')
            lines.append("  end")
    else:
        for t in all_nodes:
            card = graph.skills[t]
            nid = _node_id(t)
            suffix = " [prereq]" if t in external else ""
            label = _escape_label(f"{t} ({card.mastery}/{card.target_level}){suffix}")
            lines.append(f'  {nid}["{label}"]:::{_mastery_class(card)}')

    # Directed prerequisite edges
    for t in selected:
        for dep in graph.prereqs.get(t, []):
            if dep in selected_set or dep in external:
                lines.append(f"  {_node_id(dep)} --> {_node_id(t)}")

    # Undirected lateral related edges (deduplicated)
    seen_related: set[tuple[str, str]] = set()
    for t in selected:
        for rel in graph.related_skills.get(t, []):
            if rel in selected_set:
                pair = tuple(sorted((t, rel)))
                if pair not in seen_related:
                    seen_related.add(pair)
                    lines.append(f"  {_node_id(pair[0])} -.- {_node_id(pair[1])}")

    lines.extend(
        [
            "  classDef lvl0 fill:#374151,stroke:#6b7280,color:#f9fafb",
            "  classDef lvl1 fill:#4b5563,stroke:#9ca3af,color:#f9fafb",
            "  classDef lvl2 fill:#92400e,stroke:#f59e0b,color:#fffbeb",
            "  classDef lvl3 fill:#b45309,stroke:#fbbf24,color:#fffbeb",
            "  classDef lvl4 fill:#1d4ed8,stroke:#60a5fa,color:#eff6ff",
            "  classDef lvl5 fill:#15803d,stroke:#4ade80,color:#f0fdf4",
            "  classDef parked fill:#1f2937,stroke:#6b7280,stroke-dasharray: 5 5,color:#9ca3af",
            "```",
        ]
    )
    return "\n".join(lines)


def _replace_marker_block(text: str, replacement: str) -> str:
    block = f"{MAP_START}\n{replacement}\n{MAP_END}"
    if MAP_START in text and MAP_END in text:
        pattern = re.compile(re.escape(MAP_START) + r".*?" + re.escape(MAP_END), re.DOTALL)
        return pattern.sub(block, text, count=1)
    sep = "\n\n" if text.strip() else ""
    return f"{text.rstrip()}{sep}{block}\n"


def render_canvas_dict(graph: SkillGraph, domain: str | None = None) -> dict[str, Any]:
    """Generate an Obsidian JSON Canvas 1.0 spatial mind map of live Skill Cards."""
    order = [
        t
        for t in graph.topological_order()
        if domain is None or graph.skills[t].domain.lower() == domain.lower()
    ]
    if not order:
        return {
            "nodes": [
                {
                    "id": "empty",
                    "type": "text",
                    "text": "# Study Map\n\nNo skills tracked yet. Run `lyceum new` or invoke `lyceum-shape` to start a skill map.",
                    "x": 0,
                    "y": 0,
                    "width": 360,
                    "height": 140,
                }
            ],
            "edges": [],
        }

    # Compute topological depth per node for clean left-to-right columns
    depth: dict[str, int] = {}
    for t in order:
        dep_depths = [depth[d] for d in graph.prereqs.get(t, []) if d in depth]
        depth[t] = (max(dep_depths) + 1) if dep_depths else 0

    # Group vertically by domain so cross-domain maps stay tidy
    domains = sorted({graph.skills[t].domain for t in order})
    node_w, node_h = 320, 220
    col_gap, row_gap = 120, 70
    group_pad = 45

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    y_cursor = 0

    for dom in domains:
        dom_titles = [t for t in order if graph.skills[t].domain == dom]
        by_col: dict[int, list[str]] = {}
        for t in dom_titles:
            by_col.setdefault(depth[t], []).append(t)

        max_rows = max((len(v) for v in by_col.values()), default=1)
        max_col = max(by_col.keys(), default=0)
        min_col = min(by_col.keys(), default=0)

        group_x = min_col * (node_w + col_gap) - group_pad
        group_y = y_cursor - group_pad
        group_w = (max_col - min_col + 1) * node_w + (max_col - min_col) * col_gap + 2 * group_pad
        group_h = max_rows * node_h + (max_rows - 1) * row_gap + 2 * group_pad + 30

        if len(domains) > 1:
            nodes.append(
                {
                    "id": f"grp_{_node_id(dom)}",
                    "type": "group",
                    "label": dom,
                    "x": group_x,
                    "y": group_y,
                    "width": group_w,
                    "height": group_h,
                }
            )

        for col, col_titles in sorted(by_col.items()):
            for row_idx, t in enumerate(col_titles):
                card = graph.skills[t]
                rel_file = card.path.relative_to(graph.config.vault_root).as_posix()
                color = "#374151" if card.priority == "parked" else MASTERY_HEX.get(card.mastery, "#4b5563")
                nodes.append(
                    {
                        "id": f"n_{_node_id(t)}",
                        "type": "file",
                        "file": rel_file,
                        "x": col * (node_w + col_gap),
                        "y": y_cursor + row_idx * (node_h + row_gap) + (20 if len(domains) > 1 else 0),
                        "width": node_w,
                        "height": node_h,
                        "color": color,
                    }
                )

        y_cursor += group_h + 80

    selected_set = set(order)
    edge_idx = 0
    for t in order:
        for dep in graph.prereqs.get(t, []):
            if dep in selected_set:
                edge_idx += 1
                edges.append(
                    {
                        "id": f"e_{edge_idx}",
                        "fromNode": f"n_{_node_id(dep)}",
                        "fromSide": "right",
                        "toNode": f"n_{_node_id(t)}",
                        "toSide": "left",
                        "toEnd": "arrow",
                    }
                )

    seen_rel: set[tuple[str, str]] = set()
    for t in order:
        for rel in graph.related_skills.get(t, []):
            if rel in selected_set:
                pair = tuple(sorted((t, rel)))
                if pair not in seen_rel:
                    seen_rel.add(pair)
                    edge_idx += 1
                    edges.append(
                        {
                            "id": f"e_rel_{edge_idx}",
                            "fromNode": f"n_{_node_id(pair[0])}",
                            "toNode": f"n_{_node_id(pair[1])}",
                            "fromEnd": "none",
                            "toEnd": "none",
                            "color": "#9ca3af",
                            "label": "related",
                        }
                    )

    return {"nodes": nodes, "edges": edges}


class MermaidRenderer:
    name = "mermaid"

    def render_vault(self, graph: SkillGraph) -> list[Path]:
        written: list[Path] = []
        study_map_path = graph.config.study_map_path
        study_map_path.parent.mkdir(parents=True, exist_ok=True)

        global_mermaid = render_mermaid_dag(graph, domain=None)
        if study_map_path.exists():
            existing = study_map_path.read_text(encoding="utf-8")
            updated = _replace_marker_block(existing, global_mermaid)
        else:
            updated = f"# Study Map\n\n{MAP_START}\n{global_mermaid}\n{MAP_END}\n"
        study_map_path.write_text(updated, encoding="utf-8")
        written.append(study_map_path)

        domains = sorted({c.domain for c in graph.skills.values()})
        if domains:
            roadmaps_dir = graph.config.roadmaps_path
            roadmaps_dir.mkdir(parents=True, exist_ok=True)
            for dom in domains:
                safe_name = re.sub(r'[<>:"/\\|?*]', "_", dom).strip() or "General"
                rm_path = roadmaps_dir / f"{safe_name}.md"
                dom_cards = [c for c in graph.skills.values() if c.domain == dom]
                avg_pct = round(sum(c.progress_pct for c in dom_cards) / len(dom_cards))
                dom_mermaid = render_mermaid_dag(graph, domain=dom)
                skill_links = "\n".join(
                    f"- [[{c.title}]] — `{c.mastery}/{c.target_level}` ({c.priority}, {c.status})"
                    for c in sorted(dom_cards, key=lambda x: x.title.lower())
                )
                content = (
                    f"---\n"
                    f"type: roadmap\n"
                    f'domain: "{dom}"\n'
                    f"---\n\n"
                    f"# {dom} Roadmap\n\n"
                    f"Overall progress: `{ascii_pct_bar(avg_pct)}` **{avg_pct}%** ({len(dom_cards)} skills)\n\n"
                    f"{MAP_START}\n{dom_mermaid}\n{MAP_END}\n\n"
                    f"## Skills\n{skill_links}\n"
                )
                rm_path.write_text(content, encoding="utf-8")
                written.append(rm_path)
        return written


class CanvasRenderer:
    name = "canvas"

    def render_vault(self, graph: SkillGraph) -> list[Path]:
        canvas_path = graph.config.study_canvas_path
        canvas_path.parent.mkdir(parents=True, exist_ok=True)
        canvas = render_canvas_dict(graph, domain=None)
        canvas_path.write_text(json.dumps(canvas, indent=2) + "\n", encoding="utf-8")
        return [canvas_path]


BUILTIN_RENDERERS: dict[str, Any] = {
    "mermaid": MermaidRenderer,
    "canvas": CanvasRenderer,
}


def get_renderer(name: str) -> Renderer:
    return load_plugin(RENDERER_GROUP, name, BUILTIN_RENDERERS)


def update_study_map_and_roadmaps(graph: SkillGraph, renderer_names: list[str] | None = None) -> list[Path]:
    """Run all configured renderers (default: mermaid + canvas)."""
    names = renderer_names or graph.config.renderers or ["mermaid", "canvas"]
    written: list[Path] = []
    for name in names:
        renderer = get_renderer(name)
        written.extend(renderer.render_vault(graph))
    return written
