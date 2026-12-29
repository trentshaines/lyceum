import { ItemView, WorkspaceLeaf } from "obsidian";
import type LyceumPlugin from "./main";
import {
  buildAncestorBreadcrumb,
  buildGraphSnapshot,
  buildTimelineFrames,
  chooseDefaultGranularity,
  collectDescendants,
} from "./model";
import type {
  ActivePhase,
  GraphSnapshot,
  LayoutMode,
  LyceumEvent,
  RawSkillCard,
  SnapshotNode,
  TimelineFrame,
  TimelineGranularity,
} from "./types";
import { loadVaultEvents, loadVaultSkills } from "./vault";

export const LYCEUM_GRAPH_VIEW = "lyceum-skill-graph-view";

const SVG_NS = "http://www.w3.org/2000/svg";

const MASTERY_FILL: Record<number, string> = {
  0: "#374151",
  1: "#475569",
  2: "#b45309",
  3: "#d97706",
  4: "#2563eb",
  5: "#16a34a",
};

const MASTERY_STROKE: Record<number, string> = {
  0: "#6b7280",
  1: "#38bdf8",
  2: "#f59e0b",
  3: "#fbbf24",
  4: "#60a5fa",
  5: "#4ade80",
};

const LEVEL_NAMES: Record<number, string> = {
  0: "unaware",
  1: "exposed",
  2: "following",
  3: "guided",
  4: "independent",
  5: "teachable",
};

export class LyceumGraphView extends ItemView {
  private plugin: LyceumPlugin;
  private skills: RawSkillCard[] = [];
  private events: LyceumEvent[] = [];
  private frames: TimelineFrame[] = [];
  private granularity: TimelineGranularity = "steps";
  private granularityUserPicked = false;
  private frameIndex = 0;

  private layoutMode: LayoutMode;
  private domainFilter = "all";
  private phaseFilter: "all" | "due" | ActivePhase = "all";
  private searchQuery = "";
  private focusBranchId: string | null = null;
  private showPrereqs = true;
  private showPartOf = true;
  private showRelated = true;
  private selectedSkillId: string | null = null;
  private hoveredSkillId: string | null = null;

  private pinnedPositions = new Map<string, { x: number; y: number }>();
  private snapshot: GraphSnapshot | null = null;

  // Viewport transform
  private panX = 0;
  private panY = 0;
  private zoom = 1;
  private hasFittedOnce = false;

  // Playback timer
  private playTimer: number | null = null;

  // DOM refs
  private rootEl!: HTMLElement;
  private toolbarEl!: HTMLElement;
  private breadcrumbEl!: HTMLElement;
  private canvasWrapEl!: HTMLElement;
  private svgEl!: SVGSVGElement;
  private viewportG!: SVGGElement;
  private edgesG!: SVGGElement;
  private nodesG!: SVGGElement;
  private inspectorEl!: HTMLElement;
  private timelineEl!: HTMLElement;

  // Interaction state
  private draggingNodeId: string | null = null;
  private isPanning = false;
  private dragStartX = 0;
  private dragStartY = 0;
  private dragOriginX = 0;
  private dragOriginY = 0;
  private dragMoved = false;

  constructor(leaf: WorkspaceLeaf, plugin: LyceumPlugin) {
    super(leaf);
    this.plugin = plugin;
    this.layoutMode = plugin.settings.defaultLayout;
  }

  getViewType(): string {
    return LYCEUM_GRAPH_VIEW;
  }

  getDisplayText(): string {
    return "Lyceum Skill Graph";
  }

  getIcon(): string {
    return "git-fork";
  }

  async onOpen(): Promise<void> {
    const container = this.containerEl.children[1] as HTMLElement;
    container.empty();
    container.addClass("lyceum-root");
    this.rootEl = container;

    this.toolbarEl = container.createDiv({ cls: "lyceum-toolbar" });
    this.breadcrumbEl = container.createDiv({ cls: "lyceum-breadcrumbs is-hidden" });
    const mainArea = container.createDiv({ cls: "lyceum-main" });
    this.canvasWrapEl = mainArea.createDiv({ cls: "lyceum-canvas-wrap" });
    this.inspectorEl = mainArea.createDiv({ cls: "lyceum-inspector is-hidden" });
    this.timelineEl = container.createDiv({ cls: "lyceum-timeline" });

    this.buildSvg();
    this.attachPointerHandlers();
    await this.reloadData(true);
  }

  async onClose(): Promise<void> {
    this.stopPlayback();
  }

