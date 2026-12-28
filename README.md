# bruh

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**bruh** is a small, real, working programming language designed for the agentic era.
It is not a Java/Python/Rust replacement for systems work — it is a language whose
*core syntax* is built around what AI agents need: declared intent, gated
capabilities, auditable goals, graceful fallback, an append-only audit trail,
and a JSON protocol for machine orchestration.

Everything here actually runs: lexer, recursive-descent parser, tree-walking
interpreter, capability registry, REPL, agent protocol server, a self-hosted

interpreter written in bruh, and a 330-test suite. No placeholders.

```
bruh> let x = 6
bruh> fn greet(name) { return "hi, " + name }
bruh> greet("agent")
hi, agent
```

## Contents

- [Why it exists](#why-it-exists)
- [Quick start](#quick-start)
- [Language tour](#language-tour)
- [The agentic layer](#the-agentic-layer)
- [Error handling](#error-handling)
- [Agent protocol](#agent-protocol)
- [Two calculators, one engine (templates)](#two-calculators-one-engine-templates)
- [Self-hosting: a bruh interpreter written in bruh](#self-hosting-a-bruh-interpreter-written-in-bruh)
- [Running it](#running-it)
- [Project layout](#project-layout)
- [Development](#development)
- [Honest scope](#honest-scope)
- [License](#license)

## Why it exists

When humans wrote programs, the question was *"will it run?"* When agents write
programs, the question is *"can I understand, trust, and verify what this does?"*
bruh answers that in the language itself:

| Feature | What it gives you | Why it beats a mature ecosystem |
|---|---|---|
| `intent "..."` | Machine-readable statements of what a program is *for* | An agent can read a program's purpose without an LLM guessing from comments |
| `capability name` | **Two-sided safety gate**: the name must exist in the runtime registry *and* be declared before use. Programs cannot grant themselves capabilities. | Python can call `os.system` from anywhere; Java needs a policy file outside the program. bruh makes the capability boundary a *language* concept, checkable by running the file. |
| `goal "name" { ... }` | Named, auditable units of work that can be run individually | Every meaningful action in a program is addressable: `run file.bru --goal safe_division` |
| `try { } fallback { }` with `err` | Graceful degradation is syntax, not a pattern | An agent-facing program is expected to degrade, not crash; the error text is bound to `err` in the fallback |
| `describe()` | Built-in returning a JSON self-description (agents, intents, goals, capabilities, functions) | An orchestrating LLM can inventory any bruh program without executing its logic |
| `audit()` | Append-only trail of every denial, grant, capability call, and goal run — including *failed* attempts to escalate | No ecosystem gives you this for free; in bruh it's a built-in and the interpreter can't turn it off |
| `python -m bruh.repl agent` | JSON-lines protocol: an LLM sends commands, bruh answers in pure JSON, with program output captured (never leaked to the wire) | The language ships its own orchestration API — no HTTP framework required |

## Quick start

Requires **Python 3.8+**. Zero dependencies — no `pip install`, nothing.

```bat
git clone https://github.com/shaundolan/bruh.git
cd bruh
set PYTHONPATH=%CD%

REM run the example agent program
python -m bruh.repl run examples\assistant.bru --goal compute

REM or just talk to it
python -m bruh.repl
```

```
bruh> intent "chat about numbers"
bruh> capability sum
bruh> print(sum([1, 2, 3]))
6
bruh> describe()
{"agent": "anonymous", "intents": [...], "goals": [], ...}
```

## Language tour

### Values and variables

```
let x = 42              # int (also float: 3.14)
let s = "text"          # string, with \n \t \" \\ escapes
let ok = true           # bool   (also: false, null)
let xs = [1, 2, 3]      # list; xs[0] == 1, xs[-1] == 3 (negative indexing)
let m = {"name": "bruh"}  # map; m["name"], keys(m)

x = x + 1               # assignment to existing variable
let y = 10 / 4          # 2.5
let r = 7 % 3           # 1
```

`#` starts a comment. Statements end at newline or `;`.

### Control flow

```
if x > 10 { ... } else if x > 5 { ... } else { ... }
while i < 5 { ... }
for item in [1, 2, 3] { ... }
break / continue / return
```

### Functions and closures

```
fn add(a, b) { return a + b }

fn counter(start) {
    fn bump() { return start + 1 }   # nested functions, closures work
    return bump()
}
```

Type errors are hard errors with line numbers: `1 + "a"` refuses to guess —
it tells you to use `str()`. `"a" + "b"` concatenates; `[1] + [2]` appends.

### Builtins

`print(v)` · `len(v)` · `str(v)` · `num(v)` · `error(msg)` · `describe()` · `keys(map)` · `audit()` ·
`sort(list)` · `range(stop)` / `range(start, stop)` / `range(start, stop, step)`

Higher-order functions: `map(fn, list)`, `filter(fn, list)`, `reduce(fn, list)`
and `reduce(fn, list, initial)`. Functions are first-class values.
`and` / `or` short-circuit.

### Modules

```
use "helpers.bru"     # loads and runs a file relative to the current file
```

Module definitions land in the importing program's global scope, and modules
can themselves `use` other files.

## The agentic layer

```
agent Assistant {
    intent "help with calculations"
    intent "remember and recall facts"
}

capability remember          # gate: must exist in the runtime registry
capability recall

goal "compute" {
    let total = sum([10, 20, 30])
    print("total: " + str(total))
}

goal "safe_division" {
    try {
        let result = 100 / 0
    } fallback {
        print("recovered: " + err)   # err = "line 3: division by zero"
    }
}
```

The gate is two-sided: `capability remember` fails at runtime unless `remember`
exists in the registry passed to the interpreter (`bruh.capabilities.default_registry()`,
which ships offline-safe `remember`, `recall`, `now`, `today`, `reverse`, `sum`).
A program can only *request* capabilities it has been given.

## Error handling

Three levels, from loudest to softest:

1. **Hard errors** (`BruhError` / `ParseError`) carry a line number and stop
   execution: `undefined variable: nope`, `line 3: division by zero`.
2. **`error("message")`** raises a clean error from your own code — the
   message is stringified, so it works with any value.
3. **`try { ... } fallback { ... }`** catches any error; the message is bound
   to `err` and execution continues. This is the agent-facing pattern: a
   program that degrades gracefully is more useful to an orchestrator than one
   that crashes.

## Agent protocol

`python -m bruh.repl agent` starts a JSON-lines server on stdin/stdout: one JSON
request per input line, one JSON response per output line. Program `print` output
is captured and returned in the response — it never pollutes the wire.

```json
{"cmd": "eval", "source": "let x = 6"}                   -> {"ok": true, "result": "null", "output": []}
{"cmd": "eval", "source": "x * 7"}                        -> {"ok": true, "result": "42", ...}
{"cmd": "run", "source": "fn shout(s){return s+\"!\"} print(shout(\"hi\"))"}
                                                          -> {"ok": true, "output": ["hi!"]}
{"cmd": "goal", "name": "compute_2_plus_2"}               -> {"ok": true, "result": "...", "output": ["2 + 2 = 4"]}
{"cmd": "audit"}                                          -> {"ok": true, "result": [ ...audit events... ]}
{"cmd": "describe"}                                       -> {"ok": true, "result": { ...self-description... }}
{"cmd": "new"}                                            -> {"ok": true, "result": "fresh interpreter"}
{"cmd": "inspect", "source": "..."}                      -> {"ok": true, "result": { ...source-only inventory... }}
```

`eval` and `run` require a string `source` field; `goal` requires a string
`name` field. A request missing these gets an error reply and executes
nothing - the agent never has to guess whether partial input ran.

`new` means fresh in every sense: the replacement interpreter has its own remember/recall memory, no globals, no capability grants and an empty audit trail, so a session can never inherit the previous task state.

`inspect` is the exception to everything above: it reports a source-only inventory - agents, intents, functions, goals, declared capabilities, imported paths (listed, never opened), call targets and unresolved references - and it executes nothing, grants nothing and touches no state.

Errors come back as `{"ok": false, "error": "..."}`. Every capability grant,
call, denial, and goal run appends to the audit trail, so an orchestrating
agent can always answer *what did this program do to my machine?*

## Two calculators, one engine (templates)

`apps/` shows what the agentic core buys you in practice. The calculator
**engine** — `apps/calc.bru` — is pure bruh: a state machine, arithmetic,
`try/fallback` recovery from division by zero, and gated memory. It contains
zero UI code, and two completely different clients drive the *same file*:

- **Thick client** (`apps/thick_client.py`) — a tkinter app that loads the
  engine in-process and calls `press()`/`set_op()`/`equals()` directly.
- **Website** (`apps/web/`) — a zero-dependency Python server that spawns one
  `python -m bruh.repl agent` subprocess per browser session. The browser
  computes nothing; every button is a JSON line across the wire to the engine.
  Sessions whose id starts with `steer` are routed instead to
  `apps/web/steering_worker.py`, which imports the same flagship reconcile
  example driver the CLI runs — the browser and the command line are the
  same experiment.

The website is the impactful demo: it renders the engine's own `describe()`
(intents, goals, capabilities as tags), shows the **live audit trail**, and has
an *escalate* button that attempts `capability filesystem` — bruh denies it
(not in the host registry) and the denial appears in the audit trail. A
calculator that can testify about itself, on demand.

The same page carries a second card, **flagship experiment: reconcile**, a
human steering view over the flagship example: run a trial, see why 3200 was
rejected (the explanation is derived from the run), resume from the checkpoint,
replay every recorded attempt, and explicitly commit the verified 2000 write
with its receipt. Trial, resume, replay and commit are separate decisions; a
reset discards stale responses and no write is ever auto-resent.

Run them:

```bat
python apps\thick_client.py
python apps\web\server.py
```

Then open http://127.0.0.1:8777 in a browser. (PowerShell comments use `#`,
not `REM` — pasting a `REM` into the command line will be passed to the
script as an argument.)

## Self-hosting: a bruh interpreter written in bruh

`selfhost/bruh0.bru` is a bruh interpreter — lexer, recursive-descent
parser, and tree-walking evaluator — written entirely in bruh, covering a
subset of the language. It is not yet independent of Python: instrumentation
after the bootstrap load measured 2,464 Python calls to print `6 * 7`, because
bruh0 itself executes on the Python engine. Python's current role is
execution engine, not just bootstrap loader; complete independence from Python
is the explicit objective of queue 14 (`docs/native-architecture.md`). For the
supported subset, tokenizing and evaluation happen in bruh code:

```bat
python selfhost\run.py selfhost\demo.bru
```

`demo.bru` exercises recursion (`fib(10) = 55`), string concatenation,
if/else, while loops, and lists with index assignment — and it runs end to
end under bruh0.

Supported subset (v0): `let`/assignment, `fn` with recursion (each call gets
a private frame via variable-table snapshot/restore), `if/else`, `while`,
`for NAME in list` with `break`/`continue` (contextual keywords in statement
position; the loop variable leaks after the loop, matching the host),
`return`, lists, indexing, arithmetic incl. `%`, comparisons, `and`/`or`
(short-circuit), strings with escapes, `#` comments, and the builtins
`print/len/str/num/error`. Map literals `{ "a": 1 }` parse in
expression position with string keys only and are lists of pairs on
bruh0, so reads and error rules match the host while `str(map)` does
not (docs/language-proposal.md section 4). Truthiness matches the host rule:
`null`, `0`,
`""` and `[]` are falsy (docs/language-proposal.md section 5). `try { }
fallback { }` is contextual (a bare `try` stays an identifier); `err` is
bound as a string in the fallback scope only and disappears when it exits,
and `break`/`continue`/`return` pass through a try to the enclosing loop
or function (docs/language-proposal.md section 3). Errors are
raised cleanly and surfaced by `bru_run` as `Error: ...` output lines.

Honest v0 limits: no closures in the target
language, and `break`/`continue` cannot cross a function-call boundary
(they are return values on bruh0, so a signal escaping a function body is
an error); functions must be defined before first
call; the goal/intent/capability layer stays in the host implementation.
The path forward is incremental: extend bruh0's subset, then migrate the
agent layer in — the interpreter never needs to run under anything but
itself once the subset covers the language.

## Running it

From the repo root (any shell; `set PYTHONPATH=...` in cmd, `$env:PYTHONPATH=...` in PowerShell):

```bat
REM run a file (top-level statements, then a goal if asked)
python -m bruh.repl run examples\assistant.bru --goal compute

REM interactive REPL (multi-line input; .help .goals .quit)
python -m bruh.repl

REM source-only inventory of a file: what it declares, before anything runs
python -m bruh.repl inspect examples\assistant.bru

REM the agent protocol (JSON in, JSON out; one command per line)
python -m bruh.repl agent

REM run a program with the SELF-HOSTED interpreter (bruh runs bruh!)
python selfhost\run.py selfhost\demo.bru
```

As a library:

```python
from bruh import Interpreter, ParseError, BruhError, default_registry

interp = Interpreter(default_registry())
interp.run_source(open("examples/assistant.bru").read())
print(interp.describe())            # JSON-ready dict
interp.run_goal("compute")
```

There is also a structured goal runner alongside `run_goal` (queue item 04).
It leaves the legacy completion string untouched for existing callers and
adds, for hosts that need more:

```python
from bruh import run_goal_structured

result = run_goal_structured(source, "compute", budget_units=10000)
if result["ok"]:
    print(result["value"], result["value_type"])  # typed, e.g. 150 number
else:
    diag = result["diagnostic"]
    print(diag["code"], diag["phase"], diag["line"], diag["next"])
```

The result carries a typed JSON-serializable value (`null` is distinct from
`"null"`; functions are rejected with their declaration line), a diagnostic
with a stable code plus phase, line, goal, attempt and next action, ordered
events with per-run sequence numbers (`goal_start`/`goal_finish`,
`capability_call` start/finish, `capability_denied`, `fallback`,
`budget_stop`), units consumed and remaining, and independent event, output
and audit snapshots. The budget is host-owned and shared across nested
functions, loops, imports and higher-order calls: every statement and
expression visit is charged (loop conditions included), `print` output is
bounded and `range` size is checked before allocation. Budget exhaustion is
deliberately **not** recoverable by a bruh `try/fallback`, so a runaway loop
stops the run instead of being swallowed. Honest limitation: the counters
are charged between bruh operations, so they cannot interrupt an arbitrary
blocking host callback (for example a capability that blocks in the host).

For hosts that want strategies to compete under fixed checks (queue item 05),
`bruh.experiments.run_experiment` runs a versioned JSON-shaped manifest:
candidate functions each with a predicted assumption, a deterministic order
(explicit priority, then declaration order), an attempt limit and an
optional proposed effect. Every candidate runs in a fresh interpreter with
a copied input, `use` disabled unless the host supplies the module source,
print captured locally and no remember/clock access (the registry is empty
by default). The host-supplied checker always sees the original input, and
a crashing checker is an `ExperimentError`, never a pass. Outcomes are
`invalid_input`, `rejected`, `blocked`, `exhausted` or `verified`, and only
a verified result can produce an effect proposal. It is a host API
(import `bruh.experiments`), not a CLI command.

By default the first verified candidate wins. Hosts can also collect
all attempts with `mode="evaluate_all"` or rank verified answers with
`mode="best_verified"` and a host scorer. See the
[comparison example and checkpoint contract](docs/experiments/compare.md).

For handoff and replay (queue item 06), `bruh.checkpoints` exports a bounded
JSON checkpoint at completed attempt boundaries: run id, sha256 revisions of
the program and fixture (never their content), checker and policy versions,
ordered completed attempts with their evidence, the remaining attempt
allowance, the pending action and the next eligible strategies. An imported
checkpoint is a claim: `validate_checkpoint` reports reasons plus a restart
path when schema, revisions or versions are stale, and
`resume_experiment` continues in a fresh process - already-tried candidates
are never replayed, only the remaining allowance is spent, and a recorded
verified result is re-run through the current checker before anything may
commit. `bruh.store.ReceiptStore` (standard-library sqlite3) keys each write
and its receipt together by run id and effect id: an identical repeated
commit returns the original receipt, the same id with different content fails
with `EffectConflict` and writes nothing, and a file-backed store sees the
same receipts across process restarts. On the protocol side, the agent mode
answers a new `{"cmd": "features"}` request with its command inventory and
schema version; old commands keep their response shapes, pinned by the golden
request/response pairs in `tests/golden/protocol_pairs.json`. Checkpoints,
the resume logic and the receipt store are host APIs
(`from bruh.checkpoints import ...`, `from bruh.store import ReceiptStore`),
not CLI commands.

## Project layout

```
bruh/
  lexer.py          tokenizer
  parser.py         recursive-descent parser -> tuple AST (line on every node)
  interpreter.py    tree-walking interpreter + capability gate
  capabilities.py   default offline-safe capability registry
  analysis.py       source-only inspection before anything runs (queue item 03)
  runner.py         structured goal runner with budget and events (queue item 04)
  experiments.py    manifest-driven candidate experiments, epistemic
                    status on attempts (queue items 05, 11)
  checkpoints.py    versioned JSON checkpoints, validation, resume (queue item 06)
  store.py          host-owned SQLite receipt store, one write = one receipt (06)
  auditlog.py       hash-chained audit trail, tamper-evident (queue item 09)
  intent_report.py  declared intents beside observed behavior (queue item 09)
  beliefs.py        epistemic status tagging: told/observed/established/
                    authorized/cannot-know (queue item 10)
  sandbox.py        subprocess-isolated goal execution (queue item 09)
  worker.py         child-process entry point for isolated runs
  repl.py           CLI: run files / goals, interactive REPL, agent protocol
tests/
  golden/
    protocol_pairs.json  golden request/response pairs for the agent protocol
  test_bruh.py      309 tests: lexer, parser, semantics, agentic features, protocol,
                    checkpoints, receipt store, calculator apps, repair driver,
                    thick client, web bridge, self-host, beliefsing, beliefs
  test_web.py       21 tests: web session manager, HTTP bridge, steering worker
                    (concurrency, reset, dead child, idle eviction, fast input)
  conformance/
    manifest.json   expected host + bruh0 observations for 24 fixtures, plus
                    explicit host-only and bruh0-only feature lists
    fixtures/       12 programs both engines must run identically
    fixtures/divergent/
                    12 minimal programs, one documented difference each
    run_conformance.py
                    zero-dep dual-engine runner; exits 1 on any mismatch
examples/
  assistant.bru     agent + intents + capabilities + goals + maps + audit
  helpers.bru       module loaded via use "helpers.bru"
  reconcile/        flagship handoff example (queue item 06): one goal, two
                    candidates, one committed write, across two fresh processes
  repair/           calculator regression-repair example (queue item 08): a
                    regression injected into the engine source string, candidate
                    patches scored on diagnostic/preservation/held-out sequences,
                    acceptance kept as a separate recorded decision
docs/
  agent-roadmap.md  post-v0.3 implementation brief and queue
  session-notes.md  newest-first work-session notes
  trust-model.md    how bruh constrains authority under a hostile-author model
  language-proposal.md
                    PROPOSED (not runnable): grammar, binding, evaluation and
                    migration rules for constructs that helped; section 1
                    (host index assignment) has landed
apps/
  calc.bru          calculator ENGINE in pure bruh (zero UI, capability-gated)
  thick_client.py   tkinter thick client driving calc.bru in-process
  web/server.py     zero-dep HTTP bridge: browser -> bruh agent protocol, bounded
                    and hardened; routes steer* sessions to the steering worker
  web/index.html    website calculator: describe()/audit() panels + live escalation demo
  web/steering_worker.py
                    JSON-lines worker hosting the flagship reconcile experiment:
                    status / trial / resume / replay / commit / reset
selfhost/
  bruh0.bru         a bruh interpreter (lexer + parser + evaluator) written in bruh
  demo.bru          target program run by bruh0 (recursion, loops, strings, lists)
  run.py            bootstrap driver: load bruh0.bru once, then bru_run(source)
bruh_agent_language_proposal.md   historical design doc (superseded by this code)
```

## Development

```bat
set PYTHONPATH=%CD%

REM full test suite (all must pass, zero failures)
python tests\test_bruh.py
python tests\test_web.py

REM dual-engine conformance: 24 fixtures on host + bruh0 (exit 1 on mismatch)
python tests\conformance\run_conformance.py

REM calculator regression-repair experiment (expected output in expected-trace.md)
python examples\repair\driver.py trace

REM a single test class
python -m unittest tests.test_bruh.TestSelfHosted -v

REM the self-hosted interpreter still runs its demo
python selfhost\run.py selfhost\demo.bru
```

Ground rules that keep bruh honest:

- **Zero dependencies.** The language, its tools, and all demos must run on a
  stock Python 3.8+ install.
- **Every feature gets tests.** If it isn't covered by `tests/test_bruh.py`
  or `tests/test_web.py`, it doesn't exist.
- **The audit trail is not optional.** Capability denials and grants are
  recorded by the interpreter itself; no code path may disable it.
- **Self-hosting is the direction of travel.** New language features should
  eventually land in `selfhost/bruh0.bru` too, even if bruh0's subset lags.

See [CONTRIBUTING.md](CONTRIBUTING.md) for the details and
[CHANGELOG.md](CHANGELOG.md) for version history.

## Honest scope

bruh v0.3 is a working language with a tiny ecosystem — a tree-walking
interpreter, partially self-hosted (`selfhost/bruh0.bru` runs a subset of bruh
in bruh, but on the Python engine underneath — native independence is the
open objective of queue 14) — no compiler, no stdlib
beyond the capability registry. What it *is*: a complete, tested implementation
of a language whose safety model and introspection are native, so an AI agent
can load, inspect, restrict, and verify programs in a way Python and Java can
only approximate with external tooling.

That safety model is still growing. bruh ships a host-owned capability
gate, an independent checker, budget limits and receipt stores, but the
interpreter is **not yet a security sandbox for hostile programs**. The
design direction — every declaration treated as a claim, every permission
externally granted, every consequential action independently observed —
is written down in [docs/trust-model.md](docs/trust-model.md).

## License

MIT — see [LICENSE](LICENSE).