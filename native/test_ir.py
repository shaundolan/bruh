"""Native VM regressions. Build release, then run python native/test_ir.py."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from run_differential import ROOT, default_exe, host_run, native_run


class NativeIR(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "input.bru"
        self.trace = Path(tmp.name) / "record.jsonl"
        self.exe = default_exe()

    def cli(self, *args):
        return subprocess.run([self.exe, *args], capture_output=True,
                              encoding="utf-8", timeout=15)

    def compare(self, program):
        self.source.write_text(program + "\n", encoding="utf-8")
        expected = host_run(self.source)
        for vm in (False, True):
            with self.subTest(vm=vm):
                self.assertEqual(native_run(self.exe, self.source, vm=vm), expected)

    def record(self, source, each=1, flags=(), status=0):
        self.source.write_text(source + "\n", encoding="utf-8")
        result = self.cli("--vm", "--snapshot-out", self.trace, "--snapshot-each",
                          str(each), *flags, self.source)
        self.assertEqual(result.returncode, status, result.stderr)
        lines = self.trace.read_text(encoding="utf-8").split("\n")
        self.assertEqual(lines.pop(), "")
        rows = [json.loads(line) for line in lines]
        end = rows[-1]
        self.assertEqual((end["end"], end["each"]), (2, each))
        self.assertEqual(len(rows) - 1, end["ticks"] // each)
        self.assertEqual(end["error"] is None, status == 0)
        return rows

    def verify(self, status=0):
        result = self.cli("verify", self.source, self.trace)
        self.assertEqual(result.returncode, status, (result.stdout, result.stderr))
        if status == 0:
            self.assertTrue(result.stdout.startswith("trace matched: "))
            self.assertEqual(result.stderr, "")
        else:
            self.assertEqual(result.stdout, "")
        return result

    def test_nested_caller_keeps_locals(self):
        self.compare("fn id(x) { return x }\nif true { if true { let keep = 7\n"
                     "print(id(1))\nprint(keep) } }")

    def test_return_and_fallback_restore_loops(self):
        for program in (
            "fn head(xs) { for v in xs { return v } }\n"
            "for n in [1,2,3] { print(head([9])) }",
            'for n in [1,2,3] { try { for v in [1] { error("stop") } }'
            ' fallback { print(n) } }',
            "for n in [1,2,3] { for v in [1,2] { print(n) break } }",
            'for n in [1,2,3] { try { if n == 2 { continue } print(n) }'
            ' fallback { print("unexpected") } }',
        ):
            with self.subTest(program=program):
                self.compare(program)

    def test_bootstrap(self):
        program = (Path(ROOT) / "selfhost/bruh0.bru").read_text(encoding="utf-8")
        self.compare(program + '\nprint(bru_run("print(6 * 7)"))')
        self.assertEqual(host_run(self.source), (0, "42\ndone\n", ""))

    def test_index_assignment_preserves_siblings(self):
        self.compare('let grid = [[1,2],[3,4]]\ngrid[0][1] = 9\nprint(grid)')
        self.compare('let m = {"a":[{"b":2}],"c":7}\nm["a"][-1]["b"] = 8\nprint(m)')
        self.compare('let a = [[1],[2]]\ntry { a[5][0] = 9 } fallback { print(a) }')

    def test_duplicate_key_keeps_first_position_and_last_value(self):
        self.compare('let m = {"a":1,"b":2,"a":3}\nprint(m["a"])\nprint(keys(m))')

    def test_exact_budget_and_invalid_flags(self):
        for n in (0, 1, 2, 3):
            with self.subTest(budget=n):
                status = int(n < 2)
                end = self.record("let x = 1", flags=("--budget", str(n)), status=status)[-1]
                self.assertEqual(end["ticks"], min(n, 2))
                replay = self.verify(status)
                if status:
                    self.assertIn("trace matched, execution failed", replay.stderr)
        self.assertEqual(self.cli("--budget", "1", self.source).returncode, 2)
        self.assertEqual(self.cli("--vm", "--snapshot-each", "3", self.source).returncode, 2)

    def test_output_before_trap_and_blank_lines(self):
        self.compare('print("before")\nerror("stop")')
        self.compare('print("")\nprint(7)\nprint("")')

    def test_replay_compares_state_and_suppresses_program_prints(self):
        self.record('print(6 * 7)')
        self.assertNotIn("42\n", self.verify().stdout)
        self.source.write_text('print(6 + 7)\n', encoding="utf-8")
        self.assertIn("mismatch", self.verify(1).stderr)

    def test_sparse_trace_checks_tail_and_distinguishes_failure(self):
        self.record('print(6 / 1)', each=3)
        self.source.write_text('print(6 / 0)\n', encoding="utf-8")
        self.assertNotIn("trace matched", self.verify(1).stderr)
        self.record('print(6 / 0)', each=3, status=1)
        self.assertIn("trace matched, execution failed", self.verify(1).stderr)

    def test_end_only_trace_covers_output_and_last_store(self):
        for a, b in [('print(42)', 'print(13)'), ('let x = 1', 'let y = 1')]:
            with self.subTest(program=a):
                self.assertEqual(len(self.record(a, each=100)), 1)
                self.assertIn("outcome=ok", self.cli("inspect", self.trace).stdout)
                self.verify()
                self.source.write_text(b + "\n", encoding="utf-8")
                self.assertIn("mismatch", self.verify(1).stderr)

    def test_editing_state_or_dropping_a_sample_fails(self):
        rows = self.record("let x = 1\nprint(x)")
        for field in ("stack", "frames", "grants", "calls", "loops", "traps"):
            with self.subTest(field=field):
                edited = [dict(rows[0], **{field: ["changed"]})] + rows[1:]
                self.trace.write_text("".join(json.dumps(row, separators=(",", ":")) + "\n"
                                              for row in edited), encoding="utf-8")
                self.assertIn("mismatch", self.verify(1).stderr)
        self.trace.write_text("".join(json.dumps(row, separators=(",", ":")) + "\n"
                                      for row in rows[1:]), encoding="utf-8")
        self.assertIn("mismatch", self.verify(1).stderr)

    def test_inspect_legacy_and_reject_incomplete_verification(self):
        self.record("print(42)")
        line = self.trace.read_text(encoding="utf-8").splitlines()[0]
        self.trace.write_text(line + "\n", encoding="utf-8")
        self.assertEqual(self.cli("inspect", self.trace, "--seq", "0").returncode, 0)
        self.assertIn("regenerate", self.verify(1).stderr)
        self.trace.write_text(line + "junk\n", encoding="utf-8")
        result = self.cli("inspect", self.trace)
        self.assertEqual(result.returncode, 1)
        self.assertIn("line 1", result.stderr)

    def test_unicode_large_float_and_unsigned_budget(self):
        self.record('let x = "café"\nlet y = num("1e20")\nprint(x)\nprint(y)',
                    flags=("--budget", str(2**64 - 1)))
        self.verify()
        detail = self.cli("inspect", self.trace)
        self.assertEqual(detail.returncode, 0, detail.stderr)
        self.assertIn("café", detail.stdout)
        self.assertIn("1e20", detail.stdout)
        self.assertEqual(self.cli("inspect", self.trace, "--all").returncode, 0)


if __name__ == "__main__":
    unittest.main()
