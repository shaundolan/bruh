# Three approaches to the same invoice task

Answers the roadmap question ("How to decide whether bruh is earning its
place", docs/agent-roadmap.md): does the language reduce the work of running
a goal under the bru_run protocol? Three coordinators, one task, one write.

## The approaches

| | What it is | Task-local code | Platform code |
|---|---|---|---|
| A | stdlib Python coordinator, candidates in Python | 458 lines (`approach_a/`) | none — stdlib only |
| B | v0.3 host + external coordinator (the flagship example) | 480 lines (`examples/reconcile/`) | 2402 lines (7 v0.3 host modules) |
| C | bruh0 candidate program + Python shim | 498 lines (`approach_c/`) | 3435 lines (selfhost runner + shared host) |

All counts are physical lines measured by `measure.py`. C's platform column
includes the shared v0.3 host that the selfhost runner sits on; that overlap
with B is disclosed, never summed across approaches. A needing zero platform
lines is itself a finding, not an oversight.

## Held constant

Fixtures (`examples/reconcile/rows.json`, `rows_conflict.json`), the manifest
(two candidates with stated assumptions, attempt_limit 2), the checker rules
(copied rule-for-rule into A and C from the B driver — the checker running in
Python for all three is a held constant, disclosed), run id
`reconcile-run-001`, effect id `remember-verified-total`, checker version 1,
budget limit 10000, interruption at one attempt (`stop_after=1`), and the
scenario set below.

## Method

Four scenarios per approach, each in a fresh temp workdir with fresh
subprocesses: **handoff** (stage-a rejected → stage-b verifies 2000, skips
the recorded attempt, commits one receipt), **conflict** (contradictory
fixture stays unresolved, 0 attempts, no writes), **stale** (checkpoint
resumed against a changed fixture is rejected with reasons and a restart
path), **replay** (recorded attempt re-run; candidate/value/verdict match,
effect fingerprint unchanged). Approach B runs from a temp copy of
`examples/reconcile/` so the committed example state is never touched;
`measure.py` hashes that state before and after the battery and fails if it
changed. Rerun with:

    python docs/experiments/three-approach/measure.py

Full commands, raw parsed fields, environment (Python 3.12.10, Windows,
git 128ad72, UTC timestamp) and the guard hashes are in `results/raw.json`.
One deterministic run per scenario: small sample, exploratory by the
roadmap's own rule.

## Results

| Metric (measured) | A | B | C |
|---|---|---|---|
| Handoff checkpoint bytes | 1355 | 1631 | 1355 |
| Median elapsed per scenario (s) | 0.063 | 0.086 | 0.109 |
| Correctness (all 4 scenarios) | pass | pass | pass |
| Cost axis | unmeasured | host cost units (no cross-approach equivalent) | unmeasured |

B's checkpoint was measured from a temp run and happens to equal the
committed example's size byte-for-byte; the schema differs (B's checkpoint
carries its own field names), the A/C schema is identical by construction.

**The 30% handoff-context target was tested and FAILED.** The rule from the
roadmap: at equal correctness, the better baseline must reach ≤ 0.70 × the
A checkpoint. Measured: min(B, C) = 1355 bytes vs 0.70 × 1355 = 948.5.
Approach C produced a byte-identical handoff context to plain stdlib Python,
and approach B produced a larger one. Per the roadmap's own clause — "if a
simpler baseline wins, keep what it taught us and revise the design" — the
language did not earn a handoff-size claim, and none is made.

## Strongest counterexample (found by this study)

Approach A reaches the same correctness with 458 task-local lines and no
language platform, while approach C needed 498 task-local lines plus 3435
platform lines for an identical-size checkpoint. The language also cost
elapsed time (C slowest, A fastest) and forced a rewrite: approach B's
program uses the host-only `range()` builtin, which bruh0 lacks, so C had to
re-implement it with `while` loops — a concrete portability cost, visible in
`approach_c/candidates.bru`.

## What the language did buy (disclosed, not claimed as savings)

- `approach_c/candidates.bru` is 41 lines of pure bruh0: the candidate
  programs themselves contain no Python, and run identically under any
  bruh0 host. The coordinator around them is still Python (457 lines) — the
  protocol work did not move into the language.
- The A/C checkpoints embed the manifest and hash both fixture and program,
  so handoff is one self-describing file; that property came from the
  protocol design, which all three approaches share, not from bruh.

## Scope and unmeasured axes

Deterministic scope only. Fresh-process LLM agent trials are excluded as
nondeterministic and remain unmeasured. The roadmap's calculator task was
not run. The cost axis is unmeasured for A and C (`budget_used: null` — no
monetary or token instrumentation exists for them). These are recorded as
unmeasured in `results/raw.json`, per the roadmap's rule on unavailable
comparisons.