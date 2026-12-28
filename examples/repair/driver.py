"""Calculator regression-repair experiment (queue 08, item 3).

A regression is injected into the SOURCE of apps/calc.bru (the canonical
file is never modified) and an agent must repair it from the failing
button sequences:

  python examples/repair/driver.py diagnose
      Rebuild the regressed engine and run the diagnostic sequences.

  python examples/repair/driver.py propose NAME [--patch FILE]
      Validate a candidate patch (each find must occur exactly once in
      the regressed source), run the diagnostic sequences, and record
      the proposal under state/. NAME comes from candidates.json, or
      from FILE when --patch is given (the honest framing: whoever
      supplies a patch is the agent; no model is simulated here).

  python examples/repair/driver.py score NAME
      Rebuild the proposed patch and score it against all three
      groups: diagnostic, preservation, held-out. A patch is approved
      only when it fixes the reported failures, preserves every other
      fixture, AND passes the held-out sequences. Exits 1 on any
      failure.

  python examples/repair/driver.py accept NAME
      A separate decision: record acceptance under state/accepted/
      (patched source + decision.json). Promotion to the canonical
      engine is out of scope; apps/calc.bru is never touched.

  python examples/repair/driver.py trace
      Run the full scenario and print deterministic evidence.

Sequences live in sequences/<group>/*.json:
  {"name": ..., "description": ..., "steps": [[fn, arg...], ...],
   "expect": {"display": "..."} or {"display_contains": "..."}}
"""

import contextlib
import io
import json
import os
import sys

from bruh import BruhError, Interpreter, default_registry

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
ENGINE_PATH = os.path.join(ROOT, "apps", "calc.bru")
REGRESSION_PATH = os.path.join(HERE, "regression.json")
CANDIDATES_PATH = os.path.join(HERE, "candidates.json")
STATE_DIR = os.path.join(HERE, "state")
GROUPS = ("diagnostic", "preservation", "heldout")

USAGE = __doc__


def load_json(path):
    with io.open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def load_engine():
    with io.open(ENGINE_PATH, "r", encoding="utf-8") as handle:
        return handle.read()


def apply_patches(source, patches, label):
    """Apply find/replace pairs; every find must occur exactly once."""
    for patch in patches:
        find, replace = patch["find"], patch["replace"]
        count = source.count(find)
        if count != 1:
            raise RuntimeError(
                "%s: anchor occurs %d times (expected exactly 1): %r"
                % (label, count, find))
        source = source.replace(find, replace)
    return source


def build_variant(with_patches):
    """Canonical source + the documented regression + optional patches."""
    regression = load_json(REGRESSION_PATH)
    source = apply_patches(load_engine(), [regression], "regression")
    return apply_patches(source, with_patches, "patch")


def group_specs(group):
    directory = os.path.join(HERE, "sequences", group)
    specs = []
    for filename in sorted(os.listdir(directory)):
        if filename.endswith(".json"):
            specs.append(load_json(os.path.join(directory, filename)))
    return specs


def compile_steps(steps):
    calls = []
    for call in steps:
        args = ", ".join(json.dumps(arg) for arg in call[1:])
        calls.append("%s(%s)" % (call[0], args))
    return "; ".join(calls)


def run_sequence(engine_src, spec):
    src = compile_steps(spec["steps"])
    interp = Interpreter(default_registry())
    with contextlib.redirect_stdout(io.StringIO()):
        interp.run_source(engine_src)
        interp.run_source(src)
    return {"got": interp.globals.vars.get("display"), "error": None}


def check(result, spec):
    if result["error"] is not None:
        return False
    got = result["got"]
    expect = spec["expect"]
    if "display" in expect:
        return got == expect["display"]
    if "display_contains" in expect:
        return got is not None and expect["display_contains"] in got
    raise RuntimeError("sequence %r has no expect.display or "
                       "expect.display_contains" % spec["name"])


def evaluate(source):
    """Run every sequence against one engine build.

    Returns {group: [(spec, result, passed), ...]} in filename order.
    """
    engine_src = source
    report = {}
    for group in GROUPS:
        rows = []
        for spec in group_specs(group):
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    result = run_sequence(engine_src, spec)
                passed = check(result, spec)
            except (BruhError, RuntimeError) as exc:
                result = {"got": None, "error": str(exc)}
                passed = False
            rows.append((spec, result, passed))
        report[group] = rows
    return report


def want_text(spec):
    expect = spec["expect"]
    if "display" in expect:
        return "'%s'" % expect["display"]
    return "*'%s'*" % expect["display_contains"]


def print_rows(report, groups=GROUPS):
    for group in groups:
        for spec, result, passed in report[group]:
            got = repr(result["got"]) if result["got"] is not None \
                else "ERROR: %s" % result["error"]
            status = "PASS" if passed else "FAIL"
            print("  %s/%-16s %s got=%s want=%s"
                  % (group, spec["name"], status, got, want_text(spec)))


def tally(report, groups=GROUPS):
    passed = sum(1 for group in groups for _, _, ok in report[group] if ok)
    total = sum(len(report[group]) for group in groups)
    return passed, total


def proposal_path(name):
    return os.path.join(STATE_DIR, "propose-%s.json" % name)


def write_json(path, payload):
    if not os.path.isdir(os.path.dirname(path)):
        os.makedirs(os.path.dirname(path))
    with io.open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")


def command_diagnose():
    regression = load_json(REGRESSION_PATH)
    print("regression %s" % regression["id"])
    print("  %s" % regression["summary"])
    print("diagnostic sequences on the regressed engine:")
    report = evaluate(build_variant([]))
    print_rows(report, ("diagnostic",))
    failed = [spec["name"] for spec, _, ok in report["diagnostic"] if not ok]
    if not failed:
        raise RuntimeError("regression did not reproduce; nothing to repair")
    print("REPORT: failing sequences: %s" % ", ".join(failed))
    return 0


