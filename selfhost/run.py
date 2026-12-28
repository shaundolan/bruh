"""Bootstrap driver for the self-hosted bruh interpreter.

Python's entire remaining role: load selfhost/bruh0.bru into a host
interpreter once, then hand it source text via bru_run(source).
Tokenizing, parsing, and evaluation all happen in bruh.

Usage:
    python selfhost\\run.py program.bru
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from bruh.capabilities import default_registry
from bruh.interpreter import Interpreter

HERE = os.path.dirname(os.path.abspath(__file__))


def make_selfhosted():
    """Load bruh0.bru into a host interpreter and return it."""
    interp = Interpreter(default_registry())
    with open(os.path.join(HERE, "bruh0.bru"), encoding="utf-8") as f:
        interp.run_source(f.read())
    return interp


def run_bruh0_status(source, interp=None):
    """Run a bruh source string on the self-hosted interpreter.

    Returns (status, output). status is bru_run()'s actual return value:
    "done" on success, "error" when the interpreted program failed.
    output is the captured output text. The two are kept separate on
    purpose: bru_run() prints failures as "Error: ..." lines, but a
    successful program may legitimately print text that looks like one,
    so printed text alone cannot decide success. Pass a preloaded interp
    to reuse the bootstrap load.
    """
    if interp is None:
        interp = make_selfhosted()
    before = len(interp.output)
    # json.dumps escaping matches bruh's string escapes (\n \t \" \\);
    # ensure_ascii=False keeps non-ASCII source readable for the lexer.
    call = "bru_run(" + json.dumps(source, ensure_ascii=False) + ")"
    status = interp.run_source(call)
    return status, "\n".join(interp.output[before:])


def run_bruh0(source, interp=None):
    """Run a bruh source string on the self-hosted interpreter.

    Returns the captured output text (unchanged text interface; for the
    actual run status use run_bruh0_status).
    """
    return run_bruh0_status(source, interp)[1]


def main(argv):
    if len(argv) != 2:
        print("usage: python selfhost\\run.py program.bru")
        return 2
    with open(argv[1], encoding="utf-8") as f:
        source = f.read()
    interp = make_selfhosted()
    # Host print() already echoes each line to stdout as it runs. The
    # exit code comes from bru_run()'s actual return status, never from
    # the printed text - a successful program may print "Error: ...".
    status, _output = run_bruh0_status(source, interp=interp)
    return 0 if status == "done" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))