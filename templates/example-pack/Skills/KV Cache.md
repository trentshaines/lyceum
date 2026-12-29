---
type: skill
domain: ML Systems
mastery: 0
target_level: 4
priority: high
status: queued
learn_policy: lyceum-default
review_policy: anki-recall
note_policy: ask
depends_on:
  - "[[Attention Mechanism]]"
notes: []
sources:
  - "https://arxiv.org/abs/1706.03762"
last_tested:
next_review:
review_interval:
fail_streak: 0
checks_at_level: 0
subskills:
  - name: "Why naive autoregressive decoding is O(n^2) in recomputation"
    level: 0
    checks: 0
    unprompted: false
  - name: "Memory footprint math: layers x heads x d_k x seq_len"
    level: 0
    checks: 0
    unprompted: false
  - name: "Prefill compute-bound vs decode memory-bandwidth-bound"
    level: 0
    checks: 0
    unprompted: false
  - name: "MQA and GQA tradeoffs"
    level: 0
    checks: 0
    unprompted: false
tags:
  - skill
  - ml-systems
---

# Skill: KV Cache

## Goal
Compute LLM decode memory & bandwidth bottlenecks from first principles and analyze GQA/MQA tradeoffs.

## Misconceptions & Checkpoints
<!-- tutor:log:start -->
<!-- tutor:log:end -->

## Working Notes