  async reloadData(snapToLatest = false): Promise<void> {
    const wasAtEnd = this.frames.length === 0 || this.frameIndex >= this.frames.length - 1;
    this.skills = await loadVaultSkills(this.app, this.plugin.settings.learningDir);
    this.events = await loadVaultEvents(this.app, this.plugin.settings.learningDir);

    if (!this.granularityUserPicked) {
      this.granularity = chooseDefaultGranularity(this.events);
    }
    this.frames = buildTimelineFrames(this.skills, this.events, this.granularity);

    if (snapToLatest || wasAtEnd) {
      this.frameIndex = Math.max(0, this.frames.length - 1);
    } else {
      this.frameIndex = Math.min(this.frameIndex, Math.max(0, this.frames.length - 1));
    }

    this.renderAll(!this.hasFittedOnce);
  }

  private buildSvg(): void {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.classList.add("lyceum-svg");

    const defs = document.createElementNS(SVG_NS, "defs");
    defs.innerHTML = `
      <marker id="lyceum-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
        <path d="M 0 1.5 L 10 5 L 0 8.5 z" fill="var(--text-faint)" />
      </marker>
      <marker id="lyceum-arrow-hi" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
        <path d="M 0 1.5 L 10 5 L 0 8.5 z" fill="var(--interactive-accent)" />
      </marker>
    `;
    svg.appendChild(defs);

    const vp = document.createElementNS(SVG_NS, "g");
    const edgesG = document.createElementNS(SVG_NS, "g");
    const nodesG = document.createElementNS(SVG_NS, "g");
    vp.appendChild(edgesG);
    vp.appendChild(nodesG);
    svg.appendChild(vp);

    this.canvasWrapEl.appendChild(svg);
    this.svgEl = svg;
    this.viewportG = vp;
    this.edgesG = edgesG;
    this.nodesG = nodesG;
  }

  private attachPointerHandlers(): void {
    this.svgEl.addEventListener("wheel", (evt: WheelEvent) => {
      evt.preventDefault();
      const rect = this.svgEl.getBoundingClientRect();
      const mx = evt.clientX - rect.left;
      const my = evt.clientY - rect.top;
      const factor = evt.deltaY < 0 ? 1.12 : 0.89;
      const nextZoom = Math.max(0.25, Math.min(2.8, this.zoom * factor));
      const scale = nextZoom / this.zoom;
      this.panX = mx - (mx - this.panX) * scale;
      this.panY = my - (my - this.panY) * scale;
      this.zoom = nextZoom;
      this.applyTransform();
    }, { passive: false });

    this.svgEl.addEventListener("pointerdown", (evt: PointerEvent) => {
      const target = evt.target as Element | null;
      const nodeEl = target?.closest("[data-skill-id]") as HTMLElement | null;
      this.dragMoved = false;
      this.dragStartX = evt.clientX;
      this.dragStartY = evt.clientY;

      if (nodeEl) {
        const id = nodeEl.getAttribute("data-skill-id");
        const node = this.snapshot?.nodes.find((n) => n.id === id);
        if (id && node) {
          this.draggingNodeId = id;
          this.dragOriginX = node.x;
          this.dragOriginY = node.y;
          this.svgEl.setPointerCapture(evt.pointerId);
          return;
        }
      }

      this.isPanning = true;
      this.dragOriginX = this.panX;
      this.dragOriginY = this.panY;
      this.svgEl.setPointerCapture(evt.pointerId);
    });

    this.svgEl.addEventListener("pointermove", (evt: PointerEvent) => {
      if (!this.isPanning && !this.draggingNodeId) return;
      const dx = evt.clientX - this.dragStartX;
      const dy = evt.clientY - this.dragStartY;
      if (Math.abs(dx) > 3 || Math.abs(dy) > 3) this.dragMoved = true;

      if (this.draggingNodeId && this.snapshot) {
        const nx = Math.round(this.dragOriginX + dx / this.zoom);
        const ny = Math.round(this.dragOriginY + dy / this.zoom);
        this.pinnedPositions.set(this.draggingNodeId, { x: nx, y: ny });
        const node = this.snapshot.nodes.find((n) => n.id === this.draggingNodeId);
        if (node) {
          node.x = nx;
          node.y = ny;
          this.renderGraphElements();
        }
      } else if (this.isPanning) {
        this.panX = this.dragOriginX + dx;
        this.panY = this.dragOriginY + dy;
        this.applyTransform();
      }
    });

    const endDrag = (evt: PointerEvent) => {
      if (this.draggingNodeId || this.isPanning) {
        try {
          this.svgEl.releasePointerCapture(evt.pointerId);
        } catch {
          // ignore
        }
      }
      if (!this.dragMoved && this.isPanning) {
        // Clicked blank background -> deselect inspector
        this.selectedSkillId = null;
        this.renderInspector();
        this.renderGraphElements();
      }
      this.draggingNodeId = null;
      this.isPanning = false;
    };

    this.svgEl.addEventListener("pointerup", endDrag);
    this.svgEl.addEventListener("pointercancel", endDrag);
  }

