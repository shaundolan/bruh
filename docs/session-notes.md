# Session notes

Concise notes required by the post-v0.3 brief: completed item, files changed,
exact checks and results, assumption challenged, unresolved issue, smallest
next runnable experiment. New entries are prepended.

## Item 06a - Handoff checkpoints, resume and receipt store (2026-12-28)

- **Completed:** queue item 06, part one (infrastructure; the flagship
  `examples/reconcile/` demo is 06b, so roadmap 06 stays unticked). New
  `bruh/checkpoints.py`: `make_checkpoint` exports schema-1 JSON checkpoints
  from `run_experiment` reports (run id, sha256 revisions of program and
  fixture - content never stored - checker/policy versions, ordered attempts
  with volatile fields stripped, remaining allowance, pending action, next
  eligible strategies); `validate_checkpoint` treats imports as claims and
  returns reasons plus a restart path for stale schema/revisions/versions or
  tampered budgets; `resume_experiment` continues in a fresh process, skips
  tried candidates, spends only the remaining allowance and re-runs a
  recorded verified result through the current checker before commit. New
  `bruh/store.py`: stdlib-sqlite3 `ReceiptStore` keyed by (run_id,
  effect_id); write and receipt commit in one transaction; identical repeat
  (canonical JSON compare, so key order is irrelevant) returns the original
  receipt; same id with different content raises `EffectConflict` with the
  original intact; file-backed stores survive close/reopen.
  `run_experiment` gained `conflict_check` (question -> outcome
  `unresolved`, zero attempts, after `input_validator`) and `stop_after`
  (stage-local early stop within the host-approved attempt_limit, leaving
  allowance for the next agent), and now exports `candidate_order`. Agent
  protocol: new `{"cmd": "features"}` command returning the command
  inventory + `schema: 1`; old response shapes untouched. Golden
  request/response pairs added at `tests/golden/protocol_pairs.json` and
  exercised by `TestGoldenProtocol`.
- **Files changed:** bruh/checkpoints.py (new), bruh/store.py (new),
  bruh/experiments.py, bruh/repl.py, tests/golden/protocol_pairs.json (new),
  tests/test_bruh.py (+39 tests: TestCheckpoints, TestResumeExperiment,
  TestConflictAndStopAfter, TestReceiptStore, TestGoldenProtocol), README.md,
  CHANGELOG.md, docs/session-notes.md.
- **Checks and results:** `python -W default tests\test_bruh.py` -> Ran 187
  tests, OK, zero warnings. `python -m unittest discover -s tests -p
  "test_*.py"` -> 187 OK. `python -m bruh.repl run examples\assistant.bru
  --goal compute` -> Sum 150 + "goal 'compute' completed". `python
  selfhost\run.py selfhost\demo.bru` -> fib(10) = 55. Protocol probe 1 ->
  two errors, "null", "42". Probe 2 -> three successes ending "null".
  Smoke run of the full 06a flow: stage A (stop_after=1) records sum
  rejected 3200 with limit 2/used 1/remaining 1; resume verifies group 2000
  without replaying sum, rechecked=True; ReceiptStore repeat commit returns
  the identical receipt, conflicting content raises EffectConflict with the
  original intact; stale fixture/policy/checker-version resumes rejected
  with reasons + restart path and report None; always-false checker blocks
  commit ("recheck before commit failed"); conflict_check -> unresolved with
  zero attempts; file-backed store keeps the receipt after close/reopen.
- **Assumption challenged:** that a checkpoint could carry the program and
  fixture content. It does not: it stores revision hashes only, so imported
  checkpoints stay bounded and trusted inputs must come from the host at
  resume. Also challenged: attempt_limit as the per-stage budget - it is the
  host-approved total allowance, and the new `stop_after` lets agent A stop
  early so agent B keeps one attempt (the flagship requires exactly that).
- **Unresolved issue:** checkpoints, resume and the receipt store are host
  APIs with no CLI/protocol surface yet; the flagship example (06b) is where
  they meet two fresh processes and the expected trace document.
