"""Steering worker: hosts the flagship reconcile experiment for the web view.

One JSON request per line on stdin, one JSON response per line on stdout.
The web server owns the process lifecycle (spawn, serialize, timeout, reap);
this worker owns the experiment: the SAME manifest, host checker, input
contract and conflict question as examples/reconcile/driver.py, imported
from it so there is exactly one source of truth. The view cannot drift
away from the rules the command-line driver enforces.

State lives under a state directory (default: apps/web/state; pass a path
as argv[1] to relocate, which the test suite uses) so the web demo never
touches the driver's own artifacts.

Commands:
    status                    current state, zero side effects
    trial   {fixture}         screen input, spend ONE attempt, save the
                              checker's counterexample, export a checkpoint
    resume                    re-screen the current input, spend the
                              remaining allowance, report what verified
    replay                    re-run the recorded attempt and compare it
                              against the checkpoint; proves no writes
    commit                    write the verified total exactly once
                              (idempotent per run+effect)
    reset                     wipe web state back to fresh

Nothing here is proposed syntax: every response is produced by the shipped
v0.3 interpreter, host checkers and the receipt store.
"""

import hashlib
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _p in (ROOT, os.path.join(ROOT, "examples", "reconcile")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import driver  # noqa: E402  (single source of truth for manifest + checker)

RUN_ID = "reconcile-web-001"
EFFECT_ID = "remember-verified-total"
GOAL = "total unique invoices in integer cents"
DEFAULT_STATE_DIR = os.path.join(HERE, "state")


class WorkerState(object):
    """Per-worker state: checkpoint, receipt store, fixture memory."""

    def __init__(self, state_dir):
        self.state_dir = state_dir
        if not os.path.isdir(state_dir):
            os.makedirs(state_dir)
        self.checkpoint_path = os.path.join(state_dir, "checkpoint.json")
        self.session_path = os.path.join(state_dir, "session.json")
        self.store_path = os.path.join(state_dir, "receipts.db")
        # Verified value confirmed in THIS process; commit refuses to write
        # without it, so a restarted child cannot commit on stale memory.
        self.last_verified = None

    def load_json_file(self, path):
        with io.open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)

    def load_checkpoint(self):
        if not os.path.exists(self.checkpoint_path):
            return None
        return self.load_json_file(self.checkpoint_path)

    def save_checkpoint(self, checkpoint):
        with io.open(self.checkpoint_path, "w", encoding="utf-8") as handle:
            json.dump(checkpoint, handle, indent=2, sort_keys=True)
            handle.write("\n")

    def fixture_name(self):
        if os.path.exists(self.session_path):
            try:
                return self.load_json_file(self.session_path).get(
                    "fixture", "rows")
            except ValueError:
                return "rows"
        return "rows"

    def remember_fixture(self, name):
        with io.open(self.session_path, "w", encoding="utf-8") as handle:
            json.dump({"fixture": name}, handle)

    def fixture_rows(self, name=None):
        name = name or self.fixture_name()
        path = (driver.ROWS_PATH if name == "rows"
                else driver.CONFLICT_PATH)
        return name, driver.load_json(path)

    def store_fingerprint(self):
        if not os.path.exists(self.store_path):
            return None
        with io.open(self.store_path, "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()

    def reset(self):
        for path in (self.checkpoint_path, self.session_path,
                     self.store_path):
            if os.path.exists(path):
                os.remove(path)
        self.last_verified = None


# ---------------------------------------------------------------- commands

def cmd_status(st, req):
    manifest = driver.build_manifest()
    state = {
        "ok": True, "action": "status", "goal": GOAL, "run_id": RUN_ID,
        "candidates": manifest["candidates"],
        "attempt_limit": manifest["attempt_limit"],
        "checkpoint": None, "receipt": None, "fixture": st.fixture_name(),
    }
    checkpoint = st.load_checkpoint()
    if checkpoint is not None:
        budget = checkpoint["budget"]
        state["checkpoint"] = {
            "attempts_used": budget["attempts_used"],
            "attempt_limit": budget["attempt_limit"],
            "attempts_remaining": budget["attempts_remaining"],
            "pending_action": checkpoint["pending_action"],
        }
    if os.path.exists(st.store_path):
        store = driver.ReceiptStore(st.store_path)
        try:
            state["receipt"] = store.get_receipt(RUN_ID, EFFECT_ID)
        finally:
            store.close()
    return state


def cmd_trial(st, req):
    fixture = req.get("fixture", "rows")
    if fixture not in ("rows", "conflict"):
        return {"ok": False,
                "error": "unknown fixture %r; expected 'rows' or 'conflict'"
                         % fixture}
    st.remember_fixture(fixture)
    _, rows = st.fixture_rows(fixture)
    source = driver.load_source()
    manifest = driver.build_manifest()
    report = driver.run_experiment(
        source, manifest, rows, driver.invoice_oracle,
        input_validator=driver.validate_rows,
        conflict_check=driver.conflict_question, stop_after=1)
    explanation = None
    if report["attempts"]:
        explanation = driver.explain_first_attempt(rows, report)
    st.last_verified = (report.get("value") if report.get("verified")
                        else None)
    checkpoint = driver.make_checkpoint(RUN_ID, source, rows, manifest,
                                        report)
    st.save_checkpoint(checkpoint)
    return {
        "ok": True, "action": "trial", "goal": GOAL,
        "fixture": st.fixture_name(),
        "outcome": report["outcome"], "attempts": report["attempts"],
        "problem": report.get("problem"), "explanation": explanation,
        "pending_action": checkpoint["pending_action"],
        "budget": checkpoint["budget"],
    }


def cmd_resume(st, req):
    checkpoint = st.load_checkpoint()
    if checkpoint is None:
        return {"ok": False,
                "error": "no checkpoint yet; run a trial first"}
    _, rows = st.fixture_rows()
    result = driver.resume_experiment(
        checkpoint, driver.load_source(), rows, driver.invoice_oracle,
        input_validator=driver.validate_rows,
        conflict_check=driver.conflict_question)
    if not result["ok"]:
        return {"ok": True, "action": "resume", "accepted": False,
                "reasons": result["reasons"], "restart": result["restart"]}
    report = result["report"]
    st.last_verified = (report.get("value") if report.get("verified")
                        else None)
    # re-export the checkpoint from the FULL post-resume report so status
    # tells the truth about the allowance and the pending decision
    source = driver.load_source()
    manifest = driver.build_manifest()
    checkpoint = driver.make_checkpoint(RUN_ID, source, rows, manifest,
                                        report)
    st.save_checkpoint(checkpoint)
    return {
        "ok": True, "action": "resume", "accepted": True,
        "outcome": report["outcome"], "attempts": report["attempts"],
        "value": report.get("value"), "verified": report.get("verified"),
        "effect_proposal": report.get("effect_proposal"),
        "problem": report.get("problem"),
        "pending_action": checkpoint["pending_action"],
        "budget": checkpoint["budget"],
    }


def cmd_replay(st, req):
    checkpoint = st.load_checkpoint()
    if checkpoint is None:
        return {"ok": False, "error": "nothing to replay; run a trial first"}
    _, rows = st.fixture_rows()
    before = st.store_fingerprint()
    # replay re-runs EVERY recorded attempt and compares, proving the
    # recorded trace is deterministic and nothing else was written
    report = driver.run_experiment(
        driver.load_source(), driver.build_manifest(), rows,
        driver.invoice_oracle, input_validator=driver.validate_rows,
        conflict_check=driver.conflict_question,
        stop_after=max(1, len(checkpoint["attempts"])))
    recorded, replayed = checkpoint["attempts"], report["attempts"]
    if len(recorded) != len(replayed):
        differences = ["attempt count"]
    else:
        differences = []
        for index, (old, new) in enumerate(zip(recorded, replayed)):
            for field in driver.compare_attempts(old, new):
                differences.append("attempt %d: %s" % (index, field))
    after = st.store_fingerprint()
    return {
        "ok": True, "action": "replay", "attempts": report["attempts"],
        "differences": differences if differences else "none",
        "store_unchanged": before == after,
    }


def cmd_commit(st, req):
    checkpoint = st.load_checkpoint()
    if checkpoint is None:
        return {"ok": False, "error": "run a trial first"}
    if st.last_verified is None:
        return {"ok": False,
                "error": ("no verified result in this session; run resume "
                          "first - the host re-verifies before it writes")}
    payload = {"verified_total": st.last_verified}
    store = driver.ReceiptStore(st.store_path)
    try:
        receipt = store.commit(RUN_ID, EFFECT_ID, payload)
        again = store.commit(RUN_ID, EFFECT_ID, payload)
    finally:
        store.close()
    return {"ok": True, "action": "commit", "payload": payload,
            "receipt": receipt, "idempotent": again == receipt}


def cmd_reset(st, req):
    st.reset()
    return {"ok": True, "action": "reset", "goal": GOAL}


COMMANDS = {
    "status": cmd_status,
    "trial": cmd_trial,
    "resume": cmd_resume,
    "replay": cmd_replay,
    "commit": cmd_commit,
    "reset": cmd_reset,
}


def handle(request, st):
    cmd = request.get("cmd")
    fn = COMMANDS.get(cmd)
    if fn is None:
        return {"ok": False,
                "error": "unknown command %r; expected one of %s"
                         % (cmd, " ".join(sorted(COMMANDS)))}
    return fn(st, request)


def main(argv):
    state_dir = argv[1] if len(argv) > 1 else DEFAULT_STATE_DIR
    st = WorkerState(state_dir)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
            if not isinstance(request, dict):
                raise ValueError("request must be a JSON object")
            response = handle(request, st)
        except Exception as exc:  # a worker answers, never crashes
            response = {"ok": False,
                        "error": "%s: %s" % (type(exc).__name__, exc)}
        sys.stdout.write(json.dumps(response) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main(sys.argv)