  private renderAll(fitViewport = false): void {
    const frame = this.frames[this.frameIndex];
    if (!frame) return;

    this.snapshot = buildGraphSnapshot(
      this.skills,
      this.events,
      frame,
      this.layoutMode,
      this.pinnedPositions
    );

    this.renderToolbar();
    this.renderBreadcrumbs();
    this.renderGraphElements();
    this.renderInspector();
    this.renderTimeline();

    if (fitViewport) {
      window.requestAnimationFrame(() => {
        this.fitToView();
        this.hasFittedOnce = true;
      });
    } else {
      this.applyTransform();
    }
  }

  private visibleNodesAndEdges(): { nodes: SnapshotNode[]; edges: GraphSnapshot["edges"] } {
    if (!this.snapshot) return { nodes: [], edges: [] };
    const q = this.searchQuery.trim().toLowerCase();

    let branchAllowed: Set<string> | null = null;
    if (this.focusBranchId) {
      const byId = new Map<string, SnapshotNode>();
      for (const n of this.snapshot.nodes) byId.set(n.id, n);
      if (byId.has(this.focusBranchId)) {
        branchAllowed = collectDescendants(byId, this.focusBranchId);
        branchAllowed.add(this.focusBranchId);
      } else {
        this.focusBranchId = null;
      }
    }

    const nodes = this.snapshot.nodes.filter((n) => {
      if (branchAllowed && !branchAllowed.has(n.id)) return false;
      if (this.domainFilter !== "all" && n.domain !== this.domainFilter) return false;
      if (this.phaseFilter === "due") {
        if (!n.isDue) return false;
      } else if (this.phaseFilter !== "all" && n.phase !== this.phaseFilter) {
        return false;
      }
      if (q) {
        const hitTitle = n.id.toLowerCase().includes(q) || n.domain.toLowerCase().includes(q);
        const hitSub = n.subskills.some((s) => s.name.toLowerCase().includes(q));
        if (!hitTitle && !hitSub) return false;
      }
      return true;
    });
    const ids = new Set(nodes.map((n) => n.id));
    const edges = this.snapshot.edges.filter((e) => {
      if (!ids.has(e.source) || !ids.has(e.target)) return false;
      if (e.kind === "depends_on" && !this.showPrereqs) return false;
      if (e.kind === "part_of" && !this.showPartOf) return false;
      if (e.kind === "related" && !this.showRelated) return false;
      return true;
    });
    return { nodes, edges };
  }

  private renderBreadcrumbs(): void {
    this.breadcrumbEl.empty();
    if (!this.focusBranchId || !this.snapshot) {
      this.breadcrumbEl.addClass("is-hidden");
      return;
    }
    this.breadcrumbEl.removeClass("is-hidden");
    const allBtn = this.breadcrumbEl.createEl("button", { text: "All Skills", cls: "lyceum-crumb" });
    allBtn.onclick = () => {
      this.focusBranchId = null;
      this.renderAll(true);
    };
    const trail = buildAncestorBreadcrumb(this.snapshot.nodes, this.focusBranchId);
    for (const id of trail) {
      this.breadcrumbEl.createSpan({ text: "›", cls: "lyceum-crumb-sep" });
      const btn = this.breadcrumbEl.createEl("button", {
        text: id,
        cls: `lyceum-crumb ${id === this.focusBranchId ? "is-current" : ""}`,
      });
      btn.onclick = () => {
        this.focusBranchId = id;
        this.renderAll(true);
      };
    }
  }

