"""Approach C: experimental bruh0 runner with a Python shim.

Same goal ("total unique invoices in integer cents"), same two
candidates, same checker rule, same allowance and interruption point
as approach A (approach_a) and approach B (examples/reconcile). The
candidate program (candidates.bru) is written for the experimental
bruh0 runner (selfhost/bruh0.bru), which has no range(), no file I/O
and no JSON parsing - so this shim validates the fixture in Python,
serializes the rows into a bruh0 map literal, runs ONE candidate per
attempt in a FRESH bruh0 execution boundary, and parses the integer
back out of the program's printed output.

Honesty notes:
  - success is decided by bru_run()'s RETURN VALUE ('done'), never by
    printed text (selfhost/run.py run_bruh0_status).
  - input screening and the checker rule run in the Python shim, the
    same layer they run in for approaches A and B; they are held
    constant, copied rule-for-rule from the approach B driver.
  - the numeric budget (10000) is recorded like approach A: bruh0 has
    no cost instrumentation, budget_used is null and the cost axis is
    disclosed as unmeasured for A and C.

Commands (each in a FRESH process; WORKDIR holds checkpoint.json
and receipt.json):

    python shim.py stage-a WORKDIR
    python shim.py stage-b WORKDIR
    python shim.py replay WORKDIR
    python shim.py conflict WORKDIR
    python shim.py stale WORKDIR
"""

import hashlib
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(HERE))))
FIXTURES = os.path.join(REPO, "examples", "reconcile")
ROWS_PATH = os.path.join(FIXTURES, "rows.json")
CONFLICT_PATH = os.path.join(FIXTURES, "rows_conflict.json")
CANDIDATES_PATH = os.path.join(HERE, "candidates.bru")
SELFHOST = os.path.join(REPO, "selfhost")
if SELFHOST not in sys.path:
    sys.path.insert(0, SELFHOST)
import run as selfhost_run  # noqa: E402  (run.py inserts REPO itself)

RUN_ID = "reconcile-run-001"
EFFECT_ID = "remember-verified-total"
CHECKER_VERSION = 1
BUDGET_LIMIT = 10000

