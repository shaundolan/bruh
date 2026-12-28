# Session notes

Concise notes required by the post-v0.3 brief: completed item, files changed,
exact checks and results, assumption challenged, unresolved issue, smallest
next runnable experiment. New entries are prepended.

## Queue 13: the flagship demo gets its own regressions (2026-12-28)

- Completed: closed the gap queue 12 exposed - the unit suite was
  green while the shipped demo was broken, because nothing ran
  `examples/reconcile/driver.py` against the committed artifacts.
  `TestExampleReconcile` (tests/test_bruh.py) loads the driver
  in-process and runs the read-only commands: `replay` must exit 0
  with `differences: none`, name the tolerated additive fields, and
  report the receipt store untouched; `conflict` must exit 0
  unresolved with no `STORE CHANGED`. Both fingerprint
  `checkpoint.json` and `receipts.db` (SHA-256) before/after and fail
  if either byte changed. Files: `tests/test_bruh.py` (commit d0adcf6;
  roadmap opened in 69442e3).
- Checks: 293 test_bruh OK (291 + 2 new), state files byte-identical
  after the run; full unit run 314 OK.
- Assumption challenged: I assumed in-process imports of the driver
  were safe from any cwd - verified first (`HERE`/`REPO` are
  `__file__`-relative, `__main__` guarded) before writing the test.
- Unresolved: none. Next: remaining honest trust-model rows (OS-level
  isolation, taint tracking, statement-count budget with callback
  interrupt, automatic intent matcher) - each is a larger single
  cycle.

## Queue 12: replays stop reporting false drift (2026-12-28)

- Completed: queue 11's new `belief`/`assumption_belief` attempt fields
  broke the flagship replay - the committed `examples/reconcile/
  checkpoint.json` predates them, and `compare_attempts` diffs the
  union of normalized keys, so `driver.py replay` exited 1 with
  `['attempt 0: assumption_belief', 'attempt 0: belief']` against a
  checkpoint that simply predates the fields. Fixed with an honest
  tolerance: `compare_attempts(..., tolerate_legacy_additive=True)`
  ignores declared additive fields only when the recorded side lacks
  them; `legacy_tolerated_fields()` names them and replay prints a
  note instead of hiding the absence. The strict default is unchanged
  and value drift on any carried field still counts as drift.
  Files: `bruh/checkpoints.py`, `examples/reconcile/driver.py`,
  `tests/test_bruh.py` (commit e4b2bbb; roadmap opened in ee3ae5c).
- Checks: `driver.py replay` exits 0 with `differences: none` plus
  the tolerance note, store untouched; suites green at 312 OK
  (291 test_bruh + 21 test_web) and conformance 24/24 (18 same,
  6 divergent).
- Assumption challenged: I expected the 289-test suite to have caught
  this if replay were tested against the real checkpoint - it is not;
  the checkpoint tests use fresh in-memory runs, so only the shipped
  artifact exposed the gap. Lesson: a passing suite is not a passing
  demo; the flagship commands need their own end-to-end check.
- Unresolved: none. Next: the remaining honest trust-model rows
  (OS-level isolation, taint tracking, statement-count budget with
  callback interrupt, automatic intent matcher) - pick the smallest
  single-cycle item.

## Queue 11: beliefs get a live path in the runner (2026-12-28)

- **Completed (queue 11, items 1-2):** wired `bruh/beliefs.py` into
  the experiment runner. Every attempt record now carries `belief` and
  `assumption_belief`: the assumption is tagged `told` (predicted,
  never promoted), blocked attempts record an honest `cannot-know`,
  rejected attempts are `observed` (the checker measured and said no),
  and verified attempts are promoted only through `establish()` with
  `{"checker": "host verdict on original input"}` as host evidence, so
  their source starts `host-verified:` (commit 87b89b1, code+tests).
  Regressions: 5 `TestExperimentBeliefs` tests, including a checkpoint
  round-trip (`validate_checkpoint` clean, `compare_attempts` empty -
  checked first: attempt comparison diffs the key union after stripping
  volatile fields, so deterministic new keys are safe). Checks:
  test_bruh 289 OK, test_web 21 OK, conformance 24/24.
- **Assumption challenged:** whether adding fields to attempt records
  would break checkpoint replay - it does not, because comparison
  normalizes and diffs observed keys on both sides.
- **Next:** all roadmap queues closed; remaining honest rows in
  trust-model §5 are OS-level isolation, language-level taint tracking,
  a statement-count budget that interrupts blocking callbacks, and an
  automatic intent matcher.

## Queue 10: epistemic status at runtime (2026-12-28)

- **Completed (queue 10, items 1-3):** epistemic status tagging.
  `bruh/beliefs.py` (new) names the five trust-model §6 statuses -
  told, observed, established, authorized, cannot-know - with
  `FACT_STATUS_MAP` mapping each shipped intent-report field to its
  honest status; `established` is deliberately absent because no
  report field is host-verified by itself. `establish()` is the only
  promotion path: missing, empty or non-dict evidence raises
  `PromotionError`, so program output, `audit()` entries and declared
  intents can never become `established`. `build_intent_report` now
  carries a `fact_statuses` field (commit c169ced, code+tests).
  Regressions: 7 `TestBeliefs` tests. Checks: test_bruh 284 OK,
  test_web 21 OK (one transient socket flake cleared on rerun),
  conformance 24/24.
