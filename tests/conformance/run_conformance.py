#!/usr/bin/env python3
"""Conformance runner: one set of shared fixtures, two engines.

Every fixture in manifest.json is run twice:

  * host  — the Python implementation (bruh.interpreter.Interpreter v0.3)
  * bruh0 — the self-hosted engine (selfhost/bruh0.bru) driven through
            run_bruh0_status(), where the status ('done'/'error') comes
            from bru_run's actual return value, never from printed text.

Expectations are stored PER ENGINE because the two engines sometimes word
their error messages differently even when the behavior is the same.
Fixtures marked agreement "same" are additionally cross-checked: after
normalization (strip leading "Error: " and "line <n>: " prefixes, which
carry engine-internal line numbers) both engines must produce identical
observations. Fixtures marked "divergent" pin each engine separately so
an accidental change on either side fails the run, and must carry a note
explaining the difference in one or two lines.

Zero dependencies. Usage:

    python tests/conformance/run_conformance.py

Exits nonzero if any fixture observation disagrees with the manifest.
"""

import contextlib
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _p in (ROOT, os.path.join(ROOT, "selfhost")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from bruh import Interpreter, default_registry  # noqa: E402
import run as selfhost_run  # noqa: E402

_ERROR_PREFIX = re.compile(r"^(?:Error:\s*)?(?:line \d+:\s*)?")


def normalize(message):
    """Strip engine-internal error decorations (leading 'Error: ' and
    'line <n>: ' prefixes). bruh0 line numbers refer to bruh0.bru itself
    and are meaningless per fixture, so they must not be compared."""
    current = message.strip()
    previous = None
    while previous != current:
        previous = current
        current = _ERROR_PREFIX.sub("", current).strip()
    return current


def run_on_host(source):
    """Run source on a fresh host interpreter. Any exception is an
    observation ('error' + normalized message), not a runner failure."""
    buf = io.StringIO()
    interp = Interpreter(default_registry())
    try:
        with contextlib.redirect_stdout(buf):
            interp.run_source(source)
        return "done", "\n".join(interp.output)
    except Exception as exc:
        return "error", normalize(str(exc))


def run_on_bruh0(source, interp):
    """Run source on the shared bruh0 interpreter via run_bruh0_status.
    A Python-level exception here is a genuine runner failure — bruh0 is
    supposed to catch bruh-level errors inside bru_run itself."""
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            status, output = selfhost_run.run_bruh0_status(source, interp)
    except Exception as exc:
        raise RuntimeError(
            "bruh0 raised a Python-level exception: %r" % (exc,)) from exc
    return status, normalize(output)


def check_fixture(fx, host_result, bruh0_result):
    """Compare both engine observations against the manifest for one
    fixture. Returns a list of problem strings (empty = pass)."""
    problems = []
    observations = {"host": host_result, "bruh0": bruh0_result}
    for engine, (status, text) in observations.items():
        expected = fx[engine]
        if expected["status"] != status:
            problems.append(
                "%s status: expected %r, got %r"
                % (engine, expected["status"], status))
            continue
        if status == "done":
            if "output" in expected and text != expected["output"]:
                problems.append(
                    "%s output: expected %r, got %r"
                    % (engine, expected["output"], text))
        else:
            key = "error_contains" if engine == "host" else "output_contains"
            if key in expected and expected[key] not in text:
                problems.append(
                    "%s error: expected it to contain %r, got %r"
                    % (engine, expected[key], text))
    if fx["agreement"] == "same":
        if host_result[0] != bruh0_result[0]:
            problems.append(
                "agreement 'same' but statuses differ: host=%r bruh0=%r"
                % (host_result[0], bruh0_result[0]))
        elif host_result[0] == "done" and host_result[1] != bruh0_result[1]:
            problems.append(
                "agreement 'same' but outputs differ: host=%r bruh0=%r"
                % (host_result[0], bruh0_result))
        elif host_result[0] == "error" and host_result[1] != bruh0_result[1]:
            problems.append(
                "agreement 'same' but normalized errors differ: "
                "host=%r bruh0=%r" % (host_result[1], bruh0_result[1]))
    else:
        if not (fx.get("note") or "").strip():
            problems.append("divergent fixture must carry an explanatory note")
    return problems


def main():
    with open(os.path.join(HERE, "manifest.json"), encoding="utf-8") as fh:
        manifest = json.load(fh)

    shared_interp = selfhost_run.make_selfhosted()
    failures = 0
    counts = {"same": 0, "divergent": 0}
    areas = set()

    print("conformance: %d fixtures, engines: host (v0.3) vs bruh0 (selfhost)"
          % len(manifest["fixtures"]))
    print("=" * 72)

    for fx in manifest["fixtures"]:
        path = os.path.join(HERE, fx["file"].replace("/", os.sep))
        try:
            with open(path, encoding="utf-8") as fh:
                source = fh.read()
        except OSError as exc:
            print("FAIL %-24s cannot read fixture: %s" % (fx["name"], exc))
            failures += 1
            continue
        host_result = run_on_host(source)
        bruh0_result = run_on_bruh0(source, shared_interp)
        problems = check_fixture(fx, host_result, bruh0_result)
        if problems:
            failures += 1
            print("FAIL %-24s [%s]" % (fx["name"], fx["area"]))
            for problem in problems:
                print("     - %s" % problem)
        else:
            counts[fx["agreement"]] += 1
            areas.add(fx["area"])
            print("PASS %-24s [%s, %s]"
                  % (fx["name"], fx["area"], fx["agreement"]))

    print("=" * 72)
    print("summary: %d/%d fixtures pass "
          "(%d same, %d divergent)"
          % (len(manifest["fixtures"]) - failures,
             len(manifest["fixtures"]),
             counts["same"], counts["divergent"]))
    print("areas covered: %s" % ", ".join(sorted(areas)))
    print()
    print("host-only features (tracked, not required on bruh0):")
    for feature in manifest["host_only_features"]:
        print("  - %s" % feature)
    print("bruh0-only features (tracked, not required on host):")
    for feature in manifest["bruh0_only_features"]:
        print("  - %s" % feature)

    if failures:
        print("\nRESULT: %d fixture(s) disagree with the manifest." % failures)
        return 1
    print("\nRESULT: all fixtures conform on both engines.")
    return 0


if __name__ == "__main__":
    sys.exit(main())