  private renderToolbar(): void {
    this.toolbarEl.empty();

    // Layout mode toggle
    const layoutGrp = this.toolbarEl.createDiv({ cls: "lyceum-btn-group" });
    for (const mode of ["force", "layered"] as LayoutMode[]) {
      const btn = layoutGrp.createEl("button", {
        text: mode === "force" ? "Graph" : "DAG",
        cls: `lyceum-btn ${this.layoutMode === mode ? "is-active" : ""}`,
      });
      btn.onclick = () => {
        this.layoutMode = mode;
        this.pinnedPositions.clear();
        this.renderAll(true);
      };
    }

    // Domain filter
    const domains = this.snapshot?.domains ?? [];
    if (domains.length > 0) {
      const sel = this.toolbarEl.createEl("select", { cls: "lyceum-select" });
      sel.createEl("option", { value: "all", text: `All domains (${this.skills.length})` });
      for (const d of domains) {
        const opt = sel.createEl("option", { value: d, text: d });
        if (d === this.domainFilter) opt.selected = true;
      }
      sel.onchange = () => {
        this.domainFilter = sel.value;
        this.renderGraphElements();
        this.fitToView();
      };
    }

    // Phase filter (All / Due / Learn / Review / Maintain)
    const phaseSel = this.toolbarEl.createEl("select", { cls: "lyceum-select" });
    const phases: { val: "all" | "due" | ActivePhase; label: string }[] = [
      { val: "all", label: "All phases" },
      { val: "due", label: "Due now" },
      { val: "learn", label: "Learn" },
      { val: "review", label: "Review" },
      { val: "maintain", label: "Maintain" },
      { val: "complete", label: "Complete" },
      { val: "parked", label: "Parked" },
    ];
    for (const p of phases) {
      const opt = phaseSel.createEl("option", { value: p.val, text: p.label });
      if (p.val === this.phaseFilter) opt.selected = true;
    }
    phaseSel.onchange = () => {
      this.phaseFilter = phaseSel.value as "all" | "due" | ActivePhase;
      this.renderGraphElements();
    };

    // Edge type toggles
    const edgeGrp = this.toolbarEl.createDiv({ cls: "lyceum-btn-group" });
    const edgeDefs: [string, boolean, () => void][] = [
      ["Prereqs", this.showPrereqs, () => { this.showPrereqs = !this.showPrereqs; }],
      ["Part-of", this.showPartOf, () => { this.showPartOf = !this.showPartOf; }],
      ["Related", this.showRelated, () => { this.showRelated = !this.showRelated; }],
    ];
    for (const [label, active, toggle] of edgeDefs) {
      const b = edgeGrp.createEl("button", {
        text: label,
        cls: `lyceum-btn ${active ? "is-active" : ""}`,
      });
      b.onclick = () => {
        toggle();
        this.renderToolbar();
        this.renderGraphElements();
      };
    }

    // Search input (matches both skills and subskills)
    const search = this.toolbarEl.createEl("input", {
      type: "search",
      placeholder: "Filter skills / subskills…",
      cls: "lyceum-search",
      value: this.searchQuery,
    });
    search.oninput = () => {
      this.searchQuery = search.value;
      this.renderGraphElements();
    };

    const spacer = this.toolbarEl.createDiv({ cls: "lyceum-spacer" });
    spacer.setText("");

    // Legend pills (clear 0–5 rubric)
    const legend = this.toolbarEl.createDiv({ cls: "lyceum-legend" });
    const items: [string, string][] = [
      ["0 Unaware", MASTERY_STROKE[0]],
      ["1 Exposed", MASTERY_STROKE[1]],
      ["2–3 Learning", MASTERY_STROKE[3]],
      ["4 Independent", MASTERY_STROKE[4]],
      ["5 Teachable", MASTERY_STROKE[5]],
    ];
    for (const [label, color] of items) {
      const pill = legend.createSpan({ cls: "lyceum-legend-item" });
      const dot = pill.createSpan({ cls: "lyceum-legend-dot" });
      dot.style.backgroundColor = color;
      pill.appendText(label);
    }

    const fitBtn = this.toolbarEl.createEl("button", { text: "Fit", cls: "lyceum-btn" });
    fitBtn.onclick = () => this.fitToView();

    const refBtn = this.toolbarEl.createEl("button", { text: "Refresh", cls: "lyceum-btn" });
    refBtn.onclick = () => void this.reloadData(false);
  }

