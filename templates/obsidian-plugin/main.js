var __defProp = Object.defineProperty;
var __getOwnPropDesc = Object.getOwnPropertyDescriptor;
var __getOwnPropNames = Object.getOwnPropertyNames;
var __hasOwnProp = Object.prototype.hasOwnProperty;
var __export = (target, all) => {
  for (var name in all)
    __defProp(target, name, { get: all[name], enumerable: true });
};
var __copyProps = (to, from, except, desc) => {
  if (from && typeof from === "object" || typeof from === "function") {
    for (let key of __getOwnPropNames(from))
      if (!__hasOwnProp.call(to, key) && key !== except)
        __defProp(to, key, { get: () => from[key], enumerable: !(desc = __getOwnPropDesc(from, key)) || desc.enumerable });
  }
  return to;
};
var __toCommonJS = (mod) => __copyProps(__defProp({}, "__esModule", { value: true }), mod);

// src/main.ts
var main_exports = {};
__export(main_exports, {
  default: () => LyceumPlugin
});
module.exports = __toCommonJS(main_exports);
var import_obsidian2 = require("obsidian");

// src/types.ts
var DEFAULT_SETTINGS = {
  learningDir: "Learning",
  defaultLayout: "force",
  showSubskillRings: true
};

// src/view.ts
var import_obsidian = require("obsidian");

