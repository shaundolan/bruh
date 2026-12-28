"""Host driver for the flagship reconcile experiment (queue item 06b).

One goal ("total unique invoices in integer cents"), two candidate
strategies, one write. Standard library only; all state lives in
checkpoint.json and receipts.db next to this file.

Commands (run with PYTHONPATH set to the repository root):

    python examples\\reconcile\\driver.py stage-a
        Agent A: inspect the source (executes nothing), spend one of the
        two host-approved attempts on the "sum every row" candidate,
        record the checker's counterexample and export a bounded
        checkpoint. Stops with one attempt still in the allowance.

    python examples\\reconcile\\driver.py stage-b
        Agent B: fresh process. Reads ONLY checkpoint.json plus the
        current trusted inputs - no transcript, no chat history.
        Validates the checkpoint as a claim, spends the remaining
        allowance on the untried strategy, and on a verified result
        commits exactly once to the SQLite receipt store. Repeating
        this command returns the original receipt, never a second write.

    python examples\\reconcile\\driver.py replay
        Re-run the recorded stage A attempt in a fresh process and
        compare normalized attempts against the checkpoint. Replay
        never touches the receipt store (its bytes are hashed before
        and after to prove zero live effects).

    python examples\\reconcile\\driver.py conflict
        Use rows_conflict.json (a duplicate id carrying two different
        amounts). Neither first-wins nor last-wins is authorized, so the
        host asks which record governs: one focused question, zero
        attempts, zero writes.

    python examples\\reconcile\\driver.py stale
        Resume the checkpoint against a changed fixture. The checkpoint
        is rejected as stale with reasons and a restart path; it cannot
        commit.

    python examples\\reconcile\\driver.py matrix
        The full invoice suite: hand-authored valid cases checked
        against an independent host oracle, invalid inputs that must be
        refused with zero attempts, and a constant-2000 program that
        must fail wherever the true total is not 2000.
"""

import hashlib
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from bruh.analysis import inspect_source
from bruh.checkpoints import (compare_attempts, legacy_tolerated_fields,
                              make_checkpoint, resume_experiment,
                              validate_checkpoint)
from bruh.experiments import run_experiment
from bruh.store import ReceiptStore

RUN_ID = "reconcile-run-001"
EFFECT_ID = "remember-verified-total"
CHECKPOINT_PATH = os.path.join(HERE, "checkpoint.json")
STORE_PATH = os.path.join(HERE, "receipts.db")
ROWS_PATH = os.path.join(HERE, "rows.json")
CONFLICT_PATH = os.path.join(HERE, "rows_conflict.json")
SOURCE_PATH = os.path.join(HERE, "reconcile.bru")

CONST_SOURCE = "fn always_2000(rows) {\n    return 2000\n}\n"

USAGE = __doc__


def load_json(path):
    with io.open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def load_source():
    with io.open(SOURCE_PATH, "r", encoding="utf-8") as handle:
        return handle.read()


