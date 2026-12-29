"""Differential tests for the native `bruh agent` protocol loop.

Compares the native runtime (native/bruh/target/release/bruh.exe agent)
against the Python host oracle (python -m bruh.repl agent) on the
machine-readable agent protocol, focusing on AU-1 capability enforcement.

Known, documented divergences (deliberately NOT asserted as equal):
  * the host `features` command lists 8 commands (it includes `inspect`);
    the native loop ships 7 and does not yet implement `inspect`;
  * the host bad-JSON error embeds the Python exception text; the native
    parser emits its own message after the shared 'bad JSON: ' prefix;
  * lone surrogates in JSON strings become U+FFFD natively.

Run from the repo root:
    python native/test_agent.py
"""

import json
import os
import subprocess
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
from run_differential import ROOT, default_exe  # noqa: E402

NATIVE = [default_exe(), "agent"]
HOST = [sys.executable, "-m", "bruh.repl", "agent"]


def host_env():
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = ROOT
    return env


def run_session(argv, extra_args=(), requests=(), timeout=30):
    """Feed requests (dicts are json.dumps'd; strings pass through raw)
    to an agent process and return (returncode, list_of_parsed_payloads).
    """
    cmd = list(argv) + list(extra_args)
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=ROOT,
        env=host_env() if argv is HOST else dict(os.environ),
    )
    blob = "".join(
        (r if isinstance(r, str) else json.dumps(r) + "\n") for r in requests
    )
    try:
        out, err = proc.communicate(blob.encode("utf-8"), timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate()
        raise AssertionError("agent process timed out: %r" % (cmd,))
    payloads = []
    for line in out.decode("utf-8").splitlines():
        line = line.strip()
        if line:
            payloads.append(json.loads(line))
    return proc.returncode, payloads


def one_side(argv, extra_args=(), requests=()):
    _, payloads = run_session(argv, extra_args, requests)
    assert len(payloads) == 1, "expected exactly one payload, got %r" % payloads
    return payloads[0]


class AgentProtocolTests(unittest.TestCase):
    def diff(self, requests, extra_args=()):
        """Run the same session against host and native; assert the parsed
        payloads are identical; return the native payloads."""
        _, host_payloads = run_session(HOST, (), requests)
        rc, native_payloads = run_session(NATIVE, extra_args, requests)
        self.assertEqual(rc, 0)
        self.assertEqual(native_payloads, host_payloads)
        return native_payloads

    # ------------------------------------------------------------------
    # features
    # ------------------------------------------------------------------
    def test_features_native_shape(self):
        p = one_side(NATIVE, requests=[{"cmd": "features"}])
        self.assertTrue(p["ok"])
        self.assertEqual(p["schema"], 1)
        self.assertEqual(
            p["commands"],
            ["audit", "describe", "eval", "features", "goal", "new", "run"],
        )

    def test_features_matches_host_except_inspect(self):
        hp = one_side(HOST, requests=[{"cmd": "features"}])
        np_ = one_side(NATIVE, requests=[{"cmd": "features"}])
        self.assertEqual(hp["schema"], np_["schema"])
        self.assertEqual(
            hp["commands"],
            sorted(np_["commands"] + ["inspect"]),
        )

    # ------------------------------------------------------------------
    # eval / run result semantics (differential)
    # ------------------------------------------------------------------
    def test_eval_results_differential(self):
        cases = [
            {"cmd": "eval", "source": "1 + 2"},
            {"cmd": "eval", "source": "if true { 7 } else { 8 }"},
            {"cmd": "eval", "source": "fn f() {\n 1\n 2\n}\nf()"},
            {"cmd": "eval", "source": "fn f() {\n return 5\n}\nf()"},
            {"cmd": "eval", "source": "print(1)"},
            {"cmd": "eval", "source": ""},
            {"cmd": "eval", "source": "let a = [1, 2]\na"},
            {"cmd": "eval", "source": "let x = 5"},
        ]
        for req in cases:
            with self.subTest(source=req["source"]):
                np_ = one_side(NATIVE, requests=[req])
                hp = one_side(HOST, requests=[req])
                self.assertEqual(np_, hp)
                self.assertTrue(np_["ok"])

    def test_run_has_no_result_key(self):
        req = {"cmd": "run", "source": "print(41)\nprint(41 + 1)"}
        np_ = one_side(NATIVE, requests=[req])
        hp = one_side(HOST, requests=[req])
        self.assertEqual(np_, hp)
        self.assertEqual(np_["output"], ["41", "42"])
        self.assertNotIn("result", np_)

    def test_persistence_across_requests(self):
        reqs = [{"cmd": "eval", "source": "let a = 5"},
                {"cmd": "eval", "source": "a * 2"}]
        np_ = self.diff(reqs)
        self.assertEqual(np_[1]["result"], "10")

    # ------------------------------------------------------------------
    # AU-1 capability enforcement
    # ------------------------------------------------------------------
    def test_two_sided_gate(self):
        # AU-1 embedder-owned registry: native starts with NO grants, so a
        # program cannot grant itself even a capability the host ships by
        # default. (Deliberately NOT differential: the host's default
        # registry contains `recall`, so the host would allow it.)
        reqs = [
            {"cmd": "eval", "source": "capability recall\nrecall(\"k\")"},
        ]
        np_ = one_side(NATIVE, requests=reqs)
        self.assertFalse(np_["ok"])
        self.assertIn("the program cannot grant itself capabilities",
                      np_["error"])

    def test_grant_and_audit_trail(self):
        reqs = [
            {"cmd": "eval", "source": "capability remember\nremember(\"k\", 1)"},
            {"cmd": "eval", "source": "recall(\"k\")"},
            {"cmd": "audit"},
        ]
        np_ = self.diff(reqs, extra_args=["--grant", "remember"])
        audit = np_[2]["result"]
        names = [(e["event"], e["name"]) for e in audit]
        self.assertIn(("capability_granted", "remember"), names)
        self.assertIn(("capability_call", "remember"), names)

    def test_denied_capability_and_safety_gate(self):
        reqs = [
            {"cmd": "eval", "source": "capability filesystem\nprint(\"x\")"},
            {"cmd": "audit"},
        ]
        np_ = self.diff(reqs)
        self.assertFalse(np_[0]["ok"])
        self.assertIn("cannot grant itself capabilities", np_[0]["error"])
        events = [(e["event"], e["name"]) for e in np_[1]["result"]]
        self.assertIn(("capability_denied", "filesystem"), events)

    def test_wrapped_arity_error(self):
        reqs = [
            {"cmd": "eval", "source": "capability remember\nremember(1)"},
        ]
        np_ = self.diff(reqs, extra_args=["--grant", "remember"])
        self.assertFalse(np_[0]["ok"])
        self.assertEqual(
            np_[0]["error"],
            "line 2: capability 'remember' failed: "
            "remember(key, value) takes 2 arguments",
        )

    def test_key_coercion(self):
        reqs = [
            {"cmd": "eval", "source": "capability remember\ncapability recall"},
            {"cmd": "eval", "source": "remember(5, 1)"},
            {"cmd": "eval", "source": "recall(5)"},
            {"cmd": "eval", "source": "remember(true, \"x\")"},
            {"cmd": "eval", "source": "recall(true)"},
            {"cmd": "eval", "source": "remember(1.5, \"y\")"},
            {"cmd": "eval", "source": "recall(\"1.5\")"},
        ]
        np_ = self.diff(reqs, extra_args=["--grant", "remember",
                                           "--grant", "recall"])
        self.assertEqual([p.get("result") for p in np_[1:]],
                         ["ok", "1", "ok", "x", "ok", "y"])

    # ------------------------------------------------------------------
    # goals
    # ------------------------------------------------------------------
    def test_goal_run_and_missing(self):
        reqs = [
            {"cmd": "eval", "source": "goal \"work\" {\n print(\"inside\")\n}"},
            {"cmd": "goal", "name": "work"},
            {"cmd": "goal", "name": "missing"},
        ]
        np_ = self.diff(reqs)
        self.assertTrue(np_[1]["ok"])
        self.assertEqual(np_[1]["result"], "goal 'work' completed")
        self.assertEqual(np_[1]["output"], ["inside"])
        self.assertFalse(np_[2]["ok"])
        self.assertEqual(np_[2]["error"], "line 0: no such goal: 'missing'")

    # ------------------------------------------------------------------
    # new resets state but not the grant set
    # ------------------------------------------------------------------
    def test_new_reset(self):
        reqs = [
            {"cmd": "eval", "source": "capability recall\nremember(\"k\", 9)"},
            {"cmd": "new"},
            {"cmd": "eval", "source": "recall(\"k\")"},
            {"cmd": "eval", "source": "capability recall\nrecall(\"k\")"},
        ]
        np_ = self.diff(reqs, extra_args=["--grant", "remember",
                                           "--grant", "recall"])
        self.assertEqual(np_[1]["result"], "fresh interpreter")
        # granted capabilities survive; memory is wiped, so recall of "k"
        # yields null once re-declared.
        self.assertEqual(np_[3].get("result"), "null")

    # ------------------------------------------------------------------
    # wire fidelity
    # ------------------------------------------------------------------
    def test_raw_line_byte_equality(self):
        # Parsed-payload equality hides wire-level divergences (e.g.
        # duplicate JSON keys collapse under json.loads). Compare raw
        # stdout lines byte-for-byte for the shared command surface.
        # 'features' is excluded on purpose: its command list legitimately
        # differs (7 native vs 8 host, no native inspect yet).
        reqs = [
            {"cmd": "eval", "source": "1 + 2"},
            {"cmd": "run", "source": "print(41)\nprint(42)"},
            {"cmd": "new"},
            {"cmd": "run", "source": 'goal "g1" { print("x") }'},
            {"cmd": "goal", "name": "g1"},
        ]

        def raw_lines(argv):
            cmd = list(argv)
            env = host_env() if argv is HOST else dict(os.environ)
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=ROOT,
                env=env,
            )
            blob = "".join(json.dumps(r) + "\n" for r in reqs)
            out, _err = proc.communicate(blob.encode("utf-8"), timeout=60)
            return out.decode("utf-8").splitlines()

        hl = raw_lines(HOST)
        nl = raw_lines(NATIVE)
        self.assertEqual(len(hl), len(nl))
        for i, (h, n) in enumerate(zip(hl, nl)):
            self.assertEqual(h, n, "raw payload line %d differs" % i)
            parsed = json.loads(h)
            # one "ok" key per success payload, and it is last
            self.assertTrue(parsed["ok"])
            self.assertTrue(h.endswith('"ok": true}'))

    # error payloads
    # ------------------------------------------------------------------
    def test_bad_json_prefix_only(self):
        # Host embeds the Python exception text; native embeds its own.
        # Both must share the 'bad JSON: ' prefix.
        hp = one_side(HOST, requests=["{not json"])
        np_ = one_side(NATIVE, requests=["{not json"])
        self.assertTrue(hp["error"].startswith("bad JSON: "))
        self.assertTrue(np_["error"].startswith("bad JSON: "))
        self.assertFalse(hp["ok"])
        self.assertFalse(np_["ok"])

    def test_trailing_data_rejected(self):
        np_ = one_side(NATIVE, requests=['{"cmd": "features"} {}'])
        self.assertFalse(np_["ok"])
        self.assertIn("extra data", np_["error"])

    def test_malformed_requests(self):
        reqs = [
            {"cmd": 5},
            ["list"],
            {"cmd": "eval"},
            {"cmd": "goal"},
            {"cmd": "bogus"},
        ]
        np_ = self.diff(reqs)
        for p in np_:
            self.assertFalse(p["ok"])
        self.assertEqual(np_[0]["error"],
                         "request must be a JSON object with a string 'cmd' field")
        self.assertEqual(np_[1]["error"],
                         "request must be a JSON object with a string 'cmd' field")
        self.assertEqual(np_[2]["error"], "'eval' requires a string 'source'")
        self.assertEqual(np_[3]["error"], "'goal' requires a string 'name'")
        self.assertEqual(np_[4]["error"], "unknown cmd 'bogus'")

    def test_blank_line_gets_no_response(self):
        rc, payloads = run_session(NATIVE, requests=["", "   ", {"cmd": "features"}])
        self.assertEqual(rc, 0)
        self.assertEqual(len(payloads), 1)

    # ------------------------------------------------------------------
    # describe
    # ------------------------------------------------------------------
    def test_describe_shape(self):
        reqs = [
            {"cmd": "eval", "source": "fn greet(name) {\n print(name)\n}"},
            {"cmd": "describe"},
        ]
        np_ = self.diff(reqs)
        info = np_[1]["result"]
        self.assertEqual(info["language"], "bruh")
        self.assertEqual(info["version"], "0.3")
        self.assertEqual(info["builtins"], sorted(info["builtins"]))
        self.assertEqual(len(info["builtins"]), 13)
        self.assertIn("greet", info["functions"])

    # ------------------------------------------------------------------
    # --grant validation
    # ------------------------------------------------------------------
    def test_grant_validation_exit_2(self):
        for args in (["--grant", "filesystem"],
                     ["--grant"],
                     ["--grant", "remember", "extra"]):
            with self.subTest(args=args):
                rc, payloads = run_session(NATIVE, extra_args=args)
                self.assertEqual(rc, 2)
                self.assertEqual(payloads, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)