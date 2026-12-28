# Session notes

Concise notes required by the post-v0.3 brief: completed item, files changed,
exact checks and results, assumption challenged, unresolved issue, smallest
next runnable experiment. New entries are prepended.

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