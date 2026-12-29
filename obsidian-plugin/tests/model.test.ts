import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  buildAncestorBreadcrumb,
  buildGraphSnapshot,
  buildTimelineFrames,
  chooseDefaultGranularity,
  collectDescendants,
  extractWikilink,
  parseEventsJsonl,
} from "../src/model.ts";
import type { RawSkillCard } from "../src/types.ts";

function makeCard(overrides: Partial<RawSkillCard> & { id: string }): RawSkillCard {
  return {
    id: overrides.id,
    path: `Learning/Skills/${overrides.id}.md`,
    created: "2026-12-01",
    domain: "ML Foundations",
    mastery: 0,
    targetLevel: 4,
    priority: "high",
    status: "active",
    learnPolicy: "lyceum-default",
    reviewPolicy: "anki-recall",
    notePolicy: "ask",
    grounding: "guided",
    deadline: null,
    partOf: [],
    dependsOn: [],
    related: [],
    notes: [],
    sources: [],
    lastTested: null,
    nextReview: null,
    subskills: [],
    goal: "",
    pitfalls: [],
    logEntries: [],
    ...overrides,
  };
}

describe("Lyceum Obsidian Skill Graph model", () => {
  it("extracts wikilink targets cleanly", () => {
    assert.equal(extractWikilink("[[Linear Algebra for ML]]"), "Linear Algebra for ML");
    assert.equal(extractWikilink("[[Learning/Skills/KV Cache|KV]]"), "KV Cache");
    assert.equal(extractWikilink("Plain Name"), "Plain Name");
  });

  it("replays learn and review events across steps and days", () => {
    const skills: RawSkillCard[] = [
      makeCard({
        id: "Linear Algebra",
        created: "2026-12-01",
        subskills: [
          { name: "SVD", level: 4, checks: 0, unprompted: true },
          { name: "Eigenvalues", level: 4, checks: 0, unprompted: true },
        ],
      }),
      makeCard({
        id: "KV Cache",
        created: "2026-12-05",
        dependsOn: ["Linear Algebra"],
        related: ["Fenwick Tree"],
        subskills: [{ name: "Memory math", level: 2, checks: 1, unprompted: true }],
      }),
      makeCard({
        id: "Fenwick Tree",
        created: "2026-12-01",
        domain: "Algorithms",
        priority: "maintain",
        subskills: [{ name: "BIT indexing", level: 3, checks: 0, unprompted: true }],
      }),
    ];

    const jsonl = [
      JSON.stringify({
        ts: "2026-12-01T10:00:00+00:00",
        date: "2026-12-01",
        skill: "Linear Algebra",
        subskill: "SVD",
        kind: "diagnostic",
        result: "placed",
        rating: "placed",
        unprompted: true,
        edge_case: false,
        prev_level: 0,
        new_level: 2,
        skill_mastery: 1,
      }),
      "not valid json should be skipped",
      JSON.stringify({
        ts: "2026-12-03T10:00:00+00:00",
        date: "2026-12-03",
        skill: "Linear Algebra",
        subskill: "Eigenvalues",
        kind: "check",
        result: "pass",
        rating: "good",
        unprompted: true,
        edge_case: false,
        prev_level: 3,
        new_level: 4,
        skill_mastery: 4,
      }),
      JSON.stringify({
        ts: "2026-12-06T10:00:00+00:00",
        date: "2026-12-06",
        skill: "Linear Algebra",
        subskill: "SVD",
        kind: "review",
        result: "fail",
        rating: "again",
        unprompted: true,
        edge_case: false,
        prev_level: 4,
        new_level: 3,
        skill_mastery: 3,
      }),
      JSON.stringify({
        ts: "2026-12-06T11:00:00+00:00",
        date: "2026-12-06",
        skill: "KV Cache",
        subskill: "Memory math",
        kind: "check",
        result: "pass",
        rating: "good",
        unprompted: true,
        edge_case: false,
        prev_level: 1,
        new_level: 2,
        skill_mastery: 2,
      }),
    ].join("\n");

    const events = parseEventsJsonl(jsonl);
    assert.equal(events.length, 4);
    assert.equal(chooseDefaultGranularity(events), "steps");

    const stepFrames = buildTimelineFrames(skills, events, "steps");
    assert.equal(stepFrames.length, 5); // Start + 4 events

    // Frame 1 (Dec 1): KV Cache wasn't created yet; Linear Algebra is at mastery 1 (learn phase)
    const snap1 = buildGraphSnapshot(skills, events, stepFrames[1], "force");
    assert.equal(snap1.nodes.some((n) => n.id === "KV Cache"), false);
    const la1 = snap1.nodes.find((n) => n.id === "Linear Algebra")!;
    assert.equal(la1.mastery, 1);
    assert.equal(la1.phase, "learn");
    assert.equal(la1.isHighlighted, true);

    // Frame 2 (Dec 3): Linear Algebra reaches mastery 4 -> review phase
    const snap2 = buildGraphSnapshot(skills, events, stepFrames[2], "layered");
    const la2 = snap2.nodes.find((n) => n.id === "Linear Algebra")!;
    assert.equal(la2.mastery, 4);
    assert.equal(la2.phase, "review");

    // Frame 4 (Dec 6): Linear Algebra failed review -> back to mastery 3 (learn); KV Cache present with both edge types
    const snap4 = buildGraphSnapshot(skills, events, stepFrames[4], "force");
    const la4 = snap4.nodes.find((n) => n.id === "Linear Algebra")!;
    const kv4 = snap4.nodes.find((n) => n.id === "KV Cache")!;
    const ft4 = snap4.nodes.find((n) => n.id === "Fenwick Tree")!;
    assert.equal(la4.mastery, 3);
    assert.equal(la4.phase, "learn");
    assert.equal(kv4.mastery, 2);
    assert.equal(ft4.phase, "maintain");
    assert.equal(snap4.edges.filter((e) => e.kind === "depends_on").length, 1);
    assert.equal(snap4.edges.filter((e) => e.kind === "related").length, 1);

    // Day granularity builds 4 date frames (Dec 1, 3, 5, 6)
    const dayFrames = buildTimelineFrames(skills, events, "days");
    assert.deepEqual(
      dayFrames.map((f) => f.date),
      ["2026-12-01", "2026-12-03", "2026-12-05", "2026-12-06"]
    );
  });

  it("supports arbitrary-depth part_of umbrella roll-ups and breadcrumb zoom", () => {
    const skills: RawSkillCard[] = [
      makeCard({ id: "Mathematics", subskills: [] }),
      makeCard({ id: "Probability", partOf: ["Mathematics"], subskills: [] }),
      makeCard({
        id: "KL Divergence",
        partOf: ["Probability"],
        mastery: 4,
        subskills: [{ name: "Forward vs Reverse KL", level: 4, checks: 2, unprompted: true }],
      }),
    ];
    const frames = buildTimelineFrames(skills, [], "steps");
    const snap = buildGraphSnapshot(skills, [], frames[0], "force");
    const byId = new Map(snap.nodes.map((n) => [n.id, n]));
    assert.equal(byId.get("Mathematics")!.isUmbrella, true);
    assert.equal(byId.get("Mathematics")!.progressPct, 80);
    assert.equal(snap.edges.filter((e) => e.kind === "part_of").length, 2);
    assert.deepEqual(buildAncestorBreadcrumb(snap.nodes, "KL Divergence"), [
      "Mathematics",
      "Probability",
      "KL Divergence",
    ]);
    assert.equal(collectDescendants(byId, "Mathematics").has("KL Divergence"), true);
  });
});