- **Smallest next runnable experiment:** 06b - build `examples/reconcile/`
  (rows fixture A=1200/B=800/A=1200 plus a 1250 conflict variant,
  reconcile.bru candidates, host driver with stage-A/stage-B/replay/
  conflict/stale commands, expected trace) and run it end to end in two
  fresh processes.

## Item 05 - Strategies compete under fixed checks (2026-12-28)

- **Completed:** queue item 05. New `bruh/experiments.py` with
  `run_experiment(source, manifest, fixture, checker, ...)` plus
  `ExperimentError` and `MANIFEST_VERSION = 1` (host API, imported as
  `bruh.experiments`, not exported from `bruh/__init__.py`). Versioned
  manifest validated before anything runs (candidate names checked
  against a source-only `inspect_source` inventory); each candidate runs
  in a fresh `StructuredRun` subclass (`_TrialRun`) with a copied input,
  `use` blocked unless the host supplies module source (audited
  `module_denied`/`module_loaded`), empty default registry (remember and
  clock denied, including top-level capability statements), print
  captured locally. The checker always receives the original fixture
  object; a crashing checker raises `ExperimentError`, never a verdict.
  Outcomes `invalid_input` (zero attempts) / `rejected` / `blocked` /
  `exhausted` / `verified`; deterministic order by explicit priority then
  declaration order; stop at first verified; effect proposal only when
  verified; assumption/evidence/value/verdict/cost recorded separately
  per attempt.
- **Files changed:** bruh/experiments.py (new), tests/test_bruh.py
  (+14 TestExperimentRunner tests including the full invoice matrix),
  README.md, CHANGELOG.md, docs/agent-roadmap.md, docs/session-notes.md.
- **Checks and results:** `python -W default tests\test_bruh.py` ->
  Ran 148 tests OK, zero warnings; `python -m unittest discover -s tests
  -p "test_*.py"` -> 148 OK; assistant `--goal compute` -> 150 +
  "goal 'compute' completed"; `python selfhost\run.py selfhost\demo.bru`
  -> fib(10) = 55; both protocol probes match post-patch expectations
  (two errors then "null"/"42"; three successes ending "null").
  Test evidence: sum candidate on the duplicate-A fixture is rejected
  with value 3200 (counterexample kept), group candidate verifies 2000
  and only then proposes the remember effect; constant-2000 passes the
  flagship fixture but is rejected on empty and 500+500 fixtures; the
  remember side-effect candidate is blocked ("safety gate") with the
  default registry; two same-function candidates each see a fresh
  interpreter (values [1, 1], not [1, 2]); checker receives the original
  fixture object (identity asserted); print evidence captured locally
  with empty host stdout; matrix: empty=0, reordered=2000, distinct
  equal=1000, three identical=300, zero=0 verified; missing id,
  noninteger, boolean, empty-string id and negative amount all give
  `invalid_input` with zero attempts.
- **Assumption challenged:** assumed candidates must accept the fixture as
  a single argument; zero-parameter candidates were blocked by an arity
  error. Fixed by passing the fixture only when the candidate declares a
  parameter (still a copied input per candidate).
- **Unresolved issue:** "a conflicting invoice yields a focused question
  and zero writes" (item 05 exit wording) is not implemented here - it
  needs the checkpoint/receipt machinery of item 06, so that checkbox
  criterion stays with 06. `experiments.py` is host API only; there is no
  CLI or protocol surface for it yet (intentional for now).
- **Smallest next runnable experiment:** item 06 - export a bounded JSON
  checkpoint from the duplicate-A report above (run ID, fixture, ordered
  attempts with verdicts and cost, remaining budget, next eligible
  candidate) and reload it in a second `run_experiment`-style call with
  `attempt_limit` reduced to the remaining allowance, proving a fresh
  process can continue without a transcript.

## Item 04 - Observable results and limits (2026-12-28)

- **Completed:** queue item 04. New `bruh/runner.py` with
  `run_goal_structured(source, goal, budget_units, output_limit, ...)`
  (plus `StructuredRun`, `BudgetExhausted`, `ResultNotSerializable`),
  exported from `bruh/__init__.py`. Typed recursive serialization with
  null/"null" distinction and function rejection at declaration line;
  stable diagnostic codes with phase/line/goal/attempt/next; ordered
  events with per-run seq numbers (goal_start/goal_finish, capability
  call start/finish, capability_denied, fallback, budget_stop); independent
  snapshots; host-owned budget charged per statement and expression visit
  shared by nested calls, loops, imports and HOFs; bounded print output;
  range size checked before allocation; BudgetExhausted is deliberately not
  a BruhError so bruh try/fallback cannot swallow it. Legacy `run_goal`
  untouched.