// src/model.ts
var WIKILINK_RE = /\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|[^\]]+)?\]\]/;
function extractWikilink(raw) {
  const trimmed = String(raw ?? "").trim();
  const match = WIKILINK_RE.exec(trimmed);
  const target = match ? match[1].trim() : trimmed;
  const slash = target.lastIndexOf("/");
  return slash >= 0 ? target.slice(slash + 1) : target;
}
function parseEventsJsonl(text) {
  const out = [];
  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || !line.startsWith("{")) continue;
    try {
      const parsed = JSON.parse(line);
      if (parsed && typeof parsed.skill === "string" && typeof parsed.date === "string") {
        out.push(parsed);
      }
    } catch {
    }
  }
  out.sort((a, b) => (a.ts || a.date).localeCompare(b.ts || b.date));
  return out;
}
function extractSection(body, heading) {
  const escaped = heading.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const re = new RegExp(`^##\\s+${escaped}\\s*\\n([\\s\\S]*?)(?=^##\\s+|$)`, "m");
  const m = re.exec(body);
  return m ? m[1].trim() : "";
}
function extractBullets(sectionText) {
  return sectionText.split(/\r?\n/).map((l) => l.trim()).filter((l) => l.startsWith("- ") || l.startsWith("* ")).map((l) => l.slice(2).trim()).filter((l) => l.length > 0 && !(l.startsWith("*(") && l.endsWith(")*")));
}
function buildTimelineFrames(skills, events, granularity) {
  const createdDates = skills.map((s) => s.created).filter((d) => Boolean(d)).sort();
  const firstDate = [createdDates[0], events[0]?.date].filter((d) => Boolean(d)).sort()[0] ?? (/* @__PURE__ */ new Date()).toISOString().slice(0, 10);
  if (events.length === 0) {
    return [
      {
        index: 0,
        label: firstDate,
        date: firstDate,
        cutoffEventIndex: -1,
        summary: `${skills.length} skill(s) initialized`,
        highlightedSkills: []
      }
    ];
  }
  if (granularity === "days") {
    const dateSet = /* @__PURE__ */ new Set();
    for (const s of skills) if (s.created) dateSet.add(s.created);
    for (const e of events) if (e.date) dateSet.add(e.date);
    const dates = Array.from(dateSet).sort();
    return dates.map((d, idx) => {
      let cutoff = -1;
      const touched = /* @__PURE__ */ new Set();
      let count = 0;
      for (let i = 0; i < events.length; i++) {
        if (events[i].date <= d) cutoff = i;
        if (events[i].date === d) {
          touched.add(events[i].skill);
          count++;
        }
      }
      return {
        index: idx,
        label: d,
        date: d,
        cutoffEventIndex: cutoff,
        summary: count > 0 ? `${d} \xB7 ${count} event(s) across ${touched.size} skill(s)` : `${d} \xB7 skills added`,
        highlightedSkills: Array.from(touched)
      };
    });
  }
  const frames = [
    {
      index: 0,
      label: `Start (${firstDate})`,
      date: firstDate,
      cutoffEventIndex: -1,
      summary: `Initial graph (${firstDate})`,
      highlightedSkills: []
    }
  ];
  for (let i = 0; i < events.length; i++) {
    const e = events[i];
    const sub = e.subskill ? ` \xB7 ${e.subskill}` : "";
    frames.push({
      index: i + 1,
      label: `${e.date} #${i + 1}`,
      date: e.date,
      cutoffEventIndex: i,
      summary: `${e.date} \xB7 ${e.skill}${sub} (${e.kind}: L${e.prev_level}\u2192L${e.new_level})`,
      highlightedSkills: [e.skill]
    });
  }
  return frames;
}
function chooseDefaultGranularity(events) {
  const uniqueDays = new Set(events.map((e) => e.date).filter(Boolean));
  return uniqueDays.size <= 3 ? "steps" : "days";
}
function rollUpMastery(levels, targetLevel) {
  if (levels.length === 0) return 0;
  const minLvl = Math.min(...levels);
  const avgFloor = Math.floor(levels.reduce((a, b) => a + b, 0) / levels.length);
  if (minLvl >= targetLevel) return minLvl;
  return Math.min(Math.max(0, targetLevel - 1), avgFloor);
}
function computePhase(mastery, targetLevel, priority, reviewPolicy) {
  if (priority === "parked") return "parked";
  if (priority === "maintain") return "maintain";
  if (mastery >= targetLevel) return reviewPolicy === "none" ? "complete" : "review";
  return "learn";
}
function buildGraphSnapshot(skills, events, frame, layoutMode = "force", pinnedPositions) {
  const byLower = /* @__PURE__ */ new Map();
  for (const s of skills) byLower.set(s.id.toLowerCase(), s);
  const firstEventDate = /* @__PURE__ */ new Map();
  for (const e of events) {
    const key = e.skill.toLowerCase();
    if (!firstEventDate.has(key) || e.date < (firstEventDate.get(key) ?? "")) {
      firstEventDate.set(key, e.date);
    }
  }
  const subLevels = /* @__PURE__ */ new Map();
  const cardMastery = /* @__PURE__ */ new Map();
  const lastEventBySkill = /* @__PURE__ */ new Map();
  for (let i = 0; i <= frame.cutoffEventIndex && i < events.length; i++) {
    const e = events[i];
    const key = e.skill.toLowerCase();
    lastEventBySkill.set(key, e);
    if (e.subskill) {
      let sm = subLevels.get(key);
      if (!sm) {
        sm = /* @__PURE__ */ new Map();
        subLevels.set(key, sm);
      }
      sm.set(e.subskill.toLowerCase(), e.new_level);
    }
    if (typeof e.skill_mastery === "number") {
      cardMastery.set(key, e.skill_mastery);
    } else if (!e.subskill && typeof e.new_level === "number") {
      cardMastery.set(key, e.new_level);
    }
  }
  const isLatest = frame.cutoffEventIndex >= events.length - 1;
  const highlightSet = new Set(frame.highlightedSkills.map((s) => s.toLowerCase()));
  const nodes = [];
  const visibleLower = /* @__PURE__ */ new Set();
  for (const s of skills) {
    const key = s.id.toLowerCase();
    const born = s.created ?? firstEventDate.get(key) ?? null;
    if (born && born > frame.date) continue;
    visibleLower.add(key);
    const replaySubs = subLevels.get(key);
    const resolvedSubs = s.subskills.map((sub) => {
      let lvl = 0;
      if (isLatest && events.length === 0) {
        lvl = sub.level;
      } else if (replaySubs && replaySubs.has(sub.name.toLowerCase())) {
        lvl = replaySubs.get(sub.name.toLowerCase()) ?? 0;
      } else if (isLatest && !replaySubs) {
        lvl = sub.level;
      }
      return { name: sub.name, level: lvl };
    });
    let mastery = 0;
    if (events.length === 0) {
      mastery = s.mastery;
    } else if (cardMastery.has(key)) {
      mastery = cardMastery.get(key) ?? 0;
    } else if (resolvedSubs.length > 0) {
      mastery = rollUpMastery(
        resolvedSubs.map((x) => x.level),
        s.targetLevel
      );
    } else if (isLatest) {
      mastery = s.mastery;
    }
    const avgLevel = resolvedSubs.length > 0 ? Math.round(resolvedSubs.reduce((acc, x) => acc + x.level, 0) / resolvedSubs.length * 10) / 10 : mastery;
    const progressPct = resolvedSubs.length > 0 ? Math.round(resolvedSubs.reduce((acc, x) => acc + x.level, 0) / (5 * resolvedSubs.length) * 100) : Math.round(mastery / 5 * 100);
    nodes.push({
      id: s.id,
      path: s.path,
      domain: s.domain,
      created: born,
      mastery,
      avgLevel,
      targetLevel: s.targetLevel,
      progressPct,
      priority: s.priority,
      phase: computePhase(mastery, s.targetLevel, s.priority, s.reviewPolicy),
      learnPolicy: s.learnPolicy,
      reviewPolicy: s.reviewPolicy,
      partOf: s.partOf,
      children: [],
      isUmbrella: false,
      isDue: Boolean(s.nextReview && s.nextReview <= frame.date && s.priority !== "parked" && s.reviewPolicy !== "none"),
      dependsOn: s.dependsOn,
      related: s.related,
      notes: s.notes,
      sources: s.sources,
      nextReview: s.nextReview,
      goal: s.goal,
      pitfalls: s.pitfalls,
      logEntries: s.logEntries,
      subskills: resolvedSubs,
      lastEvent: lastEventBySkill.get(key) ?? null,
      isHighlighted: highlightSet.has(key),
      x: 0,
      y: 0
    });
  }
  const edges = [];
  const seenDep = /* @__PURE__ */ new Set();
  const seenPart = /* @__PURE__ */ new Set();
  const seenRel = /* @__PURE__ */ new Set();
  const nodeById = /* @__PURE__ */ new Map();
  for (const n of nodes) nodeById.set(n.id, n);
  for (const n of nodes) {
    for (const rawPar of n.partOf) {
      const parent = byLower.get(rawPar.toLowerCase());
      if (!parent || !visibleLower.has(parent.id.toLowerCase()) || parent.id === n.id) continue;
      const edgeKey = `${parent.id}==>${n.id}`;
      if (!seenPart.has(edgeKey)) {
        seenPart.add(edgeKey);
        edges.push({ source: parent.id, target: n.id, kind: "part_of" });
        nodeById.get(parent.id)?.children.push(n.id);
      }
    }
    for (const rawDep of n.dependsOn) {
      const target = byLower.get(rawDep.toLowerCase());
      if (!target || !visibleLower.has(target.id.toLowerCase()) || target.id === n.id) continue;
      const edgeKey = `${target.id}-->${n.id}`;
      if (!seenDep.has(edgeKey)) {
        seenDep.add(edgeKey);
        edges.push({ source: target.id, target: n.id, kind: "depends_on" });
      }
    }
    for (const rawRel of n.related) {
      const target = byLower.get(rawRel.toLowerCase());
      if (!target || !visibleLower.has(target.id.toLowerCase()) || target.id === n.id) continue;
      const pair = [n.id, target.id].sort().join("<->");
      if (!seenRel.has(pair)) {
        seenRel.add(pair);
        edges.push({ source: n.id, target: target.id, kind: "related" });
      }
    }
  }
  for (const n of nodes) {
    n.isUmbrella = n.children.length > 0 && n.subskills.length === 0 && n.lastEvent === null;
  }
  for (const n of nodes) {
    if (!n.isUmbrella) continue;
    const descIds = collectDescendants(nodeById, n.id);
    const leaves = Array.from(descIds).map((id) => nodeById.get(id)).filter((c) => Boolean(c && !c.isUmbrella));
    if (leaves.length > 0) {
      n.progressPct = Math.round(leaves.reduce((acc, c) => acc + c.progressPct, 0) / leaves.length);
      n.avgLevel = Math.round(leaves.reduce((acc, c) => acc + c.avgLevel, 0) / leaves.length * 10) / 10;
      n.mastery = Math.floor(n.avgLevel);
    }
  }
  computeLayout(nodes, edges, layoutMode, pinnedPositions);
  const domains = Array.from(new Set(nodes.map((n) => n.domain))).sort();
  return { frame, nodes, edges, domains };
}
function collectDescendants(nodeById, rootId) {
  const seen = /* @__PURE__ */ new Set();
  const stack = [...nodeById.get(rootId)?.children ?? []];
  while (stack.length > 0) {
    const cur = stack.pop();
    if (seen.has(cur) || cur === rootId) continue;
    seen.add(cur);
    const node = nodeById.get(cur);
    if (node) stack.push(...node.children);
  }
  return seen;
}
function buildAncestorBreadcrumb(nodes, focusId) {
  const byLower = /* @__PURE__ */ new Map();
  for (const n of nodes) byLower.set(n.id.toLowerCase(), n);
  const trail = [];
  const visited = /* @__PURE__ */ new Set();
  let cur = byLower.get(focusId.toLowerCase());
  while (cur && !visited.has(cur.id)) {
    visited.add(cur.id);
    trail.unshift(cur.id);
    const firstPar = cur.partOf[0];
    cur = firstPar ? byLower.get(firstPar.toLowerCase()) : void 0;
  }
  return trail;
}
function hashSeed(str) {
  let h = 2166136261;
  for (let i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0) / 4294967295;
}
function computeLayout(nodes, edges, mode, pinnedPositions) {
  if (nodes.length === 0) return;
  const prereqs = /* @__PURE__ */ new Map();
  for (const n of nodes) prereqs.set(n.id, []);
  for (const e of edges) {
    if (e.kind === "depends_on" || e.kind === "part_of") {
      prereqs.get(e.target)?.push(e.source);
    }
  }
  const depth = /* @__PURE__ */ new Map();
  const visiting = /* @__PURE__ */ new Set();
  const getDepth = (id) => {
    if (depth.has(id)) return depth.get(id);
    if (visiting.has(id)) return 0;
    visiting.add(id);
    const deps = prereqs.get(id) ?? [];
    const d = deps.length === 0 ? 0 : Math.max(...deps.map(getDepth)) + 1;
    visiting.delete(id);
    depth.set(id, d);
    return d;
  };
  for (const n of nodes) getDepth(n.id);
  const byCol = /* @__PURE__ */ new Map();
  for (const n of nodes) {
    const col = depth.get(n.id) ?? 0;
    const arr = byCol.get(col) ?? [];
    arr.push(n);
    byCol.set(col, arr);
  }
  const colSpacing = 240;
  const rowSpacing = 145;
  const cols = Array.from(byCol.keys()).sort((a, b) => a - b);
  for (const col of cols) {
    const group = byCol.get(col).sort((a, b) => a.domain.localeCompare(b.domain) || a.id.localeCompare(b.id));
    const offsetY = -((group.length - 1) * rowSpacing) / 2;
    group.forEach((n, idx) => {
      n.x = col * colSpacing;
      n.y = offsetY + idx * rowSpacing;
    });
  }
  if (mode === "force" && nodes.length > 1) {
    const pos = /* @__PURE__ */ new Map();
    for (const n of nodes) {
      const jitterX = (hashSeed(n.id + "x") - 0.5) * 40;
      const jitterY = (hashSeed(n.id + "y") - 0.5) * 40;
      pos.set(n.id, { x: n.x + jitterX, y: n.y + jitterY, vx: 0, vy: 0 });
    }
    const repulsion = 26e3;
    const idealLen = 195;
    const springK = 0.032;
    const centerPull = 4e-3;
    for (let iter = 0; iter < 110; iter++) {
      for (let i = 0; i < nodes.length; i++) {
        const a = pos.get(nodes[i].id);
        for (let j = i + 1; j < nodes.length; j++) {
          const b = pos.get(nodes[j].id);
          let dx = a.x - b.x;
          let dy = a.y - b.y;
          const distSq = dx * dx + dy * dy + 1;
          const dist = Math.sqrt(distSq);
          const force = repulsion / distSq;
          dx /= dist;
          dy /= dist;
          a.vx += dx * force;
          a.vy += dy * force;
          b.vx -= dx * force;
          b.vy -= dy * force;
        }
      }
      for (const e of edges) {
        const a = pos.get(e.source);
        const b = pos.get(e.target);
        if (!a || !b) continue;
        const dx = b.x - a.x;
        const dy = b.y - a.y;
        const dist = Math.sqrt(dx * dx + dy * dy) || 1;
        const k = e.kind === "depends_on" ? springK : springK * 0.55;
        const delta = (dist - idealLen) * k;
        const fx = dx / dist * delta;
        const fy = dy / dist * delta;
        a.vx += fx;
        a.vy += fy;
        b.vx -= fx;
        b.vy -= fy;
        if (e.kind === "depends_on" && b.x < a.x + 70) {
          a.vx -= 1.2;
          b.vx += 1.2;
        }
      }
      for (const n of nodes) {
        const p = pos.get(n.id);
        p.vx = (p.vx - p.x * centerPull) * 0.82;
        p.vy = (p.vy - p.y * centerPull) * 0.82;
        p.x += Math.max(-28, Math.min(28, p.vx));
        p.y += Math.max(-28, Math.min(28, p.vy));
      }
    }
    for (const n of nodes) {
      const p = pos.get(n.id);
      n.x = Math.round(p.x);
      n.y = Math.round(p.y);
    }
  }
  if (pinnedPositions) {
    for (const n of nodes) {
      const pin = pinnedPositions.get(n.id);
      if (pin) {
        n.x = pin.x;
        n.y = pin.y;
      }
    }
  }
}

