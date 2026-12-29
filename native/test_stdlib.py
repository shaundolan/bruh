"""Golden tests for the slice-1 pure stdlib (stdlib/bruh_std.bru).

Pins the contract in docs/stdlib-spec.md against the native runtime:

- every documented result and every exact error message for all 15
  std_ functions (section 5); error assertions check the message
  suffix, never the line number (SL-3 prelude offset);
- SL-2a: the stdlib source contains no `print(`;
- SL-1: the stdlib source defines exactly the 15 spec function names,
  all prefixed `std_`.

Each probe is evaluated as stdlib source + probe expression, with all
probes batched through ONE native agent process.

Run from the repo root: python native/test_stdlib.py
"""
import io
import json
import os
import subprocess
import sys
import unittest

NATIVE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(NATIVE_DIR, ".."))
sys.path.insert(0, NATIVE_DIR)
from run_differential import default_exe

STDLIB_PATH = os.path.join(ROOT, "stdlib", "bruh_std.bru")

SPEC_FUNCTIONS = [
    "std_reverse", "std_contains", "std_find", "std_slice", "std_sum",
    "std_max", "std_min", "std_join", "std_split", "std_trim",
    "std_replace", "std_starts_with", "std_ends_with", "std_has",
    "std_keys_sorted",
]

# (function, probe expression, expectation). Expectation is either the
# expected rendered result string, or ("error", message suffix).
PROBES = [
    # std_reverse
    ("std_reverse", "std_reverse([3, 1, 2])", "[2, 1, 3]"),
    ("std_reverse", "let xs = [3, 1, 2]\nstd_reverse(xs)\nxs == [3, 1, 2]",
     "true"),
    ("std_reverse", "len(std_reverse([])) == 0", "true"),
    # std_contains
    ("std_contains", "std_contains([1, 2, 3], 2)", "true"),
    ("std_contains", "std_contains([[1], {\"a\": 1}], [1])", "true"),
    ("std_contains", "std_contains([1, 2], 3)", "false"),
    # std_find
    ("std_find", "std_find([10, 20, 30], 20)", "1"),
    ("std_find", "std_find([10, 20], 99)", "-1"),
    # std_slice
    ("std_slice", "std_slice([1, 2, 3, 4], 1, 3)", "[2, 3]"),
    ("std_slice", "std_slice([1, 2, 3, 4], -2, -1)", "[3]"),
    ("std_slice", "std_slice([1, 2], 2, 2) == []", "true"),
    ("std_slice", "std_slice([1, 2], 2, 1)",
     ("error", "std_slice: bad range")),
    ("std_slice", "std_slice([1, 2], 0, 5)",
     ("error", "std_slice: bad range")),
    ("std_slice", "std_slice([1, 2], -5, 2)",
     ("error", "std_slice: bad range")),
    # std_sum
    ("std_sum", "std_sum([1, 2, 3])", "6"),
    ("std_sum", "std_sum([])", "0"),
    ("std_sum", "std_sum([1.5, 2.5]) == 4", "true"),
    ("std_sum", "std_sum([1, \"2\"])",
     ("error", "std_sum: non-numeric element")),
    ("std_sum", "std_sum([true])",
     ("error", "std_sum: non-numeric element")),
    ("std_sum", "std_sum([[1]])",
     ("error", "std_sum: non-numeric element")),
    # std_max
    ("std_max", "std_max([3, 1, 2])", "3"),
    ("std_max", "std_max([])", ("error", "std_max: empty list")),
    # std_min
    ("std_min", "std_min([3, 1, 2])", "1"),
    ("std_min", "std_min([])", ("error", "std_min: empty list")),
    # std_join
    ("std_join", "std_join([1, \"a\", [2]], \"-\")", "1-a-[2]"),
    ("std_join", "std_join([], \",\") == \"\"", "true"),
    ("std_join", "std_join([1, 2, 3], \", \")", "1, 2, 3"),
    # std_split
    ("std_split", "std_split(\"a,b,c\", \",\") == [\"a\", \"b\", \"c\"]",
     "true"),
    ("std_split", "std_split(\"\", \",\") == [\"\"]", "true"),
    ("std_split", "std_split(\"abc\", \",\") == [\"abc\"]", "true"),
    ("std_split", "std_split(\"a,,b\", \",\") == [\"a\", \"\", \"b\"]",
     "true"),
    ("std_split", "std_split(\"abc\", \"ab\")",
     ("error", "std_split: sep must be one character")),
    ("std_split", "std_split(\"abc\", \"\")",
     ("error", "std_split: sep must be one character")),
    # std_trim
    ("std_trim", "std_trim(\"  hi  \")", "hi"),
    ("std_trim", "std_trim(\"\\t\\n ab \\r\\n\") == \"ab\"", "true"),
    ("std_trim", "std_trim(\"\") == \"\"", "true"),
    # std_replace
    ("std_replace", "std_replace(\"aXbXc\", \"X\", \"-\")", "a-b-c"),
    ("std_replace", "std_replace(\"abcabc\", \"abc\", \"x\")", "xx"),
    ("std_replace", "std_replace(\"aaa\", \"aa\", \"b\")", "ba"),
    ("std_replace", "std_replace(\"abc\", \"z\", \"y\")", "abc"),
    ("std_replace", "std_replace(\"abc\", \"\", \"x\")",
     ("error", "std_replace: empty pattern")),
    # std_starts_with
    ("std_starts_with", "std_starts_with(\"bruh\", \"bru\")", "true"),
    ("std_starts_with", "std_starts_with(\"bruh\", \"\")", "true"),
    ("std_starts_with", "std_starts_with(\"bruh\", \"xx\")", "false"),
    ("std_starts_with", "std_starts_with(\"ab\", \"abc\")", "false"),
    # std_ends_with
    ("std_ends_with", "std_ends_with(\"bruh\", \"uh\")", "true"),
    ("std_ends_with", "std_ends_with(\"bruh\", \"\")", "true"),
    ("std_ends_with", "std_ends_with(\"bruh\", \"br\")", "false"),
    # std_has
    ("std_has", "std_has({\"a\": 1, \"b\": 2}, \"b\")", "true"),
    ("std_has", "std_has({\"a\": 1}, \"z\")", "false"),
    ("std_has", "let m = {\"a\": 1}\nstd_has(m, \"a\")\nm == {\"a\": 1}",
     "true"),
    # std_keys_sorted
    ("std_keys_sorted",
     "std_keys_sorted({\"b\": 1, \"a\": 2, \"c\": 3}) == [\"a\", \"b\", \"c\"]",
     "true"),
    ("std_keys_sorted", "len(std_keys_sorted({})) == 0", "true"),
]


