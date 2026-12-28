"""Differential harness: Python oracle vs native bruh.exe (queue 15).

The Python implementation is the behavioral oracle for the migration
(docs/native-spec.md, oracle rule). For every fixture this script runs
the program three ways - once through the Python Interpreter, once
through the native bruh.exe AST engine, and once through the native
bytecode VM tier (--vm) - and requires all three outputs to be
byte-identical.

Python appears here only as test tooling, never in the production
chain. Usage:

    python native/run_differential.py [--exe PATH]
"""

import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

FIXTURES = [
    os.path.join(ROOT, "tests", "conformance", "fixtures", "arithmetic.bru"),
    os.path.join(ROOT, "tests", "conformance", "fixtures", "strings.bru"),
    os.path.join(ROOT, "tests", "conformance", "fixtures", "map_literal.bru"),
    os.path.join(ROOT, "tests", "conformance", "fixtures", "lists.bru"),
    os.path.join(ROOT, "tests", "conformance", "fixtures", "list_index_assign.bru"),
    os.path.join(ROOT, "tests", "conformance", "fixtures", "loops.bru"),
    os.path.join(ROOT, "tests", "conformance", "fixtures", "break_stmt.bru"),
    os.path.join(ROOT, "tests", "conformance", "fixtures", "for_loop.bru"),
    os.path.join(ROOT, "tests", "conformance", "fixtures", "recursion.bru"),
    os.path.join(ROOT, "tests", "conformance", "fixtures", "scope.bru"),
    os.path.join(ROOT, "tests", "conformance", "fixtures", "truthiness.bru"),
    os.path.join(ROOT, "tests", "conformance", "fixtures", "truthiness_empty_list.bru"),
    # Error-path fixtures: both sides must fail with identical
    # "Error: line N: <message>" text (host BruhError line prefixes).
    os.path.join(ROOT, "tests", "conformance", "fixtures", "error_division_by_zero.bru"),
    os.path.join(ROOT, "tests", "conformance", "fixtures", "error_index_out_of_range.bru"),
    os.path.join(ROOT, "tests", "conformance", "fixtures", "error_str_num_concat.bru"),
    # Builtin-error fixtures: valid now that error() is ported natively.
    os.path.join(ROOT, "tests", "conformance", "fixtures", "short_circuit.bru"),
    os.path.join(ROOT, "tests", "conformance", "fixtures", "try_fallback.bru"),
    os.path.join(ROOT, "tests", "conformance", "fixtures", "error_builtin.bru"),
    os.path.join(ROOT, "native", "fixtures", "stage2_representation.bru"),
]


def default_exe():
    return os.path.join(ROOT, "native", "bruh", "target", "release", "bruh.exe")


def host_run(path):
    """Run a fixture through the Python oracle. Returns (status, text).

    status is 'ok' when the program ran, or 'error' with the exception
    text when the host raised. The oracle's own stdout echo is captured
    so only this harness's report reaches the console.
    """
    import contextlib
    import io as _io

    from bruh.interpreter import Interpreter, BruhError

    source = open(path, encoding="utf-8").read()
    interp = Interpreter()
    try:
        with contextlib.redirect_stdout(_io.StringIO()):
            interp.run_source(source)
    except BruhError as exc:  # oracle-side failure
        return "error", "Error: %s" % exc
    return "ok", "\n".join(interp.output)


def native_run(exe, path, vm=False):
    """Run a fixture through bruh.exe. Returns (status, text).

    vm=True selects the bytecode VM tier (--vm); the default exercises
    the AST-walking engine.
    """
    argv = [exe]
    if vm:
        argv.append("--vm")
    argv.append(path)
    proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8")
    if proc.returncode == 0:
        return "ok", proc.stdout.strip("\n")
    return "error", (proc.stderr or proc.stdout).strip()


def main():
    exe = default_exe()
    if "--exe" in sys.argv:
        exe = sys.argv[sys.argv.index("--exe") + 1]
    if not os.path.exists(exe):
        print("FAIL: native engine not built at %s" % exe)
        print("      build it with: cargo build --release (in native/bruh)")
        return 1

    failures = 0
    for path in FIXTURES:
        name = os.path.relpath(path, ROOT).replace(os.sep, "/")
        host_status, host_text = host_run(path)
        ast_status, ast_text = native_run(exe, path)
        vm_status, vm_text = native_run(exe, path, vm=True)
        # Error fixtures pass when all three engines fail with identical
        # status and text; success fixtures require all three to succeed.
        if host_status == ast_status == vm_status and host_text == ast_text == vm_text:
            print("PASS  %s" % name)
        else:
            failures += 1
            print("FAIL  %s" % name)
            print("  host status=%s output=%r" % (host_status, host_text))
            print("  ast  status=%s output=%r" % (ast_status, ast_text))
            print("  vm   status=%s output=%r" % (vm_status, vm_text))

    total = len(FIXTURES)
    print("%d/%d fixtures byte-identical across host/ast/vm" % (total - failures, total))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())