// src/vault.ts
function toStringList(val) {
  if (Array.isArray(val)) {
    return val.map((x) => String(x ?? "").trim()).filter(Boolean);
  }
  if (typeof val === "string" && val.trim()) {
    return [val.trim()];
  }
  return [];
}
function toIsoDate(val) {
  if (!val) return null;
  const s = String(val).trim();
  const m = /^(\d{4}-\d{2}-\d{2})/.exec(s);
  return m ? m[1] : null;
}
function toPriority(val) {
  const s = String(val ?? "normal").trim().toLowerCase();
  if (s === "high" || s === "normal" || s === "maintain" || s === "parked") return s;
  return "normal";
}
function parseSubskills(raw) {
  if (!Array.isArray(raw)) return [];
  const out = [];
  for (const item of raw) {
    if (item && typeof item === "object" && "name" in item) {
      const obj = item;
      const name = String(obj.name ?? "").trim();
      if (!name) continue;
      out.push({
        name,
        level: Math.max(0, Math.min(5, Number(obj.level ?? 0) || 0)),
        checks: Math.max(0, Number(obj.checks ?? 0) || 0),
        unprompted: Boolean(obj.unprompted)
      });
    }
  }
  return out;
}
async function loadVaultSkills(app, learningDir) {
  const prefix = `${learningDir.replace(/\/+$/, "")}/Skills/`;
  const files = app.vault.getMarkdownFiles().filter((f) => f.path.startsWith(prefix)).sort((a, b) => a.basename.localeCompare(b.basename));
  const cards = [];
  for (const file of files) {
    const cache = app.metadataCache.getFileCache(file);
    const fm = cache?.frontmatter ?? {};
    const typeStr = String(fm.type ?? "").trim().toLowerCase();
    if (typeStr !== "skill" && !fm.skill) continue;
    let body = "";
    try {
      const fullText = await app.vault.cachedRead(file);
      body = fullText.replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n?/, "");
    } catch {
      body = "";
    }
    const goalRaw = extractSection(body, "Goal");
    const goal = goalRaw.startsWith("*(") && goalRaw.endsWith(")*") ? "" : goalRaw;
    const pitfalls = extractBullets(extractSection(body, "Common Pitfalls"));
    const logSection = extractSection(body, "Misconceptions & Checkpoints");
    const logEntries = extractBullets(logSection);
    cards.push({
      id: file.basename,
      path: file.path,
      created: toIsoDate(fm.created),
      domain: String(fm.domain ?? "General").trim() || "General",
      mastery: Math.max(0, Math.min(5, Number(fm.mastery ?? 0) || 0)),
      targetLevel: Math.max(1, Math.min(5, Number(fm.target_level ?? 4) || 4)),
      priority: toPriority(fm.priority),
      status: String(fm.status ?? "active").trim().toLowerCase(),
      learnPolicy: String(fm.learn_policy ?? fm.learning_policy ?? "lyceum-default").trim(),
      reviewPolicy: String(fm.review_policy ?? "anki-recall").trim().toLowerCase(),
      notePolicy: String(fm.note_policy ?? "ask").trim().toLowerCase(),
      grounding: String(fm.grounding ?? "guided").trim().toLowerCase(),
      deadline: toIsoDate(fm.deadline),
      partOf: toStringList(fm.part_of).map(extractWikilink),
      dependsOn: toStringList(fm.depends_on).map(extractWikilink),
      related: toStringList(fm.related).map(extractWikilink),
      notes: toStringList(fm.notes).map(extractWikilink),
      sources: toStringList(fm.sources),
      lastTested: toIsoDate(fm.last_tested),
      nextReview: toIsoDate(fm.next_review),
      subskills: parseSubskills(fm.subskills),
      goal,
      pitfalls,
      logEntries
    });
  }
  return cards;
}
async function loadVaultEvents(app, learningDir) {
  const base = learningDir.replace(/\/+$/, "");
  for (const rel of [`${base}/events.jsonl`, `${base}/reviews.jsonl`]) {
    try {
      if (await app.vault.adapter.exists(rel)) {
        const text = await app.vault.adapter.read(rel);
        return parseEventsJsonl(text);
      }
    } catch {
    }
  }
  return [];
}

