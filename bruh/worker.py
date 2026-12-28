"""Isolated-run worker (queue 09, item 4).

Reads one JSON request on stdin, runs a single goal through
``run_goal_structured``, and writes the JSON result on stdout. The parent
process (``bruh.sandbox``) launches one of these per run, so each candidate
gets a fresh OS process, fresh memory and a wall-clock timeout the
in-process runner cannot provide.

Honest boundary: the worker only accepts capability policy as a declared
name (``"default"`` or ``"none"``); a host's live registry (callables) can
never cross the process boundary. That is deliberate: the isolated run
only gets the capabilities the host declared for it, nothing smuggled in
from the host's address space. Process isolation is not a security
sandbox: the worker runs as the same user and can still touch the host
filesystem, so trust-model section 5 keeps this row at partial.
"""

import json
import sys

from .capabilities import default_registry
from .runner import run_goal_structured

_REGISTRIES = {"default": default_registry, "none": None}


def main(stream_in=None, stream_out=None):
    stream_in = stream_in if stream_in is not None else sys.stdin
    stream_out = stream_out if stream_out is not None else sys.stdout
    request = json.loads(stream_in.read())
    name = request.get("registry", "default")
    if name not in _REGISTRIES:
        raise ValueError(
            f"unknown capability policy {name!r}; the isolated run only "
            "accepts declared policies, never a host callable registry")
    factory = _REGISTRIES[name]
    registry = {} if factory is None else factory()
    result = run_goal_structured(
        request["source"], request["goal"],
        budget_units=int(request.get("budget_units", 10000)),
        output_limit=int(request.get("output_limit", 100)),
        capability_registry=registry)
    stream_out.write(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())