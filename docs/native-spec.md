# Queue 14 spec | Value representation, execution semantics, bytecode, authority

Status: specification, not implementation. Nothing in this document is
runnable. It is the successor to `docs/native-architecture.md` and
satisfies queue 14's exit criterion: a specification against which
queue 15 (a native bootstrap runtime) can be built and differentially
tested.

Oracle rule: where this document is silent or ambiguous, the Python
implementation at the queue-14 commit is the semantic authority, and
the 330-test suite plus the 24-fixture conformance runner are the
behavioral contract. The spec pins clauses; the oracle pins details;
neither may be changed to make the other pass.

## 1. Value representation

### 1.1 Tagged values (clause VR-1)

Every runtime value carries a tag. The native value is a
discriminated union, never a structural guess:

| Tag | Payload | Notes |
| --- | --- | --- |
| `nil` | - | The only null. `null` in source. |
| `bool` | true/false | Distinct from integers. No 0/1 coercion at the boundary. |
| `int` | arbitrary-precision integer | Overflow is an error, never silent wrap. |
| `float` | IEEE-754 double | NaN never compares equal to itself; equality clauses below pin this. |
| `string` | immutable UTF-8 sequence | Indexing/length are code-point based, matching host behavior. |
| `list` | ordered sequence of values | Mutable. |
| `map` | insertion-ordered map, string keys only | Mutable. Key insertion order is part of observable behavior (`str()`, iteration). |
| `fn` | closure: code ref + captured environment | First-class, matching the escaping-closure fixture. |
| `host-opaque` | registry handle | Capability functions that return host handles; not introspectable, not serializable. |

### 1.2 No shape-based type dispatch (clause VR-2)

Type tests and type-dependent behavior read the tag, never the shape.
This clause exists because of the measured stage-two failure:
`bruh0.bru` tags maps at parse time (`["map", pairs]`) but
`is_map_shape` (line 519) dispatches on structure, so a plain list of
`[string, value]` pairs is misread as a map and numeric indexing of it
errors (`line 713: map keys must be strings, got 0`). Under VR-2 that
program prints `[a, 1]`, matching the host.

Corollaries:

- **VR-2a**: An empty list is never a map. The documented
  empty-list/empty-map ambiguity (`bruh0.bru` lines 511-518) is
  extinct by construction, not by documentation.
- **VR-2b**: Map keys are `string`-tagged only, enforced at map
  construction with a typed error carrying the offending tag, not by
  string conversion.

### 1.3 Serialization fidelity (clause VR-3)

The wire format (used by checkpoints, the agent protocol, and
execution snapshots) is tag-preserving:

- JSON remains the transport, with maps as objects and lists as
  arrays. Tag information is carried by JSON's own type system
  (`null`, `true/false`, number, string, array, object); `int` vs
  `float` is carried by an explicit marker only where the oracle
  distinguishes them (currently nowhere in checkpoint values, so the
  marker is reserved, not used).
- **VR-3a**: `str(map)` renders `{key: value, ...}` in insertion
  order, identical to the host. The stage-two divergence
  (`str({"a": 1})` printing `[[a, 1]]`) is a VR-3a violation and is
  pinned as a differential test.
- **VR-3b**: Round-trip property: for every value the checkpoint
  schema accepts, `decode(encode(v))` equals `v` under the equality
  clauses of section 2.5. The existing `compare_attempts`
  strict/legacy-tolerant discipline carries over to snapshot
  comparison.

### 1.4 Identity and mutation (clause VR-4)

Lists and maps are reference values: two names bound to the same list
observe each other's mutation, exactly as the host's Python lists and
dicts do today. `fn` values compare by identity, never by structure
(structural comparison of closures is undefined and must error, not
guess).

## 2. Execution semantics

### 2.1 Truthiness (clause EX-1)

Pinned to the host's `truthy()` (`bruh/interpreter.py`): falsy is
exactly `null`, `false`, `0`, `0.0`, `""`, `[]`, `{}`. Everything
else, including `fn` and `host-opaque`, is truthy. The
`truthiness_empty_list` conformance fixture is the differential test;
bruh0's current divergence from this rule stays pinned until a
bruh0-side fix lands (the language-proposal section 5 decision
stands: change bruh0 to the host rule, never the reverse).

### 2.2 Errors and failure status (clause EX-2)

Errors are typed, carry a source line, and propagate to the nearest
handler; there is no third path:

