import type {
  ActivePhase,
  GraphSnapshot,
  LayoutMode,
  LyceumEvent,
  RawSkillCard,
  SnapshotEdge,
  SnapshotNode,
  TimelineFrame,
  TimelineGranularity,
} from "./types.ts";

const WIKILINK_RE = /\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|[^\]]+)?\]\]/;

export function extractWikilink(raw: string): string {
  const trimmed = String(raw ?? "").trim();
  const match = WIKILINK_RE.exec(trimmed);
  const target = match ? match[1].trim() : trimmed;
  const slash = target.lastIndexOf("/");
  return slash >= 0 ? target.slice(slash + 1) : target;
}

export function parseEventsJsonl(text: string): LyceumEvent[] {
  const out: LyceumEvent[] = [];
  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || !line.startsWith("{")) continue;
    try {
      const parsed = JSON.parse(line) as LyceumEvent;
      if (parsed && typeof parsed.skill === "string" && typeof parsed.date === "string") {
        out.push(parsed);
      }
    } catch {
      // Skip malformed lines cleanly
    }
  }
  out.sort((a, b) => (a.ts || a.date).localeCompare(b.ts || b.date));
  return out;
}

export function extractSection(body: string, heading: string): string {
  const escaped = heading.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const re = new RegExp(`^##\\s+${escaped}\\s*\\n([\\s\\S]*?)(?=^##\\s+|$)`, "m");
  const m = re.exec(body);
  return m ? m[1].trim() : "";
}

export function extractBullets(sectionText: string): string[] {
  return sectionText
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter((l) => l.startsWith("- ") || l.startsWith("* "))
    .map((l) => l.slice(2).trim())
    .filter((l) => l.length > 0 && !(l.startsWith("*(") && l.endsWith(")*")));
}

export function buildTimelineFrames(
  skills: RawSkillCard[],
  events: LyceumEvent[],
  granularity: TimelineGranularity
): TimelineFrame[] {
  const createdDates = skills
    .map((s) => s.created)
    .filter((d): d is string => Boolean(d))
    .sort();
  const firstDate =
    [createdDates[0], events[0]?.date].filter((d): d is string => Boolean(d)).sort()[0] ??
    new Date().toISOString().slice(0, 10);

  if (events.length === 0) {
    return [
      {
        index: 0,
        label: firstDate,
        date: firstDate,
        cutoffEventIndex: -1,
        summary: `${skills.length} skill(s) initialized`,
        highlightedSkills: [],
      },
    ];
  }

  if (granularity === "days") {
    const dateSet = new Set<string>();
    for (const s of skills) if (s.created) dateSet.add(s.created);
    for (const e of events) if (e.date) dateSet.add(e.date);
    const dates = Array.from(dateSet).sort();

    return dates.map((d, idx) => {
      let cutoff = -1;
      const touched = new Set<string>();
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
        summary: count > 0 ? `${d} · ${count} event(s) across ${touched.size} skill(s)` : `${d} · skills added`,
        highlightedSkills: Array.from(touched),
      };
    });
  }

  // Step granularity: frame 0 is initial baseline before events, then 1 frame per event
  const frames: TimelineFrame[] = [
    {
      index: 0,
      label: `Start (${firstDate})`,
      date: firstDate,
      cutoffEventIndex: -1,
      summary: `Initial graph (${firstDate})`,
      highlightedSkills: [],
    },
  ];

  for (let i = 0; i < events.length; i++) {
    const e = events[i];
    const sub = e.subskill ? ` · ${e.subskill}` : "";
    frames.push({
      index: i + 1,
      label: `${e.date} #${i + 1}`,
      date: e.date,
      cutoffEventIndex: i,
      summary: `${e.date} · ${e.skill}${sub} (${e.kind}: L${e.prev_level}→L${e.new_level})`,
      highlightedSkills: [e.skill],
    });
  }
  return frames;
}

export function chooseDefaultGranularity(events: LyceumEvent[]): TimelineGranularity {
  const uniqueDays = new Set(events.map((e) => e.date).filter(Boolean));
  return uniqueDays.size <= 3 ? "steps" : "days";
}

function rollUpMastery(levels: number[], targetLevel: number): number {
  if (levels.length === 0) return 0;
  const minLvl = Math.min(...levels);
  const avgFloor = Math.floor(levels.reduce((a, b) => a + b, 0) / levels.length);
  if (minLvl >= targetLevel) return minLvl;
  return Math.min(Math.max(0, targetLevel - 1), avgFloor);
}

