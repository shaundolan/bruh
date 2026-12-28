# Language proposal: the constructs that actually helped

Status: **proposal**. Nothing in this document is runnable today. The runnable
language is v0.3 as shipped in `bruh/`, plus the documented bruh0 subset in
`selfhost/bruh0.bru`. Every construct below is marked PROPOSED and must not be
advertised as available until it is implemented across lexer, parser, runtime,
inspection and tests, with conformance fixtures.

Predecessor: [bruh_agent_language_proposal.md](../bruh_agent_language_proposal.md)
is the original vision document and stays in the repository unchanged. This
proposal keeps its commitments (natural expression, context, initiative,
learning) but only extends the language where we have evidence. Where the two
documents differ on specifics, this one governs, because it is grounded in the
two examples (`examples/reconcile/`, `examples/repair/`) and the conformance
suite (`tests/conformance/`).

Method, per queue 08 of the roadmap: one construct at a time, each landed
across lexer, parser, runtime, inspection and tests, with a minimal fixture on
both engines before the next one starts. Each landing records the question,
predicted benefit, smallest test, contrary evidence and decision.

Evidence vocabulary used below:

- **host** = `bruh.interpreter.Interpreter` (the Python implementation, v0.3)
- **bruh0** = `selfhost/bruh0.bru` (the self-hosted interpreter)
- fixtures are cited by name from `tests/conformance/manifest.json`

---

## 1. Index assignment (PROPOSED for the host)

Evidence: the only bruh0-only feature in the conformance manifest
(`list_index_assign`). bruh0's parser accepts `xs[1] = 9`; the host parser
accepts only `NAME '=' expr`, so the same program is a host parse error
("unexpected '=' in expression"). Index assignment made real work possible in
the repair example's domain (patched calculator state updates), and bruh0
already demonstrates it needs no new runtime concepts.

- **Grammar**: `target '=' expr` where target is `NAME` (existing) or
  `NAME '[' expr ']'` or `NAME '[' expr ']' '[' expr ']'` (nested). No other
  targets (no call results, no member chains).
- **Name binding**: the target name must already be bound; index assignment
  never defines a new name. Nested targets bind through the same rules as
  index reads.
- **Evaluation order**: target container expression, then index expression(s),
  then value expression, then exactly one write. If any step raises, nothing
  is written.
- **Failure propagation**: out-of-range index fails with the same message
  shape as index reads ("index N out of range (length M)"). Negative indices
  follow the existing read semantics on both engines.
- **Effect boundaries**: the write mutates a container the program already
  holds a reference to. No capability is invoked, no file touched. `use`-loaded
  values follow existing rules.
- **Keyword migration**: none. No new keyword; `=` is already an assignment
  operator. Programs using `xs[i] = v` today (bruh0 users) are unaffected; the
  host only grows.
- **Implementation order**: first, because it is the smallest construct with a
  demonstrated real need and zero keyword risk.

## 2. `for`-`in` loops with `break` and `continue` (PROPOSED for bruh0)

Evidence: host-only features pinned by fixtures `host_only_for_loop` and
`host_only_break`. Both examples write iteration-heavy logic; on bruh0 every
loop must be a hand-rolled `while` with an index, which is exactly where
calculator-style off-by-one regressions (the injected `len(display) == 0`
regression in `examples/repair/regression.json`) live. Iteration constructs
reduce the surface area for that class of bug.

- **Grammar**: `for NAME in expr { stmt* }`; `break` and `continue` as
  statements inside the body (any nesting depth, innermost loop wins).
- **Name binding**: the loop variable is defined in the body scope, fresh per
  iteration, and does not leak after the loop (the host currently redefines it
  in the enclosing environment each iteration; the proposal tightens this to
  body-scoped, which is a behavior change to pin with fixtures before landing).
- **Evaluation order**: the iterable expression is evaluated exactly once,
  before the first iteration. Element expressions are not supported
  (no comprehensions in this proposal).
- **Failure propagation**: non-list iterable fails ("for-in expects a list").
  An error inside the body propagates out of the loop; a `try` outside the
  loop can still catch it. `break`/`continue` never cross a `try` boundary
  (the host already re-raises them past `try`; preserve that).