- **Assumption challenged:** whether "established" could ever be a
  report field by itself - answer is no, absence from the map is the
  honest signal; only host-measured evidence promotes.
- **Next:** scan roadmap for the next queue; remaining honest rows
  in trust-model §5 are OS-level isolation, taint tracking and an
  automatic intent matcher.

## Queue 09 begins: tamper-evident audit trail (2026-12-28)

- **Completed (06b, same session):** structured checker verdicts.
  `experiments.py` read the checker's return through bare `bool()`, so
  a nonempty dict `{"verdict": False, ...}` counted as a pass — a
  checker explicitly saying no was silently upgraded to verified. Fix:
  `_checker_verdict` honors a mapping with an explicit `verdict` key;
  bare truthy/falsy checkers keep exact prior behavior (commit 30d65c4,
  code+tests). Regressions: 3 `TestExperimentRunner` tests
  (structured rejection, structured acceptance, bare rejection).
  Checks: test_bruh 277 OK, test_web 21 OK, conformance 24/24. Docs
  commit follows.

- **Completed (item 5, same session):** hostile-input hardening.
  Probe first, tests second: 5000-deep nested parens/brackets,
  unterminated strings, trailing garbage, NUL bytes, 1 MB literals,
  20k-statement floods and output-lying programs were run through
  `run_goal_structured` — every attack surface already ended in a
  located diagnostic or a bounded result (parse-phase
  `recursion_exhausted` with no goal-started event, `parse_error`,
  `budget_exhausted` flood cap, unchanged verdict despite printed
  "RESULT: VERIFIED" claims). So item 5 shipped pinning regressions,
  not new code: 7 `TestHostileInputs` tests (commit 2373bcc);
  checkpoint/manifest tampering was already covered by
  `TestCheckpoints`/`TestResumeExperiment`. Suite Ran 274 OK, web
  21 OK, conformance 24/24. Honest boundary: trust-model
  malicious-author row stays 🟡 — hardened and pinned, not proven at
  scale. **Queue 09 complete**: every §5 row now has shipped
  protection + regression or a documented reason it stays open.

- **Completed (item 4, same session):** OS-level isolation. Decision:
  ship real subprocess isolation rather than a docs-only analysis.
  `bruh/sandbox.py` `run_isolated()` runs one goal in a fresh OS process
  (`bruh/worker.py`) — wall-clock timeout that kills a hung run
  (regression-tested at 0.5 s), fresh memory per run (regression-proved:
  a remembered value is invisible to the next process), crash
  containment via `IsolationError` with never a silent in-process
  fallback, and no capability smuggling — the worker accepts only a
  declared policy (`default`/`none`), never a host callable registry,
  because callables cannot cross the boundary (commit 8bb13ad). Also
  folded in the deferred runner follow-ups: `run_goal_structured`
  accepts the monitor `audit_trail` and mirrors events live;
  `result['audit']` is a deep copy. 5 regression tests
  (`TestIsolatedExecution`); suite Ran 267 OK, web 21 OK, conformance
  24/24. Honest boundary kept 🟡 in trust-model §5: a process boundary
  is not a sandbox (same user, shared filesystem/network), and
  `experiments.py` stays in-process because the host checker cannot
  cross the boundary. Process/memory isolation row flipped ❌ → 🟡
  with the residual gap documented.

- **Completed (item 3, same session):** intent verification. Probe
  confirmed the gap: a program declaring an intent and then printing
  "intent verified: everything matches" reached nothing — the runner
  result carried no intents and no verdict field. Shipped:
  `bruh/intent_report.py` pairs declared intents/agents/grants with
  audit-log observations only (never program output), with
  `unused_grants` and `ungranted_calls` as visible evidence;
  `run_goal_structured` takes an opt-in `intent_policy`, whose
  rejection sets `ok=False` with an `intent_rejected` diagnostic (no
  silent forgiveness for hosts that only inspect `ok`) and whose crash
  fails as `intent_policy_error` (commit 204bb3f). 7 regression tests
  (`TestIntentVerification`); suite Ran 262 OK, web 21 OK, conformance
  24/24. Honest boundary: intents are free text; claim-to-behavior
  matching needs host-supplied rules, so trust-model §5 stays 🟡.

- **Completed (item 2 follow-up, same session):** information-flow
  control. Probe results: (A) a plain interpreter with both `recall` and
  `remember` routed recalled data into a new remembered write with no
  host check and no flow trace in the audit log - gap confirmed;
  (B) the trial profile blocked the same source with its safety gate;
  (C) a recall-only registry denied `remember` and audited
  `capability_denied`; (D) `default_registry` had no host-checked write
  path at all. Shipped: `default_registry` now takes an opt-in
  `flow_policy(key, value)` the host checks on every `remember` write
  (refusal is a clean bruh error; nothing is written) - commit 053550a,
  5 regression tests (`TestInformationFlow`). Rejected: identity-based
  provenance tagging (heuristic, would overstate) and interpreter-level
  taint tracking (too large for this queue). Trust-model §5 IFC row is
  🟡: the policy sees key and value, not provenance, and a registry
  without a policy stays unconstrained until language-level taint
  tracking ships. Roadmap item 2 checked with evidence.

