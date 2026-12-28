"""Measure the three approaches to the same invoice task.

Research question (docs/agent-roadmap.md, "How to decide whether bruh is
earning its place"): does the bruh language reduce the work needed to run a
goal under the bru_run protocol, compared with a plain-stdlib baseline and
with a language-only candidate program driven by a thin host shim?

Three approaches to the SAME task (reconcile invoice rows under two
candidate programs, one write, checkpoint/receipt protocol):

  A  stdlib Python coordinator          approach_a/   (no language involved)
  B  v0.3 host + external coordinator   examples/reconcile/ (run from a temp
     copy so the committed example state is never touched)
  C  bruh0 candidate program + shim     approach_c/

Held constant across approaches: the fixture files (examples/reconcile/
rows.json and rows_conflict.json), the manifest (candidates, assumptions,
attempt_limit=2), the checker rules (copied rule-for-rule into each
approach), run id, effect id, checker version, budget limit, the
interruption point (stop after 1 attempt), and the four scenarios below.

Scenarios (fresh temp workdir and fresh subprocesses per scenario):
  handoff  stage-a then stage-b: first attempt rejected, resume verifies
           2000, skips the recorded attempt, commits exactly one receipt.
  conflict a contradictory fixture stays unresolved with 0 attempts and no
           writes.
  stale    a checkpoint resumed against a changed fixture is rejected with
           reasons and a restart path; nothing commits.
  replay   the recorded stage-a attempt is re-run in a fresh process;
           candidate/value/verdict match and the effect fingerprint does
           not change.

This script never writes into examples/reconcile/; it hashes the committed
state files before and after the battery and fails if they changed.

Results land in results/raw.json: environment, exact commands, raw parsed
fields, metrics, medians, the 30% handoff-context target verdict, the
strongest counterexample found, and the list of unmeasured axes.
"""

import hashlib
import json
import os
import platform as pyplatform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
EXAMPLES = os.path.join(REPO, "examples", "reconcile")
RESULTS = os.path.join(HERE, "results")

APPROACHES = ("A", "B", "C")
SCENARIOS = ("handoff", "conflict", "stale", "replay")

# Approach B must run from a copy: its paths are relative to __file__, and
# examples/reconcile/checkpoint.json + receipts.db are committed artifacts.
B_FILES = ("driver.py", "reconcile.bru", "rows.json", "rows_conflict.json")

APPROACH_SCRIPT = {
    "A": os.path.join(HERE, "approach_a", "coordinator.py"),
    "C": os.path.join(HERE, "approach_c", "shim.py"),
}

# The effect store each approach commits into (None until the write lands).
STORE_NAME = {"A": "receipt.json", "B": "receipts.db", "C": "receipt.json"}

# LOC tables, derived by counting physical lines of the listed files.
HOST_MODULES = ("bruh/interpreter.py", "bruh/lexer.py", "bruh/parser.py",
                "bruh/experiments.py", "bruh/checkpoints.py",
                "bruh/store.py", "bruh/analysis.py")
TASK_LOCAL = {
    "A": ("docs/experiments/three-approach/approach_a/coordinator.py",
          "docs/experiments/three-approach/approach_a/candidates.py"),
    "B": ("examples/reconcile/driver.py", "examples/reconcile/reconcile.bru"),
    "C": ("docs/experiments/three-approach/approach_c/shim.py",
          "docs/experiments/three-approach/approach_c/candidates.bru"),
}
PLATFORM = {
    # A is stdlib-only: zero platform lines of its own. That is the finding.
    "A": (),
    "B": HOST_MODULES,
    # C runs candidates.bru on the selfhost runner, which itself runs on the
    # shared v0.3 host; the shared host modules are double-counted across B
    # and C and are disclosed here, never summed across approaches.
    "C": HOST_MODULES + ("selfhost/bruh0.bru", "selfhost/run.py"),
}
PLATFORM_NOTE = {
    "A": "stdlib only; no language platform required",
    "B": "v0.3 host modules; the task program is a .bru file",
    "C": "selfhost runner on top of the shared v0.3 host; host modules are "
         "double-counted with approach B and are disclosed, not summed",
}

