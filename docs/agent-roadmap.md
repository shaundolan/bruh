# bruh after v0.3 | A language for agents that can change their minds

Implementation brief for the local coding agent • baseline 6294755 • proposed direction

## Start here

Build toward this demonstration. Give bruh a goal, two ways to pursue it, a mistaken assumption and a limited budget. Let one approach fail. Let another agent take over from the recorded evidence, finish the job and demonstrate why the answer satisfies the original goal. A human should be able to see what changed, what remains uncertain and which effects actually happened.

The first valuable artifact is a running example of that handoff. Keep it working through every release. Begin with **01 and 02**, then build **03 through 06** as one thin end-to-end experiment. Keep each change independently reviewable. Work in the existing Python host, standard library and .bru files. Everything below that goes beyond v0.3 is a proposal. Do not advertise proposed syntax as runnable.

### Why a language?

Today a caller can address a goal by name. Tomorrow the goal itself should carry the definition of success, the assumptions behind its strategy, the resources it may spend and the evidence another agent needs to continue. These belong together because refactoring the implementation must preserve the contract. An agent should be able to change an algorithm without changing what counts as success.

Keep the original proposal's natural expression, context, initiative and learning. Let a person express purpose in plain language. Turn the parts that matter into explicit checks. Make context a versioned input, let agents propose useful alternatives, and turn durable lessons into reviewed fixtures. Leave genuine ambiguity visible.

## Design discipline from Bashar's Formula

