# Bruh native runtime review through IR-2 and IR-3

**Recommendation — merge the correctness fixes and keep the native runtime moving.** The VM now completes the small bootstrap example, preserves work across nested control flow, and rejects the two misleading replay results below. Keep the architecture exit checks open for shared data, exact integers, bounded execution and restart. Treat a successful replay as evidence about a particular run. Authorization and acceptance of the result belong to the host.

This review combines the earlier IR-2 findings with a fresh check of IR-3 and the first two queue 17 increments. It covers committed main at `116ca67` and the changes in this PR. The earlier IR-2 baseline was `8b76efd`. All builds used isolated exports on Windows with Rust 1.101.0 and Python 3.12.10. The unfinished queue 17 increment 3 was reviewed separately. Its changes and local probes are excluded from this PR.

## What changed and why it matters

| Priority | Behavior at `116ca67` | Result in this PR |
| --- | --- | --- |
| High | `verify` accepted 13 against a trace of 42. A sparse trace of success also matched a division error. | All recorded sample fields and the end record must match. A failed run exits nonzero even when its trace matches. |
| High | An early return or a caught error could silently cut an outer loop from three iterations to one. A call could erase a caller's local. | Call and handler unwinding restore the correct loop depth and lexical frames. |
| High | Both native engines could replace an entire matrix with a single edited row. Repeated map keys returned stale values. | A nested write preserves siblings. Each key keeps its first position and last value. |
| Medium | A two-dispatch program needed a budget of three. The AST path silently accepted an unenforced limit. | N dispatches fit in N units. The CLI rejects a budget without `--vm`. |
| Medium | A VM could emit a trace its own reader rejected. Write errors were ignored. | UTF-8, large finite floats and the full unsigned budget range round-trip in the tested cases. Output failures fail the run. |
| Medium | A clean checkout failed replay tests. The differential harness could overlook changed output. | Isolated legacy-shaped test data and separate checks for process status, stdout and stderr. |

## IR-2 · Execution and values

### Caller state and skipped work

The VM saved the call mark after installing the callee's captured environment. On return, it restored the saved caller and truncated it to the callee's depth. A function invoked two scopes down made a live variable named `keep` disappear. The same defect caused `bruh0` to report an undefined `c` at line 56 during a simple multiplication.

~~~bruh
fn head(xs) { for v in xs { return v } }
for n in [1,2,3] { print(head([9])) }
~~~

The original VM printed one 9 and exited successfully. The Python and Rust AST engines printed three. Returning from a loop left the callee's loop context above the caller's. Entering a fallback after abandoning an inner loop left the same stale state. In both cases the caller advanced the wrong loop.

In `native/bruh/src/vm.rs`, `run_function` now records the caller's mark before switching environments. `unwind` truncates abandoned loop contexts on return and error. Ordinary `break` and `continue` keep their own loop handling. The tests check all four paths and run the actual bootstrap interpreter.

### Data integrity across both native engines

For `grid = [[1,2],[3,4]]`, writing `grid[0][1] = 9` formerly produced `[1,9]`. The shared `write_path` helper in `native/bruh/src/main.rs` now edits the target inside the retained root. The result is `[[1,9],[3,4]]`. Tests cover mixed list/map paths, negative indices and failure before commit. The shared `map_literal` helper evaluates all entries in order and resolves `{"a":1,"b":2,"a":3}` to keys `[a,b]` with `a = 3`.

**Three focused cases remain open.** They affect the shared value model, so AST/VM agreement alone cannot catch them.

| Program | Python oracle | Both native tiers |
| --- | --- | --- |
| `let a = [1] let b = a b[0] = 8 print(a)` | `[8]` | `[1]` |
| `fn replace(a) { a[0] = 7 } let a = [0] replace(a) print(a)` | `[7]` | `[0]` |
| `print(9007199254740993) print(9007199254740992 + 1)` | Exact final digit 3 twice | Rounded final digit 2 twice |

VR-4 needs shared list and map identity across assignment, function calls and closures. Decide how to represent cycles and aliases in evidence before committing that change. Numeric tokens and arithmetic still pass through `f64` in the lexer and `arith`. Preserve integral tokens and operations through comparison, conversion and serialization. Test both sides of 2^53 and the signed 64-bit limits. Report a classified unsupported value wherever exact execution cannot be provided.

### Budgets and the bootstrap gate

`let x = 1` executes two instructions. Budgets zero and one now fail and budgets two and three succeed. The counter advances only after admission. The per-dispatch check is a reasonable implementation of the reserved tick instruction. A tagged index operation also keeps lists distinct from maps. Record those choices against the IR-2 inventory before freezing bytecode.

A dispatch count bounds neither the size of a single builtin allocation nor recursion on the Rust stack. Add an independent depth guard, host-set allocation and output limits, and structured `budget` and `recursion` results. A host limit must survive a program's fallback. Keep the Python interpreter as the independent migration oracle while the native runtime continues to run without Python in its execution path.

