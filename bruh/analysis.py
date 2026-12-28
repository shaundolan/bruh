"""Source-only inspection for Bruh programs (queue item 03).

`inspect_source(source)` parses a program and reports what it declares and
what it would touch, without executing a single statement. The interpreter's
`describe()` remains a live snapshot of a running interpreter; this module
answers the earlier question "what is this program going to do to my
machine?" before anything runs.

Design rules (from the post-v0.3 brief):

- Nothing is executed and no capability is touched: `use` paths are listed
  as written, not opened, unless a host explicitly supplies a `resolver`
  for a second pass.
- Unknown call targets are marked `"unknown"`. Purity is never inferred
  from a missing declaration.
- Declarations that live under conditional or loop control are flagged
  `guarded`, because whether they run depends on runtime values.
- Capability knowledge is split three ways: `declared_capabilities`
  (granted in source), the capability subset of `calls` (potentially used
  at runtime), and the audit trail after execution (actually observed).
"""

import os

from .parser import ParseError, parse

#: Names the interpreter installs unconditionally. Kept in sync with
#: Interpreter._install_builtins; used only to classify call targets, so a
#: mismatch shows up as an "unknown" call, never as wrong behavior.
BUILTIN_NAMES = frozenset({
    "print", "len", "str", "num", "keys", "map", "filter", "reduce",
    "sort", "range", "error", "describe", "audit",
})


class _Scope:
    """Minimal lexical scope for unresolved-reference tracking."""

    def __init__(self, parent=None):
        self.parent = parent
        self.names = set()

    def define(self, name):
        self.names.add(name)

    def has(self, name):
        scope = self
        while scope is not None:
            if name in scope.names:
                return True
            scope = scope.parent
        return False


def inspect_source(source, base_dir=None, resolve_modules=False, resolver=None):
    """Inspect Bruh source without executing it.

    Returns a JSON-serializable inventory: agents, intents, functions,
    goals, declared capabilities, imported paths, top-level actions, calls
    (classified builtin/capability/function/unknown), guarded declarations
    and unresolved variable references. Every entry carries a 1-based line.

    `base_dir` anchors relative import paths (the CLI and `run` use the
    file's directory). By default `use` paths are only listed, never opened.
    Pass `resolve_modules=True` together with a host `resolver` callable
    `resolver(abs_path) -> str | None` returning module source, to trace
    imports as a second pass; module origin and the active import stack are
    tracked and cycles are reported with their full path chain.

    Raises ParseError (with line) on malformed source; interpreter state is
    never created or modified.
    """
    analyzer = _Analyzer(base_dir=base_dir, resolver=resolver,
                         resolve_modules=resolve_modules)
    return analyzer.analyze(source, origin=("<source>" if base_dir is None
                                            else base_dir))


