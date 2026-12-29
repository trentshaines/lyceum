---
type: dashboard
tags: [learning, study-map]
---

# Study Map

> Managed by **Lyceum**. Open [[Study Map.canvas]] for the interactive spatial mind map. Everything outside the `lyceum:map` markers is yours to customize freely in Obsidian.

## Global Skill Mind Map

<!-- lyceum:map:start -->
```mermaid
flowchart LR
  empty["No skills tracked yet — run `lyceum new` or invoke `lyceum-shape` to start a skill map"]
```
<!-- lyceum:map:end -->

## Due for Review

```dataview
TABLE domain AS "Domain", mastery + "/" + target_level AS "Mastery", priority AS "Priority", next_review AS "Due"
FROM "{{SKILLS_DIR}}"
WHERE type = "skill" AND priority != "parked" AND next_review != null AND date(next_review) <= date(today)
SORT next_review ASC, priority ASC
```

## Active & High-Priority Skills

```dataview
TABLE domain AS "Domain", mastery + "/" + target_level AS "Mastery", status AS "Status", priority AS "Priority", depends_on AS "Prerequisites", related AS "Related", notes AS "Linked Notes"
FROM "{{SKILLS_DIR}}"
WHERE type = "skill" AND priority != "parked" AND priority != "maintain" AND status != "mastered"
SORT choice(priority = "high", 0, 1) ASC, domain ASC, file.name ASC
```

## Maintain / Refresh Only

```dataview
TABLE domain AS "Domain", mastery + "/" + target_level AS "Mastery", last_tested AS "Last Tested", next_review AS "Next Review", notes AS "Linked Notes"
FROM "{{SKILLS_DIR}}"
WHERE type = "skill" AND priority = "maintain"
SORT next_review ASC, domain ASC, file.name ASC
```

## Mastered Skills

```dataview
TABLE domain AS "Domain", mastery + "/" + target_level AS "Mastery", last_tested AS "Last Tested", next_review AS "Next Review"
FROM "{{SKILLS_DIR}}"
WHERE type = "skill" AND status = "mastered" AND priority != "maintain"
SORT domain ASC, file.name ASC
```

## Parked Backlog

```dataview
LIST domain + " (" + mastery + "/" + target_level + ")"
FROM "{{SKILLS_DIR}}"
WHERE type = "skill" AND priority = "parked"
SORT domain ASC, file.name ASC
```