- **EX-2a**: Every evaluation entry point returns a status. A failed
  program never presents as success at any nesting level. The stage-two
  finding - outer `bru_run` reporting `done` while the inner program
  failed - is the named violation this clause prohibits. The native
  equivalent of `bru_run` must return a structured result
  (`{status, output, error}`) and the runner must check it; the
  conformance gate in `docs/native-architecture.md` section 7 makes
  "failure status is never swallowed" a measurable requirement.
- **EX-2b**: Error taxonomy is closed and machine-readable:
  `syntax`, `name`, `arity`, `type` (including map-key and index
  errors), `effect-denied`, `budget`, `recursion`, `serialization`.
  Human-readable messages remain, but classification is a field, not
  a substring of prose. The current host error strings are the
  initial message corpus; classifications map from them.
- **EX-2c**: `error(...)` raised in user code produces a `type`
  (application) error with the user's line number; it is
  indistinguishable in shape from engine errors except in
  classification, so `try`/`fallback` semantics do not depend on the
  error's origin.

### 2.3 Evaluation order (clause EX-3)

Left-to-right, once each, for: binary operands, call arguments, map
literal keys and values (pinned by language-proposal section 4), and
list literal elements. No lazy evaluation, no short-circuit beyond
the existing `and`/`or` short-circuiting fixture. Function call
arguments are evaluated before the callee body begins.

### 2.4 Recursion and budgets (clause EX-4)

The Python implementation's two-phase recursion handling is the
behavioral spec, moved into the VM:

- Call depth and instruction count are VM counters, not host-stack
  accidents. Hitting a limit raises a `recursion` or `budget`
  classified error with a machine-readable record (mirroring the
  `recursion_exhausted` attempt record in `bruh/experiments.py`).
- Limits are set by the caller (host) per execution, never by the
  program. A program cannot raise its own budget. This is the
  budget-enforcement design the architecture doc promises agents.

### 2.5 Equality (clause EX-5)

`==` is structural for `nil`, `bool`, numbers (int/float compare
numerically across tags), strings, lists (element-wise, order
sensitive), and maps (key set and per-key values, order
insensitive). `==` on `fn` and `host-opaque` is identity. Booleans
participate numerically in equality and ordering (`true == 1` holds,
`true < 10` holds) even though arithmetic rejects them. NaN never
compares equal to anything, including itself: `n == n` is false for
every NaN. These rules are transcribed from the host's comparison
behavior and pinned fixture-by-fixture by the queue 16 parity work
(`native/fixtures/comparison_semantics.bru` and
`native/fixtures/float_rendering.bru`).

### 2.6 Determinism (clause EX-6)

Same input program, same initial state, same capability grants, same
budget: identical output, identical error, identical audit trail.
No hash-order iteration anywhere (map order is insertion order, VR-1).
This is what makes `replay` and checkpoint comparison sound at the
native tier - the same contract queue 06/12/13 established for the
Python host.

## 3. Bytecode and IR

### 3.1 Layering (clause IR-1)

Three layers, each independently testable:

1. **AST**: the parser's output, kept as a debuggable tier
   (AST-walk execution mode) so the Python tree-walker and the native
   VM can be compared instruction-region by instruction-region.
2. **Bytecode**: a stack-machine instruction set over tagged values.
   Instructions are typed-neutral (operands carry tags); type checks
   are explicit `check`/`jump-if-fails` instructions so the VM core
   never dispatches on structure.
3. **IR**: a linearized form for future AOT compilation (queue 21).
   Bytecode is the only backend queue 15 must implement; the IR is
   specified enough to not paint queue 21 into a corner (SSA-friendly,
   explicit capability-check nodes), not implemented.

### 3.2 Instruction set sketch (clause IR-2)

Minimal for queue 15: `load-const`, `load-name`, `store-name`,
`pop`, `dup`, arithmetic/comparison ops (typed), `make-list`,
`make-map`, `index-get` (typed: list-index vs map-key are distinct
instructions - no runtime shape probing), `index-set`, `call`,
`return`, `jump`, `jump-if-falsy`, `try-begin`/`try-end` (handler
table, matching `try`/`fallback` semantics), `check-capability`,
`tick` (budget counter). Queue 17 extends the inventory with the
agent-state statements `declare-agent`, `declare-goal`,
`declare-intent` and `declare-capability`, plus `keep-last` and
`reset-last` bookkeeping for the agent protocol's eval
last-value semantics. `declare-capability` consults the
embedder-owned grant set (AU-1b, supplied by `bruh agent
--grant`): an ungranted name audits a `capability_denied` record
and then raises the AU-1 safety-gate error, matching the shipped
gate. The queue-19 follow-up extends the inventory with `use`,
which loads, parses and executes an imported file inline:
the AST tier runs it directly, and the VM tier's `use`
instruction shares the function table, tick budget,
try-stack and snapshot context of the importing program so
traces stay one flat deterministic sequence. The differential
fixture `native/fixtures/use_main.bru` exercises it.
`check-capability` remains reserved; enforcement is inline
in the `call` arm. The exact encoding is queue 15's choice;
the instruction *inventory* is this spec's contract because it is
what the conformance fixtures exercise.

