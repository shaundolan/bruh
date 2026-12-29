# Queue 19 spec | Native standard library, slice 1

Status: implemented for slice 1. This document is the contract; the
implementation (`stdlib/bruh_std.bru`) follows it, and every semantic
claim below was probed against the native runtime before it was
written (section 2). Slice 1 is the pure,
capability-free tier. Effects come later, behind AU-1.

## 1. The layering contract

Three tiers, with authority strictly confined to the bottom one.

**Tier 0 - core builtins (13):** `audit`, `describe`, `error`,
`filter`, `keys`, `len`, `map`, `num`, `print`, `range`, `reduce`,
`sort`, `str`. Frozen. The `describe` and `features` protocol commands
pin this exact set on both engines: the native `describe` reports
exactly these 13, sorted, and the `features` command list matches the
host except `inspect`. Adding, removing, or changing a builtin on one
engine alone is a parity break; any tier-0 change must land symmetric
across the Python reference and the native runtime in the same commit.
The stdlib never modifies tier 0.

**Tier 1 - the standard library (this spec):** pure library functions
written in bruh, built only on tier 0. No capabilities, no effects
(no printing), deterministic (EX-6). Failures are classified errors
propagated to the caller (EX-2), never silent fallbacks.

**Tier 2 - capability-gated effects (future slice):** files, memory,
network, time. Every one passes the AU-1 call-boundary gate and the
AU-2 audit trail; the registry is embedder-owned; programs cannot
self-grant. Out of scope for slice 1, but recorded here so the stdlib
shape never has to be redesigned around effects later.

## 2. Measured facts (probed against the native executable)

Recorded as evidence, because they shaped the design:

1. **No `use` in native yet.** Eval of a `use` statement returns
   `the 'use' statement is not in the queue-15 bootstrap subset yet`.
   Module delivery is therefore unavailable for slice 1.
2. **Feature parity is real.** Native `describe` reports exactly the
   13 tier-0 builtins; `features` matches the host except `inspect`.
3. **Equality (EX-5) is structural and deep** for lists, strings, and
   maps; number equality crosses representations (`1 == 1.0` is
   `true`).
4. **for-in iterates lists only** - a string raises
   `for-in expects a list, got ab`. String functions must loop by
   index and `len`.
5. **Negative indices address from the end**; out-of-range indexing is
   a classified error (`index N out of range (length M)`).
6. `str()` renders recursively; `+` concatenates strings and lists;
   `num()` parses numeric strings and fails classified
   (`num(): cannot parse 'abc'`).

## 3. Naming and collision rules (clause SL-1)

- **SL-1a**: every stdlib name is prefixed `std_`. The prefix
  discipline that `c0_`/`ir_` enforce inside the self-hosted toolchain
  applies to the library tier as well: stdlib names are conspicuous,
  never incidental.
- **SL-1b**: the stdlib shadows no tier-0 builtin and declares no bare
  names.
- **SL-1c**: bruh has one flat namespace, so the prelude loads before
  user source and a user definition that collides with a stdlib name
  shadows it for the rest of the program. The `std_` prefix makes such
  a collision obvious rather than silent-by-accident.

## 4. Purity contract (clause SL-2)

- **SL-2a**: stdlib functions return values. They never print and take
  no other effect.
- **SL-2b**: failures are classified errors that propagate to the
  caller. The stdlib silences nothing: a `try`/`fallback` is allowed
  only as a domain guard whose fallback immediately raises a
  classified error of its own. `std_sum` is the sole instance - it
  uses arithmetic type errors as its type test (no type-test
  primitive exists) and re-raises `std_sum: non-numeric element`
  from the fallback.
- **SL-2c**: documented domain violations raise the exact error
  messages given in section 5. No coercion beyond what is stated.
- **SL-2d**: no function mutates its input; every result is a fresh
  value or a scalar.

## 5. Slice-1 function set

### 5.1 Lists

