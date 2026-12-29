# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed
- Native `int` is now an exact arbitrary-precision integer in both native tiers (a new zero-dependency big-integer module in the Rust engine), so values past 2^53 print exactly, multiplication never goes silently wrong, and i64-range overflow keeps growing instead of saturating; floor-mod keeps the host's Python semantics (peer review fix 8).
- Peer review fixes: `use` loads only `.bru` modules on all three
  tiers - the extension is checked before any file is opened, so
  `use` cannot read arbitrary files or echo their content through
  error text, non-UTF-8 `.bru` becomes a bruh error, and accepted
  loads emit a `module_used` audit event. The web server validates
  Host and Origin (loopback allowlist blocks DNS rebinding;
  cross-origin POSTs get 403 before any session work).
  `remember`/`recall` copy values in both directions, so aliasing
  can no longer bypass the flow policy. The native VM now
  propagates errors from `use`d files (previously every error was
  discarded and the importing program kept running), and
  try/fallback around `use` behaves like the host. Native `sort()`
  no longer panics on NaN (exit 101 killed the agent): NaN
  comparisons are treated as Equal, matching the host's
  `sorted()`.


- The native VM preserves caller scopes and loop state across returns
  and caught errors. A budget of N permits N dispatches. The CLI
  rejects a budget without `--vm` and a cadence without an output file.
- Both native tiers retain sibling values during nested assignments
  and apply the last value of a repeated map key in its first position.
- Trace readers preserve UTF-8 and large finite float values. Snapshot
  write and flush failures now fail the run.

- Legacy-checkpoint replay drift (queue 12): attempt records gained
  `belief`/`assumption_belief` fields after the committed reconcile
  checkpoint was written, so `driver.py replay` reported false drift.
  `compare_attempts` now takes an opt-in `tolerate_legacy_additive`
  flag that ignores declared additive fields only when the recorded
  side predates them (`legacy_tolerated_fields` names them); the
  default stays strict and value drift on carried fields is always
  reported. Replay prints the tolerated fields explicitly.
- Native parity with the host interpreter (queue 16, increment 1):
  booleans now participate in equality, ordering and unary minus in
  both native tiers, matching the host's numeric type gate
  (`true == 1`, `true < 10`, `-true` all hold); arithmetic still
  rejects them, exactly as the host does. Float rendering matches
  Python on `nan`, `inf` and tiny magnitudes via a hand-rolled
  renderer (zero dependencies preserved), and comparison/arithmetic
  error messages now use the host's single-quoted operator repr.
  Pinned probe-first and locked in three new differential fixtures;
  the harness now runs 22/22 fixtures byte-identical across
  host, native AST and native VM tiers with deterministic snapshots.
- Structured checker verdicts in experiments (queue 06b): a checker
  returning `{"verdict": False, ...}` was previously counted as a pass,
  because a nonempty dict is truthy in Python. Checker results now go
  through `_checker_verdict`: a mapping with an explicit `verdict` key
  is honored as structured, while bare truthy/falsy checkers behave
  exactly as before. Regression tests: 3 `TestExperimentRunner` tests
  (structured rejection, structured acceptance, backward-compatible
  bare rejection).

### Added
- Native `bruh run` verb (queue 20 slice 1): `bruh run
  <program.bru> [--goal NAME] [--grant NAME]...` executes a bruh
  application on the VM tier without Python: prints flow straight
  to stdout and an optional goal runs afterwards and prints its
  result. `use` paths resolve against the application's own
  directory, matching the host's `repl run` base_dir parity. Exit
  codes: 0 success, 1 runtime/goal errors with the native `Error:`
  prefix, 2 usage and file errors. The AU-1 empty grant set
  applies, so an app that needs `remember`/`recall` (like
  `apps/calc.bru`) must be granted them explicitly. Goal stdout
  matches `python -m bruh.repl run` after platform newline
  conversion; 19 new tests in `native/test_run_app.py`.

- Native `use` support (queue 19 follow-up): both native
  tiers - the AST engine and the bytecode VM (`Instr::Use`,
  executed by `Vm::exec_use` sharing the function table, tick
  budget, try-stack and snapshots) - now implement `use
  "path"` with the host's semantics: relative resolution
  against the process cwd for the top-level program,
  base-directory re-basing for nested imports, inline
  same-scope execution, imported values discarded. Pinned by
  the new differential fixture `native/fixtures/use_main.bru`
  (33/33 fixtures byte-identical across host/AST/VM with
  deterministic snapshots). Documented divergences, error
  text only: load failures embed platform I/O detail (Python
  vs Rust) and the VM discards a top-level `return` in an
  imported file. `bruh compile` still targets the compile0
  subset (imports unhandled); see docs/native-architecture.md.
- `stdlib/bruh_std.bru`: queue 19 slice-1 implementation - 15
  pure stdlib functions (`std_reverse`, `std_contains`,
  `std_find`, `std_slice`, `std_sum`, `std_max`, `std_min`,
  `std_join`, `std_split`, `std_trim`, `std_replace`,
  `std_starts_with`, `std_ends_with`, `std_has`,
  `std_keys_sorted`) written on the 13 frozen builtins and
  delivered as prelude concatenation. Golden tests
  (`native/test_stdlib.py`, 18 tests) pin every documented
  result and every exact error message against the native
  runtime. `std_sum` uses a domain-guard `try`/`fallback` that
  re-raises `std_sum: non-numeric element` (no type-test
  primitive exists); spec clause SL-2b amended to permit
  exactly that pattern. No new builtins, so the host/native
  feature parity pins are unchanged by construction.