  private renderGraphElements(): void {
    this.edgesG.innerHTML = "";
    this.nodesG.innerHTML = "";

    const { nodes, edges } = this.visibleNodesAndEdges();
    if (nodes.length === 0) {
      const text = document.createElementNS(SVG_NS, "text");
      text.setAttribute("x", "0");
      text.setAttribute("y", "0");
      text.setAttribute("text-anchor", "middle");
      text.setAttribute("fill", "var(--text-muted)");
      text.textContent = "No skills match the current filter.";
      this.nodesG.appendChild(text);
      return;
    }

    const byId = new Map<string, SnapshotNode>();
    for (const n of nodes) byId.set(n.id, n);

    const activeFocus = this.hoveredSkillId ?? this.selectedSkillId;
    const neighbors = new Set<string>();
    if (activeFocus) {
      neighbors.add(activeFocus);
      for (const e of edges) {
        if (e.source === activeFocus) neighbors.add(e.target);
        if (e.target === activeFocus) neighbors.add(e.source);
      }
    }

    const nodeRadius = 26;

    // Render edges first
    for (const e of edges) {
      const a = byId.get(e.source);
      const b = byId.get(e.target);
      if (!a || !b) continue;

      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const dist = Math.sqrt(dx * dx + dy * dy) || 1;
      const ux = dx / dist;
      const uy = dy / dist;

      const x1 = a.x + ux * (nodeRadius + 4);
      const y1 = a.y + uy * (nodeRadius + 4);
      const x2 = b.x - ux * (nodeRadius + 8);
      const y2 = b.y - uy * (nodeRadius + 8);

      const isRelFocus =
        activeFocus !== null && (e.source === activeFocus || e.target === activeFocus);
      const isDimmed = activeFocus !== null && !isRelFocus;

      const line = document.createElementNS(SVG_NS, "line");
      line.setAttribute("x1", String(x1));
      line.setAttribute("y1", String(y1));
      line.setAttribute("x2", String(x2));
      line.setAttribute("y2", String(y2));
      line.setAttribute("stroke", isRelFocus ? "var(--interactive-accent)" : "var(--text-faint)");
      line.setAttribute("stroke-width", isRelFocus ? "2.4" : "1.6");
      line.setAttribute("opacity", isDimmed ? "0.2" : isRelFocus ? "0.95" : "0.65");
      if (e.kind === "depends_on") {
        line.setAttribute(
          "marker-end",
          isRelFocus ? "url(#lyceum-arrow-hi)" : "url(#lyceum-arrow)"
        );
      } else if (e.kind === "part_of") {
        line.setAttribute("stroke", isRelFocus ? "var(--interactive-accent)" : "#8b5cf6");
        line.setAttribute("stroke-dasharray", "2 3");
      } else {
        line.setAttribute("stroke-dasharray", "5 4");
      }
      this.edgesG.appendChild(line);
    }

    // Render nodes
    const ringRadius = nodeRadius + 5;
    const ringCirc = 2 * Math.PI * ringRadius;

    for (const n of nodes) {
      const g = document.createElementNS(SVG_NS, "g");
      g.setAttribute("transform", `translate(${n.x}, ${n.y})`);
      g.setAttribute("data-skill-id", n.id);
      g.classList.add("lyceum-node");

      const isSelected = this.selectedSkillId === n.id;
      const isDimmed = activeFocus !== null && !neighbors.has(n.id);
      if (isDimmed) g.setAttribute("opacity", "0.28");

      // Timeline step highlight halo
      if (n.isHighlighted) {
        const halo = document.createElementNS(SVG_NS, "circle");
        halo.setAttribute("r", String(ringRadius + 7));
        halo.setAttribute("fill", "none");
        halo.setAttribute("stroke", "var(--interactive-accent)");
        halo.setAttribute("stroke-width", "2.5");
        halo.classList.add("lyceum-pulse");
        g.appendChild(halo);
      }

      // Clean single-color progress ring around each node
      if (this.plugin.settings.showSubskillRings) {
        const bgRing = document.createElementNS(SVG_NS, "circle");
        bgRing.setAttribute("r", String(ringRadius));
        bgRing.setAttribute("fill", "none");
        bgRing.setAttribute("stroke", "var(--background-modifier-border)");
        bgRing.setAttribute("stroke-width", "3.5");
        g.appendChild(bgRing);
        if (n.progressPct > 0) {
          const fgRing = document.createElementNS(SVG_NS, "circle");
          fgRing.setAttribute("r", String(ringRadius));
          fgRing.setAttribute("fill", "none");
          fgRing.setAttribute("stroke", MASTERY_STROKE[n.mastery] ?? "#60a5fa");
          fgRing.setAttribute("stroke-width", "3.5");
          fgRing.setAttribute("stroke-linecap", "round");
          fgRing.setAttribute("transform", "rotate(-90)");
          fgRing.setAttribute("stroke-dasharray", String(ringCirc));
          fgRing.setAttribute("stroke-dashoffset", String(ringCirc * (1 - n.progressPct / 100)));
          g.appendChild(fgRing);
        }
      }

      // Core circle
      const circle = document.createElementNS(SVG_NS, "circle");
      circle.setAttribute("r", String(nodeRadius));
      circle.setAttribute("fill", MASTERY_FILL[n.mastery] ?? MASTERY_FILL[0]);
      circle.setAttribute(
        "stroke",
        isSelected ? "var(--interactive-accent)" : MASTERY_STROKE[n.mastery] ?? "#9ca3af"
      );
      circle.setAttribute("stroke-width", isSelected ? "3.5" : "2");
      if (n.priority === "parked") {
        circle.setAttribute("stroke-dasharray", "4 3");
      }
      g.appendChild(circle);

      // Clean readout inside circle: % for multi-subskill/umbrella nodes, L/5 for leaf nodes (never /4 or decimals)
      const scoreText = document.createElementNS(SVG_NS, "text");
      scoreText.setAttribute("y", "4");
      scoreText.setAttribute("text-anchor", "middle");
      scoreText.setAttribute("fill", "#f9fafb");
      scoreText.setAttribute("font-size", "11.5");
      scoreText.setAttribute("font-weight", "600");
      scoreText.textContent =
        n.isUmbrella || n.subskills.length > 0 ? `${n.progressPct}%` : `${n.mastery}/5`;
      g.appendChild(scoreText);

      // Subtle phase tag (M = maintain, R = review)
      if (n.phase === "maintain" || n.phase === "review") {
        const badge = document.createElementNS(SVG_NS, "circle");
        badge.setAttribute("cx", String(nodeRadius - 4));
        badge.setAttribute("cy", String(-nodeRadius + 4));
        badge.setAttribute("r", "7");
        badge.setAttribute("fill", n.phase === "maintain" ? "#7c3aed" : "#0ea5e9");
        g.appendChild(badge);
        const bText = document.createElementNS(SVG_NS, "text");
        bText.setAttribute("x", String(nodeRadius - 4));
        bText.setAttribute("y", String(-nodeRadius + 7.5));
        bText.setAttribute("text-anchor", "middle");
        bText.setAttribute("fill", "#ffffff");
        bText.setAttribute("font-size", "9");
        bText.setAttribute("font-weight", "700");
        bText.textContent = n.phase === "maintain" ? "M" : "R";
        g.appendChild(bText);
      }

      // Clean truncated multi-line label below node
      const label = document.createElementNS(SVG_NS, "text");
      label.setAttribute("y", String(nodeRadius + 20));
      label.setAttribute("text-anchor", "middle");
      label.setAttribute("fill", "var(--text-normal)");
      label.setAttribute("font-size", "11.5");
      label.classList.add("lyceum-node-label");
      const lines = wrapLabel(n.id, 22, 2);
      lines.forEach((ln, idx) => {
        const tspan = document.createElementNS(SVG_NS, "tspan");
        tspan.setAttribute("x", "0");
        tspan.setAttribute("dy", idx === 0 ? "0" : "14");
        tspan.textContent = ln;
        label.appendChild(tspan);
      });
      g.appendChild(label);

      g.addEventListener("mouseenter", () => {
        if (this.draggingNodeId || this.isPanning) return;
        this.hoveredSkillId = n.id;
        this.renderGraphElements();
      });
      g.addEventListener("mouseleave", () => {
        if (this.hoveredSkillId === n.id) {
          this.hoveredSkillId = null;
          this.renderGraphElements();
        }
      });
      g.addEventListener("click", (evt: MouseEvent) => {
        evt.stopPropagation();
        if (this.dragMoved) return;
        if (evt.metaKey || evt.ctrlKey) {
          void this.app.workspace.openLinkText(n.path, "", true);
          return;
        }
        this.selectedSkillId = n.id;
        this.renderInspector();
        this.renderGraphElements();
      });
      g.addEventListener("dblclick", (evt: MouseEvent) => {
        evt.stopPropagation();
        void this.app.workspace.openLinkText(n.path, "", false);
      });

      this.nodesG.appendChild(g);
    }
  }