def find_candidate(name, patch_file):
    if patch_file:
        return load_json(patch_file)
    for candidate in load_json(CANDIDATES_PATH):
        if candidate["name"] == name:
            return candidate
    names = ", ".join(c["name"] for c in load_json(CANDIDATES_PATH))
    raise RuntimeError("unknown candidate %r (candidates: %s)" % (name, names))


def command_propose(name, patch_file=None):
    candidate = find_candidate(name, patch_file)
    regression = load_json(REGRESSION_PATH)
    source = build_variant(candidate["patches"])
    print("proposal %s: %s" % (name, candidate["description"]))
    report = evaluate(source)
    print_rows(report, ("diagnostic",))
    passed, total = tally(report, ("diagnostic",))
    payload = {
        "candidate": name,
        "description": candidate["description"],
        "regression": regression["id"],
        "patches": candidate["patches"],
        "diagnostics": {"passed": passed, "total": total},
    }
    path = proposal_path(name)
    write_json(path, payload)
    print("proposal recorded: %s" % os.path.relpath(path, ROOT))
    print("diagnostics: %d/%d" % (passed, total))
    return 0 if passed == total else 1


def command_score(name):
    path = proposal_path(name)
    if not os.path.exists(path):
        raise RuntimeError("no proposal for %r; run: propose %s" % (name, name))
    proposal = load_json(path)
    source = build_variant(proposal["patches"])
    print("scoring %s against diagnostic + preservation + held-out:" % name)
    report = evaluate(source)
    print_rows(report)
    fixes = tally(report, ("diagnostic",))[0] == len(report["diagnostic"])
    preserves = tally(report, ("preservation",))[0] == len(report["preservation"])
    holds = tally(report, ("heldout",))[0] == len(report["heldout"])
    d_ok, d_all = tally(report, ("diagnostic",))
    p_ok, p_all = tally(report, ("preservation",))
    h_ok, h_all = tally(report, ("heldout",))
    verdict = "APPROVED" if (fixes and preserves and holds) else "REJECTED"
    print("VERDICT: %s: %s (fixes diagnostics %d/%d, preserves fixtures %d/%d,"
          " held-out %d/%d)" % (name, verdict, d_ok, d_all, p_ok, p_all,
                                h_ok, h_all))
    write_json(os.path.join(STATE_DIR, "score-%s.json" % name),
               {"candidate": name, "verdict": verdict,
                "fixes_diagnostics": fixes, "preserves_fixtures": preserves,
                "held_out_passed": holds})
    return 0 if verdict == "APPROVED" else 1


def command_accept(name):
    path = proposal_path(name)
    if not os.path.exists(path):
        raise RuntimeError("no proposal for %r; run: propose %s" % (name, name))
    proposal = load_json(path)
    score_path = os.path.join(STATE_DIR, "score-%s.json" % name)
    score = load_json(score_path) if os.path.exists(score_path) else None
    accepted_dir = os.path.join(STATE_DIR, "accepted")
    if not os.path.isdir(accepted_dir):
        os.makedirs(accepted_dir)
    with io.open(os.path.join(accepted_dir, "calc_patched.bru"), "w",
                 encoding="utf-8") as handle:
        handle.write(build_variant(proposal["patches"]))
    write_json(os.path.join(accepted_dir, "decision.json"), {
        "candidate": name,
        "accepted": True,
        "score": score,
        "note": "acceptance is recorded here only; apps/calc.bru is unchanged"
                " and promotion to the canonical engine is out of scope",
    })
    if score is None:
        print("accept %s: no score recorded yet; decision saved without a"
              " verdict snapshot" % name)
    else:
        print("accept %s: verdict snapshot %s recorded with the decision"
              % (name, score["verdict"]))
    print("note: apps/calc.bru unchanged; acceptance lives in state/accepted/")
    return 0


def command_trace():
    print("repair trace: calculator regression-repair experiment")
    print()
    code = command_diagnose()
    print()
    for candidate in load_json(CANDIDATES_PATH):
        name = candidate["name"]
        command_propose(name)
        print()
        command_score(name)
        print()
    command_accept("restore_zero_check")
    print()
    print("summary: restore_zero_check is the only approved candidate;"
          " backspace_patch passes all held-out sequences yet is rejected")
    return 0


COMMANDS = {
    "diagnose": command_diagnose,
    "propose": command_propose,
    "score": command_score,
    "accept": command_accept,
    "trace": command_trace,
}


def main(argv):
    if len(argv) < 2 or argv[1] not in COMMANDS:
        sys.stderr.write(USAGE)
        sys.stderr.write("\ncommands: %s\n" % " ".join(sorted(COMMANDS)))
        return 2
    command = argv[1]
    rest = argv[2:]
    try:
        if command in ("diagnose", "trace"):
            if rest:
                raise RuntimeError("%s takes no arguments" % command)
            return COMMANDS[command]()
        if not rest:
            raise RuntimeError("%s needs a candidate NAME" % command)
        name = rest[0]
        if command == "propose":
            if len(rest) == 3 and rest[1] == "--patch":
                return command_propose(name, rest[2])
            if rest[1:]:
                raise RuntimeError("usage: propose NAME [--patch FILE]")
            return command_propose(name)
        if rest[1:]:
            raise RuntimeError("%s takes only a candidate NAME" % command)
        return COMMANDS[command](name)
    except (BruhError, RuntimeError, OSError, ValueError) as exc:
        sys.stderr.write("error: %s\n" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))