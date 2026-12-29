"""The 'bruh run' CLI verb, tested end to end (queue 20).

'bruh run <program.bru> [--goal NAME] [--grant NAME]...' executes a
.bru application on the VM tier without Python: prints go straight to
stdout and an optional goal runs afterwards. This suite pins:

  - stdout byte-equality with the host oracle
    (python -m bruh.repl run) for the calc.bru goals, with the
    --grant remember --grant recall flags calc.bru needs natively
    (AU-1: the native runtime starts with an empty grant set),
  - the AU-1 safety gate: without grants the capability statement
    fails at runtime with exit 1 and the native 'Error:' prefix,
  - exit codes: 0 success, 1 runtime/goal errors, 2 usage/file errors,
  - grant de-duplication, and
  - stdout parity between 'bruh run' and 'bruh --vm' on the same
    program (the run verb is the VM tier with prints uncaptured).

Run from the repo root:  python native/test_run_app.py
"""
import os
import subprocess
import sys
import tempfile
import unittest

NATIVE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(NATIVE_DIR, ".."))
sys.path.insert(0, NATIVE_DIR)
from run_differential import default_exe  # noqa: E402

NATIVE_RUN = [default_exe(), "run"]
HOST_RUN = [sys.executable, "-m", "bruh.repl", "run"]
CALC = os.path.join("apps", "calc.bru")
CALC_GRANTS = ["--grant", "remember", "--grant", "recall"]


def host_env():
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = ROOT
    return env


def norm(text):
    """Platform newline conversion, as run_differential.py applies:
    the host's text-mode stdout emits CRLF on Windows while the native
    exe emits LF; the comparison is about content, not line endings.
    """
    return text.replace("\r\n", "\n")


def run_native(args, timeout=300):
    """Run 'bruh run ...'; return (code, stdout, stderr)."""
    proc = subprocess.run(
        NATIVE_RUN + args,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=ROOT,
        env=dict(os.environ),
        timeout=timeout,
    )
    return (
        proc.returncode,
        proc.stdout.decode("utf-8"),
        proc.stderr.decode("utf-8"),
    )


def run_host(args, timeout=300):
    """Run 'python -m bruh.repl run ...'; return (code, stdout, stderr)."""
    proc = subprocess.run(
        HOST_RUN + args,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=ROOT,
        env=host_env(),
        timeout=timeout,
    )
    return (
        proc.returncode,
        proc.stdout.decode("utf-8"),
        proc.stderr.decode("utf-8"),
    )


class TestRunAppGoals(unittest.TestCase):
    def check_goal_matches_host(self, goal):
        n_code, n_out, n_err = run_native([CALC, "--goal", goal] + CALC_GRANTS)
        h_code, h_out, h_err = run_host([CALC, "--goal", goal])
        self.assertEqual(n_code, 0, n_err)
        self.assertEqual(h_code, 0)
        self.assertEqual(norm(n_out), norm(h_out))
        self.assertIn("goal '" + goal + "' completed", n_out)
        return n_out

    def test_compute_2_plus_2_matches_host(self):
        out = self.check_goal_matches_host("compute_2_plus_2")
        self.assertIn("2 + 2 = 4", out)

    def test_safe_divide_by_zero_matches_host(self):
        out = self.check_goal_matches_host("safe_divide_by_zero")
        self.assertIn("recovered", out)

    def test_reset_goal_matches_host(self):
        self.check_goal_matches_host("reset")


class TestRunAppCapabilityGate(unittest.TestCase):
    def test_no_grants_denial_exit_1(self):
        # AU-1: the native runtime starts with an empty grant set, so
        # calc.bru's 'capability remember' fails at line 27 and the
        # program never reaches its goals. The native Error: prefix and
        # exit code 1 are the documented divergence from the host,
        # whose default registry already exposes remember/recall.
        code, out, err = run_native([CALC, "--goal", "compute_2_plus_2"])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertTrue(err.startswith("Error: "), err)
        self.assertIn("capability 'remember'", err)

    def test_unknown_goal_exit_1(self):
        code, out, err = run_native(
            [CALC, "--goal", "nope"] + CALC_GRANTS
        )
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("no such goal", err)

    def test_grant_dedup(self):
        code, out, err = run_native(
            [CALC, "--goal", "compute_2_plus_2"]
            + ["--grant", "remember", "--grant", "remember",
               "--grant", "recall"]
        )
        self.assertEqual(code, 0, err)
        self.assertIn("2 + 2 = 4", out)


