"""The 'bruh compile' CLI subcommand, tested end to end (queue 18).

'bruh compile <program.bru> [--output PATH]' embeds the stage-two
toolchain (bruh0 + compile0) in the native exe and writes the IR for
one file, without ever running the program. This suite pins:

  - IR byte-equality with bru_compile through the agent protocol,
  - --output writes the same IR to a file and prints nothing,
  - exit codes: 0 success, 1 compile error, 2 usage/file errors,
  - CRLF input is normalized to LF,
  - empty and comment-only sources compile to empty IR.

Run from the repo root:  python native/test_cli_compile.py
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
from test_compile0 import BRUH0, CASES, native_agent  # noqa: E402

CLI = [default_exe(), "compile"]

# Fixtures cross-checked against the agent protocol: a spread over
# arithmetic, functions, lists, comments, and boolean conditions.
AGENT_PICKS = ("print_mul", "comment_line", "list_index", "and_cond", "fn_fib")


def run_cli(args, timeout=300):
    """Run 'bruh compile ...'; return (code, stdout, stderr)."""
    proc = subprocess.run(
        CLI + args,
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


class TestCliCompile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="bruh_cli_compile_")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def write(self, name, text):
        path = os.path.join(self.tmp.name, name)
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        return path

    def test_print_mul_gold_ir(self):
        # The IR is the contract: exact instructions, one per line,
        # and the program itself never runs (no "42" on stdout).
        path = self.write("print_mul.bru", "print(6 * 7)")
        code, out, err = run_cli([path])
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")
        self.assertEqual(out, "lbl @__entry\npushi 6\npushi 7\nmul\nprint\n")

    def test_ir_matches_agent_protocol(self):
        # For every picked fixture, the CLI's IR must be byte-equal
        # to bru_compile(source) through the agent protocol.
        picks = [c for c in CASES if c[0] in AGENT_PICKS]
        reqs = [{"cmd": "run", "source": BRUH0}]
        for _name, source, _expected in picks:
            reqs.append(
                {
                    "cmd": "eval",
                    "source": "COMPILE0_PLACEHOLDER",
                }
            )
        # Fill in the eval sources the same way test_compile0 does.
        from test_compile0 import COMPILE0

        import json

        for req, (_name, source, _expected) in zip(reqs[1:], picks):
            req["source"] = (
                COMPILE0
                + "\nprint(bru_compile("
                + json.dumps(source, ensure_ascii=False)
                + "))"
            )
        payloads = native_agent(reqs)
        for payload, (name, source, _expected) in zip(payloads[1:], picks):
            path = self.write(name + ".cli.bru", source)
            code, out, err = run_cli([path])
            self.assertEqual(code, 0, "%s: %s" % (name, err))
            agent_outputs = payload.get("output", [])
            self.assertEqual(len(agent_outputs), 1, name)
            self.assertEqual(out, agent_outputs[0] + "\n", name)

    def test_output_flag_writes_ir_and_prints_nothing(self):
        source = "let l = [1, 2, 3]\nprint(l[1])"
        src_path = self.write("list.bru", source)
        code, stdout_ir, err = run_cli([src_path])
        self.assertEqual(code, 0, err)
        out_path = os.path.join(self.tmp.name, "list.ir")
        code, out, err = run_cli([src_path, "--output", out_path])
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "")
        with open(out_path, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), stdout_ir)

    def test_compile_error_exits_1_with_empty_stdout(self):
        path = self.write("bad.bru", "let = 3")
        code, out, err = run_cli([path])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertTrue(err.startswith("compile error:"), err)

    def test_empty_and_comment_only_compile_to_empty_ir(self):
        for name, source in (("empty.bru", ""), ("comment.bru", "# just a comment\n")):
            path = self.write(name, source)
            code, out, err = run_cli([path])
            self.assertEqual(code, 0, "%s: %s" % (name, err))
            # Empty IR still prints as one (empty) line.
            self.assertEqual(out, "\n")

    def test_crlf_input_normalized_to_lf(self):
        lf = "let x = 2\nx = x + 3\nprint(x)"
        lf_path = self.write("lf.bru", lf)
        crlf_path = self.write("crlf.bru", lf.replace("\n", "\r\n"))
        _c1, lf_out, err1 = run_cli([lf_path])
        _c2, crlf_out, err2 = run_cli([crlf_path])
        self.assertEqual(err1, "")
        self.assertEqual(err2, "")
        self.assertEqual(lf_out, crlf_out)

    def test_usage_and_file_errors_exit_2(self):
        code, out, err = run_cli([])
        self.assertEqual(code, 2)
        self.assertIn("usage", err)
        self.assertEqual(out, "")

        code, out, err = run_cli([os.path.join(self.tmp.name, "nope.bru")])
        self.assertEqual(code, 2)
        self.assertIn("cannot read", err)

        path = self.write("m.bru", "print(1)")
        code, out, err = run_cli(
            [path, "--output", os.path.join(self.tmp.name, "missing", "x.ir")]
        )
        self.assertEqual(code, 2)
        self.assertIn("cannot write", err)


if __name__ == "__main__":
    unittest.main(verbosity=2)