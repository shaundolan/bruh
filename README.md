# bruh

**bruh** is a small, real, working programming language designed for the agentic era.
It is not a Java/Python/Rust replacement for systems work — it is a language whose
*core syntax* is built around what AI agents need: declared intent, gated
capabilities, auditable goals, graceful fallback, an append-only audit trail,
and a JSON protocol for machine orchestration.

Everything here actually runs: lexer, recursive-descent parser, tree-walking
interpreter, capability registry, REPL, agent protocol server, and a 92-test
suite. No placeholders.

```
bruh> let x = 6
bruh> fn greet(name) { return "hi, " + name }
bruh> greet("agent")
hi, agent
```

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

`print(v)` · `len(v)` · `str(v)` · `num(v)` · `describe()` · `keys(map)` · `audit()` ·
`sort(list)` · `range(stop)` / `range(start, stop)` / `range(start, stop, step)`

Higher-order functions: `map(fn, list)`, `filter(fn, list)`, `reduce(fn, list)`
and `reduce(fn, list, initial)`. Functions are first-class values.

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

## Agent protocol

`python -m bruh.repl agent` starts a JSON-lines server on stdin/stdout: one JSON
request per input line, one JSON response per output line. Program `print` output
is captured and returned in the response — it never pollutes the wire.

```json
{"cmd": "eval", "source": "let x = 6"}                   -> {"ok": true, "result": "6", "output": []}
{"cmd": "eval", "source": "x * 7"}                        -> {"ok": true, "result": "42", ...}
{"cmd": "run", "source": "fn shout(s){return s+\"!\"} print(shout(\"hi\"))"}
                                                          -> {"ok": true, "result": "...", "output": ["hi!"]}
{"cmd": "goal", "name": "compute_2_plus_2"}               -> {"ok": true, "result": "...", "output": ["2 + 2 = 4"]}
{"cmd": "audit"}                                          -> {"ok": true, "result": [ ...audit events... ]}
{"cmd": "describe"}                                       -> {"ok": true, "result": { ...self-description... }}
{"cmd": "new"}                                            -> {"ok": true, "result": "fresh interpreter"}
```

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

The website is the impactful demo: it renders the engine's own `describe()`
(intents, goals, capabilities as tags), shows the **live audit trail**, and has
an *escalate* button that attempts `capability filesystem` — bruh denies it
(not in the host registry) and the denial appears in the audit trail. A
calculator that can testify about itself, on demand.

Run them:

```bat
python apps\thick_client.py
python apps\web\server.py    REM then open http://127.0.0.1:8777
```

## Running it

Requires Python 3.8+, zero dependencies. From the repo root:

```bat
set PYTHONPATH=C:\Workspace\bruh

REM run a file (top-level statements, then a goal if asked)
python -m bruh.repl run examples\assistant.bru --goal compute

REM interactive REPL (multi-line input; .help .goals .quit)
python -m bruh.repl

REM the agent protocol (JSON in, JSON out; one command per line)
python -m bruh.repl agent

REM the test suite (92 tests)
python tests\test_bruh.py

REM run a program with the SELF-HOSTED interpreter (bruh runs bruh!)
python selfhost\run.py selfhost\demo.bru
```
python tests\test_bruh.py
```

As a library:

```python
from bruh import Interpreter, ParseError, BruhError, default_registry

interp = Interpreter(default_registry())
interp.run_source(open("examples/assistant.bru").read())
print(interp.describe())            # JSON-ready dict
interp.run_goal("compute")
```

## Self-hosting: a bruh interpreter written in bruh

`selfhost/bruh0.bru` is a complete bruh interpreter — lexer, recursive-descent
parser, and tree-walking evaluator — written entirely in bruh. Running a
program through it means Python's only job is to load `bruh0.bru` once
(bootstrap); after that, every token is tokenized and every statement is
evaluated by bruh code:

```bat
python selfhost\run.py selfhost\demo.bru
```

`demo.bru` exercises recursion (`fib(10) = 55`), string concatenation,
if/else, while loops, and lists with index assignment — and it runs end to
end under bruh0.

Supported subset (v0): `let`/assignment, `fn` with recursion (each call gets
a private frame via variable-table snapshot/restore), `if/else`, `while`,
`return`, lists, indexing, arithmetic incl. `%`, comparisons, `and`/`or`
(short-circuit), strings with escapes, `#` comments, and the builtins
`print/len/str/num/error`. Errors are raised cleanly and surfaced by
`bru_run` as `Error: ...` output lines.

Honest v0 limits: no `for`, `break`/`continue`, maps, `try/fallback`, or
closures in the target language; functions must be defined before first
call; the goal/intent/capability layer stays in the host implementation.
The path forward is incremental: extend bruh0's subset, then migrate the
agent layer in — the interpreter never needs to run under anything but
itself once the subset covers the language.

## Project layout

```
bruh/
  lexer.py          tokenizer
  parser.py         recursive-descent parser -> tuple AST (line on every node)
  interpreter.py    tree-walking interpreter + capability gate
  capabilities.py   default offline-safe capability registry
  repl.py           CLI: run files / goals, interactive REPL, agent protocol
tests/
  test_bruh.py      92 tests: lexer, parser, semantics, agentic features, protocol,
                    calculator apps, thick client, web bridge, self-hosting
examples/
  assistant.bru     agent + intents + capabilities + goals + maps + audit
  helpers.bru       module loaded via use "helpers.bru"
apps/
  calc.bru          calculator ENGINE in pure bruh (zero UI, capability-gated)
  thick_client.py   tkinter thick client driving calc.bru in-process
  web/server.py     zero-dep HTTP bridge: browser -> bruh agent protocol
  web/index.html    website calculator: describe()/audit() panels + live escalation demo
selfhost/
  bruh0.bru         a bruh interpreter (lexer + parser + evaluator) written in bruh
  demo.bru          target program run by bruh0 (recursion, loops, strings, lists)
  run.py            bootstrap driver: load bruh0.bru once, then bru_run(source)
bruh_agent_language_proposal.md   historical design doc (superseded by this code)
```

## Honest scope

bruh v0.3 is a working language with a tiny ecosystem — a tree-walking
interpreter — partially self-hosted: selfhost/bruh0.bru runs a subset of bruh
in bruh, with Python only as the bootstrap loader — no compiler, no stdlib
beyond the capability registry. What it *is*: a complete, tested implementation of a language whose
safety model and introspection are native, so an AI agent can load, inspect,
restrict, and verify programs in a way Python and Java can only approximate
with external tooling.

## License

MIT.