"""Structured goal runner (queue item 04).

Lives alongside ``Interpreter.run_goal`` and leaves it untouched: legacy
callers keep the old completion string. This module adds a host-facing
interface with:

- a typed goal value (``None`` is distinct from the string ``"null"``),
  serializable recursively; functions and other unsupported values are
  rejected with their source location,
- stable diagnostic codes with phase, file, line, goal, attempt and a
  concrete next action when one is known,
- ordered start/finish events for goals and capability calls, plus denial,
  fallback and budget-stop events, each run getting its own sequence
  numbers and callers receiving independent snapshots. Raw argument data
  and memory contents are never recorded,
- a host-owned budget shared by nested functions, loops, imports and
  higher-order calls. Statements and expression visits are charged (loop
  conditions included), output is bounded, and ``range()`` sizes are
  checked before allocation. Budget termination is a distinct exception
  that bruh's ``try`` cannot recover, so a stopped run can never be
  silently reported as a normal failure.

Honest limitation: the counters are checked between bruh operations. They
cannot interrupt an arbitrary blocking host callback (a capability that
blocks forever is not stopped by the budget).
"""

import copy

from .intent_report import (IntentPolicyError, apply_intent_policy,
                            build_intent_report)
from .interpreter import (BreakSignal, BruhError, BruhFunction,
                          ContinueSignal, Interpreter, stringify)
from .parser import ParseError, parse

__all__ = ["BudgetExhausted", "ResultNotSerializable", "StructuredRun",
           "run_goal_structured"]


class BudgetExhausted(Exception):
    """Host-imposed stop. Deliberately NOT a BruhError: bruh's ``try`` only
    recovers from BruhError, so budget termination stays outside ordinary
    fallback recovery and cannot be swallowed as a normal failure."""

    def __init__(self, code, line=0):
        super().__init__(f"line {line}: {code}")
        self.code = code
        self.line = line


class ResultNotSerializable(Exception):
    """A goal returned a value the host cannot record (function, map with
    non-string key, ...). Carries the source location where known."""

    def __init__(self, message, line=0):
        super().__init__(f"line {line}: {message}")
        self.message = message
        self.line = line


def _serialize(value, path="$"):
    """Recursively convert a bruh value to a JSON-safe value.

    Returns ``(json_value, type_name)`` where type_name is one of
    null/bool/number/string/list/map. Raises ResultNotSerializable with a
    location for functions and unsupported structures.
    """
    if value is None:
        return None, "null"
    if isinstance(value, bool):
        return value, "bool"
    if isinstance(value, (int, float)):
        if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
            raise ResultNotSerializable(f"non-finite number at {path}", 0)
        return value, "number"
    if isinstance(value, str):
        return value, "string"
    if isinstance(value, list):
        items = []
        for i, item in enumerate(value):
            v, _ = _serialize(item, f"{path}[{i}]")
            items.append(v)
        return items, "list"
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ResultNotSerializable(
                    f"map key at {path} is not a string (got {stringify(key)})", 0)
            v, _ = _serialize(item, f"{path}.{key}")
            out[key] = v
        return out, "map"
    if isinstance(value, BruhFunction):
        raise ResultNotSerializable(
            f"function {value.name!r} is not a returnable value", value.line)
    raise ResultNotSerializable(f"unsupported value at {path}", 0)


