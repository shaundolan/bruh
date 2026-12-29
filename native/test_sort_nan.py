"""Peer review fix 9: sort() must not panic on NaN.

The native sort used unwrap() on the result of partial_cmp, so a list
containing NaN panicked the process (exit 101) - in agent mode that
killed the agent. NaN comparisons are now treated as Equal and the
stable sort keeps the list intact, matching the host, whose sorted()
also accepts NaN without raising. All three tiers must exit 0 and
produce the same output.

Run from the repo root:  python native/test_sort_nan.py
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

NAN_SORT = (
    'let b = num("nan")\n'
    "print(sort([3, b, 1, 2]))\n"
    'print("done")\n'
)
EXPECTED = '[3, nan, 1, 2]\ndone\n'


def native_run(path, vm=False):
    argv = [EXE] + (["--vm"] if vm else []) + [path]
    proc = subprocess.run(argv, capture_output=True, encoding="utf-8",
                          timeout=15)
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


class TestSortNan(unittest.TestCase):
    def test_host_sort_nan(self):
        code, out = host_run(NAN_SORT)
        self.assertEqual(code, 0)
        self.assertEqual(out, EXPECTED)

    def test_ast_tier_sort_nan_no_panic(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "prog.bru")
            path.write_text(NAN_SORT, encoding="utf-8")
            code, out, err = native_run(str(path), vm=False)
            self.assertEqual(code, 0, "stderr=%r" % err)
            self.assertNotIn("panic", err.lower())
            self.assertEqual(out.replace("\r\n", "\n"), EXPECTED)

    def test_vm_tier_sort_nan_no_panic(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "prog.bru")
            path.write_text(NAN_SORT, encoding="utf-8")
            code, out, err = native_run(str(path), vm=True)
            self.assertEqual(code, 0, "stderr=%r" % err)
            self.assertNotIn("panic", err.lower())
            self.assertEqual(out.replace("\r\n", "\n"), EXPECTED)

    def test_sort_mixed_types_still_errors_cleanly(self):
        # The NaN fix must not disturb the existing type check.
        source = 'print(sort([1, "a"]))\n'
        sys.path.insert(0, ROOT)
        from bruh.interpreter import Interpreter, BruhError
        with self.assertRaises(BruhError):
            Interpreter().run_source(source)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "prog.bru")
            path.write_text(source, encoding="utf-8")
            for vm in (False, True):
                code, out, err = native_run(str(path), vm=vm)
                self.assertEqual(code, 1, "vm=%s out=%r err=%r"
                                 % (vm, out, err))


if __name__ == "__main__":
    unittest.main()