To exercise stage two, append `print(bru_run("print(6 * 7)"))` to a temporary copy of `selfhost/bruh0.bru`. Both native engines now print `42` followed by `done`. Substituting these inner programs still exposes three gaps on both engines.

| Inner source | Observed result through bruh0 |
| --- | --- |
| `let pairs = [["a",1]] print(pairs[0][1])` | Treats the list as a map and rejects index 0 |
| `print(str({"a":1}))` | Prints `[[a, 1]]` |
| `print(1 / 0)` | Returns `error` and the outer process still exits 0 |

The direct native representation fixture bypasses the inner interpreter. Test through every layer and require the host to propagate the inner status. Keep [architecture §7](native-architecture.md#7-measurable-conformance-requirements) open until these cases, classified failures, and a clean-machine run without Python are demonstrated.

## IR-3 · What a trace can establish

### Reproduced false successes

At `116ca67`, the verifier matched the dispatch grid, program counter and instruction name. It skipped recorded data and had no terminal observation. These cases distinguish the old behavior from the new contract.

| Record | Replay | Old result | Current result |
| --- | --- | --- | --- |
| `print(6 * 7)`, every dispatch | `print(6 + 7)` | Printed 13 and reported five verified records | Mismatch, exit 1 |
| `print(6 / 1)`, every third dispatch | `print(6 / 0)` | Verified one sample and noted the error, exit 0 | Mismatch, exit 1 |
| `let x = 1` | `let y = 1` | Identical pre-dispatch records even at cadence 1 | Final frames differ, exit 1 |
| Matching runtime error or budget stop | Same failing run | Could be reported as verified | Reports a matching failure, exit 1 |

The new writer appends a v2 end record with cadence, budget, dispatch total, ordered printed strings, terminal error and final visible state. This covers even a program shorter than one sample interval. Replay compares canonical writer lines at the original cadence. It suppresses program prints, stops at the recorded dispatch bound and uses no temporary replay file. A missing, additional or changed sample fails comparison. The CLI also rejects a cadence without an output path.

**Compatibility decision.** Existing sample-only traces can still be inspected. Regenerate them to verify. Reformatting JSON or changing key order also prevents a canonical match. Retain the original file and protect its contents. The end record can contain sensitive output even when sampling is sparse. See the [CLI contract](native-spec.md#33-snapshots-clause-ir-3).

### Limits to carry into the next increment

- A program can lie about its intent or print a convincing claim. The host should compare independently observed effects and results with a separate acceptance policy. A trace match does not authenticate the author, identify the exact source, or show that the goal was appropriate. Distinct programs can have identical recorded observations.
- `inspect` reads evidence without execution. `verify` runs the supplied source and reads its budget from the evidence. Use it only on trusted inputs under independent host limits. Before enabling effectful replay, supply recorded responses, deny live writes by default and test that a second run cannot duplicate a write. Declarations and audit text must never grant authority.
- The writer records function names and visible values. A function and a map shaped like `{"fn":"inc"}` can collide. Nonfinite numbers and identically spelled strings can also collide. Define explicit tags and a round-trip suite before relying on VR-3 for restoration.
- Call names omit return addresses and saved callers. A loop's name and index omit its remaining iterable. A trap target omits its unwind mark. Callback progress and the active instruction pointer can live in Rust locals. A restart needs code identity, environment identity, continuations, pending effects and host reauthorization. A lower-cost first step is to permit suspension only at documented safe points.
- Recording accumulates printed strings and verification reads the full file. Add byte and nesting limits and streaming comparison for long runs. Treat write and flush errors as evidence failures. The PR includes a Rust regression for both.

## Queue 17 handoff

The pending 168-line AST change applies cleanly over this PR in a disposable checkout. That confirms patch compatibility only. It is intentionally incomplete. Keep its three existing probes and the planned AST/VM work together.

1. In the pending `Stmt::Agent` arm, return `self.run_program(body)` after registration. The current draft discards its `Ctrl` result. The Python oracle prints 7 for `fn f() { agent a { return 7 } return 3 } print(f())` and prints only 9 for `for i in [1,2] { agent a { break } print(i) } print(9)`. Pin both and add a continue case.
2. Wire `BuiltinState` through the AST and VM builtin calls. Keep the trace-aware `print` path and shared arity check. Add tests for goal replacement, registration order, duplicate agents and an unreachable declaration. Add agent, goal, intent and audit state to the evidence contract if those facts are part of a replay decision.
3. Prove denial is logged before an error and that catching the denial leaves grants empty. An empty native registry tests refusal. A useful two-sided authorization test also needs a host-supplied grant, a matching declaration and an effect counter. Cover each missing side and reuse of a trace after revocation.
4. Promoting the three existing probes should take the differential baseline from 29 to 32. Keep independent acceptance checks for the agent's output. An experiment runner can rank passing candidates only after those checks and the host's authority checks succeed.

## Verification record

| Check | Baseline | PR result |
| --- | --- | --- |
| Locked offline release build | Passed | Passed, no new dependencies |
| Rust unit tests | None | 1 passed, covering write and flush failures |
| Native differential fixtures | 24 passed with normalized text | 29 passed with separate status and streams, including five more conformance fixtures |
| Focused IR-2 review cases | 10 of 21 passed | 18 of 21 passed. The three remaining cases are listed above. |
| Native CLI regression suite | Absent | 13 tests passed |
| Python discovery on clean export | 329 of 330 | 330 passed, two unclosed-stream warnings remain |
| Python vs bruh0 conformance | 18 matches and six documented differences | All 24 classifications preserved |
| Self-hosted demo | Separate from the native harness | Passed |

The 21 targeted cases measure progress on specific gaps. They cover containers, closures, callbacks, try/call, caller depth, return, caught loops, continue, break, bootstrap, nested mutation, two alias paths, duplicate keys, integer precision, pre-error output, blank lines and four budget checks. The checked-in CLI tests group related cases. The three open cases are reproduced in the table above. The syntax-error fixture still needs a classified comparison across parser implementations.

The clean-export Python failure depended on an ignored demo checkpoint. The test now creates an isolated checkpoint and removes the two fields absent from legacy attempts. It checks the original compatibility behavior without relying on a user's receipt database. The native harness preserves blank lines and pre-error output, normalizes platform line endings, checks both snapshot runs against ordinary execution and compares trace files byte for byte.

A separate sweep ran all 29 fixtures at each cadence below. Every run matched ordinary execution in exit status, stdout and stderr. Inspection succeeded for each file and for sample zero wherever present. All 87 replays agreed with their traces. Sixty successful executions returned zero and 27 matching failures returned one.

| Sample every | Dispatch samples | End-only runs | Matching replays | Total trace bytes |
| --- | ---: | ---: | ---: | ---: |
| 1 | 2,668 | 0 | 29 | 606,428 |
| 3 | 880 | 4 | 29 | 204,744 |
| 10 | 254 | 11 | 29 | 64,041 |

### First compiler experiment

**Can a person and an agent explain the first changed value without reading an entire trace?** Sampling every tenth instruction cut file size by 89.4% on this corpus. Eleven runs then had no intermediate samples. Those traces can show how execution ended while giving little help locating an earlier mistake. Retain the current default. These are byte counts on small fixtures. Timing, token use and model cost remain unmeasured.

Take the multiplication example through a complete repair in the compiler, then carry the result into the native backend if it helps.

1. Assign each source operation a stable identity within a specific build. Keep a side table mapping bytecode offsets to file, span, function and operation. Preserve the mapping through inlining and optimization to emitted machine-code ranges. Keep source text outside ordinary traces.
2. Compare dense traces, sampled traces and an experimental stream of value changes plus control-flow and effect boundaries. For the last option, retain periodic snapshots and index events so an agent can ask for a narrow window around the first difference. Keep the independent verifier as the reference.
3. Show a person the changed expression, location, expected 42 and observed 13. Return the same facts to an agent as a structured record with an operation ID, first differing field, outcome and remaining budget. Redact values under host policy. If the data only localizes the difference to an interval, report the interval.
4. Let the agent propose the smallest repair. Rerun only affected pure checks during iteration, then run the full acceptance suite. Invalidate cached results on changed inputs, dependencies, compiler settings or host policy. Never replay a live effect to save time.
5. Compare the same tasks and revisions across designs. Record median and tail latency for cold and warm builds, runtime, peak memory, evidence bytes, model tokens, retries, human interventions and cost per independently accepted repair. Include denied effects and changed source with identical output. Reject any design that changes authorized effects, overlooks a failing result or conceals lost evidence.

This is the proposed next experiment. The PR supplies the baseline and a repeatable measurement command. No machine-code backend or source mapping is assumed to exist.

### Run the committed checks

From the repository root in PowerShell with the Rust toolchain installed, run the following. Omit `--offline` if the toolchain needs initial setup.

~~~powershell
$env:PYTHONPATH = (Get-Location).Path
cargo build --release --locked --offline --manifest-path native/bruh/Cargo.toml
cargo test --release --locked --offline --manifest-path native/bruh/Cargo.toml
python -B native/run_differential.py
python -B native/run_differential.py --trace-report
python -B native/test_ir.py
python -B -W default -m unittest discover -s tests -p 'test_*.py'
python -B tests/conformance/run_conformance.py
python -B selfhost/run.py selfhost/demo.bru
~~~

**Next acceptance test.** Pause inside a callback reached through a loop and a try block after one observable effect. Resume in a fresh process with a host-approved policy. Compare final output, classified status, remaining budget and effect count against an uninterrupted run. Require exactly one effect. Until that passes, describe the feature as trace inspection and replay.
