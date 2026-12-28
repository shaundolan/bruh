# Session notes

Concise notes required by the post-v0.3 brief: completed item, files changed,
exact checks and results, assumption challenged, unresolved issue, smallest
next runnable experiment. New entries are prepended.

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