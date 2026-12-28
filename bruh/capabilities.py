"""Built-in capability registry for Bruh.

Capabilities are offline-safe by default. A program can only call a
capability that it has explicitly granted with a `capability NAME`
statement, and only capabilities present in this registry can be granted.
That two-sided gate is the safety model.
"""

import datetime
import time


def default_registry():
    registry = {}

    def remember(args, line):
        if len(args) != 2:
            raise _err("remember(key, value) takes 2 arguments", line)
        key, value = args
        _memory_store[key if isinstance(key, str) else str(key)] = value
        return "ok"

    def recall(args, line):
        if len(args) != 1:
            raise _err("recall(key) takes 1 argument", line)
        key = args[0]
        return _memory_store.get(key if isinstance(key, str) else str(key), None)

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


# Session-scoped memory backing remember/recall.
_memory_store = {}


def reset_memory():
    _memory_store.clear()


class _CapError(Exception):
    """Internal; converted to BruhError by the interpreter's call wrapper."""


def _err(message, line):
    exc = _CapError(message)
    exc.line = line
    return exc