### 3.3 Snapshots (clause IR-3)

A resumable execution snapshot must preserve the instruction pointer,
control stacks, value stack, variable environments, VM counters and
host grant state under VR-3. That remains a design goal. The current
implementation produces a deterministic trace for inspection and
re-execution from the beginning. It cannot restore a suspended VM.

#### Current CLI contract

- `--vm --budget N` allows N instruction dispatches, including zero.
  The next dispatch fails before incrementing the counter. Without
  `--vm`, the CLI rejects `--budget`. Builtin work and host resources
  need separate limits.
- `--vm --snapshot-out PATH [--snapshot-each N]` creates or replaces
  PATH. N defaults to 1 and must be positive. Every Nth dispatch
  emits the pre-instruction state. Sample sequence numbers start
  at zero and ticks start at one.
- The last JSONL line has `end: 2`, `each`, `ticks`, `budget`, `error`
  (null on success), `prints` (ordered strings) and the final visible
  stack, frames, calls, loops, traps and grants. It has no sample
  sequence number. It is emitted even for zero samples and runtime
  failures. Parse failures occur before recording. Write or flush
  failures fail the run. Treat traces as private program data.
- `bruh inspect <snapshots.jsonl> [--seq N | --all]` reads the last
  sample, one numbered sample, or all samples without executing code.
  It reports the end summary when present unless selecting a specific
  sample. Legacy sample-only traces remain inspectable.
- `bruh verify <program.bru> <snapshots.jsonl>` executes the program
  using the recorded budget and cadence. It compares all sample lines
  and the end record in canonical writer format, including field order
  and spacing, ignoring platform line endings. Regenerate legacy
  traces with `--snapshot-out` before verification. Replay suppresses
  program prints. Exit 0 requires a match and successful execution.
  A matching failed run reports `trace matched, execution failed` and
  exits 1. Mismatch or invalid evidence also exits 1 with a diagnostic.
  Usage and file-open errors exit 2.
- `bruh agent [--grant NAME ...]` serves the host agent protocol
  on stdin/stdout: one JSON request per line, one JSON payload per
  line (`eval`, `run`, `goal`, `new`, `audit`, `describe`,
  `features`). `--grant` names the AU-1b embedder-owned registry;
  an unknown name, a missing value or extra positionals exit 2
  before any payload. The native runtime starts with an empty
  grant set, so capabilities fail the two-sided gate until
  granted. `features` reports 7 commands; host-only `inspect` is
  not native yet.
- `bruh run <program.bru> [--goal NAME] [--grant NAME]...`
  executes a bruh application on the VM tier (queue 20). Prints
  are not captured: they flow to stdout, and `--goal NAME` runs a
  goal afterwards and prints its result. `use` paths resolve
  against the program file's directory, matching the host's
  `repl run`. The AU-1 empty grant set applies: `--grant` takes
  the same six names as the agent verb, and unknown names exit 2
  before the program runs. Exit 0 on success, 1 on runtime or
  goal failure with the native `Error:` prefix, 2 on usage and
  file errors. Divergences from the host `repl run`: the host
  prints lowercase `error:` on failure, and the host default
  registry already includes `remember`/`recall`, so the host
  accepts capability statements that native denies without
  grants.

A trace match is limited to the recorded observations. Distinct
sources may yield identical observations. The evidence supplies the
replay settings and cannot establish provenance, constrain untrusted
code or authorize effects. See the [IR-2 and IR-3 review](bruh-ir2-ir3-review.md)
for the remaining conformance gates.

#### Known divergences in the native agent protocol

The native `bruh agent` loop matches the host protocol on the
shared surface, with these explicit divergences:

- No native `inspect` command yet: `features` reports 7 commands
  against the host's 8.
- A malformed request line reports the native parser's message
  after the `bad JSON: ` prefix, so the payload is not byte-equal
  to the host's Python exception text.
- The recursion-depth guard error carries a `line N: ` prefix that
  the host path does not emit.
