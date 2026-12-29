"""Queue 18 increment 1: the native stage-two bootstrap.

selfhost/bruh0.bru - a bruh interpreter written in bruh - runs on the
native VM through the agent protocol, and its bru_run() status and
output match the Python host's stage-two bootstrap (selfhost/run.py)
on the reference case set. The host stays the oracle; the native VM
is the implementation under test.

Run from the repo root:  python native/test_stage2.py
"""
import json
import os
import subprocess
import sys
import unittest

NATIVE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(NATIVE_DIR, ".."))
sys.path.insert(0, NATIVE_DIR)
from run_differential import default_exe  # noqa: E402

sys.path.insert(0, ROOT)
from selfhost.run import make_selfhosted, run_bruh0_status  # noqa: E402

NATIVE = [default_exe(), "agent"]
BRUH0 = open(os.path.join(ROOT, "selfhost", "bruh0.bru"), encoding="utf-8").read()

# (name, bruh source handed to bru_run)
CASES = [
    ("reference_print", "print(6 * 7)"),
    ("section3_shape_bug", 'let l = [["a", 1]]\nprint(str(l[0]))'),
    ("failure_status", "let x = 1\nx()"),
    # Explicit returns: bruh0's subset does not use if-as-expression
    # for function values (the oracle proved it: null + null at line 673).
    ("recursion", "fn fib(n) {\n  if n < 2 { return n }\n  return fib(n - 1) + fib(n - 2)\n}\nprint(str(fib(12)))"),
]


def native_results():
    """Load bruh0.bru into the native VM once and run every case.

    Returns {name: (status, output_text)} with the same shape as the
    host's run_bruh0_status.
    """
    requests = [{"cmd": "run", "source": BRUH0}]
    for name, source in CASES:
        requests.append(
            {
                "cmd": "eval",
                "source": "bru_run(" + json.dumps(source, ensure_ascii=False) + ")",
            }
        )
    blob = "".join(json.dumps(r) + "\n" for r in requests)
    proc = subprocess.Popen(
        NATIVE,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=ROOT,
        env=dict(os.environ),
    )
    out, err = proc.communicate(blob.encode("utf-8"), timeout=120)
    assert proc.returncode == 0, "native agent failed: %r" % err[:400]
    payloads = [json.loads(l) for l in out.decode("utf-8").splitlines() if l.strip()]
    assert len(payloads) == len(CASES) + 1, "expected one payload per case"
    results = {}
    for (name, _source), payload in zip(CASES, payloads[1:]):
        assert payload.get("ok"), "case %s failed: %r" % (name, payload)
        results[name] = (payload["result"], "\n".join(payload["output"]))
    return results


def host_results():
    interp = make_selfhosted()
    return {
        name: run_bruh0_status(source, interp=interp) for name, source in CASES
    }


class Stage2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.native = native_results()
        cls.host = host_results()

    def test_reference_print(self):
        # print(6*7) works at stage two on both engines: done + "42".
        self.assertEqual(self.native["reference_print"], ("done", "42"))
        self.assertEqual(self.host["reference_print"], self.native["reference_print"])

    def test_section3_shape_bug_matches_oracle(self):
        # The documented bruh0 shape bug (list-of-pairs read as a map,
        # "line 713: map keys must be strings") reproduces identically
        # on the native VM. The bug lives in bruh0's own structural
        # dispatch, not in either engine; native-architecture.md
        # section 3 is the record.
        self.assertEqual(
            self.host["section3_shape_bug"], self.native["section3_shape_bug"]
        )
        status, output = self.native["section3_shape_bug"]
        self.assertEqual(status, "error")
        self.assertIn("map keys must be strings", output)

    def test_failure_status_propagates(self):
        # A failing interpreted program returns "error" to its caller
        # at stage two; status is never swallowed.
        self.assertEqual(self.host["failure_status"], self.native["failure_status"])
        self.assertEqual(self.native["failure_status"][0], "error")

    def test_recursion_agrees(self):
        # Deeper interpreter recursion: same answer on both engines.
        self.assertEqual(self.host["recursion"], self.native["recursion"])
        self.assertEqual(self.native["recursion"], ("done", "144"))

    def test_bruh0_loads_cleanly_native(self):
        # The bootstrap load itself succeeds with no printed output.
        # (Checked implicitly by native_results' payload count; assert
        # the first payload explicitly here.)
        proc = subprocess.Popen(
            NATIVE,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=ROOT,
            env=dict(os.environ),
        )
        blob = json.dumps({"cmd": "run", "source": BRUH0}) + "\n"
        out, err = proc.communicate(blob.encode("utf-8"), timeout=120)
        self.assertEqual(proc.returncode, 0, err[:400].decode("utf-8", "replace"))
        payloads = [json.loads(l) for l in out.decode("utf-8").splitlines() if l.strip()]
        self.assertEqual(len(payloads), 1)
        self.assertTrue(payloads[0]["ok"])
        self.assertEqual(payloads[0]["output"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)