class StructuredRun(Interpreter):
    """Interpreter subclass that charges a host-owned budget, bounds output
    and range allocation, and records ordered events."""

    def __init__(self, capability_registry=None, budget_units=10000,
                 output_limit=100, audit_trail=None):
        super().__init__(capability_registry, audit_trail=audit_trail)
        self.budget_limit = int(budget_units)
        self.budget_used = 0
        self.output_limit = int(output_limit)
        self.events = []
        self._seq = 0
        self._wrap_builtins()

    # -- budget ----------------------------------------------------------
    def budget_snapshot(self):
        return {
            "limit": self.budget_limit,
            "used": self.budget_used,
            "remaining": max(0, self.budget_limit - self.budget_used),
        }

    def _charge(self, line=0):
        if self.budget_used >= self.budget_limit:
            raise BudgetExhausted("budget_exhausted", line)
        self.budget_used += 1

    def _emit(self, event, name, line=0, **fields):
        self._seq += 1
        entry = {"seq": self._seq, "event": event, "name": name, "line": line}
        entry.update(fields)
        self.events.append(entry)

    def events_snapshot(self):
        """Independent copy: later interpreter activity cannot mutate it."""
        return [dict(entry) for entry in self.events]

    def _wrap_builtins(self):
        interp = self

        original_print = self.builtins["print"]

        def bounded_print(args, line):
            if len(interp.output) >= interp.output_limit:
                raise BudgetExhausted("output_limit", line)
            return original_print(args, line)

        original_range = self.builtins["range"]

        def bounded_range(args, line):
            self._require_arity("range", args, 1, 3, line)
            for a in args:
                if not (isinstance(a, (int, float))
                        and not isinstance(a, bool)
                        and float(a).is_integer()):
                    raise BruhError("range() wants whole numbers", line)
            nums = [int(a) for a in args]
            try:
                size = len(range(*nums))  # lazy: no allocation yet
            except (OverflowError, ValueError) as exc:
                raise BruhError(str(exc), line)
            if size > max(0, interp.budget_limit - interp.budget_used):
                raise BudgetExhausted("range_too_large", line)
            return [int(a) for a in range(*nums)]

        self.builtins["print"] = bounded_print
        self.builtins["range"] = bounded_range

    # -- charged execution --------------------------------------------------
    def exec_stmt(self, stmt):
        self._charge(stmt[-1] if stmt else 0)
        return super().exec_stmt(stmt)

    def eval_expr(self, node):
        self._charge(node[-1] if node else 0)
        return super().eval_expr(node)

    # -- event hooks --------------------------------------------------------
    def exec_capability(self, stmt):
        _, name, line = stmt
        if name not in self.capability_registry:
            self._emit("capability_denied", name, line)
        return super().exec_capability(stmt)

    def eval_call(self, node):
        _, name, _, line = node
        if name not in self.builtins and name in self.granted_capabilities:
            self._emit("capability_call_start", name, line)
            try:
                value = super().eval_call(node)
            except BruhError as exc:
                self._emit("capability_call_finish", name, line, status="error")
                raise
            except BudgetExhausted as exc:
                self._emit("capability_call_finish", name, line, status=exc.code)
                raise
            self._emit("capability_call_finish", name, line, status="ok")
            return value
        return super().eval_call(node)

    def exec_try(self, stmt):
        # Mirrors Interpreter.exec_try (which only recovers from BruhError,
        # so BudgetExhausted correctly escapes) and adds the fallback event
        # so a recovered failure stays visible in the run record.
        _, body, fallback_expr, line = stmt
        try:
            self.exec_block_body(body, line)
            return None
        except BruhError as exc:
            self._emit("fallback", "try", line, error=exc.message)
            env = self._current_env()
            env.define("err", str(exc))
            if fallback_expr[0] == "block":
                return self.exec_block_body(fallback_expr[1], line)
            return self.eval_expr(fallback_expr)
        except (BreakSignal, ContinueSignal):
            raise


_NEXT_ACTIONS = {
    "parse_error": "fix the syntax at the reported line",
    "load_error": "inspect the failure location, then reload",
    "goal_error": "inspect the failure location, then retry",
    "no_such_goal": "load a program that declares this goal",
    "budget_exhausted": "raise the host budget or reduce the work",
    "output_limit": "print less, or raise the host output_limit",
    "range_too_large": "shrink the range or raise the host budget",
    "unserializable_result": "return a JSON-serializable value from the goal",
    "intent_rejected": "read the intents report in the result, then adjust "
                       "the program or the host policy",
    "intent_policy_error": "fix the host intent policy; a policy that raises "
                           "never counts as acceptance",
    "recursion_exhausted": "reduce the recursion depth or raise the host "
                           "limit",
}


def _diagnostic(code, message, phase, goal, attempt, file, line=0):
    entry = {
        "code": code,
        "message": message,
        "phase": phase,
        "goal": goal,
        "attempt": attempt,
        "file": file,
        "line": line,
    }
    action = _NEXT_ACTIONS.get(code)
    if action is not None:
        entry["next"] = action
    return entry