- **Completed:** queue 09 item 1. `bruh/auditlog.py` ships a hash-chained
  JSONL audit trail written only by the host monitor; `Interpreter` takes
  an `audit_trail` and mirrors every audited event (goal_run,
  capability granted/denied/called) into it. `audit()` now hands out deep
  copies. Closes the trust model §5 "Protected audit trail" row
  (❌ → ✅). Commits: the deep-copy fix (eaf086c) and the trail (00986f9).
- **Probe-derived finding:** a bruh program could rewrite the monitor's
  in-process log — `let t = audit(); t[0]["event"] = "capability_granted"`
  worked because map-key assignment is legal and `audit()` returned the
  shared entry dicts. Probed, confirmed, fixed, regression-tested.
- **Honest boundary:** the hash chain detects any edit that does not
  recompute every downstream hash; an attacker with trail-file access and
  the algorithm could forge a consistent chain. The trail pairs with the
  receipt store / checkpoint as external commitment.
- **Also this session:** the study's raw results initially contained an
  absolute temp path with the machine username; `measure.py` now redacts
  it (HOME → `<HOME>`), local history was rebuilt clean, and both leak
  greps passed before the push (origin/main 266b194).
- **Checks:** tests.test_bruh Ran 250 OK (242 baseline + 2 deep-copy
  regressions + 6 trail tests); tests.test_web Ran 21 OK; conformance
  24/24 (18 same, 6 divergent).
- **Assumption challenged:** that `audit()` was a harmless read-only
  builtin. It handed out the monitor's own records.
- **Unresolved:** queue 09 items 2–5 (information-flow control, intent
  verification, OS-level isolation options, hostile-input tests); the
  remaining ❌/🟡 trust-model rows stay open.
- **Smallest next experiment:** probe what `recall` → `remember` allows
  today — can a candidate route recalled fixture data into a remembered
  write without a host-checked path?

## Three-approach measurement study (2026-12-28)

- **Completed:** ran the roadmap's "how to decide whether bruh is earning
  its place" experiment: three approaches to the same invoice task - A
  (stdlib Python coordinator), B (v0.3 host + the flagship driver, run from
  temp copies), C (bruh0 candidate program + Python shim) - four scenarios
  each (handoff, conflict, stale, replay), all passing. Everything lives in
  docs/experiments/three-approach/ with the harness (measure.py), writeup
  (README.md) and raw results (results/raw.json).
- **Honest finding:** the 30% handoff-context target was tested and FAILED.
  Checkpoints after stage-a: A 1355, B 1631, C 1355 bytes; min(B, C) = 1355
  is not <= 0.70 x 1355 = 948.5. C's checkpoint is byte-identical to plain
  stdlib Python. Strongest counterexample: A reached the same correctness
  with 458 task-local lines and no language platform while C needed 498
  task-local + 3435 platform lines, and C had to rewrite the host-only
  range() with while loops. Per the roadmap clause, the simpler baseline
  wins; what it taught us is disclosed, no saving is claimed.
- **Checks:** measure.py battery 12/12 scenario runs rc 0 with equal
  correctness; examples/reconcile committed state hashed before/after by the
  harness and unchanged; test suite untouched (242 tests OK at 128ad72).
- **Assumption challenged:** that a language-only candidate program would
  shrink the handoff bundle. It did not - the checkpoint schema dominates
  the byte count, not the language the candidates are written in.
- **Unresolved:** cost axis unmeasured for A/C (budget_used null);
  calculator task unmeasured; fresh-process LLM trials outside deterministic
  scope.
- **Smallest next experiment:** queue 09 (hostile-author hardening), starting
  by reading docs/trust-model.md; the calculator task battery can reuse
  measure.py once a fixture and candidate pair exist.

## bruh0 maps (2026-12-28)

- **Completed:** bruh0 learned map literals (language proposal section 4,
  the fourth and last bruh0 language increment; commit d24f782). Braces
  parse in expression position, string keys only; keys/values evaluate
  left to right once each; `{}` is falsy like `[]`; duplicate keys are
  last-wins; statement-position `{` is still a block.
- **Key insight:** the host registry has no dict constructor, so a bruh0
  map is a list of `[key, value]` pairs and `is_map_shape` (a bruh0
  function guarded by bruh0's own `try/fallback`, executing at host
  level) decides between pair-lists and real lists. The second insight
  came from probing before designing: a raw index expression inside
  bruh0.bru rides the host's own `_read_index` (bruh0 source is itself
  bruh source), so the missing-key and non-string-key error messages
  come back as the host's exact strings for free - proven at bruh0.bru
  line 634 pre-edit and line 731 post-edit (out-of-range message with
  bruh0's own line number, host's own text). The feared TypeError
  leakage in the fall-through never happened because the fall-through
  only fires when `is_map_shape` says the value is not a pairs-list.