function computePhase(
  mastery: number,
  targetLevel: number,
  priority: RawSkillCard["priority"],
  reviewPolicy: string
): ActivePhase {
  if (priority === "parked") return "parked";
  if (priority === "maintain") return "maintain";
  if (mastery >= targetLevel) return reviewPolicy === "none" ? "complete" : "review";
  return "learn";
}

export function buildGraphSnapshot(
  skills: RawSkillCard[],
  events: LyceumEvent[],
  frame: TimelineFrame,
  layoutMode: LayoutMode = "force",
  pinnedPositions?: Map<string, { x: number; y: number }>
): GraphSnapshot {
  const byLower = new Map<string, RawSkillCard>();
  for (const s of skills) byLower.set(s.id.toLowerCase(), s);

  const firstEventDate = new Map<string, string>();
  for (const e of events) {
    const key = e.skill.toLowerCase();
    if (!firstEventDate.has(key) || e.date < (firstEventDate.get(key) ?? "")) {
      firstEventDate.set(key, e.date);
    }
  }

  // Replay events up to frame.cutoffEventIndex
  const subLevels = new Map<string, Map<string, number>>();
  const cardMastery = new Map<string, number>();
  const lastEventBySkill = new Map<string, LyceumEvent>();

  for (let i = 0; i <= frame.cutoffEventIndex && i < events.length; i++) {
    const e = events[i];
    const key = e.skill.toLowerCase();
    lastEventBySkill.set(key, e);
    if (e.subskill) {
      let sm = subLevels.get(key);
      if (!sm) {
        sm = new Map<string, number>();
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
  const nodes: SnapshotNode[] = [];
  const visibleLower = new Set<string>();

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

    const avgLevel =
      resolvedSubs.length > 0
        ? Math.round((resolvedSubs.reduce((acc, x) => acc + x.level, 0) / resolvedSubs.length) * 10) / 10
        : mastery;

    const progressPct =
      resolvedSubs.length > 0
        ? Math.round((resolvedSubs.reduce((acc, x) => acc + x.level, 0) / (5 * resolvedSubs.length)) * 100)
        : Math.round((mastery / 5) * 100);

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
      y: 0,
    });
  }

  // Build edges (directed depends_on + directed part_of + deduplicated undirected related)
  const edges: SnapshotEdge[] = [];
  const seenDep = new Set<string>();
  const seenPart = new Set<string>();
  const seenRel = new Set<string>();
  const nodeById = new Map<string, SnapshotNode>();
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

  // Mark umbrella nodes (pure containers organizing child skills) & roll up descendant progress
  for (const n of nodes) {
    n.isUmbrella = n.children.length > 0 && n.subskills.length === 0 && n.lastEvent === null;
  }
  for (const n of nodes) {
    if (!n.isUmbrella) continue;
    const descIds = collectDescendants(nodeById, n.id);
    const leaves = Array.from(descIds)
      .map((id) => nodeById.get(id))
      .filter((c): c is SnapshotNode => Boolean(c && !c.isUmbrella));
    if (leaves.length > 0) {
      n.progressPct = Math.round(leaves.reduce((acc, c) => acc + c.progressPct, 0) / leaves.length);
      n.avgLevel = Math.round((leaves.reduce((acc, c) => acc + c.avgLevel, 0) / leaves.length) * 10) / 10;
      n.mastery = Math.floor(n.avgLevel);
    }
  }

  computeLayout(nodes, edges, layoutMode, pinnedPositions);

  const domains = Array.from(new Set(nodes.map((n) => n.domain))).sort();
  return { frame, nodes, edges, domains };
}

export function collectDescendants(
  nodeById: Map<string, SnapshotNode>,
  rootId: string
): Set<string> {
  const seen = new Set<string>();
  const stack = [...(nodeById.get(rootId)?.children ?? [])];
  while (stack.length > 0) {
    const cur = stack.pop()!;
    if (seen.has(cur) || cur === rootId) continue;
    seen.add(cur);
    const node = nodeById.get(cur);
    if (node) stack.push(...node.children);
  }
  return seen;
}