  private renderInspector(): void {
    this.inspectorEl.empty();
    const node = this.snapshot?.nodes.find((n) => n.id === this.selectedSkillId);
    if (!node) {
      this.inspectorEl.addClass("is-hidden");
      return;
    }
    this.inspectorEl.removeClass("is-hidden");

    const head = this.inspectorEl.createDiv({ cls: "lyceum-insp-head" });
    head.createEl("h3", { text: node.id, cls: "lyceum-insp-title" });
    const closeBtn = head.createEl("button", { text: "×", cls: "lyceum-btn lyceum-close" });
    closeBtn.onclick = () => {
      this.selectedSkillId = null;
      this.renderInspector();
      this.renderGraphElements();
    };

    const meta = this.inspectorEl.createDiv({ cls: "lyceum-pills" });
    meta.createSpan({ text: node.domain, cls: "lyceum-pill" });
    meta.createSpan({ text: `phase: ${node.phase}`, cls: "lyceum-pill" });
    meta.createSpan({ text: `priority: ${node.priority}`, cls: "lyceum-pill" });
    if (node.nextReview) {
      meta.createSpan({ text: `due: ${node.nextReview}`, cls: "lyceum-pill" });
    }

    // Overall mastery progress bar (clear 0–5 explanation)
    const progWrap = this.inspectorEl.createDiv({ cls: "lyceum-prog-wrap" });
    const avgFmt = Number.isInteger(node.avgLevel) ? String(node.avgLevel) : node.avgLevel.toFixed(1);
    const atTarget = node.subskills.filter((s) => s.level >= node.targetLevel).length;
    const subSummary =
      node.subskills.length > 0
        ? ` · ${atTarget}/${node.subskills.length} subskills at goal (≥${node.targetLevel}/5)`
        : ` · Goal: ${node.targetLevel}/5`;
    progWrap.createDiv({
      text: `Avg ${avgFmt}/5 (${node.progressPct}%)${subSummary}`,
      cls: "lyceum-prog-label",
    });
    const barBg = progWrap.createDiv({ cls: "lyceum-bar-bg" });
    const barFg = barBg.createDiv({ cls: "lyceum-bar-fg" });
    barFg.style.width = `${node.progressPct}%`;
    barFg.style.backgroundColor = MASTERY_STROKE[node.mastery] ?? "#60a5fa";

    // Actions
    const actions = this.inspectorEl.createDiv({ cls: "lyceum-actions" });
    const openCard = actions.createEl("button", { text: "Open Skill Card", cls: "lyceum-btn is-primary" });
    openCard.onclick = () => void this.app.workspace.openLinkText(node.path, "", false);

    if (node.children.length > 0) {
      const zoomBtn = actions.createEl("button", {
        text: `Zoom (${node.children.length})`,
        cls: "lyceum-btn",
      });
      zoomBtn.onclick = () => {
        this.focusBranchId = node.id;
        this.renderAll(true);
      };
    }

    // Goal
    if (node.goal) {
      const sec = this.inspectorEl.createDiv({ cls: "lyceum-sec" });
      sec.createEl("h4", { text: "Goal" });
      sec.createEl("p", { text: node.goal, cls: "lyceum-goal" });
    }

    // Subskills at current timeline frame
    if (node.subskills.length > 0) {
      const sec = this.inspectorEl.createDiv({ cls: "lyceum-sec" });
      sec.createEl("h4", { text: `Subskills (${this.snapshot?.frame.label ?? ""})` });
      for (const s of node.subskills) {
        const row = sec.createDiv({ cls: "lyceum-sub-row" });
        const top = row.createDiv({ cls: "lyceum-sub-top" });
        top.createSpan({ text: s.name, cls: "lyceum-sub-name" });
        top.createSpan({
          text: `${s.level}/5 (${LEVEL_NAMES[s.level] ?? ""})`,
          cls: "lyceum-sub-score",
        });
        const sbBg = row.createDiv({ cls: "lyceum-bar-bg is-thin" });
        const sbFg = sbBg.createDiv({ cls: "lyceum-bar-fg" });
        sbFg.style.width = `${(s.level / 5) * 100}%`;
        sbFg.style.backgroundColor = MASTERY_STROKE[s.level] ?? "#64748b";
      }
    }

    // Linked evergreen Zettelkasten notes
    if (node.notes.length > 0) {
      const sec = this.inspectorEl.createDiv({ cls: "lyceum-sec" });
      sec.createEl("h4", { text: "Linked Notes" });
      const list = sec.createDiv({ cls: "lyceum-pills" });
      for (const noteTitle of node.notes) {
        const btn = list.createEl("button", { text: noteTitle, cls: "lyceum-link-pill" });
        btn.onclick = () => void this.app.workspace.openLinkText(noteTitle, node.path, false);
      }
    }

    // Common Pitfalls
    if (node.pitfalls.length > 0) {
      const sec = this.inspectorEl.createDiv({ cls: "lyceum-sec" });
      sec.createEl("h4", { text: "Common Pitfalls" });
      const ul = sec.createEl("ul", { cls: "lyceum-list" });
      for (const p of node.pitfalls) ul.createEl("li", { text: p });
    }

    // Misconceptions & Checkpoints (from tutor log)
    if (node.logEntries.length > 0) {
      const sec = this.inspectorEl.createDiv({ cls: "lyceum-sec" });
      sec.createEl("h4", { text: "Misconceptions & Checkpoints" });
      const ul = sec.createEl("ul", { cls: "lyceum-list" });
      for (const entry of [...node.logEntries].reverse()) {
        ul.createEl("li", { text: entry.replace(/\*\*/g, "") });
      }
    }

    // External Sources
    if (node.sources.length > 0) {
      const sec = this.inspectorEl.createDiv({ cls: "lyceum-sec" });
      sec.createEl("h4", { text: "Sources" });
      const ul = sec.createEl("ul", { cls: "lyceum-list" });
      for (const src of node.sources) {
        const li = ul.createEl("li");
        if (src.startsWith("http://") || src.startsWith("https://")) {
          const a = li.createEl("a", { text: src, href: src });
          a.setAttr("target", "_blank");
        } else {
          li.setText(src);
        }
      }
    }

    // Skill event history up to current frame
    const cutoff = this.snapshot?.frame.cutoffEventIndex ?? -1;
    const skillEvents = this.events
      .slice(0, cutoff + 1)
      .filter((e) => e.skill.toLowerCase() === node.id.toLowerCase())
      .slice(-6)
      .reverse();
    if (skillEvents.length > 0) {
      const sec = this.inspectorEl.createDiv({ cls: "lyceum-sec" });
      sec.createEl("h4", { text: "History (up to frame)" });
      const ul = sec.createEl("ul", { cls: "lyceum-list lyceum-history" });
      for (const ev of skillEvents) {
        const sub = ev.subskill ? ` · ${ev.subskill}` : "";
        ul.createEl("li", {
          text: `${ev.date} [${ev.kind}] L${ev.prev_level}→L${ev.new_level}${sub}`,
        });
      }
    }
  }

