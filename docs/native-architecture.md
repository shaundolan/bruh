# Queue 14 | Native architecture proposal | Independence from Python

Status: proposal. No native code exists yet; nothing here is runnable.
This document opens queue 14 and records the decisions, the measured
dependency inventory, and the second-stage bootstrap investigation that
motivate it.

## 1. Objective

Complete independence from Python is an explicit architectural
objective. Python is the reference implementation and bootstrap
dependency during migration; it is not a permanent architectural
requirement.

Three distinct ambitions, all pursued, in this order:

| Objective | Meaning |
| --- | --- |
| Native runtime | Install and run bruh without Python. |
| Self-hosting | Implement bruh's compiler and development tools in bruh itself. |
| Native compilation | Compile bruh applications into standalone executables. |

The existing Python implementation is preserved as a reference oracle
throughout the migration: an independently implemented engine against
which every native language decision is tested.

### Why this matters for agents specifically

While Python sits underneath, bruh inherits Python's execution-model
decisions. A native runtime lets us design around agent requirements
deliberately: execution budgets enforced by the VM, deterministic
scheduling and replay, first-class execution snapshots, capability-aware
memory and information-flow tracking, portable agent execution, parallel
evaluation of competing solutions, structured failure recovery,
machine-readable execution evidence, and lightweight deployment.