- **Files changed:** bruh/runner.py (new), bruh/__init__.py,
  tests/test_bruh.py (+17 TestStructuredRunner tests), README.md,
  CHANGELOG.md, docs/agent-roadmap.md, docs/session-notes.md.
- **Checks and results:** `python -W default tests\test_bruh.py` ->
  Ran 134 tests OK, zero warnings; `python -m unittest discover -s tests -p
  "test_*.py"` -> 134 OK; `python -m bruh.repl run examples\assistant.bru
  --goal compute` -> 150 + "goal 'compute' completed";
  `python selfhost\run.py selfhost\demo.bru` -> fib(10) = 55; protocol
  probe eval let x = 6 / x * 7 -> "null" then "42". Probe run confirmed
  budget stop escapes try-fallback, range(0, 1e9) rejected in <0.05s,
  recovered failure emits a fallback event on an otherwise successful run.
- **Assumption challenged:** that a budget stop could be treated as an
  ordinary recoverable error. It cannot: recovery would silently defeat
  the limit, so BudgetExhausted bypasses BruhError handling entirely.
- **Unresolved issue:** counters are charged between bruh operations, so a
  capability that blocks inside the host is not interruptible; documented
  in runner docstring and README rather than fixed.
- **Smallest next runnable experiment:** item 05 - a tiny
  bruh/experiments.py manifest that runs one sum-candidate against a
  one-row fixture and one group-candidate against the duplicate-A fixture,
  recording predicted assumption, observed value and check verdict
  separately before any grammar work.

## Item 03 - Inspect before running (2026-12-28)

- **Completed:** queue item 03. New `bruh/analysis.py` with
  `inspect_source(source, base_dir=None, resolve_modules=False, resolver=None)`
  walking the tuple AST: agents, intents, functions, goals, declared
  capabilities, imported paths (listed, never opened by default), top-level
  actions, call targets (builtin / capability / function / imported / unknown),
  unresolved references and conditionally-guarded declarations, all with line
  numbers. An explicit host-supplied resolver enables a second pass that
  analyses modules (fresh sub-analyzers, flat traversal), tracks origin and
  the active import chain, reports cycles with their path chains and
  reclassifies unknown calls as imported. Exported from `bruh/__init__.py`,
  available as `python -m bruh.repl inspect file.bru` and as the agent
  protocol `inspect` command (executes nothing, leaves interpreter state
  untouched). `describe()` remains the live snapshot.
- **Files changed:** bruh/analysis.py (new); bruh/__init__.py; bruh/repl.py;
  tests/test_bruh.py (new `TestSourceInspection`, 9 tests); README.md;
  CHANGELOG.md; docs/agent-roadmap.md; docs/session-notes.md.
- **Checks and results:** `python -W default tests\test_bruh.py` -> 117 tests
  OK, zero warnings; `python -m unittest discover -s tests -p "test_*.py"` ->
  OK; protocol probe 1 -> two errors then "null"/"42", exit 0; probe 2 ->
  three oks ending "null"; new probe 3 -> `inspect` over the protocol returns
  the inventory and a following `audit` is `[]` (nothing ran);
  `python -m bruh.repl inspect examples\assistant.bru` -> golden JSON (4
  goals, capabilities remember/recall/sum at lines 20-22, helpers.bru at line
  10, 4 top-level prints, sum call at line 26 target "capability");
  `python -m bruh.repl run examples\assistant.bru --goal compute` -> 150 +
  "goal 'compute' completed"; `python selfhost\run.py selfhost\demo.bru` ->
  fib(10) = 55. Test-only: exploding registry spy + exploding resolver prove
  zero capability calls, empty audit log and empty output during inspection;
  malformed source raises ParseError with a line; a.bru<->b.bru cycle yields
  path chain [b, a, b].