- `docs/stdlib-spec.md`: queue 19 spec, slice 1 - a pure, capability-free standard-library tier above the 13 frozen core builtins (SL-1 naming, SL-2 purity), 15 std_ functions for lists/strings/maps with exact error-message contracts, and prelude delivery while native `use` remains an open gap. Every semantic claim probed against the native runtime before writing. Spec-first; implementation is the next increment.
- `bruh compile <program.bru> [--output PATH]`: the native executable now embeds the self-hosted toolchain (bruh0 + compile0 via include_str!) and compiles a bruh source file to IR without running it. IR goes to stdout or --output; compile errors exit 1 with stderr text; usage and file errors exit 2; CRLF input is normalized. New suite native/test_cli_compile.py (7 tests), including byte-for-byte agreement with the agent protocol's bru_compile. Queue 18 endgame; preview of queue 21.
- Native stage-two compiler self-hosting (queue 18, increment 3):
  `bru_compile` of `compile0.bru`'s own source produces valid IR,
  and that compiled compiler runs - executed by `irrun0.bru` - and
  tokenizes a string correctly: a compiler written in bruh compiles
  itself. Coverage added: `#` comments, list literals (`mklst n`),
  postfix indexing (`index`), list concatenation, `and`/`or` lowered
  to `jf`/`jmp` with unique labels, `else if` chains, and empty-source
  guards. The fix that unlocked self-compile: every parser dispatch
  now checks the token's type before comparing its value, so string
  literals holding operator characters are operands, not operators.
  `irrun0` now peeks on `jf` (matching the documented and/or
  lowering) and contains condition residue at call boundaries via a
  per-frame base stack length truncated on `ret`. `native/test_compile0.py`
  grows to nine tests: 19-fixture oracle round-trip, golden IR pins,
  empty/compile-error guards, plus self-compile and self-execution
  tests; all pass, and every existing native and Python suite stays
  green (32/32 differential, 13 + 19 + 5 native, 309 + 21 Python).
- Native stage-two toolchain (queue 18, increment 2): `selfhost/compile0.bru` compiles a bruh subset to a textual stack-machine IR, and `selfhost/irrun0.bru` executes that IR with flat frame lists - no bruh-level recursion for compiled calls. Both run inside the bruh0 bootstrap on the native VM. New `native/test_compile0.py` pins the gold IR for `print(6 * 7)`, the fn IR layout with an `@__entry` entry label, a compile-error case, and a nine-fixture round-trip against the host oracle including `fib(12)` -> 144; five tests pass in about 0.3 s. Documented host meta-circular scaling: the host path takes minutes where the native VM takes fractions of a second (`fib(6)`: 81 s host vs instant native), measured evidence for the native-runtime objective. Known limitations stated: only `"false"` is falsy, fn-after-toplevel fall-through, host number semantics via `num`/`str`.
- Native stage-two bootstrap (queue 18, increment 1): `bruh0.bru`,
  the bruh-written interpreter, now loads into the native VM through
  the agent protocol and matches the Python host oracle on the
  reference set. New `native/test_stage2.py` adds five differential
  tests: `print(6 * 7)` returns done/42 on both sides, failure
  statuses propagate, explicit-return `fib(12)` returns 144, and the
  known bruh0 line-713 shape bug reproduces identically on native
  and host - a limitation of the bruh0 subset, not of the native
  engine. Documented subset fact: bruh0 functions require an
  explicit `return`; the if-as-expression idiom yields no function
  value at stage two.
- Native `bruh agent` protocol loop (queue 17, increment 4): the
  native core now serves the host agent protocol over stdin/stdout,
  one JSON payload per line. `bruh agent [--grant NAME ...]`
  supports `eval`, `run`, `goal`, `new`, `audit`, `describe` and
  `features` (7 commands; host-only `inspect` is not native yet)
  with payloads equal to `python -m bruh.repl agent` on the shared
  surface. AU-1 is enforced VM-side with a real, embedder-owned
  grant registry (AU-1b): `--grant` accepts the six default
  capability names and unknown names or malformed use exit 2
  before any payload; the native runtime starts with an empty
  grant set; grants survive `new` while memory does not. Granted
  declarations and calls append real `capability_granted` and
  `capability_call` audit events; denied capabilities still audit
  `capability_denied` first and fail with the host's safety-gate
  error. Documented divergences: the bad-JSON error embeds the
  native parser message; the recursion-depth guard error carries a
  line prefix; lone surrogate escapes decode to U+FFFD; `sum`
  accumulates i64 (no bignum overflow); float memory keys at or
  above 1e16 may format differently; non-string memory keys fall
  back to stringification.
- Native `agent`/`goal`/`intent`/`capability` statements (queue 17,
  increment 3): both native tiers register agents, intents and goals
  and run agent bodies inline with full control-flow propagation.
  `describe()` reports real agents, intents and (sorted) goals;
  `audit()` carries real `capability_denied` entries. A `capability`
  statement audits the denial first, then raises the host's exact
  safety-gate error. The grant registry stays structurally empty
  (AU-1), so the snapshot `grants` field and capability list remain
  empty by design. Three new differential fixtures bring the harness
  to 32.
- Native `bruh verify` compares each IR-3 sample and the v2 end record
  against a fresh execution. Only a matching successful run exits zero.
  Legacy traces remain readable with `inspect`. Regenerate them with
  `--snapshot-out` to verify. Traces now contain printed output and
  final visible state. Handle them as private data.
