"""Tree-walking interpreter for the Bruh agentic language.

Agentic features implemented here:
  - capability gating: calls to ungranted capabilities are hard errors
  - intent metadata:  `intent "..."` declarations are collected for introspection
  - goals:            `goal "name" { ... }` blocks are named, auditable units
  - graceful fallback: `try { } fallback expr` with the error bound as `err`
  - describe():       built-in returning a JSON self-description of the program
"""

import copy
import json
import os

from .parser import parse


class BruhError(Exception):
    def __init__(self, message, line):
        super().__init__(f"line {line}: {message}")
        self.message = message
        self.line = line


class ReturnSignal(Exception):
    def __init__(self, value):
        self.value = value


class BreakSignal(Exception):
    def __init__(self, line=0):
        self.line = line


class ContinueSignal(Exception):
    def __init__(self, line=0):
        self.line = line


class Env:
    """Chainable variable environment."""

    def __init__(self, parent=None):
        self.vars = {}
        self.parent = parent

    def get(self, name, line):
        env = self
        while env is not None:
            if name in env.vars:
                return env.vars[name]
            env = env.parent
        raise BruhError(f"undefined variable {name!r}", line)

    def set(self, name, value, line):
        env = self
        while env is not None:
            if name in env.vars:
                env.vars[name] = value
                return
            env = env.parent
        raise BruhError(f"cannot assign to undefined variable {name!r}; use 'let'", line)

    def define(self, name, value):
        self.vars[name] = value


class BruhFunction:
    def __init__(self, name, params, body, closure, line):
        self.name = name
        self.params = params
        self.body = body
        self.closure = closure
        self.line = line