def store_fingerprint():
    if not os.path.exists(STORE_PATH):
        return None
    with io.open(STORE_PATH, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def build_manifest():
    """The experiment contract: candidates, assumptions, allowance, effect.

    attempt_limit is the host-approved total of two attempts for the
    whole task. Agent A stops after one (stop_after=1), leaving the
    second for whoever picks up the checkpoint.
    """
    return {
        "version": 1,
        "candidates": [
            {"name": "sum every row", "fn": "sum_rows",
             "assumption": "invoice ids are unique, so every row is one "
                           "invoice", "priority": 1},
            {"name": "group by id", "fn": "total_by_id",
             "assumption": "rows sharing an id carry the same amount, so "
                           "the first occurrence governs", "priority": 2},
        ],
        "attempt_limit": 2,
        "effect": {"op": "remember"},
    }


def invoice_oracle(fixture, value):
    """Independent host checker: first occurrence of each id governs."""
    seen = {}
    for row in fixture:
        if row["id"] not in seen:
            seen[row["id"]] = row["cents"]
    return value == sum(seen.values())


def validate_rows(rows):
    """Input contract: ids non-empty strings, cents non-negative ints,
    booleans invalid. A problem string means invalid input, zero attempts."""
    if not isinstance(rows, list):
        return "fixture must be a list of rows"
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            return "row %d must be a map" % i
        rid = row.get("id", None)
        if not isinstance(rid, str) or not rid:
            return "row %d: id must be a non-empty string" % i
        amt = row.get("cents", None)
        if isinstance(amt, bool) or not isinstance(amt, int) or amt < 0:
            return "row %d: cents must be a non-negative integer" % i
    return None


def conflict_question(rows):
    """A duplicate id with differing amounts is a genuine conflict: no
    authorized strategy may guess which record governs."""
    seen = {}
    for row in rows:
        prev = seen.get(row["id"])
        if prev is None:
            seen[row["id"]] = row["cents"]
        elif prev != row["cents"]:
            return ("which record governs? id %r appears with %d and %d "
                    "cents; neither first-wins nor last-wins is "
                    "authorized" % (row["id"], prev, row["cents"]))
    return None


def explain_first_attempt(rows, report):
    """Derive the counterexample explanation from the actual input and
    the report itself - never from hardcoded prose. The host recomputes
    the governing total independently, so the explanation cannot drift
    away from the data the checker saw (a false explanation is itself a
    finding, not a detail)."""
    rec = report["attempts"][0]
    seen = {}
    for row in rows:
        seen.setdefault(row["id"], []).append(row["cents"])
    dups = [(rid, amounts) for rid, amounts in seen.items()
            if len(amounts) > 1]
    expected = sum(amounts[0] for amounts in seen.values())
    if dups:
        rid, amounts = dups[0]
        detail = "id %r appears %d times with amounts %s" % (
            rid, len(amounts), amounts)
    else:
        detail = "every id appears exactly once"
    return ("counterexample saved: candidate %r assumed %r; recomputed "
            "from the actual input: %s; first-occurrence total is %d, "
            "candidate reported %r" % (rec["candidate"],
                                       rec["assumption"], detail,
                                       expected, rec["value"]))


def print_attempts(report, indent="  "):
    for rec in report["attempts"]:
        print("%s- %s [%s] value=%r verdict=%s" % (
            indent, rec["candidate"], rec["status"], rec["value"],
            rec["verdict"]))
        if rec.get("error"):
            print("%s  error: %s" % (indent, rec["error"]))


# ---------------------------------------------------------------- commands

def command_stage_a():
    source = load_source()
    rows = load_json(ROWS_PATH)

    print("stage A: inspecting %s (nothing executes)" %
          os.path.relpath(SOURCE_PATH, REPO))
    inventory = inspect_source(source)
    for entry in inventory["functions"]:
        print("  declared function: %s(params=%d)" % (
            entry["name"], len(entry.get("params", []))))
    print("  top-level actions: %d" % len(inventory["top_level_actions"]))

    manifest = build_manifest()
    report = run_experiment(source, manifest, rows, invoice_oracle,
                            input_validator=validate_rows,
                            conflict_check=conflict_question,
                            stop_after=1)
    print("  outcome: %s" % report["outcome"])
    print_attempts(report)
    if report["attempts"]:
        print("  " + explain_first_attempt(rows, report))

    checkpoint = make_checkpoint(RUN_ID, source, rows, manifest, report)
    with io.open(CHECKPOINT_PATH, "w", encoding="utf-8") as handle:
        json.dump(checkpoint, handle, indent=2, sort_keys=True)
        handle.write("\n")
    budget = checkpoint["budget"]
    print("  checkpoint written: %s" % os.path.relpath(CHECKPOINT_PATH,
                                                       REPO))
    print("  budget: %d of %d attempts used, %d remaining" % (
        budget["attempts_used"], budget["attempt_limit"],
        budget["attempts_remaining"]))
    print("  pending action: %s" % checkpoint["pending_action"])
    print("  no remembered value exists (no verified result, no write)")


def command_stage_b():
    if not os.path.exists(CHECKPOINT_PATH):
        print("stage B needs a checkpoint: run 'stage-a' first")
        return 1
    checkpoint = load_json(CHECKPOINT_PATH)
    source = load_source()
    rows = load_json(ROWS_PATH)

    # Defense in depth: the checkpoint's revision hashes are validated
    # first, and the current inputs are also re-screened by the host's
    # input contract and conflict question before any attempt runs.
    result = resume_experiment(checkpoint, source, rows, invoice_oracle,
                               input_validator=validate_rows,
                               conflict_check=conflict_question)
    if not result["ok"]:
        print("stage B: checkpoint rejected")
        for reason in result["reasons"]:
            print("  reason: %s" % reason)
        print("  restart path: %s" % result["restart"])
        return 1
    report = result["report"]
    print("stage B: resumed from checkpoint %r (no transcript needed)" %
          checkpoint["run_id"])
    print("  skipped recorded attempts: %s" % [
        rec["candidate"] for rec in checkpoint["attempts"]])
    print("  outcome: %s" % report["outcome"])
    print_attempts(report)
    if not report["verified"]:
        print("  no verified result, so nothing commits")
        return 1
    print("  verified total: %d cents, rechecked by the current checker: %s"
          % (report["value"], report["rechecked"]))
    print("  effect proposal: %r" % report["effect_proposal"])

    payload = {"verified_total": report["value"]}
    store = ReceiptStore(STORE_PATH)
    receipt = store.commit(checkpoint["run_id"], EFFECT_ID, payload)
    print("  committed once. receipt:")
    print("    %s" % json.dumps(receipt, sort_keys=True))
    again = store.commit(checkpoint["run_id"], EFFECT_ID, payload)
    print("  repeating the same commit returns the original receipt: %s" %
          (again == receipt))
    store.close()
    return 0


def command_replay():
    if not os.path.exists(CHECKPOINT_PATH):
        print("replay needs a checkpoint: run 'stage-a' first")
        return 1
    checkpoint = load_json(CHECKPOINT_PATH)
    source = load_source()
    rows = load_json(ROWS_PATH)
    before = store_fingerprint()

    report = run_experiment(source, build_manifest(), rows, invoice_oracle,
                            input_validator=validate_rows,
                            conflict_check=conflict_question,
                            stop_after=1)
    recorded = checkpoint["attempts"]
    replayed = report["attempts"]
    after = store_fingerprint()
    print("replay: re-ran the recorded stage A attempt in a fresh process")
    print_attempts(report)
    tolerated = set()
    if len(recorded) != len(replayed):
        print("  attempt count differs: checkpoint has %d, replay has %d"
              % (len(recorded), len(replayed)))
        differences = ["attempt count"]
    else:
        differences = []
        for index, (old, new) in enumerate(zip(recorded, replayed)):
            for field in compare_attempts(old, new,
                                          tolerate_legacy_additive=True):
                differences.append("attempt %d: %s" % (index, field))
            tolerated.update(legacy_tolerated_fields(old, new))
    print("  normalized attempt differences vs checkpoint: %s" %
          (differences if differences else "none"))
    if tolerated:
        print("  note: checkpoint predates additive attempt fields (%s); "
              "their absence was tolerated, not hidden"
              % ", ".join(sorted(tolerated)))
    print("  receipt store touched: %s" % (before != after))
    print("  replay invoked no live capabilities and performed no writes")
    return 0 if not differences and before == after else 1


def command_conflict():
    rows = load_json(CONFLICT_PATH)
    before = store_fingerprint()
    report = run_experiment(load_source(), build_manifest(), rows,
                            invoice_oracle,
                            input_validator=validate_rows,
                            conflict_check=conflict_question)
    after = store_fingerprint()
    print("conflict: fixture %s" % os.path.relpath(CONFLICT_PATH, REPO))
    print("  outcome: %s" % report["outcome"])
    print("  question: %s" % report["problem"])
    print("  attempts spent: %d" % len(report["attempts"]))
    print("  writes: %s" % ("none" if before == after else "STORE CHANGED"))
    return 0 if report["outcome"] == "unresolved" else 1


def command_stale():
    if not os.path.exists(CHECKPOINT_PATH):
        print("stale needs a checkpoint: run 'stage-a' first")
        return 1
    checkpoint = load_json(CHECKPOINT_PATH)
    changed_rows = load_json(CONFLICT_PATH)
    reasons = validate_checkpoint(checkpoint, fixture=changed_rows)
    print("stale: resuming the checkpoint against a changed fixture "
          "(rows_conflict.json)")
    for reason in reasons:
        print("  reason: %s" % reason)
    result = resume_experiment(checkpoint, load_source(), changed_rows,
                               invoice_oracle,
                               input_validator=validate_rows,
                               conflict_check=conflict_question)
    print("  resume ok: %s" % result["ok"])
    print("  report: %r (a stale checkpoint never commits)" %
          result["report"])
    print("  restart path: %s" % result["restart"])
    return 0 if (reasons and not result["ok"]) else 1


MATRIX_CASES = [
    ("initial rows", None, 2000),
    ("empty input", [], 0),
    ("reordered rows", [{"id": "B", "cents": 800},
                        {"id": "A", "cents": 1200},
                        {"id": "A", "cents": 1200}], 2000),
    ("distinct ids, equal amounts", [{"id": "A", "cents": 500},
                                     {"id": "B", "cents": 500}], 1000),
    ("three identical copies", [{"id": "A", "cents": 1200},
                                {"id": "A", "cents": 1200},
                                {"id": "A", "cents": 1200}], 1200),
    ("zero amounts", [{"id": "A", "cents": 0}, {"id": "B", "cents": 0}], 0),
    ("single row", [{"id": "A", "cents": 500}], 500),
]

INVALID_CASES = [
    ("missing id", [{"cents": 100}]),
    ("empty id", [{"id": "", "cents": 1}]),
    ("noninteger amount", [{"id": "A", "cents": 10.5}]),
    ("boolean amount", [{"id": "A", "cents": True}]),
    ("negative amount", [{"id": "A", "cents": -1}]),
]


def command_matrix():
    source = load_source()
    failures = []
    print("matrix: %d valid cases, %d invalid cases, constant-2000 check" %
          (len(MATRIX_CASES), len(INVALID_CASES)))
    for name, inline, expected in MATRIX_CASES:
        rows = load_json(ROWS_PATH) if inline is None else inline
        manifest = build_manifest()
        report = run_experiment(source, manifest, rows, invoice_oracle,
                                input_validator=validate_rows,
                                conflict_check=conflict_question)
        ok = (report["outcome"] == "verified"
              and report["value"] == expected
              and invoice_oracle(rows, report["value"]))
        print("  [%s] %s -> %r (expected %r)" % (
            "ok" if ok else "FAIL", name, report["value"], expected))
        if not ok:
            failures.append(name)

    for name, rows in INVALID_CASES:
        report = run_experiment(source, build_manifest(), rows,
                                invoice_oracle,
                                input_validator=validate_rows,
                                conflict_check=conflict_question)
        ok = (report["outcome"] == "invalid_input"
              and not report["attempts"])
        print("  [%s] invalid: %s -> %s (%s)" % (
            "ok" if ok else "FAIL", name, report["outcome"],
            report["problem"]))
        if not ok:
            failures.append("invalid: " + name)

    const_manifest = {
        "version": 1,
        "candidates": [{"name": "constant 2000", "fn": "always_2000",
                        "assumption": "the total is always 2000"}],
        "attempt_limit": 1,
    }
    for name, inline, expected in MATRIX_CASES:
        if expected == 2000:
            continue
        rows = load_json(ROWS_PATH) if inline is None else inline
        report = run_experiment(CONST_SOURCE, const_manifest, rows,
                                invoice_oracle,
                                input_validator=validate_rows)
        ok = report["outcome"] != "verified"
        print("  [%s] constant-2000 on %s -> %s" % (
            "ok" if ok else "FAIL", name, report["outcome"]))
        if not ok:
            failures.append("constant-2000: " + name)

    if failures:
        print("matrix FAILED: %s" % ", ".join(failures))
        return 1
    print("matrix: all cases passed; constant-2000 fails the suite")
    return 0


COMMANDS = {
    "stage-a": command_stage_a,
    "stage-b": command_stage_b,
    "replay": command_replay,
    "conflict": command_conflict,
    "stale": command_stale,
    "matrix": command_matrix,
}


def main(argv):
    if len(argv) != 2 or argv[1] not in COMMANDS:
        sys.stderr.write(USAGE)
        sys.stderr.write("\ncommands: %s\n" % " ".join(sorted(COMMANDS)))
        return 2
    return COMMANDS[argv[1]]() or 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))