  private renderTimeline(): void {
    this.timelineEl.empty();
    const total = this.frames.length;
    const frame = this.frames[this.frameIndex];

    const controls = this.timelineEl.createDiv({ cls: "lyceum-tl-controls" });

    const playBtn = controls.createEl("button", {
      text: this.playTimer !== null ? "Pause" : "Play",
      cls: `lyceum-btn ${this.playTimer !== null ? "is-active" : ""}`,
    });
    playBtn.onclick = () => {
      if (this.playTimer !== null) {
        this.stopPlayback();
        this.renderTimeline();
      } else {
        this.startPlayback();
      }
    };

    const prevBtn = controls.createEl("button", { text: "‹", cls: "lyceum-btn" });
    prevBtn.disabled = this.frameIndex <= 0;
    prevBtn.onclick = () => {
      this.stopPlayback();
      this.frameIndex = Math.max(0, this.frameIndex - 1);
      this.renderAll(false);
    };

    const nextBtn = controls.createEl("button", { text: "›", cls: "lyceum-btn" });
    nextBtn.disabled = this.frameIndex >= total - 1;
    nextBtn.onclick = () => {
      this.stopPlayback();
      this.frameIndex = Math.min(total - 1, this.frameIndex + 1);
      this.renderAll(false);
    };

    // Slider
    const slider = this.timelineEl.createEl("input", {
      type: "range",
      cls: "lyceum-slider",
    });
    slider.min = "0";
    slider.max = String(Math.max(0, total - 1));
    slider.value = String(this.frameIndex);
    slider.disabled = total <= 1;
    slider.oninput = () => {
      this.stopPlayback();
      this.frameIndex = Number(slider.value);
      this.renderAll(false);
    };

    // Steps vs Days toggle
    const granGrp = this.timelineEl.createDiv({ cls: "lyceum-btn-group" });
    for (const g of ["steps", "days"] as TimelineGranularity[]) {
      const btn = granGrp.createEl("button", {
        text: g === "steps" ? "Steps" : "Days",
        cls: `lyceum-btn ${this.granularity === g ? "is-active" : ""}`,
      });
      btn.onclick = () => {
        this.stopPlayback();
        this.granularity = g;
        this.granularityUserPicked = true;
        this.frames = buildTimelineFrames(this.skills, this.events, this.granularity);
        this.frameIndex = Math.max(0, this.frames.length - 1);
        this.renderAll(false);
      };
    }

    const summary = this.timelineEl.createDiv({
      cls: "lyceum-tl-summary",
      text: frame ? `${this.frameIndex + 1}/${total} · ${frame.summary}` : "No events yet",
    });
    summary.title = frame?.summary ?? "";
  }