- **Assumption challenged:** "inspection needs execution to know what a
  program declares" - false; a source-only pass distinguishes declared,
  potentially used and actually observed capabilities before a single line
  runs.
- **Unresolved issue:** without a host resolver the second pass never runs, so
  calls into imported files stay "unknown"/unresolved until the host supplies
  module resolution; protocol-mode inspect reports origin "." because the
  agent interpreter has no file origin yet.
- **Smallest next runnable experiment:** item 04 - a structured goal runner
  beside `run_goal`: run a goal returning 42, assert a typed number result,
  reproducible budget accounting and exactly one matching start/end event.

## Item 02 — Make a fresh session mean fresh (2026-12-28)

- **Completed:** queue item 02. `default_registry(store=None)` closes over its
  own memory dict (None-check so a supplied empty store keeps its identity);
  `reset_memory()` is a deprecated no-op with a compatibility note; all test
  fixtures migrated to per-test fresh registries; `bruh.repl.REGISTRY_FACTORY`
  is the host hook used by startup and the protocol's `new`; new
  `TestSessionIsolation` (7 tests) covers registry isolation, deliberate
  sharing via explicit store, empty-store identity, reset_memory no-op, and
  protocol-level freshness of memory/globals/grants/audit/output, including
  "second session's value survives the first session's reset".
- **Files changed:** bruh/capabilities.py, bruh/repl.py, tests/test_bruh.py,
  CHANGELOG.md, README.md, docs/agent-roadmap.md.
- **Checks and results:** `python -W default tests\test_bruh.py` → Ran 108
  tests, OK, zero warnings; `python -m unittest discover -s tests -p
  "test_*.py"` → 108 OK; probe 2 (remember run / new / recall) via
  `type %TEMP%\probe2.txt | python -m bruh.repl agent` → three `ok: true`
  replies ending `"result": "null"`, exit 0; `python -m bruh.repl run
  examples\assistant.bru --goal compute` → 150, exit 0; `python
  selfhost\run.py selfhost\demo.bru` → fib(10) = 55, exit 0.
- **Assumption challenged:** the old "reset the global memory store between
  tests" habit — it was only ever needed because the store was shared; with
  per-registry ownership, a global clear cannot distinguish sessions and is
  wrong by design.
- **Unresolved issue:** none for item 02. The calculator's `reset()` remains
  a display-only operation (documented as distinct from interpreter
  replacement; proven by `test_engine_gated_memory_roundtrip` plus the new
  isolation tests).
- **Smallest next runnable experiment:** item 03's inspect on
  `examples/assistant.bru` — parse the source, list four goals and three
  capability declarations without executing anything (start with a
  registry-spy test that fails if any capability is called).

## Item 01 — Make conversation reliable (2026-12-28, commit 15c1fd9)

- **Completed:** queue item 01. Agent protocol split into
  validation/dispatch/emission with errors-as-payloads and exactly one reply
  per nonblank line emitted outside stdout capture; control-flow boundary
  errors (`loop_depth`, line-carrying Break/Continue signals, stray
  break/continue converted to source-located BruhError at function
  boundaries); `_drive` strengthened (sys.executable, timeout, exit-code and
  stderr assertions, exact reply count, raw lines); resource hygiene; README
  transcript and duplicate command fixed.
- **Files changed:** bruh/repl.py, bruh/interpreter.py, tests/test_bruh.py,
  README.md, CHANGELOG.md, docs/agent-roadmap.md (added).
- **Checks and results:** 101 tests OK direct and via discover with zero
  ResourceWarnings; probe 1 (missing cmd / goal without name / `let x = 6` /
  `x * 7`) → two errors, `"null"`, `"42"`, exit 0; assistant compute → 150;
  selfhost demo → fib(10) = 55.
- **Assumption challenged:** "an error response can be printed anywhere" —
  inside `redirect_stdout` it was captured, so clients blocked forever.
- **Unresolved issue:** none for item 01; item 07 later hardens the web
  bridge (bounded sessions, timeout reaping).
- **Smallest next runnable experiment:** remember → new → recall returning
  `"null"` (item 02, done in the next commit).