SCENARIO_COMMANDS = {
    "handoff": ("stage-a", "stage-b"),
    "conflict": ("conflict",),
    "stale": ("stage-a", "stale"),
    "replay": ("stage-a", "replay"),
}


# ---------------------------------------------------------------- parsing --
# Regex token searches, not exact line matching: approach C's output carries
# stray numeric lines echoed by the bruh0 print builtin, and approach B's
# stage-b does not print "attempts spent" at all.

def parse_outcome(text):
    m = re.search(r"outcome:\s*(\w+)", text)
    return m.group(1) if m else None


def parse_value(text):
    m = re.search(r"verified total:\s*(\d+)", text)
    return int(m.group(1)) if m else None


def parse_attempts(text):
    m = re.search(r"attempts spent:\s*(\d+)", text)
    if m:
        return int(m.group(1))
    m = re.search(r"budget:\s*(\d+)\s*of", text)  # approach B stage-a wording
    return int(m.group(1)) if m else None


def parse_skipped(text):
    m = re.search(r"skipped recorded attempts:\s*\[([^\]]*)\]", text)
    if not m:
        return []
    return [item.strip().strip("'\"") for item in m.group(1).split(",")
            if item.strip()]


def parse_recheck(text):
    m = re.search(r"rechecked by the current checker:\s*(\w+)", text)
    return m.group(1) if m else None


def parse_differences_none(text):
    return bool(re.search(r"(?:differences vs checkpoint:|differences:)"
                          r"\s*none", text))


def parse_no_write_token(text):
    return bool(re.search(r"(?:effect fingerprint changed|"
                          r"receipt store touched):\s*False", text))


def parse_reasons(text):
    return [line.strip() for line in re.findall(r"reason:\s*(.+)", text)]


def parse_restart_path(text):
    return "restart path" in text


# ------------------------------------------------------------- execution --

# Recorded argv/output must not carry machine-specific user directories,
# so every path string is normalized before it lands in results/raw.json.
HOME = os.path.expanduser("~")


def redact(text):
    if not isinstance(text, str):
        return text
    return text.replace(HOME, "<HOME>")


def build_argv(approach, command, workdir):
    if approach == "B":
        return [sys.executable, os.path.join(workdir, "driver.py"), command]
    return [sys.executable, APPROACH_SCRIPT[approach], command, workdir]


def run_command(approach, command, workdir):
    argv = build_argv(approach, command, workdir)
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if approach == "B":
        env["PYTHONPATH"] = REPO
    started = time.monotonic()
    proc = subprocess.run(argv, cwd=workdir, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=env)
    elapsed = time.monotonic() - started
    return {"command": command, "argv": [redact(a) for a in argv],
            "returncode": proc.returncode,
            "elapsed_s": round(elapsed, 3), "stdout": redact(proc.stdout),
            "stderr": redact(proc.stderr)}


def effect_fingerprint(workdir, approach):
    path = os.path.join(workdir, STORE_NAME[approach])
    if not os.path.exists(path):
        return None
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def checkpoint_bytes(workdir):
    path = os.path.join(workdir, "checkpoint.json")
    return os.path.getsize(path) if os.path.exists(path) else None


# ------------------------------------------------------------- scenarios --