- Native `bruh inspect` subcommand (queue 17, increment 1): reads
  IR-3 snapshot JSONL files written by the VM tier and renders
  deterministic machine-state evidence - the last record by default,
  `--seq N` for a specific record, `--all` for a per-dispatch trace
  (instruction, program counter, budget counters, stack, frames,
  call/loop/trap stacks, grants). A hand-rolled strict JSON reader
  keeps the crate dependency-free; malformed records are reported
  with the offending line number. `inspect` never executes bruh
  code, so it works over evidence from runs that hit a budget error
  or trap.
- Native `describe()` and `audit()` builtins (queue 16, increment 2):
  both native tiers (AST engine and bytecode VM) gained a
  declared-function registry appended when a function declaration
  actually executes - deduped by name, dead branches never register -
  mirroring the host interpreter's semantics. `describe()` reproduces
  the host's `json.dumps(indent=2)` output byte-for-byte including the
  13-name builtin list (now exactly matching the host's set),
  `audit()` returns an empty log for any program the native parser
  accepts, and arity errors use the host's wording verbatim
  (`describe() takes 0-0 arguments, got 1`). Pinned probe-first and
  locked in two new differential fixtures (`describe_semantics`,
  `error_describe_arity`); the harness now runs 24/24 fixtures
  byte-identical across host, native AST and native VM tiers with
  deterministic snapshots.
- Queue 15 increment 5: execution snapshots (IR-3) in the VM
  tier. `--snapshot-out PATH --snapshot-each N` append one JSON
  object per line capturing full machine state before every Nth
  instruction dispatch: instruction pointer, value stack, variable
  environments, call/loop/trap stacks and budget counters. The
  serializer is hand-rolled so the crate keeps zero dependencies;
  non-finite floats are quoted strings and closures record by
  name. Snapshots are deterministic - no clock, no entropy - so
  two runs of the same program and flags produce byte-identical
  files, and the writer is flushed before exit on every path,
  which means even a budget error leaves the snapshots recorded
  up to that point. The differential harness folds this in as a
  PASS criterion (cadence 1: every dispatch is recorded):
  19/19 fixtures three-way byte-identical with byte-identical
  snapshot files across paired runs. Capability grant state is
  reserved and recorded as an empty list until queue 17.
- Queue 15 increment 4: bytecode VM tier (IR-2) behind --vm.
  `bruh.exe` now compiles programs to a stack-machine instruction
  list and executes it in a bytecode VM with the same shared
  semantics core as the AST engine (builtins and operators were
  extracted so both tiers cannot drift). `--budget N` enforces a
  VM execution budget checked on every instruction; this is
  native-only and intentionally diverges from the oracle by
  erroring. Documented encoding deviations: one dynamically-typed
  IndexGet instruction instead of the spec's typed list/map split
  (the spec leaves the encoding to queue 15; error text stays
  host-exact), and the reserved Tick/CheckCapability instructions
  are never emitted - the dispatcher-level budget check is strictly
  stronger. The differential harness now runs every fixture three
  ways (Python oracle, native AST, native VM): 19/19
  byte-identical. Execution snapshots (IR-3) land next increment.
- Queue 15 increment 3: the native runtime now carries the
  core collection builtins. map, filter, reduce, keys, sort,
  range and error are implemented in `bruh.exe` with the host's
  arity format, error texts (for example "expects a function as
  first argument", "reduce() of empty list with no initial
  value", "sort() needs a list of numbers or a list of
  strings") and semantics, including reduce's three-argument
  initial value, insertion-ordered keys() and stable sorting of
  mixed int/float lists. The differential suite grew to 19
  fixtures: short_circuit, try_fallback and error_builtin join,
  all byte-identical. describe/audit stay unported (they need
  interpreter introspection state), and the range step-zero
  divergence is documented in the engine header.
- Queue 15 increment 2: control flow, user functions, and
  host-exact error reporting in the native runtime. `bruh.exe` now
  runs if/else, while, for-in, and break/continue (loop-depth
  guarded, cannot escape a function boundary, matching the host's
  outside-of-a-loop checks), user `fn` with live closures (frames
  shared by `Rc`, so captured state mutates by reference like the
  host's `Env` chain), and assignment to existing names plus index
  assignment. Runtime errors now carry the line of the node's first
  token under the host parser's convention (statement keyword/name
  line; bin/un operator line; index '[' line; call name line; arity
  errors at the function's definition line) and print as the host's
  "Error: line N: message", including try/fallback's `err` binding,
  which gets the full text with line prefix. Builtin arity errors
  use the host's takes-min-max-arguments format and type names
  match Python's. `native/run_differential.py` grew to 16 fixtures -
  12 behavioral plus 3 error-path plus stage2_representation - all
  byte-identical against the oracle. Remaining limits are recorded
  in the crate header: only print/str/len/num builtins so far,
  container aliasing divergence, and float repr caveats.

- Queue 15 opened: native bootstrap runtime. `native/bruh` is a
  zero-dependency Rust crate whose `bruh.exe` executes basic `.bru`
  programs with no Python involved (AST-walking stage of the spec's
  layered design; the bytecode VM with budgets and snapshots is the
  next stage). Semantics are mirrored from the Python oracle: tagged
  values, insertion-ordered maps, host truthiness, host string
  rendering, short-circuit `and`/`or`. New `native/run_differential.py`
  compares host and native byte-for-byte on 4 fixtures
  (arithmetic, strings, map_literal, stage2_representation) - all 4
  identical, including the `{a: 1}` and `[[a, 1]]` renderings that
  broke the second-stage bootstrap. Explicit limits: no user `fn`,
  control flow, or assignment-to-existing-name yet (each produces a
  clear "not in the queue-15 bootstrap subset" error), and runtime
  error line numbers report 0 until parse-time lines are threaded
  through evaluation.
- Queue 14 spec: `docs/native-spec.md` pins the native design
  in numbered clauses - tagged values with no shape-based
  dispatch (VR), truthiness, error taxonomy, status
  propagation and determinism (EX), a bytecode instruction
  inventory and snapshot contract (IR), and capability,
  audit and budget enforcement at the VM boundary (AU). Each
  measured stage-two bootstrap failure is assigned to a
  preventing clause; `bruh0.bru` stays as-is and its
  divergences are recorded as known gaps for queue 15's
  differential run.
- Queue 14 opened: native architecture proposal
  (`docs/native-architecture.md`). Complete independence from
  Python is now an explicit objective: a measured inventory of
  every Python dependency (4,018 engine lines, stdlib only, no
  third-party locks), native runtime/compiler options, a
  trusted-core boundary spec, a queues-14-to-22 migration plan,
  and measurable conformance gates. Includes the second-stage
  bootstrap investigation: `print(6 * 7)` survives one
  interpreter hop, but list/map shape ambiguity in `bruh0.bru`
  (`is_map_shape` checks shape, not the parse tag) breaks
  numeric indexing of pair-shaped lists, and `bru_run` can
  swallow inner failure status. README self-hosting claims
  corrected: Python is the execution engine underneath bruh0,
  not only a bootstrap loader (2,464 measured calls for one
  print).
- Optional `evaluate_all` and `best_verified` modes for host experiments,
  with per-trial evidence, host scoring and schema 2 comparison checkpoints.
  The default still stops at the first verified answer and uses schema 1.
- End-to-end regressions for the shipped reconcile demo (queue 13):
  `TestExampleReconcile` runs the read-only `driver.py` commands
  (`replay`, `conflict`) against the committed artifacts and
  fingerprint-proves `checkpoint.json`/`receipts.db` untouched. A
  schema or driver change now fails the suite, not just the demo.
- Epistemic status on experiment attempts (queue 11) — every attempt
  record now carries a tagged belief: the candidate's assumption stays
  `told`, blocked attempts are `cannot-know`, rejected attempts are
  `observed`, and verified attempts are promoted only through
  `beliefs.establish()` with the checker verdict on the original input
  as host evidence, so their source starts `host-verified:`. Checkpoint
  export, validation and attempt comparison still round-trip.
- Epistemic status tagging (queue 10): `bruh/beliefs.py` names the
  five statuses from the trust model - told, observed, established,
  authorized, cannot-know - and `FACT_STATUS_MAP` maps each shipped
  intent-report field to its honest status, with `established`
  deliberately absent because no report field is host-verified by
  itself. `establish()` is the only promotion path and requires
  non-empty host-measured evidence, so program output, `audit()`
  entries and declared intents can never become `established`; the
  intent report now carries a `fact_statuses` field. Regression
  tests: 7 `TestBeliefs`.
- Hostile-input hardening regressions (queue 09, item 5): probes ran
  5000-deep nested parens/brackets, unterminated strings, trailing
  garbage, NUL bytes, 1 MB literals, 20k-statement floods and
  output-lying programs through `run_goal_structured` before any test
  was written. Every attack surface already ended in a located
  diagnostic or a bounded result, so this ships pinning regressions,
  not new code: parse-phase `recursion_exhausted`, `parse_error` for
  garbage bytes, a `budget_exhausted` flood cap, unchanged verdicts
  despite printed "RESULT: VERIFIED" claims, and a host that is still
  healthy after hostile runs. Regression tests: 7 `TestHostileInputs`.

- Subprocess-isolated goal runs (queue 09, item 4): `bruh/sandbox.py`
  `run_isolated()` executes one goal in a fresh OS process
  (`bruh/worker.py`) with a wall-clock timeout that kills the run, fresh
  memory per run (regression-proved: a value remembered in one isolated
  run is invisible to the next), crash containment (`IsolationError`,
  never a silent in-process fallback), and no capability smuggling -
  the worker accepts only a declared policy (`default`/`none`), never a
  host callable registry. Honest boundary, documented in trust-model
  §5: a process boundary is not a sandbox (same user, shared
  filesystem); `experiments.py` keeps evaluating candidates in-process
  because the host checker and live registry cannot cross the
  boundary. Also folded in deferred runner follow-ups:
  `run_goal_structured` accepts the monitor `audit_trail` and mirrors
  events live, and `result['audit']` is now a deep copy. Regression
  tests: 5 `TestIsolatedExecution` tests.

- Intent report (queue 09, item 3): `bruh/intent_report.py` builds a
  host-side report pairing a program's declared intents, agents and
  granted capabilities with the actions the monitor observed in the audit
  log (goals run, capability calls, denials) - never with program output,
  so a program printing "intent verified" changes nothing. The report
  lists `unused_grants` and `ungranted_calls`, the latter's emptiness
  being regression-tested evidence the capability gate held.
  `run_goal_structured` gained an opt-in `intent_policy(report)` hook:
  returning None accepts, anything else rejects, and a rejection sets
  `ok=False` with an `intent_rejected` diagnostic so a host that only
  inspects `ok` can never silently forgive; a policy that raises fails
  the run as `intent_policy_error` instead of acceptance. Honest
  boundary: intents are free text, so claim-to-behavior matching still
  needs host-supplied rules (trust-model §5 stays yellow). Regression
  tests: 7 `TestIntentVerification` tests.

- Opt-in flow policy for persistent memory (queue 09, item 2):
  `default_registry(store=..., flow_policy=callable)` gained a host-side
  checkpoint the interpreter consults on every `remember` write; if the
  policy returns false the write is refused with a clean bruh error and
  nothing enters persistent memory. A probe first proved the gap: a plain
  interpreter holding both `recall` and `remember` could route recalled
  data into a new remembered write with no host check. The trial profile
  already denies persistent-memory capabilities by default; the flow
  policy is the opt-in checked path when a host grants `remember` at all.
  Honest boundary: the policy sees key and value, not provenance - it is
  not taint tracking, and a registry built without a policy remains
  unconstrained (documented in trust-model §5). Regression tests: 5
  `TestInformationFlow` tests.

- Tamper-evident audit trail (queue 09, item 1): `bruh/auditlog.py` — a
  hash-chained, append-only JSONL trail that only the host monitor writes.
  Every record carries `prev_hash` and a sha256 over its canonical JSON;
  `verify_trail()` reports the first broken record (invalid JSON, missing
  field, seq gap or reorder, broken chain link, hash mismatch).
  `Interpreter` gained an `audit_trail` parameter and mirrors every
  audited event to it; `audit()` now hands out deep copies, because a
  probe showed a bruh program could otherwise rewrite the monitor's
  in-process log through map-key assignment. Closes the trust model's
  "Protected audit trail" gap; the module documents the honesty boundary
  (a chain cannot stop an attacker who recomputes every downstream hash)
  and pairs with the receipt store as external commitment. Regression
  tests: 6 trail tests plus 2 deep-copy tests.

- Three-approach measurement study (docs/experiments/three-approach/): the
  roadmap's "does the language reduce work" question, run against the same
  invoice task with three coordinators - stdlib Python (A), the v0.3 host
  with the flagship driver (B), and a bruh0 candidate program with a Python
  shim (C) - each passing four scenarios (handoff, conflict, stale, replay)
  under a held-constant manifest, checker rules and interruption point. The
  30% handoff-context target was tested and failed (checkpoints: A 1355,
  B 1631, C 1355 bytes); approach C's checkpoint is byte-identical to
  stdlib Python's, and the study records the strongest counterexample and
  the unmeasured axes (cost axis for A/C, calculator task, LLM trials).
  Results, exact commands, environment and guard hashes are in
  results/raw.json; approach B runs only from temp copies, so the committed
  example state is provably untouched.

- Web steering view (queue item 07): `apps/web/index.html` carries a separate
  **flagship experiment: reconcile** card, and `apps/web/steering_worker.py`
  is a JSON-lines worker that imports the same example driver the CLI runs,
  so the browser and the command line are the same experiment. Worker
  actions: `status`, `trial`, `resume`, `replay`, `commit`, `reset`. A human
  can see the goal, the candidate readings, the rejected 3200 with a derived
  explanation, the pending decision, and explicitly commit the verified 2000
  write with its receipt. Trial, resume, replay and commit are separate
  decisions; a reset discards stale responses; a write is never auto-resent.
  Worker state lives under gitignored `apps/web/state/`.
- `tests/test_web.py`: 21 tests covering the session manager, HTTP bridge and
  steering worker - concurrent sessions, reset during an outstanding request,
  dead child, idle eviction with a fake clock, repeated shutdown, fast
  sequential input ordering, and the full trial/resume/replay/commit sequence.
- Trust model document (`docs/trust-model.md`): codifies the design
  assumption that every program author could be actively dishonest.
  Classifies every statement an agent program can make (claimed /
  declared / observed / static analysis / authorized / recorded, plus
  proposed `verify()` and `receipt()` marked explicitly as
  non-runnable), states seven principles (zero implicit trust, intent
  is a claim, externally owned permissions, independent verification,
  monitor-originated audit, specific verification, legitimate
  uncertainty), an honest status table of shipped vs. missing
  protections, and the explicit statement that the interpreter is not
  yet a security sandbox. Adds roadmap queue item 09 (hostile-author
  hardening) and a README link.
- Resume hardening after an independent review: `resume_experiment` now
  accepts the same `input_validator` and `conflict_check` the fresh-run
  path uses and screens the current input before continuing and before
  the commit recheck (sharing one `_screen_inputs` helper with
  `run_experiment`). `validate_checkpoint` rejects a checkpoint whose
  recorded budget contradicts the manifest - the manifest governs. A
  commit recheck is reported under `report["verification"]`, never as a
  new strategy attempt, and a run with a spent allowance ends in a
  terminal `ask_human` instead of silently allowing more work.
- Handoff and replay infrastructure (queue item 06, part one):
  `bruh.checkpoints` exports versioned JSON checkpoints (schema 1) from
  completed `run_experiment` reports - run id, sha256 revisions of program
  and fixture (content never stored), checker/policy versions, ordered
  attempts with normalized evidence (timestamps/pids/host stripped),
  remaining attempt allowance, pending action and next eligible strategies.
  `validate_checkpoint` treats an imported checkpoint as a claim and returns
  reasons plus a restart path for stale schema, revisions or versions;
  `resume_experiment` continues a run in a fresh process without replaying
  rejected work, spends only the remaining allowance and rechecks a recorded
  verified result through the current checker before commit.
  `bruh.store.ReceiptStore` (stdlib sqlite3) saves each write and its receipt
  in one transaction keyed by run id and effect id: identical repeats return
  the original receipt, the same id with different content raises
  `EffectConflict` and writes nothing, and file-backed stores keep receipts
  across restarts. `run_experiment` gained `conflict_check` (an ambiguous
  input yields a focused question, outcome `unresolved`, zero attempts),
  `stop_after` (stage-local early stop within the host-approved limit, so a
  handoff can leave allowance for the next agent) and the shared
  `candidate_order` helper. The agent protocol answers `{"cmd": "features"}`
  with its command inventory and `PROTOCOL_SCHEMA`; golden
  request/response pairs in `tests/golden/protocol_pairs.json` pin old
  response shapes.
- Flagship handoff demonstration (`examples/reconcile/`, queue item 06
  part two): one goal, two candidate strategies, one committed write,
  staged across two fresh processes (`stage-a`, `stage-b`) with `replay`,
  `conflict`, `stale` and `matrix` commands for the remaining brief
  scenarios, plus `expected-trace.md` to replay against. A rejected
  candidate's counterexample explanation is derived from the actual
  fixture and report at runtime - never from hardcoded prose - so the
  driver cannot report facts its data does not support.
- Manifest-driven experiment runner (queue item 05): `bruh.experiments.run_experiment`
  (host API, with `ExperimentError` and `MANIFEST_VERSION`). A versioned
  manifest names candidate functions with predicted assumptions, a
  deterministic order (explicit priority, then declaration order), an
  attempt limit and an optional proposed effect. Candidate names and
  manifest types are validated against a source-only inventory before
  anything runs. Each candidate executes in a fresh interpreter with a
  copied input, `use` disabled unless the host supplies the module source,
  print captured locally, and remember/clock denied by default. The
  host-supplied checker always sees the original input; a crashing
  checker raises `ExperimentError`, never a pass. Outcomes: `invalid_input`
  (zero attempts), `rejected`, `blocked`, `exhausted`, `verified`; only a
  verified result yields an effect proposal. Assumption, evidence, value,
  verdict and cost are recorded separately per attempt. The full invoice
  matrix (empty, reordered, distinct equal amounts, identical copies, zero,
  plus invalid id/amount cases) runs against the candidates before any
  grammar change, and a constant-2000 candidate is shown to fail fixtures
  where 2000 is wrong.
- Structured goal runner (queue item 04): `bruh.runner.run_goal_structured`
  - exported from `bruh/__init__.py` - runs one goal and returns a typed
  JSON-serializable value (`null` distinct from `"null"`, functions rejected
  with their declaration line), a diagnostic with a stable code plus
  phase/line/goal/attempt/next action, ordered events with per-run sequence
  numbers (goal start/finish, capability call start/finish, denials,
  fallbacks, budget stops), units consumed and remaining, and independent
  event/output/audit snapshots. A host-owned budget is shared by nested
  functions, loops, imports and higher-order calls, bounding output and
  checking `range` size before allocation; budget exhaustion is not
  recoverable by bruh `try/fallback`. The legacy `run_goal` completion
  string is unchanged. Runtime counters are charged between bruh operations
  and cannot interrupt an arbitrary blocking host callback.
- Source-only inspection before anything runs (queue item 03):
  `bruh.analysis.inspect_source(source)` - exported from `bruh/__init__.py` -
  walks the tuple AST and reports agents, intents, functions, goals, declared
  capabilities, imported paths, top-level actions, candidate call targets and
  unresolved references, with file/line locations. `use` paths are listed,
  never opened, unless a host supplies an explicit module resolver for a
  second pass; that pass tracks module origin and reports import cycles with
  their path chains. Also available as `python -m bruh.repl inspect file.bru`
  (JSON inventory on stdout) and as the agent protocol `inspect` command,
  which executes nothing and leaves interpreter state untouched.
- `bruh.repl.REGISTRY_FACTORY`: a host-provided factory for session
  registries. Both the CLI startup and the agent protocol's `new` command
  build interpreters through it, so a host can swap in a registry that
  preserves its own restrictions while resetting per-session state
  (queue item 02).
- Dual-engine conformance suite (queue item 08): `tests/conformance/` holds a
  `manifest.json` of expected observations for 24 fixture programs, run on
  both the Python host and the self-hosted `bruh0` interpreter by
  `tests/conformance/run_conformance.py` (zero dependencies, exit 1 on any
  mismatch). 12 fixtures must behave identically on both engines (recursion,
  scope, truthiness, short-circuiting, arithmetic, loops, strings, lists,
  division by zero, out-of-range index, `error()`, `str()`/number
  concatenation); 12 divergent fixtures each isolate exactly one documented
  difference. The manifest tracks host-only features (for-in, break/continue,
  maps, try/fallback, sort/range/map/filter/reduce/keys, escaping closures,
  agents/goals, `use`, empty-list falsiness) and bruh0-only features (index
  assignment) explicitly. Errors are compared after stripping `Error:` and
  `line N:` prefixes.
- Calculator regression-repair experiment (queue item 08): `examples/repair/`
  injects a documented regression into the `apps/calc.bru` source string
  (the canonical file is never modified) and scores candidate patches against
  three sequence groups — diagnostic (the reported failure), preservation
  (fixtures a repair must not break) and held-out. A patch is approved only
  when it fixes the diagnostics, preserves every fixture and passes the
  held-out sequences; the bundled `backspace_patch` demonstrates why a
  held-out score alone is not a verdict (3/3 held-out, yet rejected).
  `driver.py` offers `diagnose` / `propose` / `score` / `accept` / `trace`;
  agents can supply patches via `propose NAME --patch FILE`; acceptance is a
  separate decision recorded under `state/` and promotion to the canonical
  engine is out of scope. Expected output is committed as
  `examples/repair/expected-trace.md`.
- Language proposal (`docs/language-proposal.md`, queue item 08): six
  evidence-grounded constructs, each specified with grammar, name binding,
  evaluation order, failure propagation, effect boundaries and keyword
  migration; contextual keywords preferred; every construct marked PROPOSED
  and not runnable. The historical vision doc at the repo root is preserved
  and referenced as predecessor.
- Host index assignment (language proposal section 1, first construct
  landed): the parser accepts `NAME '[' expr ']' '=' expr` as a new
  `assign_index` statement; the runtime writes lists (int index, negative
  index supported) and maps (string keys only) and refuses string targets;
  any failure leaves the container untouched; source-only inspection walks
  indexed targets. Conformance fixture `list_index_assign` flips from
  bruh0-only divergence to shared (both engines print `[1, 9, 3]`), so
  `bruh0_only_features` in the manifest is now empty. Suite: 212 tests.
- bruh0 truthiness alignment (language proposal section 5, first bruh0
  measured increment): `is_truthy` in `selfhost/bruh0.bru` falsifies `[]`
  in addition to `null`, `0` and `""`, matching the host `truthy()` rule;
  empty maps remain unreachable on bruh0 (no map literals yet). The
  conformance fixture `truthiness_empty_list` flips from divergence to
  shared (both engines print `empty list: falsy`); the suite is now
  14 same / 10 divergent. Bootstrap evidence: `bru_run` over bruh0's own
  source returns `done` and the engine still evaluates programs after;
  a full second-stage bootstrap is not claimed.
- bruh0 for-in loops with `break`/`continue` (language proposal section 2,
  second bruh0 measured increment): contextual `for NAME in` parsing,
  statement-position `break`/`continue` (ordinary identifiers elsewhere),
  signal propagation through `exec_stmts`, and a for executor that
  evaluates the iterable exactly once, rejects strings structurally and
  other non-iterables via `len()`, and redefines the loop variable each
  iteration so it leaks after the loop like the current host (body-scoping
  is a deferred joint host+bruh0 change). `break`/`continue` cannot cross a
  call frame on bruh0 (signals are return values); a signal escaping a
  function body or the top level is an error. Conformance fixtures
  `host_only_for_loop` and `host_only_break` flip to shared as `for_loop`
  and `break_stmt`; the suite is now 16 same / 8 divergent and
  `host_only_features` has 6 entries. Suite: 219 tests (7 new self-hosted
  tests).
- bruh0 `try`/`fallback` (language proposal section 3, third bruh0 measured
  increment): contextual `try { } fallback { block | expr }` parsing (a bare
  `try` stays an ordinary identifier); catching happens through the host's
  own try inside `exec_stmt`, since every bruh0 function body executes at
  host level, so no host change was needed; `err` is bound as a string in
  the fallback scope only and disappears when the fallback exits (the host
  currently leaks `err` after a try - a pre-existing host bug, recorded as a
  divergence, not fixed here); `break`/`continue`/`return` pass through the
  try to the enclosing loop or function in both engines; a failure inside
  the fallback propagates. Conformance fixture `host_only_try` flips to
  shared as `try_fallback`; the suite is now 17 same / 7 divergent and
  `host_only_features` has 5 entries. Suite: 229 tests (10 new self-hosted
  tests).

- bruh0 map literals (language proposal section 4, fourth and last bruh0
  language increment): `{ "key": expr }` parses in expression position with
  string keys only (a number key is a parse error; the host's bare-word-key
  leniency is a recorded divergence), keys and values evaluate left to
  right exactly once, `{}` and trailing commas are allowed, and a
  statement-position `{` is still a block. The host registry has no dict
  constructor, so a bruh0 map is a list of `[key, value]` pairs;
  `is_map_shape` (guarded by bruh0's own `try/fallback`, executing at
  host level) distinguishes pairs-lists from real lists, so ordinary list
  and string indexing keeps the host's exact error messages via
  fall-through. Missing-key and non-string-key reads raise the host's
  messages (`no key 'c' in map`, `map keys must be strings, got 1`) and
  duplicate keys resolve last-wins. Conformance fixture `host_only_map`
  flips to shared as `map_literal`; the suite is now 18 same / 6
  divergent and `host_only_features` has 4 entries. Suite: 242 tests
  (13 new self-hosted tests).

### Fixed

- `selfhost/run.py` decided success by matching captured output for
  `Error: `, so a program that legitimately printed `Error: example` exited
  non-zero. `run_bruh0_status(source, interp)` now returns the real
  `bru_run` status (`done`/`error`) separately from printed output, and the
  CLI exits accordingly; `run_bruh0` keeps its text interface (queue item
  08).

- `bruh.analysis.inspect_source` no longer crashes on a `try` whose
  fallback is a plain expression (previously treated as a block), and
  agent bodies - which execute at load - are now correctly reported as
  top-level actions.
- `RecursionError` (deeply nested source or runaway candidate) no longer
  escapes the host as an uncaught exception: `run_goal_structured`
  returns a structured `recursion_exhausted` diagnostic with exactly one
  terminal event, and an experiment search blocks the runaway candidate
  and continues with the remaining candidates.
- Session memory is no longer shared between interpreters. `remember`
  values survived `new`, so a fresh session could inherit the last task's
  memory. Each `default_registry()` now owns its memory via a closure
  (queue item 02).
- Agent protocol reliability: every nonblank input line now gets exactly one
  reply. Previously a failed request could return inside redirected stdout,
  so the error JSON was swallowed and a synchronous client blocked on
  `readline` forever (queue item 01).
- `break` / `continue` outside a loop, or escaping a function body (including
  a `break` inside a function called from a loop), now raise a source-located
  language error instead of crashing the host with an uncaught Python
  exception (queue item 01).
- Test-suite resource hygiene: module files closed, web-bridge fixture
  shuts down its HTTP server, joins its thread and closes the listening
  socket, and child agent processes are reaped. A `python -W default` run is
  now warning-free.

### Changed

- `apps/web/server.py` hardened (queue item 07): request bodies are bounded
  to 64 KiB, concurrent sessions to 8, idle lifetime to 900s, and a send
  timeout closes and reaps the child. The module-level `SESSIONS` /
  `SESSIONS_LOCK` globals are replaced by an injectable `SessionManager`
  (injectable clock, idle sweep, LRU eviction); the global lock is never
  held while waiting for a child. Shutdown is deterministic - all child
  sessions are closed and reaped and the listening socket closed - so
  stopping the server leaves no worker or socket behind. `TestWebBridge`
  in `tests/test_bruh.py` updated to the new manager API.
- The agent protocol now validates requests up front: `eval` and `run`
  require a string `source` field, `goal` requires a string `name` field, and
  `cmd` must be a string. Violations return an error reply and execute
  nothing. All failures — bad JSON, syntax errors, runtime errors, internal
  errors — come back as `{"ok": false, "error": "..."}` payloads; nothing is
  raised across the protocol boundary.
- README agent-protocol transcript corrected: `eval` of `let x = 6` returns
  `"result": "null"` (a `let` produces no value), and `run` replies carry
  only `output`, never `result`.

### Deprecated

- `bruh.capabilities.reset_memory` is a no-op kept for backwards
  compatibility. Memory used to live in one module-level store; each
  registry now owns its own, so a global clear is unnecessary and cannot
  distinguish sessions. Library users: build a fresh
  `default_registry()` per test instead, or pass an explicit `store=`
  dict to share memory deliberately (queue item 02).

## [0.3.0] - 2026-12-28

First public release. Published as an open-source project at
[github.com/shaundolan/bruh](https://github.com/shaundolan/bruh).

### Added

**Language**
- Maps (literal `{...}` syntax, index assignment, builtins).
- Higher-order functions: `map`, `filter`, `reduce` over lists and maps.
- `sort` and `range` builtins.
- `%` modulo operator.
- Module loading via `use` for reusable `.bru` files.
- `error(msg)` builtin for controlled, catchable failures.
- Short-circuit evaluation for `and` / `or` (bug fix: right operand no longer
  evaluated when the result is already determined).

**Agentic layer**
- Intent declarations on functions so the language can say *why* something
  runs, not just *what*.
- Two-sided capability gate in `bruh/capabilities.py`: the language asks,
  the registry decides. Default capabilities: `remember`, `recall`, `now`,
  `today`, `reverse`, `sum`.
- Goals: named, declarative units of work (`goal name { ... }`) runnable via
  `--goal`.
- `try` / `fallback` blocks with the error bound for graceful degradation.
- `describe()` — machine-readable JSON description of the running agent.
- `audit()` — append-only trail of every capability invocation.
- Agent protocol: JSON-in / JSON-out mode for driving bruh from other
  programs (`bruh --agent`).

**Apps and templates**
- `apps/calc.bru` — a pure-bruh calculator engine with intents, capabilities,
  and goals.
- `apps/thick_client.py` — a tkinter thick-client desktop calculator using
  the engine.
- `apps/web/` — a dark-themed web calculator with a zero-dependency Python
  bridge (`server.py`), live audit view, and a capability escalation demo.

**Self-hosting**
- `selfhost/bruh0.bru` — a complete bruh interpreter written in bruh
  (lexer, parser, evaluator). Runs the subset v0: let/assign, recursive
  functions, if/else, while, return, lists, arithmetic (including `%`),
  comparisons, short-circuit and/or, strings with escapes, comments.
- `selfhost/run.py` — the bootstrap driver. Python's only role is loading
  `bruh0.bru` once; everything after that is bruh executing bruh.
- `selfhost/demo.bru` — a demo program (recursion, strings, loops, lists)
  that runs end to end under the self-hosted interpreter.

**Tooling**
- REPL and CLI with intent display and goal execution.
- 92 tests covering the language, the agent layer, the calculators, the
  short-circuit fix, and the self-hosted interpreter.

### Notes

- Zero third-party dependencies; Python 3.8+ standard library only.
- The self-hosted interpreter is the direction of travel: host features are
  ported to the bruh0 subset as they mature.

## [0.1.0 - 0.2.0]

- Initial language implementation: lexer, parser, tree-walking interpreter.
- Core language: numbers, strings, lists, functions, control flow, builtins.
- REPL and CLI entry points.