Use [Bashar's five steps](https://www.bashar.org/formula) as creative guidance. The engineering rules below are our interpretation. Apply them both while building bruh and inside the experiments it runs.

| Principle | Local agent practice | Observable language behavior |
| --- | --- | --- |
| Follow excitement | Pick the most intriguing feasible question that advances the user's goal. Write down why it could matter. | An agent can nominate a promising strategy and explain its priority. Permission, prerequisites and remaining budget determine eligibility first. |
| Act fully | Take the chosen idea through a running demo, failure case and measurement. | Run until verified, blocked or out of budget. Save the last complete checkpoint and the specific blocker. |
| Release insistence on the outcome | Decide what would disprove the idea before implementing it. Let a simpler solution win. | Keep acceptance checks fixed while strategies compete. Preserve counterexamples and allow an honest unresolved result. |
| Remain constructive | Turn an unexpected failure into a smaller example and a useful next action. | A failure carries its location, observed value and available recovery. A recovered run still records the initial failure. |
| Examine beliefs | Name the assumption doing the most work. Test it against a case where it might fail. | An assumption can be supported, contradicted or unknown. Contradictions invalidate dependent choices and trigger reconsideration. |

For each experiment, record **question, predicted benefit, smallest test, contrary evidence, decision**. Prefer a short trace over a narrative about the agent's inner state. When two options are equally promising, choose the cheaper reversible one. Never turn enthusiasm into additional authority, silently weakened checks or indefinite retries.

### Design the compiler for a person and an agent working together

Carry this question from the parser through bytecode, optimization and
native code generation. Can a person see what changed and why it matters,
and can an agent find the responsible operation, try a repair and check
it with less work? Apply the Formula to a real engineering experiment.

1. **Follow the question that excites you.** Start with one costly handoff.
   For example, a reviewer sees a changed result and the agent needs the
   smallest piece of evidence that explains it.
2. **Take the idea through a complete demonstration.** Preserve a link from
   source span to operation and generated code range. Use it for a readable
   explanation and a structured first-difference report. Show the change,
   check the repair and rerun the independent oracle. Include a failed
   attempt and a denied effect.
3. **Let the evidence decide.** Compare correct repairs per task, human
   review steps, cold and incremental build time, execution time, peak
   memory, trace bytes and actual model usage when available. Keep the
   simplest design that helps. Record lost visibility as a cost. Retire
   an exciting optimization if it hides an effect or changes the answer.

Keep authority with the host. A compiler may simplify operations only
while preserving observable behavior, budget rules, source attribution
and the ordered effect checks. Never let a program's declared intent
stand in for the independent checks. See the [first compiler experiment](bruh-ir2-ir3-review.md#first-compiler-experiment)
and run `python native/run_differential.py --trace-report` to reproduce
the current evidence-size baseline.

## Review of the current implementation

Reviewed the Python runtime, JSON-lines path, calculators, module handling, example, tests and bootstrap driver. On Windows with Python 3.12.10, the direct suite passed 92 tests. These observations distinguish reproduced behavior from code review.

| Evidence | Consequence | Work |
| --- | --- | --- |
| Reproduced in bruh/repl.py, agent_mode. An unknown command and a goal missing its name followed by two valid evals produced only two replies for four requests. Both fail calls run inside redirected stdout. | A synchronous client waiting on readline can wait indefinitely. | 01 |
| Reproduced with remember, new, then recall in one agent process. The old value 42 came back. bruh/capabilities.py keeps a module-level store. | A new interpreter can inherit the last task's memory. The web demo replaces its process on reset, masking the difference. | 02 |
| README's let example promises "6". The agent returned "null" for let x = 6 and "42" for x * 7. exec_let returns None. | Clients trained on the example learn the wrong response shape. | 01 |
| Interpreter.describe reports state already collected by execution. examples/assistant.bru imports a module and prints at top level. | There is no source-only inventory before execution. | 03 |
| exec_use opens files independently of the capability registry. eval_call evaluates arguments before dispatch. run_goal records a start but discards the function result. | A preview must account for imports and nested effects. A completed call alone cannot establish correctness. | 03–05 |
| AgentSession.send blocks on a pipe. SESSIONS lives until reset or shutdown. Test run emitted ResourceWarning for main.bru and a listening socket. | Long-lived demos need bounded lifetimes and deterministic cleanup. | 01, 07 |
| selfhost/run.py infers failure from output containing "Error: ". bru_run already returns "done" or "error". | A successful program can print text that looks like a failure. | 08 |

## Flagship experiment | One goal, two agents, one write

Create examples/reconcile/ with a fixture, runnable program, expected trace and instructions for replaying it in two fresh processes. Use only local data. The task is to total unique invoices in integer cents. The initial data is three rows in this order.

| ID | Cents |
| --- | ---: |
| A | 1200 |
| B | 800 |
| A | 1200 |

1. Agent A inspects the source. It sees a candidate that sums every row, a candidate that groups by ID and a request to remember the verified total. Inspection executes nothing.
2. A tries the simple sum under the assumption that IDs are unique. It gets 3200. The checker reports two A rows, expects 2000 and rejects the candidate. Save this counterexample. No remembered value exists.
3. Stop after one attempt. Export a bounded JSON checkpoint. Agent B starts in a fresh process with the same inputs and a host-approved remaining allowance of one attempt. It can identify the rejected strategy without reading a transcript.
4. B groups equal invoices by ID, obtains 2000 and passes the independent checker. Preview shows one proposed remember operation. An explicit commit writes once to a test store. Repeating that commit returns the original receipt.
5. Change the last amount to 1250. The correct result is now an unresolved conflict for A. Neither first-wins nor last-wins is authorized. Ask which record governs. A change to source, fixtures or policy also makes the old checkpoint stale.

Test empty input, reordered rows, distinct IDs with equal amounts, three identical copies, missing IDs, noninteger amounts and zero. Specify that IDs are nonempty strings, amounts are nonnegative integers and booleans are invalid. Keep an independent host oracle plus hand-authored expected cases. An implementation returning the constant 2000 must fail the suite.

### Language sketch for discussion

This is deliberately speculative. Start with the existing grammar for candidate functions and use a small JSON manifest for the experiment. Promote concepts to syntax only after a second example needs them.

~~~bruh
intent "Count every invoice exactly once"

goal "reconcile" (rows) {
    require valid_rows(rows)
    attempt "sum" assuming unique_ids(rows) {
        return sum_rows(rows)
    }
    attempt "group" assuming consistent_amounts(rows) {
        return total_by_id(rows)
    }
    ensure agrees_with_invoices(rows, result)
    commit { remember("verified_total", result) }
}
~~~

In this sketch, require is a hard input check. An assumption is a testable prediction, so the first experiment can deliberately run a pure candidate and compare its prediction with evidence. A known contradiction skips that strategy on resume. Ensure is mandatory for every candidate. Commit is separate and can be refused. Keep hard constraints distinct from predictions even if the syntax changes.

## Implementation queue

### 01 • Make conversation reliable | v0.3 patch

- [x] In tests/test_bruh.py strengthen TestAgentProtocol._drive with sys.executable, a timeout, exit-code assertion, stderr on failure and exact reply count. Support raw lines for malformed JSON. Also test a single invalid command while stdin stays open so EOF cannot hide blocking.
- [x] In bruh/repl.py split validation, dispatch and emission. Dispatch returns a payload under output capture. Emit exactly once outside capture per nonblank line. Preserve the existing ok, error, result and output fields. Keep blank lines ignored. Require string cmd, source for run/eval and name for goal. Document the change for missing source.
- [x] Test an unknown command, missing goal name, non-string source, malformed JSON, syntax error, failed goal and successful print in one stream. Verify ordered replies, zero stray stdout, no output carried into the next request and successful final evaluation.
- [x] Check top-level return, break and continue, including a break inside a function called from a loop. Give invalid control transfers a source-located language error at the correct boundary. Keep valid nested loops and returns working.
- [x] Fix the README transcript and duplicate fenced command. Close the file in TestModules, then shutdown, join and server_close the HTTP fixture and reap children. Verify a clean stderr run with resource warnings enabled.

**Exit**: the four-line regression below returns four objects in order. The browser and thick-client happy paths still pass.

### 02 • Make a fresh session mean fresh | v0.3 patch

- [x] Give each default_registry() its own store via a closure. Allow explicit store injection for deliberate sharing. Check for None so an empty supplied store retains its identity. Document ownership when the same registry is reused.
- [x] Audit reset_memory callers, migrate fixtures to explicit stores and provide a compatibility note for library users. Do not clear unrelated sessions. Have new use a host-provided factory preserving the original restrictions and resetting per-session state.
- [x] Test two simultaneous registries, deliberate sharing, repeated new, separate browser sessions and calculator memory recall. Check globals, grants, audit, output and remembered values independently. Define calculator reset separately from interpreter replacement.

**Exit**: the reset regression returns "null" after new. In a second live session, its own remembered value survives the first session's reset.

### 03 • Inspect before running | first feature

- [x] Add bruh/analysis.py over the existing tuple AST. Expose inspect_source(source) through bruh/__init__.py, a CLI inspect command and JSON cmd inspect. Leave describe as a live snapshot. Start with file and line locations using existing nodes.
- [x] Report agent names, intents, functions, goals, declared capabilities, imported paths, top-level actions, candidate calls and unresolved references. Distinguish declarations under conditional or dynamic control. Traverse arguments, fallback bodies, callbacks and goal bodies. Mark unknown call targets as unknown. Do not infer purity from a missing declaration.
- [x] Default to listing use paths without opening them. Offer explicit host-supplied module resolution for a second pass. Track module origin and active import stack. Report cycles with the path chain. Preserve current repeated-import behavior for acyclic execution.
- [x] On examples/assistant.bru expect four goals, three capability declarations, helpers.bru, top-level print and zero runtime output. Test with a registry spy and module loader that fail if called. Inspect malformed source and verify a diagnostic without changing current interpreter state.

**Exit**: a fresh agent can find compute and its dependency on sum before any source executes. Golden fixtures distinguish declared, potentially used and actually observed capabilities.

### 04 • Give goals observable results and limits

- [x] Create a structured goal runner alongside run_goal. Preserve the old completion string for existing callers. Return a typed value in the new interface, keeping null distinct from "null". Define serializable values recursively. Reject functions and unsupported values with a location.
- [x] Add stable diagnostic codes alongside readable messages. Include phase, file, line, goal, attempt and a specific next action when known. Record ordered start and finish events for goals and capability calls, denials, fallbacks and budget stops. Use per-run sequence numbers. Return independent event snapshots and omit raw private data by default.
- [x] Introduce host-owned limits shared by nested functions, loops, imports and higher-order calls. Charge statements and expression visits, including loop condition checks. Bound output and check range size before allocation. Keep budget termination outside ordinary fallback recovery. Expose units consumed and remaining.
- [x] Test an empty loop, recursion, repeated fallback, large range, failed capability and successful recovery. Ensure exactly one terminal event per started operation. A recovered failure must be visible even when the caller ultimately succeeds.

**Exit**: a goal returning 42 yields a number, consumes a reproducible allowance and has matching start/end events. Legacy goal and calculator clients stay green. State clearly that runtime counters cannot interrupt an arbitrary blocking host callback.

### 05 • Let strategies compete under fixed checks

- [x] Build a small experimental runner in bruh/experiments.py. Read a versioned manifest naming input fixtures, candidate functions, assumptions, independent checker, candidate order, attempt limit and optional proposed effect. Validate names and types before starting. The host supplies the allowed checker and maximum budget.
- [x] Run each candidate in a fresh interpreter with copied inputs. Use a minimal registry of deterministic operations. Disable use in the trial profile unless a module is supplied by the host. Capture print locally. Disallow remember and clock access during evaluation, including from nested calls and top-level initialization.
- [x] Keep the original input for the checker. Record predicted assumption, observed evidence, candidate value, check verdict and cost separately. Define deterministic ordering by explicit priority then declaration order. Stop at the first verified result or when eligible strategies run out.
- [x] Distinguish invalid input, rejected candidate, blocked goal, exhausted allowance and verified result. Only verified results can produce an effect proposal. A failing checker is an error, never a pass. Run the entire invoice matrix before adding grammar.

**Exit**: the first attempt gives a useful counterexample. A wrong constant, hidden side effect or modified check cannot pass the fixture suite. A conflicting invoice yields a focused question and zero writes.

### 06 • Make handoff and replay first-class

- [x] Add a versioned JSON checkpoint at completed attempt boundaries. Include run ID, program and fixture revisions, checker and policy versions, ordered completed attempts, evidence references, remaining budget, pending action and next eligible strategies. Exclude live frames, credentials and implicit permissions.
- [x] Implement inspect, trial, resume and commit as separate operations. Introduce a protocol feature inventory so clients can detect available commands. Old commands retain their response shapes. Use explicit schema versions, stable identifiers and golden request/response pairs.
- [x] On resume validate revisions and reconstruct state from trusted inputs. Recheck the result before commit. Reapply current host permissions and remaining limits. Treat imported checkpoints as claims to validate. Reject stale or inconsistent records with a reason and a restart path.
- [x] For the demonstration use a host-owned test store with a receipt keyed by run and effect ID. Save the write and receipt together in one transaction, for example using standard-library SQLite. An identical request returns its receipt. The same ID with different content fails. Leave external integrations out until their retry guarantees are defined.
- [x] Replay recorded observations without invoking live capabilities. Compare normalized event order, verdicts and values. Exclude timestamps and process IDs. Simulate interruption before commit and after the write but before response delivery. Verify one stored effect across process restarts.

**Exit**: two fresh processes complete the flagship example. The second needs no chat history. A replay has zero live effects. A stale plan cannot commit.

### 07 • Let a human see and steer the experiment

- [x] Preserve the calculator demo and add a separate local experiment view. Show goal, active assumption, rejected result, evidence, proposed write and pending decision. Provide trial, resume, replay and explicit commit actions. Keep calculations and verdicts in bruh and its checker.
- [x] In apps/web/server.py separate the demo's allowed actions from general-purpose agent input. Keep loopback binding. Validate request shape and size before creating a session. Bound concurrent sessions, idle lifetime and response time. Serialize reset and send for each session. Avoid holding the global lock while waiting for a child.
- [x] On timeout close and reap the child, mark the session interrupted and offer resume from the last checkpoint. Do not automatically resend a write. In apps/web/index.html order fast successive actions and ignore stale responses after reset.
- [x] Test concurrent sessions, reset during an outstanding request, dead child, idle eviction, repeated shutdown and fast calculator input. Use a fake clock and controlled child for deterministic tests.

**Exit**: a human can identify why 3200 was rejected and decide whether to save 2000. Closing the server leaves no worker or listening socket behind.

### 08 • Grow the language and self-hosting together

- [x] In selfhost/run.py use the actual bru_run return status separately from printed output. Preserve run_bruh0's text interface. Test successful printing of "Error: example", real failure and reuse after failure.
- [x] Create tests/conformance/ with a manifest of supported features and expected observations. Run common programs on the host and bruh0. Compare output and normalized errors for recursion, scope, truthiness, short-circuiting, arithmetic, lists and invalid input. Track host-only and bruh0-only features explicitly.
- [x] Add a second experiment using a different domain. Have an agent repair a calculator regression from a failing button sequence, preserve all other fixtures and propose a patch for review. Score the patch with held-out sequences. Keep applying the patch a separate decision.
- [x] After both examples, write a small language proposal for the constructs that actually helped. Specify grammar, name binding, evaluation order, failure propagation, effect boundaries and migration for identifiers that might become keywords. Prefer contextual keywords. Implement one construct at a time across lexer, parser, runtime, inspection and tests.
- [x] Extend bruh0 in measured increments. Start with the smallest missing feature required by a real conformance fixture. Require a demonstrated second-stage bootstrap before claiming the interpreter runs itself.

**Exit**: shared fixtures pass on both engines. Differences are enumerated with minimal examples. Keep any feature that only helped one demo experimental.

### 09 • Harden under a hostile-author model | security

The trust model in [docs/trust-model.md](trust-model.md) designs bruh on the assumption that the author of every program could be actively dishonest. The current interpreter is **not** a security sandbox yet; this queue closes the honest gaps in that document, host-side first, in the existing Python host and stdlib.

- [x] Move the audit trail outside the program: tamper-evident, monitor-written evidence (append-only host log or hash-chained records) so `audit()` entries are observations by the host, not claims by the subject. Shipped: `bruh/auditlog.py` — a hash-chained JSONL trail written only by the monitor, with `verify_trail` catching edits, deletions and forged appends (6 regression tests); `audit()` hands out deep copies after a probe showed a bruh program could rewrite the in-process log.
- [x] Information-flow control: constrain which fixtures and capability results may reach which capabilities; a candidate should not be able to route data from `recall` into `remember` without an explicit, host-checked path. Shipped: a probe first proved a program holding both capabilities could route recalled data into a new remembered write unchecked. The trial profile denies `remember`/`recall` by default (empty allowlist, regression-tested), the two-sided gate lets a host grant `recall` without `remember`, and `default_registry` now accepts an opt-in `flow_policy` the host checks on every write (5 regression tests, `TestInformationFlow`). A plain interpreter without a policy remains unconstrained — an explicit, documented reason in trust-model §5.
- [x] Intent verification: compare declared intents against observed actions and report visible discrepancies instead of silently forgiving them. Shipped: `bruh/intent_report.py` pairs declared intents/agents/grants with audit-log observations (goals run, capability calls, denials), including `unused_grants` and an `ungranted_calls` field whose emptiness is evidence the gate held (7 regression tests, `TestIntentVerification`). `run_goal_structured` gained an opt-in host `intent_policy`; a rejection sets `ok=False` with an `intent_rejected` diagnostic so a host inspecting only `ok` can never silently forgive, and a crashing policy fails as `intent_policy_error` rather than acceptance. A probe first confirmed the gap: the program's own "intent verified" print reached nothing. Intents stay free text — no automatic matcher exists, an explicit reason in trust-model §5.
- [x] OS-level isolation options for trial runs (separate process boundaries, restricted environment) so "fresh interpreter per candidate" becomes "fresh execution boundary per candidate". Shipped: `bruh/sandbox.py` `run_isolated()` runs one goal in a fresh OS process (`bruh/worker.py`) with a wall-clock timeout that kills the run, fresh memory per run (regression-proved: a value remembered in one isolated run is invisible to the next), crash containment (`IsolationError`, never a silent in-process fallback) and no capability smuggling — the worker accepts only a declared policy (`default`/`none`), never a host callable registry (5 regression tests, `TestIsolatedExecution`). Honest boundary, documented in trust-model §5: a process boundary is not a sandbox (same user, shared filesystem); `experiments.py` keeps evaluating candidates in-process because the host checker and live registry cannot cross the boundary. Also folded in the deferred runner follow-ups: `run_goal_structured` accepts the monitor `audit_trail` and mirrors events live; `result['audit']` is a deep copy.
- [x] Hostile-input hardening tests: adversarial fixtures, checkpoints-as-claims under tampering, budget/manifest contradictions, and programs that lie in their own output, each with a regression proving the monitor still holds. Shipped as pinning regressions, not new code: probes ran 5000-deep nested parens/brackets, unterminated strings, trailing garbage, NUL bytes, 1 MB literals, 20k-statement floods and output-lying programs through `run_goal_structured` first — every attack surface already ended in a located diagnostic or a bounded result (parse-phase `recursion_exhausted` with no goal-started event, `parse_error`, `budget_exhausted` flood cap, unchanged verdict despite printed "RESULT: VERIFIED" claims, host still healthy after hostile runs). 7 regression tests (`TestHostileInputs`); checkpoint/manifest tampering was already covered by `TestCheckpoints`/`TestResumeExperiment`. Evidence: test_bruh Ran 274 OK, web 21 OK, conformance 24/24.

**Exit**: for every ❌ and 🟡 row in the trust-model status table, either a shipped protection with a regression test or an explicit, documented reason it stays open. Proposed syntax (`verify()`, `receipt()`, `policy`) stays non-runnable until a second example needs it.

### 10 • Investigate beliefs: epistemic status at runtime | epistemics

Trust-model §6 names five epistemic statuses - **told** (the program
claims it), **observed** (the host measured it), **established** (the
host independently verified it), **authorized** (the monitor granted it)
and **cannot-know** (no evidence either way). Shipped examples of each
exist across the intent report, checker verdicts, grants and receipts,
but no single runtime concept keeps them apart: nothing in the report
path stops a `told` fact from being read as `established`, which is
exactly the failure the §1 finding committed.

- [x] `bruh/beliefs.py`: a host-side module that tags every fact a host
  report carries with one of the five statuses from trust-model §6,
  mapping each status to the shipped source that justifies it
  (declarations -> told, audit events -> observed, checker verdicts on
  original input -> established, grants/manifest allowance ->
  authorized, unresolved conflicts -> cannot-know). Evidence:
  `FACT_STATUS_MAP`, `tag()`, `establish()`, `cannot_know()` and
  `check_status()` shipped; `establish()` is the only promotion path
  and refuses missing/empty/non-dict evidence with `PromotionError`
  (commit c169ced).
- [x] Non-promotion regression: a program's own claims - printed
  output, its `audit()` entries, declared intents - can never be
  tagged `established`; only host-verified facts get that status.
  Evidence: 7 `TestBeliefs` regressions, including a program that
  prints "VERIFIED" and still gets nothing established, and the
  `establish()` guard rejecting evidence-free promotion (c169ced).
- [x] Wire the tags into the intent report so report consumers read
  statuses, not raw fields. Evidence: `build_intent_report` now
  carries a `fact_statuses` field mapped from `FACT_STATUS_MAP`;
  `established` is deliberately absent because no shipped report
  field is host-verified by itself (c169ced).

**Exit**: no shipped report path can label a program-claimed fact as
host-verified, each §6 status maps to a shipped field or is honestly
absent, and regressions pin the separation.

### 11 • Give beliefs a live path in the experiment runner | epistemics

Queue 10 shipped the tagging vocabulary and the `establish()` guard,
but only tests call the guard. The experiment runner is the first
shipped host path where evidence is genuinely host-measured - the
checker sees the original input - so it deserves the real promotion
instead of a dead import.

- [x] Wire `bruh/beliefs.py` into the attempt records of
  `bruh/experiments.py`: the candidate's assumption stays `told`
  (predicted, never promoted), a blocked candidate records an honest
  `cannot-know` fact, a rejected candidate is `observed` (the checker
  measured it and said no), and a verified candidate is promoted only
  through `establish()`, with the checker verdict on the original
  input as the host evidence. Evidence: every attempt record now
  carries `belief` and `assumption_belief`; verified records go
  through `establish()` with `{"checker": "host verdict on original
  input"}` as evidence, so their source starts `host-verified:`
  (commit 87b89b1).
- [x] Regressions pin the separation on the live path: a verified
  record carries status `established` with a `host-verified:` source,
  rejected and blocked records never become `established`, the
  assumption never becomes `established`, and the new fields keep
  checkpoint export, comparison and validation round-tripping.
  Evidence: 5 `TestExperimentBeliefs` regressions including a
  checkpoint round-trip (`validate_checkpoint` returns no reasons,
  `compare_attempts` finds no differences); suites green at 289 /
  21 / 24-24 (commit 87b89b1).

**Exit**: `establish()` is called by shipped host code with real
measured evidence, no experiment result path can label a program
claim as verified, and checkpoints still round-trip with the new
fields.

### 12 • Replays against legacy checkpoints must not report false drift | honesty

Queue 11 added `belief` and `assumption_belief` to every attempt
record, but `examples/reconcile/checkpoint.json` was recorded before
that change. `compare_attempts` diffs the union of normalized keys,
so the flagship replay now reports `attempt 0: belief` and
`attempt 0: assumption_belief` as drift against a checkpoint that
simply predates the fields - false divergence in the demo that exists
to prove we never fake agreement.

- [x] Tolerate only honest absences: `compare_attempts` gains an
  opt-in `tolerate_legacy_additive` mode (default stays strict) that
  ignores a declared additive field only when the *recorded* side
  predates it; value drift on any known field still counts, and the
  driver reports tolerated fields explicitly instead of hiding them.
  Evidence: `legacy_tolerated_fields()` names the tolerated absences
  and `driver.py replay` prints them in a note; the committed
  checkpoint now replays with `differences: none` and exit 0
  (commit e4b2bbb).
- [x] Regressions pin both directions: a legacy record missing the
  additive fields compares clean under the opt-in while unknown or
  value-level drift is still reported, and the default comparison
  keeps the old strict behavior. Evidence: 2 regressions - strict
  default still reports `assumption_belief`/`belief` as differences,
  the opt-in tolerates only absences and still flags value drift on a
  carried `belief` field; suites green at 312 OK / 24-24
  (commit e4b2bbb).

**Exit**: `driver.py replay` against the committed pre-queue-11
checkpoint exits 0 with the tolerated fields named in the output, and
no path can turn a real value drift into a silent pass.

### 13 • The flagship demo needs its own regressions | honesty

Queue 12 exposed the gap: 289 unit tests passed while the shipped
`examples/reconcile` demo was broken, because no test ever ran the
driver commands against the committed artifacts. A passing suite is
not a passing demo.

- [x] End-to-end regressions run the read-only driver commands
  (`replay`, `conflict`) in-process against the committed
  `checkpoint.json` and fixtures, asserting exit status and the
  honesty lines the demo prints (tolerated fields, `writes: none`),
  without touching `receipts.db` or rewriting any committed artifact.
  Evidence: `TestExampleReconcile` loads the shipped `driver.py` and
  runs both commands; replay must exit 0 with `differences: none` and
  the tolerance note, conflict must exit 0 unresolved with no
  `STORE CHANGED` (commit d0adcf6).
- [x] The state files are proven untouched: the regressions fingerprint
  `checkpoint.json` and `receipts.db` before and after and fail if
  either changed. Evidence: both tests SHA-256 the two files around
  the run and assert byte-identical state; suites green at 293 OK
  (commit d0adcf6).

**Exit**: a future change to the attempt-record schema or the driver
fails the test suite, not just the demo.

### 14 • Native architecture: independence from Python | platform

Complete independence from Python is an explicit architectural
objective. Python is the reference implementation and bootstrap
dependency during migration, not a permanent requirement. The full
proposal lives in `docs/native-architecture.md`: measured Python
dependency inventory, native runtime/compiler evaluation, trusted
core boundary, migration strategy (queues 14-22), and measurable
conformance requirements.

- [x] Specify value representation, execution semantics,
  bytecode/IR, and authority boundaries: `docs/native-spec.md`
  lands the clauses (VR/EX/IR/AU prefixes), assigns every
  measured stage-two failure to a preventing clause, and lists
  the differential tests queue 15 must run. Inputs included the
  measured second-stage bootstrap failure: at stage two,
  `print(6 * 7)` works, but `is_map_shape` in `bruh0.bru` checks
  structure instead of the parse-time tag, so a plain list of
  `[string, value]` pairs is misread as a map (numeric indexing
  errors), `str()` of a map leaks the pair representation, and
  `bru_run` can report success while the inner program failed.
- [ ] Keep the Python implementation as the oracle: its suites must
  keep passing unchanged at every migration checkpoint, and the
  language is not restricted by the current implementation's
  limitations — divergences are recorded, not inherited.

**Exit**: a specification against which queue 15 (`bruh.exe`
executes basic `.bru` programs without Python) can be built and
differentially tested.

### 15 | Native bootstrap runtime: `bruh.exe` without Python | platform

A zero-dependency Rust crate at `native/bruh` runs `.bru`
programs with no Python at runtime. The AST-walking stage supports
debugging, the bytecode VM (IR-2) enforces instruction budgets and
execution traces (IR-3) capture sampled VM state in deterministic
JSONL. The Python implementation remains the behavioral oracle.
The [combined IR-2 and IR-3 review](bruh-ir2-ir3-review.md) tracks the
remaining architecture exit checks.

- [x] Increment 1: arithmetic, strings, map literals and
  insertion-ordered map rendering - including the `{a: 1}` and
  `[[a, 1]]` renderings that broke the second-stage bootstrap.
- [x] Increment 2: control flow (if/while/for-in/break/
  continue), user functions with live closures, assignment and
  index assignment, and host-exact error reporting: errors
  carry the host parser's first-token line and print as
  "Error: line N: message", with the differential suite at 16
  fixtures (behavioral, error-path and stage-two rendering),
  all byte-identical.
- [x] Ported map/filter/reduce/keys/sort/range/error to the
  native engine with host-exact arity text and error messages;
  the differential suite grew to 19 fixtures (short_circuit,
  try_fallback and error_builtin join), all byte-identical.
  describe/audit remain unported: they need interpreter
  introspection state the native engine does not carry yet.
- [x] Bytecode VM (IR-2): instruction inventory and VM-enforced
  budgets done behind `--vm`/`--budget`, differential suite now
  three-way (oracle/AST/VM), 19/19 byte-identical.
- [x] Execution traces (IR-3) record deterministic dispatch samples
  and a v2 end record. The harness checks that recording preserves
  process behavior and produces identical files across paired runs.

The initial VM and tracing increments shipped. Full
bootstrap parity, classified resource limits and fresh-process
restore remain open. See section 7 of `native-architecture.md`.

### 16 | Language parity with the conformance suite | platform

The native runtime must reproduce the host interpreter's observable
semantics byte-for-byte, not just on happy paths. Parity is measured
with the differential harness: every fixture must produce identical
stdout and stderr across the Python host, the native AST walker and
the native VM, with deterministic snapshots where applicable.

Increments so far:

- [x] Increment 1: probe-driven parity. Probed the oracle operand by
  operand and found five gaps in the native core: booleans were
  rejected from equality, ordering and unary minus even though the
  host's `isinstance(x, (int, float))` gate admits them (`true == 1`,
  `true < 10`, `-true` are all host behavior); float rendering
  diverged on `nan`, `inf` and tiny magnitudes; and error messages
  used double-quoted operator reprs where the host's `{op!r}` gives
  single quotes. All five fixed in the shared evaluation core so both
  native tiers inherit them: a `cmp_number` comparison gate, a
  hand-rolled Python-style float renderer (zero dependencies kept),
  bool-aware unary minus, and exact error wording. Arithmetic gates
  deliberately keep rejecting booleans, matching the host. Pinned
  probe-first, then locked in three new differential fixtures
  (`comparison_semantics`, `float_rendering`, `error_compare_mixed`);
  the harness now runs 22 fixtures three-way byte-identical with
  deterministic snapshots. The spec's equality section was corrected
  to match the oracle: NaN never compares equal to anything,
  including itself.
- [x] Increment 2: ported `describe` and `audit` natively. Probe-first,
  the host semantics were pinned verbatim: `describe()` reproduces the
  `json.dumps(indent=2)` shape exactly, its function list tracks
  execution-order declarations deduped by name (dead-branch
  declarations never register), and `audit()` prints an empty list
  until capability/goal events exist. Both native tiers now carry a
  declared-function registry appended when a function declaration
  actually executes (AST: `Stmt::Fn`, VM: `MakeFn`), mirroring the
  host's `exec_fn` semantics, and both builtins live in the shared
  `call_builtin` with the host's arity wording. The native builtin
  set is now exactly the host's 13 names, so `describe()` reports
  the engine's own builtins honestly. Two new differential fixtures
  (`describe_semantics`, `error_describe_arity`); harness at 24/24.
  The audit log stays empty on every tier for any program the native
  parser accepts - capability/goal statements are queue 17 territory.

**Exit**: every conformance-relevant semantic the native runtime
claims is pinned by a fixture, the differential harness stays green
across host, AST and VM tiers, and no parity claim rests on untested
assumption.

**Status**: complete - exit criteria met. Both increments landed:
comparison/equality/float-rendering parity (increment 1) and
`describe`/`audit` self-introspection (increment 2). The differential
harness runs 24/24 fixtures three-way byte-identical (host, native
AST, native VM) with deterministic snapshots, and every parity claim
rests on a pinned fixture. The native tier implements exactly the
host's 13 builtins; `use`/`agent`/`goal`/`intent`/`capability`
statements remain a declared divergence (native refuses them) until
the native agent runtime lands in queue 17.

### 17 | Native agent runtime | platform

The agent requirements - VM-enforced budgets, deterministic replay,
execution snapshots, capability-aware tracking, portable execution,
parallel evaluation, structured recovery, machine-readable evidence,
lightweight deployment - land as increments on the queue-15/16
native core rather than one large step. The vision verbs are `bruh
run/inspect/verify/compile/replay/test/agent`; this queue works them
in dependency order.

- [x] Increment 1 (start): `bruh inspect <snapshots.jsonl>` reads
  IR-3 snapshot evidence through a hand-rolled zero-dependency JSON
  reader and renders deterministic machine-state summaries - the
  last record by default, `--seq N` for a specific record, `--all`
  for a per-dispatch trace. It never executes bruh code, so it works
  over evidence produced by runs that hit a budget error or trap;
  malformed records are reported with the offending line number.
  The `inspect` verb is now real over the queue-15 evidence format.
- [x] Increment 2. `bruh verify <program.bru> <snapshots.jsonl>`
  re-executes with the recorded settings and compares all samples,
  final visible state, output and outcome. Successful verification
  requires successful execution. Older sample-only traces remain
  inspectable. See [the CLI contract](native-spec.md#33-snapshots-clause-ir-3).

- [x] Parse `agent`/`goal`/`intent`/`capability` statements natively
  so the snapshot `grants` field, `describe()` capability list and
  `audit()` carry real state instead of staying empty. `describe()`
  now reports real agents, intents and goals; `audit()` carries real
  `capability_denied` entries. The `grants` field and capability list
  stay empty by design (AU-1: the native runtime keeps no grant
  registry, so a program can never grant itself a capability), and the
  host-only `capability_granted`/`capability_call`/`goal_run` events
  are not emitted natively.
- [x] Native `bruh agent` loop with AU-1 capability enforcement.
  (increment 4) The native core now serves the host agent protocol
  over stdin/stdout: `bruh agent [--grant NAME ...]` runs the line
  protocol with eval, run, goal, new, audit, describe and features
  (7 commands; host-only `inspect` is not native yet), and the
  AU-1b grant registry is embedder-owned via `--grant`. Startup
  validation exits 2 on unknown names; the native runtime starts
  with an empty grant set; grants survive `new` while capability
  memory does not. `native/test_agent.py` (18 tests) asserts full
  host-vs-native payload equality on the shared surface.

**Exit**: `bruh run/inspect/replay/agent` all work on the native
core with no Python in the chain, capability enforcement is
VM-side, and execution evidence round-trips through replay.

Increments 1-4 support inspection, comparison, native agent-state
tracking and the native agent protocol loop. The differential
harness covers 32 fixtures.
Run `python native/test_ir.py` for control flow, budgets and evidence
regressions and `python native/test_agent.py` for the 18
host-vs-native agent-protocol differential tests.

## How to decide whether bruh is earning its place

Run the same invoice and calculator tasks with three approaches. Use a small standard-library Python implementation, v0.3 with an external coordinator, and the experimental bruh runner. Hold the model, task prompt, input fixtures, checker, permissions, budget and interruption point constant. Give each agent only the artifacts produced by its approach. Count the coordinator and manifest as part of the implementation.

| Question | Measure | Decision |
| --- | --- | --- |
| Can another agent finish correctly? | Successful fresh-process handoffs, repeated attempts and requests for missing context | Require every deterministic handoff fixture to pass without replaying rejected work. |
| Does the language reduce work? | UTF-8 bytes of handoff context, coordinator lines, tool calls and elapsed time | Aim for at least 30% less median handoff context than the better baseline at equal correctness. Treat this as a target to test. |
| Does it preserve the user's constraints? | Incorrect accepted results, duplicate writes, writes after denial, checks silently skipped | Any occurrence blocks promotion. |
| Does failure teach the next agent something? | Fraction of failures carrying a location, failed condition, observation and next permissible action | Require all curated failure cases to contain the relevant fields without inventing evidence. |
| Is new syntax helping? | Compare manifest and language variants on both examples. Count edits needed to add a strategy and change a checker. | Keep the library form if syntax adds cost without improving comprehension or reducing mistakes. |

First run deterministic fixtures locally. If a model harness is available, run five paired trials per task and approach, alternate order and publish the raw counts and medians. Treat small samples as exploratory. Record unavailable comparisons as unmeasured. Save results in docs/experiments/ with the commit, environment, commands and the strongest counterexample. If a simpler baseline wins, keep what it taught us and revise the design.

## Local verification and handoff

Run from PowerShell in the repo. These commands use current entry points. The two protocol probes intentionally expose v0.3 behavior before patches.

~~~powershell
Set-Location C:\Workspace\bruh
$env:PYTHONPATH = (Get-Location).Path
python -W default tests\test_bruh.py
python -m unittest discover -s tests -p "test_*.py"
python -m bruh.repl run examples\assistant.bru --goal compute
python selfhost\run.py selfhost\demo.bru

@(
  '{"cmd":"missing"}'
  '{"cmd":"goal"}'
  '{"cmd":"eval","source":"let x = 6"}'
  '{"cmd":"eval","source":"x * 7"}'
) | python -m bruh.repl agent

@(
  '{"cmd":"run","source":"capability remember; remember(1, 42)"}'
  '{"cmd":"new"}'
  '{"cmd":"eval","source":"capability recall; recall(1)"}'
) | python -m bruh.repl agent
~~~

Expected after patches: the first stream returns two errors, then "null" and "42". The second returns three successes ending in "null". The assistant computes 150. The bootstrap demo includes fib(10) = 55. Use discovery for new test modules. Check the process exit code as well as stdout.

At the end of each work session, leave a concise note with the completed item, files changed, exact checks and results, assumption challenged, unresolved issue and smallest next runnable experiment. Update checkboxes only with evidence. Preserve the historical proposal. Keep the current README accurate for shipped behavior.

**First assignment to paste into the local agent**

> Read docs/agent-roadmap.md and inspect the working tree. Start with 01. Demonstrate the missing replies with a failing regression, fix the response boundary and verify the full suite. Continue to 02 in a separate change, then make the source-only inspection demo in 03 work. Keep the invoice handoff as the destination. After each step report what the evidence changed about your approach. Leave unrelated user edits intact.