- **Files changed:** `selfhost/bruh0.bru` (parse_primary `{` case,
  ev `map`, `is_map_shape`, map-aware ev `index` with host fall-through,
  header/comment updates); `tests/conformance/fixtures/map_literal.bru`
  (new shared fixture) replacing `fixtures/divergent/host_only_map.bru`
  (deleted); `tests/conformance/manifest.json` (assert-verified flip,
  maps bullet removed from `host_only_features`); `tests/test_bruh.py`
  (13 new tests); README, CHANGELOG, this note.
- **Checks:** 20-case bruh0 probe battery ALL OK against the pinned
  16-case host table (literal+read, missing key, non-string key,
  bare-word and number keys rejected, empty-map falsy, dup last-wins,
  map-in-list, eval order once, key order, read in cond, statement
  block unaffected, trailing comma, string/list indexing unchanged,
  `5["a"]`, pairs-list read, try-missing-key); self-digestion (`bru_run`
  over bruh0's own source) still `done`; conformance 24/24 (18 same, 6
  divergent, 4 host_only bullets), map_literal PASS; `tests/test_bruh.py`
  Ran 242 OK; `tests/test_web.py` Ran 21 OK.
- **Assumption challenged:** I expected the index fall-through to leak
  raw Python errors for non-container bases. Probing showed the host
  `_read_index` answers first with its exact messages; probe before
  designing, exactly the lesson from the reconcile hardcode miss.
- **Deliberate divergences (recorded in the manifest note, not fixed):**
  `str(map)`/`print(map)` differ (host `{a: 1}`, bruh0 pairs-list repr);
  `len(map)` works on bruh0 but errors on the host; for-in over a map
  works on bruh0 but the host rejects it; `{}` and `[]` are
  indistinguishable on bruh0; bruh0 rejects bare-word keys the host
  parser accepts (string keys only, per the proposal); error line
  numbers are bruh0.bru's own.
- **Unresolved:** index assignment into maps is out of scope (proposal
  section 4 specifies reads only); `{}` vs `[]` ambiguity remains an
  accepted consequence of the pairs-list representation.
- **Next runnable experiment:** the three-approach measurement study
  (stdlib Python vs v0.3 + coordinator vs bruh runner) per the roadmap
  section "How to decide whether bruh is earning its place".

## bruh0 try/fallback (2026-12-28)

- **Completed:** bruh0 learned `try`/`fallback` (language proposal section
  3, the third bruh0 increment), flipping the last recoverable host-only
  feature into a shared fixture. Contextual parsing (a bare `try` stays an
  identifier); `err` bound as a string in the fallback scope only and
  removed on exit; fallback may be a block or an expression; `break`,
  `continue` and `return` pass through the try; a failure inside the
  fallback propagates.