  private startPlayback(): void {
    if (this.frames.length <= 1) return;
    if (this.frameIndex >= this.frames.length - 1) {
      this.frameIndex = 0;
    }
    this.renderAll(false);
    this.playTimer = window.setInterval(() => {
      if (this.frameIndex >= this.frames.length - 1) {
        this.stopPlayback();
        this.renderTimeline();
        return;
      }
      this.frameIndex += 1;
      this.renderAll(false);
    }, 650);
  }

  private stopPlayback(): void {
    if (this.playTimer !== null) {
      window.clearInterval(this.playTimer);
      this.playTimer = null;
    }
  }

  private fitToView(): void {
    const { nodes } = this.visibleNodesAndEdges();
    const rect = this.svgEl.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;
    if (nodes.length === 0) {
      this.panX = rect.width / 2;
      this.panY = rect.height / 2;
      this.zoom = 1;
      this.applyTransform();
      return;
    }
    const pad = 90;
    const minX = Math.min(...nodes.map((n) => n.x)) - pad;
    const maxX = Math.max(...nodes.map((n) => n.x)) + pad;
    const minY = Math.min(...nodes.map((n) => n.y)) - pad;
    const maxY = Math.max(...nodes.map((n) => n.y)) + pad;
    const w = Math.max(120, maxX - minX);
    const h = Math.max(120, maxY - minY);
    this.zoom = Math.max(0.35, Math.min(1.4, Math.min(rect.width / w, rect.height / h)));
    this.panX = rect.width / 2 - ((minX + maxX) / 2) * this.zoom;
    this.panY = rect.height / 2 - ((minY + maxY) / 2) * this.zoom;
    this.applyTransform();
  }

  private applyTransform(): void {
    this.viewportG.setAttribute(
      "transform",
      `translate(${this.panX}, ${this.panY}) scale(${this.zoom})`
    );
  }
}

function wrapLabel(text: string, maxChars: number, maxLines: number): string[] {
  const words = text.split(/\s+/);
  const lines: string[] = [];
  let current = "";
  for (const w of words) {
    const next = current ? `${current} ${w}` : w;
    if (next.length <= maxChars) {
      current = next;
    } else {
      if (current) lines.push(current);
      current = w;
      if (lines.length === maxLines - 1) break;
    }
  }
  if (current) lines.push(current);
  if (lines.length > maxLines) {
    lines.length = maxLines;
  }
  const last = lines[lines.length - 1] ?? "";
  if (last.length > maxChars + 2) {
    lines[lines.length - 1] = last.slice(0, maxChars) + "…";
  }
  return lines;
}