- **Effect boundaries**: none. Loops are pure control flow; they add no
  capability. The host's loop-depth guard (used to reject `break` outside a
  loop) stays.
- **Keyword migration — contextual keywords**: `for`, `in`, `break`,
  `continue` are **contextual**, not reserved. `for NAME in` and a `break` /
  `continue` in statement position inside a loop body are keywords; anywhere
  else they remain ordinary identifiers. Evidence that this matters: bruh0
  today parses `break` as a variable reference (fixture `host_only_break`
  reports "undefined variable: break"), which shows old code can already
  contain these names as identifiers. Rule: a name that is currently a valid
  identifier stays valid unless it appears in a position where only the
  keyword reading is syntactically possible. Migration tooling: a lint check
  that reports programs where a contextual keyword reading changes meaning,
  so ambiguity stays visible instead of silently resolving.

## 3. `try` / `fallback` (PROPOSED for bruh0)

Evidence: host-only feature pinned by fixture `host_only_try`. The shipped
calculator (`apps/calc.bru`) depends on it: `equals()` wraps the operation in
`try { } fallback` so division by zero becomes a displayed "Error: ..."
instead of a dead program, and the repair example's `divzero`/`guard`
sequences exercise exactly that. Without it, bruh0 cannot host the calculator.

- **Grammar** (host syntax, unchanged): `try { stmt* } fallback expr` or
  `try { stmt* } fallback { stmt* }`. No `else`, no exception types.
- **Name binding**: inside the fallback, `err` is bound to the failure message
  as a string. `err` is contextual: it exists only in the fallback scope and
  disappears on exit. Code that uses `err` as an ordinary name outside a
  fallback is unaffected.
- **Evaluation order**: the body runs first; the fallback runs only if the
  body raised. The fallback expression is evaluated in the fallback's scope
  with `err` bound.
- **Failure propagation**: a failure inside the fallback propagates out; there
  is no nested recovery beyond what the program writes. Only `BruhError`-class
  failures are caught; host-level crashes are not.
- **Effect boundaries — the key rule**: `try` may catch a failure but may not
  re-run the failed effects. The fallback receives a message, not a resumable
  state. This is deliberate: a caught failure must not become silent success.
  A program that catches an error and then reports success without saying so
  is the failure mode the repair example scores against (held-out sequences
  exist precisely to catch "fixed the diagnostic, broke the fixture").
- **Keyword migration — contextual keywords**: `try` and `fallback` are
  contextual for the same reason and under the same rule as section 2.
- **Implementation order**: third, after bruh0 gains `for`/`break` (the
  fallback block form is simpler to land once structured control flow exists).

## 4. Map literals and indexing (PROPOSED for bruh0)

Evidence: host-only feature pinned by fixture `host_only_map`. The reconcile
example's `total_by_id` aggregation is a map problem, and the flagship
demonstration reads better once "group by id" is a literal instead of
parallel lists.

- **Grammar**: `{ "key": expr, ... }` and `NAME '[' expr ']'` for reads.
  String keys only in this proposal; no symbol or number keys, no nested
  literal keys.
- **Name binding**: no new bindings; a map is an ordinary value.
- **Evaluation order**: keys and values left to right, once each, at literal
  evaluation.
- **Failure propagation**: reading a missing key follows the existing host
  rule (pinned by a fixture before landing; if the host currently errors, the
  error message shape is standardized here rather than invented).
- **Effect boundaries**: none. Maps are plain data.
- **Keyword migration**: `{` and `}` are already block delimiters in bruh.
  This is the one construct with real token-level migration risk: a block in
  statement position that begins with a string literal followed by `:` is a
  map literal; otherwise braces stay blocks. The disambiguation must be
  decided in the lexer/parser and pinned with a fixture showing a block whose
  first statement is `"key": ...`-shaped is impossible (string-literal
  statements are not valid statements), so the ambiguity is structural, not
  contextual. This is the most expensive construct here; it lands last.
- **Implementation order**: fourth.

## 5. Truthiness of empty containers (PROPOSED decision: align bruh0 to the host)