- **Key insight:** no host change was needed. `bru_run` and every bruh0
  function body execute at host level (run.py calls `bru_run` via the
  host's `run_source`), so the host's own `try/fallback` inside
  `exec_stmt` is the catching mechanism for target programs; division by
  zero raises a host `BruhError`, so it is caught the same way.
- **Files changed:** `selfhost/bruh0.bru` (header, `parse_stmt` try
  branch, `exec_stmt` try case); `tests/conformance/fixtures/try_fallback.bru`
  (new shared fixture) replacing `fixtures/divergent/host_only_try.bru`
  (deleted); `tests/conformance/manifest.json` (assert-verified flip);
  `tests/test_bruh.py` (10 new tests); README, CHANGELOG, this note.
- **Checks:** `tests/test_bruh.py` Ran 229 tests OK; conformance 24/24
  fixtures pass (17 same, 7 divergent), RESULT green; `tests/test_web.py`
  Ran 21 tests OK; self-digestion (`bru_run` over bruh0's own source)
  still returns `done` and the engine still evaluates afterwards - a full
  second-stage bootstrap is not claimed; both standalone leak greps clean.
- **Assumption challenged:** the first draft passed only `break`/`continue`
  through the try and swallowed `return` - the new
  `test_return_crosses_try` caught it (`'null' != '5'`) before commit.
  `return` is a signal on bruh0 too, and must pass through as well.
- **Deliberate divergences (recorded in the manifest note, not fixed):**
  the host leaks `err` after a try while bruh0 removes it per the proposal
  (bruh0 follows the spec); the host parser rejects `let try = ...` while
  bruh0 treats `try` contextually; `err` line numbers in bruh0 refer to
  bruh0.bru's own lines because the host raises the error. The fixture
  deliberately does not print `err`, so it stays shared.
- **Unresolved:** the host `err` leak is a pre-existing host bug worth a
  separate, joint host+bruh0 scoping pass together with body-scoped loop
  variables - not this increment.
- **Next experiment:** bruh0 maps (proposal section 4) - `{"key": expr}`
  literals and `NAME[expr]` reads with string keys; the brace-vs-block
  disambiguation is the hard part. This is the last bruh0 language
  increment before the three-approach measurement study.

## bruh0 for-in + break/continue (2026-12-28)

- **Completed:** queue item 08, second bruh0 measured increment: for-in
  loops with break/continue (language proposal section 2, commit 1f8320f).
  `selfhost/bruh0.bru` parses `for NAME in list` contextually, propagates
  `break`/`continue` signals through statement lists, and executes for
  loops with a single iterable evaluation; `break` outside a loop is an
  error.
- **Files changed:** selfhost/bruh0.bru (parser, exec, call_fn guard,
  bru_run top-level check, header); fixtures/divergent/host_only_for_loop.bru
  and host_only_break.bru replaced by shared fixtures/for_loop.bru and
  fixtures/break_stmt.bru; tests/conformance/manifest.json flipped both
  entries to `same` and host_only_features now has 6 bullets; 7 new
  TestSelfHosted tests via a new `_status` helper (tests/test_bruh.py);
  README.md; CHANGELOG.md.
- **Checks:** tests/test_bruh.py Ran 219 tests OK; conformance 24/24,
  16 same / 8 divergent, RESULT green; tests/test_web.py Ran 21 OK;
  12-case probe battery green (fixtures, continue-on-2, nested break
  inner-only, loop-variable leak pin, non-list/string errors, outside-loop
  error, contextual identifiers, return crossing for); self-digestion
  `bru_run(bruh0's own source)` -> done, engine still evaluates afterwards.
- **Assumption challenged:** bruh0 has no type introspection, so the
  non-list iterable guard is structural: `iterable == str(iterable)`
  rejects exactly strings, and other non-iterables (e.g. numbers) fail
  naturally in `len()`.
- **Deliberate divergences:** loop variable leaks after the loop in both
  engines (body-scoping deferred as a joint host+bruh0 change); break/
  continue cannot cross a function-call boundary on bruh0 because signals
  are return values, so an escaping signal is an error there; no
  second-stage bootstrap claim.
- **Unresolved:** try/fallback (proposal section 3) is still host-only;
  maps (section 4) land last.
- **Next experiment:** bruh0 try/fallback flipping the host_only_try
  fixture, `err` bound as a string visible in the fallback scope only,
  break/continue never crossing a try.

## bruh0 truthiness alignment (2026-12-28)

- **Completed:** queue item 08, part 5 -- first bruh0 measured increment:
  empty-list truthiness alignment (language proposal section 5, commit
  ae77a9c). `is_truthy` in `selfhost/bruh0.bru` now falsifies `[]` in
  addition to `null`, `0` and `""`, matching the host `truthy()` rule.
- **Files changed:** `selfhost/bruh0.bru` (three-line guard + comment);
  `tests/conformance/manifest.json` + fixture move
  (truthiness_empty_list divergent -> shared; the empty-list bullet left
  `host_only_features`).
- **Checks:** probe before and after (empty list truthy -> falsy;
  nonempty lists stay truthy; `[] == []` true, `0`/`""` not equal to `[]`);
  conformance 24/24 (14 same, 10 divergent) RESULT green; 212 host tests
  OK. Bootstrap evidence: `bru_run(bruh0's own source)` returns `done`
  and a follow-up `bru_run` still prints `7`.
- **Assumption challenged:** a full second-stage bootstrap (a stage-one
  interpreter executing arbitrary programs) is NOT demonstrated; the
  roadmap only requires it before claiming bruh0 runs itself, which is
  still not claimed.
- **Unresolved issue:** bruh0 still diverges on for/break and
  try/fallback (tracked in the manifest, proposals sections 2 and 3).
- **Smallest next runnable experiment:** proposal section 2 -- bruh0
  `for-in` with `break`/`continue` as contextual keywords; the
  host_only_for_loop and host_only_break fixtures flip with a
  parse_stmt/exec_stmt change and a loop-variable scoping decision.

## Language proposal + host index assignment (2026-12-28)

- **Completed:** queue item 08, part 4 -- the small language proposal
  (`docs/language-proposal.md`, commit 2b04ed5) and its first landed
  construct, host index assignment (proposal section 1, commit 6fd6522).
  The proposal specifies six constructs with grammar, name binding,
  evaluation order, failure propagation, effect boundaries and keyword
  migration; all marked PROPOSED, none advertised as runnable. The
  historical vision doc at the repo root is preserved and referenced.
- **Files changed:** `docs/language-proposal.md` (new); `bruh/parser.py`
  (assign_index statement), `bruh/interpreter.py` (exec_assign_index,
  shared `_read_index`/`_write_index`), `bruh/analysis.py` (inspect
  indexed targets), `tests/test_bruh.py` (5 new tests),
  `tests/conformance/manifest.json` + fixture move
  (list_index_assign divergent -> shared).
- **Checks:** 212 host tests OK; web 21 OK; conformance 24/24
  (13 same, 11 divergent) with `bruh0_only_features` now empty. A
  14-case probe verified error-wording parity with bruh0 (e.g.
  "index 5 out of range (length 3)"), no-write-on-failure, nested
  targets, and rejection of string and non-string map targets.
- **Assumption challenged:** the proposal's own landing order put
  source-only inspection (§6) first, but host index assignment (§1) was
  cheaper and closed the last bruh0-only manifest feature; landed §1
  first. The roadmap tick describes both accurately.
- **Unresolved issue:** bruh0 still diverges on empty-list truthiness,
  for/break, and try/fallback (all tracked in the manifest).
- **Smallest next runnable experiment:** proposal section 5 -- align
  bruh0 `is_truthy` to falsy `[]` and `{}`; the truthiness_empty_list
  fixture flips to shared with a one-function change and no parser risk.

## Calculator regression-repair experiment (2026-12-28)

- **Completed:** queue item 08, part 3 — the second example domain at
  `examples/repair/` (code commit 11df697). A documented regression
  (`regression.json`, find/replace on the `apps/calc.bru` source string; the
  canonical file is never touched) makes `press()` stop replacing a leading
  `"0"`, so `press(0); press(5)` shows `'05'`. `driver.py` offers
  `diagnose` / `propose NAME [--patch FILE]` / `score NAME` / `accept NAME` /
  `trace`. Three bundled candidates: `restore_zero_check` (approved),
  `numeric_press` (fixes diagnostics, breaks `floats` `'30'` and held-out
  `zero_decimal` `'5'`), `backspace_patch` (passes all 3 held-out yet
  rejected: 0/2 diagnostics, breaks the `backspace` fixture). Verdict
  requires all of: fixes diagnostics, preserves fixtures, passes held-out.
  `accept` is a separate decision written only to `state/` (gitignored);
  promotion to the canonical engine is out of scope. Anchors must occur
  exactly once or the driver fails loudly; agent-supplied patches validated
  the same way as bundled ones.
- **Probe first:** `_probe_tmp.py` verified all three anchor strings occur
  exactly once, `num('1.')→1`, `num('0.')→0`, `num('05')→5`, and the full
  12-sequence × 4-variant matrix before any fixture was written.
- **Assumption challenged (the old miss, caught again):** I predicted
  `zero_arithmetic` would show `'710'` under the regression; the canonical
  engine actually shows `'10'` in every variant — the fresh-flag path starts
  the second operand over and `num()` ignores leading zeros, so arithmetic
  stays correct while only the display regresses. The held-out fixture now
  encodes the observed truth and doubles as the lesson that held-out scoring
  alone cannot see this bug.
- **Checks:** `driver.py trace` deterministic, committed as
  `expected-trace.md`; guardrails verified (`--patch` with a non-unique
  anchor → loud failure; unknown candidate → candidate list; `score` without
  `propose` → loud failure; `apps/calc.bru` byte-identical throughout).
  `python tests\test_bruh.py` Ran 207 OK (6 new `TestRepairDriver` tests,
  suite total 201→207); `python tests\test_web.py` Ran 21 OK;
  `python tests\conformance\run_conformance.py` 24/24 (RESULT line green).
- **Unresolved issue:** none new. The external review harness remains
  auxiliary and unlocatable in this environment; no roadmap checkbox depends
  on it and its path stays out of committed content.
- **Smallest next runnable experiment:** queue item 08 part 4 — draft the
  small language proposal for constructs that actually helped (both examples
  now exist), prefer contextual keywords, specify grammar/name binding/
  evaluation order/failure propagation/effect boundaries/keyword migration,
  and implement one construct at a time across lexer, parser, runtime,
  inspection and tests. Proposed syntax must not be advertised as runnable.

## Conformance suite + selfhost status fix (2026-12-28)

- **Completed:** queue item 08, parts 1 and 2. Part 1: `selfhost/run.py`
  decided success by pattern-matching captured output for `Error: `, so a
  successful program that legitimately printed `Error: example` exited 1.
  `bru_run()` already returns a real status as its value; the new
  `run_bruh0_status(source, interp)` returns `(status, output)` and `main()`
  exits 0 only on `done`, while `run_bruh0()` keeps its text interface
  (commit d4bda7b, +3 tests). Part 2: `tests/conformance/` now holds a
  manifest-driven dual-engine check. `manifest.json` records, for 24 fixture
  programs, the expected observation on each engine (host: `output` or
  `error_contains`; bruh0: `output` or `output_contains`), an agreement class
  (`same` / `divergent`), and explicit host-only and bruh0-only feature
  lists. `run_conformance.py` (zero dependencies) runs every fixture on a
  fresh host interpreter and on one shared bruh0 instance, normalizes errors
  by stripping `Error: ` and `line N: ` prefixes, and exits 1 on any
  mismatch. 12 fixtures pass identically on both engines (recursion, scope,
  truthiness, short-circuiting, arithmetic, loops, strings, lists, division
  by zero, out-of-range index, `error()`, str/number concatenation); 12
  divergent fixtures each isolate exactly one documented difference, which is
  the roadmap-08 exit criterion: differences enumerated with minimal
  examples.

- **Files changed:** `selfhost/run.py`, `tests/test_bruh.py` (d4bda7b);
  `tests/conformance/manifest.json`, `tests/conformance/run_conformance.py`,
  `tests/conformance/fixtures/*.bru` (12),
  `tests/conformance/fixtures/divergent/*.bru` (12).

- **Method:** probe first. A throwaway dual-engine probe ran every candidate
  program on both engines before any expectation was written down, so every
  manifest value is an observed result, not a guess. That caught two wrong
  assumptions early: index assignment is a host *parse* error (bruh0-only),
  and bruh0-level failures surface inside bruh0 as status `error` with the
  text in its output, not as host exceptions.

- **Key divergences (all enumerated in the manifest):** empty list/map is
  falsy on the host but truthy in bruh0; index assignment works only in
  bruh0; `for`, `break`/`continue`, maps, `try`, `sort`/`range`/`map`/
  `filter`/`reduce`/`keys`, agents/goals and `use` are host-only; escaping
  closures work on the host (10) and fail in bruh0 (private frames); four
  error wordings differ (undefined variable, syntax, unknown function, arity)
  while behavior agrees.

- **Checks and results:** `python tests\conformance\run_conformance.py` ->
  24/24 fixtures pass (12 same, 12 divergent), exit 0. Tamper check: with the
  manifest's fib expectation changed to `fib(10) = 56` the runner exits 1;
  manifest restored byte-identical (sha256 equal). `python
  tests\test_bruh.py` -> Ran 201 tests, OK. `python tests\test_web.py` -> Ran
  21 tests, OK (suite total 222; earlier notes saying 219 are stale). The
  external review harness was not locatable in this session's environment;
  it is auxiliary and referenced by no roadmap checkbox, so verification
  proceeded on the in-repo evidence above. Its path stays out of committed
  content regardless.

- **Assumption challenged:** I expected the two engines to differ mainly in
  features. In practice most divergences are wordings or truthiness of empty
  containers, and the one feature bruh0 has that the host lacks (index
  assignment) is the smallest candidate for a measured increment back into
  the host - or for bruh0 to drop - in queue item 08 part 5.

- **Smallest next runnable experiment:** queue item 08 part 3 - the
  calculator regression-repair experiment with held-out button sequences.

## Web steering view (2026-12-28)

- **Completed:** queue item 07 - a human can see and steer the flagship
  experiment from the browser. `apps/web/steering_worker.py` is a new
  JSON-lines worker that imports the same `examples/reconcile` driver the CLI
  runs (browser and command line are one experiment); it answers `status`,
  `trial`, `resume`, `replay`, `commit`, `reset`, keeps checkpoint/session/
  receipt state under a per-worker directory, and refuses a commit until a
  verified result exists in the session. `apps/web/server.py` was hardened:
  bounded request body (64 KiB), bounded sessions (8), validated session ids
  and request shape before any session exists, idle sweep with LRU eviction,
  a send timeout that closes and reaps the child and offers resume, an
  injectable-clock `SessionManager` replacing the old `SESSIONS` globals, and
  a deterministic shutdown that leaves no worker or listening socket behind.
  `apps/web/index.html` gained a separate steering card (calculator untouched:
  the diff is 190 insertions, 0 deletions) that orders actions per session,
  discards stale responses after reset, escapes every dynamic string, and
  never auto-resents a write.

- **Files changed:** `apps/web/steering_worker.py` (new),
  `apps/web/server.py` (rewritten), `apps/web/index.html` (steering card
  appended), `tests/test_web.py` (new, 21 tests), `tests/test_bruh.py`
  (`TestWebBridge.tearDownClass` moved to the manager API), `.gitignore`
  (`apps/web/state/`), README, CHANGELOG, roadmap.

- **Checks and results:** `python tests\test_web.py` -> Ran 21 tests, OK.
  `python tests\test_bruh.py` -> Ran 198 tests, OK. External review script
  -> Ran 12 tests, OK. Manual HTTP smoke through the real server on port 0:
  12/12 - static routes, calculator `2+2==4`, and the full steering sequence
  (status lists the candidates -> trial rejected 3200 with the derived
  explanation -> resume accepted, verified 2000 -> commit receipt
  `{"verified_total": 2000}` -> replay reports no differences and an unchanged
  store -> reset -> fresh status). After shutdown, zero lingering worker
  processes. The roadmap-07 exit criterion - a human can identify why 3200
  was rejected and decide whether to save 2000, and closing the server leaves
  nothing behind - was demonstrated at HTTP level. Suite total: 219.

- **Assumption challenged:** the first smoke run failed two assertions and
  both times the probe was wrong, not the server: the rows-fixture outcome is
  `rejected` (not a made-up `invalid_input`), and a lingering-worker count
  came from the probe forgetting `manager.shutdown_all()` before
  `server_close()` - the real `main()` already does both. Second challenge:
  a suspected mojibake in `index.html` turned out to be cp1252 console
  rendering only; the file was always valid UTF-8 and its glyphs were left
  untouched.

- **Unresolved:** none for this item. The steering view covers the two
  bundled fixtures only; a third fixture would need a manifest entry and a
  worker change, not a new mechanism.

- **Smallest next runnable experiment:** queue item 08, first fix -
  `selfhost/run.py` should report success from the `bru_run` return status,
  not from pattern-matching printed text; test that a program which
  successfully prints `Error: example` counts as a success, a real failure
  counts as failure, and the interpreter can be reused after a failure.

## Review hardening, derived explanations and the trust model (2026-12-28)

- **Completed:** an independent review of the 06a/06b work surfaced five
  high-severity gaps; all five are fixed and each is independently
  reviewable. (1) `resume_experiment` now invokes the host `input_validator`
  AND `conflict_check` on both the continue and the commit-recheck paths,
  sharing one `_screen_inputs` helper with `run_experiment` - stale or
  conflicting input can no longer ride through a resume. (2) ONE attempt
  limit is enforced: the manifest governs, and a checkpoint whose recorded
  budget contradicts the manifest is rejected ("the manifest governs").
  (3) Verification stays distinct from strategy attempts: the commit
  recheck lands in `report["verification"]`, never in `attempts`, and a
  spent run is terminal (`ask_human` with an explicit problem statement,
  not a silent resumable state). (4) `bruh/analysis.py` no longer crashes
  on a `try` fallback that is a plain expression (block-tag check
  `fallback[0] == "block"`), and agent bodies - which execute at load -
  are correctly propagated as top-level actions. (5) `RecursionError` no
  longer escapes the host: `run_goal_structured` returns a structured
  `recursion_exhausted` diagnostic with exactly one terminal `goal_finish`
  at every phase boundary, and an experiment search blocks a runaway
  candidate (error_code `recursion_exhausted`) and continues with the
  remaining candidates. Separately, the flagship driver's counterexample
  explanation was hardcoded prose ("two rows with id A and expects 2000")
  that stayed true only for the shipped fixture; `explain_first_attempt`
  now derives duplicate ids, amounts and the governing total from the
  actual fixture and report, and `examples/reconcile/expected-trace.md`
  was updated with the new output plus a paragraph on why explanations
  must be derived. The driver also passes `conflict_check` into both the
  stage-b and stale resumes (defense in depth). Finally, the trust-model
  essay is codified as `docs/trust-model.md`: trust classification table
  (verify()/receipt() marked PROPOSED and explicitly non-runnable), seven
  principles, reference-monitor architecture (NIST + both OWASP links),
  an honest current-state table, the explicit "not yet a security sandbox"
  statement, Bashar's fifth-principle mapping (told/observed/established/
  authorized/cannot-know) and the defining principle. Roadmap gains queue
  item 09 (hostile-author hardening); roadmap 06 checkboxes are now
  ticked, each backed by shipped code and the checks below; README
  (layout, test counts, Honest scope + trust-model link) and CHANGELOG
  updated.
- **Files changed:** bruh/checkpoints.py, bruh/experiments.py,
  bruh/analysis.py, bruh/runner.py, tests/test_bruh.py (+10 tests: 4
  inspection regressions, 1 structured-runner recursion test, 1 runaway
  candidate test, plus the 5 resume regressions from earlier in the
  session), examples/reconcile/driver.py,
  examples/reconcile/expected-trace.md, docs/trust-model.md (new),
  docs/agent-roadmap.md, README.md, CHANGELOG.md, docs/session-notes.md.
- **Checks and results:** `python -B tests\test_bruh.py` -> Ran 198 tests,
  OK. `python -m unittest discover -s tests -p "test_*.py"` -> 198 OK.
  `python -W default tests\test_bruh.py` -> 198 OK, zero warnings.
  Independent review script (external to this repo) -> 12/12 green.
  `python -m bruh.repl run examples\assistant.bru --goal compute` ->
  Sum 150 + "goal 'compute' completed". `python selfhost\run.py
  selfhost\demo.bru` -> fib(10) = 55. Protocol probes -> rc 0, results 42
  and 2. All six reconcile driver commands (stage-a, stage-b, replay,
  conflict, stale, matrix) re-verified from a clean state (checkpoint.json
  and receipts.db deleted first). Hardcoded-explanation probe with
  different data (rows X=450, Y=200, X=450; governing total 650): the
  derived explanation names id 'X' and 650 and never mentions A/2000 -
  "PROBE OK" (probe file deleted; not part of the repo).
- **Assumption challenged:** that a written explanation is a detail. It
  is not: the driver's stale prose was a program asserting facts its data
  did not support - "the calculation worked, the explanation was false."
  Explanations must be derived from evidence or removed. Secondarily:
  that resume could trust its earlier screening - it cannot; the host
  re-screens at resume because inputs and policy can change between
  processes.
- **Unresolved issue:** the trust-model status table is honest about the
  gaps: protected audit trail, information-flow control and intent
  verification are missing, and the interpreter shares one OS process
  with the host, so it is not a sandbox yet. Queue item 09 tracks closing
  them. Optional review follow-up (06b enhancement): structured checker
  observations (which rows conflicted, what was rejected, what is
  expected) alongside the boolean verdict, while keeping boolean-checker
  compatibility.
- **Smallest next runnable experiment:** queue item 07 - the local web
  steering view over the reconcile experiment (loopback server, bound
  sessions, serialized reset+send, timeout -> close+reap+interrupted+offer
  resume, no auto-resend, stale-response ordering in index.html), tested
  with a fake clock and a controlled child process.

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