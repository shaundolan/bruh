"""Command-line REPL for the Bruh agentic language.

Modes:
  python -m bruh.repl                  interactive REPL
  python -m bruh.repl run file.bru     run a file (optional --goal NAME)
  python -m bruh.repl inspect file.bru  source-only inventory (runs nothing)
  python -m bruh.repl agent            JSON-lines protocol for LLM orchestrators
"""

import contextlib
import io
import json
import os
import sys

from .analysis import inspect_source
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


#: Host-provided factory for session registries. Every new session (startup
#: and the agent protocol's "new" command) calls this, so a host can swap in
#: a registry that preserves its own restrictions while resetting per-session
#: state. Each default_registry() owns its memory, so the default factory
#: already gives a new session a fresh remember/recall store.
REGISTRY_FACTORY = default_registry

#: Protocol feature inventory (queue item 06). The agent protocol gains an
#: additive "features" command so clients can detect available commands
#: instead of guessing; every older command keeps its response shape. Bump
#: PROTOCOL_SCHEMA on any incompatible protocol change.
PROTOCOL_SCHEMA = 1
AGENT_COMMANDS = ("audit", "describe", "eval", "features", "goal", "inspect",
                  "new", "run")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    interp = Interpreter(REGISTRY_FACTORY())

    if argv and argv[0] == "run" and len(argv) >= 2:
        return run_file(argv[1], argv[2:], interp)
    if argv and argv[0] == "agent":
        return agent_mode(interp)
    if argv and argv[0] == "inspect" and len(argv) >= 2:
        return inspect_file(argv[1])

    print(BANNER)
    return repl(interp)


def inspect_file(path):
    """`python -m bruh.repl inspect file.bru`: source-only JSON inventory.

    Parses the program and reports what it declares and would touch,
    without executing a single statement. Import paths are listed as
    written, never opened.
    """
    try:
        with open(path, "r", encoding="utf-8") as handle:
            source = handle.read()
    except OSError as exc:
        print(f"cannot read {path}: {exc}", file=sys.stderr)
        return 1
    base_dir = os.path.dirname(os.path.abspath(path))
    try:
        report = inspect_source(source, base_dir=base_dir)
    except ParseError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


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
    Exactly one response is emitted per nonblank request line, even when the
    request is malformed. Commands:
      {"cmd": "describe"}                      -> program self-description
      {"cmd": "eval",  "source": "..."}        -> run source, return last value
      {"cmd": "run",   "source": "..."}        -> run source, discard result
      {"cmd": "goal",  "name": "..."}          -> execute a declared goal
      {"cmd": "audit"}                         -> the audit trail
      {"cmd": "new"}                           -> fresh interpreter (clean capabilities)
      {"cmd": "inspect", "source": "..."}      -> source-only inventory (runs nothing)
      {"cmd": "features"}                      -> command inventory + schema version
    Responses: {"ok": true, ...} or {"ok": false, "error": "..."}.

    Since the reply-dropping fix, 'eval'/'run'/'inspect' require a string
    'source' and 'goal' requires a string 'name'; a request missing them is
    answered with an error instead of running an empty program.
    """
    while True:
        try:
            line = input()
        except (EOFError, KeyboardInterrupt):
            return 0
        line = line.strip()
        if not line:
            continue
        payload, replacement = _agent_request(line, interp)
        if replacement is not None:
            interp = replacement
        # Emission happens exactly once, outside any stdout capture, so the
        # response can never be swallowed into the program's captured output.
        sys.stdout.write(json.dumps(payload) + "\n")
        sys.stdout.flush()


def _agent_request(line, interp):
    """Validate, dispatch and capture one request line.

    Returns (payload, replacement) where payload always carries an 'ok'
    field and replacement is a fresh Interpreter when the request asked for
    one ("new"), else None. Errors are payloads, never raised: the protocol
    must survive any single malformed request.
    """
    try:
        req = json.loads(line)
    except ValueError as exc:
        return {"ok": False, "error": f"bad JSON: {exc}"}, None
    if not isinstance(req, dict) or not isinstance(req.get("cmd"), str):
        return ({"ok": False,
                 "error": "request must be a JSON object with a string 'cmd' field"},
                None)
    cmd = req["cmd"]
    if cmd in ("eval", "run", "inspect") and not isinstance(req.get("source"), str):
        return {"ok": False, "error": f"'{cmd}' requires a string 'source'"}, None
    if cmd == "goal" and not isinstance(req.get("name"), str):
        return {"ok": False, "error": "'goal' requires a string 'name'"}, None

    # The protocol is pure JSON on stdout: program print() output is
    # captured here and returned in the response, never leaked to the wire.
    capture = io.StringIO()
    replacement = None
    try:
        with contextlib.redirect_stdout(capture):
            payload, replacement = _agent_dispatch(cmd, req, interp)
    except (ParseError, BruhError) as exc:
        payload = {"ok": False, "error": str(exc)}
        replacement = None
    except RecursionError:
        payload = {"ok": False, "error": "maximum recursion depth exceeded"}
        replacement = None
    except Exception as exc:  # never let one bad request kill the session
        payload = {"ok": False, "error": f"internal error: {type(exc).__name__}: {exc}"}
        replacement = None
    payload.setdefault("ok", True)
    return payload, replacement


def _agent_dispatch(cmd, req, interp):
    """Run one validated request under output capture.

    Returns (payload, replacement): payload holds the response fields
    (without 'ok', which _agent_request sets), replacement is a fresh
    Interpreter for "new" and None otherwise.
    """
    offset = len(interp.output)
    if cmd == "new":
        # A fresh session: fresh interpreter with its own memory store.
        # The host-provided factory keeps any host-applied restrictions.
        return {"result": "fresh interpreter"}, Interpreter(REGISTRY_FACTORY())
    if cmd == "features":
        # Additive feature inventory: clients detect available commands
        # and the protocol schema version. Old commands keep their shapes.
        return {"commands": list(AGENT_COMMANDS),
                "schema": PROTOCOL_SCHEMA}, None
    if cmd == "describe":
        return {"result": interp.describe()}, None
    if cmd == "audit":
        return {"result": interp.audit_log}, None
    if cmd == "inspect":
        # Source-only: never executes, never touches capabilities or imports.
        base_dir = getattr(interp, "base_dir", None)
        return {"result": inspect_source(req["source"], base_dir=base_dir)}, None
    if cmd in ("eval", "run"):
        value = interp.run_source(req["source"])
        payload = {"output": interp.output[offset:]}
        if cmd == "eval":
            payload["result"] = stringify(value)
        return payload, None
    if cmd == "goal":
        return ({"result": interp.run_goal(req["name"]),
                 "output": interp.output[offset:]}, None)
    return {"ok": False, "error": f"unknown cmd {cmd!r}"}, None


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