class _Analyzer:
    def __init__(self, base_dir=None, resolver=None, resolve_modules=False):
        self.base_dir = base_dir
        self.resolver = resolver
        self.resolve_modules = resolve_modules
        # collected inventory
        self.agents = []
        self.intents = []
        self.functions = []          # declaration records, in file order
        self.goals = []
        self.declared_capabilities = []
        self.imports = []            # as written; not opened by default
        self.top_level_actions = []
        self.calls = []
        self.guarded = []            # declarations under control flow
        self.unresolved = []
        self.modules = []
        self.cycles = []
        self._function_names = set()
        self._capability_names = set()
        self._unresolved_seen = set()

    # -- entry point ---------------------------------------------------

    def analyze(self, source, origin):
        program = parse(source)
        stmts = program[1]
        # Pass 1: every declaration, wherever it sits, so call classification
        # does not depend on file order. Targets reflect names declared in
        # this file; sequential binding is a runtime concern.
        self._collect_declarations(stmts, guarded_by=None)
        # Pass 2: behavior - calls, scopes, top-level actions.
        scope = _Scope()
        for name in BUILTIN_NAMES:
            scope.define(name)
        scope.names |= self._function_names
        scope.names |= self._capability_names
        self._walk(stmts, scope, guarded_by=None, top_level=True)
        report = {
            "language": "bruh",
            "origin": origin,
            "agents": self.agents,
            "intents": self.intents,
            "functions": self.functions,
            "goals": self.goals,
            "declared_capabilities": self.declared_capabilities,
            "imports": self.imports,
            "top_level_actions": self.top_level_actions,
            "calls": self.calls,
            "guarded_declarations": self.guarded,
            "unresolved_references": self.unresolved,
            "modules": self.modules,
            "cycles": self.cycles,
        }
        if self.resolve_modules and self.resolver is not None:
            self._second_pass(report)
        elif self.resolve_modules:
            report["module_note"] = (
                "resolve_modules requested without a host resolver; "
                "imports were listed but not opened")
        return report

    # -- pass 1: declarations ------------------------------------------

    def _collect_declarations(self, stmts, guarded_by):
        for stmt in stmts:
            kind = stmt[0]
            line = stmt[-1]
            if kind == "fn":
                _, name, params, body, ln = stmt
                record = {"name": name, "params": list(params), "line": ln,
                          "guarded": guarded_by is not None}
                self.functions.append(record)
                self._function_names.add(name)
                if guarded_by is not None:
                    self.guarded.append({"kind": "function", "name": name,
                                         "line": ln, "guard": guarded_by})
                self._collect_declarations(body, guarded_by)
            elif kind == "agent":
                _, name, body, ln = stmt
                self.agents.append({"name": name, "line": ln,
                                    "guarded": guarded_by is not None})
                self._collect_declarations(body, guarded_by)
            elif kind == "goal":
                _, name, body, ln = stmt
                self.goals.append({"name": name, "line": ln,
                                   "guarded": guarded_by is not None})
                if guarded_by is not None:
                    self.guarded.append({"kind": "goal", "name": name,
                                         "line": ln, "guard": guarded_by})
                self._collect_declarations(body, guarded_by)
            elif kind == "capability":
                _, name, ln = stmt
                self.declared_capabilities.append({"name": name, "line": ln})
                self._capability_names.add(name)
            elif kind == "intent":
                _, text, ln = stmt
                self.intents.append({"text": text, "line": ln,
                                     "guarded": guarded_by is not None})
            elif kind == "if":
                _, cond, then_body, else_body, ln = stmt
                self._collect_declarations(then_body, "if")
                if else_body is not None:
                    self._collect_declarations(else_body[1], "if-else")
            elif kind == "while":
                _, cond, body, ln = stmt
                self._collect_declarations(body, "while")
            elif kind == "for":
                _, name, it, body, ln = stmt
                self._collect_declarations(body, "for")
            elif kind == "try":
                _, body, fallback, ln = stmt
                self._collect_declarations(body, "try")
                # Only a real block carries declarations; an expression
                # fallback (e.g. 'fallback 42' or 'fallback helper(x)')
                # declares nothing - its calls are collected in pass 2.
                if isinstance(fallback, tuple) and fallback[0] == "block":
                    self._collect_declarations(fallback[1], "try-fallback")

    # -- pass 2: behavior ------------------------------------------------

    def _walk(self, stmts, scope, guarded_by, top_level):
        for stmt in stmts:
            kind = stmt[0]
            line = stmt[-1]
            if kind == "let":
                _, name, expr, ln = stmt
                self._walk_expr(expr, scope, top_level)
                scope.define(name)
            elif kind == "assign":
                _, name, expr, ln = stmt
                self._walk_expr(expr, scope, top_level)
                scope.define(name)
            elif kind == "assign_index":
                _, name, index_exprs, expr, ln = stmt
                for idx_expr in index_exprs:
                    self._walk_expr(idx_expr, scope, top_level)
                self._walk_expr(expr, scope, top_level)
                scope.define(name)
            elif kind == "fn":
                _, name, params, body, ln = stmt
                inner = _Scope(scope)
                for param in params:
                    inner.define(param)
                self._walk(body, inner, guarded_by, top_level=False)
            elif kind == "agent":
                _, name, body, ln = stmt
                # Agent bodies execute immediately at load (the runtime
                # runs them), so their calls belong in top-level actions;
                # function and goal bodies stay deferred.
                self._walk(body, scope, guarded_by, top_level)
            elif kind == "goal":
                _, name, body, ln = stmt
                inner = _Scope(scope)
                self._walk(body, inner, guarded_by, top_level=False)
            elif kind == "capability":
                _, name, ln = stmt
            elif kind == "intent":
                _, text, ln = stmt
            elif kind == "use":
                _, path, ln = stmt
                self.imports.append({"path": path, "line": ln})
            elif kind == "try":
                _, body, fallback, ln = stmt
                inner = _Scope(scope)
                inner.define("err")
                self._walk(body, inner, guarded_by, top_level)
                # The runtime binds 'err' in the fallback scope too. Check
                # the block tag: expression tuples are values, not
                # statement lists, and 'try { } fallback 42' is legal.
                fallback_scope = _Scope(scope)
                fallback_scope.define("err")
                if isinstance(fallback, tuple) and fallback[0] == "block":
                    self._walk(fallback[1], fallback_scope, guarded_by,
                               top_level)
                else:
                    self._walk_expr(fallback, fallback_scope, top_level)
            elif kind == "if":
                _, cond, then_body, else_body, ln = stmt
                self._walk_expr(cond, scope, top_level)
                self._walk(then_body, _Scope(scope), guarded_by or "if",
                           top_level)
                if else_body is not None:
                    self._walk(else_body[1], _Scope(scope),
                               guarded_by or "if-else", top_level)
            elif kind == "while":
                _, cond, body, ln = stmt
                self._walk_expr(cond, scope, top_level)
                self._walk(body, _Scope(scope), guarded_by or "while",
                           top_level)
            elif kind == "for":
                _, name, it, body, ln = stmt
                self._walk_expr(it, scope, top_level)
                inner = _Scope(scope)
                inner.define(name)
                self._walk(body, inner, guarded_by or "for", top_level)
            elif kind == "return":
                _, expr, ln = stmt
                if expr is not None:
                    self._walk_expr(expr, scope, top_level)
            elif kind == "expr":
                self._walk_expr(stmt[1], scope, top_level)
            # "break"/"continue"/"block" carry no expressions

    def _walk_expr(self, node, scope, top_level):
        kind = node[0]
        if kind == "call":
            _, name, args, ln = node
            target = self._classify(name)
            self.calls.append({"name": name, "line": ln, "target": target})
            if top_level:
                self.top_level_actions.append({"kind": "call", "name": name,
                                               "line": ln})
            for arg in args:
                self._walk_expr(arg, scope, top_level)
        elif kind == "var":
            _, name, ln = node
            if not scope.has(name):
                if name not in self._unresolved_seen:
                    self._unresolved_seen.add(name)
                    self.unresolved.append({"name": name, "line": ln})
        elif kind == "index":
            _, obj, idx, ln = node
            self._walk_expr(obj, scope, top_level)
            self._walk_expr(idx, scope, top_level)
        elif kind == "list":
            _, elems, ln = node
            for elem in elems:
                self._walk_expr(elem, scope, top_level)
        elif kind == "map":
            _, pairs, ln = node
            for _, value in pairs:
                self._walk_expr(value, scope, top_level)
        elif kind == "un":
            self._walk_expr(node[2], scope, top_level)
        elif kind == "bin":
            self._walk_expr(node[2], scope, top_level)
            self._walk_expr(node[3], scope, top_level)
        # literals (num/str/bool/null) carry nothing

    def _classify(self, name):
        if name in BUILTIN_NAMES:
            return "builtin"
        if name in self._capability_names:
            return "capability"
        if name in self._function_names:
            return "function"
        return "unknown"

    # -- optional second pass: module resolution -------------------------

    def _second_pass(self, report):
        """Trace `use` paths through the host resolver (item 03).

        Imports stay unopened unless the host supplies a resolver. Each
        module is analyzed once (single file, no nested second pass); this
        traversal owns the import stack and reports cycles with their full
        path chain. Functions found anywhere in the import graph let this
        file reclassify otherwise-unknown calls as "imported".
        """
        origin_dir = os.path.abspath(self.base_dir) if self.base_dir \
            else os.getcwd()
        seen = {}  # abs_path -> module report; guards diamond re-analysis

        def visit(dir_path, rel_path, line, chain):
            # dir_path is a directory: the importing module's base_dir
            abs_path = os.path.normpath(os.path.join(dir_path, rel_path))
            if abs_path in chain:
                # active import stack: report the cycle with its path chain
                self.cycles.append({"path_chain": chain + [abs_path],
                                    "imported_at": line})
                return
            if abs_path in seen:
                return
            try:
                module_source = self.resolver(abs_path)
            except Exception as exc:  # a broken resolver is a diagnostic
                self.modules.append({"path": abs_path, "imported_at": line,
                                     "error": f"resolver failed: {exc}"})
                return
            if module_source is None:
                self.modules.append({"path": abs_path, "imported_at": line,
                                     "error": "resolver returned no source"})
                return
            try:
                sub_report = _Analyzer(resolver=self.resolver,
                                       resolve_modules=False).analyze(
                    module_source, origin=abs_path)
            except ParseError as exc:
                self.modules.append({"path": abs_path, "imported_at": line,
                                     "error": f"line {exc.line}: "
                                              f"{exc.message}"})
                return
            seen[abs_path] = sub_report
            self.modules.append({
                "path": abs_path,
                "imported_at": line,
                "goals": sub_report["goals"],
                "functions": sub_report["functions"],
                "imports": sub_report["imports"],
                "declared_capabilities": sub_report["declared_capabilities"],
            })
            for imp in sub_report["imports"]:
                # the imported module resolves relative to its own directory
                visit(os.path.dirname(abs_path), imp["path"], imp["line"],
                      chain + [abs_path])

        for imp in self.imports:
            visit(origin_dir, imp["path"], imp["line"], [])
        imported_function_names = {fn["name"] for rep in seen.values()
                                   for fn in rep["functions"]}
        # reclassify unknown calls whose names came from imported modules
        for call in self.calls:
            if call["target"] == "unknown" and \
                    call["name"] in imported_function_names:
                call["target"] = "imported"
        # unresolved entries for imported names are no longer unresolved
        report["unresolved_references"] = [
            ref for ref in report["unresolved_references"]
            if ref["name"] not in imported_function_names
        ]
        report["cycles"] = self.cycles