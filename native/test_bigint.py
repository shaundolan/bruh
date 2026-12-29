"""Peer review fix 8: exact arbitrary-precision integers in native tiers.

The native engines used to funnel every integer through f64 and saturate
at i64, so print(9007199254740993) printed ...992 and
3037000500 * 3037000500 was silently wrong - contradicting
docs/native-spec.md, which promises arbitrary-precision integers with
"Overflow is an error, never silent wrap". Both native tiers now carry
a sign-magnitude big-integer type (native/bruh/src/bigint.rs, zero
Cargo dependencies) through lexer, AST tier and VM, and agree with the
Python host digit for digit.

Run from the repo root:  python native/test_bigint.py
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

NATIVE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(NATIVE_DIR, ".."))
sys.path.insert(0, NATIVE_DIR)
from run_differential import default_exe  # noqa: E402

EXE = default_exe()

BIG_PROGRAM = (
    "print(9007199254740993)\n"
    "print(3037000500 * 3037000500)\n"
    "print(9223372036854775807 + 1)\n"
    "print(-9223372036854775808 - 1)\n"
    "print(7 % -2)\n"
    "print(-7 % 2)\n"
    "print(num(\"9007199254740993\"))\n"
    "print(9007199254740993 < 9007199254740994)\n"
    "print(9007199254740993 == 9007199254740994)\n"
    "print(-5 < 0)\n"
    "print(123456789012345678901234567890 * 2)\n"
)
EXPECTED = (
    "9007199254740993\n"
    "9223372037000250000\n"
    "9223372036854775808\n"
    "-9223372036854775809\n"
    "-1\n"
    "1\n"
    "9007199254740993\n"
    "true\n"
    "false\n"
    "true\n"
    "246913578024691357802469135780\n"
)


def native_run(path, vm=False):
    argv = [EXE] + (["--vm"] if vm else []) + [path]
    proc = subprocess.run(argv, capture_output=True, encoding="utf-8",
                          timeout=30)
    return proc.returncode, proc.stdout, proc.stderr


def host_run(source):
    import io
    import contextlib
    sys.path.insert(0, ROOT)
    from bruh.interpreter import Interpreter
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        Interpreter().run_source(source)
    return 0, buf.getvalue()


def run_tiers(source):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp, "prog.bru")
        path.write_text(source, encoding="utf-8")
        return (native_run(str(path), vm=False),
                native_run(str(path), vm=True))


class TestBigint(unittest.TestCase):
    def test_host_bigint_exact(self):
        code, out = host_run(BIG_PROGRAM)
        self.assertEqual(code, 0)
        self.assertEqual(out, EXPECTED)

    def test_ast_tier_bigint_exact(self):
        (code, out, err), _ = run_tiers(BIG_PROGRAM)
        self.assertEqual(code, 0, "stderr=%r" % err)
        self.assertNotIn("panic", err.lower())
        self.assertEqual(out.replace("\r\n", "\n"), EXPECTED)

    def test_vm_tier_bigint_exact(self):
        (_, _, _), (code, out, err) = run_tiers(BIG_PROGRAM)
        self.assertEqual(code, 0, "stderr=%r" % err)
        self.assertNotIn("panic", err.lower())
        self.assertEqual(out.replace("\r\n", "\n"), EXPECTED)

    def test_bigint_indexing_and_range(self):
        # Big ints keep working as list indices and as range() bounds.
        source = (
            "let xs = [1, 2, 3, 4]\n"
            "print(xs[3])\n"
            "print(range(2, 5))\n"
            "print(len(xs))\n"
        )
        expected = "4\n[2, 3, 4]\n4\n"
        _, out = host_run(source)
        self.assertEqual(out, expected)
        (code, aout, err), (vcode, vout, verr) = run_tiers(source)
        self.assertEqual(code, 0, "stderr=%r" % err)
        self.assertEqual(vcode, 0, "stderr=%r" % verr)
        self.assertEqual(aout.replace("\r\n", "\n"), expected)
        self.assertEqual(vout.replace("\r\n", "\n"), expected)

    def test_differential_fixture_exists(self):
        # The bigint differential fixture must stay registered so every
        # harness run pins host/ast/vm agreement on exact integers.
        fixture = os.path.join(NATIVE_DIR, "fixtures", "bigint.bru")
        self.assertTrue(os.path.exists(fixture))
        from run_differential import FIXTURES
        self.assertIn(os.path.abspath(fixture),
                      [os.path.abspath(f) for f in FIXTURES])


if __name__ == "__main__":
    unittest.main()