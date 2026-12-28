# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
