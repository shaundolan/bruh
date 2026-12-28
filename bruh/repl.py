"""Command-line REPL for the Bruh agentic language.

Modes:
  python -m bruh.repl                  interactive REPL
  python -m bruh.repl run file.bru     run a file (optional --goal NAME)
  python -m bruh.repl agent            JSON-lines protocol for LLM orchestrators
"""

import json
import os
import sys

from .capabilities import default_registry
from .interpreter import BruhError, Interpreter, stringify
from .parser import ParseError


BANNER = """bruh 0.3 - the agentic language
  expressions, functions, lists, maps, closures, higher-order fns
  agentic: intent / capability / goal / try-fallback / audit() / describe()
  type .help for help, .quit to exit"""

HELP = """  let x = 42                  bind a value
  fn name(a, b) { }           define a function (recursive OK)
  agent Name { }              declare an agent (collects metadata)
  intent "do the thing"       machine-readable intent metadata
  capability remember         grant a capability (safety gate)
  goal "name" { }             named, auditable unit of work
  try { } fallback expr       graceful degradation; err is bound
  let m = {"key": "value"}    map literal; m["key"] to read
  use "other.bru"             load another bruh file (relative to this one)
  print(x) len(x) str(x) num(x) keys(m)
  map(f, xs) filter(f, xs) reduce(f, xs, init)
  describe()                  JSON self-description for orchestrators
  audit()                     JSON audit trail (denials, grants, calls)
  .goals                      list declared goals
  .run "goal name"            execute a declared goal
  .describe                   same as describe()
  .audit                      same as audit()
  .help / .quit"""


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    interp = Interpreter(default_registry())

    if argv and argv[0] == "run" and len(argv) >= 2:
        return run_file(argv[1], argv[2:], interp)
    if argv and argv[0] == "agent":
        return agent_mode(interp)

    print(BANNER)
    return repl(interp)


def run_file(path, extra, interp):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            source = handle.read()
    except OSError as exc:
        print(f"cannot read {path}: {exc}", file=sys.stderr)
        return 1
    interp.base_dir = os.path.dirname(os.path.abspath(path))
    try:
        interp.run_source(source)
    except (ParseError, BruhError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    # Optional: --goal "name" runs a declared goal after loading the file.
    if "--goal" in extra:
        idx = extra.index("--goal")
        if idx + 1 >= len(extra):
            print("error: --goal requires a name", file=sys.stderr)
            return 1
        try:
            print(interp.run_goal(extra[idx + 1]))
        except BruhError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    return 0


def repl(interp):
    buffer = ""
    while True:
        prompt = "..." if buffer else "bruh> "
        try:
            line = input(prompt)
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not buffer:
            stripped = line.strip()
            if stripped in (".quit", ".exit", "quit", "exit"):
                return 0
            if stripped == ".help":
                print(HELP)
                continue
            if stripped == ".goals":
                print(sorted(interp.goals) or "(no goals declared)")
                continue
            if stripped == ".describe":
                print(json.dumps(interp.describe(), indent=2))
                continue
            if stripped == ".audit":
                print(json.dumps(interp.audit_log, indent=2))
                continue
        buffer += line + "\n"
        if not _balanced(buffer):
            continue
        source, buffer = buffer, ""
        try:
            result = interp.run_source(source)
        except ParseError as exc:
            print(f"error: {exc}")
        except BruhError as exc:
            print(f"error: {exc}")
        except RecursionError:
            print("error: maximum recursion depth exceeded")
        else:
            if result is not None:
                from .interpreter import stringify
                print(stringify(result))


def agent_mode(interp):
    """JSON-lines protocol for LLM orchestrators.

    Each stdin line is a JSON request; each stdout line is a JSON response.
    Commands:
      {"cmd": "describe"}                      -> program self-description
      {"cmd": "eval",  "source": "..."}        -> run source, return last value
      {"cmd": "run",   "source": "..."}        -> run source, discard result
      {"cmd": "goal",  "name": "..."}          -> execute a declared goal
      {"cmd": "audit"}                         -> the audit trail
      {"cmd": "new"}                           -> fresh interpreter (clean capabilities)
    Responses: {"ok": true, ...} or {"ok": false, "error": "..."}
    """
    while True:
        try:
            line = input()
        except (EOFError, KeyboardInterrupt):
            return 0
        line = line.strip()
        if not line:
            continue

        def respond(**payload):
            payload.setdefault("ok", True)
            print(json.dumps(payload), flush=True)

        def fail(message):
            print(json.dumps({"ok": False, "error": message}), flush=True)

        try:
            req = json.loads(line)
        except ValueError as exc:
            fail(f"bad JSON: {exc}")
            continue
        if not isinstance(req, dict) or "cmd" not in req:
            fail("request must be a JSON object with a 'cmd' field")
            continue

        cmd = req.get("cmd")
        # The protocol is pure JSON on stdout: program print() output is
        # captured and returned in the response, never leaked to the wire.
        import contextlib
        import io
        capture = io.StringIO()
        try:
            with contextlib.redirect_stdout(capture):
                offset = len(interp.output)
                if cmd == "new":
                    interp = Interpreter(default_registry())
                    payload = {"result": "fresh interpreter"}
                elif cmd == "describe":
                    payload = {"result": interp.describe()}
                elif cmd == "audit":
                    payload = {"result": interp.audit_log}
                elif cmd in ("eval", "run"):
                    value = interp.run_source(req.get("source", ""))
                    payload = {"output": interp.output[offset:]}
                    if cmd == "eval":
                        payload["result"] = stringify(value)
                elif cmd == "goal":
                    name = req.get("name")
                    if not isinstance(name, str):
                        fail("'goal' requires a string 'name'")
                        continue
                    payload = {"result": interp.run_goal(name),
                               "output": interp.output[offset:]}
                else:
                    fail(f"unknown cmd {cmd!r}")
                    continue
        except (ParseError, BruhError) as exc:
            fail(str(exc))
            continue
        except RecursionError:
            fail("maximum recursion depth exceeded")
            continue
        respond(**payload)


def _balanced(source):
    """True when braces/brackets/parens are balanced outside string literals."""
    depth = {"{": 0, "[": 0, "(": 0}
    closers = {"}": "{", "]": "[", ")": "("}
    in_string = False
    escaped = False
    for ch in source:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in depth:
            depth[ch] += 1
        elif ch in closers:
            depth[closers[ch]] -= 1
    return all(v == 0 for v in depth.values()) and not in_string


if __name__ == "__main__":
    sys.exit(main())