def run_scenario(approach, name):
    workdir = tempfile.mkdtemp(prefix="bruh-three-approach-")
    failures = []
    if approach == "B":
        for fname in B_FILES:
            shutil.copy2(os.path.join(EXAMPLES, fname),
                         os.path.join(workdir, fname))
    fp_before = effect_fingerprint(workdir, approach)
    runs = [run_command(approach, cmd, workdir)
            for cmd in SCENARIO_COMMANDS[name]]
    fp_after = effect_fingerprint(workdir, approach)
    by_cmd = {run["command"]: run for run in runs}

    for run in runs:
        if run["returncode"] != 0:
            failures.append("%s %s: rc=%d stderr=%r"
                            % (approach, run["command"], run["returncode"],
                               run["stderr"][:300]))

    ck_bytes = checkpoint_bytes(workdir)
    if name == "handoff":
        stage_a, stage_b = by_cmd["stage-a"], by_cmd["stage-b"]
        if parse_outcome(stage_a["stdout"]) != "rejected":
            failures.append("handoff stage-a outcome is not 'rejected'")
        if parse_attempts(stage_a["stdout"]) != 1:
            failures.append("handoff stage-a did not spend exactly 1 attempt")
        if ck_bytes is None:
            failures.append("handoff: no checkpoint.json after stage-a")
        if parse_outcome(stage_b["stdout"]) != "verified":
            failures.append("handoff stage-b outcome is not 'verified'")
        if parse_value(stage_b["stdout"]) != 2000:
            failures.append("handoff stage-b verified total is not 2000")
        if not parse_skipped(stage_b["stdout"]):
            failures.append("handoff stage-b skipped no recorded attempts")
        if parse_recheck(stage_b["stdout"]) != "True":
            failures.append("handoff stage-b recheck is not True")
        if fp_before is not None:
            failures.append("handoff: an effect existed before stage-b")
        if fp_after is None:
            failures.append("handoff stage-b committed no receipt/effect")
    elif name == "conflict":
        run = runs[0]
        if parse_outcome(run["stdout"]) != "unresolved":
            failures.append("conflict outcome is not 'unresolved'")
        if parse_attempts(run["stdout"]) != 0:
            failures.append("conflict spent attempts")
        if "question:" not in run["stdout"]:
            failures.append("conflict printed no question")
        if fp_before is not None or fp_after is not None:
            failures.append("conflict wrote an effect")
    elif name == "stale":
        run = by_cmd["stale"]
        if not parse_reasons(run["stdout"]):
            failures.append("stale printed no rejection reasons")
        if not parse_restart_path(run["stdout"]):
            failures.append("stale printed no restart path")
        if fp_after is not None:
            failures.append("a stale checkpoint committed an effect")
    elif name == "replay":
        run = by_cmd["replay"]
        if not parse_differences_none(run["stdout"]):
            failures.append("replay found differences vs the checkpoint")
        if not parse_no_write_token(run["stdout"]):
            failures.append("replay did not report an unchanged effect")
        if fp_after != fp_before:
            failures.append("replay changed the effect fingerprint")

    return {"workdir": redact(workdir), "failures": failures,
            "checkpoint_bytes_after_stage_a": ck_bytes,
            "effect_fingerprint_before": fp_before,
            "effect_fingerprint_after": fp_after, "runs": runs}


# ---------------------------------------------------------------- report --

def count_lines(relpath):
    with open(os.path.join(REPO, relpath), encoding="utf-8") as handle:
        return sum(1 for _ in handle)


def loc_tables():
    tables = {}
    for approach in APPROACHES:
        tables[approach] = {
            "task_local": {rel: count_lines(rel) for rel in TASK_LOCAL[approach]},
            "platform": {rel: count_lines(rel) for rel in PLATFORM[approach]},
            "note": PLATFORM_NOTE[approach],
        }
        tables[approach]["task_local_total"] = sum(
            tables[approach]["task_local"].values())
        tables[approach]["platform_total"] = sum(
            tables[approach]["platform"].values())
    return tables


def guard_hashes():
    guarded = {}
    for fname in ("checkpoint.json", "receipts.db"):
        path = os.path.join(EXAMPLES, fname)
        if os.path.exists(path):
            with open(path, "rb") as handle:
                guarded[fname] = hashlib.sha256(handle.read()).hexdigest()
    return guarded


def git_commit():
    proc = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO,
                          capture_output=True, text=True)
    return proc.stdout.strip() if proc.returncode == 0 else None