class TestRunAppUsageErrors(unittest.TestCase):
    def assert_usage(self, args):
        code, out, err = run_native(args)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("usage: bruh run", err)

    def test_no_arguments(self):
        self.assert_usage([])

    def test_goal_without_name(self):
        self.assert_usage([CALC, "--goal"])

    def test_goal_with_flag_value(self):
        self.assert_usage([CALC, "--goal", "--grant"])

    def test_duplicate_goal(self):
        self.assert_usage(
            [CALC, "--goal", "reset", "--goal", "reset"]
        )

    def test_extra_positional(self):
        self.assert_usage([CALC, "extra.bru"])

    def test_grant_without_name(self):
        code, out, err = run_native([CALC, "--grant"])
        self.assertEqual(code, 2)
        self.assertIn("--grant requires a capability name", err)

    def test_unknown_grant_exit_2(self):
        code, out, err = run_native([CALC, "--grant", "bogus"])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("unknown capability 'bogus'", err)

    def test_missing_file_exit_2(self):
        code, out, err = run_native(["nope.bru"])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertTrue(err.startswith("Error: cannot read "), err)

    def test_parse_error_exit_1(self):
        with tempfile.TemporaryDirectory(prefix="bruh_run_app_") as tmp:
            path = os.path.join(tmp, "broken.bru")
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write("let x = ")
            code, out, err = run_native([path])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertTrue(err.startswith("Error: "), err)


class TestRunAppPlainPrograms(unittest.TestCase):
    def test_plain_program_prints(self):
        with tempfile.TemporaryDirectory(prefix="bruh_run_app_") as tmp:
            path = os.path.join(tmp, "hello.bru")
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write("print(6 * 7)\nprint(len(\"abcd\"))\n")
            code, out, err = run_native([path])
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "42\n4\n")

    def run_vm(self, args, cwd=ROOT, timeout=300):
        proc = subprocess.run(
            [default_exe(), "--vm"] + args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            env=dict(os.environ),
            timeout=timeout,
        )
        return (
            proc.returncode,
            proc.stdout.decode("utf-8"),
            proc.stderr.decode("utf-8"),
        )

    def test_run_matches_vm_plain_program(self):
        with tempfile.TemporaryDirectory(prefix="bruh_run_app_") as tmp:
            path = os.path.join(tmp, "hello.bru")
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write("print(6 * 7)\nprint(len(\"abcd\"))\n")
            r_code, r_out, _ = run_native([path])
            v_code, v_out, _ = self.run_vm([path])
        self.assertEqual(r_code, 0)
        self.assertEqual(v_code, 0)
        self.assertEqual(r_out, v_out)

    def test_run_matches_vm_use_main_fixture(self):
        # 'bruh run' resolves `use` against the application's own
        # directory (host run_file base_dir parity), so the fixture
        # loads correctly even from the repo root; the --vm verb keeps
        # the cwd convention (run_differential pins cwd to the fixture
        # dir), so both runs land on the same output.
        fixture = os.path.join(ROOT, "native", "fixtures", "use_main.bru")
        r_code, r_out, r_err = run_native([fixture])
        v_code, v_out, v_err = self.run_vm(
            [fixture], cwd=os.path.join(ROOT, "native", "fixtures")
        )
        self.assertEqual(r_code, 0, r_err)
        self.assertEqual(v_code, 0, v_err)
        self.assertEqual(r_out, v_out)
        self.assertIn("main: done", r_out)

    def test_run_matches_host_plain_program(self):
        with tempfile.TemporaryDirectory(prefix="bruh_run_app_") as tmp:
            path = os.path.join(tmp, "hello.bru")
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write("print(6 * 7)\nprint(len(\"abcd\"))\n")
            r_code, r_out, _ = run_native([path])
            h_code, h_out, _ = run_host([path])
        self.assertEqual(r_code, 0)
        self.assertEqual(h_code, 0)
        self.assertEqual(norm(r_out), norm(h_out))


if __name__ == "__main__":
    unittest.main(verbosity=2)