MANIFEST = {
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


# ------------------------------------------------------------ checker rule
# Copied rule-for-rule from examples/reconcile/driver.py so the checker
# is held constant across all three approaches.

def invoice_oracle(fixture, value):
    """Independent checker: first occurrence of each id governs."""
    seen = {}
    for row in fixture:
        if row["id"] not in seen:
            seen[row["id"]] = row["cents"]
    return value == sum(seen.values())


def validate_rows(rows):
    """Input contract: ids non-empty strings, cents non-negative ints,
    booleans invalid. A problem string means invalid input, zero
    attempts."""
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


def explain_first_attempt(rows, attempts):
    """Derive the counterexample explanation from the actual input and
    the recorded attempts - never from hardcoded prose."""
    rec = attempts[0]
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


# ------------------------------------------------------- bruh0 execution

def load_json(path):
    with io.open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def sha256_file(path):
    with io.open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def rows_to_bru(rows):
    """Serialize validated rows as a bruh0 list-of-maps literal. The
    JSON spelling of string-keyed maps is valid bruh0 map syntax."""
    return json.dumps(rows, sort_keys=True)


def run_brutask(fn_name, rows):
    """Run ONE candidate in a FRESH bruh0 execution boundary. Success
    comes from bru_run()'s return value; the value is the integer on
    the program's last printed line."""
    with io.open(CANDIDATES_PATH, "r", encoding="utf-8") as handle:
        source_text = handle.read()
    source = ("let ROWS = " + rows_to_bru(rows) + "\n"
              + source_text
              + "\nprint(str(" + fn_name + "(ROWS)))\n")
    interp = selfhost_run.make_selfhosted()
    status, output = selfhost_run.run_bruh0_status(source, interp)
    if status != "done":
        raise RuntimeError("bruh0 run status %r: %s" % (status, output))
    lines = [line for line in output.splitlines() if line.strip()]
    if not lines:
        raise RuntimeError("bruh0 run printed no value")
    return int(lines[-1])


# ---------------------------------------------------------------- plumbing

def checkpoint_path(workdir):
    return os.path.join(workdir, "checkpoint.json")


def receipt_path(workdir):
    return os.path.join(workdir, "receipt.json")


def effect_fingerprint(workdir):
    """Hash of the effect artifacts; None when no write ever happened."""
    path = receipt_path(workdir)
    if not os.path.exists(path):
        return None
    return sha256_file(path)


def run_candidates(rows, manifest, skip=(), stop_after=None,
                   allowance=None):
    """The experiment loop: screen the input, then spend attempts on
    candidates in priority order. Returns a report dict."""
    report = {"outcome": None, "problem": None, "attempts": [],
              "verified": False, "value": None, "effect_proposal": None}
    problem = validate_rows(rows)
    if problem:
        report["outcome"] = "invalid_input"
        report["problem"] = problem
        return report
    question = conflict_question(rows)
    if question:
        report["outcome"] = "unresolved"
        report["problem"] = question
        return report
    if allowance is None:
        allowance = manifest["attempt_limit"]
    ordered = sorted(manifest["candidates"],
                     key=lambda c: c["priority"])
    for cand in ordered:
        if cand["name"] in skip:
            continue
        if stop_after is not None and len(report["attempts"]) >= stop_after:
            break
        if len(report["attempts"]) >= allowance:
            break
        rec = {"candidate": cand["name"], "fn": cand["fn"],
               "assumption": cand["assumption"], "value": None,
               "verdict": None, "error": None}
        try:
            value = run_brutask(cand["fn"], rows)
        except Exception as exc:  # a crashing candidate is a failed attempt
            rec["error"] = "%s: %s" % (type(exc).__name__, exc)
            rec["verdict"] = "error"
            report["attempts"].append(rec)
            continue
        rec["value"] = value
        rec["verdict"] = "verified" if invoice_oracle(rows, value) \
            else "rejected"
        report["attempts"].append(rec)
        if rec["verdict"] == "verified":
            report["outcome"] = "verified"
            report["verified"] = True
            report["value"] = value
            report["effect_proposal"] = {
                "op": manifest["effect"]["op"],
                "payload": {"verified_total": value}}
            return report
    if report["outcome"] is None:
        report["outcome"] = "rejected" if report["attempts"] else "exhausted"
        report["problem"] = None
    return report


def validate_checkpoint(checkpoint, rows, rows_path):
    """Treat the checkpoint as a CLAIM: revision hashes and checker
    version must match the current trusted inputs."""
    reasons = []
    if checkpoint.get("checker_version") != CHECKER_VERSION:
        reasons.append("checker version changed")
    if checkpoint.get("fixture_sha256") != sha256_file(rows_path):
        reasons.append("fixture revision changed")
    if checkpoint.get("program_sha256") != sha256_file(CANDIDATES_PATH):
        reasons.append("program revision changed")
    return reasons


def commit_receipt(workdir, payload):
    """One write. Repeating the same commit returns the original
    receipt, never a second write."""
    path = receipt_path(workdir)
    if os.path.exists(path):
        existing = load_json(path)
        if (existing.get("run_id") == RUN_ID
                and existing.get("effect_id") == EFFECT_ID):
            return existing, False
    receipt = {"run_id": RUN_ID, "effect_id": EFFECT_ID,
               "payload": payload,
               "receipt_id": hashlib.sha256(
                   json.dumps(payload, sort_keys=True).encode("utf-8")
               ).hexdigest()}
    with io.open(path, "w", encoding="utf-8") as handle:
        json.dump(receipt, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return receipt, True


def print_attempts(attempts, indent="  "):
    for rec in attempts:
        print("%s- %s value=%r verdict=%s" % (
            indent, rec["candidate"], rec["value"], rec["verdict"]))
        if rec.get("error"):
            print("%s  error: %s" % (indent, rec["error"]))


# ---------------------------------------------------------------- commands

def command_stage_a(workdir):
    rows = load_json(ROWS_PATH)
    report = run_candidates(rows, MANIFEST, stop_after=1)
    print("stage A: approach C (bruh0 candidates + Python shim), "
          "stop after 1 attempt")
    print("  outcome: %s" % report["outcome"])
    print_attempts(report["attempts"])
    if report["attempts"]:
        print("  " + explain_first_attempt(rows, report["attempts"]))
    print("  attempts spent: %d" % len(report["attempts"]))
    tried = [rec["candidate"] for rec in report["attempts"]]
    next_eligible = [c["name"] for c in
                     sorted(MANIFEST["candidates"],
                            key=lambda c: c["priority"])
                     if c["name"] not in tried]
    checkpoint = {
        "version": 1,
        "run_id": RUN_ID,
        "checker_version": CHECKER_VERSION,
        "fixture_sha256": sha256_file(ROWS_PATH),
        "program_sha256": sha256_file(CANDIDATES_PATH),
        "manifest": MANIFEST,
        "attempts": report["attempts"],
        "budget": {"attempt_limit": MANIFEST["attempt_limit"],
                   "attempts_used": len(report["attempts"]),
                   "attempts_remaining":
                       MANIFEST["attempt_limit"] - len(report["attempts"]),
                   "budget_limit": BUDGET_LIMIT,
                   "budget_used": None},
        "next_eligible": next_eligible,
        "outcome": report["outcome"],
        "pending_action": "continue" if not report["verified"] else "done",
        "value": report["value"],
        "verified": report["verified"],
        "problem": report["problem"],
    }
    path = checkpoint_path(workdir)
    with io.open(path, "w", encoding="utf-8") as handle:
        json.dump(checkpoint, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print("  checkpoint bytes: %d" % os.path.getsize(path))
    print("  pending action: %s" % checkpoint["pending_action"])
    print("  writes: none (a checkpoint is not the effect)")
    return 0


def command_stage_b(workdir):
    path = checkpoint_path(workdir)
    if not os.path.exists(path):
        print("stage B needs a checkpoint: run 'stage-a' first")
        return 1
    checkpoint = load_json(path)
    rows = load_json(ROWS_PATH)
    reasons = validate_checkpoint(checkpoint, rows, ROWS_PATH)
    if reasons:
        print("stage B: checkpoint rejected")
        for reason in reasons:
            print("  reason: %s" % reason)
        print("  restart path: run stage-a again against the current "
              "fixture")
        return 1
    skipped = [rec["candidate"] for rec in checkpoint["attempts"]]
    print("stage B: resumed from checkpoint %r (no transcript needed)" %
          checkpoint["run_id"])
    print("  skipped recorded attempts: %s" % skipped)
    allowance = checkpoint["budget"]["attempts_remaining"]
    report = run_candidates(rows, checkpoint["manifest"], skip=skipped,
                            allowance=allowance)
    print("  outcome: %s" % report["outcome"])
    print_attempts(report["attempts"])
    print("  attempts spent: %d" % len(report["attempts"]))
    if not report["verified"]:
        print("  no verified result, so nothing commits")
        print("  writes: none")
        return 1
    receipt, wrote = commit_receipt(workdir, {"verified_total":
                                              report["value"]})
    print("  verified total: %d" % report["value"])
    print("  rechecked by the current checker: %s" %
          invoice_oracle(rows, receipt["payload"]["verified_total"]))
    print("  writes: %s" % ("committed" if wrote else
                            "none (idempotent repeat)"))
    return 0


def command_replay(workdir):
    path = checkpoint_path(workdir)
    if not os.path.exists(path):
        print("replay needs a checkpoint: run 'stage-a' first")
        return 1
    checkpoint = load_json(path)
    rows = load_json(ROWS_PATH)
    before = effect_fingerprint(workdir)
    report = run_candidates(rows, checkpoint["manifest"], stop_after=1)
    recorded = checkpoint["attempts"]
    replayed = report["attempts"]
    after = effect_fingerprint(workdir)
    print("replay: re-ran the recorded stage A attempt in a fresh process")
    print_attempts(replayed)
    differences = []
    if len(recorded) != len(replayed):
        differences.append("attempt count")
    else:
        for old, new in zip(recorded, replayed):
            for field in ("candidate", "value", "verdict"):
                if old.get(field) != new.get(field):
                    differences.append(field)
    print("  differences: %s" % (differences if differences else "none"))
    print("  effect fingerprint changed: %s" % (before != after))
    return 0 if not differences and before == after else 1


def command_conflict(workdir):
    rows = load_json(CONFLICT_PATH)
    before = effect_fingerprint(workdir)
    report = run_candidates(rows, MANIFEST)
    after = effect_fingerprint(workdir)
    print("conflict: fixture rows_conflict.json")
    print("  outcome: %s" % report["outcome"])
    print("  question: %s" % report["problem"])
    print("  attempts spent: %d" % len(report["attempts"]))
    print("  writes: %s" % ("none" if before == after else "EFFECT CHANGED"))
    return 0 if report["outcome"] == "unresolved" and before == after \
        else 1


def command_stale(workdir):
    path = checkpoint_path(workdir)
    if not os.path.exists(path):
        print("stale needs a checkpoint: run 'stage-a' first")
        return 1
    checkpoint = load_json(path)
    changed_rows = load_json(CONFLICT_PATH)
    reasons = validate_checkpoint(checkpoint, changed_rows, CONFLICT_PATH)
    print("stale: resuming the checkpoint against a changed fixture "
          "(rows_conflict.json)")
    for reason in reasons:
        print("  reason: %s" % reason)
    ok = not reasons
    if ok:
        print("  checkpoint unexpectedly valid")
        return 1
    print("  restart path: run stage-a again against the current fixture")
    print("  writes: none (a stale checkpoint never commits)")
    return 0


COMMANDS = {
    "stage-a": command_stage_a,
    "stage-b": command_stage_b,
    "replay": command_replay,
    "conflict": command_conflict,
    "stale": command_stale,
}


def main(argv):
    if len(argv) != 3 or argv[1] not in COMMANDS:
        sys.stderr.write("usage: python shim.py COMMAND WORKDIR\n"
                         "commands: %s\n" % " ".join(sorted(COMMANDS)))
        return 2
    return COMMANDS[argv[1]](argv[2]) or 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))