- Lone surrogate escapes in request JSON decode to U+FFFD instead
  of being preserved.
- `sum` accumulates i64; host Python integers are unbounded.
- Float memory keys at or above 1e16 may format differently from
  Python's repr.
- Non-string memory keys fall back to the language's
  stringification as the memory key.
- Eval last-value semantics use `keep-last`/`reset-last`
  instructions; the observable behavior matches the host, but the
  host implements this in the interpreter rather than the
  instruction stream.

## 4. Authority boundary clauses

### 4.1 Capability enforcement (clause AU-1)

- **AU-1a**: A capability check happens at the call boundary, in the
  VM, before any effect-bearing instruction executes. Two-sided,
  matching the shipped gate: the name must exist in the registry
  *and* be declared before use in the program.
- **AU-1b**: The registry is owned by the embedder (host), never by
  the program. An empty registry must fail program load - the
  existing two-sided-gate tests are the behavioral spec and get
  native equivalents.
- **AU-1c**: `host-opaque` values (VR-1) cannot be forged,
  introspected, or serialized; they can only be obtained by calling
  a granted capability.

Queue 17 increment 3 implemented the program side of AU-1 natively:
`capability <name>` in either native tier appends a
`capability_denied` audit entry and then fails with the host's exact
message. Queue 17 increment 4 completes AU-1 natively: the `bruh
agent` loop owns the AU-1b registry, supplied by the embedder on
the command line (`--grant NAME`, restricted to the six default
capability names, validated at startup with exit 2 on anything
else) and never program-modifiable. The native runtime starts with
an empty grant set, so a program cannot grant itself a capability;
granted declarations append `capability_granted`, granted calls
append `capability_call`, and grants survive `new` while
capability memory does not.

### 4.2 Audit and evidence (clause AU-2)

Every effect-bearing call appends an audit record before the effect
runs (append-only log, same contract as `bruh/auditlog.py`):
capability name, argument digest, budget state, timestamp source,
result class. Audit writes cannot be suppressed by program code.

### 4.3 Budgets (clause AU-3)

Budgets are checked by the VM at `tick` and at capability-call
boundaries: instruction count, call depth, wall-clock (host-supplied
monotonic source), and per-capability quotas. Exhaustion produces a
classified `budget` error plus a machine-readable record - the same
evidence shape the experiment runner already emits for `exhausted`
attempts.

### 4.4 Isolation tiers (clause AU-4)

The trusted core provides process-level isolation only. Sandbox
enforcement beyond capabilities (OS isolation, taint tracking,
information-flow) stays out of scope, recorded as open in
`docs/trust-model.md` - the honest-scope discipline carries into the
native design: state what is enforced, never imply more.

## 5. Stage-two failure assignments

Each measured finding from `docs/native-architecture.md` section 3 is
assigned to the clause that prevents it in the native design:

| Finding | Prevented by | Differential test |
| --- | --- | --- |
| `[["a", 1]]` indexed numerically errors (`line 713`) | VR-1, VR-2 (`index-get` split by tag, IR-2) | conformance fixture `lists` + new pair-list fixture |
| `str({"a": 1})` prints `[[a, 1]]` | VR-3a | new map-render fixture; host prints `{a: 1}` |
| Empty list vacuously map-shaped | VR-2a | new empty-container fixture |
| `bru_run` reports `done` on inner failure | EX-2a | nesting-level status test at every bootstrap stage |
| Error text is the only classification | EX-2b | every fixture asserts classification, not just message |

## 6. What this spec deliberately does not fix

- **bruh0 stays as-is** (a reference artifact of the migration). Its
  `is_map_shape` ambiguity is documented and pinned, not patched
  mid-migration: patching bruh0 now would change a reference artifact
  while the native design that supersedes it is unspecified. The
  first queue-15 differential run will treat every bruh0 divergence
  above as a known, recorded gap.
- **No standard library** is specified here; collections beyond the
  builtins are queue 19, behind AU-1; the queue-19 spec now lives in
  `docs/stdlib-spec.md`.
- **Concurrency** is unspecified; deterministic single-threaded
  execution (EX-6) comes first, because replay and snapshot semantics
  must be sound before threads exist.

## 7. Exit check

Queue 14 exits when: this document is committed (done), the roadmap
section reflects it, and queue 15 can be started without inventing
any semantic decision that this spec leaves open. The open decisions
are explicitly queue 15's: bytecode encoding, memory management
strategy, and the native toolchain language for the tiers above the
core (architecture doc section 4 recommends a Rust core; the
recommendation is not binding on encoding choices).