// src/view.ts
var LYCEUM_GRAPH_VIEW = "lyceum-skill-graph-view";
var SVG_NS = "http://www.w3.org/2000/svg";
var MASTERY_FILL = {
  0: "#374151",
  1: "#475569",
  2: "#b45309",
  3: "#d97706",
  4: "#2563eb",
  5: "#16a34a"
};
var MASTERY_STROKE = {
  0: "#6b7280",
  1: "#38bdf8",
  2: "#f59e0b",
  3: "#fbbf24",
  4: "#60a5fa",
  5: "#4ade80"
};
var LEVEL_NAMES = {
  0: "unaware",
  1: "exposed",
  2: "following",
  3: "guided",
  4: "independent",
  5: "teachable"
};
var LyceumGraphView = class extends import_obsidian.ItemView {
  constructor(leaf, plugin) {
    super(leaf);
    this.skills = [];
    this.events = [];
    this.frames = [];
    this.granularity = "steps";
    this.granularityUserPicked = false;
    this.frameIndex = 0;
    this.domainFilter = "all";
    this.phaseFilter = "all";
    this.searchQuery = "";
    this.focusBranchId = null;
    this.showPrereqs = true;
    this.showPartOf = true;
    this.showRelated = true;
    this.selectedSkillId = null;
    this.hoveredSkillId = null;
    this.pinnedPositions = /* @__PURE__ */ new Map();
    this.snapshot = null;
    // Viewport transform
    this.panX = 0;
    this.panY = 0;
    this.zoom = 1;
    this.hasFittedOnce = false;
    // Playback timer
    this.playTimer = null;
    // Interaction state
    this.draggingNodeId = null;
    this.isPanning = false;
    this.dragStartX = 0;
    this.dragStartY = 0;
    this.dragOriginX = 0;
    this.dragOriginY = 0;
    this.dragMoved = false;
    this.plugin = plugin;
    this.layoutMode = plugin.settings.defaultLayout;
  }
  getViewType() {
    return LYCEUM_GRAPH_VIEW;
  }
  getDisplayText() {
    return "Lyceum Skill Graph";
  }
  getIcon() {
    return "git-fork";
  }
  async onOpen() {
    const container = this.containerEl.children[1];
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
  async onClose() {
    this.stopPlayback();
  }
  async reloadData(snapToLatest = false) {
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
  buildSvg() {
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
  attachPointerHandlers() {
    this.svgEl.addEventListener("wheel", (evt) => {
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
    this.svgEl.addEventListener("pointerdown", (evt) => {
      const target = evt.target;
      const nodeEl = target?.closest("[data-skill-id]");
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
    this.svgEl.addEventListener("pointermove", (evt) => {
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
    const endDrag = (evt) => {
      if (this.draggingNodeId || this.isPanning) {
        try {
          this.svgEl.releasePointerCapture(evt.pointerId);
        } catch {
        }
      }
      if (!this.dragMoved && this.isPanning) {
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
  renderAll(fitViewport = false) {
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
  visibleNodesAndEdges() {
    if (!this.snapshot) return { nodes: [], edges: [] };
    const q = this.searchQuery.trim().toLowerCase();
    let branchAllowed = null;
    if (this.focusBranchId) {
      const byId = /* @__PURE__ */ new Map();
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
  renderBreadcrumbs() {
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
      this.breadcrumbEl.createSpan({ text: "\u203A", cls: "lyceum-crumb-sep" });
      const btn = this.breadcrumbEl.createEl("button", {
        text: id,
        cls: `lyceum-crumb ${id === this.focusBranchId ? "is-current" : ""}`
      });
      btn.onclick = () => {
        this.focusBranchId = id;
        this.renderAll(true);
      };
    }
  }
  renderToolbar() {
    this.toolbarEl.empty();
    const layoutGrp = this.toolbarEl.createDiv({ cls: "lyceum-btn-group" });
    for (const mode of ["force", "layered"]) {
      const btn = layoutGrp.createEl("button", {
        text: mode === "force" ? "Graph" : "DAG",
        cls: `lyceum-btn ${this.layoutMode === mode ? "is-active" : ""}`
      });
      btn.onclick = () => {
        this.layoutMode = mode;
        this.pinnedPositions.clear();
        this.renderAll(true);
      };
    }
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
    const phaseSel = this.toolbarEl.createEl("select", { cls: "lyceum-select" });
    const phases = [
      { val: "all", label: "All phases" },
      { val: "due", label: "Due now" },
      { val: "learn", label: "Learn" },
      { val: "review", label: "Review" },
      { val: "maintain", label: "Maintain" },
      { val: "complete", label: "Complete" },
      { val: "parked", label: "Parked" }
    ];
    for (const p of phases) {
      const opt = phaseSel.createEl("option", { value: p.val, text: p.label });
      if (p.val === this.phaseFilter) opt.selected = true;
    }
    phaseSel.onchange = () => {
      this.phaseFilter = phaseSel.value;
      this.renderGraphElements();
    };
    const edgeGrp = this.toolbarEl.createDiv({ cls: "lyceum-btn-group" });
    const edgeDefs = [
      ["Prereqs", this.showPrereqs, () => {
        this.showPrereqs = !this.showPrereqs;
      }],
      ["Part-of", this.showPartOf, () => {
        this.showPartOf = !this.showPartOf;
      }],
      ["Related", this.showRelated, () => {
        this.showRelated = !this.showRelated;
      }]
    ];
    for (const [label, active, toggle] of edgeDefs) {
      const b = edgeGrp.createEl("button", {
        text: label,
        cls: `lyceum-btn ${active ? "is-active" : ""}`
      });
      b.onclick = () => {
        toggle();
        this.renderToolbar();
        this.renderGraphElements();
      };
    }
    const search = this.toolbarEl.createEl("input", {
      type: "search",
      placeholder: "Filter skills / subskills\u2026",
      cls: "lyceum-search",
      value: this.searchQuery
    });
    search.oninput = () => {
      this.searchQuery = search.value;
      this.renderGraphElements();
    };
    const spacer = this.toolbarEl.createDiv({ cls: "lyceum-spacer" });
    spacer.setText("");
    const legend = this.toolbarEl.createDiv({ cls: "lyceum-legend" });
    const items = [
      ["0 Unaware", MASTERY_STROKE[0]],
      ["1 Exposed", MASTERY_STROKE[1]],
      ["2\u20133 Learning", MASTERY_STROKE[3]],
      ["4 Independent", MASTERY_STROKE[4]],
      ["5 Teachable", MASTERY_STROKE[5]]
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
  renderGraphElements() {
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
    const byId = /* @__PURE__ */ new Map();
    for (const n of nodes) byId.set(n.id, n);
    const activeFocus = this.hoveredSkillId ?? this.selectedSkillId;
    const neighbors = /* @__PURE__ */ new Set();
    if (activeFocus) {
      neighbors.add(activeFocus);
      for (const e of edges) {
        if (e.source === activeFocus) neighbors.add(e.target);
        if (e.target === activeFocus) neighbors.add(e.source);
      }
    }
    const nodeRadius = 26;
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
      const isRelFocus = activeFocus !== null && (e.source === activeFocus || e.target === activeFocus);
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
      if (n.isHighlighted) {
        const halo = document.createElementNS(SVG_NS, "circle");
        halo.setAttribute("r", String(ringRadius + 7));
        halo.setAttribute("fill", "none");
        halo.setAttribute("stroke", "var(--interactive-accent)");
        halo.setAttribute("stroke-width", "2.5");
        halo.classList.add("lyceum-pulse");
        g.appendChild(halo);
      }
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
      const scoreText = document.createElementNS(SVG_NS, "text");
      scoreText.setAttribute("y", "4");
      scoreText.setAttribute("text-anchor", "middle");
      scoreText.setAttribute("fill", "#f9fafb");
      scoreText.setAttribute("font-size", "11.5");
      scoreText.setAttribute("font-weight", "600");
      scoreText.textContent = n.isUmbrella || n.subskills.length > 0 ? `${n.progressPct}%` : `${n.mastery}/5`;
      g.appendChild(scoreText);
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
      g.addEventListener("click", (evt) => {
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
      g.addEventListener("dblclick", (evt) => {
        evt.stopPropagation();
        void this.app.workspace.openLinkText(n.path, "", false);
      });
      this.nodesG.appendChild(g);
    }
  }
  renderInspector() {
    this.inspectorEl.empty();
    const node = this.snapshot?.nodes.find((n) => n.id === this.selectedSkillId);
    if (!node) {
      this.inspectorEl.addClass("is-hidden");
      return;
    }
    this.inspectorEl.removeClass("is-hidden");
    const head = this.inspectorEl.createDiv({ cls: "lyceum-insp-head" });
    head.createEl("h3", { text: node.id, cls: "lyceum-insp-title" });
    const closeBtn = head.createEl("button", { text: "\xD7", cls: "lyceum-btn lyceum-close" });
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
    const progWrap = this.inspectorEl.createDiv({ cls: "lyceum-prog-wrap" });
    const avgFmt = Number.isInteger(node.avgLevel) ? String(node.avgLevel) : node.avgLevel.toFixed(1);
    const atTarget = node.subskills.filter((s) => s.level >= node.targetLevel).length;
    const subSummary = node.subskills.length > 0 ? ` \xB7 ${atTarget}/${node.subskills.length} subskills at goal (\u2265${node.targetLevel}/5)` : ` \xB7 Goal: ${node.targetLevel}/5`;
    progWrap.createDiv({
      text: `Avg ${avgFmt}/5 (${node.progressPct}%)${subSummary}`,
      cls: "lyceum-prog-label"
    });
    const barBg = progWrap.createDiv({ cls: "lyceum-bar-bg" });
    const barFg = barBg.createDiv({ cls: "lyceum-bar-fg" });
    barFg.style.width = `${node.progressPct}%`;
    barFg.style.backgroundColor = MASTERY_STROKE[node.mastery] ?? "#60a5fa";
    const actions = this.inspectorEl.createDiv({ cls: "lyceum-actions" });
    const openCard = actions.createEl("button", { text: "Open Skill Card", cls: "lyceum-btn is-primary" });
    openCard.onclick = () => void this.app.workspace.openLinkText(node.path, "", false);
    if (node.children.length > 0) {
      const zoomBtn = actions.createEl("button", {
        text: `Zoom (${node.children.length})`,
        cls: "lyceum-btn"
      });
      zoomBtn.onclick = () => {
        this.focusBranchId = node.id;
        this.renderAll(true);
      };
    }
    if (node.goal) {
      const sec = this.inspectorEl.createDiv({ cls: "lyceum-sec" });
      sec.createEl("h4", { text: "Goal" });
      sec.createEl("p", { text: node.goal, cls: "lyceum-goal" });
    }
    if (node.subskills.length > 0) {
      const sec = this.inspectorEl.createDiv({ cls: "lyceum-sec" });
      sec.createEl("h4", { text: `Subskills (${this.snapshot?.frame.label ?? ""})` });
      for (const s of node.subskills) {
        const row = sec.createDiv({ cls: "lyceum-sub-row" });
        const top = row.createDiv({ cls: "lyceum-sub-top" });
        top.createSpan({ text: s.name, cls: "lyceum-sub-name" });
        top.createSpan({
          text: `${s.level}/5 (${LEVEL_NAMES[s.level] ?? ""})`,
          cls: "lyceum-sub-score"
        });
        const sbBg = row.createDiv({ cls: "lyceum-bar-bg is-thin" });
        const sbFg = sbBg.createDiv({ cls: "lyceum-bar-fg" });
        sbFg.style.width = `${s.level / 5 * 100}%`;
        sbFg.style.backgroundColor = MASTERY_STROKE[s.level] ?? "#64748b";
      }
    }
    if (node.notes.length > 0) {
      const sec = this.inspectorEl.createDiv({ cls: "lyceum-sec" });
      sec.createEl("h4", { text: "Linked Notes" });
      const list = sec.createDiv({ cls: "lyceum-pills" });
      for (const noteTitle of node.notes) {
        const btn = list.createEl("button", { text: noteTitle, cls: "lyceum-link-pill" });
        btn.onclick = () => void this.app.workspace.openLinkText(noteTitle, node.path, false);
      }
    }
    if (node.pitfalls.length > 0) {
      const sec = this.inspectorEl.createDiv({ cls: "lyceum-sec" });
      sec.createEl("h4", { text: "Common Pitfalls" });
      const ul = sec.createEl("ul", { cls: "lyceum-list" });
      for (const p of node.pitfalls) ul.createEl("li", { text: p });
    }
    if (node.logEntries.length > 0) {
      const sec = this.inspectorEl.createDiv({ cls: "lyceum-sec" });
      sec.createEl("h4", { text: "Misconceptions & Checkpoints" });
      const ul = sec.createEl("ul", { cls: "lyceum-list" });
      for (const entry of [...node.logEntries].reverse()) {
        ul.createEl("li", { text: entry.replace(/\*\*/g, "") });
      }
    }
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
    const cutoff = this.snapshot?.frame.cutoffEventIndex ?? -1;
    const skillEvents = this.events.slice(0, cutoff + 1).filter((e) => e.skill.toLowerCase() === node.id.toLowerCase()).slice(-6).reverse();
    if (skillEvents.length > 0) {
      const sec = this.inspectorEl.createDiv({ cls: "lyceum-sec" });
      sec.createEl("h4", { text: "History (up to frame)" });
      const ul = sec.createEl("ul", { cls: "lyceum-list lyceum-history" });
      for (const ev of skillEvents) {
        const sub = ev.subskill ? ` \xB7 ${ev.subskill}` : "";
        ul.createEl("li", {
          text: `${ev.date} [${ev.kind}] L${ev.prev_level}\u2192L${ev.new_level}${sub}`
        });
      }
    }
  }
  renderTimeline() {
    this.timelineEl.empty();
    const total = this.frames.length;
    const frame = this.frames[this.frameIndex];
    const controls = this.timelineEl.createDiv({ cls: "lyceum-tl-controls" });
    const playBtn = controls.createEl("button", {
      text: this.playTimer !== null ? "Pause" : "Play",
      cls: `lyceum-btn ${this.playTimer !== null ? "is-active" : ""}`
    });
    playBtn.onclick = () => {
      if (this.playTimer !== null) {
        this.stopPlayback();
        this.renderTimeline();
      } else {
        this.startPlayback();
      }
    };
    const prevBtn = controls.createEl("button", { text: "\u2039", cls: "lyceum-btn" });
    prevBtn.disabled = this.frameIndex <= 0;
    prevBtn.onclick = () => {
      this.stopPlayback();
      this.frameIndex = Math.max(0, this.frameIndex - 1);
      this.renderAll(false);
    };
    const nextBtn = controls.createEl("button", { text: "\u203A", cls: "lyceum-btn" });
    nextBtn.disabled = this.frameIndex >= total - 1;
    nextBtn.onclick = () => {
      this.stopPlayback();
      this.frameIndex = Math.min(total - 1, this.frameIndex + 1);
      this.renderAll(false);
    };
    const slider = this.timelineEl.createEl("input", {
      type: "range",
      cls: "lyceum-slider"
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
    const granGrp = this.timelineEl.createDiv({ cls: "lyceum-btn-group" });
    for (const g of ["steps", "days"]) {
      const btn = granGrp.createEl("button", {
        text: g === "steps" ? "Steps" : "Days",
        cls: `lyceum-btn ${this.granularity === g ? "is-active" : ""}`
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
      text: frame ? `${this.frameIndex + 1}/${total} \xB7 ${frame.summary}` : "No events yet"
    });
    summary.title = frame?.summary ?? "";
  }
  startPlayback() {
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
  stopPlayback() {
    if (this.playTimer !== null) {
      window.clearInterval(this.playTimer);
      this.playTimer = null;
    }
  }
  fitToView() {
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
    this.panX = rect.width / 2 - (minX + maxX) / 2 * this.zoom;
    this.panY = rect.height / 2 - (minY + maxY) / 2 * this.zoom;
    this.applyTransform();
  }
  applyTransform() {
    this.viewportG.setAttribute(
      "transform",
      `translate(${this.panX}, ${this.panY}) scale(${this.zoom})`
    );
  }
};
function wrapLabel(text, maxChars, maxLines) {
  const words = text.split(/\s+/);
  const lines = [];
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
    lines[lines.length - 1] = last.slice(0, maxChars) + "\u2026";
  }
  return lines;
}

// src/main.ts
var LyceumPlugin = class extends import_obsidian2.Plugin {
  constructor() {
    super(...arguments);
    this.settings = { ...DEFAULT_SETTINGS };
    this.refreshTimer = null;
  }
  async onload() {
    await this.loadSettings();
    this.registerView(LYCEUM_GRAPH_VIEW, (leaf) => new LyceumGraphView(leaf, this));
    this.addRibbonIcon("git-fork", "Open Lyceum Skill Graph", () => {
      void this.activateView();
    });
    this.addCommand({
      id: "open-skill-graph",
      name: "Open Skill Graph",
      callback: () => {
        void this.activateView();
      }
    });
    this.addSettingTab(new LyceumSettingTab(this.app, this));
    const onVaultChange = (file) => {
      const prefix = `${this.settings.learningDir.replace(/\/+$/, "")}/`;
      if (file.path.startsWith(prefix)) {
        this.scheduleRefresh();
      }
    };
    this.registerEvent(this.app.vault.on("modify", onVaultChange));
    this.registerEvent(this.app.vault.on("create", onVaultChange));
    this.registerEvent(this.app.vault.on("delete", onVaultChange));
    this.registerEvent(this.app.vault.on("rename", onVaultChange));
    this.registerEvent(
      this.app.metadataCache.on("changed", (file) => {
        const prefix = `${this.settings.learningDir.replace(/\/+$/, "")}/Skills/`;
        if (file.path.startsWith(prefix)) {
          this.scheduleRefresh();
        }
      })
    );
    this.registerEvent(
      this.app.vault.on ? this.app.vault.on("raw", ((path) => {
        const prefix = `${this.settings.learningDir.replace(/\/+$/, "")}/`;
        if (typeof path === "string" && path.startsWith(prefix)) {
          this.scheduleRefresh();
        }
      })) : this.app.vault.on("modify", onVaultChange)
    );
    this.registerDomEvent(window, "focus", () => {
      this.scheduleRefresh();
    });
  }
  onunload() {
    if (this.refreshTimer !== null) {
      window.clearTimeout(this.refreshTimer);
      this.refreshTimer = null;
    }
  }
  scheduleRefresh() {
    if (this.refreshTimer !== null) {
      window.clearTimeout(this.refreshTimer);
    }
    this.refreshTimer = window.setTimeout(() => {
      this.refreshTimer = null;
      for (const leaf of this.app.workspace.getLeavesOfType(LYCEUM_GRAPH_VIEW)) {
        if (leaf.view instanceof LyceumGraphView) {
          void leaf.view.reloadData(false);
        }
      }
    }, 300);
  }
  async activateView() {
    const { workspace } = this.app;
    let leaf = workspace.getLeavesOfType(LYCEUM_GRAPH_VIEW)[0];
    if (!leaf) {
      leaf = workspace.getLeaf("tab");
      await leaf.setViewState({ type: LYCEUM_GRAPH_VIEW, active: true });
    }
    workspace.revealLeaf(leaf);
  }
  async loadSettings() {
    this.settings = Object.assign({}, DEFAULT_SETTINGS, await this.loadData());
  }
  async saveSettings() {
    await this.saveData(this.settings);
    this.scheduleRefresh();
  }
};
var LyceumSettingTab = class extends import_obsidian2.PluginSettingTab {
  constructor(app, plugin) {
    super(app, plugin);
    this.plugin = plugin;
  }
  display() {
    const { containerEl } = this;
    containerEl.empty();
    containerEl.createEl("h2", { text: "Lyceum Skill Graph" });
    new import_obsidian2.Setting(containerEl).setName("Learning folder").setDesc("Vault-relative path containing Skills/ and events.jsonl.").addText(
      (text) => text.setPlaceholder("Learning").setValue(this.plugin.settings.learningDir).onChange(async (val) => {
        this.plugin.settings.learningDir = val.trim() || "Learning";
        await this.plugin.saveSettings();
      })
    );
    new import_obsidian2.Setting(containerEl).setName("Default layout").setDesc("Non-hierarchical force graph or layered prerequisite DAG.").addDropdown(
      (dd) => dd.addOption("force", "Graph (non-hierarchical)").addOption("layered", "Layered DAG").setValue(this.plugin.settings.defaultLayout).onChange(async (val) => {
        this.plugin.settings.defaultLayout = val;
        await this.plugin.saveSettings();
      })
    );
    new import_obsidian2.Setting(containerEl).setName("Show subskill progress rings").setDesc("Display fractional subskill completion around each skill node.").addToggle(
      (toggle) => toggle.setValue(this.plugin.settings.showSubskillRings).onChange(async (val) => {
        this.plugin.settings.showSubskillRings = val;
        await this.plugin.saveSettings();
      })
    );
  }
};
