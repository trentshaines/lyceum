import { App, TFile } from "obsidian";
import { extractBullets, extractSection, extractWikilink, parseEventsJsonl } from "./model";
import type { LyceumEvent, Priority, RawSkillCard, SubskillData } from "./types";

function toStringList(val: unknown): string[] {
  if (Array.isArray(val)) {
    return val.map((x) => String(x ?? "").trim()).filter(Boolean);
  }
  if (typeof val === "string" && val.trim()) {
    return [val.trim()];
  }
  return [];
}

function toIsoDate(val: unknown): string | null {
  if (!val) return null;
  const s = String(val).trim();
  const m = /^(\d{4}-\d{2}-\d{2})/.exec(s);
  return m ? m[1] : null;
}

function toPriority(val: unknown): Priority {
  const s = String(val ?? "normal").trim().toLowerCase();
  if (s === "high" || s === "normal" || s === "maintain" || s === "parked") return s;
  return "normal";
}

function parseSubskills(raw: unknown): SubskillData[] {
  if (!Array.isArray(raw)) return [];
  const out: SubskillData[] = [];
  for (const item of raw) {
    if (item && typeof item === "object" && "name" in item) {
      const obj = item as Record<string, unknown>;
      const name = String(obj.name ?? "").trim();
      if (!name) continue;
      out.push({
        name,
        level: Math.max(0, Math.min(5, Number(obj.level ?? 0) || 0)),
        checks: Math.max(0, Number(obj.checks ?? 0) || 0),
        unprompted: Boolean(obj.unprompted),
      });
    }
  }
  return out;
}

export async function loadVaultSkills(app: App, learningDir: string): Promise<RawSkillCard[]> {
  const prefix = `${learningDir.replace(/\/+$/, "")}/Skills/`;
  const files: TFile[] = app.vault
    .getMarkdownFiles()
    .filter((f) => f.path.startsWith(prefix))
    .sort((a, b) => a.basename.localeCompare(b.basename));

  const cards: RawSkillCard[] = [];

  for (const file of files) {
    const cache = app.metadataCache.getFileCache(file);
    const fm = (cache?.frontmatter ?? {}) as Record<string, unknown>;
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
      logEntries,
    });
  }

  return cards;
}

export async function loadVaultEvents(app: App, learningDir: string): Promise<LyceumEvent[]> {
  const base = learningDir.replace(/\/+$/, "");
  for (const rel of [`${base}/events.jsonl`, `${base}/reviews.jsonl`]) {
    try {
      if (await app.vault.adapter.exists(rel)) {
        const text = await app.vault.adapter.read(rel);
        return parseEventsJsonl(text);
      }
    } catch {
      // ignore and fall through
    }
  }
  return [];
}
