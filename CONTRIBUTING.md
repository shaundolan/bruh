# Contributing to bruh

Thanks for your interest in bruh! This project is intentionally small,
dependency-free, and opinionated. Those opinions are the point, so read the
ground rules below before opening a pull request.

## Dev setup

Requirements: **Python 3.8+** and nothing else. No pip installs, no virtualenv
required, no build step. bruh is pure Python and pure bruh.

```bat
cd C:\Workspace\bruh
set PYTHONPATH=C:\Workspace\bruh
```

(On PowerShell, use `$env:PYTHONPATH = "."` instead of `set`.)

## Running the tests

```bat
python tests\test_bruh.py
```

All tests should pass before you open a PR. To run a single test class:

```bat
python -m unittest tests.test_bruh.TestShortCircuit -v
```

To verify the self-hosted interpreter still works end to end:

```bat
python selfhost\run.py selfhost\demo.bru
```

It should print the demo output with no `Error:` lines.

## Ground rules

1. **Zero dependencies.** The interpreter, REPL, agent protocol, and web
   server must stay runnable with nothing but the standard library. If a
   feature needs a third-party package, it does not belong in core bruh.
2. **Every feature gets tests.** New language features, builtins, or
   capabilities need tests in `tests/test_bruh.py`. A PR that adds behavior
   without tests will be asked to add them.
3. **The audit trail is not optional.** Anything that touches capabilities
   (remember, recall, filesystem, etc.) must go through
   `bruh/capabilities.py` and appear in the audit trail. The gate is
   two-sided: the language asks, the registry decides. Keep it that way.
4. **Self-hosting is the direction of travel.** New host features should be
   considered for the bruh0 subset (`selfhost/bruh0.bru`) where practical.
   bruh0 currently supports a subset v0 (let/assign/fn/if-else/while/return,
   lists, arithmetic, strings, comparisons, short-circuit and/or). Bigger
   features like maps, closures, and try/fallback are deferred until the
   self-hosted interpreter is further along.
5. **Errors should be kind.** Hard errors carry a line number; `error(msg)`
   gives bruh programs a way to raise controlled failures; `try`/`fallback`
   catches them. New error paths should follow the same pattern.

## Code style

- Python: standard library only, plain functions and classes, no type
  annotation gymnastics. Match the style already in `bruh/`.
- bruh: 2-space indentation, brace blocks, `#` comments. Keep programs
  readable in a terminal — bruh is meant to be written fast and read easily.
- Tests: plain `unittest`, no external test runners.

## Commit messages

Short imperative subject line, body optional. Examples:

```
Add sort() builtin with stable ordering
Fix off-by-one in while loop under bruh0
docs: expand README quick start
```

## Reporting bugs

Please include: the bruh source that triggers it, the exact command you ran,
and the full error output. A minimal reproduction is worth more than a
thousand words.

## License

By contributing, you agree that your contributions will be licensed under
the MIT License, as described in [LICENSE](LICENSE).
