"""Queue 18: the bruh-written compiler, tested end to end.

selfhost/compile0.bru (a bruh compiler for the bruh subset) and
selfhost/irrun0.bru (its textual stack-machine IR interpreter) run on
the native VM through the agent protocol. For every fixture: compile0
emits IR, irrun0 runs the IR, and the printed output must match the
Python host's oracle for the original source. The host stays the
oracle; the bruh-written toolchain is the implementation under test.

Increment 3 extends the fixtures to comments, list literals, postfix
indexing, and/or, and else-if chains, and adds the milestone tests:
the compiler compiles its own source (self-compile), and the compiled
compiler's IR is executed by irrun0 to compile further source
(self-execution).

bru_run() resets its interpreter state on every call, so each request
below is one self-contained bru_run(source) whose source carries the
whole toolchain file plus the call - the same shape the host probes
use (selfhost/run.py).

Run from the repo root:  python native/test_compile0.py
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
from bruh.interpreter import Interpreter  # noqa: E402

NATIVE = [default_exe(), "agent"]
BRUH0 = open(os.path.join(ROOT, "selfhost", "bruh0.bru"), encoding="utf-8").read()
COMPILE0 = open(os.path.join(ROOT, "selfhost", "compile0.bru"), encoding="utf-8").read()
IRRUN0 = open(os.path.join(ROOT, "selfhost", "irrun0.bru"), encoding="utf-8").read()

# (name, bruh source, expected oracle output)
CASES = [
    ("print_mul", "print(6 * 7)", "42"),
    ("let_assign", "let x = 2\nx = x + 3\nprint(x)", "5"),
    ("str_concat", 'print("hello" + " " + "world")', "hello world"),
    (
        "if_else",
        'let n = len("abcd")\nif n > 2 { print("big") } else { print("small") }',
        "big",
    ),
    (
        "while",
        'let i = 0\nlet s = ""\nwhile i < 3 { s = s + "x"\ni = i + 1 }\nprint(s)',
        "xxx",
    ),
    (
        "fn_fib",
        "fn fib(n) { if n < 2 { return n } "
        "return fib(n - 1) + fib(n - 2) }\nprint(fib(12))",
        "144",
    ),
    ("str_len", 'print(str(len("abc")))', "3"),
    ("div", "print(8 / 2)", "4"),
    ("unary", "let x = 0 - 5\nprint(x)", "-5"),
    # --- increment 3: comments, lists, indexing, and/or, else-if ---
    ("comment_line", "# a comment\nprint(1 + 2)", "3"),
    ("list_len", "let l = [1, 2, 3]\nprint(len(l))", "3"),
    ("list_index", "let l = [10, 20, 30]\nprint(l[1])", "20"),
    ("list_concat", "let l = [1]\nl = l + [2]\nprint(len(l))", "2"),
    ("and_cond", 'if true and 1 < 2 { print("yes") }', "yes"),
    ("or_cond", 'if false or "x" == "x" { print("or") }', "or"),
    (
        "else_if",
        'let n = 5\nif n > 9 { print("a") } else if n > 3 { print("b") }'
        ' else { print("c") }',
        "b",
    ),
    ("str_dash", 'let c = "-"\nif c == "-" { print("dash") }', "dash"),
    ("list_bracket", 'let s = "]"\nprint(len(s))', "1"),
    ("str_index", 'print("abc"[1])', "b"),
]

# bru_compile("let = 3") must report a compile error instead of
# producing IR; the position index is a token offset, not a line.
ERRCASE = ("let = 3", "compile error: expected = in let at 0")

# A source that is empty or comment-only tokenizes to no tokens at
# all; bru_compile must return the empty IR, not crash.
EMPTY_CASES = [("", ""), ("# just a comment", "")]

# The IR is part of the contract, not an implementation detail: these
# fixtures pin its exact shape.
GOLD_PRINT_MUL = "lbl @__entry\npushi 6\npushi 7\nmul\nprint"
GOLD_LIST = "lbl @__entry\npushi 1\npushi 2\npushi 3\nmklst 3\nstore l"
LIST_GOLD_SRC = "let l = [1, 2, 3]"

# Self-execution wrapper: the compiler's own IR is run, and inside
# that run the compiler tokenizes a small string.
SELFEXEC_SRC = COMPILE0 + '\nprint(len(c0_tokenize("abc")))'
# c0_tokenize returns a flat [type, value] pair per token, so the
# single id token "abc" yields a 2-element list (checked against the
# host interpreter).
SELFEXEC_EXPECT = "2"


def native_agent(requests):
    """Feed one JSON request per line to the native agent; return payloads."""
    blob = "".join(json.dumps(r) + "\n" for r in requests)
    proc = subprocess.Popen(
        NATIVE,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=ROOT,
        env=dict(os.environ),
    )
    out, err = proc.communicate(blob.encode("utf-8"), timeout=600)
    assert proc.returncode == 0, "native agent failed: %r" % err[:400]
    payloads = [json.loads(l) for l in out.decode("utf-8").splitlines() if l.strip()]
    assert len(payloads) == len(requests), "expected one payload per request"
    for r, payload in zip(requests, payloads):
        assert payload.get("ok"), "request %r failed: %r" % (r.get("cmd"), payload)
    return payloads


def compile_requests():
    """One eval per fixture: bru_run(complete0 + print(bru_compile(src)))."""
    reqs = [{"cmd": "run", "source": BRUH0}]
    for name, source, _expected in CASES:
        reqs.append(
            {
                "cmd": "eval",
                "source": COMPILE0
                + "\nprint(bru_compile("
                + json.dumps(source, ensure_ascii=False)
                + "))",
            }
        )
    reqs.append(
        {
            "cmd": "eval",
            "source": COMPILE0
            + "\nprint(bru_compile("
            + json.dumps(ERRCASE[0], ensure_ascii=False)
            + "))",
        }
    )
    for source, _expected in EMPTY_CASES:
        reqs.append(
            {
                "cmd": "eval",
                "source": COMPILE0
                + "\nprint(bru_compile("
                + json.dumps(source, ensure_ascii=False)
                + "))",
            }
        )
    reqs.append(
        {
            "cmd": "eval",
            "source": COMPILE0
            + "\nprint(bru_compile("
            + json.dumps(LIST_GOLD_SRC, ensure_ascii=False)
            + "))",
        }
    )
    # self-compile: the compiler compiles its own source
    reqs.append(
        {
            "cmd": "eval",
            "source": COMPILE0
            + "\nprint(bru_compile("
            + json.dumps(COMPILE0, ensure_ascii=False)
            + "))",
        }
    )
    # self-execution step 1: IR of (compiler source + wrapper call)
    reqs.append(
        {
            "cmd": "eval",
            "source": COMPILE0
            + "\nprint(bru_compile("
            + json.dumps(SELFEXEC_SRC, ensure_ascii=False)
            + "))",
        }
    )
    return reqs


def run_requests(irs):
    """One eval per compiled IR: bru_run(irrun0 + ir_run(ir))."""
    reqs = [{"cmd": "run", "source": BRUH0}]
    for ir in irs:
        reqs.append(
            {
                "cmd": "eval",
                "source": IRRUN0
                + "\nir_run("
                + json.dumps(ir, ensure_ascii=False)
                + ")",
            }
        )
    return reqs


def host_oracle(source):
    interp = Interpreter()
    interp.run_source(source)
    return "\n".join(interp.output)


class Compile0Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # compile every fixture on the native VM
        payloads = native_agent(compile_requests())
        n = len(CASES)
        cls.irs = {}
        for (name, _source, _expected), payload in zip(CASES, payloads[1 : n + 1]):
            cls.irs[name] = "\n".join(payload["output"])
        cls.err_ir = "\n".join(payloads[n + 1]["output"])
        cls.empty_irs = [
            "\n".join(payloads[n + 2 + k]["output"]) for k in range(len(EMPTY_CASES))
        ]
        cls.list_gold_ir = "\n".join(payloads[n + 2 + len(EMPTY_CASES)]["output"])
        cls.self_ir = "\n".join(payloads[n + 3 + len(EMPTY_CASES)]["output"])
        cls.selfexec_ir = "\n".join(payloads[n + 4 + len(EMPTY_CASES)]["output"])
        # run every produced IR through irrun0 on the native VM
        payloads = native_agent(run_requests([cls.irs[name] for name, _s, _e in CASES]))
        cls.runs = {}
        for (name, _source, _expected), payload in zip(CASES, payloads[1:]):
            cls.runs[name] = (payload["result"], "\n".join(payload["output"]))
        # self-execution step 2: irrun0 runs the compiler's own IR
        payloads = native_agent(
            run_requests([cls.selfexec_ir])
        )
        cls.selfexec = ("\n".join(payloads[1]["output"]))

    def test_print_mul_gold_ir(self):
        # The reference case from the architecture discussion: bruh
        # source in, four IR lines out, entry label first.
        self.assertEqual(self.irs["print_mul"], GOLD_PRINT_MUL)

    def test_list_gold_ir(self):
        # List literals lower to one pushi per element plus mklst.
        self.assertEqual(self.list_gold_ir, GOLD_LIST)

    def test_fib_ir_shape(self):
        # fn bodies are emitted before top-level code, so the fn label
        # opens the IR and the @__entry label separates bodies from the
        # top-level call. Recursive calls target '@' + bare name.
        ir = self.irs["fn_fib"]
        self.assertTrue(ir.startswith("lbl @fib n"))
        self.assertIn("lbl @__entry", ir)
        self.assertGreater(ir.index("lbl @__entry"), ir.index("lbl @fib n"))
        self.assertIn("call @fib 1", ir)

    def test_errcase_reports_compile_error(self):
        # Invalid source yields a compile-error string, not IR, and
        # bru_run itself still completes ("done").
        self.assertEqual(self.err_ir, ERRCASE[1])

    def test_empty_sources_compile_to_empty_ir(self):
        # Empty or comment-only sources must not crash; they compile
        # to the empty IR.
        for (source, _expected), ir in zip(EMPTY_CASES, self.empty_irs):
            with self.subTest(source=source):
                self.assertEqual(ir, "")

    def test_self_compile(self):
        # The milestone: the compiler compiles its own source. The
        # output is IR (function labels for the c0_ internals), not a
        # compile error.
        self.assertFalse(self.self_ir.startswith("compile error:"))
        self.assertIn("lbl @c0_tokenize", self.self_ir)
        self.assertIn("lbl @bru_compile", self.self_ir)
        self.assertIn("call @c0_", self.self_ir)

    def test_roundtrip_matches_host_oracle(self):
        # compile -> irrun0 output equals the Python host's output for
        # the same source. This is the core equivalence claim.
        for name, source, expected in CASES:
            with self.subTest(case=name):
                status, output = self.runs[name]
                self.assertEqual(status, "done")
                self.assertEqual(output, host_oracle(source))
                self.assertEqual(output, expected)

    def test_self_execution(self):
        # The compiler's own IR, executed by irrun0 (itself written
        # in bruh), tokenizes a string and prints its length. This is
        # a bruh-written compiler running as compiled bruh code.
        self.assertEqual(self.selfexec, SELFEXEC_EXPECT)  # "2": one [type, value] pair

    def test_reference_case_anchors(self):
        # print(6 * 7) is the measurement case from the architecture
        # discussion; pin it exactly on the bruh-written toolchain.
        self.assertEqual(self.runs["print_mul"], ("done", "42"))
        self.assertEqual(self.runs["fn_fib"], ("done", "144"))


if __name__ == "__main__":
    unittest.main(verbosity=2)