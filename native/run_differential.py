"""Differential harness: Python oracle vs native bruh.exe (queue 15).

The Python implementation is the behavioral oracle for the migration
(docs/native-spec.md, oracle rule). For every fixture this script runs
the program three ways - once through the Python Interpreter, once
through the native bruh.exe AST engine, and once through the native
bytecode VM tier (--vm) - and requires all three outputs to be
identical in exit status, stdout and stderr after platform newline
conversion. It then runs the VM tier twice more with execution
snapshots enabled (--snapshot-out/--snapshot-each, IR-3) and requires
the two JSONL snapshot files to be byte-identical: the deterministic
replay/evidence contract from docs/native-spec.md.

Python appears here only as test tooling, never in the production
chain. Usage:

    python native/run_differential.py [--exe PATH]
    python native/run_differential.py [--exe PATH] --trace-report

The optional report measures evidence size across three sampling
intervals. It emits one JSON line per interval for use by agents.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# `use` fixtures resolve relative import paths against the process
# working directory (host: base_dir='.'; native: base_dir="."). Every
# FIXTURES entry below is an absolute path, so pinning the cwd here
# makes host, AST and VM tiers (and snapshot/trace subprocesses, which
# inherit it) agree on import resolution without per-fixture cwd logic.
FIXTURE_DIR = os.path.join(ROOT, "native", "fixtures")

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
    # These diverge in bruh0, but already agree across both native tiers.
    *[os.path.join(ROOT, "tests", "conformance", "fixtures", "divergent", name + ".bru")
      for name in ("escaping_closure", "error_arity_mismatch", "error_unknown_function",
                   "error_undefined_var", "host_only_sort_range")],
    # Queue-16 parity fixtures: host-vs-native comparisons, equality and
    # float rendering pinned probe-by-probe before these landed.
    os.path.join(ROOT, "native", "fixtures", "comparison_semantics.bru"),
    os.path.join(ROOT, "native", "fixtures", "float_rendering.bru"),
    os.path.join(ROOT, "native", "fixtures", "error_compare_mixed.bru"),
    # Queue-16 increment 2: describe()/audit() self-introspection pinned
    # probe-first (json.dumps shape, dedup, dead-branch exclusion, arity).
    os.path.join(ROOT, "native", "fixtures", "describe_semantics.bru"),
    os.path.join(ROOT, "native", "fixtures", "error_describe_arity.bru"),
    # Queue-17 increment 3: agent/goal/intent registration state and the
    # AU-1 capability safety gate, host-pinned before landing.
    os.path.join(ROOT, "native", "fixtures", "agent_state.bru"),
    os.path.join(ROOT, "native", "fixtures", "capability_denied.bru"),
    os.path.join(ROOT, "native", "fixtures", "capability_audit.bru"),
    # Queue-19 follow-up: native `use` support. use_main.bru exercises
    # a relative import, functions/variables from the imported file, and
    # a nested import that proves base-directory re-basing. Load-failure
    # cases are intentionally NOT fixtures: the host embeds Python OSError
    # text and native embeds Rust io::Error text (documented divergence).
    os.path.join(ROOT, "native", "fixtures", "use_main.bru"),
    # Peer review fix 8: exact arbitrary-precision integers. Values past
    # f64/i64 precision; all three tiers must agree digit for digit.
    os.path.join(ROOT, "native", "fixtures", "bigint.bru"),
]


def default_exe():
    return os.path.join(ROOT, "native", "bruh", "target", "release",
                        "bruh.exe" if os.name == "nt" else "bruh")


def host_run(path):
    """Capture all output, including blank lines and output before a trap."""
    import contextlib
    import io
    from bruh.interpreter import Interpreter, BruhError

    source = Path(path).read_text(encoding="utf-8")
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            Interpreter().run_source(source)
    except BruhError as exc:
        return 1, buf.getvalue(), "Error: %s\n" % exc
    return 0, buf.getvalue(), ""


def native_run(exe, path, vm=False, flags=()):
    argv = [exe] + (["--vm"] if vm else []) + list(flags) + [path]
    proc = subprocess.run(argv, capture_output=True, encoding="utf-8", timeout=15)
    return proc.returncode, proc.stdout, proc.stderr


def snapshot_deterministic(exe, path, expected, each=1):
    """Snapshotting must preserve behavior and emit reproducible evidence."""
    blobs = []
    with tempfile.TemporaryDirectory() as tmp:
        for tag in ("a", "b"):
            trace = Path(tmp) / (tag + ".jsonl")
            flags = ["--snapshot-out", str(trace), "--snapshot-each", str(each)]
            if native_run(exe, path, vm=True, flags=flags) != expected:
                return False
            blobs.append(trace.read_bytes())
    return bool(blobs[0]) and blobs[0] == blobs[1]


def trace_report(exe):
    """Compare evidence costs on identical fixtures, including failing runs."""
    baseline = [(path, native_run(exe, path, vm=True)) for path in FIXTURES]
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "cost.jsonl"
        for each in (1, 3, 10):
            samples = size = ticks = end_only = failed = 0
            for path, expected in baseline:
                flags = ["--snapshot-out", str(trace), "--snapshot-each", str(each)]
                actual = native_run(exe, path, vm=True, flags=flags)
                if actual != expected or actual[0] not in (0, 1):
                    raise RuntimeError("recording changed execution for " + path)
                lines = trace.read_bytes().splitlines()
                end = json.loads(lines[-1])
                count = len(lines) - 1
                if (end["end"] != 2 or end["each"] != each
                        or count != end["ticks"] // each
                        or (end["error"] is None) != (actual[0] == 0)):
                    raise RuntimeError("inconsistent end record for " + path)
                replay = subprocess.run([exe, "verify", path, trace], capture_output=True,
                                        encoding="utf-8", timeout=15)
                matched = (replay.stdout.startswith("trace matched: ") if actual[0] == 0
                           else replay.stderr.startswith("trace matched, execution failed: "))
                if replay.returncode != actual[0] or not matched:
                    raise RuntimeError("replay disagrees for " + path)
                size += trace.stat().st_size
                ticks += end["ticks"]
                samples += count
                end_only += count == 0
                failed += actual[0] == 1
            print(json.dumps(dict(each=each, runs=len(baseline), failed_runs=failed,
                                  dispatches=ticks, samples=samples, end_only=end_only,
                                  trace_bytes=size), sort_keys=True))
    return 0


def main():
    exe = default_exe()
    if "--exe" in sys.argv:
        exe = sys.argv[sys.argv.index("--exe") + 1]
    if not os.path.exists(exe):
        print("FAIL: native engine not built at %s" % exe)
        print("      build it with: cargo build --release (in native/bruh)")
        return 1

    # Pin the working directory so `use` fixtures resolve their relative
    # imports identically in every tier: host_run is in-process (its base
    # dir is '.'), and all native subprocesses inherit this cwd. Every
    # FIXTURES path is absolute, so file reads are unaffected.
    os.chdir(FIXTURE_DIR)

    if "--trace-report" in sys.argv:
        return trace_report(exe)

    failures = 0
    for path in FIXTURES:
        name = os.path.relpath(path, ROOT).replace(os.sep, "/")
        host = host_run(path)
        ast = native_run(exe, path)
        vm = native_run(exe, path, vm=True)
        snap_ok = snapshot_deterministic(exe, path, vm)
        if host == ast == vm and snap_ok:
            print("PASS  %s" % name)
        else:
            failures += 1
            print("FAIL  %s" % name)
            for tier, result in (("host", host), ("ast", ast), ("vm", vm)):
                print("  %s (exit, stdout, stderr) = %r" % (tier, result))
            print("  snapshots deterministic and behavior preserved: %s" % snap_ok)

    total = len(FIXTURES)
    print("%d/%d fixtures matched across host/ast/vm, snapshots deterministic"
          % (total - failures, total))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())