export function buildAncestorBreadcrumb(
  nodes: SnapshotNode[],
  focusId: string
): string[] {
  const byLower = new Map<string, SnapshotNode>();
  for (const n of nodes) byLower.set(n.id.toLowerCase(), n);
  const trail: string[] = [];
  const visited = new Set<string>();
  let cur: SnapshotNode | undefined = byLower.get(focusId.toLowerCase());
  while (cur && !visited.has(cur.id)) {
    visited.add(cur.id);
    trail.unshift(cur.id);
    const firstPar = cur.partOf[0];
    cur = firstPar ? byLower.get(firstPar.toLowerCase()) : undefined;
  }
  return trail;
}

function hashSeed(str: string): number {
  let h = 2166136261;
  for (let i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0) / 4294967295;
}

export function computeLayout(
  nodes: SnapshotNode[],
  edges: SnapshotEdge[],
  mode: LayoutMode,
  pinnedPositions?: Map<string, { x: number; y: number }>
): void {
  if (nodes.length === 0) return;

  // Compute DAG depth for layered layout & deterministic force seeding
  const prereqs = new Map<string, string[]>();
  for (const n of nodes) prereqs.set(n.id, []);
  for (const e of edges) {
    if (e.kind === "depends_on" || e.kind === "part_of") {
      prereqs.get(e.target)?.push(e.source);
    }
  }

  const depth = new Map<string, number>();
  const visiting = new Set<string>();
  const getDepth = (id: string): number => {
    if (depth.has(id)) return depth.get(id)!;
    if (visiting.has(id)) return 0;
    visiting.add(id);
    const deps = prereqs.get(id) ?? [];
    const d = deps.length === 0 ? 0 : Math.max(...deps.map(getDepth)) + 1;
    visiting.delete(id);
    depth.set(id, d);
    return d;
  };
  for (const n of nodes) getDepth(n.id);

  // Initial layered coordinates
  const byCol = new Map<number, SnapshotNode[]>();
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
    const group = byCol.get(col)!.sort((a, b) => a.domain.localeCompare(b.domain) || a.id.localeCompare(b.id));
    const offsetY = -((group.length - 1) * rowSpacing) / 2;
    group.forEach((n, idx) => {
      n.x = col * colSpacing;
      n.y = offsetY + idx * rowSpacing;
    });
  }

  if (mode === "force" && nodes.length > 1) {
    // Gentle non-hierarchical spring relaxation seeded from DAG layout so it looks organic yet readable
    const pos = new Map<string, { x: number; y: number; vx: number; vy: number }>();
    for (const n of nodes) {
      const jitterX = (hashSeed(n.id + "x") - 0.5) * 40;
      const jitterY = (hashSeed(n.id + "y") - 0.5) * 40;
      pos.set(n.id, { x: n.x + jitterX, y: n.y + jitterY, vx: 0, vy: 0 });
    }

    const repulsion = 26000;
    const idealLen = 195;
    const springK = 0.032;
    const centerPull = 0.004;

    for (let iter = 0; iter < 110; iter++) {
      // Repulsion between all pairs
      for (let i = 0; i < nodes.length; i++) {
        const a = pos.get(nodes[i].id)!;
        for (let j = i + 1; j < nodes.length; j++) {
          const b = pos.get(nodes[j].id)!;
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

      // Spring attraction along edges + gentle left-to-right flow bias for prerequisites
      for (const e of edges) {
        const a = pos.get(e.source);
        const b = pos.get(e.target);
        if (!a || !b) continue;
        const dx = b.x - a.x;
        const dy = b.y - a.y;
        const dist = Math.sqrt(dx * dx + dy * dy) || 1;
        const k = e.kind === "depends_on" ? springK : springK * 0.55;
        const delta = (dist - idealLen) * k;
        const fx = (dx / dist) * delta;
        const fy = (dy / dist) * delta;
        a.vx += fx;
        a.vy += fy;
        b.vx -= fx;
        b.vy -= fy;
        if (e.kind === "depends_on" && b.x < a.x + 70) {
          a.vx -= 1.2;
          b.vx += 1.2;
        }
      }

      // Integrate with damping
      for (const n of nodes) {
        const p = pos.get(n.id)!;
        p.vx = (p.vx - p.x * centerPull) * 0.82;
        p.vy = (p.vy - p.y * centerPull) * 0.82;
        p.x += Math.max(-28, Math.min(28, p.vx));
        p.y += Math.max(-28, Math.min(28, p.vy));
      }
    }

    for (const n of nodes) {
      const p = pos.get(n.id)!;
      n.x = Math.round(p.x);
      n.y = Math.round(p.y);
    }
  }

  // Re-apply user-dragged positions if pinned in current view session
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