def run_goal_structured(source, goal_name, budget_units=10000, output_limit=100,
                        capability_registry=None, base_dir=None, file=None,
                        attempt=1, intent_policy=None, audit_trail=None):
    """Parse ``source``, load it, then run one goal under host-owned limits.

    Returns a JSON-serializable result dict:

    ``ok``, ``goal``, ``file``, ``attempt``, typed ``value`` (None is null,
    never the string "null"), ``value_type``, ``diagnostic`` (or None),
    ``events`` (independent snapshot with per-run sequence numbers),
    ``budget`` ({limit, used, remaining}), ``output``, ``audit``,
    ``intents`` (host-built report pairing declared intents with observed
    audit-log actions) and ``intent_verdict`` (the host policy's decision,
    or "not_checked").

    Exactly one terminal event (``goal_finish``) is recorded for every
    started goal; every started capability call gets one finish event.

    An opt-in ``intent_policy(report)`` callable owns the intent check:
    returning None accepts; anything else rejects, and a rejected verdict
    sets ``ok`` to False with an ``intent_rejected`` diagnostic, so a
    host that only inspects ``ok`` can never silently forgive. A policy
    that raises fails the run as ``intent_policy_error`` - a broken host
    check is never reported as acceptance.

    ``audit_trail`` is the optional host monitor trail (``bruh.auditlog``);
    every event is mirrored to it as it happens, so the trail is written by
    the monitor even for runs that fail. ``result["audit"]`` is a deep copy,
    so later interpreter activity cannot mutate what the caller received.
    """
    result = {
        "ok": False,
        "goal": goal_name,
        "file": file,
        "attempt": attempt,
        "value": None,
        "value_type": "null",
        "diagnostic": None,
        "events": [],
        "budget": {},
        "output": [],
        "audit": [],
        "intents": {},
        "intent_verdict": {"status": "not_checked"},
    }
    interp = StructuredRun(capability_registry, budget_units, output_limit,
                           audit_trail=audit_trail)
    if base_dir is not None:
        interp.base_dir = base_dir

    def finish(diagnostic=None):
        result["events"] = interp.events_snapshot()
        result["budget"] = interp.budget_snapshot()
        result["output"] = list(interp.output)
        result["audit"] = copy.deepcopy(interp.audit_log)
        result["diagnostic"] = diagnostic
        report = build_intent_report(interp)
        result["intents"] = report
        try:
            verdict = apply_intent_policy(report, intent_policy)
        except IntentPolicyError as exc:
            verdict = {"status": "error", "reason": exc.message}
        result["intent_verdict"] = verdict
        if verdict["status"] == "rejected":
            result["ok"] = False
            result["value"] = None
            result["value_type"] = "null"
            result["diagnostic"] = _diagnostic(
                "intent_rejected", verdict["reason"], "intent",
                goal_name, attempt, file)
        elif verdict["status"] == "error":
            result["ok"] = False
            result["value"] = None
            result["value_type"] = "null"
            result["diagnostic"] = _diagnostic(
                "intent_policy_error", verdict["reason"], "intent",
                goal_name, attempt, file)
        return result

    # -- parse -------------------------------------------------------------
    try:
        program = parse(source)
    except ParseError as exc:
        return finish(_diagnostic("parse_error", exc.message, "parse",
                                  goal_name, attempt, file, exc.line))
    except RecursionError:
        return finish(_diagnostic("recursion_exhausted",
                                  "the source is nested beyond the host "
                                  "recursion limit", "parse",
                                  goal_name, attempt, file))

    # -- load (top-level statements, imports, declarations) ----------------
    try:
        interp.run(program)
    except BruhError as exc:
        return finish(_diagnostic("load_error", str(exc), "load",
                                  goal_name, attempt, file, exc.line))
    except BudgetExhausted as exc:
        interp._emit("budget_stop", goal_name, exc.line, code=exc.code)
        return finish(_diagnostic(exc.code, str(exc), "load",
                                  goal_name, attempt, file, exc.line))
    except RecursionError:
        return finish(_diagnostic("recursion_exhausted",
                                  "loading the program recursed beyond the "
                                  "host recursion limit", "load",
                                  goal_name, attempt, file))

    # -- goal --------------------------------------------------------------
    if goal_name not in interp.goals:
        return finish(_diagnostic("no_such_goal", f"no such goal: {goal_name!r}",
                                  "goal", goal_name, attempt, file))
    goal_fn = interp.goals[goal_name]
    interp._emit("goal_start", goal_name, goal_fn.line)
    interp._audit("goal_run", goal_name)
    try:
        value = interp.call_function(goal_fn, [], goal_fn.line)
    except BruhError as exc:
        interp._emit("goal_finish", goal_name, exc.line, status="error")
        return finish(_diagnostic("goal_error", str(exc), "goal",
                                  goal_name, attempt, file, exc.line))
    except BudgetExhausted as exc:
        interp._emit("budget_stop", goal_name, exc.line, code=exc.code)
        interp._emit("goal_finish", goal_name, exc.line, status=exc.code)
        return finish(_diagnostic(exc.code, str(exc), "goal",
                                  goal_name, attempt, file, exc.line))
    except RecursionError:
        interp._emit("goal_finish", goal_name, goal_fn.line, status="error")
        return finish(_diagnostic("recursion_exhausted",
                                  f"goal {goal_name!r} exceeded the host "
                                  "recursion limit", "goal",
                                  goal_name, attempt, file, goal_fn.line))

    try:
        json_value, type_name = _serialize(value)
    except ResultNotSerializable as exc:
        interp._emit("goal_finish", goal_name, exc.line, status="error")
        return finish(_diagnostic("unserializable_result", exc.message, "goal",
                                  goal_name, attempt, file, exc.line))

    interp._emit("goal_finish", goal_name, goal_fn.line, status="ok")
    result["ok"] = True
    result["value"] = json_value
    result["value_type"] = type_name
    return finish()