Evidence: divergent fixture `truthiness_empty_list`. The host treats `[]` and
`{}` as falsy; bruh0's `is_truthy` falsifies only `null`, `0` and `''`. Two
truth tables mean every guarded loop and every "if there are rows" check is
portability risk — the exact class of bug the repair experiment injects.

- **Proposed rule**: falsy is exactly `null`, `0` (and `0.0`), `''`, `[]`,
  `{}`. This is the host's current `truthy()`.
- **Direction**: change bruh0, not the host. Rationale: the host rule is what
  both examples were written against, and "no rows left" reading as false is
  the natural-expression reading the original proposal asked for.
- **Failure propagation / effect boundaries**: not applicable; this is a
  predicate rule, not a statement.
- **Keyword migration**: none.
- **Migration for existing programs**: programs in the wild that relied on
  `[]` being truthy on bruh0 must be found by the conformance suite, not by
  hope. Land as a measured increment (queue 08 item 5 candidate) with the
  divergent fixture flipped from "expected to diverge" to "shared".
- **Visible ambiguity note**: until bruh0 changes, the divergence stays
  pinned. Do not resolve it in documentation only; a doc that says "prefer
  the host rule" while a fixture says "they diverge" is the failure mode this
  proposal exists to avoid.

## 6. Source-only inspection (PROPOSED addition to inspection)

Evidence: the roadmap review table records that `describe()` reports state
already collected by execution — there is no pre-execution inventory. An
agent that wants to know what a program declares (functions, goals,
capabilities, arity) must currently run it, which mixes "what does it say"
with "what does it do".

- **Grammar**: a new inspection entry point on the host side, e.g.
  `inspect_source(source)` already exists for token-level structure; the
  proposal extends the description layer to report declarations (function
  names and arity, goal names, declared capabilities) parsed from source
  **without executing any statement**.
- **Name binding / evaluation order / failure propagation**: not applicable —
  inspection does not evaluate. Parse errors are reported as parse errors and
  nothing else.
- **Effect boundaries**: hard boundary. Source-only inspection must not
  invoke capabilities, open files (`use` targets are reported as declared,
  never loaded), or run `goals`. This is the inspection counterpart of the
  rule that `exec_use` currently opens files independently of the capability
  registry (roadmap review table): the fix is to separate "declared" from
  "executed" at the inspection layer first.
- **Keyword migration**: none; this is host tooling, not syntax.
- **Implementation order**: can land any time; it is the cheapest item and it
  improves every other item's test story (fixtures can assert declarations
  without side effects).

---

## What this proposal does NOT propose

- The original document's natural-language execution ("show me the weather
  today"), proactive assistance and self-improvement remain **vision**, not
  grammar. They stay in the vision document; they are not syntax here.
- `require`, `attempt`, `assuming`, `ensure`, `commit`, `verify()`,
  `receipt()` and `policy` remain **non-runnable proposals** reserved by
  queue 09 of the roadmap until a second example needs them. Nothing in this
  document grants them grammar.
- Comprehensions, exception types, `else` clauses, number/symbol map keys,
  multi-target assignment and member chains are explicitly out of scope. If
  a construct only helped one demo, it stays experimental per the queue 08
  exit criterion.

## Landing order (each item = one reviewable commit, evidence-backed)

1. **Source-only inspection** (§6) — cheapest, no syntax, improves testing of
   everything after it.
2. **Host index assignment** (§1) — smallest syntax change, zero keyword risk,
   closes the only bruh0-only divergence on the host side.
3. **bruh0 `for`/`in`/`break`/`continue`** (§2) — contextual keywords with a
   lint-visible migration rule.
4. **bruh0 `try`/`fallback`** (§3) — needed before bruh0 can host the
   calculator.
5. **Truthiness alignment** (§5) — behavioral change, lands as a measured
   increment with the conformance fixture flipped to "shared".
6. **bruh0 map literals** (§4) — most expensive (brace disambiguation), lands
   last.

Each landing follows the per-experiment record: question, predicted benefit,
smallest test, contrary evidence, decision — and each one must not become
additional authority for anything (§3 effect boundaries, §6 hard boundary).
Enthusiasm does not widen a construct; evidence does.