def stringify(value):
    """Render a Bruh value as a string for print / string conversion."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, list):
        return "[" + ", ".join(stringify(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{k}: {stringify(v)}" for k, v in value.items()) + "}"
    if isinstance(value, BruhFunction):
        return f"<fn {value.name}>"
    return str(value)


class Interpreter:
    def __init__(self, capability_registry=None, audit_trail=None):
        self.globals = Env()
        self.capability_registry = capability_registry or {}
        # Optional host-supplied tamper-evident trail (bruh.auditlog).
        # The monitor writes it; no bruh syntax or builtin can reach it.
        self.audit_trail = audit_trail
        self.granted_capabilities = []   # in declaration order
        self.intents = []                # collected intent strings
        self.agents = []                 # collected agent names
        self.goals = {}                  # name -> BruhFunction
        self.functions = []              # user-defined function names
        self.memory = {}                 # backing store for remember/recall
        self.call_depth = 0
        self.loop_depth = 0              # > 0 while inside any while/for body
        self.output = []                 # captured print() output, for tests
        self.audit_log = []              # append-only: denials, grants, capability calls, goal runs
        self.base_dir = "."              # directory that `use "..."` resolves against
        self._env = self.globals         # current execution environment
        self._install_builtins()

    # -- entry points ---------------------------------------------------
    def run_source(self, source):
        return self.run(parse(source))

    def run(self, program):
        assert program[0] == "program"
        result = None
        for stmt in program[1]:
            result = self.exec_stmt(stmt)
        return result

    def run_goal(self, name):
        if name not in self.goals:
            raise BruhError(f"no such goal: {name!r}", 0)
        self._audit("goal_run", name)
        self.call_function(self.goals[name], [], 0)
        return f"goal {name!r} completed"

    def _audit(self, event, name, line=0, **extra):
        entry = {"event": event, "name": name, "line": line}
        entry.update(extra)
        self.audit_log.append(entry)
        if self.audit_trail is not None:
            # Mirror to the monitor's durable trail. In-process entries are
            # records kept by the logged subject; the trail is the record
            # kept by the monitor (trust model §4-V).
            self.audit_trail.record(event, name, line, **extra)

    # -- builtins ---------------------------------------------------------
    def _install_builtins(self):
        interp = self

        def print_fn(args, line):
            self._require_arity("print", args, 1, 1, line)
            text = stringify(args[0])
            print(text)
            self.output.append(text)
            return None

        def len_fn(args, line):
            self._require_arity("len", args, 1, 1, line)
            value = args[0]
            if isinstance(value, (str, list)):
                return len(value)
            raise BruhError(f"len() expects string or list, got {type(value).__name__}", line)

        def str_fn(args, line):
            self._require_arity("str", args, 1, 1, line)
            return stringify(args[0])

        def num_fn(args, line):
            self._require_arity("num", args, 1, 1, line)
            value = args[0]
            if isinstance(value, (int, float)):
                return value
            if isinstance(value, str):
                try:
                    return int(value)
                except ValueError:
                    try:
                        return float(value)
                    except ValueError:
                        raise BruhError(f"num(): cannot parse {value!r}", line)
            raise BruhError(f"num(): cannot parse {stringify(value)!r}", line)

        def describe_fn(args, line):
            self._require_arity("describe", args, 0, 0, line)
            return json.dumps(self.describe(), indent=2)

        def audit_fn(args, line):
            self._require_arity("audit", args, 0, 0, line)
            # Deep copies, not a shallow list copy: bruh allows map-key and
            # list-index assignment, so handing out shared entry dicts would
            # let the logged subject rewrite the monitor's record in place
            # (probed: t[0]["event"] = "..." mutated audit_log itself).
            return copy.deepcopy(self.audit_log)   # a real bruh list of maps

        def _check_hof(name, args, line, min_args, max_args):
            self._require_arity(name, args, min_args, max_args, line)
            fn, lst = args[0], args[1]
            if not isinstance(fn, BruhFunction):
                raise BruhError(f"{name}() expects a function as first argument, got {stringify(fn)}", line)
            if not isinstance(lst, list):
                raise BruhError(f"{name}() expects a list, got {stringify(lst)}", line)

        def map_fn(args, line):
            _check_hof("map", args, line, 2, 2)
            return [self.call_function(args[0], [x], line) for x in args[1]]

        def filter_fn(args, line):
            _check_hof("filter", args, line, 2, 2)
            return [x for x in args[1] if truthy(self.call_function(args[0], [x], line))]

        def reduce_fn(args, line):
            _check_hof("reduce", args, line, 2, 3)
            fn, lst = args[0], args[1]
            if len(args) == 3:
                acc = args[2]
                items = lst
            else:
                if not lst:
                    raise BruhError("reduce() of empty list with no initial value", line)
                acc = lst[0]
                items = lst[1:]
            for x in items:
                acc = self.call_function(fn, [acc, x], line)
            return acc

        def keys_fn(args, line):
            self._require_arity("keys", args, 1, 1, line)
            value = args[0]
            if not isinstance(value, dict):
                raise BruhError(f"keys() expects a map, got {stringify(value)}", line)
            return list(value.keys())

        def sort_fn(args, line):
            self._require_arity("sort", args, 1, 1, line)
            value = args[0]
            if not isinstance(value, list):
                raise BruhError(f"sort() expects a list, got {stringify(value)}", line)
            if value and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in value):
                return sorted(value)
            if value and all(isinstance(x, str) for x in value):
                return sorted(value)
            if not value:
                return []
            raise BruhError("sort() needs a list of numbers or a list of strings", line)

        def range_fn(args, line):
            self._require_arity("range", args, 1, 3, line)
            nums = args
            for a in nums:
                if not (isinstance(a, (int, float)) and not isinstance(a, bool) and float(a).is_integer()):
                    raise BruhError("range() wants whole numbers", line)
            return [int(a) for a in range(*nums)]

        def error_fn(args, line):
            self._require_arity("error", args, 1, 1, line)
            raise BruhError(stringify(args[0]), line)

        self.builtins = {
            "print": print_fn,
            "len": len_fn,
            "str": str_fn,
            "num": num_fn,
            "error": error_fn,
            "describe": describe_fn,
            "audit": audit_fn,
            "map": map_fn,
            "filter": filter_fn,
            "reduce": reduce_fn,
            "keys": keys_fn,
            "sort": sort_fn,
            "range": range_fn,
        }

    @staticmethod
    def _require_arity(name, args, min_args, max_args, line):
        if not (min_args <= len(args) <= max_args):
            raise BruhError(f"{name}() takes {min_args}-{max_args} arguments, got {len(args)}", line)

    # -- program self-description (for LLM orchestration) ------------------
    def describe(self):
        return {
            "language": "bruh",
            "version": "0.3",
            "agents": list(self.agents),
            "intents": list(self.intents),
            "goals": sorted(self.goals),
            "capabilities": list(self.granted_capabilities),
            "functions": list(self.functions),
            "builtins": sorted(self.builtins),
        }

    # -- statement execution ------------------------------------------------
    def exec_stmt(self, stmt):
        kind = stmt[0]
        method = getattr(self, f"exec_{kind}", None)
        if method is None:
            raise BruhError(f"unknown statement {kind!r}", stmt[-1])
        return method(stmt)

    def exec_expr(self, stmt):
        return self.eval_expr(stmt[1])

    def exec_let(self, stmt):
        _, name, expr, line = stmt
        value = self.eval_expr(expr)
        self._current_env().define(name, value)
        return None

    def exec_assign(self, stmt):
        _, name, expr, line = stmt
        value = self.eval_expr(expr)
        self._current_env().set(name, value, line)
        return None

    def exec_assign_index(self, stmt):
        _, name, index_exprs, expr, line = stmt
        # Evaluation order: index expressions, then value, then exactly one
        # write. Any failure before the write leaves the container untouched.
        indexes = [self.eval_expr(e) for e in index_exprs]
        value = self.eval_expr(expr)
        obj = self._current_env().get(name, line)
        for idx in indexes[:-1]:
            obj = self._read_index(obj, idx, line)
        self._write_index(obj, indexes[-1], value, line)
        return None

    @staticmethod
    def _read_index(obj, idx, line):
        if isinstance(obj, dict):
            if not isinstance(idx, str):
                raise BruhError(f"map keys must be strings, got {stringify(idx)}", line)
            if idx in obj:
                return obj[idx]
            raise BruhError(f"no key {idx!r} in map", line)
        if isinstance(obj, (list, str)):
            if not isinstance(idx, int) or isinstance(idx, bool):
                raise BruhError(f"index must be an integer, got {stringify(idx)}", line)
            if idx < 0:
                idx += len(obj)
            if 0 <= idx < len(obj):
                return obj[idx]
            raise BruhError(f"index {idx} out of range (length {len(obj)})", line)
        raise BruhError(f"cannot index into {stringify(obj)}", line)

    @staticmethod
    def _write_index(obj, idx, value, line):
        if isinstance(obj, dict):
            if not isinstance(idx, str):
                raise BruhError(f"map keys must be strings, got {stringify(idx)}", line)
            obj[idx] = value
            return
        if isinstance(obj, list):
            if not isinstance(idx, int) or isinstance(idx, bool):
                raise BruhError(f"index must be an integer, got {stringify(idx)}", line)
            if idx < 0:
                idx += len(obj)
            if 0 <= idx < len(obj):
                obj[idx] = value
                return
            raise BruhError(f"index {idx} out of range (length {len(obj)})", line)
        raise BruhError(f"cannot assign index into {stringify(obj)}", line)

    def exec_fn(self, stmt):
        _, name, params, body, line = stmt
        fn = BruhFunction(name, params, body, self._current_env(), line)
        self._current_env().define(name, fn)
        if name not in self.functions:
            self.functions.append(name)
        return None

    def exec_agent(self, stmt):
        _, name, body, line = stmt
        if name not in self.agents:
            self.agents.append(name)
        for s in body:
            self.exec_stmt(s)
        return None

    def exec_goal(self, stmt):
        _, name, body, line = stmt
        fn = BruhFunction(f"goal:{name}", [], body, self._current_env(), line)
        self.goals[name] = fn
        return None

    def exec_intent(self, stmt):
        _, text, line = stmt
        if text not in self.intents:
            self.intents.append(text)
        return None

    def exec_capability(self, stmt):
        _, name, line = stmt
        if name not in self.capability_registry:
            self._audit("capability_denied", name, line)
            raise BruhError(
                f"capability {name!r} is not available; the program cannot grant "
                f"itself capabilities (this is the safety gate)", line)
        if name not in self.granted_capabilities:
            self.granted_capabilities.append(name)
            self._audit("capability_granted", name, line)
        return None

    def exec_use(self, stmt):
        _, path, line = stmt
        # use only loads Bruh modules. The extension is checked before
        # any file is opened: this keeps use from becoming an arbitrary
        # file read (token content could leak back through parse errors),
        # and every accepted load is recorded in the audit log.
        if not path.lower().endswith(".bru"):
            self._audit("module_rejected", path, line)
            raise BruhError(
                f"use: {path!r} is not a .bru module; "
                f"use only loads .bru files", line)
        full = path if os.path.isabs(path) else os.path.join(self.base_dir, path)
        try:
            with open(full, "r", encoding="utf-8") as handle:
                source = handle.read()
        except OSError as exc:
            raise BruhError(f"use: cannot load {path!r}: {exc}", line) from exc
        except UnicodeDecodeError as exc:
            raise BruhError(f"use: {path!r} is not valid UTF-8", line) from exc
        self._audit("module_used", path, line)
        program = parse(source)
        saved_dir = self.base_dir
        self.base_dir = os.path.dirname(os.path.abspath(full))
        try:
            for s in program[1]:
                self.exec_stmt(s)
        finally:
            self.base_dir = saved_dir
        return None

    def exec_if(self, stmt):
        _, cond, then_body, else_body, line = stmt
        if truthy(self.eval_expr(cond)):
            return self.exec_block_body(then_body, line)
        if else_body is not None:
            return self.exec_block_body(else_body[1], line)
        return None

    def exec_while(self, stmt):
        _, cond, body, line = stmt
        self.loop_depth += 1
        try:
            while truthy(self.eval_expr(cond)):
                try:
                    self.exec_block_body(body, line)
                except BreakSignal:
                    break
                except ContinueSignal:
                    continue
        finally:
            self.loop_depth -= 1
        return None

    def exec_for(self, stmt):
        _, name, iter_expr, body, line = stmt
        iterable = self.eval_expr(iter_expr)
        if not isinstance(iterable, list):
            raise BruhError(f"for-in expects a list, got {stringify(iterable)}", line)
        self.loop_depth += 1
        try:
            for item in iterable:
                env = self._current_env()
                env.define(name, item)
                try:
                    self.exec_block_body(body, line)
                except BreakSignal:
                    break
                except ContinueSignal:
                    continue
        finally:
            self.loop_depth -= 1
        return None

    def exec_return(self, stmt):
        _, expr, line = stmt
        if self.call_depth == 0:
            raise BruhError("'return' outside of a function", line)
        value = self.eval_expr(expr) if expr is not None else None
        raise ReturnSignal(value)

    def exec_break(self, stmt):
        line = stmt[2]
        if self.loop_depth == 0:
            raise BruhError("'break' outside of a loop", line)
        raise BreakSignal(line)

    def exec_continue(self, stmt):
        line = stmt[2]
        if self.loop_depth == 0:
            raise BruhError("'continue' outside of a loop", line)
        raise ContinueSignal(line)

    def exec_try(self, stmt):
        _, body, fallback_expr, line = stmt
        try:
            self.exec_block_body(body, line)
            return None
        except BruhError as exc:
            env = self._current_env()
            env.define("err", str(exc))
            if fallback_expr[0] == "block":
                return self.exec_block_body(fallback_expr[1], line)
            return self.eval_expr(fallback_expr)
        except (BreakSignal, ContinueSignal):
            raise

    def exec_block_body(self, body, line):
        saved = self._env
        env = Env(saved)
        self._env = env
        try:
            result = None
            for stmt in body:
                result = self.exec_stmt(stmt)
            return result
        finally:
            self._env = saved

    def _current_env(self):
        return getattr(self, "_env", self.globals)

    # -- expression evaluation ---------------------------------------------
    def eval_expr(self, node):
        method = getattr(self, f"eval_{node[0]}", None)
        if method is None:
            raise BruhError(f"unknown expression {node[0]!r}", node[-1])
        return method(node)

    def eval_num(self, node):
        return node[1]

    def eval_str(self, node):
        return node[1]

    def eval_bool(self, node):
        return node[1]

    def eval_null(self, node):
        return None

    def eval_var(self, node):
        return self._current_env().get(node[1], node[2])

    def eval_list(self, node):
        return [self.eval_expr(e) for e in node[1]]

    def eval_map(self, node):
        return {key: self.eval_expr(val) for key, val in node[1]}

    def eval_un(self, node):
        _, op, expr, line = node
        value = self.eval_expr(expr)
        if op == "-":
            if not isinstance(value, (int, float)):
                raise BruhError(f"unary '-' expects a number, got {stringify(value)}", line)
            return -value
        if op == "not":
            return not truthy(value)
        raise BruhError(f"unknown unary operator {op!r}", line)

    def eval_bin(self, node):
        _, op, left_expr, right_expr, line = node

        # and/or short-circuit: the right side is only evaluated when
        # the left side does not already determine the result.
        if op == "and":
            left = self.eval_expr(left_expr)
            return self.eval_expr(right_expr) if truthy(left) else left
        if op == "or":
            left = self.eval_expr(left_expr)
            return left if truthy(left) else self.eval_expr(right_expr)

        left = self.eval_expr(left_expr)
        right = self.eval_expr(right_expr)

        if op == "==":
            return left == right
        if op == "!=":
            return left != right
        if op in ("<", "<=", ">", ">="):
            if isinstance(left, (int, float)) and isinstance(right, (int, float)):
                pass
            elif isinstance(left, str) and isinstance(right, str):
                pass
            else:
                raise BruhError(
                    f"comparison {op!r} needs two numbers or two strings, "
                    f"got {stringify(left)} and {stringify(right)}", line)
            return {"<": left < right, "<=": left <= right,
                    ">": left > right, ">=": left >= right}[op]

        if op == "+":
            if isinstance(left, str) or isinstance(right, str):
                if isinstance(left, (int, float)) and not isinstance(left, bool) and isinstance(right, str) \
                        or isinstance(left, str) and isinstance(right, (int, float)) and not isinstance(right, bool):
                    raise BruhError(
                        "use str() to convert numbers before concatenating with +", line)
                return stringify(left) + stringify(right)
            if isinstance(left, list) and isinstance(right, list):
                return left + right
            if isinstance(left, (int, float)) and isinstance(right, (int, float)) \
                    and not isinstance(left, bool) and not isinstance(right, bool):
                return left + right
            raise BruhError(f"cannot add {stringify(left)} and {stringify(right)}", line)

        if op in ("-", "*", "/", "%"):
            for operand in (left, right):
                if not isinstance(operand, (int, float)) or isinstance(operand, bool):
                    raise BruhError(
                        f"operator {op!r} expects numbers, got {stringify(operand)}", line)
            if op == "-":
                return left - right
            if op == "*":
                return left * right
            if right == 0:
                raise BruhError("division by zero", line)
            if op == "/":
                return left / right
            return left % right

        raise BruhError(f"unknown operator {op!r}", line)

    def eval_index(self, node):
        _, obj_expr, idx_expr, line = node
        obj = self.eval_expr(obj_expr)
        idx = self.eval_expr(idx_expr)
        return self._read_index(obj, idx, line)

    def eval_call(self, node):
        _, name, arg_exprs, line = node
        args = [self.eval_expr(a) for a in arg_exprs]

        if name in self.builtins:
            return self.builtins[name](args, line)

        if name in self.granted_capabilities:
            capability = self.capability_registry[name]
            self._audit("capability_call", name, line)
            try:
                return capability(args, line)
            except BruhError:
                raise
            except Exception as exc:  # capability crashed -> clean Bruh error
                raise BruhError(f"capability {name!r} failed: {exc}", line) from exc

        fn = self._lookup_function(name, line)
        if fn is not None:
            return self.call_function(fn, args, line)

        raise BruhError(f"unknown function or capability {name!r}", line)

    def _lookup_function(self, name, line):
        env = self._current_env()
        while env is not None:
            value = env.vars.get(name)
            if isinstance(value, BruhFunction):
                return value
            env = env.parent
        return None

    def call_function(self, fn, args, line):
        if len(args) != len(fn.params):
            raise BruhError(
                f"{fn.name}() takes {len(fn.params)} arguments, got {len(args)}", fn.line)
        env = Env(fn.closure)
        for param, value in zip(fn.params, args):
            env.define(param, value)
        saved = self._env
        self._env = env
        self.call_depth += 1
        try:
            for stmt in fn.body:
                try:
                    self.exec_stmt(stmt)
                except ReturnSignal as ret:
                    return ret.value
                except (BreakSignal, ContinueSignal) as sig:
                    # A jump cannot cross a function boundary, even when the
                    # function was called from inside a loop.
                    word = "break" if isinstance(sig, BreakSignal) else "continue"
                    raise BruhError(
                        f"'{word}' cannot escape function {fn.name!r}", sig.line)
            return None
        finally:
            self.call_depth -= 1
            self._env = saved


def truthy(value):
    if value is None or value is False:
        return False
    if value is True:
        return True
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value != ""
    if isinstance(value, list):
        return len(value) > 0
    if isinstance(value, dict):
        return len(value) > 0
    return True


def run_source(source, capability_registry=None):
    """Convenience: parse + run Bruh source, return the interpreter."""
    interp = Interpreter(capability_registry)
    interp.run_source(source)
    return interp