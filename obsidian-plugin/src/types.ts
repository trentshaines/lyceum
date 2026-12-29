export type Priority = "high" | "normal" | "maintain" | "parked";
export type ActivePhase = "learn" | "review" | "maintain" | "complete" | "parked";
export type LayoutMode = "force" | "layered";
export type TimelineGranularity = "steps" | "days";

export interface SubskillData {
  name: string;
  level: number;
  checks: number;
  unprompted: boolean;
}

export interface RawSkillCard {
  id: string; // file basename / canonical title
  path: string; // vault-relative path
  created: string | null; // YYYY-MM-DD
  domain: string;
  mastery: number;
  targetLevel: number;
  priority: Priority;
  status: string;
  learnPolicy: string;
  reviewPolicy: string;
  notePolicy: string;
  grounding: string;
  deadline: string | null;
  partOf: string[]; // arbitrary-depth parent nodes
  dependsOn: string[]; // target skill titles
  related: string[]; // target skill titles
  notes: string[]; // linked evergreen note titles
  sources: string[];
  lastTested: string | null;
  nextReview: string | null;
  subskills: SubskillData[];
  goal: string;
  pitfalls: string[];
  logEntries: string[];
}

export interface LyceumEvent {
  ts: string;
  date: string;
  skill: string;
  subskill: string | null;
  kind: "diagnostic" | "check" | "review" | "implicit" | string;
  result: string;
  rating: string;
  unprompted: boolean;
  edge_case: boolean;
  prev_level: number;
  new_level: number;
  skill_mastery?: number;
  scheduler?: string;
  next_review?: string | null;
  interval?: number | null;
  policy?: string;
}

export interface TimelineFrame {
  index: number;
  label: string;
  date: string;
  cutoffEventIndex: number; // inclusive index into sorted events (-1 = initial/no events)
  summary: string;
  highlightedSkills: string[];
}

export interface SnapshotNode {
  id: string;
  path: string;
  domain: string;
  created: string | null;
  mastery: number;
  avgLevel: number;
  targetLevel: number;
  progressPct: number;
  priority: Priority;
  phase: ActivePhase;
  learnPolicy: string;
  reviewPolicy: string;
  partOf: string[];
  children: string[];
  isUmbrella: boolean;
  isDue: boolean;
  dependsOn: string[];
  related: string[];
  notes: string[];
  sources: string[];
  nextReview: string | null;
  goal: string;
  pitfalls: string[];
  logEntries: string[];
  subskills: { name: string; level: number }[];
  lastEvent: LyceumEvent | null;
  isHighlighted: boolean;
  x: number;
  y: number;
}

export interface SnapshotEdge {
  source: string;
  target: string;
  kind: "depends_on" | "part_of" | "related";
}

export interface GraphSnapshot {
  frame: TimelineFrame;
  nodes: SnapshotNode[];
  edges: SnapshotEdge[];
  domains: string[];
}

export interface LyceumPluginSettings {
  learningDir: string;
  defaultLayout: LayoutMode;
  showSubskillRings: boolean;
}

export const DEFAULT_SETTINGS: LyceumPluginSettings = {
  learningDir: "Learning",
  defaultLayout: "force",
  showSubskillRings: true,
};