def main():
    guarded_before = guard_hashes()
    results = {
        "study": "three approaches to the same invoice task",
        "environment": {
            "python": sys.version.split()[0],
            "platform": pyplatform.platform(),
            "git_commit": git_commit(),
            "utc_now": datetime.now(timezone.utc).isoformat(),
        },
        "held_constant": {
            "fixtures": ["examples/reconcile/rows.json",
                         "examples/reconcile/rows_conflict.json"],
            "attempt_limit": 2,
            "interruption": "stop_after=1 on the first attempt",
            "budget_limit": 10000,
            "checker": "identical rules copied rule-for-rule into each "
                       "approach (held constant, disclosed)",
            "scenarios": list(SCENARIO_COMMANDS),
        },
        "runs": {},
    }
    all_failures = []
    handoff_bytes = {}
    elapsed_totals = {}
    correctness = {approach: True for approach in APPROACHES}

    for approach in APPROACHES:
        results["runs"][approach] = {}
        for name in SCENARIOS:
            outcome = run_scenario(approach, name)
            results["runs"][approach][name] = outcome
            all_failures.extend(outcome["failures"])
            if outcome["failures"]:
                correctness[approach] = False
            if name == "handoff" and not outcome["failures"]:
                handoff_bytes[approach] = outcome[
                    "checkpoint_bytes_after_stage_a"]
            total = sum(run["elapsed_s"] for run in outcome["runs"])
            elapsed_totals.setdefault(approach, []).append(round(total, 3))

    guarded_after = guard_hashes()
    if guarded_before != guarded_after:
        all_failures.append("examples/reconcile committed state CHANGED "
                            "during the battery")

    loc = loc_tables()
    target_met = None
    if all(approach in handoff_bytes for approach in APPROACHES):
        better_baseline = min(handoff_bytes["B"], handoff_bytes["C"])
        target_met = better_baseline <= 0.70 * handoff_bytes["A"]

    if target_met is None:
        counterexample = "measurement incomplete; see runs above"
    elif target_met:
        counterexample = ("the 30% handoff-context target held: the better "
                         "baseline checkpoint was %d bytes vs %d for "
                         "approach A" % (min(handoff_bytes["B"],
                                             handoff_bytes["C"]),
                                         handoff_bytes["A"]))
    else:
        schema = ("an identical-size checkpoint"
                  if handoff_bytes["A"] == handoff_bytes["C"]
                  else "a same-schema checkpoint")
        counterexample = (
            "Approach A reached the same correctness with %d task-local "
            "lines and no language platform, while approach C needed %d "
            "task-local lines plus %d platform lines (shared v0.3 host "
            "included) for %s; the better baseline handoff context was "
            "%d bytes vs %d for A, so the 30%% target failed. The simpler "
            "baseline wins on handoff bytes; what the language bought is "
            "disclosed in README.md, not claimed as a saving."
            % (loc["A"]["task_local_total"], loc["C"]["task_local_total"],
               loc["C"]["platform_total"], schema,
               min(handoff_bytes["B"], handoff_bytes["C"]),
               handoff_bytes["A"]))

    results["metrics"] = {
        "handoff_checkpoint_bytes": handoff_bytes,
        "elapsed_total_s_per_scenario": elapsed_totals,
        "elapsed_median_s": {approach: statistics.median(values)
                             for approach, values in elapsed_totals.items()},
        "correctness_equal": all(correctness.values()),
        "loc": loc,
        "target": {
            "rule": "min(B, C) handoff bytes <= 0.70 * A at equal "
                    "correctness (roadmap: 'a target to test')",
            "measured": target_met,
        },
        "strongest_counterexample": counterexample,
        "unmeasured": [
            "cost axis for approaches A and C (budget_used is null; no "
            "monetary or token cost instrumentation exists for them)",
            "calculator task (named in the roadmap but not run here)",
            "fresh-process LLM agent trials (nondeterministic; this study "
            "is the deterministic scope only)",
        ],
        "committed_state_guard": {"before": guarded_before,
                                  "after": guarded_after},
    }
    results["failures"] = all_failures

    os.makedirs(RESULTS, exist_ok=True)
    out_path = os.path.join(RESULTS, "raw.json")
    with open(out_path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(results, handle, indent=2, sort_keys=True)
        handle.write("\n")

    print("handoff checkpoint bytes: %s" % handoff_bytes)
    print("elapsed medians (s): %s" % results["metrics"]["elapsed_median_s"])
    print("correctness equal: %s" % results["metrics"]["correctness_equal"])
    print("30%% handoff-context target met: %s" % target_met)
    print("wrote %s" % out_path)
    if all_failures:
        print("FAILURES (%d):" % len(all_failures))
        for failure in all_failures:
            print("  - %s" % failure)
        return 1
    print("ALL SCENARIOS PASS FOR ALL THREE APPROACHES")
    return 0


if __name__ == "__main__":
    sys.exit(main())