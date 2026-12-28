"""Subprocess-isolated goal runs (queue 09, item 4).

``run_isolated`` executes one goal in a fresh OS process (``bruh.worker``)
instead of the host's own interpreter. What the process boundary buys:

- fresh memory per run: nothing one run remembers can be recalled by the
  next, because they do not share an address space;
- a wall-clock timeout: ``subprocess`` kills the run when the host budget
  of seconds runs out, which the in-process runner cannot do (its budget
  is checked between bruh operations, not against the clock);
- crash containment: a worker that dies, hangs or prints garbage surfaces
  as an ``IsolationError``, never as a silent pass;
- no capability smuggling: the worker only accepts a declared capability
  policy (``"default"`` or ``"none"``); a host's live registry of callables
  cannot cross the boundary, so the isolated run only gets what the host
  declared for it.

What it does NOT buy: this is not a security sandbox. The worker runs as
the same user, shares the filesystem and the network, and has no OS-level
restriction beyond process separation. A hostile program could still read
or write host files. Real sandboxing needs OS mechanisms (a separate user,
a container, a restricted token) that are out of scope here; trust-model
section 5 keeps "isolated execution environment" at partial for this
reason.

Note on experiments.py: candidate evaluation still runs candidates
in-process, because the host checker and the host registry are live
callables that cannot cross a process boundary. ``run_isolated`` is the
option hosts adopt when they need "fresh execution boundary per
candidate" and can express their capability needs as a declared policy.
"""

import json
import os
import subprocess
import sys

__all__ = ["IsolationError", "run_isolated"]


class IsolationError(Exception):
    """The isolated run could not be completed, or the host killed it.

    Raised instead of ever falling back to an in-process run: a broken or
    killed isolation boundary must be visible, never silently downgraded.
    """


def run_isolated(source, goal_name, budget_units=10000, output_limit=100,
                 registry="default", timeout_secs=30.0, executable=None):
    """Run one goal in a fresh ``bruh.worker`` subprocess.

    Returns the same JSON-serializable result dict ``run_goal_structured``
    produces. Raises ``IsolationError`` when the worker exits nonzero,
    returns unreadable output, or exceeds ``timeout_secs`` (the host then
    kills the process). ``registry`` is a declared policy name, not a dict
    of callables: "default" gives the standard remember/recall/clock set,
    "none" gives no capabilities at all.
    """
    request = json.dumps({
        "source": source,
        "goal": goal_name,
        "budget_units": int(budget_units),
        "output_limit": int(output_limit),
        "registry": registry,
    })
    package_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ)
    env["PYTHONPATH"] = (package_root + os.pathsep + env["PYTHONPATH"]
                         if "PYTHONPATH" in env else package_root)
    env["PYTHONIOENCODING"] = "utf-8"
    cmd = [executable or sys.executable, "-m", "bruh.worker"]
    try:
        proc = subprocess.run(
            cmd, input=request.encode("utf-8"),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env, timeout=timeout_secs)
    except subprocess.TimeoutExpired:
        raise IsolationError(
            f"isolated run exceeded {timeout_secs:g} seconds "
            "and was killed")
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()
        raise IsolationError(
            f"isolated worker failed (exit {proc.returncode}): "
            f"{detail or 'no stderr'}")
    try:
        return json.loads(proc.stdout.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise IsolationError(
            f"isolated worker returned unreadable output: {exc}")