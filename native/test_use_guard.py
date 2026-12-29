"""Peer review fix 1: `use` only loads .bru modules.

A program with no grants must not be able to read arbitrary files
through `use` (the parse/decode error text could echo file content
back to the program). All three tiers reject a non-.bru target with a
clean error before the file is opened, and the message names neither
the file's content nor a raw Python/Rust exception.

Run from the repo root:  python native/test_use_guard.py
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

MAIN = 'use "secret.txt"\nprint("unreachable")\n'
PROG = 'use "lib.bru"\nprint(str(triple(5)))\n'
LIB = "fn triple(x) { return x * 3 }\n"
SECRET = "SECRET_TOKEN = \"hunter2\"\n"


def native_run(path, vm=False, cwd=None):
    argv = [EXE] + (["--vm"] if vm else []) + [path]
    proc = subprocess.run(argv, capture_output=True, encoding="utf-8",
                          timeout=15, cwd=cwd)
    return proc.returncode, proc.stdout, proc.stderr


class TestUseGuard(unittest.TestCase):
    def test_host_rejects_non_bru_with_clean_error(self):
        sys.path.insert(0, ROOT)
        from bruh.interpreter import Interpreter, BruhError
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "secret.txt").write_text(SECRET, encoding="utf-8")
            interp = Interpreter()
            interp.base_dir = tmp
            with self.assertRaises(BruhError) as cm:
                interp.run_source(MAIN)
            msg = str(cm.exception)
            self.assertIn("not a .bru module", msg)
            self.assertNotIn("hunter2", msg)

    def test_ast_tier_rejects_non_bru_exit_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "secret.txt").write_text(SECRET, encoding="utf-8")
            Path(tmp, "prog.bru").write_text(MAIN, encoding="utf-8")
            code, out, err = native_run("prog.bru", vm=False, cwd=tmp)
            self.assertEqual(code, 1)
            self.assertIn("not a .bru module", out + err)
            self.assertNotIn("hunter2", out + err)

    def test_vm_tier_rejects_non_bru_exit_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "secret.txt").write_text(SECRET, encoding="utf-8")
            Path(tmp, "prog.bru").write_text(MAIN, encoding="utf-8")
            code, out, err = native_run("prog.bru", vm=True, cwd=tmp)
            self.assertEqual(code, 1)
            self.assertIn("not a .bru module", out + err)
            self.assertNotIn("hunter2", out + err)

    def test_runtime_error_in_import_propagates_on_both_tiers(self):
        # Peer review fix 7: the VM tier used to discard every error
        # from the imported file (exit 0, 'unreachable' printed).
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "bad.bru").write_text("let x = 1 / 0\n",
                                            encoding="utf-8")
            Path(tmp, "prog.bru").write_text(
                'use "bad.bru"\nprint("unreachable")\n', encoding="utf-8")
            for vm in (False, True):
                code, out, err = native_run("prog.bru", vm=vm, cwd=tmp)
                self.assertEqual(code, 1, "vm=%s out=%r err=%r" % (vm, out, err))
                self.assertIn("Error:", out + err)
                self.assertNotIn("unreachable", out)

    def test_vm_try_fallback_catches_import_error(self):
        # With the error propagated, try/fallback around use behaves
        # like the host: the fallback runs and the program continues.
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "bad.bru").write_text("let x = 1 / 0\n",
                                            encoding="utf-8")
            Path(tmp, "prog.bru").write_text(
                'try { use "bad.bru" } fallback { print("caught") }\n'
                'print("after")\n', encoding="utf-8")
            code, out, err = native_run("prog.bru", vm=True, cwd=tmp)
            self.assertEqual(code, 0, "stderr=%r" % err)
            self.assertEqual(out.replace("\r\n", "\n"), "caught\nafter\n")

    def test_bru_imports_still_work_on_both_native_tiers(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "lib.bru").write_text(LIB, encoding="utf-8")
            Path(tmp, "prog.bru").write_text(PROG, encoding="utf-8")
            for vm in (False, True):
                code, out, err = native_run("prog.bru", vm=vm, cwd=tmp)
                self.assertEqual((code, out.replace("\r\n", "\n")),
                                 (0, "15\n"), "vm=%s stderr=%r" % (vm, err))


if __name__ == "__main__":
    unittest.main()