The trust argument does not favor Python. Trust comes from enforced
authority and isolation, not from the implementation language
(NIST's reference-monitor architecture is the right frame). What
matters is who controls permissions, memory, execution boundaries and
external effects - and a native core can enforce those boundaries more
directly than a host interpreter that happens to be Python.

## 2. Python dependency inventory (measured at e5c92b8)

Every Python line in the repository, by role. Counts are lines of
`.py`, measured after the PR #1 merge.

### Core engine (`bruh/` package - 4,018 lines)

This is what a native runtime must eventually replace or re-implement:

| Module | Lines | Role | Native replacement path |
| --- | --- | --- | --- |
| `interpreter.py` | 698 | Tree-walking evaluator, builtins, scoping | Bytecode VM or AST interpreter in the native core |
| `checkpoints.py` | 528 | Schema 1/2 checkpoints, resume, attempt comparison | Re-implement in bruh (toolchain tier) over native value representation |
| `experiments.py` | 432 | Manifest-driven experiment runner, comparison modes | Same: bruh-tier toolchain once the runtime exists |
| `analysis.py` | 400 | Static analysis / inspection | Native toolchain (`bruh inspect`) |
| `runner.py` | 395 | Agent protocol runner | Native agent runtime (queue 17) |
| `parser.py` | 355 | Recursive-descent parser | Native parser; self-hosted parser later (queue 18) |
| `repl.py` | 312 | REPL | Native REPL |
| `auditlog.py` | 162 | Append-only audit log | Trusted core primitive |
| `capabilities.py` | 122 | Default capability registry | Trusted core: capabilities live in the engine boundary |
| `beliefs.py` | 121 | Epistemic status tracking | Pure logic; ports directly, later in bruh |
| `lexer.py` | 118 | Tokenizer | Native lexer |
| `store.py` | 106 | Receipt store (sqlite3) | Native store behind a capability |
| `intent_report.py` | 98 | Intent report assembly | Pure logic; ports directly |
| `sandbox.py` | 91 | Resource limits | Superseded by VM-enforced budgets |
| `worker.py` / `__init__.py` | 80 | Plumbing | - |

### Host applications and tools (not engine, replaced last)

| Area | Lines | Note |
| --- | --- | --- |
| `tests/` (test_bruh 4,060 + test_web 482 + conformance 185) | ~4,700 | The oracle. Test bodies are Python but assert bruh behavior; conformance fixtures are language-level and portable as-is |
| `examples/` + `docs/experiments/` drivers | ~1,600 | Demo coordinators; migrate with the toolchain |
| `apps/` (web bridge, thick client, steering) | ~800 | Window dressing over the engine; unaffected by engine language |
| `selfhost/run.py` | 75 | The bootstrap loader; its job ends when `bruh.exe` exists |

### Third-party dependencies

None. The engine uses only the Python standard library: `json` (8
imports), `os` (4), `sys` (3), `copy` (3), `io` (2), `hashlib` (2),
`contextlib` (2), plus single uses of `datetime`, `time`, `math`,
`subprocess`, `sqlite3`. Every one has a direct native equivalent, and
none is a library lock-in. Migration risk is entirely in the engine,
not in dependencies.

### The bootstrap loader is not the whole story

An earlier README claim held that Python is "only the bootstrap
loader." Instrumentation after bootstrap completes measured, for a
single `print(6 * 7)`: 1,936 expression evaluations, 414 statement
executions, 114 function executions - 2,464 Python calls to print 42.
Python is the execution engine underneath the bruh-written interpreter.
The corrected claim, recorded here so the roadmap history stays
honest: `selfhost/bruh0.bru` runs a subset of the language; full
language execution still runs on Python.

## 3. Second-stage bootstrap investigation

The genuine second stage - Python runs `bruh0.bru`, which interprets
`bruh0.bru` again - was reproduced and root-caused at the merge commit
e5c92b8.

### What works

- `print(6 * 7)` at stage two (inner `bruh0.bru` source with
  `print(6 * 7)` appended) prints `42`, status `done`. Arithmetic,
  function definitions, and calls survive one interpreter hop.

### What fails, and why

1. **List/map shape ambiguity (the line 713 failure).**
   `let l = [["a", 1]]; print(str(l[0]))` at stage two fails with
   `Error: line 713: map keys must be strings, got 0`. Root cause:
   `bruh0` maps are tagged at parse time (`["map", pairs]`,
   `bruh0.bru` line 489), but `is_map_shape` (line 519) checks shape
   structurally instead of checking the tag. A genuine list whose
   elements are all `[string, value]` pairs is indistinguishable from
   a map by shape, so numeric indexing of a plain list enters the map
   branch and errors. On the host, the same program prints `[a, 1]`
   correctly. The empty-list vs empty-map ambiguity is already
   documented at `bruh0.bru` lines 511-518; the pair-list case is the
   same disease in a worse form.
2. **Failure-status swallowing.** `bru_run` prints `Error: ...` and
   returns `"error"` in its fallback (lines 954-956), but callers that
   discard the status see a successful run - the outer interpreter
   reports `done` while the inner program failed. A second indexing
   failure was reported behind the map issue, consistent with errors
   being absorbed at multiple levels.
3. **String-render divergence.** `str({"a": 1})` prints `{a: 1}` on
   the host but `[[a, 1]]` in bruh0 - the pair representation leaks
   through the string boundary, so even successful stage-two programs
   would diverge from the oracle on map rendering.

### Native stage two (queue 18, increment 1)

The first queue-18 increment proves the bootstrap direction end to
end: `selfhost/bruh0.bru` - the bruh-written interpreter - now loads
into the native VM through the agent protocol and matches the Python
host oracle on the reference set. `native/test_stage2.py` (five
differential tests) loads bruh0 once into the native VM, then evaluates
each case via `bru_run(...)` and compares the `(status, output)` pair
against `selfhost/run.py` on the host:

- `print(6 * 7)` returns `("done", "42")` on both sides.
- Failure propagates: `let x = 1` followed by `x()` yields an `error`
  status with the failure line on both engines.
- Recursion works: an explicit-return `fib(12)` returns `("done",
  "144")` on both sides.
- The line-713 shape bug reproduces identically on native and host
  (`let l = [["a", 1]]; print(str(l[0]))` errors with "map keys must
  be strings, got 0"). The bug lives in bruh0's untyped structural
  dispatch, not in either engine, so the divergence is a shared fact
  rather than a native regression - and is asserted as such.

Two subset facts about bruh0 are documented rather than hidden:

1. `bru_run` requires explicit `return` in functions; the
   if-as-expression idiom does not yield a function value and fails at
   stage two (`line 673: cannot add null and null`) on both engines.
2. The shape bug above is a bruh0 limitation that the native core must
   not inherit: it is one of the motivating observations for the
   tagged-value design in the next section.

Queue 18 proper - a compiler written in bruh that compiles itself -
builds on this bootstrap: the native VM can now execute stage-two
bruh, which is the platform the compiler will be written for.

### Native stage two (queue 18, increment 2): a compiler written in bruh

The second increment moves one step toward self-hosting: a compiler
and an IR interpreter written in bruh, executed by the bruh0
bootstrap itself. Two new files join the toolchain:

- `selfhost/compile0.bru` - `bru_compile(source)` compiles the bruh
  subset (print/let/if-else/while/fn/assignment/expression-calls,
  arithmetic, comparison, string ops) to a textual stack-machine IR.
  One instruction per line: `pushi`, `pushs`, `pushb`, `pushn`, `add`
  through `mod`, `neg`, `eq`/`ne`/`lt`/`le`/`gt`/`ge`, `len`, `strf`,
  `print`, `store`, `load`, `call @name argc`, `jmp`, `jf`, `lbl`,
  `ret`, `pop`. Strings are escaped (`\s`, `\\`, `\"`, `\n`) so the
  IR stays line-oriented.
- `selfhost/irrun0.bru` - `ir_run(text)` executes that IR. Labels
  are pre-resolved into parallel flat lists; call frames are three
  parallel flat lists (return ip, frame length, parameter data), so
  compiled calls become frame entries and the bruh-level stack depth
  stays constant - there is no recursion in irrun0 by construction.

Entry-point design: fn bodies are emitted first in source order, so
compile0 emits a `lbl @__entry` before the first top-level statement
and irrun0 starts execution there. Execution never falls into a fn
body by accident. Known limitation, documented in both file headers:
a fn *defined after* top-level code could still be fallen into; the
convention is fns first.

Two parser bugs were found and fixed during round-trip testing and
are recorded here because they shaped the design:

1. A missing-else `if` jumped to a label that was never emitted (the
   `jf` target existed only in the with-else branch). Fixed by always
   emitting both end labels.
2. Without the `@__entry` label, every program containing a fn failed
   with an undefined-variable error, because execution started at the
   first line of the first fn body.

`native/test_compile0.py` (five tests) runs the whole pipeline on the
native VM: load bruh0, then - because `bru_run` resets state per call
- each probe is a self-contained source of toolchain text plus the
  call, inside one `bru_run`. The tests pin the gold IR for
  `print(6 * 7)` (`lbl @__entry / pushi 6 / pushi 7 / mul / print`),
  the fn IR shape (`lbl @fib n` before `lbl @__entry`, `call @fib 1`),
  a compile-error case, and a round-trip of nine fixtures against the
  Python host oracle - including the full `fib(12)` -> `144`. All
  five pass in about 0.3 seconds.

Probe findings recorded for honesty (they drove design decisions):

1. The host distinguishes numbers from strings by type: string
   literals stay strings and arithmetic rejects them, so irrun0
   converts IR operand text with the `num` builtin; comparisons
   produce the strings `true`/`false`, and `jf` jumps only on
   `"false"` - the single falsy value.
2. Deeply nested expressions hit the host Python recursion limit
   (RecursionError) under meta-circular execution, because each bruh
   level consumes multiple host frames. Probes must raise the limit.
3. Nested list indexing (`t[i][j]`) fails in bruh0 (the same
   structural-dispatch family as the line-713 bug); probes use
   let-bound intermediates.

Performance evidence for the native-runtime ambition, measured, not
asserted: the same toolchain that the native VM runs end to end in
0.3 seconds takes minutes on the host meta-circular path. Scaling
probes (deleted with the probe directory) measured host times of
11.4 s for `fib(4)`, 81.1 s for `fib(6)`, and no completion within
~500 s for `fib(8)`; flat loops scale superlinearly too (20
iterations: 57 s, 60 iterations: 497 s). `fib(12)` through the host
path would take on the order of an hour, while the native VM
completes it instantly. This is precisely the overhead class behind
the 2,464-Python-calls measurement at 8b66d49: the reference Python
implementation is kept as the oracle during migration, but it cannot
carry the compiler story - the native runtime can.

irrun0 limitations, stated explicitly: only the string `"false"` is
falsy (bruh0 has no other falsy values to lose); numbers are host
numbers through the `num`/`str` builtins, so exact-integer semantics
beyond the host's float precision are not yet guaranteed; and the
fn-position fall-through above. The native core's tagged values and
i128 integers are the permanent fix for the latter two.

### Native stage two (queue 18, increment 3): the compiler compiles itself

The third increment closes the loop that gives queue 18 its name:
`bru_compile` of `compile0.bru`'s own source produces valid IR, and
that compiled compiler then runs - executed by irrun0, also written in
bruh - and tokenizes a string correctly. A compiler written in bruh
now compiles itself.

Compiler coverage added on top of increment 2:

- `#` comments are skipped by the tokenizer.
- `[` and `]` are operators; list literals compile to `mklst n`
  (push n elements, build the list) and postfix indexing to `index`.
  irrun0 gained the matching `mklst` and `index` dispatch branches.
- `and`/`or` lower to `jf`/`jmp` with per-site unique labels:
  `and` is `A / jf @La / B / jmp @Lx / lbl @La / lbl @Lx`, and `or`
  is `A / jf @La / jmp @Lx / lbl @La / pop / B / lbl @Lx`. The result
  is the operand value itself; there is no truthy coercion, so the
  operands must be `"true"`/`"false"` strings in condition position -
  a documented limitation, with the tagged values of the native core
  as the permanent fix.
- `else if` chains parse (the else branch takes a full statement, so
  chains nest); a string token whose value happens to be an operator
  character (`"-"`, `"]"`, ...) is an operand, not an operator -
  every parser dispatch now checks the token's *type* before comparing
  its *value*. This was the root cause that blocked self-compile:
  comparisons against raw token values misfired on string literals,
  and the type-checked dispatch is what unlocked the compiler's own
  source.
- Empty or comment-only sources compile to empty IR (previously an
  index-out-of-range crash).

The self-compile result is pinned by two tests in
`native/test_compile0.py` (now nine tests): `test_self_compile`
asserts the compiler's IR contains `lbl @c0_tokenize`,
`lbl @bru_compile`, and internal `call @c0_` instructions, and
`test_self_execution` runs the compiler's own compiled IR through
irrun0 and checks it tokenizes `"abc"` - which yields the two-element
flat `[type, value]` pair, so `len` is `2` (checked against the host
interpreter before the expectation was written).

Two stack-semantics findings from the new fixtures shaped irrun0:

1. `jf` now PEEKS: it reads the top of the stack without popping. The
   and/or lowering depends on this (an `and` with a false left
   operand keeps that operand as the result), and the increment-2
   header docs already described peek semantics - the interpreter was
   the outlier. A consequence, stated plainly: `if`/`while`
   conditions leave residue on the stack after the statement
   completes.
2. Residue is contained at call boundaries. With peek-jf, a callee's
   condition residue would otherwise sit between a caller's adjacent
   operands and corrupt expression evaluation (fib first failed
   exactly this way). Each call frame now records `FR_BASE`, the
   stack length at call time, and `ret` truncates the stack back to
   that base before pushing the return value. One localized change in
   the interpreter instead of pops scattered through the compiler.

Test results, measured: nine of nine tests pass, including the
golden-IR pins, the compile-error and empty-source guards, the
round-trip of 19 fixtures against the Python host oracle (now
covering comments, list literals/indexing/concat, and/or
conditions, else-if, and string indexing), and both self-hosting
tests. The full native suite stays green: run_differential 32/32,
test_ir 13, test_agent 19, test_stage2 5, plus the Python suites
(309 + 21). The whole compile0 suite - including the compiler
compiling and executing itself - runs in about 40 seconds on the
native VM through the bruh0 bootstrap.

Updated limitations: and/or do not coerce operands to booleans (see
above); nested list indexing still fails in bruh0, so compiled
single-level indexing is the covered case; peek-jf residue is handled
only at call boundaries, so at top level a condition's residue simply
accumulates (harmless today, but the native core's tagged, typed
condition values remove the class of problem entirely).

### The `compile` subcommand (queue 18 endgame, preview of queue 21)

The toolchain now has a front door. The native executable grew a
`compile` subcommand:

```
bruh compile <program.bru> [--output PATH]
```

It reads one bruh source file, runs it through the full self-hosted
toolchain, and writes the resulting IR - to stdout, or to a file with
`--output`. It never runs the program; it compiles it. That is the
distinction queue 21 will widen, and the honest starting line for it.

How it works, and why this shape:

- The toolchain is embedded in the executable (`include_str!` of
  `selfhost/bruh0.bru` and `selfhost/compile0.bru` at build time), so
  the binary is self-contained: no runtime file discovery beyond the
  one file being compiled. `bruh.exe` alone can compile - the first
  concrete step toward "No Python installation. No pip. No virtual
  environment."
- The user source is escaped into a bruh string literal (backslash,
  quote, newline; CRLF input is normalized by dropping `\r`), appended
  to a driver program `BRUH0 + COMPILE0 + print(bru_compile(...))`, and
  run through the existing VM tier with print capture on. The captured
  output is the IR; nothing leaks to stdout from the toolchain itself.
- Exit codes follow the CLI conventions established by `inspect`,
  `verify`, and `agent`: 0 on success; 1 with a `compile error: ...`
  message on stderr when the compiler rejects the source (the file is
  never written); 2 for usage and file errors.

Honest limitations, stated where they will be found: the compiled
output covers exactly the subset compile0 supports today (arithmetic,
comparisons, strings, lists, maps, let/if/while/for, fns with
recursion, `#` comments) - syntax outside that subset fails with the
compiler's own error text, e.g. `compile error: unexpected statement
token { at 6`. And the IR is textual, interpreted by irrun0; queue 21
is where it becomes machine code. `native/test_cli_compile.py` (seven
tests) pins the golden IR, byte-for-byte agreement with the agent
protocol's `bru_compile` on five fixtures, the `--output` contract,
the compile-error and exit-code behavior, empty-source handling, CRLF
normalization, and the usage-error paths. The full battery stays
green: 32/32 differential, 13 IR, 19 agent, 5 stage-two, 9 compile0,
7 CLI-compile, plus the Python suites (309 + 21).

### Native stdlib (queue 19, slice 1): fifteen pure functions above the frozen core

The native runtime ships a standard library at `stdlib/bruh_std.bru`:
15 pure functions (`std_reverse`, `std_contains`, `std_find`,
`std_slice`, `std_sum`, `std_max`, `std_min`, `std_join`, `std_split`,
`std_trim`, `std_replace`, `std_starts_with`, `std_ends_with`,
`std_has`, `std_keys_sorted`) written in conservative bruh on top of
the 13 frozen builtins - no new builtins, no capabilities, no I/O.
The contract lives in `docs/stdlib-spec.md`; the golden tests
(`native/test_stdlib.py`) pin every documented result and every exact
error message against the native runtime, batched through one agent
process.

Two implementation facts worth recording:

- Delivery is prelude concatenation (stdlib source ahead of program
  source), the same pattern the `compile` subcommand uses for its
  embedded toolchain. Native `use` did not exist when slice 1 landed,
  and the spec forbids leaning on it (clause SL-3). It has since
  landed - see the next subsection - but prelude delivery stays:
  loading the stdlib via `use` is optional later work.
- The language has no type-test primitive (`describe()` takes no
  arguments, `num()` coerces strings), so `std_sum` cannot ask "is
  this a number?" directly. It guards the addition with a
  `try`/`fallback` whose fallback immediately re-raises the pinned
  `std_sum: non-numeric element` - a domain guard, not silent
  swallowing. The spec (clause SL-2b) permits exactly this pattern
  and nothing else; `std_sum` is its sole instance today.

Because the stdlib adds zero builtins, the host/native feature
differential (pinned by `native/test_agent.py`) is unchanged by
construction: both engines still expose the same 13 names.

### Native `use` (queue 19 follow-up): modules arrive on both tiers

The native runtime now implements `use "path"` on both execution
tiers - the AST engine in `src/main.rs` and the bytecode VM in
`src/vm.rs` - matching the host reference (`bruh/interpreter.py`,
`exec_use`). The semantics are the host's, probed empirically rather
than assumed:

- Resolution: relative paths resolve against a base directory that
  starts as the process cwd (`.`) for the top-level program - not the
  program file's own directory - and re-bases to the imported file's
  canonicalized parent for nested imports. Running a file that itself
  uses relative imports directly therefore depends on the cwd on all
  three engines, host included.
- Execution: the imported program is parsed, then executed inline in
  the importing scope. Functions and variables defined by the import
  are visible to the importer; the imported program's value is
  discarded. Signals (break/continue) and errors propagate out of the
  import.
- VM tier: `use` is a real instruction (`Instr::Use`) executed by
  `Vm::exec_use`, which compiles the imported statements with a fresh
  compiler sharing the same function table and then re-enters the
  dispatch loop recursively - so ticks, budget, try-stack and snapshot
  sampling stay one flat deterministic sequence, giving budget-shared
  host parity for free. Snapshots and trace replay are unaffected.
- Parity evidence: `native/fixtures/use_main.bru` is a differential
  fixture (host/AST/VM byte-identical stdout, deterministic snapshots)
  covering relative resolution, functions and variables from the
  import, and nested-import re-basing. Load-failure cases are
  deliberately not fixtures (see divergences); they were verified
  manually on all tiers, and agent-tier eval with `use` was verified
  through the agent protocol.

Two documented divergences from the host, both in error text only:

- Load failures embed the platform I/O detail: the host embeds Python
  `OSError` text (`[Errno 2] No such file or directory: ...`), native
  embeds Rust `io::Error` text. The message shape
  (`line N: use: cannot load '<path>': <detail>`) is identical.
- A top-level `return` inside an imported file: the host propagates
  the signal and the AST tier matches, but the bytecode VM discards
  it along with the imported program's value.

The host has no import-cycle guard; circular imports recurse on both
sides (the host eventually hits Python's recursion limit). The native
tiers match that shape rather than inventing better behavior -
improving cycles is a language decision for a future spec, not a
silent native divergence.

`bruh compile` (queue 18) does not handle `use` in target programs;
the compile0 subset is unchanged. Native executable generation
(queue 21) must decide how imports are resolved or inlined at
compile time.

### What the failure tells the native design

The root cause is untyped structural dispatch: values carry no type
tag the runtime can trust, so behavior is guessed from shape. The
native value representation must tag every value (or use a discriminated
enum in the core), and map identity must survive serialization and the
string boundary. This is a language-level decision, not a bruh0 patch:
bruh0 keeps working as the reference-stage artifact while the native
core gets it right from the start.

## 4. Native runtime and compiler approaches

Evaluated, not yet chosen; the specification in queue 15 decides.

| Approach | Pros | Cons | Fit |
| --- | --- | --- | --- |
| Small Rust core + growing bruh tiers | Memory safety in the trusted core; direct control of budgets, capabilities, scheduling; strong FFI for the eventual bruh-written toolchain; single static binary | Rust toolchain cost; team ramp-up | Recommended starting point |
| C core | Smallest binaries; maximally portable | Manual memory management inside exactly the component that must be trustworthy | Not preferred for the trusted core |
| Zig / Go core | Simpler toolchains | Zig pre-1.0 churn; Go's runtime fights "lightweight embedding" and static-only ambitions | Rejected for now |
| Transpile bruh to C | Reuses a mature backend | Couples language evolution to a foreign idiom; debugging and audit evidence get harder | Deferred |
| Interpret-in-bruh only (no native core) | Zero new languages | The Python dependency never dies; the stage-two failure shows the subset is not self-sufficient | Fails the objective |

Execution model: start with a bytecode VM (simplest path to enforced
budgets, snapshots, and replay), keep an AST-walk mode for debugging
parity with the Python reference, and treat AOT compilation to
machine code (queue 21) as a later backend over the same IR. The
checkpoint/replay work already in the Python implementation
(schema 1/2, `compare_attempts`, audit log) is the specification the
native execution snapshots must match in spirit.

## 5. Trusted execution boundary

One boundary, enforced in the native core, mirroring the reference
monitor principle:

```
BRUH APPLICATIONS      agents, services, CLI, GUI      (untrusted)
BRUH STANDARD LIBRARY collections, json, io, async     (capability-scoped)
BRUH TOOLCHAIN         compiler, repl, inspector       (bruh, later self-hosted)
BRUH BYTECODE / IR     stable, versioned
NATIVE EXECUTION ENGINE vm, memory, scheduling, budgets
TRUSTED NATIVE CORE    capabilities, audit, isolation  (the only TCB)
OPERATING SYSTEM
```

Rules:

1. Only the trusted core grants capabilities. A bruh program cannot
   grant itself memory, files, or network - the same two-sided gate
   `apps/calc.bru` and `apps/thick_client.py` already enforce in the
   Python host, made structural.
2. Every external effect passes the core: audit-logged, budget-checked,
   capability-gated. The Python `auditlog` and `capabilities` modules
   are the behavioral spec.
3. The core is small enough to audit. Everything above it - including
   the standard library, toolchain, and eventually the compiler - can
   be bruh, because it sits behind an enforced boundary, not inside it.
4. Language design does not get constrained by the current Python
   implementation's limitations. Where bruh0 and the host diverge
   (section 3), the native design follows the intended semantics, and
   the divergence is recorded.

## 6. Migration strategy

Incremental, oracle-driven, no big-bang rewrite:

1. **Specify (queue 14, this document's successor).** Value
   representation, execution semantics, bytecode/IR, authority
   boundaries. The stage-two findings in section 3 are inputs.
2. **Build the core (queue 15).** A minimal `bruh.exe` executes basic
   `.bru` programs with no Python. Tagged values from day one; maps
   are maps; empty list is never a map.
3. **Parity by conformance (queue 16).** The existing 24-fixture
   conformance suite plus the 330-test Python suite define correct
   behavior. Every native language decision is a differential test
   against the Python oracle. Divergences are recorded, never hidden -
   the `same`/`divergent` discipline the conformance runner already
   uses.
4. **Move up the stack (queues 17-20).** Agent runtime, then the
   self-hosted compiler, then the native standard library, then real
   applications - each tier in bruh as soon as the tier below passes
   its conformance gate.
5. **Compile (queue 21) and retire Python (queue 22).** Production
   install, execution, and development require no Python. The Python
   implementation remains in-repo as the permanent test oracle; it
   retires from the production dependency chain, not from the
   repository.

Throughout: the working Python implementation keeps passing its
suites. Nothing in the migration may regress it, and
`examples/reconcile` artifacts stay untouched by definition.

## 7. Measurable conformance requirements

Queue 15 exits only when all of these hold:

- [ ] `bruh.exe program.bru` runs without Python installed (verified
      in a clean environment), on the lexer/parser/semantics fixture
      subset specified in queue 14's spec.
- [ ] Differential conformance: every fixture in
      `tests/conformance/` produces the same classified result
      (`same`/`divergent`, same taxonomy) under the native runtime as
      under the Python reference.
- [ ] Stage-two bootstrap: native runtime interprets a bruh-written
      interpreter of itself for the reference program set, with
      `print(6 * 7)` and the section-3 failure cases
      (`[["a", 1]]` indexing, map `str()`, failure status propagation)
      all matching the oracle.
- [ ] Failure status is never swallowed: a failed inner program
      returns non-`done` to its caller at every nesting level.
- [ ] Budgets are VM-enforced: a runaway loop or deep recursion hits
      the documented limit and produces a machine-readable failure
      record, not a host-stack crash.
- [ ] The Python suite (currently 330 tests) passes unchanged at every
      migration checkpoint - the oracle never moves to match the
      implementation.

## 8. Queue table (14-22)

| Queue | Objective | Definition of success |
| --- | --- | --- |
| 14 | Native architecture specification | Value representation, execution semantics, bytecode/IR, and authority boundaries specified; section-3 failures assigned to spec clauses |
| 15 | Native bootstrap runtime | `bruh.exe` executes basic `.bru` programs without Python |
| 16 | Language parity | Native runtime passes the conformance suite against the Python reference |
| 17 | Native agent runtime | Capabilities, goals, verification, audit, budgets, JSON protocol work independently |
| 18 | Self-hosted compiler | A compiler written in bruh compiles itself |
| 19 | Native standard library | Files, networking, serialization, processes, concurrency via controlled capabilities |
| 20 | Native application development | Calculator, CLI, and agent applications run without Python |
| 21 | Native executable generation | `bruh compile app.bru --target <triple>` produces a standalone executable |
| 22 | Python retirement | Production install, execution, and development require no Python; the reference suite remains as the oracle |