def stdlib_source():
    with io.open(STDLIB_PATH, encoding="utf-8") as fh:
        return fh.read()


def agent_eval(sources):
    """Evaluate sources in one native agent process; tolerate errors."""
    reqs = [{"cmd": "eval", "source": s} for s in sources]
    blob = "".join(json.dumps(r) + "\n" for r in reqs)
    proc = subprocess.Popen(
        [default_exe(), "agent"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        cwd=ROOT, env=dict(os.environ),
    )
    out, _err = proc.communicate(blob.encode("utf-8"), timeout=300)
    lines = [l for l in out.decode("utf-8").splitlines() if l.strip()]
    assert len(lines) == len(sources), (len(lines), len(sources))
    return [json.loads(line) for line in lines]


class StdlibGoldenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stdlib = stdlib_source()
        srcs = [cls.stdlib + "\n" + p for (_f, p, _e) in PROBES]
        cls.payloads = agent_eval(srcs)

    def check(self, func):
        checked = 0
        for (name, probe, expect), payload in zip(PROBES, self.payloads):
            if name != func:
                continue
            checked += 1
            label = probe.replace("\n", "\\n")
            if isinstance(expect, tuple):
                self.assertFalse(payload.get("ok"),
                                 "expected error for %r, got %r"
                                 % (label, payload))
                self.assertTrue(payload.get("error", "").endswith(expect[1]),
                                "%r: error %r does not end with %r"
                                % (label, payload.get("error"), expect[1]))
            else:
                self.assertTrue(payload.get("ok"),
                                "expected result for %r, got error %r"
                                % (label, payload.get("error")))
                self.assertEqual(payload.get("result"), expect,
                                 "wrong result for %r" % label)
        self.assertGreater(checked, 0, "no probes for %s" % func)

    def test_std_reverse(self):
        self.check("std_reverse")

    def test_std_contains(self):
        self.check("std_contains")

    def test_std_find(self):
        self.check("std_find")

    def test_std_slice(self):
        self.check("std_slice")

    def test_std_sum(self):
        self.check("std_sum")

    def test_std_max(self):
        self.check("std_max")

    def test_std_min(self):
        self.check("std_min")

    def test_std_join(self):
        self.check("std_join")

    def test_std_split(self):
        self.check("std_split")

    def test_std_trim(self):
        self.check("std_trim")

    def test_std_replace(self):
        self.check("std_replace")

    def test_std_starts_with(self):
        self.check("std_starts_with")

    def test_std_ends_with(self):
        self.check("std_ends_with")

    def test_std_has(self):
        self.check("std_has")

    def test_std_keys_sorted(self):
        self.check("std_keys_sorted")

    def test_every_spec_function_covered(self):
        covered = {name for (name, _p, _e) in PROBES}
        self.assertEqual(sorted(covered), sorted(SPEC_FUNCTIONS))

    def test_no_print_in_stdlib(self):
        # SL-2a: the stdlib never prints.
        self.assertNotIn("print(", self.stdlib)

    def test_function_set_matches_spec(self):
        # SL-1: exactly the 15 std_ functions, no shadowing of builtins.
        import re
        names = re.findall(r"(?m)^fn\s+(\w+)", self.stdlib)
        self.assertEqual(sorted(names), sorted(SPEC_FUNCTIONS))
        for name in names:
            self.assertTrue(name.startswith("std_"), name)


if __name__ == "__main__":
    unittest.main(verbosity=2)