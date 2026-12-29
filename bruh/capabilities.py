"""Built-in capability registry for Bruh.

Capabilities are offline-safe by default. A program can only call a
capability that it has explicitly granted with a `capability NAME`
statement, and only capabilities present in this registry can be granted.
That two-sided gate is the safety model.
"""

import copy
import datetime
import time


def default_registry(store=None, flow_policy=None):
    """Build the default capability registry.

    Each call gets its own session memory: `remember`/`recall` are backed by
    a dict created fresh for this registry, so a new interpreter can never
    inherit the last task's remembered values.

    `flow_policy` is an optional host callable, checked on every `remember`
    write as ``flow_policy(key, value)``. A falsy return rejects the write
    with a clean capability error, so the host owns an explicit checkpoint
    on the only channel that puts data into persistent memory. The policy
    sees the key and the value, not their provenance: this is a host-checked
    write path, not language-level taint tracking. Without a policy, a
    program granted both capabilities can still route recalled data into a
    new remembered write unchecked.

    Pass `store` explicitly to share memory between registries (for example,
    a host that wants one interpreter's handoff notes visible to the next
    one). The supplied dict keeps its identity — an empty store stays the
    same object — so the caller always knows what it is looking at.

    Ownership: a registry owns the store it was built with. Reusing one
    registry across interpreters shares its memory and its audit-visible
    capability state; that is deliberate sharing, not a leak.

    Values cross the channel by deep copy in both directions: `remember`
    stores a copy (a program cannot mutate its own reference after the
    write or after the flow-policy check), and `recall` returns a copy
    (a program granted only `recall` cannot mutate the store through a
    recalled value).
    """
    registry = {}
    memory = store if store is not None else {}

    def remember(args, line):
        if len(args) != 2:
            raise _err("remember(key, value) takes 2 arguments", line)
        key, value = args
        key = key if isinstance(key, str) else str(key)
        if flow_policy is not None and not flow_policy(key, value):
            # Trust model 4 (verification is independent): the host, not the
            # program, decides whether this write may enter persistent memory.
            raise _err("the host flow policy rejected this remember() write", line)
        # Store a deep copy: the caller may keep its own reference to a
        # mutable value and change it after the check (or after this write),
        # which must never reach persistent memory.
        memory[key] = copy.deepcopy(value)
        return "ok"

    def recall(args, line):
        if len(args) != 1:
            raise _err("recall(key) takes 1 argument", line)
        key = args[0]
        stored = memory.get(key if isinstance(key, str) else str(key), None)
        # Hand back a deep copy: a recalled mutable value must not alias
        # the store, or a program granted only recall could mutate memory.
        return copy.deepcopy(stored)

    def now(args, line):
        if args:
            raise _err("now() takes no arguments", line)
        return int(time.time())

    def today(args, line):
        if args:
            raise _err("today() takes no arguments", line)
        return datetime.date.today().isoformat()

    def reverse(args, line):
        if len(args) != 1:
            raise _err("reverse(text) takes 1 argument", line)
        value = args[0]
        if not isinstance(value, str):
            raise _err("reverse() expects a string", line)
        return value[::-1]

    def sum_list(args, line):
        if len(args) != 1:
            raise _err("sum(values) takes 1 argument", line)
        values = args[0]
        if not isinstance(values, list):
            raise _err("sum() expects a list", line)
        total = 0
        for value in values:
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                raise _err("sum() expects a list of numbers", line)
            total += value
        return total

    registry["remember"] = remember
    registry["recall"] = recall
    registry["now"] = now
    registry["today"] = today
    registry["reverse"] = reverse
    registry["sum"] = sum_list
    return registry


def reset_memory():
    """Deprecated no-op, kept for backwards compatibility.

    Memory used to live in one module-level store shared by every registry,
    so tests cleared it between cases. Each `default_registry()` now owns
    its own memory, which makes a global reset both unnecessary and wrong:
    it cannot distinguish one session's values from another's.

    Compatibility note for library users: replace `reset_memory()` in setUp
    with a fresh registry per test, e.g.
    `self.interp = Interpreter(default_registry())`. To clear memory
    deliberately, create the registry with an explicit store and manage
    that dict yourself.
    """


class _CapError(Exception):
    """Internal; converted to BruhError by the interpreter's call wrapper."""


def _err(message, line):
    exc = _CapError(message)
    exc.line = line
    return exc