| Function | Result |
| --- | --- |
| `std_reverse(xs)` | new list, reversed; input unchanged |
| `std_contains(xs, x)` | bool; structural equality (EX-5) |
| `std_find(xs, x)` | index of the first match, or -1 when absent (sentinel, not an error) |
| `std_slice(xs, start, stop)` | new list, half-open `[start, stop)`; negative values count from the end (`len + idx`); after adjustment requires `0 <= start <= stop <= len(xs)`, else `std_slice: bad range` |
| `std_sum(xs)` | number; empty list is `0`; a non-number element raises `std_sum: non-numeric element` |
| `std_max(xs)` / `std_min(xs)` | number; empty list raises `std_max: empty list` / `std_min: empty list` |
| `std_join(xs, sep)` | string; every element rendered with `str()`; `sep` must be a string; empty list yields `""` |

### 5.2 Strings

| Function | Result |
| --- | --- |
| `std_split(s, sep)` | list of strings; `sep` must be exactly one character, else `std_split: sep must be one character`; the result has one more part than occurrences (`""` splits to `[""]`) |
| `std_trim(s)` | `s` without leading or trailing space, tab, newline, or carriage return |
| `std_replace(s, old, new)` | all non-overlapping occurrences replaced, left to right; empty `old` raises `std_replace: empty pattern` |
| `std_starts_with(s, prefix)` / `std_ends_with(s, suffix)` | bool; an empty prefix or suffix is `true` |

### 5.3 Maps

| Function | Result |
| --- | --- |
| `std_has(m, k)` | bool; string keys only, per tier-0 map semantics |
| `std_keys_sorted(m)` | the map's string keys as a sorted list - an explicitly deterministic order (EX-6), independent of insertion order |

### 5.4 Semantics notes

- String traversal uses the measured single-character-string indexing
  semantics; for-in is list-only, so string functions loop by index.
- Every error message above is part of the contract: tests pin the
  exact text, and any change to a message is a spec change.
- `std_sum` guards its addition with a domain-guard `try`/`fallback`
  (SL-2b): non-numeric elements raise the engine's arithmetic type
  error inside the `try`, and the fallback immediately re-raises the
  pinned `std_sum: non-numeric element`. Numbers of any kind pass
  through untouched; nothing is silently swallowed.

## 6. Delivery (clause SL-3)

- Slice 1 delivers the stdlib as one bruh source file,
  `stdlib/bruh_std.bru`, loaded by concatenation ahead of program
  source (the prelude). The same pattern the `compile` subcommand
  uses for its embedded toolchain, and forced by the missing native
  `use` at the time (section 2; native `use` has since landed, see
  the update note below).
- Prelude concatenation shifts line numbers. Tools that concatenate
  must document the offset; tests construct their own combined source
  (the self-contained-source pattern from `native/test_compile0.py`).
- Update: native `use` support has landed (AST and VM tiers) and is
  pinned by the differential fixture `native/fixtures/use_main.bru`.
  The host's actual module semantics are the parity target: relative
  resolution against the process cwd for the top-level program,
  base-directory re-basing for nested imports, inline same-scope
  execution, imported values discarded. (There is no cycle guard in
  the host; circular imports recurse identically on both sides.) The
  stdlib still ships as a prelude for now; loading it via `use` is
  optional later work, not a delivery requirement.
- A compile0-subset-compatible stdlib is separate work (queue 21):
  the compile0 subset is narrower than the runtime, and slice 1
  targets the runtime tier only.

## 7. Test contract

- Every function is pinned by golden tests through the native agent
  protocol with self-contained sources (stdlib text plus probe):
  happy paths, every documented error message, and an input-immutability
  check after each call.
- Assertions target results and error classification, not raw line
  numbers (prelude offset).
- The `features`/`describe` parity tests stay untouched and green:
  slice 1 adds no builtins, so the 13-name pin is unchanged by
  construction.

## 8. Exit criteria

Slice 1 is done when: `stdlib/bruh_std.bru` exists; every function in
section 5 has green golden tests on the native runtime; the full
battery stays green (32 differential + 13 IR + 19 agent + 5 stage-two
+ 9 compile0 + 7 CLI-compile + 330 Python); and this spec is committed.

Slice 2 (future, not promised here): capability-gated effects behind
AU-1, native `use` support, and the compile0-subset stdlib decision.