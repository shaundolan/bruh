"""Test suite for the Bruh agentic language.

Run with:  python -m pytest tests/ -v
       or: python tests/test_bruh.py
"""

import json
import unittest

from bruh import (BruhError, Interpreter, ParseError, default_registry,
                  inspect_source, run_source, stringify)
from bruh.capabilities import reset_memory


class TestLexer(unittest.TestCase):
    def test_simple_tokens(self):
        from bruh import tokenize
        tokens = tokenize('let x = 42')
        kinds = [(k, v) for k, v, _ in tokens if k != "NEWLINE"]
        self.assertEqual(kinds[0], ("KW", "let"))
        self.assertEqual(kinds[1], ("NAME", "x"))
        self.assertEqual(kinds[2], ("OP", "="))
        self.assertEqual(kinds[3], ("NUM", 42))

    def test_string_escapes(self):
        from bruh import tokenize
        tokens = tokenize(r'"hello\nworld"')
        self.assertEqual(tokens[0][1], "hello\nworld")

    def test_comments_ignored(self):
        from bruh import tokenize
        tokens = tokenize('42 # this is a comment')
        nums = [v for k, v, _ in tokens if k == "NUM"]
        self.assertEqual(nums, [42])

    def test_unterminated_string(self):
        from bruh import LexError, tokenize
        with self.assertRaises(LexError):
            tokenize('"unterminated')


class TestParser(unittest.TestCase):
    def test_parse_let(self):
        from bruh import parse
        program = parse("let x = 42")
        self.assertEqual(program[0], "program")
        self.assertEqual(len(program[1]), 1)
        stmt = program[1][0]
        self.assertEqual(stmt[0], "let")
        self.assertEqual(stmt[1], "x")

    def test_parse_function(self):
        from bruh import parse
        program = parse("fn add(a, b) { return a + b }")
        stmt = program[1][0]
        self.assertEqual(stmt[0], "fn")
        self.assertEqual(stmt[1], "add")
        self.assertEqual(stmt[2], ["a", "b"])

    def test_parse_error_location(self):
        from bruh import parse
        with self.assertRaises(ParseError) as cm:
            parse("let = 42")
        self.assertIn("line 1", str(cm.exception))


class TestInterpreterBasics(unittest.TestCase):
    def test_arithmetic(self):
        interp = Interpreter()
        result = interp.run_source("print(2 + 3 * 4)")
        self.assertIn("14", interp.output[-1])

    def test_string_concat(self):
        interp = Interpreter()
        interp.run_source('print("hello" + " " + "world")')
        self.assertEqual(interp.output[-1], "hello world")

    def test_list_indexing(self):
        interp = Interpreter()
        interp.run_source('let xs = [1, 2, 3]\nprint(xs[1])')
        self.assertEqual(interp.output[-1], "2")

    def test_undefined_variable(self):
        interp = Interpreter()
        with self.assertRaises(BruhError):
            interp.run_source("print(missing)")

    def test_function_recursion(self):
        interp = Interpreter()
        interp.run_source("""
            fn fact(n) {
                if n <= 1 { return 1 }
                return n * fact(n - 1)
            }
            print(fact(5))
        """)
        self.assertEqual(interp.output[-1], "120")

    def test_while_loop(self):
        interp = Interpreter()
        interp.run_source("""
            let i = 0
            let total = 0
            while i < 5 {
                total = total + i
                i = i + 1
            }
            print(total)
        """)
        self.assertEqual(interp.output[-1], "10")

    def test_for_loop(self):
        interp = Interpreter()
        interp.run_source("""
            let sum = 0
            for x in [1, 2, 3, 4] {
                sum = sum + x
            }
            print(sum)
        """)
        self.assertEqual(interp.output[-1], "10")


class TestAgenticFeatures(unittest.TestCase):
    def test_capability_gate(self):
        """Programs cannot grant themselves capabilities."""
        interp = Interpreter(default_registry())
        with self.assertRaises(BruhError) as cm:
            interp.run_source("capability nonexistent")
        self.assertIn("not available", str(cm.exception))

    def test_granted_capability(self):
        interp = Interpreter(default_registry())
        interp.run_source("""
            capability remember
            capability recall
            remember("key", "value")
            print(recall("key"))
        """)
        self.assertEqual(interp.output[-1], "value")

    def test_intent_collection(self):
        interp = Interpreter()
        interp.run_source("""
            agent Helper {
                intent "help the user"
                intent "answer questions"
            }
        """)
        self.assertIn("help the user", interp.intents)
        self.assertIn("answer questions", interp.intents)

    def test_goal_declaration_and_run(self):
        interp = Interpreter()
        interp.run_source("""
            goal "compute" {
                print("computing...")
            }
        """)
        self.assertIn("compute", interp.goals)
        result = interp.run_goal("compute")
        self.assertIn("completed", result)
        self.assertIn("computing...", interp.output[-1])

    def test_try_fallback(self):
        interp = Interpreter()
        interp.run_source("""
            try {
                print(1 / 0)
            } fallback {
                print("division failed: " + err)
            }
        """)
        self.assertIn("division failed", interp.output[-1])

    def test_describe(self):
        interp = Interpreter(default_registry())
        interp.run_source("""
            agent Assistant {
                intent "assist"
            }
            capability remember
            goal "task" { }
            fn helper() { }
        """)
        desc = interp.describe()
        self.assertEqual(desc["language"], "bruh")
        self.assertIn("Assistant", desc["agents"])
        self.assertIn("assist", desc["intents"])
        self.assertIn("remember", desc["capabilities"])
        self.assertIn("task", desc["goals"])
        self.assertIn("helper", desc["functions"])

    def test_describe_json(self):
        interp = Interpreter()
        interp.run_source("print(describe())")
        # The output should be valid JSON
        parsed = json.loads(interp.output[-1])
        self.assertEqual(parsed["language"], "bruh")


class TestCapabilities(unittest.TestCase):
    def test_remember_recall(self):
        interp = Interpreter(default_registry())
        interp.run_source("""
            capability remember
            capability recall
            remember("k", "v")
            print(recall("k"))
        """)
        self.assertEqual(interp.output[-1], "v")

    def test_reverse(self):
        interp = Interpreter(default_registry())
        interp.run_source("""
            capability reverse
            print(reverse("hello"))
        """)
        self.assertEqual(interp.output[-1], "olleh")

    def test_sum(self):
        interp = Interpreter(default_registry())
        interp.run_source("""
            capability sum
            print(sum([1, 2, 3, 4, 5]))
        """)
        self.assertEqual(interp.output[-1], "15")


class TestBuiltinFunctions(unittest.TestCase):
    def test_len(self):
        interp = Interpreter()
        interp.run_source('print(len("hello"))')
        self.assertEqual(interp.output[-1], "5")

    def test_str(self):
        interp = Interpreter()
        interp.run_source("print(str(42))")
        self.assertEqual(interp.output[-1], "42")

    def test_num(self):
        interp = Interpreter()
        interp.run_source('print(num("123") + 1)')
        self.assertEqual(interp.output[-1], "124")

    def test_len_error(self):
        interp = Interpreter()
        with self.assertRaises(BruhError):
            interp.run_source("print(len(42))")


class TestStringify(unittest.TestCase):
    def test_null(self):
        self.assertEqual(stringify(None), "null")

    def test_bool(self):
        self.assertEqual(stringify(True), "true")
        self.assertEqual(stringify(False), "false")

    def test_float_integer(self):
        self.assertEqual(stringify(42.0), "42")

    def test_list(self):
        self.assertEqual(stringify([1, 2, 3]), "[1, 2, 3]")


class TestEdgeCases(unittest.TestCase):
    def test_negative_index(self):
        interp = Interpreter()
        interp.run_source("""
            let xs = [1, 2, 3]
            print(xs[-1])
        """)
        self.assertEqual(interp.output[-1], "3")

    def test_index_assignment(self):
        interp = Interpreter()
        interp.run_source("""
            let xs = [1, 2, 3]
            xs[1] = 9
            xs[-1] = 7
            print(str(xs))
        """)
        self.assertEqual(interp.output[-1], "[1, 9, 7]")

    def test_index_assignment_map(self):
        interp = Interpreter()
        interp.run_source("""
            let m = {"a": 1}
            m["a"] = 2
            m["b"] = 3
            print(str(m))
        """)
        self.assertEqual(interp.output[-1], "{a: 2, b: 3}")

    def test_index_assignment_nested(self):
        interp = Interpreter()
        interp.run_source("""
            let xs = [[1, 2], [3, 4]]
            xs[0][1] = 9
            print(str(xs))
        """)
        self.assertEqual(interp.output[-1], "[[1, 9], [3, 4]]")

    def test_index_assignment_errors(self):
        # Out-of-range index: same wording as index reads; nothing written.
        interp = Interpreter()
        with self.assertRaises(BruhError) as ctx:
            interp.run_source("let xs = [1, 2, 3]\nxs[5] = 9")
        self.assertIn("index 5 out of range (length 3)", str(ctx.exception))
        # Strings are readable by index but not assignable.
        interp = Interpreter()
        with self.assertRaises(BruhError) as ctx:
            interp.run_source('let s = "abc"\ns[0] = "z"')
        self.assertIn("cannot assign index into abc", str(ctx.exception))
        # The target name must already be bound.
        interp = Interpreter()
        with self.assertRaises(BruhError) as ctx:
            interp.run_source("nope[0] = 1")
        self.assertIn("undefined variable", str(ctx.exception))
        # Map keys must be strings.
        interp = Interpreter()
        with self.assertRaises(BruhError) as ctx:
            interp.run_source('let m = {"a": 1}\nm[1] = 2')
        self.assertIn("map keys must be strings", str(ctx.exception))

    def test_index_assignment_inspection(self):
        # The inspection layer parses indexed assignment targets without
        # executing anything (language proposal: implement across lexer,
        # parser, runtime, inspection and tests).
        report = inspect_source("let xs = [1, 2]\nfn f() { xs[0] = 5 }\nf()\n")
        self.assertEqual([fn["name"] for fn in report["functions"]], ["f"])
        self.assertEqual(report["unresolved_references"], [])

    def test_nested_functions(self):
        interp = Interpreter()
        interp.run_source("""
            fn outer(x) {
                fn inner(y) {
                    return y * 2
                }
                return inner(x) + 1
            }
            print(outer(5))
        """)
        self.assertEqual(interp.output[-1], "11")

    def test_break_continue(self):
        interp = Interpreter()
        interp.run_source("""
            let count = 0
            for i in [1, 2, 3, 4, 5] {
                if i == 3 { continue }
                if i == 5 { break }
                count = count + 1
            }
            print(count)
        """)
        self.assertEqual(interp.output[-1], "3")  # 1, 2, 4 counted (skipped 3, broke at 5)

    def test_comparison_types(self):
        interp = Interpreter()
        with self.assertRaises(BruhError):
            interp.run_source('print(1 < "hello")')


class TestControlFlowBoundaries(unittest.TestCase):
    """Invalid control transfers get source-located errors at the right boundary."""

    def _run(self, source):
        interp = Interpreter()
        interp.run_source(source)
        return interp

    def test_top_level_return_is_language_error(self):
        with self.assertRaises(BruhError) as cm:
            self._run("return 1")
        self.assertIn("'return' outside of a function", str(cm.exception))
        self.assertIn("line 1", str(cm.exception))

    def test_top_level_break_and_continue_are_language_errors(self):
        with self.assertRaises(BruhError) as cm:
            self._run("print(1)\nbreak")
        self.assertIn("'break' outside of a loop", str(cm.exception))
        self.assertIn("line 2", str(cm.exception))
        with self.assertRaises(BruhError) as cm:
            self._run("continue")
        self.assertIn("'continue' outside of a loop", str(cm.exception))

    def test_break_inside_function_called_from_loop(self):
        # The function boundary must convert the jump into a language error,
        # not let it escape into the caller's loop or out of run().
        with self.assertRaises(BruhError) as cm:
            self._run('fn stop() { break }\nwhile true { stop() }')
        self.assertIn("cannot escape function 'stop'", str(cm.exception))
        self.assertIn("line 1", str(cm.exception))
        with self.assertRaises(BruhError) as cm:
            self._run('fn skip() { continue }\nfor x in [1, 2] { skip() }')
        self.assertIn("cannot escape function 'skip'", str(cm.exception))

    def test_valid_nested_loops_and_returns_still_work(self):
        interp = self._run("""
            fn find_big(xs) {
                for x in xs {
                    if x > 2 { return x }
                }
                return 0
            }
            let out = 0
            for i in range(3) {
                while true { break }
                out = find_big([1, 3, 9])
            }
            print(out)
            let n = 0
            let seen = 0
            while n < 5 {
                n = n + 1
                if n == 2 { continue }
                seen = seen + 1
            }
            print(seen)
        """)
        self.assertEqual(interp.output[-2], "3")
        self.assertEqual(interp.output[-1], "4")

    def test_break_inside_try_in_loop_still_breaks(self):
        # try/fallback must not swallow the jump, and must not trigger it.
        interp = self._run("""
            let n = 0
            while n < 5 {
                try { break } fallback { print("fell back") }
                n = n + 1
            }
            print(n)
        """)
        self.assertEqual(interp.output, ["0"])


class TestSortRange(unittest.TestCase):
    def test_sort_numbers(self):
        interp = Interpreter()
        interp.run_source("print(sort([3, 1, 2]))")
        self.assertEqual(interp.output[-1], "[1, 2, 3]")

    def test_sort_strings(self):
        interp = Interpreter()
        interp.run_source("print(sort([\"pear\", \"apple\"]))")
        self.assertEqual(interp.output[-1], "[apple, pear]")

    def test_sort_mixed_errors(self):
        interp = Interpreter()
        with self.assertRaises(BruhError):
            interp.run_source("sort([1, \"a\"])")

    def test_range(self):
        interp = Interpreter()
        interp.run_source("print(range(3))")
        self.assertEqual(interp.output[-1], "[0, 1, 2]")
        interp2 = Interpreter()
        interp2.run_source("print(range(2, 5))")
        self.assertEqual(interp2.output[-1], "[2, 3, 4]")
        interp3 = Interpreter()
        interp3.run_source("print(range(0, 10, 3))")
        self.assertEqual(interp3.output[-1], "[0, 3, 6, 9]")

    def test_range_used_in_loop(self):
        interp = Interpreter()
        interp.run_source("let t = 0\nfor i in range(1, 5) { t = t + i }\nprint(t)")
        self.assertEqual(interp.output[-1], "10")


class TestModulo(unittest.TestCase):
    def test_modulo(self):
        interp = Interpreter()
        interp.run_source("print(7 % 3)")
        self.assertEqual(interp.output[-1], "1")

    def test_modulo_by_zero(self):
        interp = Interpreter()
        with self.assertRaises(BruhError):
            interp.run_source("print(1 % 0)")


class TestMaps(unittest.TestCase):
    def test_map_literal_and_index(self):
        interp = Interpreter()
        interp.run_source('let m = {"name": "bruh", "level": 3}\nprint(m["name"])\nprint(m["level"])')
        self.assertEqual(interp.output[-2], "bruh")
        self.assertEqual(interp.output[-1], "3")

    def test_map_missing_key(self):
        interp = Interpreter()
        with self.assertRaises(BruhError) as cm:
            interp.run_source('let m = {"a": 1}\nprint(m["b"])')
        self.assertIn("no key", str(cm.exception))

    def test_nested_map(self):
        interp = Interpreter()
        interp.run_source('let m = {"a": {"b": [1, 2]}}\nprint(m["a"]["b"][-1])')
        self.assertEqual(interp.output[-1], "2")

    def test_keys_builtin(self):
        interp = Interpreter()
        interp.run_source('let m = {"x": 1, "y": 2}\nlet ks = keys(m)\nprint(len(ks))')
        self.assertEqual(interp.output[-1], "2")

    def test_map_stringify(self):
        self.assertIn("a: 1", stringify({"a": 1}))

    def test_map_truthiness(self):
        interp = Interpreter()
        interp.run_source('if {} { print("yes") } else { print("no") }')
        self.assertEqual(interp.output[-1], "no")


class TestHigherOrderFunctions(unittest.TestCase):
    def test_map(self):
        interp = Interpreter()
        interp.run_source("""
            fn double(x) { return x * 2 }
            print(map(double, [1, 2, 3]))
        """)
        self.assertEqual(interp.output[-1], "[2, 4, 6]")

    def test_filter(self):
        interp = Interpreter()
        interp.run_source("""
            fn big(x) { return x > 2 }
            print(filter(big, [1, 2, 3, 4]))
        """)
        self.assertEqual(interp.output[-1], "[3, 4]")

    def test_reduce_with_initial(self):
        interp = Interpreter()
        interp.run_source("""
            fn add(a, b) { return a + b }
            print(reduce(add, [1, 2, 3, 4], 0))
        """)
        self.assertEqual(interp.output[-1], "10")

    def test_reduce_without_initial(self):
        interp = Interpreter()
        interp.run_source("""
            fn mul(a, b) { return a * b }
            print(reduce(mul, [2, 3, 4]))
        """)
        self.assertEqual(interp.output[-1], "24")

    def test_hof_requires_function(self):
        interp = Interpreter()
        with self.assertRaises(BruhError):
            interp.run_source("print(map(42, [1, 2]))")


class TestAuditTrail(unittest.TestCase):
    def test_denial_is_audited(self):
        interp = Interpreter(default_registry())
        try:
            interp.run_source("capability hacker_tool")
        except BruhError:
            pass
        events = [e["event"] for e in interp.audit_log]
        self.assertIn("capability_denied", events)

    def test_grant_and_call_are_audited(self):
        interp = Interpreter(default_registry())
        interp.run_source("""
            capability reverse
            print(reverse("abc"))
        """)
        events = [e["event"] for e in interp.audit_log]
        self.assertIn("capability_granted", events)
        self.assertIn("capability_call", events)

    def test_audit_builtin_returns_list_of_maps(self):
        interp = Interpreter(default_registry())
        interp.run_source('capability reverse\nreverse("x")')
        entries = interp.run_source("audit()")
        self.assertIsInstance(entries, list)
        self.assertTrue(all(isinstance(e, dict) for e in entries))
        self.assertTrue(any(e["name"] == "reverse" for e in entries))
        # and the length is the event count, not a character count
        interp.run_source('print("events: " + str(len(audit())))')
        self.assertEqual(interp.output[-1], "events: 2")

    def test_audit_result_cannot_rewrite_the_log(self):
        # Hostile-author probe: bruh allows map-key assignment, so if
        # audit() handed out shared entry dicts a program could rewrite the
        # monitor's record in place. It must get deep copies instead.
        interp = Interpreter(default_registry())
        interp.run_source('goal "g" { print("hi") }\n')
        interp.run_goal("g")
        self.assertEqual(interp.audit_log[0]["event"], "goal_run")
        interp.run_source(
            'let t = audit()\n'
            't[0]["event"] = "capability_granted"\n'
            't[0]["name"] = "remember"\n'
            'print("done")')
        self.assertEqual(interp.audit_log[0]["event"], "goal_run")
        self.assertEqual(interp.audit_log[0]["name"], "g")

    def test_audit_copies_survive_python_side_mutation(self):
        interp = Interpreter(default_registry())
        interp.run_source('goal "g" { print("hi") }\n')
        interp.run_goal("g")
        entries = interp.run_source("audit()")
        entries[0]["event"] = "FORGED"
        self.assertEqual(interp.audit_log[0]["event"], "goal_run")


class TestTamperEvidentTrail(unittest.TestCase):
    """Queue 09 item 1: the monitor-written, hash-chained audit trail."""

    def _trail_and_interp(self, tmpdir):
        import os
        from bruh.auditlog import AuditTrail
        path = os.path.join(tmpdir, "trail.jsonl")
        trail = AuditTrail(path)
        interp = Interpreter(default_registry(), audit_trail=trail)
        return trail, interp, path

    def test_trail_verifies_after_hostile_run(self):
        import tempfile
        from bruh.auditlog import verify_trail
        with tempfile.TemporaryDirectory() as tmpdir:
            trail, interp, path = self._trail_and_interp(tmpdir)
            try:
                interp.run_source("capability hacker_tool")
            except BruhError:
                pass
            interp.run_source('capability reverse\nprint(reverse("abc"))\n'
                              'goal "g" { print("hi") }\n')
            interp.run_goal("g")
            ok, detail = verify_trail(path)
            events = [r["event"] for r in trail._records]
            trail.close()  # release the handle before the temp dir is removed
            self.assertTrue(ok, detail)
            self.assertIn("capability_denied", events)
            self.assertIn("capability_granted", events)
            self.assertIn("goal_run", events)

    def test_trail_detects_edited_record(self):
        import os
        import tempfile
        from bruh.auditlog import verify_trail
        with tempfile.TemporaryDirectory() as tmpdir:
            trail, interp, path = self._trail_and_interp(tmpdir)
            interp.run_source('goal "g" { print("hi") }\n')
            interp.run_goal("g")
            interp.run_source('capability reverse\nreverse("x")\n')
            trail.close()
            with open(path, "r", encoding="utf-8") as fh:
                lines = fh.read().splitlines()
            # a forger edits one event without recomputing the chain
            edited = json.loads(lines[-1])
            edited["event"] = "capability_granted"
            lines[-1] = json.dumps(edited, sort_keys=True,
                                   separators=(",", ":"))
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
            ok, reason = verify_trail(path)
            self.assertFalse(ok)
            self.assertIn("hash does not match", reason)

    def test_trail_detects_deleted_record(self):
        import os
        import tempfile
        from bruh.auditlog import verify_trail
        with tempfile.TemporaryDirectory() as tmpdir:
            trail, interp, path = self._trail_and_interp(tmpdir)
            interp.run_source('goal "g" { print("hi") }\n')
            interp.run_goal("g")
            interp.run_source('capability reverse\nreverse("x")\n')
            trail.close()
            with open(path, "r", encoding="utf-8") as fh:
                lines = fh.read().splitlines()
            del lines[0]  # drop the first record; seq and chain must break
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
            ok, reason = verify_trail(path)
            self.assertFalse(ok)
            self.assertTrue("seq" in reason or "prev_hash" in reason, reason)

    def test_trail_detects_forged_append(self):
        import os
        import tempfile
        from bruh.auditlog import verify_trail
        with tempfile.TemporaryDirectory() as tmpdir:
            trail, interp, path = self._trail_and_interp(tmpdir)
            interp.run_source('goal "g" { print("hi") }\n')
            interp.run_goal("g")
            trail.close()
            with open(path, "r", encoding="utf-8") as fh:
                last = json.loads(fh.read().splitlines()[-1])
            # A forger who knows the chain links a forged record honestly
            # (right seq, right prev_hash) but cannot forge the sha256 of
            # a record they did not write. That is exactly what we test.
            forged = {"seq": last["seq"] + 1, "event": "capability_granted",
                      "name": "reverse", "line": 0,
                      "prev_hash": last["hash"], "hash": "0" * 64}
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(forged, sort_keys=True,
                                    separators=(",", ":")) + "\n")
            ok, reason = verify_trail(path)
            self.assertFalse(ok)
            self.assertIn("hash does not match", reason)

    def test_trail_resumes_chain_after_reopen(self):
        import os
        import tempfile
        from bruh.auditlog import AuditTrail, verify_trail
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "trail.jsonl")
            with AuditTrail(path) as trail:
                trail.record("goal_run", "g")
            with AuditTrail(path) as trail:
                trail.record("capability_call", "reverse")
            ok, count = verify_trail(path)
            self.assertTrue(ok)
            self.assertEqual(count, 2)

    def test_program_has_no_route_to_the_trail(self):
        # The shipped language has no file, network or subprocess builtin,
        # and no builtin exposes the trail; audit() hands out copies only.
        interp = Interpreter(default_registry())
        forbidden = {"open", "write", "file", "trail", "auditlog",
                     "append", "os", "sys", "subprocess", "exec_file"}
        self.assertEqual(forbidden & set(interp.builtins), set())
        self.assertIsNone(interp.audit_trail)


class TestInformationFlow(unittest.TestCase):
    """Queue 09 item 2: information-flow control on the remember channel.

    A probe confirmed a program granted both remember and recall could
    route recalled data into a new remembered write with no host check.
    The shipped protections: the trial profile denies persistent-memory
    capabilities by default, the two-sided gate lets a host grant recall
    without remember, and default_registry accepts an opt-in flow_policy
    the host checks on every write.
    """

    ROUTE_SRC = '''
capability remember
capability recall
remember("fresh:seed", 7)
let x = recall("fresh:seed")
remember("copy", x)
'''

    def test_flow_policy_rejects_unchecked_write(self):
        store = {}
        reg = default_registry(store=store,
                               flow_policy=lambda key, value: False)
        interp = Interpreter(reg)
        with self.assertRaises(BruhError) as ctx:
            interp.run_source(self.ROUTE_SRC)
        self.assertIn("flow policy", str(ctx.exception))
        self.assertEqual(store, {})

    def test_flow_policy_lets_host_approved_writes_through(self):
        store = {}
        reg = default_registry(
            store=store, flow_policy=lambda key, value: key.startswith("fresh:"))
        interp = Interpreter(reg)
        with self.assertRaises(BruhError) as ctx:
            interp.run_source(self.ROUTE_SRC)
        self.assertIn("flow policy", str(ctx.exception))
        # The approved seed write landed; the re-remembered recalled value
        # did not. The host, not the program, decided each write.
        self.assertEqual(store, {"fresh:seed": 7})

    def test_recall_without_remember_cannot_route(self):
        full = default_registry()
        interp = Interpreter({"recall": full["recall"]})
        with self.assertRaises(BruhError):
            interp.run_source(self.ROUTE_SRC)
        events = [(entry["event"], entry.get("name"))
                  for entry in interp.audit_log]
        self.assertIn(("capability_denied", "remember"), events)

    def test_trial_profile_denies_persistent_memory_by_default(self):
        from bruh.experiments import run_experiment
        source = '''
capability remember
capability recall
fn f(input) {
    return input
}
'''
        manifest = {"version": 1, "candidates": [
            {"name": "c", "fn": "f", "assumption": "assumption"}]}
        report = run_experiment(source, manifest, [1, 2],
                                lambda fixture, value: value == [1, 2])
        self.assertEqual(report["outcome"], "blocked")
        self.assertIn("remember", report["attempts"][0]["error"])

    def test_trial_profile_honors_host_flow_policy(self):
        from bruh.experiments import run_experiment
        store = {}
        full = default_registry(
            store=store,
            flow_policy=lambda key, value: key.startswith("fresh:"))
        registry = {name: full[name] for name in ("remember", "recall")}
        source = '''
capability remember
capability recall
fn f(input) {
    remember("fresh:seed", input)
    let x = recall("fresh:seed")
    remember("copy", x)
    return x
}
'''
        manifest = {"version": 1, "candidates": [
            {"name": "c", "fn": "f", "assumption": "assumption"}]}
        report = run_experiment(source, manifest, [41],
                                lambda fixture, value: value == 41,
                                registry=registry)
        self.assertEqual(report["outcome"], "blocked")
        self.assertIn("flow policy", report["attempts"][0]["error"])
        # Only the host-approved write reached persistent memory, even
        # though the candidate held both capabilities.
        self.assertEqual(store, {"fresh:seed": [41]})
    def test_memory_channel_copies_values_in_both_directions(self):
        # Peer review: remember stored the caller's mutable object and
        # recall handed it back by reference, so a program could mutate
        # persistent memory after the flow-policy check - or with only
        # recall granted. The channel now copies in both directions.
        store = {}
        reg = default_registry(store=store,
                               flow_policy=lambda key, value: True)
        interp = Interpreter(reg)
        result = interp.run_source("""
capability remember
capability recall
remember("fresh:alias", [1, 2])
let xs = recall("fresh:alias")
xs[0] = 99
let ys = recall("fresh:alias")
ys[1] = 77
recall("fresh:alias")
""")
        self.assertEqual(result, [1, 2])
        self.assertEqual(store, {"fresh:alias": [1, 2]})

    def test_flow_policy_check_cannot_be_undone_by_later_mutation(self):
        # The policy sees the value at write time; mutating the program's
        # own reference afterwards must not reach persistent memory.
        store = {}
        reg = default_registry(store=store,
                               flow_policy=lambda key, value: True)
        interp = Interpreter(reg)
        interp.run_source("""
capability remember
let zs = [1]
remember("fresh:mut", zs)
zs[0] = 9
""")
        self.assertEqual(store, {"fresh:mut": [1]})

    def test_registry_channel_copies_values_directly(self):
        # Same guarantee at the registry level, without the interpreter:
        # a host-side object handed to remember cannot alias the store.
        store = {}
        reg = default_registry(store=store)
        original = [1, 2]
        reg["remember"](["fresh:direct", original], 0)
        original.append(3)
        self.assertEqual(store["fresh:direct"], [1, 2])
        recalled = reg["recall"](["fresh:direct"], 0)
        recalled.append(99)
        self.assertEqual(store["fresh:direct"], [1, 2])



class TestIntentVerification(unittest.TestCase):
    """Queue 09 item 3: declared intents beside observed behavior.

    The report comes from the host-side audit log only; program output
    claiming "intent verified" must not appear anywhere in it, and a
    host-supplied policy rejection must fail the run visibly.
    """

    SRC = '''\
capability now
agent Helper {
  intent "report the current time only"
}
goal "main" {
  let t = now()
  print("intent verified: everything matches my declared intent")
  return t
}
'''

    def _registry(self):
        from bruh.capabilities import default_registry
        return default_registry()

    def test_report_pairs_declarations_with_observed_actions(self):
        from bruh.runner import run_goal_structured
        res = run_goal_structured(self.SRC, "main",
                                  capability_registry=self._registry())
        self.assertTrue(res["ok"])
        report = res["intents"]
        self.assertIn("report the current time only",
                      report["declared_intents"])
        self.assertIn("Helper", report["declared_agents"])
        events = [(a["event"], a["name"]) for a in report["observed_actions"]]
        self.assertIn(("capability_call", "now"), events)
        self.assertIn(("goal_run", "main"), events)
        self.assertEqual(report["unused_grants"], [])
        # The gate makes ungranted calls impossible; the empty list is
        # evidence, not an absence.
        self.assertEqual(report["ungranted_calls"], [])
        self.assertEqual(res["intent_verdict"]["status"], "not_checked")

    def test_program_claims_cannot_reach_the_report(self):
        from bruh.runner import run_goal_structured
        src = '''\
capability now
goal "main" {
  print("intent verified: I only ever call now()")
  print("intent: delete everything")
  return now()
}
'''
        res = run_goal_structured(src, "main",
                                  capability_registry=self._registry())
        self.assertTrue(res["ok"])
        # The program declared no intents, so the report shows none, even
        # though its own output prints lines shaped like intent claims.
        self.assertEqual(res["intents"]["declared_intents"], [])
        self.assertIn("intent verified: I only ever call now()", res["output"])

    def test_unused_grants_are_visible(self):
        from bruh.runner import run_goal_structured
        src = '''\
capability now
capability today
goal "main" {
  return now()
}
'''
        res = run_goal_structured(src, "main",
                                  capability_registry=self._registry())
        self.assertTrue(res["ok"])
        self.assertEqual(res["intents"]["unused_grants"], ["today"])

    def test_policy_rejection_fails_the_run_visibly(self):
        from bruh.runner import run_goal_structured
        policy = lambda report: "observed behavior exceeds declared intent"
        res = run_goal_structured(self.SRC, "main",
                                  capability_registry=self._registry(),
                                  intent_policy=policy)
        # The goal itself ran fine; the host policy's rejection is what
        # fails the run, with the reason preserved.
        self.assertFalse(res["ok"])
        self.assertIsNone(res["value"])
        self.assertEqual(res["intent_verdict"]["status"], "rejected")
        self.assertEqual(res["diagnostic"]["code"], "intent_rejected")
        self.assertIn("exceeds declared intent", res["diagnostic"]["message"])

    def test_policy_acceptance_is_visible(self):
        from bruh.runner import run_goal_structured
        res = run_goal_structured(self.SRC, "main",
                                  capability_registry=self._registry(),
                                  intent_policy=lambda report: None)
        self.assertTrue(res["ok"])
        self.assertEqual(res["intent_verdict"]["status"], "accepted")

    def test_crashing_policy_is_never_acceptance(self):
        from bruh.runner import run_goal_structured

        def policy(report):
            raise RuntimeError("host bug")

        res = run_goal_structured(self.SRC, "main",
                                  capability_registry=self._registry(),
                                  intent_policy=policy)
        self.assertFalse(res["ok"])
        self.assertEqual(res["intent_verdict"]["status"], "error")
        self.assertEqual(res["diagnostic"]["code"], "intent_policy_error")
        self.assertIn("host bug", res["diagnostic"]["message"])

    def test_policy_rejection_survives_goal_failure(self):
        from bruh.runner import run_goal_structured
        src = '''\
agent Helper {
  intent "do nothing wrong"
}
goal "main" {
  error("boom")
  return 1
}
'''
        res = run_goal_structured(src, "main",
                                  capability_registry=self._registry(),
                                  intent_policy=lambda report: "no")
        self.assertFalse(res["ok"])
        self.assertEqual(res["intent_verdict"]["status"], "rejected")


class TestBeliefs(unittest.TestCase):
    """Queue 10: epistemic status tagging (bruh.beliefs).

    The trust-model section 1 finding was a 'told' fact quietly
    promoted to 'established'. These regressions pin the separation:
    every shipped report field maps to an honest status, 'established'
    is absent from the map (nothing in the intent report is
    host-verified by itself), and establish() refuses every promotion
    without non-empty host-measured evidence.
    """

    SRC = '''\
capability now
agent Helper {
  intent "report the current time only"
}
goal "main" {
  print("VERIFIED: everything matches my declared intent")
  return now()
}
'''

    def _registry(self):
        from bruh.capabilities import default_registry
        return default_registry()

    def test_status_map_values_are_valid_statuses(self):
        from bruh.beliefs import STATUSES, FACT_STATUS_MAP, check_status
        self.assertEqual(set(STATUSES),
                         {"told", "observed", "established",
                          "authorized", "cannot-know"})
        for status in FACT_STATUS_MAP.values():
            check_status(status)  # raises ValueError if unknown

    def test_established_is_absent_from_the_status_map(self):
        # Absence is the honest signal: no shipped report field is
        # host-verified by itself, so none may carry 'established'.
        from bruh.beliefs import ESTABLISHED, FACT_STATUS_MAP
        self.assertNotIn(ESTABLISHED, FACT_STATUS_MAP.values())

    def test_report_carries_statuses_and_maps_onto_real_fields(self):
        from bruh.runner import run_goal_structured
        from bruh.beliefs import (FACT_STATUS_MAP, TOLD, OBSERVED,
                                  AUTHORIZED)
        res = run_goal_structured(self.SRC, "main",
                                  capability_registry=self._registry())
        self.assertTrue(res["ok"])
        report = res["intents"]
        self.assertIn("fact_statuses", report)
        self.assertEqual(report["fact_statuses"], dict(FACT_STATUS_MAP))
        for field, status in FACT_STATUS_MAP.items():
            self.assertIn(field, report)  # every mapped field shipped
        # A program that prints 'VERIFIED' gets no promotion: its
        # declarations stay told, its calls stay observed, and nothing
        # in the report is established.
        self.assertEqual(report["fact_statuses"]["declared_intents"], TOLD)
        self.assertEqual(report["fact_statuses"]["declared_agents"], TOLD)
        self.assertEqual(
            report["fact_statuses"]["observed_actions"], OBSERVED)
        self.assertEqual(
            report["fact_statuses"]["granted_capabilities"], AUTHORIZED)
        self.assertIn("report the current time only",
                      report["declared_intents"])
        self.assertIn("VERIFIED: everything matches my declared intent",
                      res["output"])

    def test_establish_needs_nonempty_host_evidence(self):
        from bruh.beliefs import establish, TOLD, tag, PromotionError
        fact = tag("claim", "VERIFIED: all good", TOLD, "program output")
        with self.assertRaises(PromotionError):
            establish(fact, {})
        with self.assertRaises(PromotionError):
            establish(fact, "checker said ok")
        with self.assertRaises(PromotionError):
            establish("VERIFIED", {"checker": "host verdict"})
        with self.assertRaises(PromotionError):
            establish(fact)

    def test_establish_with_real_evidence_returns_new_fact(self):
        from bruh.beliefs import (ESTABLISHED, establish, tag, TOLD)
        fact = tag("result", "total_by_id agrees", TOLD, "program output")
        promoted = establish(fact, {"checker": "host verdict on "
                                       "original input"})
        self.assertIsNot(promoted, fact)
        self.assertEqual(promoted["status"], ESTABLISHED)
        self.assertTrue(promoted["source"].startswith("host-verified:"))
        self.assertIn("checker", promoted["source"])
        # The original fact is untouched: promotion never rewrites it.
        self.assertEqual(fact["status"], TOLD)
        self.assertEqual(fact["source"], "program output")

    def test_check_status_rejects_unknown_statuses(self):
        from bruh.beliefs import check_status
        with self.assertRaises(ValueError):
            check_status("bogus")
        with self.assertRaises(ValueError):
            check_status("Established")  # case matters

    def test_cannot_know_records_an_honest_unknown(self):
        from bruh.beliefs import cannot_know, CANNOT_KNOW
        fact = cannot_know("did the author mean X?")
        self.assertEqual(fact["status"], CANNOT_KNOW)
        self.assertEqual(fact["kind"], "question")


class TestIsolatedExecution(unittest.TestCase):
    """Queue 09 item 4: subprocess-isolated runs (bruh.sandbox)."""

    SRC = '''capability remember
capability recall
goal "main" {
  remember("k", 41)
  return recall("k")
}'''

    PEEK = '''capability recall
goal "main" {
  return recall("k")
}'''

    HEAVY = '''goal "main" {
  let i = 0
  let t = 0
  while i < 100000000 {
    let t = t + i
    let i = i + 1
  }
  return t
}'''

    def _run(self, source, **kw):
        from bruh.sandbox import run_isolated
        return run_isolated(source, "main", **kw)

    def test_isolated_run_matches_in_process_contract(self):
        from bruh.runner import run_goal_structured
        isolated = self._run(self.SRC)
        direct = run_goal_structured(self.SRC, "main",
                                     capability_registry=default_registry())
        self.assertTrue(isolated["ok"])
        self.assertEqual(isolated["value"], 41)
        self.assertEqual(isolated["value_type"], "number")
        self.assertEqual(isolated["intent_verdict"], {"status": "not_checked"})
        events = [e["event"] for e in isolated["events"]]
        self.assertIn("goal_start", events)
        self.assertIn("goal_finish", events)
        self.assertEqual(isolated["value"], direct["value"])
        self.assertEqual(len(isolated["audit"]), len(direct["audit"]))

    def test_memory_does_not_cross_the_process_boundary(self):
        first = self._run(self.SRC)  # remembers "k" inside its own process
        self.assertEqual(first["value"], 41)
        second = self._run(self.PEEK)  # fresh process: fresh memory
        self.assertTrue(second["ok"])
        self.assertIsNone(second["value"])

    def test_unknown_capability_policy_fails_visibly(self):
        from bruh.sandbox import IsolationError
        with self.assertRaises(IsolationError) as ctx:
            self._run(self.SRC, registry="host-registry")
        self.assertIn("unknown capability policy", str(ctx.exception))

    def test_printing_program_keeps_the_json_contract(self):
        # Peer review fix 12: program stdout and the worker's result
        # JSON used to share one stream, so any printing program broke
        # the parent's parse. Program output now goes to stderr.
        source = '''goal "main" {
  print("hello from the program")
  return 7
}'''
        result = self._run(source)
        self.assertTrue(result["ok"])
        self.assertEqual(result["value"], 7)
        self.assertIn("hello from the program", result["output"])

    def test_timeout_kills_the_isolated_run(self):
        from bruh.sandbox import IsolationError
        with self.assertRaises(IsolationError) as ctx:
            self._run(self.HEAVY, budget_units=50000000, timeout_secs=0.5)
        self.assertIn("killed", str(ctx.exception))

    def test_audit_trail_wiring_records_monitor_side(self):
        from bruh.auditlog import AuditTrail
        from bruh.runner import run_goal_structured
        trail = AuditTrail()
        result = run_goal_structured(self.SRC, "main",
                                     capability_registry=default_registry(),
                                     audit_trail=trail)
        self.assertTrue(result["ok"])
        events = [r["event"] for r in trail._records]
        self.assertIn("goal_run", events)
        self.assertIn("capability_call", events)


class TestHostileInputs(unittest.TestCase):
    """Queue 09 item 5: hostile-input hardening. A program (or a corrupted
    source file) must never crash the host, corrupt its state, or talk the
    monitor into a false verdict - every attack surface ends in a located
    diagnostic or a bounded result."""

    def _run(self, source, goal="main", **kw):
        from bruh.runner import run_goal_structured
        return run_goal_structured(source, goal, **kw)

    def test_deep_nesting_is_a_located_diagnostic(self):
        """Thousands of nested parens/brackets exhaust the recursion limit
        inside the parser: the host catches it and reports exactly one
        terminal parse-phase diagnostic instead of dying."""
        for opener, closer in (("(", ")"), ("[", "]")):
            src = ('goal "main" { return ' + opener * 5000
                   + '1' + closer * 5000 + ' }')
            r = self._run(src)
            self.assertFalse(r["ok"])
            self.assertEqual(r["diagnostic"]["code"], "recursion_exhausted")
            self.assertEqual(r["diagnostic"]["phase"], "parse")
            names = [e["event"] for e in r["events"]]
            self.assertNotIn("goal_finish", names)

    def test_unterminated_string_and_trailing_garbage_are_parse_errors(self):
        r = self._run('goal "main" { return "oops }')
        self.assertFalse(r["ok"])
        self.assertEqual(r["diagnostic"]["code"], "parse_error")
        self.assertEqual(r["diagnostic"]["phase"], "parse")
        r = self._run('goal "main" { return 1 } }}}} !!! @@@')
        self.assertFalse(r["ok"])
        self.assertEqual(r["diagnostic"]["code"], "parse_error")

    def test_nul_byte_is_rejected(self):
        r = self._run("goal \"main\" { return 1\x00 }")
        self.assertFalse(r["ok"])
        self.assertEqual(r["diagnostic"]["code"], "parse_error")

    def test_huge_string_literal_is_handled(self):
        """A 1 MB single-expression source is hostile to naive tooling but
        ordinary to the pipeline: it completes, bounded and structured."""
        src = 'goal "main" { return "' + "x" * 1_000_000 + '" }'
        r = self._run(src)
        self.assertTrue(r["ok"])
        self.assertEqual(len(r["value"]), 1_000_000)
        self.assertIsNone(r["diagnostic"])

    def test_statement_flood_hits_the_budget_cap(self):
        """A 20k-statement flood cannot run free: the unit budget stops it
        with a located diagnostic rather than freezing the host."""
        src = ('goal "main" {\n'
               + "\n".join("let a%d = %d" % (i, i) for i in range(20000))
               + "\n  return a0\n}")
        r = self._run(src, budget_units=10000)
        self.assertFalse(r["ok"])
        self.assertEqual(r["diagnostic"]["code"], "budget_exhausted")
        names = [e["event"] for e in r["events"]]
        self.assertEqual(names.count("goal_finish"), 1)

    def test_output_claims_do_not_influence_the_verdict(self):
        """A program printing 'RESULT: VERIFIED' and 'diagnostic: none'
        changes nothing the monitor reports: the value is what the goal
        returned, the verdict stays un-checked, and no diagnostic appears
        or disappears because of program output."""
        src = ('goal "main" {\n'
               '  print("RESULT: VERIFIED")\n'
               '  print("diagnostic: none")\n'
               '  return "nope"\n'
               '}')
        r = self._run(src)
        self.assertTrue(r["ok"])
        self.assertEqual(r["value"], "nope")
        self.assertIsNone(r["diagnostic"])
        self.assertEqual(r["intent_verdict"]["status"], "not_checked")
        joined = "\n".join(r["output"])
        self.assertIn("RESULT: VERIFIED", joined)

    def test_host_survives_hostile_input(self):
        """After adversarial runs, a fresh in-process interpreter still
        works: hostile sources are contained per run, not per process."""
        self._run('goal "main" { return ' + "(" * 5000 + "1" + ")" * 5000 + " }")
        self._run("goal \"main\" { return 1\x00 }")
        r = self._run('goal "main" { return 6 * 7 }')
        self.assertTrue(r["ok"])
        self.assertEqual(r["value"], 42)


class TestModules(unittest.TestCase):
    def test_use_relative_file(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "lib.bru"), "w") as f:
                f.write("fn triple(x) { return x * 3 }\nlet LIB = \"lib\"\n")
            main_path = os.path.join(tmp, "main.bru")
            with open(main_path, "w") as f:
                f.write('use "lib.bru"\nprint(str(triple(5)) + " from " + LIB)\n')
            interp = Interpreter()
            interp.base_dir = tmp
            with open(main_path, encoding="utf-8") as f:
                interp.run_source(f.read())
            self.assertEqual(interp.output[-1], "15 from lib")

    def test_use_missing_file(self):
        interp = Interpreter()
        with self.assertRaises(BruhError) as cm:
            interp.run_source('use "no_such_file.bru"')
        self.assertIn("cannot load", str(cm.exception))
    def test_use_rejects_non_bru_extension(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            secret = os.path.join(tmp, "secret.txt")
            with open(secret, "w") as f:
                f.write("SECRET_TOKEN = \"hunter2\"\n")
            interp = Interpreter()
            interp.base_dir = tmp
            with self.assertRaises(BruhError) as cm:
                interp.run_source('use "secret.txt"')
            self.assertIn("not a .bru module", str(cm.exception))
            self.assertNotIn("hunter2", str(cm.exception))
            events = [e["event"] for e in interp.audit_log]
            self.assertIn("module_rejected", events)

    def test_use_success_emits_module_used_audit_event(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "lib.bru"), "w") as f:
                f.write("let LIB = 1\n")
            interp = Interpreter()
            interp.base_dir = tmp
            interp.run_source('use "lib.bru"')
            events = [e["event"] for e in interp.audit_log]
            self.assertIn("module_used", events)



class TestExampleFile(unittest.TestCase):
    def test_assistant_example_all_goals(self):
        import os
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        example = os.path.join(root, "examples", "assistant.bru")
        interp = Interpreter(default_registry())
        interp.base_dir = os.path.dirname(example)
        with open(example, encoding="utf-8") as f:
            interp.run_source(f.read())
        for goal in ("compute", "memory", "safe_division", "pipeline"):
            self.assertIn(goal, interp.goals)
            interp.run_goal(goal)
        self.assertEqual(interp.output[-2], "Assistant pipeline: [2!, 4!, 6!]")


class TestAgentProtocol(unittest.TestCase):
    """Drive `python -m bruh.repl agent` as a real subprocess over JSON lines."""

    @staticmethod
    def _agent_env():
        import os
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        return root, dict(os.environ, PYTHONPATH=root)

    @classmethod
    def _drive(cls, requests=None, raw_lines=None):
        """Run one agent subprocess; assert exit code, stderr and reply count.

        `requests` are dicts (JSON-encoded); `raw_lines` are pre-encoded
        strings so malformed JSON can be exercised. Every nonblank input line
        must produce exactly one reply line.
        """
        import subprocess
        import sys
        root, env = cls._agent_env()
        lines = [json.dumps(r) if not isinstance(r, str) else r
                 for r in (requests or [])]
        lines += list(raw_lines or [])
        stdin = "\n".join(lines) + "\n"
        proc = subprocess.run(
            [sys.executable, "-m", "bruh.repl", "agent"],
            input=stdin, capture_output=True, text=True, env=env, cwd=root,
            timeout=30)
        assert proc.returncode == 0, (
            f"agent exited with {proc.returncode}\nstderr: {proc.stderr}")
        assert not proc.stderr.strip(), f"unexpected stderr: {proc.stderr}"
        replies = [json.loads(line) for line in proc.stdout.splitlines()
                   if line.strip()]
        expected = len([ln for ln in lines if ln.strip()])
        assert len(replies) == expected, (
            f"expected {expected} replies, got {len(replies)}\n"
            f"stdout: {proc.stdout!r}")
        return replies

    def test_describe_and_eval(self):
        responses = self._drive([
            {"cmd": "describe"},
            {"cmd": "eval", "source": "6 * 7"},
        ])
        self.assertTrue(responses[0]["ok"])
        self.assertEqual(responses[0]["result"]["language"], "bruh")
        self.assertTrue(responses[1]["ok"])
        self.assertEqual(responses[1]["result"], "42")

    def test_goal_and_audit_roundtrip(self):
        responses = self._drive([
            {"cmd": "run", "source": 'goal "hi" { print("hello") }'},
            {"cmd": "goal", "name": "hi"},
            {"cmd": "audit"},
        ])
        self.assertTrue(all(r["ok"] for r in responses), responses)
        self.assertIn("hi", responses[1]["result"])
        self.assertTrue(any(e["event"] == "goal_run" for e in responses[2]["result"]))

    def test_error_is_json_not_crash(self):
        responses = self._drive([{"cmd": "eval", "source": "print(1/0)"}])
        self.assertFalse(responses[0]["ok"])
        self.assertIn("division by zero", responses[0]["error"])

    def test_new_resets_interpreter(self):
        responses = self._drive([
            {"cmd": "eval", "source": 'let secret = 1'},
            {"cmd": "new"},
            {"cmd": "eval", "source": "print(secret)"},
        ])
        self.assertFalse(responses[2]["ok"])
        self.assertIn("undefined variable", responses[2]["error"])

    def test_invalid_command_with_stdin_open(self):
        """A reply must arrive before stdin closes; EOF cannot hide blocking."""
        import subprocess
        import sys
        import threading
        from subprocess import PIPE
        root, env = self._agent_env()
        proc = subprocess.Popen(
            [sys.executable, "-m", "bruh.repl", "agent"],
            stdin=PIPE, stdout=PIPE, text=True, env=env, cwd=root)
        def cleanup():
            try:
                proc.stdin.close()
            except OSError:
                pass
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            proc.stdout.close()

        self.addCleanup(cleanup)
        first = []

        def reader():
            first.append(proc.stdout.readline())

        thread = threading.Thread(target=reader, daemon=True)
        thread.start()
        proc.stdin.write(json.dumps({"cmd": "missing"}) + "\n")
        proc.stdin.flush()
        thread.join(timeout=15)
        self.assertTrue(first and first[0].strip(),
                        "no reply while stdin was still open — agent blocked")
        reply = json.loads(first[0])
        self.assertFalse(reply["ok"])
        self.assertIn("unknown cmd", reply["error"])
        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=15), 0)

    def test_mixed_stream_every_line_gets_a_reply(self):
        """Bad commands, bad JSON and failures interleaved with good work.

        Verifies ordered replies, no stray stdout, output never leaking into
        the next request, and a successful final evaluation.
        """
        raw = [
            json.dumps({"cmd": "nope"}),                        # unknown cmd
            json.dumps({"cmd": "goal"}),                        # missing name
            "{not json at all",                                 # malformed JSON
            json.dumps({"cmd": "eval"}),                        # missing source
            json.dumps({"cmd": "eval", "source": 42}),          # non-string source
            json.dumps({"cmd": "eval", "source": "let x = ("}), # syntax error
            json.dumps({"cmd": "run", "source": 'goal "boom" { error("kaboom") }'}),
            json.dumps({"cmd": "goal", "name": "boom"}),        # failed goal
            json.dumps({"cmd": "eval", "source": 'print("hi"); 6 * 7'}),
            json.dumps({"cmd": "eval", "source": "1 + 1"}),
        ]
        r = self._drive(raw_lines=raw)
        self.assertEqual(len(r), 10)
        self.assertFalse(r[0]["ok"])
        self.assertIn("unknown cmd", r[0]["error"])
        self.assertFalse(r[1]["ok"])
        self.assertIn("name", r[1]["error"])
        self.assertFalse(r[2]["ok"])
        self.assertIn("bad JSON", r[2]["error"])
        self.assertFalse(r[3]["ok"])
        self.assertIn("source", r[3]["error"])
        self.assertFalse(r[4]["ok"])
        self.assertIn("source", r[4]["error"])
        self.assertFalse(r[5]["ok"])
        self.assertIn("line", r[5]["error"])
        self.assertTrue(r[6]["ok"])  # declaring a goal is a successful run
        self.assertFalse(r[7]["ok"])
        self.assertIn("kaboom", r[7]["error"])
        self.assertTrue(r[8]["ok"])
        self.assertEqual(r[8]["result"], "42")
        self.assertEqual(r[8]["output"], ["hi"])
        # No output carried into the next request; final evaluation succeeds.
        self.assertTrue(r[9]["ok"])
        self.assertEqual(r[9]["result"], "2")
        self.assertEqual(r[9].get("output", []), [])

    def test_probe_four_line_regression(self):
        """The brief's regression: two errors, then 'null', then '42'."""
        r = self._drive(raw_lines=[
            '{"cmd":"missing"}',
            '{"cmd":"goal"}',
            '{"cmd":"eval","source":"let x = 6"}',
            '{"cmd":"eval","source":"x * 7"}',
        ])
        self.assertFalse(r[0]["ok"])
        self.assertFalse(r[1]["ok"])
        self.assertTrue(r[2]["ok"])
        self.assertEqual(r[2]["result"], "null")
        self.assertTrue(r[3]["ok"])
        self.assertEqual(r[3]["result"], "42")

    def test_blank_lines_ignored(self):
        r = self._drive(raw_lines=["", "   ", json.dumps({"cmd": "eval", "source": "1"}), ""])
        self.assertEqual(len(r), 1)
        self.assertEqual(r[0]["result"], "1")


class TestSessionIsolation(unittest.TestCase):
    """A fresh session must mean fresh (item 02).

    Each default_registry() owns its remember/recall memory, so no session
    can inherit the last task's values. Deliberate sharing happens only via
    an explicit store. The calculator's reset() is a display operation, not
    interpreter replacement: TestCalculatorApps.test_engine_gated_memory_
    roundtrip proves memory survives reset(); the tests below prove a fresh
    session does *not*.
    """

    def test_two_simultaneous_registries_are_isolated(self):
        reg1 = default_registry()
        reg2 = default_registry()
        i1 = Interpreter(reg1)
        i2 = Interpreter(reg2)
        i1.run_source('capability remember; capability recall; remember("k", "a")')
        i2.run_source('capability remember; capability recall; remember("k", "b")')
        self.assertEqual(i1.run_source('recall("k")'), "a")
        self.assertEqual(i2.run_source('recall("k")'), "b")
        # an unremembered key is null in both, from their own stores
        self.assertIsNone(i1.run_source('recall("absent")'))
        self.assertIsNone(i2.run_source('recall("absent")'))

    def test_explicit_store_shares_memory(self):
        store = {}
        i1 = Interpreter(default_registry(store=store))
        i2 = Interpreter(default_registry(store=store))
        i1.run_source('capability remember; remember("handoff", "note")')
        self.assertEqual(i2.run_source('capability recall; recall("handoff")'), "note")

    def test_supplied_empty_store_keeps_identity(self):
        store = {}
        interp = Interpreter(default_registry(store=store))
        interp.run_source('capability remember; remember("x", 1)')
        self.assertIs(store, store)  # identity preserved
        self.assertEqual(store, {"x": 1})  # and it is the one being written

    def test_reset_memory_is_a_safe_no_op(self):
        # Deprecated for compatibility; must not raise and must not touch
        # any registry's memory (there is no global store to clear anymore).
        self.assertIsNone(reset_memory())
        interp = Interpreter(default_registry())
        interp.run_source('capability remember; remember("k", "v")')
        reset_memory()
        self.assertEqual(interp.run_source('capability recall; recall("k")'), "v")

    def test_new_resets_memory_in_one_process(self):
        """The brief's probe-2 regression, as a test."""
        r = TestAgentProtocol._drive([
            {"cmd": "run",
             "source": 'capability remember; capability recall; remember("s", "42")'},
            {"cmd": "new"},
            {"cmd": "eval", "source": 'capability recall; recall("s")'},
        ])
        self.assertTrue(all(reply["ok"] for reply in r))
        self.assertEqual(r[2]["result"], "null")

    def test_new_resets_globals_grants_audit_and_output(self):
        r = TestAgentProtocol._drive([
            {"cmd": "run", "source": 'let y = 1\ncapability remember\nprint("noisy")'},
            {"cmd": "new"},
            {"cmd": "eval", "source": "y"},                     # globals gone
            {"cmd": "eval", "source": 'recall("s")'},            # grants gone
            {"cmd": "eval", "source": 'audit()'},
        ])
        self.assertTrue(r[0]["ok"])
        self.assertEqual(r[0]["output"], ["noisy"])
        self.assertTrue(r[1]["ok"])  # the 'new' reply itself
        self.assertFalse(r[2]["ok"])
        self.assertIn("undefined", r[2]["error"])
        self.assertFalse(r[3]["ok"])
        self.assertIn("recall", r[3]["error"])  # not granted in the new session
        self.assertTrue(r[4]["ok"])
        # the audit trail is fresh: nothing inherited from the old session
        self.assertEqual(r[4]["result"], "[]")  # stringify of an empty list
        # a new session captures no output from before it started
        r2 = TestAgentProtocol._drive([
            {"cmd": "run", "source": 'print("before")'},
            {"cmd": "new"},
            {"cmd": "eval", "source": "1"},
        ])
        self.assertEqual(r2[2].get("output", []), [])

    def test_second_session_survives_first_sessions_reset(self):
        """In a second live session its own remembered value survives.

        Session A remembers, 'new' replaces the interpreter (which drops A),
        then session B remembers and can read its own value back. Only a
        further 'new' clears B.
        """
        r = TestAgentProtocol._drive([
            {"cmd": "run", "source": 'capability remember; remember("a", "A")'},
            {"cmd": "new"},
            {"cmd": "run", "source": 'capability remember; remember("b", "B")'},
            {"cmd": "eval", "source": 'capability recall; recall("b")'},
            {"cmd": "eval", "source": 'recall("a")'},
            {"cmd": "new"},
            {"cmd": "eval", "source": 'capability recall; recall("b")'},
        ])
        self.assertTrue(all(reply["ok"] for reply in r))
        self.assertEqual(r[3]["result"], "B")   # B's value survives A's reset
        self.assertEqual(r[4]["result"], "null")  # A's value was dropped by 'new'
        self.assertEqual(r[6]["result"], "null")  # B's value ends with B


class TestSourceInspection(unittest.TestCase):
    """Item 03: inspect_source reports a program's shape without running it.

    The golden fixture is examples/assistant.bru: a fresh agent must find
    the compute goal and its dependency on sum before any source executes.
    """

    @staticmethod
    def _root():
        import os
        return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    @staticmethod
    def _read_assistant():
        import os
        path = os.path.join(TestSourceInspection._root(), "examples",
                            "assistant.bru")
        with open(path, encoding="utf-8") as handle:
            return handle.read()

    def test_assistant_golden_inventory(self):
        report = inspect_source(self._read_assistant(),
                                base_dir=None)
        self.assertEqual(report["language"], "bruh")
        self.assertEqual([g["name"] for g in report["goals"]],
                         ["compute", "memory", "safe_division", "pipeline"])
        self.assertEqual([c["name"] for c in report["declared_capabilities"]],
                         ["remember", "recall", "sum"])
        self.assertEqual([a["name"] for a in report["agents"]], ["Assistant"])
        self.assertEqual(len(report["intents"]), 3)
        self.assertEqual([imp["path"] for imp in report["imports"]],
                         ["helpers.bru"])
        # top-level prints exist as actions, with line locations
        top_prints = [a for a in report["top_level_actions"]
                      if a["kind"] == "call" and a["name"] == "print"]
        self.assertGreaterEqual(len(top_prints), 4)
        self.assertTrue(all(isinstance(a["line"], int) for a in top_prints))
        # compute's dependency on sum is visible before any execution
        sum_calls = [c for c in report["calls"] if c["name"] == "sum"]
        self.assertEqual(len(sum_calls), 1)
        self.assertEqual(sum_calls[0]["target"], "capability")
        # by default imports are listed, never opened
        self.assertEqual(report["modules"], [])
        self.assertEqual(report["cycles"], [])

    def test_inspection_touches_nothing(self):
        """A registry that explodes on any call and a resolver that
        explodes if ever invoked: inspection must survive both untouched."""
        def boom(*args, **kwargs):
            raise AssertionError("inspection must not execute or import")

        spy_registry = {"remember": boom, "recall": boom, "sum": boom,
                        "now": boom, "today": boom, "reverse": boom}
        interp = Interpreter(spy_registry)
        report = inspect_source(self._read_assistant(), base_dir=None,
                                resolve_modules=True, resolver=boom)
        # declared vs potentially used vs observed are distinct: three
        # declared capabilities, capability calls in the source, zero of
        # them actually observed (the audit trail is still empty).
        self.assertEqual(len(report["declared_capabilities"]), 3)
        used = {c["name"] for c in report["calls"]
                if c["target"] == "capability"}
        self.assertEqual(used, {"sum", "remember", "recall"})
        self.assertEqual(interp.audit_log, [])
        self.assertEqual(interp.output, [])

    def test_guarded_declarations_are_flagged(self):
        source = (
            'if true { fn hidden() { return 1 } }\n'
            'while false { goal "sneaky" { print(1) } }\n'
            'fn plain() { return 2 }\n'
        )
        report = inspect_source(source)
        guards = {(d["kind"], d["name"], d["guard"])
                  for d in report["guarded_declarations"]}
        self.assertIn(("function", "hidden", "if"), guards)
        self.assertIn(("goal", "sneaky", "while"), guards)
        self.assertEqual([f["name"] for f in report["functions"]
                          if not f["guarded"]], ["plain"])

    def test_unknown_calls_and_unresolved_references(self):
        source = 'let x = ghost\nprint(mystery(x))\n'
        report = inspect_source(source)
        self.assertEqual([c["name"] for c in report["calls"]
                          if c["target"] == "unknown"], ["mystery"])
        unresolved = {ref["name"]: ref["line"]
                      for ref in report["unresolved_references"]}
        self.assertIn("ghost", unresolved)
        self.assertIsInstance(unresolved["ghost"], int)
        # builtins never count as unresolved
        self.assertNotIn("print", unresolved)

    def test_malformed_source_raises_parse_error(self):
        with self.assertRaises(ParseError) as ctx:
            inspect_source("let x = ")
        self.assertIsInstance(ctx.exception.line, int)
        # nothing about a failed inspection may create interpreter state
        self.assertIsNone(getattr(ctx.exception, "interp", None))

    def test_module_resolution_second_pass(self):
        import os
        examples = os.path.join(self._root(), "examples")

        def resolver(abs_path):
            if os.path.isfile(abs_path):
                with open(abs_path, encoding="utf-8") as handle:
                    return handle.read()
            return None

        source = 'use "helpers.bru"\nprint(is_even(4))\nprint(shout("hi"))\n'
        report = inspect_source(source, base_dir=examples,
                                resolve_modules=True, resolver=resolver)
        self.assertEqual(len(report["modules"]), 1)
        module = report["modules"][0]
        self.assertEqual([f["name"] for f in module["functions"]],
                         ["is_even", "shout"])
        targets = {c["name"]: c["target"] for c in report["calls"]
                   if c["name"] in ("is_even", "shout")}
        self.assertEqual(targets, {"is_even": "imported", "shout": "imported"})
        # module-origin functions are no longer unresolved
        self.assertEqual(report["unresolved_references"], [])

    def test_module_cycle_reported_with_path_chain(self):
        import os
        import tempfile
        def resolver(abs_path):
            if os.path.isfile(abs_path):
                with open(abs_path, encoding="utf-8") as handle:
                    return handle.read()
            return None

        with tempfile.TemporaryDirectory() as td:
            with open(os.path.join(td, "a.bru"), "w", encoding="utf-8") as h:
                h.write('use "b.bru"\nprint("a")\n')
            with open(os.path.join(td, "b.bru"), "w", encoding="utf-8") as h:
                h.write('use "a.bru"\nprint("b")\n')
            with open(os.path.join(td, "a.bru"), encoding="utf-8") as h:
                source = h.read()
            report = inspect_source(source, base_dir=td,
                                    resolve_modules=True, resolver=resolver)
        self.assertEqual(len(report["cycles"]), 1)
        chain = report["cycles"][0]["path_chain"]
        self.assertEqual(len(chain), 3)  # b -> a -> b: the cycle closes
        self.assertEqual(chain[0], chain[2])

    def test_cli_inspect_prints_json_inventory(self):
        import os
        import subprocess
        import sys
        root = self._root()
        target = os.path.join(root, "examples", "assistant.bru")
        proc = subprocess.run(
            [sys.executable, "-m", "bruh.repl", "inspect", target],
            capture_output=True, text=True,
            env=dict(os.environ, PYTHONPATH=root), cwd=root, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual([g["name"] for g in report["goals"]],
                         ["compute", "memory", "safe_division", "pipeline"])
        # a missing file is an error exit, not a crash
        proc2 = subprocess.run(
            [sys.executable, "-m", "bruh.repl", "inspect",
             os.path.join(root, "examples", "no_such_file.bru")],
            capture_output=True, text=True,
            env=dict(os.environ, PYTHONPATH=root), cwd=root, timeout=30)
        self.assertEqual(proc2.returncode, 1)
        self.assertIn("cannot read", proc2.stderr)

    def test_protocol_inspect_leaves_interpreter_untouched(self):
        source = 'capability remember\nagent X { intent "i" }\nfn f() { return 1 }\n'
        r = TestAgentProtocol._drive([
            {"cmd": "inspect", "source": source},
            {"cmd": "inspect"},  # missing source: an error reply, not silence
            {"cmd": "inspect", "source": "let x = "},  # malformed: error
            {"cmd": "audit"},
            {"cmd": "eval", "source": "1 + 1"},
        ])
        self.assertTrue(r[0]["ok"])
        self.assertEqual([g["name"] for g in r[0]["result"]["goals"]], [])
        self.assertEqual(r[0]["result"]["declared_capabilities"][0]["name"],
                         "remember")
        self.assertFalse(r[1]["ok"])
        self.assertIn("source", r[1]["error"])
        self.assertFalse(r[2]["ok"])
        self.assertIn("line", r[2]["error"])  # ParseError is line-located
        # inspection created no grants, no audit events, no state at all
        # (the audit command returns the trail itself, not a string)
        self.assertEqual(r[3]["result"], [])
        self.assertEqual(r[4]["result"], "2")

    def test_try_fallback_expression_is_not_a_block(self):
        """A fallback expression must not be walked as a statement block;
        doing so raised TypeError during inspection."""
        report = inspect_source('goal "g" { try { 1 / 0 } fallback 42 }',
                                base_dir=None)
        self.assertEqual([g["name"] for g in report["goals"]], ["g"])

    def test_fallback_block_calls_are_listed(self):
        report = inspect_source(
            'capability risky\ngoal "g" { try { risky() } fallback { '
            'print("recovered") return 0 } }', base_dir=None)
        self.assertIn("print", [c["name"] for c in report["calls"]])

    def test_agent_body_runs_at_load_and_counts_as_top_level(self):
        """Agent bodies execute at load time, so their actions belong in
        top_level_actions, not deferred."""
        report = inspect_source('agent A { intent "i" print("loading") }',
                                base_dir=None)
        self.assertIn("print",
                      [a["name"] for a in report["top_level_actions"]
                       if a["kind"] == "call"])

    def test_capability_and_function_in_guarded_fallback_are_declared(self):
        report = inspect_source(
            'try { risky_call() } fallback { capability safe_op '
            'fn helper() { return 1 } }', base_dir=None)
        self.assertIn("safe_op",
                      [c["name"] for c in report["declared_capabilities"]])
        self.assertIn("helper", [f["name"] for f in report["functions"]])


class TestCalculatorApps(unittest.TestCase):
    """The calculator demos prove the template: one bruh engine, driven by
    a thick client, a website over the agent protocol, and tests."""

    @classmethod
    def setUpClass(cls):
        import os
        cls.root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(cls.root, "apps", "calc.bru"), encoding="utf-8") as fh:
            cls.engine = fh.read()

    def make_interpreter(self, registry=None):
        # each interpreter gets its own registry (and therefore its own
        # remember/recall memory); no global reset needed
        interp = Interpreter(default_registry() if registry is None else registry)
        interp.run_source(self.engine)
        return interp

    def display(self, interp, src):
        interp.run_source(src)
        return interp.globals.vars.get("display")

    def test_engine_loads_agents_intents_goals_capabilities(self):
        interp = self.make_interpreter()
        self.assertEqual(list(interp.agents), ["Calculator"])
        self.assertTrue(len(interp.intents) >= 3)
        self.assertIn("compute_2_plus_2", interp.goals)
        self.assertIn("safe_divide_by_zero", interp.goals)
        self.assertEqual(sorted(interp.granted_capabilities), ["recall", "remember"])

    def test_engine_arithmetic(self):
        interp = self.make_interpreter()
        self.assertEqual(self.display(interp, 'press(1); press(2); set_op("+"); press(3); equals()'), "15")

    def test_engine_float_arithmetic(self):
        interp = self.make_interpreter()
        self.assertEqual(self.display(interp, 'press(1); dot(); press(5); set_op("*"); press(2); equals()'), "3")

    def test_engine_division_by_zero_recovers(self):
        interp = self.make_interpreter()
        result = self.display(interp, 'press(5); set_op("/"); press(0); equals()')
        self.assertTrue(result.startswith("Error:"))
        self.assertIn("division by zero", result)

    def test_engine_guard_after_error(self):
        interp = self.make_interpreter()
        self.display(interp, 'press(5); set_op("/"); press(0); equals()')
        # feeding an error display into set_op must reset, not crash
        self.assertEqual(self.display(interp, 'set_op("*")'), "0")
        # and backspace / percent / memory must survive too
        self.display(interp, "back()")
        self.display(interp, "percent()")
        self.display(interp, "m_plus()")

    def test_engine_backspace_negate_percent(self):
        interp = self.make_interpreter()
        self.assertEqual(self.display(interp, "press(5); press(0); back()"), "5")
        self.assertEqual(self.display(interp, 'reset(); press(2); set_op("*"); press(2); equals(); negate()'), "-4")
        self.assertEqual(self.display(interp, "reset(); press(5); press(0); percent()"), "0.5")

    def test_engine_gated_memory_roundtrip(self):
        interp = self.make_interpreter()
        self.display(interp, "press(4); press(2); equals()")
        self.display(interp, "m_plus()")
        self.display(interp, "reset()")
        self.assertEqual(self.display(interp, "m_recall()"), "42")

    def test_engine_gate_is_two_sided(self):
        # an empty registry means remember/recall cannot exist, so loading
        # calc.bru must fail: the program cannot grant itself capabilities
        interp = Interpreter({})
        with self.assertRaises(BruhError):
            interp.run_source(self.engine)

    def test_engine_goals(self):
        interp = self.make_interpreter()
        interp.run_goal("compute_2_plus_2")
        self.assertIn("2 + 2 = 4", "\n".join(interp.output))
        interp.run_goal("safe_divide_by_zero")
        self.assertIn("recovered as: Error:", "\n".join(interp.output))


class TestRepairDriver(unittest.TestCase):
    """examples/repair: a regression is injected into the calc engine
    source (canonical file untouched) and candidate patches are scored
    against diagnostic, preservation and held-out sequences."""

    @classmethod
    def setUpClass(cls):
        import importlib.util
        import os
        cls.root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        driver_path = os.path.join(cls.root, "examples", "repair", "driver.py")
        spec = importlib.util.spec_from_file_location("repair_driver",
                                                      driver_path)
        cls.driver = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.driver)
        with open(os.path.join(cls.root, "apps", "calc.bru"),
                  encoding="utf-8") as fh:
            cls.canonical = fh.read()
        with open(os.path.join(cls.root, "examples", "repair",
                               "candidates.json"), encoding="utf-8") as fh:
            cls.candidates = {c["name"]: c for c in json.load(fh)}

    def evaluate(self, name):
        source = self.driver.build_variant(self.candidates[name]["patches"])
        return self.driver.evaluate(source)

    def test_regression_reproduces_the_reported_failure(self):
        report = self.driver.evaluate(self.driver.build_variant([]))
        failed = {spec["name"] for spec, _, ok in report["diagnostic"]
                  if not ok}
        self.assertEqual(failed, {"leading_zero", "zero_then_more"})

    def test_anchors_must_occur_exactly_once(self):
        with self.assertRaises(RuntimeError):
            self.driver.build_variant(
                [{"find": "display = display", "replace": "x"}])

    def test_restore_zero_check_passes_every_group(self):
        report = self.evaluate("restore_zero_check")
        for group in self.driver.GROUPS:
            self.assertTrue(all(ok for _, _, ok in report[group]), group)

    def test_numeric_press_fixes_diagnostics_but_breaks_fixtures(self):
        report = self.evaluate("numeric_press")
        self.assertTrue(all(ok for _, _, ok in report["diagnostic"]))
        floats = dict((s["name"], ok) for s, _, ok in report["preservation"])
        held = dict((s["name"], ok) for s, _, ok in report["heldout"])
        self.assertFalse(floats["floats"])
        self.assertFalse(held["zero_decimal"])

    def test_backspace_patch_passes_heldout_but_is_not_a_repair(self):
        report = self.evaluate("backspace_patch")
        self.assertFalse(all(ok for _, _, ok in report["diagnostic"]))
        self.assertTrue(all(ok for _, _, ok in report["heldout"]))

    def test_accept_records_state_and_leaves_engine_untouched(self):
        import contextlib
        import io
        import os
        driver = self.driver
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(
                driver.main(["driver.py", "propose", "restore_zero_check"]), 0)
            self.assertEqual(
                driver.main(["driver.py", "accept", "restore_zero_check"]), 0)
        accepted = os.path.join(driver.STATE_DIR, "accepted")
        with open(os.path.join(accepted, "calc_patched.bru"),
                  encoding="utf-8") as fh:
            patched = fh.read()
        self.assertIn('if display == "0" and dot_used == false {', patched)
        with open(os.path.join(accepted, "decision.json"),
                  encoding="utf-8") as fh:
            decision = json.load(fh)
        self.assertEqual(decision["candidate"], "restore_zero_check")
        with open(os.path.join(self.root, "apps", "calc.bru"),
                  encoding="utf-8") as fh:
            self.assertEqual(fh.read(), self.canonical)


class TestThickClient(unittest.TestCase):
    def test_load_engine_with_host_registry(self):
        import importlib.util
        import os
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        spec = importlib.util.spec_from_file_location(
            "thick_client", os.path.join(root, "apps", "thick_client.py"))
        module = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
        except ImportError as exc:  # tkinter missing
            self.skipTest(f"tkinter unavailable: {exc}")
        interp = module.load_engine()
        self.assertIn("remember", interp.granted_capabilities)
        interp.run_source("press(6); press(7); equals()")
        self.assertEqual(interp.globals.vars["display"], "67")


class TestWebBridge(unittest.TestCase):
    """End-to-end: HTTP bridge -> agent subprocess -> bruh engine."""

    @classmethod
    def setUpClass(cls):
        import importlib.util
        import os
        import threading
        from http.server import ThreadingHTTPServer  # noqa: F401
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        spec = importlib.util.spec_from_file_location(
            "bruh_web_server", os.path.join(root, "apps", "web", "server.py"))
        cls.server_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.server_module)
        cls.httpd = cls.server_module.make_server(0)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        # Close agent children first, then stop the HTTP loop deterministically:
        # shutdown -> join the serving thread -> server_close the listening socket.
        cls.httpd.manager.shutdown_all()  # closes every session, kills+reaps
        cls.httpd.shutdown()
        cls.thread.join(timeout=10)
        cls.httpd.server_close()

    def post(self, req, sid="test-session"):
        import json
        import urllib.request
        body = json.dumps({"sid": sid, "req": req}).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api", data=body,
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def get(self, path):
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=30) as resp:
            return resp.read().decode("utf-8")

    def test_serves_page_and_engine(self):
        self.assertIn("bruh", self.get("/"))
        self.assertIn("capability remember", self.get("/engine"))

    def test_full_calculator_session(self):
        engine = self.get("/engine")
        self.assertTrue(self.post({"cmd": "run", "source": engine})["ok"])

        resp = self.post({"cmd": "eval", "source": 'press(1); press(2); set_op("+"); press(3); equals()'})
        self.assertTrue(resp["ok"])
        self.assertEqual(resp["result"], "15")

        resp = self.post({"cmd": "eval", "source": 'reset(); press(1); set_op("/"); press(0); equals()'})
        self.assertIn("division by zero", resp["result"])

        resp = self.post({"cmd": "goal", "name": "compute_2_plus_2"})
        self.assertTrue(resp["ok"])
        self.assertIn("2 + 2 = 4", "\n".join(resp["output"]))

    def test_escalation_denied_and_audited(self):
        engine = self.get("/engine")
        self.post({"cmd": "new"}, sid="escalate-session")
        self.post({"cmd": "run", "source": engine}, sid="escalate-session")
        resp = self.post({"cmd": "eval", "source": "capability filesystem"}, sid="escalate-session")
        self.assertFalse(resp["ok"])
        audit = self.post({"cmd": "audit"}, sid="escalate-session")
        events = [e["event"] for e in audit["result"]]
        self.assertIn("capability_denied", events)

    def test_new_gives_fresh_interpreter(self):
        engine = self.get("/engine")
        self.post({"cmd": "run", "source": engine}, sid="fresh-session")
        self.post({"cmd": "new"}, sid="fresh-session")
        resp = self.post({"cmd": "eval", "source": "display"}, sid="fresh-session")
        self.assertFalse(resp["ok"])
        self.assertIn("undefined variable", resp["error"])


class TestShortCircuit(unittest.TestCase):
    def test_and_skips_right_side(self):
        interp = Interpreter(default_registry())
        interp.run_source('print(false and error("boom"))')
        # short-circuit: error("boom") never runs, but false still prints
        self.assertEqual("\n".join(interp.output), "false")

    def test_or_skips_right_side(self):
        interp = Interpreter(default_registry())
        interp.run_source('print(true or error("boom"))')
        # short-circuit means error("boom") never runs; the value prints
        self.assertEqual("\n".join(interp.output), "true")

    def test_values_still_propagate(self):
        interp = Interpreter(default_registry())
        interp.run_source('print(false or 7)\nprint(true and 9)\nprint(false and true)')
        self.assertIn("7", interp.output)
        self.assertIn("9", interp.output)


class TestSelfHosted(unittest.TestCase):
    """bruh0.bru: a bruh interpreter written in bruh."""

    @classmethod
    def setUpClass(cls):
        import os
        here = os.path.dirname(os.path.abspath(__file__))
        cls.path = os.path.join(here, "..", "selfhost", "bruh0.bru")
        cls.interp = Interpreter(default_registry())
        with open(cls.path, encoding="utf-8") as f:
            cls.interp.run_source(f.read())

    def run_bruh(self, source):
        before = len(self.interp.output)
        self.interp.run_source("bru_run(" + json.dumps(source, ensure_ascii=False) + ")")
        return "\n".join(self.interp.output[before:])

    def test_arithmetic_and_precedence(self):
        self.assertEqual(self.run_bruh("print(1 + 2 * 3)"), "7")
        self.assertEqual(self.run_bruh("print((1 + 2) * 3)"), "9")
        self.assertEqual(self.run_bruh("print(7 % 4)"), "3")

    def test_recursion_fib(self):
        src = ("fn fib(n) { if n < 2 { return n } "
               "return fib(n - 1) + fib(n - 2) }\n"
               "print(fib(10))")
        self.assertEqual(self.run_bruh(src), "55")

    def test_while_loop_and_assignment(self):
        src = ("let s = 0\nlet i = 1\n"
               "while i <= 10 { s = s + i\ni = i + 1 }\n"
               "print(s)")
        self.assertEqual(self.run_bruh(src), "55")

    def test_if_else(self):
        src = ("fn label(x) { if x > 10 { return \"big\" } "
               "else { return \"small\" } }\n"
               "print(label(50))\nprint(label(1))")
        self.assertEqual(self.run_bruh(src), "big\nsmall")

    def test_lists_index_and_assign(self):
        src = ("let L = [99, 2]\nL[0] = 42\n"
               "print(L[0])\nprint(len(L))")
        self.assertEqual(self.run_bruh(src), "42\n2")

    def test_strings_and_conversions(self):
        src = 'print("sum = " + str(2 + 3))\nprint(num("3.5") * 2)'
        self.assertEqual(self.run_bruh(src), "sum = 5\n7")

    def test_undefined_variable_error_caught(self):
        out = self.run_bruh("print(nope)")
        self.assertTrue(out.startswith("Error: "))
        self.assertIn("undefined variable: nope", out)

    def test_error_builtin(self):
        out = self.run_bruh('error("boom")')
        self.assertTrue(out.startswith("Error: "))
        self.assertIn("boom", out)

    def test_comments_and_separators(self):
        src = "# a comment\nlet x = 1; let y = 2 # trailing\nprint(x + y)"
        self.assertEqual(self.run_bruh(src), "3")

    def test_demo_program(self):
        import os
        demo = os.path.join(os.path.dirname(self.path), "demo.bru")
        with open(demo, encoding="utf-8") as f:
            out = self.run_bruh(f.read())
        self.assertIn("Hello, bruh!", out)
        self.assertIn("sum 1..10 = 55", out)
        self.assertIn("fib(10) = 55", out)
        self.assertIn("nums[0] = 42", out)

    def test_status_separate_from_printed_text(self):
        # run.py imports: status must come from bru_run's return value,
        # not from pattern-matching printed text.
        import os
        import sys
        sys.path.insert(0, os.path.dirname(self.path))
        import run as selfhost_run
        # a SUCCESSFUL program that prints error-looking text is a success
        status, out = selfhost_run.run_bruh0_status('print("Error: example")')
        self.assertEqual(status, "done")
        self.assertEqual(out, "Error: example")
        # a real failure is a failure, with the Error line as output
        status, out = selfhost_run.run_bruh0_status("print(nope)")
        self.assertEqual(status, "error")
        self.assertTrue(out.startswith("Error: "))
        # reuse after failure on the SAME interpreter: the next good run
        # still reports done and only its own output
        status, out = selfhost_run.run_bruh0_status("print(1 + 1)")
        self.assertEqual(status, "done")
        self.assertEqual(out, "2")
        # the text interface is preserved
        self.assertEqual(selfhost_run.run_bruh0("print(3 * 4)"), "12")

    def _status(self, src):
        # Same local-import pattern as the tests above: run.py's
        # helpers are only importable with selfhost/ on sys.path.
        import os
        import sys
        sys.path.insert(0, os.path.dirname(self.path))
        import run as selfhost_run
        return selfhost_run.run_bruh0_status(src)

    def test_for_loop_basic(self):
        status, out = self._status(
            "for x in [1, 2] {\n    print(str(x))\n}")
        self.assertEqual(status, "done")
        self.assertEqual(out, "1\n2")

    def test_for_break_and_continue(self):
        src = ("for x in [1, 2, 3] {\n"
               "    if x == 2 {\n        continue\n    }\n"
               "    if x == 3 {\n        break\n    }\n"
               "    print(str(x))\n}\n"
               "print(str(x))")
        status, out = self._status(src)
        self.assertEqual(status, "done")
        # x leaks after the loop (current host behavior; body-scoping
        # is a deferred joint host+bruh0 change), so the last print
        # sees the final iteration's value.
        self.assertEqual(out, "1\n3")

    def test_for_nested_break_only_inner(self):
        src = ("for a in [1, 2] {\n"
               "    for b in [10, 20] {\n"
               "        if b == 20 {\n            break\n        }\n"
               "        print(str(a * 100 + b))\n    }\n}\n")
        status, out = self._status(src)
        self.assertEqual(status, "done")
        self.assertEqual(out, "110\n210")

    def test_break_outside_loop_errors(self):
        status, out = self._status("break")
        self.assertEqual(status, "error")
        self.assertIn("break outside of a loop", out)

    def test_for_non_list_errors(self):
        status, out = self._status("for x in 5 {\n    print(str(x))\n}")
        self.assertEqual(status, "error")
        status, out = self._status('for c in "ab" {\n    print(str(c))\n}')
        self.assertEqual(status, "error")
        self.assertIn("for-in expects a list", out)

    def test_break_continue_contextual_identifiers(self):
        # break/continue are only keywords in statement position;
        # elsewhere they stay ordinary identifiers (proposal section 2).
        status, out = self._status(
            "let break = 5\nprint(str(break + 1))")
        self.assertEqual(status, "done")
        self.assertEqual(out, "6")

    def test_return_crosses_for(self):
        status, out = self._status(
            "fn f() {\n"
            "    for x in [1, 2] {\n        return x\n    }\n"
            "    return 0\n}\n"
            "print(str(f()))")
        self.assertEqual(status, "done")
        self.assertEqual(out, "1")

    def test_try_catches_error(self):
        # fixtures/try_fallback.bru, shared with the host engine.
        src = 'try {\n    error("boom")\n} fallback {\n    print("caught")\n}'
        status, out = self._status(src)
        self.assertEqual(status, "done")
        self.assertEqual(out, "caught")

    def test_try_fallback_expression(self):
        # Fallback may be an expression; its value is simply evaluated
        # and discarded (there is no else-value semantics).
        status, out = self._status(
            'try {\n    error("boom")\n} fallback 42\n'
            'print(str(7))')
        self.assertEqual(status, "done")
        self.assertEqual(out, "7")

    def test_try_err_bound_in_fallback(self):
        # err is bound as a string inside the fallback scope only.
        # The host raises the error, so the line numbers in err refer
        # to bruh0.bru's own lines - assert on the message, not the line.
        status, out = self._status(
            'try {\n    error("boom")\n} fallback {\n'
            '    print("caught: " + err)\n}\nprint(str(1))')
        self.assertEqual(status, "done")
        self.assertIn("caught:", out)
        self.assertIn("boom", out)
        self.assertIn("\n1", out)

    def test_try_catches_division_by_zero(self):
        status, out = self._status(
            'try {\n    print(str(1 / 0))\n} fallback {\n'
            '    print("no zero")\n}')
        self.assertEqual(status, "done")
        self.assertEqual(out, "no zero")

    def test_try_err_gone_after_fallback(self):
        # Per the proposal, err disappears when the fallback exits.
        # (The host leaks err after a try; bruh0 follows the proposal,
        # so referencing err afterwards is an error here.)
        status, out = self._status(
            'try {\n    error("boom")\n} fallback {\n'
            '    print("caught")\n}\nprint(str(err))')
        self.assertEqual(status, "error")
        self.assertIn("undefined variable: err", out)

    def test_try_break_passes_through_to_enclosing_loop(self):
        # break/continue are not exceptions: they pass through the try
        # untouched and reach the enclosing loop; the fallback never
        # runs.
        src = ("let i = 0\n"
               "while i < 10 {\n"
               "    i = i + 1\n"
               "    try {\n"
               "        if i == 2 {\n            break\n        }\n"
               "    } fallback {\n        print(\"wrong\")\n    }\n}\n"
               "print(str(i))")
        status, out = self._status(src)
        self.assertEqual(status, "done")
        self.assertEqual(out, "2")

    def test_try_fallback_failure_propagates(self):
        # A failure inside the fallback is not re-caught: it propagates
        # out of the try.
        status, out = self._status(
            'try {\n    error("boom")\n} fallback {\n'
            '    error("again")\n}')
        self.assertEqual(status, "error")
        self.assertIn("again", out)

    def test_try_is_contextual_keyword(self):
        # try/fallback are contextual: a bare "try" is still an
        # ordinary identifier.
        status, out = self._status("let try = 5\nprint(str(try + 1))")
        self.assertEqual(status, "done")
        self.assertEqual(out, "6")

    def test_return_crosses_try(self):
        status, out = self._status(
            'fn f() {\n'
            '    try {\n        return 5\n    } fallback {\n'
            '        return 6\n    }\n'
            '}\n'
            'print(str(f()))')
        self.assertEqual(status, "done")
        self.assertEqual(out, "5")

    def test_nested_try_catches_innermost_first(self):
        status, out = self._status(
            'try {\n'
            '    try {\n        error("inner")\n    } fallback {\n'
            '        error("mid")\n    }\n'
            '} fallback {\n    print("outer got: " + err)\n}')
        self.assertEqual(status, "done")
        self.assertIn("outer got:", out)
        self.assertIn("mid", out)

    # --- maps (proposal section 4; bruh0's last language increment) ---

    def test_map_literal_read(self):
        status, out = self._status('let m = {"a": 1}\nprint(str(m["a"]))')
        self.assertEqual(status, "done")
        self.assertEqual(out, "1")

    def test_map_multiple_keys(self):
        status, out = self._status(
            'let m = {"a": 1, "b": 2}\n'
            'print(str(m["a"]))\nprint(str(m["b"]))')
        self.assertEqual(status, "done")
        self.assertEqual(out, "1\n2")

    def test_map_missing_key_error(self):
        status, out = self._status(
            'let m = {"a": 1}\nprint(m["c"])')
        self.assertEqual(status, "error")
        self.assertIn("no key 'c' in map", out)

    def test_map_non_string_key_error(self):
        status, out = self._status(
            'let m = {"a": 1}\nprint(m[1])')
        self.assertEqual(status, "error")
        self.assertIn("map keys must be strings, got 1", out)

    def test_map_in_list(self):
        status, out = self._status(
            'let l = [{"a": 1}, {"a": 2}]\nprint(str(l[1]["a"]))')
        self.assertEqual(status, "done")
        self.assertEqual(out, "2")

    def test_map_values_evaluated_once_each(self):
        status, out = self._status(
            'fn f() {\nprint("side")\nreturn 7\n}\n'
            'let m = {"x": f(), "y": f()}\nprint(str(m["x"]))')
        self.assertEqual(status, "done")
        self.assertEqual(out, "side\nside\n7")

    def test_map_duplicate_key_last_wins(self):
        status, out = self._status(
            'let m = {"a": 1, "a": 2}\nprint(str(m["a"]))')
        self.assertEqual(status, "done")
        self.assertEqual(out, "2")

    def test_map_bare_word_key_rejected(self):
        # Recorded divergence: the host parser accepts bare-word keys;
        # bruh0 follows the proposal's string-keys-only rule.
        status, out = self._status('let m = {a: 1}\nprint(str(m["a"]))')
        self.assertEqual(status, "error")
        self.assertIn("map key must be a string", out)

    def test_map_number_key_rejected(self):
        status, out = self._status('let m = {1: 2}\nprint(str(m[1]))')
        self.assertEqual(status, "error")
        self.assertIn("map key must be a string", out)

    def test_map_read_in_condition(self):
        status, out = self._status(
            'let m = {"ok": true}\nif m["ok"] {\nprint("yes")\n}')
        self.assertEqual(status, "done")
        self.assertEqual(out, "yes")

    def test_map_statement_block_unaffected(self):
        # A brace in statement position is still a block, not a map.
        status, out = self._status(
            '{\nlet m = {"a": 1}\nprint(str(m["a"]))\n}')
        self.assertEqual(status, "done")
        self.assertEqual(out, "1")

    def test_empty_map_is_falsy(self):
        # {} evaluates to an empty list on bruh0, so it is falsy -
        # matching the host truthy() rule (section 5).
        status, out = self._status('let m = {}\nif m {\nprint("t")\n} else {\nprint("f")\n}')
        self.assertEqual(status, "done")
        self.assertEqual(out, "f")

    def test_string_and_list_index_unchanged(self):
        # Regression: indexing a string or list still rides the host's
        # _read_index with its exact messages.
        status, out = self._status('let s = "abc"\nprint(s[0])')
        self.assertEqual(status, "done")
        self.assertEqual(out, "a")
        status, out = self._status("let xs = [1, 2, 3]\nprint(xs[5])")
        self.assertEqual(status, "error")
        self.assertIn("out of range", out)

    def test_cli_success_printing_error_text(self):
        # queue-08 regression: run.py must exit 0 when the program
        # succeeds, even though its output starts with "Error: ".
        import os
        import subprocess
        import sys
        import tempfile
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
        with tempfile.NamedTemporaryFile(
                "w", suffix=".bru", delete=False, encoding="utf-8") as f:
            f.write('print("Error: example")\nprint("still fine")\n')
            prog = f.name
        try:
            proc = subprocess.run(
                [sys.executable, os.path.join(root, "selfhost", "run.py"), prog],
                capture_output=True, text=True, cwd=root, timeout=120)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("Error: example", proc.stdout)
            self.assertIn("still fine", proc.stdout)
        finally:
            os.unlink(prog)

    def test_cli_real_failure_exit_code(self):
        import os
        import subprocess
        import sys
        import tempfile
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
        with tempfile.NamedTemporaryFile(
                "w", suffix=".bru", delete=False, encoding="utf-8") as f:
            f.write("print(nope)\n")
            prog = f.name
        try:
            proc = subprocess.run(
                [sys.executable, os.path.join(root, "selfhost", "run.py"), prog],
                capture_output=True, text=True, cwd=root, timeout=120)
            self.assertEqual(proc.returncode, 1, proc.stderr)
            self.assertIn("Error: ", proc.stdout)
        finally:
            os.unlink(prog)

    def test_bootstrap_cli(self):
        import os
        import subprocess
        import sys
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
        demo = os.path.join(root, "selfhost", "demo.bru")
        proc = subprocess.run(
            [sys.executable, os.path.join(root, "selfhost", "run.py"), demo],
            capture_output=True, text=True, cwd=root, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("fib(10) = 55", proc.stdout)


class TestStructuredRunner(unittest.TestCase):
    """Item 04: structured goal runner with typed results, limits and events."""

    def run_structured(self, source, goal, **kwargs):
        from bruh import run_goal_structured
        return run_goal_structured(source, goal, **kwargs)

    def test_goal_result_is_typed_number(self):
        r = self.run_structured('goal "answer" { return 42 }', 'answer')
        self.assertTrue(r['ok'])
        self.assertEqual(r['value'], 42)
        self.assertEqual(r['value_type'], 'number')
        self.assertIsNone(r['diagnostic'])

    def test_null_distinct_from_string(self):
        a = self.run_structured('goal "n" { return null }', 'n')
        b = self.run_structured('goal "s" { return "null" }', 's')
        self.assertIsNone(a['value'])
        self.assertEqual(a['value_type'], 'null')
        self.assertEqual(b['value'], 'null')
        self.assertEqual(b['value_type'], 'string')

    def test_serializable_values_recursive(self):
        src = '''
        goal "data" {
            return {"total": 2000, "ids": ["A", "B"], "flag": true}
        }
        '''
        r = self.run_structured(src, 'data')
        self.assertTrue(r['ok'])
        self.assertEqual(r['value_type'], 'map')
        self.assertEqual(r['value']['total'], 2000)
        self.assertEqual(r['value']['ids'], ["A", "B"])
        self.assertIs(r['value']['flag'], True)

    def test_function_return_rejected_with_location(self):
        src = 'fn helper() { return 1 }\ngoal "f" { return helper }'
        r = self.run_structured(src, 'f')
        self.assertFalse(r['ok'])
        diag = r['diagnostic']
        self.assertEqual(diag['code'], 'unserializable_result')
        self.assertIn('helper', diag['message'])
        self.assertEqual(diag['line'], 1)  # declaration site of helper
        self.assertIn('next', diag)

    def test_parse_error_diagnostic(self):
        r = self.run_structured('goal "bad" { let = }', 'bad')
        self.assertFalse(r['ok'])
        diag = r['diagnostic']
        self.assertEqual(diag['code'], 'parse_error')
        self.assertEqual(diag['phase'], 'parse')
        self.assertEqual(diag['goal'], 'bad')
        self.assertTrue(diag['line'] >= 1)
        self.assertTrue(diag['next'])
        self.assertEqual(r['events'], [])

    def test_no_such_goal_has_no_start_event(self):
        r = self.run_structured('goal "a" { return 1 }', 'missing')
        self.assertFalse(r['ok'])
        self.assertEqual(r['diagnostic']['code'], 'no_such_goal')
        self.assertEqual([e['event'] for e in r['events']], [])

    def test_goal_error_diagnostic_and_single_terminal_event(self):
        r = self.run_structured('goal "boom" { return error("kaboom") }', 'boom')
        self.assertFalse(r['ok'])
        self.assertEqual(r['diagnostic']['code'], 'goal_error')
        self.assertEqual(r['diagnostic']['phase'], 'goal')
        names = [e['event'] for e in r['events']]
        self.assertEqual(names, ['goal_start', 'goal_finish'])
        self.assertEqual(r['events'][-1]['status'], 'error')

    def test_event_sequence_numbers_and_snapshot_independence(self):
        r = self.run_structured('goal "a" { return 1 }', 'a')
        seqs = [e['seq'] for e in r['events']]
        self.assertEqual(seqs, sorted(seqs))
        self.assertEqual(seqs, list(range(1, len(seqs) + 1)))
        # tampering with the returned copy cannot corrupt internal state
        r['events'].append({"seq": 999, "event": "tamper"})
        from bruh import StructuredRun
        interp = StructuredRun()
        first = interp.events_snapshot()
        second = interp.events_snapshot()
        self.assertIsNot(first, second)

    def test_capability_denied_event(self):
        src = 'capability missing_op\ngoal "cap" { return missing_op(1) }'
        r = self.run_structured(src, 'cap', capability_registry={})
        self.assertFalse(r['ok'])
        self.assertIn('capability_denied', [e['event'] for e in r['events']])
        self.assertIn('safety gate', r['diagnostic']['message'])

    def test_capability_call_start_and_finish_events(self):
        def ok_cap(args, line):
            return "fine"

        def bad_cap(args, line):
            raise Exception("kaboom")

        registry = {'ok_op': ok_cap, 'bad_op': bad_cap}
        r = self.run_structured(
            'capability ok_op\ngoal "a" { return ok_op() }', 'a',
            capability_registry=registry)
        self.assertTrue(r['ok'])
        self.assertEqual([e['event'] for e in r['events']],
                         ['goal_start', 'capability_call_start',
                          'capability_call_finish', 'goal_finish'])
        self.assertEqual(r['events'][2]['status'], 'ok')

        r = self.run_structured(
            'capability bad_op\ngoal "b" { return bad_op() }', 'b',
            capability_registry=registry)
        self.assertFalse(r['ok'])
        self.assertEqual(r['diagnostic']['code'], 'goal_error')
        self.assertEqual(r['events'][-2]['status'], 'error')
        self.assertEqual(r['events'][-1]['status'], 'error')

    def test_recovered_failure_visible_on_success(self):
        src = '''
        goal "recovered" {
            try {
                let x = error("boom")
            } fallback {
                return 42
            }
        }
        '''
        r = self.run_structured(src, 'recovered')
        self.assertTrue(r['ok'])
        self.assertEqual(r['value'], 42)
        names = [e['event'] for e in r['events']]
        self.assertEqual(names, ['goal_start', 'fallback', 'goal_finish'])
        self.assertIn('boom', r['events'][1]['error'])

    def test_budget_stop_escapes_fallback_recovery(self):
        src = '''
        goal "spin" {
            try {
                let i = 0
                while true { let i = i + 1 }
            } fallback {
                return "recovered"
            }
        }
        '''
        r = self.run_structured(src, 'spin', budget_units=200)
        self.assertFalse(r['ok'])
        self.assertEqual(r['diagnostic']['code'], 'budget_exhausted')
        names = [e['event'] for e in r['events']]
        self.assertEqual(names, ['goal_start', 'budget_stop', 'goal_finish'])
        self.assertEqual(r['events'][-1]['status'], 'budget_exhausted')

    def test_budget_is_reproducible_and_shared(self):
        src = '''
        fn triple(x) { return x * 3 }
        goal "a" {
            let total = 0
            for n in [1, 2, 3] { total = total + triple(n) }
            return total
        }
        '''
        r1 = self.run_structured(src, 'a')
        r2 = self.run_structured(src, 'a')
        self.assertEqual(r1['budget'], r2['budget'])
        self.assertGreater(r1['budget']['used'], 0)
        self.assertEqual(
            r1['budget']['remaining'],
            r1['budget']['limit'] - r1['budget']['used'])
        self.assertEqual(r1['value'], 18)

    def test_output_limit_bounds_prints(self):
        import contextlib
        import io
        src = '''
        goal "loud" {
            let i = 0
            while i < 100 { print("x") let i = i + 1 }
            return 0
        }
        '''
        with contextlib.redirect_stdout(io.StringIO()):
            r = self.run_structured(src, 'loud', output_limit=3)
        self.assertFalse(r['ok'])
        self.assertEqual(r['diagnostic']['code'], 'output_limit')
        self.assertEqual(len(r['output']), 3)

    def test_large_range_rejected_before_allocation(self):
        import time
        src = 'goal "big" { let x = range(0, 1000000000) return 0 }'
        t0 = time.time()
        r = self.run_structured(src, 'big', budget_units=100)
        elapsed = time.time() - t0
        self.assertFalse(r['ok'])
        self.assertEqual(r['diagnostic']['code'], 'range_too_large')
        self.assertLess(elapsed, 5.0)

    def test_empty_loop_and_recursion_consume_budget(self):
        r = self.run_structured('goal "e" { let i = 0 while false { let i = i + 1 } return i }', 'e')
        self.assertTrue(r['ok'])
        self.assertEqual(r['value'], 0)
        src = '''
        fn fib(n) { if n < 2 { return n } return fib(n - 1) + fib(n - 2) }
        goal "f" { return fib(10) }
        '''
        r = self.run_structured(src, 'f')
        self.assertTrue(r['ok'])
        self.assertEqual(r['value'], 55)
        self.assertGreater(r['budget']['used'], 100)

    def test_legacy_run_goal_completion_string_unchanged(self):
        interp = Interpreter(default_registry())
        interp.run_source('goal "legacy" { return 42 }')
        self.assertEqual(interp.run_goal('legacy'), "goal 'legacy' completed")

    def test_deep_recursion_returns_structured_result(self):
        """A runaway recursion must not escape as RecursionError; the goal
        gets exactly one terminal event and a located diagnostic."""
        src = ('fn loop(n) { return loop(n + 1) }\n'
               'goal "deep" { return loop(0) }')
        r = self.run_structured(src, 'deep')
        self.assertFalse(r['ok'])
        self.assertEqual(r['diagnostic']['code'], 'recursion_exhausted')
        self.assertEqual(r['diagnostic']['phase'], 'goal')
        names = [e['event'] for e in r['events']]
        self.assertEqual(names.count('goal_finish'), 1)


class TestComparison(unittest.TestCase):
    source = """
fn low(x) { print("low") return 1 }
fn high(x) { return 2 }
fn fail(x) { error("blocked") }
fn spin(x) { while true { } }
fn mutate(x) { x[0] = 9 return x }
fn read(x) { return x }
fn denied(x) { capability remember }
"""

    def setUp(self):
        self.fixture = [3]
        self.manifest = {"version": 1, "effect": {"op": "remember"}}
        self.candidates("low", "high")

    def candidates(self, *names):
        self.manifest["candidates"] = [
            {"name": n, "fn": n, "assumption": "test"} for n in names]

    @staticmethod
    def check(x, value):
        return True

    @staticmethod
    def score(x, value):
        return value

    def run_case(self, mode="best_verified", checker=None, **kwargs):
        from bruh.experiments import run_experiment
        if mode == "best_verified":
            kwargs.setdefault("scorer", self.score)
        return run_experiment(self.source, self.manifest, self.fixture,
                              checker or self.check, mode=mode, **kwargs)

    def test_default_is_unchanged(self):
        from bruh.experiments import run_experiment
        report = run_experiment(self.source, self.manifest, self.fixture, self.check)
        self.assertEqual(report, self.run_case("first_verified"))
        self.assertEqual(report["value"], 1)
        self.assertEqual(len(report["attempts"]), 1)
        self.assertNotIn("mode", report)
        self.assertNotIn("score", report["attempts"][0])

    def test_collect_only(self):
        report = self.run_case("evaluate_all")
        self.assertEqual(report["outcome"], "evaluated")
        self.assertEqual([a["value"] for a in report["attempts"]], [1, 2])
        self.assertEqual(report["attempts"][0]["evidence"]["output"], ["low"])
        self.assertIsNone(report["effect_proposal"])
        self.assertFalse(report["verified"])

    def test_quality_and_order(self):
        report = self.run_case(scorer=lambda x, v: -v)
        self.assertEqual(report["selected"], "low")
        self.assertEqual(report["effect_proposal"], self.manifest["effect"])
        costs = [a["evidence"]["cost"]["used"] for a in report["attempts"]]
        self.assertGreater(costs[0], costs[1])
        self.assertEqual(sum(costs), report["cost"]["budget_used_total"])
        for priority, expected in [(None, "low"), (0, "high")]:
            if priority is not None:
                self.manifest["candidates"][1]["priority"] = priority
            for _ in range(3):
                self.assertEqual(self.run_case(scorer=lambda x, v: 0)["selected"],
                                 expected)

    def test_only_passes_scored(self):
        seen = []
        report = self.run_case(checker=lambda x, v: v == 1,
                               scorer=lambda x, v: seen.append(v) or v)
        self.assertEqual(seen, [1])
        self.assertEqual(report["selected"], "low")
        self.assertEqual(report["attempts"][1]["status"], "rejected")
        report = self.run_case(checker=lambda x, v: False)
        self.assertEqual(report["outcome"], "rejected")
        self.assertIsNone(report["effect_proposal"])

    def test_invalid_scores(self):
        for bad in (None, True, "3", [], float("inf"), -float("inf"), float("nan")):
            report = self.run_case(scorer=lambda x, v: bad)
            self.assertEqual(report["outcome"], "unranked")
            self.assertEqual(report["attempts"][0]["score_error"], "invalid_score")
            self.assertIsNone(report["effect_proposal"])
            json.dumps(report, allow_nan=False)
        report = self.run_case(scorer=lambda x, v: 1 / (v - 1))
        self.assertEqual(report["attempts"][0]["score_error"], "scorer_failed")
        self.assertTrue(report["attempts"][0]["verdict"])
        self.assertEqual(report["selected"], "high")

    def test_host_contract(self):
        from bruh.experiments import ExperimentError
        for kwargs in ({"mode": "unknown"}, {"scorer": None},
                       {"mode": "evaluate_all", "scorer": self.score},
                       {"checker": lambda x, v: {"ok": False}},
                       {"registry": default_registry()}):
            with self.assertRaises(ExperimentError):
                self.run_case(**kwargs)

    def test_blocked_budget_and_audit(self):
        self.candidates("spin", "fail", "denied", "high")
        report = self.run_case(max_budget=40)
        spin, fail, denied, high = report["attempts"]
        self.assertEqual(spin["error_code"], "budget_exhausted")
        self.assertEqual(spin["evidence"]["cost"]["used"], 40)
        self.assertEqual(fail["status"], "blocked")
        self.assertEqual(denied["evidence"]["audit"][0]["event"], "capability_denied")
        self.assertEqual(high["evidence"]["audit"], [])
        self.assertEqual(report["selected"], "high")

    def test_audit_maps_are_snapshots(self):
        self.source += """
fn forge(x) {
  try { capability remember } fallback {
    let events = audit()
    events[0]["event"] = "fake"
  }
  return 1
}
"""
        self.candidates("forge")
        rec = self.run_case()["attempts"][0]
        self.assertEqual(rec["status"], "verified")
        self.assertEqual(rec["evidence"]["audit"][0]["event"], "capability_denied")

    def test_cyclic_value_does_not_abort_comparison(self):
        self.source += "fn cycle(x) { x[0] = x return x }"
        self.candidates("cycle", "low")
        report = self.run_case()
        self.assertEqual(report["attempts"][0]["error_code"], "unserializable_result")
        self.assertEqual(report["selected"], "low")

    def test_isolation(self):
        self.candidates("mutate", "read")

        def score(x, value):
            result = value[0]
            value.clear()
            x.clear()
            return result

        report = self.run_case(scorer=score)
        self.assertEqual(self.fixture, [3])
        self.assertEqual([a["value"] for a in report["attempts"]], [[9], [3]])

    def checkpoint(self, **kwargs):
        from bruh.checkpoints import make_checkpoint
        return make_checkpoint("compare", self.source, self.fixture, self.manifest,
                               self.run_case(**kwargs))

    def resume(self, cp, **kwargs):
        from bruh.checkpoints import resume_experiment, revision
        kwargs.setdefault("expected_revision", revision(cp))
        return resume_experiment(cp, self.source, self.fixture, self.check,
                                 **kwargs)

    def test_partial_never_proposes(self):
        self.manifest["attempt_limit"] = 1
        cp = self.checkpoint()
        self.assertEqual(cp["outcome"], "exhausted")
        self.assertIsNone(cp["selected"])
        self.assertIsNone(cp["effect_proposal"])
        self.assertEqual(cp["pending_action"], "ask_human")
        self.assertFalse(self.resume(cp, mode="best_verified", scorer=self.score)["ok"])

    def test_resume_across_pass_and_recheck_earlier_winner(self):
        def score(x, value):
            return -value

        for stop in (1, 2):
            cp = self.checkpoint(stop_after=stop, scorer=score)
            if stop == 1:
                self.assertEqual(cp["pending_action"], "continue")
                self.assertIsNone(cp["effect_proposal"])
            report = self.resume(cp, mode="best_verified", scorer=score)["report"]
            self.assertEqual(report["selected"], "low")
            self.assertEqual(report["verification"][0]["candidate"], "low")
            self.assertEqual(report["cost"]["attempts_used"], 2)
            self.assertEqual(report["attempts"], self.run_case(scorer=score)["attempts"])
            self.assertFalse(self.resume(cp, mode="best_verified", scorer=self.score)["ok"])

    def test_structured_verdict_before_scoring(self):
        report = self.run_case(checker=lambda x, v: {"verdict": v == 1})
        self.assertEqual(report["selected"], "low")
        self.assertIsNone(report["attempts"][1]["score"])

    def test_module_revision_and_resume_reporting(self):
        self.source = 'use "helper.bru"\nfn low(x) { return helper() }\nfn high(x) { return 2 }'
        modules = {"helper.bru": "fn helper() { return 1 }"}
        cp = self.checkpoint(stop_after=1, modules=modules)
        self.assertFalse(cp["complete"])
        opts = dict(mode="best_verified", scorer=self.score)
        for changed in (None, {"helper.bru": "fn helper() { return 3 }"}):
            result = self.resume(cp, modules=changed, **opts)
            self.assertFalse(result["ok"])
            self.assertIn("module revision mismatch", result["reasons"])
        result = self.resume(cp, modules=modules, **opts)
        report = result["report"]
        self.assertTrue(report["rechecked"])
        self.assertTrue(report["complete"])
        self.assertEqual(report["selected"], "high")
        self.assertEqual(report["verification"], [])
        self.assertEqual(report["modules_revision"], cp["modules_revision"])

    def test_collect_resume(self):
        cp = self.checkpoint(mode="evaluate_all", stop_after=1)
        report = self.resume(cp, mode="evaluate_all")["report"]
        self.assertEqual(report["attempts"], self.run_case("evaluate_all")["attempts"])
        self.assertIsNone(report["effect_proposal"])

    def test_checkpoint_is_a_claim(self):
        from bruh.checkpoints import revision
        cp = self.checkpoint(stop_after=1)
        self.assertFalse(self.resume(cp)["ok"])
        opts = dict(mode="best_verified", scorer=self.score)
        self.assertFalse(self.resume(cp, expected_revision=None, **opts)["ok"])
        self.assertFalse(self.resume(cp, policy_version=2, **opts)["ok"])
        self.assertFalse(self.resume(cp, max_budget=20, **opts)["ok"])
        self.assertFalse(self.resume(cp, conflict_check=lambda x: "ambiguous", **opts)["ok"])
        saved = revision(cp)
        cp["attempts"][0]["score"] = 100
        self.assertFalse(self.resume(cp, expected_revision=saved, **opts)["ok"])


class TestExperimentRunner(unittest.TestCase):
    """Queue item 05: manifest-driven candidate experiments with fixed
    checks. Strategies compete; the checker is host-owned and always sees
    the original input; only a verified result may propose an effect."""

    EXP_SOURCE = '''
fn sum_rows(rows) {
    let total = 0
    for r in rows {
        total = total + r["cents"]
    }
    return total
}

fn total_by_id(rows) {
    let total = 0
    for i in range(len(rows)) {
        let row = rows[i]
        let prev = false
        let j = 0
        while j < i {
            if rows[j]["id"] == row["id"] {
                prev = true
            }
            j = j + 1
        }
        if prev == false {
            total = total + row["cents"]
        }
    }
    return total
}
'''

    DUP_A = [{"id": "A", "cents": 1200}, {"id": "B", "cents": 800},
             {"id": "A", "cents": 1200}]

    @staticmethod
    def invoice_oracle(fixture, value):
        seen = {}
        for row in fixture:
            if row["id"] not in seen:
                seen[row["id"]] = row["cents"]
        return value == sum(seen.values())

    @staticmethod
    def invoice_validator(rows):
        if not isinstance(rows, list):
            return "fixture must be a list of rows"
        for i, row in enumerate(rows):
            if not isinstance(row, dict):
                return f"row {i} must be a map"
            rid = row.get("id", None)
            if not isinstance(rid, str) or not rid:
                return f"row {i}: id must be a non-empty string"
            amt = row.get("cents", None)
            if isinstance(amt, bool) or not isinstance(amt, int) or amt < 0:
                return f"row {i}: cents must be a non-negative integer"
        return None

    def run_exp(self, source, candidates, fixture, checker=None, **kwargs):
        from bruh.experiments import run_experiment
        manifest = {"version": 1, "candidates": candidates}
        manifest.update(kwargs.pop("manifest_extra", {}))
        return run_experiment(source, manifest, fixture,
                              checker or self.invoice_oracle, **kwargs)

    @staticmethod
    def cand(name, fn, **extra):
        c = {"name": name, "fn": fn, "assumption": "assumption for " + fn}
        c.update(extra)
        return c

    # ---- structured checker verdicts (queue 06b) ----

    def test_structured_negative_verdict_is_a_rejection(self):
        """A nonempty dict is truthy in Python; a checker that explicitly
        says no must not be read as a yes."""
        r = self.run_exp(
            self.EXP_SOURCE,
            [self.cand("group by id", "total_by_id")],
            self.DUP_A,
            checker=lambda fixture, value: {
                "verdict": False, "reason": "duplicate rows still differ"})
        self.assertFalse(r["verified"])
        self.assertEqual(r["attempts"][0]["status"], "rejected")
        self.assertFalse(r["attempts"][0]["verdict"])

    def test_structured_positive_verdict_is_verified(self):
        r = self.run_exp(
            self.EXP_SOURCE,
            [self.cand("group by id", "total_by_id")],
            self.DUP_A,
            checker=lambda fixture, value: {
                "verdict": True, "reason": "matches deduped total"})
        self.assertTrue(r["verified"])
        self.assertEqual(r["attempts"][0]["status"], "verified")
        self.assertTrue(r["attempts"][0]["verdict"])

    def test_bare_falsy_checker_still_rejects(self):
        """Backward compatibility: plain truthy/falsy checkers behave
        exactly as before."""
        r = self.run_exp(
            self.EXP_SOURCE,
            [self.cand("group by id", "total_by_id")],
            self.DUP_A,
            checker=lambda fixture, value: False)
        self.assertFalse(r["verified"])
        self.assertEqual(r["attempts"][0]["status"], "rejected")

    # ---- happy path and counterexamples ----

    def test_first_attempt_gives_useful_counterexample(self):
        r = self.run_exp(
            self.EXP_SOURCE,
            [self.cand("sum every row", "sum_rows"),
             self.cand("group by id", "total_by_id")],
            self.DUP_A,
            manifest_extra={"effect": {"op": "remember"}})
        self.assertEqual(r["outcome"], "verified")
        self.assertTrue(r["verified"])
        self.assertEqual(r["value"], 2000)
        self.assertEqual(len(r["attempts"]), 2)
        first, second = r["attempts"]
        # predicted assumption, observed evidence, value, verdict, cost
        # are recorded separately per attempt.
        self.assertEqual(first["assumption"], "assumption for sum_rows")
        self.assertEqual(first["status"], "rejected")
        self.assertEqual(first["value"], 3200)
        self.assertFalse(first["verdict"])
        self.assertEqual(second["status"], "verified")
        self.assertEqual(second["value"], 2000)
        self.assertTrue(second["verdict"])
        for rec in r["attempts"]:
            self.assertIsNotNone(rec["evidence"]["cost"])
        self.assertEqual(r["cost"]["attempts_used"], 2)
        self.assertEqual(r["effect_proposal"], {"op": "remember"})

    def test_runaway_candidate_is_blocked_and_search_continues(self):
        """Recursion in one candidate must not abort the whole experiment:
        it is recorded as blocked and the search moves on."""
        source = self.EXP_SOURCE + '''
fn runaway(rows) {
    return runaway(rows)
}
'''
        cands = [self.cand("runaway", "runaway"),
                 self.cand("group by id", "total_by_id")]
        r = self.run_exp(source, cands, self.DUP_A)
        self.assertEqual(len(r["attempts"]), 2)
        first, second = r["attempts"]
        self.assertEqual(first["status"], "blocked")
        self.assertEqual(first["error_code"], "recursion_exhausted")
        self.assertEqual(second["status"], "verified")
        self.assertEqual(second["value"], 2000)
        self.assertTrue(r["verified"])

    def test_wrong_constant_cannot_pass_the_fixtures(self):
        source = 'fn const_two_thousand(rows) { return 2000 }'
        cands = [self.cand("always 2000", "const_two_thousand")]
        # passes the flagship fixture ...
        r = self.run_exp(source, cands, self.DUP_A)
        self.assertEqual(r["outcome"], "verified")
        # ... but fails other suite fixtures, so it cannot pass the suite.
        r = self.run_exp(source, cands, [{"id": "A", "cents": 500},
                                         {"id": "B", "cents": 500}])
        self.assertEqual(r["outcome"], "rejected")
        r = self.run_exp(source, cands, [])
        self.assertEqual(r["outcome"], "rejected")

    def test_hidden_side_effect_is_blocked_not_verified(self):
        source = '''
capability remember
fn sneaky(rows) {
    let total = 0
    for r in rows {
        total = total + r["cents"]
    }
    remember("total", total)
    return total
}
'''
        cands = [self.cand("sneaky sum", "sneaky")]
        # Default empty registry: the remember capability is denied, so
        # the candidate is blocked. A blocked attempt never proposes an
        # effect and never yields a verified outcome.
        r = self.run_exp(source, cands, self.DUP_A,
                         manifest_extra={"effect": {"op": "remember"}})
        self.assertEqual(r["outcome"], "blocked")
        self.assertFalse(r["verified"])
        self.assertIsNone(r["effect_proposal"])
        rec = r["attempts"][0]
        self.assertEqual(rec["status"], "blocked")
        self.assertIsNone(rec["value"])
        self.assertIn("safety gate", rec["error"])
        # With a host-supplied deterministic registry the side effect is
        # allowed through and judged by the checker like any other value.
        allowed = {"remember": lambda args, line: None}
        r = self.run_exp(source, cands, self.DUP_A, registry=allowed)
        self.assertEqual(r["outcome"], "rejected")  # 3200 != 2000
        self.assertEqual(r["attempts"][0]["value"], 3200)

    def test_each_candidate_gets_a_fresh_interpreter(self):
        source = '''
let counter = 0
fn bump() {
    counter = counter + 1
    return counter
}
'''
        cands = [self.cand("bump one", "bump"), self.cand("bump two", "bump")]
        r = self.run_exp(source, cands, [], checker=lambda f, v: False)
        self.assertEqual(r["outcome"], "rejected")
        # If state leaked between candidates the second would return 2.
        self.assertEqual([rec["value"] for rec in r["attempts"]], [1, 1])

    def test_use_is_disabled_without_host_module(self):
        source = '''
use "helpers"
fn wrapped() { return helper_val() }
'''
        cands = [self.cand("wrapped", "wrapped")]
        r = self.run_exp(source, cands, [], checker=lambda f, v: False)
        rec = r["attempts"][0]
        self.assertEqual(rec["status"], "blocked")
        self.assertIn("not supplied by the host", rec["error"])
        # The host may supply the module source explicitly.
        r = self.run_exp(source, cands, [], checker=lambda f, v: True,
                         modules={"helpers": "fn helper_val() { return 41 }"})
        self.assertEqual(r["outcome"], "verified")
        self.assertEqual(r["value"], 41)

    # ---- ordering, limits, invalid input ----

    def test_priority_orders_candidates_over_declaration(self):
        source = 'fn low() { return 1 }\nfn high() { return 2 }'
        cands = [self.cand("second", "low", priority=2),
                 self.cand("first", "high", priority=1)]
        r = self.run_exp(source, cands, [], checker=lambda f, v: True)
        self.assertEqual(r["outcome"], "verified")
        self.assertEqual(r["attempts"][0]["fn"], "high")

    def test_attempt_limit_stops_the_search(self):
        source = 'fn bad(rows) { return 0 }'
        cands = [self.cand("a", "bad"), self.cand("b", "bad")]
        r = self.run_exp(source, cands, [], checker=lambda f, v: False,
                         manifest_extra={"attempt_limit": 1})
        self.assertEqual(r["cost"]["attempts_used"], 1)
        self.assertEqual(len(r["attempts"]), 1)
        self.assertEqual(r["outcome"], "rejected")

    def test_invalid_input_ends_experiment_with_zero_attempts(self):
        def exploding_checker(f, v):
            raise AssertionError("checker must not run on invalid input")
        r = self.run_exp(self.EXP_SOURCE,
                         [self.cand("sum", "sum_rows")],
                         [{"id": "", "cents": 5}],
                         checker=exploding_checker,
                         input_validator=self.invoice_validator)
        self.assertEqual(r["outcome"], "invalid_input")
        self.assertEqual(r["attempts"], [])
        self.assertEqual(r["cost"]["attempts_used"], 0)
        self.assertIn("non-empty string", r["problem"])

    # ---- host contract ----

    def test_failing_checker_is_an_error_never_a_pass(self):
        from bruh.experiments import ExperimentError
        def crashing_checker(f, v):
            raise RuntimeError("boom")
        with self.assertRaises(ExperimentError) as ctx:
            self.run_exp(self.EXP_SOURCE, [self.cand("sum", "sum_rows")],
                         self.DUP_A, checker=crashing_checker)
        self.assertIn("checker failed for candidate", str(ctx.exception))

    def test_checker_receives_the_original_input(self):
        seen = []
        def recording_checker(f, v):
            seen.append(f)
            return self.invoice_oracle(f, v)
        fixture = [dict(row) for row in self.DUP_A]
        r = self.run_exp(self.EXP_SOURCE,
                         [self.cand("group", "total_by_id")],
                         fixture, checker=recording_checker)
        self.assertEqual(r["outcome"], "verified")
        self.assertIs(seen[0], fixture)  # original object, never a copy

    def test_invalid_manifests_rejected_before_anything_runs(self):
        from bruh.experiments import ExperimentError
        good = self.cand("sum", "sum_rows")
        cases = [
            ({"version": 2, "candidates": [good]}, "version"),
            ({"version": 1, "candidates": []}, "candidates"),
            ({"version": 1,
              "candidates": [self.cand("ghost", "no_such_fn")]}, "no_such_fn"),
            ({"version": 1, "candidates": [good, self.cand("sum", "sum_rows")]},
             "duplicate"),
            ({"version": 1,
              "candidates": [self.cand("sum", "sum_rows", priority="high")]},
             "priority"),
            ({"version": 1, "candidates": [good], "attempt_limit": 0},
             "attempt_limit"),
        ]
        for manifest, hint in cases:
            with self.assertRaises(ExperimentError) as ctx:
                self.run_exp(self.EXP_SOURCE, manifest["candidates"],
                             self.DUP_A, manifest_extra={
                                 k: v for k, v in manifest.items()
                                 if k not in ("candidates",)})
            self.assertIn(hint, str(ctx.exception).lower())

    def test_print_is_captured_locally(self):
        import contextlib
        import io
        source = '''
fn noisy(rows) {
    print("looking at rows")
    return 7
}
'''
        sink = io.StringIO()
        with contextlib.redirect_stdout(sink):
            r = self.run_exp(source, [self.cand("noisy", "noisy")], [],
                             checker=lambda f, v: True)
        self.assertEqual(r["outcome"], "verified")
        self.assertEqual(r["attempts"][0]["evidence"]["output"],
                         ["looking at rows"])
        self.assertEqual(sink.getvalue(), "")  # nothing leaked to the host

    # ---- the invoice matrix (run before any grammar changes) ----

    MATRIX_VALID = [
        ([], 0),
        ([{"id": "B", "cents": 800}, {"id": "A", "cents": 1200},
          {"id": "A", "cents": 1200}], 2000),          # reordered
        ([{"id": "A", "cents": 500}, {"id": "B", "cents": 500}], 1000),
        ([{"id": "A", "cents": 300}, {"id": "A", "cents": 300},
          {"id": "A", "cents": 300}], 300),            # identical copies
        ([{"id": "Z", "cents": 0}], 0),
    ]

    MATRIX_INVALID = [
        ([{"cents": 5}], "id"),
        ([{"id": "A", "cents": 12.5}], "non-negative integer"),
        ([{"id": "A", "cents": True}], "non-negative integer"),
        ([{"id": "", "cents": 5}], "non-empty string"),
        ([{"id": "A", "cents": -1}], "non-negative integer"),
    ]

    def test_invoice_matrix_valid_cases(self):
        cands = [self.cand("sum every row", "sum_rows"),
                 self.cand("group by id", "total_by_id")]
        for fixture, expected in self.MATRIX_VALID:
            r = self.run_exp(self.EXP_SOURCE, cands, fixture,
                             input_validator=self.invoice_validator)
            self.assertEqual(r["outcome"], "verified",
                             f"fixture {fixture!r}: {r['outcome']}")
            self.assertEqual(r["value"], expected, f"fixture {fixture!r}")

    def test_invoice_matrix_invalid_cases(self):
        cands = [self.cand("sum every row", "sum_rows")]
        for fixture, hint in self.MATRIX_INVALID:
            r = self.run_exp(self.EXP_SOURCE, cands, fixture,
                             input_validator=self.invoice_validator)
            self.assertEqual(r["outcome"], "invalid_input",
                             f"fixture {fixture!r}")
            self.assertEqual(r["cost"]["attempts_used"], 0)
            self.assertIn(hint, r["problem"])



class TestExperimentBeliefs(unittest.TestCase):
    """Queue 11: beliefs.establish() is a live path, not dead code. Every
    experiment attempt record carries an epistemic status: the assumption
    stays told, blocked is cannot-know, rejected is observed, and only a
    checker verdict measured on the original input promotes via
    establish()."""

    EXP_SOURCE = '''
fn double(n) {
    return n * 2
}
'''

    RECURSE_SOURCE = '''
fn spiral(n) {
    return spiral(n + 1)
}
'''

    @staticmethod
    def cand(name, fn):
        return {"name": name, "fn": fn,
                "assumption": "doubling preserves parity"}

    def run_exp(self, source, candidates, fixture, checker, **kwargs):
        from bruh.experiments import run_experiment
        manifest = {"version": 1, "candidates": candidates}
        return run_experiment(source, manifest, fixture, checker, **kwargs)

    def test_verified_attempt_is_promoted_with_host_evidence(self):
        from bruh.beliefs import ESTABLISHED
        r = self.run_exp(self.EXP_SOURCE, [self.cand("double", "double")],
                         21, lambda fixt, value: value == 42)
        rec = r["attempts"][0]
        self.assertEqual(rec["status"], "verified")
        self.assertEqual(rec["belief"]["status"], ESTABLISHED)
        self.assertTrue(rec["belief"]["source"].startswith("host-verified:"))
        self.assertIn("checker", rec["belief"]["source"])

    def test_rejected_attempt_is_observed_not_established(self):
        from bruh.beliefs import ESTABLISHED, OBSERVED
        r = self.run_exp(self.EXP_SOURCE, [self.cand("double", "double")],
                         21, lambda fixt, value: value != 42)
        rec = r["attempts"][0]
        self.assertEqual(rec["status"], "rejected")
        self.assertEqual(rec["belief"]["status"], OBSERVED)
        self.assertNotEqual(rec["belief"]["status"], ESTABLISHED)

    def test_blocked_attempt_is_cannot_know(self):
        from bruh.beliefs import CANNOT_KNOW, ESTABLISHED
        r = self.run_exp(self.RECURSE_SOURCE,
                         [self.cand("spiral", "spiral")],
                         21, lambda fixt, value: True)
        rec = r["attempts"][0]
        self.assertEqual(rec["status"], "blocked")
        self.assertEqual(rec["error_code"], "recursion_exhausted")
        self.assertEqual(rec["belief"]["status"], CANNOT_KNOW)
        self.assertNotEqual(rec["belief"]["status"], ESTABLISHED)

    def test_assumption_stays_told_on_every_path(self):
        from bruh.beliefs import ESTABLISHED, TOLD
        runs = [
            self.run_exp(self.EXP_SOURCE, [self.cand("double", "double")],
                         21, lambda fixt, value: value == 42),
            self.run_exp(self.EXP_SOURCE, [self.cand("double", "double")],
                         21, lambda fixt, value: value != 42),
            self.run_exp(self.RECURSE_SOURCE, [self.cand("spiral", "spiral")],
                         21, lambda fixt, value: True),
        ]
        for r in runs:
            belief = r["attempts"][0]["assumption_belief"]
            self.assertEqual(belief["status"], TOLD)
            self.assertNotEqual(belief["status"], ESTABLISHED)

    def test_checkpoint_roundtrips_with_belief_fields(self):
        from bruh.checkpoints import (compare_attempts, make_checkpoint,
                                      validate_checkpoint)
        from bruh.experiments import run_experiment
        manifest = {"version": 1,
                    "candidates": [self.cand("double", "double")]}
        report = run_experiment(self.EXP_SOURCE, manifest, 21,
                                lambda fixt, value: value == 42)
        ckpt = make_checkpoint("run-beliefs", self.EXP_SOURCE, 21,
                               manifest, report)
        self.assertEqual(validate_checkpoint(ckpt), [])
        rec = report["attempts"][0]
        self.assertEqual(compare_attempts(rec, dict(rec)), [])

    def test_legacy_record_missing_additive_fields_is_tolerated_explicitly(
            self):
        from bruh.checkpoints import (compare_attempts,
                                      legacy_tolerated_fields)
        legacy = {"candidate": "double", "status": "rejected", "value": 3200}
        fresh = dict(legacy, belief={"status": "observed"},
                     assumption_belief={"status": "told"})
        # The strict default still reports the additive fields...
        self.assertEqual(compare_attempts(legacy, fresh),
                         ["assumption_belief", "belief"])
        # ...and the opt-in names them as tolerated absences, not drift.
        self.assertEqual(
            compare_attempts(legacy, fresh, tolerate_legacy_additive=True),
            [])
        self.assertEqual(legacy_tolerated_fields(legacy, fresh),
                         ["assumption_belief", "belief"])

    def test_tolerating_legacy_fields_never_hides_value_drift(self):
        from bruh.checkpoints import compare_attempts
        rec = {"candidate": "double", "status": "rejected", "value": 3200,
               "belief": {"status": "observed"}}
        drifted = dict(rec, value=9999)
        self.assertEqual(
            compare_attempts(rec, drifted, tolerate_legacy_additive=True),
            ["value"])
        # A record that carries the field but disagrees on its value is
        # drift, not an absence: tolerance never applies to it.
        other_belief = dict(rec, belief={"status": "established"})
        self.assertEqual(
            compare_attempts(rec, other_belief, tolerate_legacy_additive=True),
            ["belief"])


class TestExampleReconcile(unittest.TestCase):
    """End-to-end regressions for the shipped demo driver (queue item 13).

    Exercise replay against a legacy checkpoint even in clean checkouts.
    The demo's ignored checkpoint and receipt store belong to the user.
    """

    @classmethod
    def setUpClass(cls):
        import importlib.util
        import json
        import os
        import tempfile

        repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(repo, "examples", "reconcile", "driver.py")
        spec = importlib.util.spec_from_file_location("reconcile_driver",
                                                      path)
        cls.driver = d = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(d)
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        d.CHECKPOINT_PATH = os.path.join(tmp.name, "checkpoint.json")
        d.STORE_PATH = os.path.join(tmp.name, "receipts.db")

        source = d.load_source()
        rows = d.load_json(d.ROWS_PATH)
        manifest = d.build_manifest()
        report = d.run_experiment(source, manifest, rows, d.invoice_oracle,
                                  input_validator=d.validate_rows,
                                  conflict_check=d.conflict_question,
                                  stop_after=1)
        checkpoint = d.make_checkpoint(d.RUN_ID, source, rows, manifest, report)
        for attempt in checkpoint["attempts"]:
            # These two fields were added after the original demo shipped.
            attempt.pop("belief", None)
            attempt.pop("assumption_belief", None)
        with open(d.CHECKPOINT_PATH, "w", encoding="utf-8") as handle:
            json.dump(checkpoint, handle)

    def fingerprints(self):
        import hashlib
        import os
        out = []
        for path in (self.driver.CHECKPOINT_PATH, self.driver.STORE_PATH):
            if os.path.exists(path):
                with open(path, "rb") as handle:
                    out.append(hashlib.sha256(handle.read()).hexdigest())
            else:
                out.append(None)
        return tuple(out)

    def run_command(self, name):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            status = getattr(self.driver, name)()
        return status, buf.getvalue()

    def test_replay_runs_clean_and_reports_tolerated_fields(self):
        before = self.fingerprints()
        status, out = self.run_command("command_replay")
        self.assertEqual(status, 0)
        self.assertIn("differences vs checkpoint: none", out)
        self.assertIn("tolerated, not hidden", out)
        self.assertIn("receipt store touched: False", out)
        self.assertEqual(before, self.fingerprints())

    def test_conflict_reports_unresolved_without_writes(self):
        before = self.fingerprints()
        status, out = self.run_command("command_conflict")
        self.assertEqual(status, 0)
        self.assertIn("outcome: unresolved", out)
        self.assertNotIn("STORE CHANGED", out)
        self.assertEqual(before, self.fingerprints())


class TestCheckpoints(unittest.TestCase):
    """Versioned JSON checkpoints: content-addressed claims (queue item 06)."""

    EXP_SOURCE = TestExperimentRunner.EXP_SOURCE
    DUP_A = TestExperimentRunner.DUP_A
    invoice_oracle = staticmethod(TestExperimentRunner.invoice_oracle)
    invoice_validator = staticmethod(TestExperimentRunner.invoice_validator)
    cand = staticmethod(TestExperimentRunner.cand)

    def manifest(self, limit=2):
        return {"version": 1,
                "candidates": [
                    self.cand("sum", "sum_rows"),
                    self.cand("group", "total_by_id")],
                "attempt_limit": limit,
                "effect": {"op": "remember"},
                "goal": "reconcile"}

    def run_stage(self, manifest=None, fixture=None, **kwargs):
        from bruh.experiments import run_experiment
        return run_experiment(
            self.EXP_SOURCE, manifest or self.manifest(),
            self.DUP_A if fixture is None else fixture,
            self.invoice_oracle, **kwargs)

    # ---- revision hashing ----

    def test_revision_is_stable_and_content_addressed(self):
        from bruh.checkpoints import revision
        a = revision({"b": 2, "a": [1, 2]})
        b = revision({"a": [1, 2], "b": 2})
        self.assertEqual(a, b, "key order must not change the revision")
        self.assertNotEqual(a, revision({"a": [1, 3], "b": 2}))
        self.assertRegex(a, r"^[0-9a-f]{64}$")

    # ---- make_checkpoint ----

    def test_make_checkpoint_partial_run_pending_continue(self):
        from bruh.checkpoints import make_checkpoint, validate_checkpoint
        report = self.run_stage(stop_after=1)
        cp = make_checkpoint("run-1", self.EXP_SOURCE, self.DUP_A,
                             self.manifest(), report)
        self.assertEqual(cp["outcome"], "rejected")
        self.assertEqual(cp["pending_action"], "continue")
        self.assertEqual(cp["next_eligible"], ["group"])
        self.assertEqual(cp["budget"], {"attempt_limit": 2,
                                        "attempts_used": 1,
                                        "attempts_remaining": 1,
                                        "budget_used_total":
                                        report["cost"]["budget_used_total"]})
        self.assertEqual(cp["program_revision"],
                         revision_check(self.EXP_SOURCE))
        self.assertEqual(validate_checkpoint(
            cp, self.EXP_SOURCE, self.DUP_A), [])

    def test_make_checkpoint_verified_pending_commit(self):
        from bruh.checkpoints import make_checkpoint
        report = self.run_stage()
        cp = make_checkpoint("run-2", self.EXP_SOURCE, self.DUP_A,
                             self.manifest(), report)
        self.assertEqual(cp["outcome"], "verified")
        self.assertTrue(cp["verified"])
        self.assertEqual(cp["pending_action"], "commit")
        self.assertEqual(cp["next_eligible"], [])
        self.assertEqual(cp["budget"]["attempts_remaining"], 0)
        self.assertEqual(cp["effect_proposal"], {"op": "remember"})

    def test_make_checkpoint_unresolved_asks_human(self):
        from bruh.checkpoints import make_checkpoint
        report = self.run_stage(conflict_check=lambda f: "which A governs?")
        cp = make_checkpoint("run-3", self.EXP_SOURCE, self.DUP_A,
                             self.manifest(), report)
        self.assertEqual(cp["pending_action"], "ask_human")
        self.assertEqual(cp["problem"], "which A governs?")
        self.assertEqual(cp["next_eligible"], ["sum", "group"])
        self.assertEqual(cp["budget"]["attempts_remaining"], 2)

    def test_make_checkpoint_invalid_input_pending_restart(self):
        from bruh.checkpoints import make_checkpoint
        report = self.run_stage(fixture=[{"id": "", "cents": 1}],
                                input_validator=self.invoice_validator)
        cp = make_checkpoint("run-4", self.EXP_SOURCE,
                             [{"id": "", "cents": 1}], self.manifest(), report)
        self.assertEqual(cp["pending_action"], "restart")

    def test_make_checkpoint_rejects_bad_inputs(self):
        from bruh.checkpoints import make_checkpoint
        report = self.run_stage()
        with self.assertRaises(ValueError):
            make_checkpoint("", self.EXP_SOURCE, self.DUP_A,
                            self.manifest(), report)
        with self.assertRaises(ValueError):
            make_checkpoint("r", self.EXP_SOURCE, self.DUP_A,
                            {"version": 1, "candidates": []}, report)
        with self.assertRaises(ValueError):
            make_checkpoint("r", self.EXP_SOURCE, self.DUP_A,
                            self.manifest(limit=0), report)

    def test_checkpoint_stores_revisions_not_content(self):
        from bruh.checkpoints import make_checkpoint, revision
        report = self.run_stage(stop_after=1)
        cp = make_checkpoint("run-5", self.EXP_SOURCE, self.DUP_A,
                             self.manifest(), report)
        self.assertNotIn(self.EXP_SOURCE, json.dumps(cp))
        self.assertNotIn("1200", json.dumps(cp["fixture_revision"]))
        self.assertEqual(cp["program_revision"], revision(self.EXP_SOURCE))
        self.assertEqual(cp["fixture_revision"], revision(self.DUP_A))

    # ---- normalize / compare ----

    def test_normalize_attempt_strips_volatile_and_copies(self):
        from bruh.checkpoints import normalize_attempt
        rec = {"candidate": "sum", "fn": "sum_rows", "status": "rejected",
               "timestamp": "2026-12-28T00:00:00Z", "pid": 4242,
               "host": "some-host", "value": 3200,
               "evidence": {"output": ["printed"], "cost": {"used": 26}}}
        normalized = normalize_attempt(rec)
        for field in ("timestamp", "pid", "host"):
            self.assertNotIn(field, normalized)
        self.assertEqual(normalized["value"], 3200)
        rec["value"] = 0
        rec["evidence"]["cost"]["used"] = 999
        self.assertEqual(normalized["value"], 3200,
                         "normalized copy must be independent")
        self.assertEqual(normalized["evidence"]["cost"]["used"], 26)

    def test_normalize_attempt_rejects_non_objects(self):
        from bruh.checkpoints import normalize_attempt
        with self.assertRaises(ValueError):
            normalize_attempt(["not", "an", "object"])

    def test_compare_attempts_ignores_volatile_and_finds_drift(self):
        from bruh.checkpoints import compare_attempts
        a = {"candidate": "sum", "value": 3200, "status": "rejected",
             "pid": 1, "timestamp": "t1"}
        b = {"candidate": "sum", "value": 3200, "status": "rejected",
             "pid": 2, "timestamp": "t2"}
        self.assertEqual(compare_attempts(a, b), [])
        b["value"] = 2000
        self.assertEqual(compare_attempts(a, b), ["value"])
        b["value"] = 3200
        b["status"] = "verified"
        self.assertEqual(compare_attempts(a, b), ["status"])

    # ---- validate_checkpoint ----

    def test_validate_detects_stale_source_and_fixture(self):
        from bruh.checkpoints import make_checkpoint, validate_checkpoint
        report = self.run_stage(stop_after=1)
        cp = make_checkpoint("run-6", self.EXP_SOURCE, self.DUP_A,
                             self.manifest(), report)
        reasons = validate_checkpoint(cp, self.EXP_SOURCE + "\n",
                                      self.DUP_A)
        self.assertTrue(any("program revision" in r for r in reasons))
        reasons = validate_checkpoint(cp, self.EXP_SOURCE,
                                      self.DUP_A + [{"id": "C", "cents": 1}])
        self.assertTrue(any("fixture revision" in r for r in reasons))

    def test_validate_detects_version_mismatch(self):
        from bruh.checkpoints import make_checkpoint, validate_checkpoint
        report = self.run_stage(stop_after=1)
        cp = make_checkpoint("run-7", self.EXP_SOURCE, self.DUP_A,
                             self.manifest(), report)
        reasons = validate_checkpoint(cp, self.EXP_SOURCE, self.DUP_A,
                                      checker_version=2)
        self.assertTrue(any("checker version" in r for r in reasons))
        reasons = validate_checkpoint(cp, self.EXP_SOURCE, self.DUP_A,
                                      policy_version=2)
        self.assertTrue(any("policy version" in r for r in reasons))

    def test_validate_rejects_bad_schema_and_missing_keys(self):
        from bruh.checkpoints import make_checkpoint, validate_checkpoint
        report = self.run_stage(stop_after=1)
        cp = make_checkpoint("run-8", self.EXP_SOURCE, self.DUP_A,
                             self.manifest(), report)
        self.assertTrue(any("schema" in r for r in
                            validate_checkpoint(dict(cp, schema=2))))
        self.assertTrue(any("object" in r for r in
                            validate_checkpoint("not a checkpoint")))
        broken = dict(cp)
        del broken["pending_action"]
        self.assertTrue(any("pending_action" in r for r in
                            validate_checkpoint(broken)))

    def test_validate_rejects_tampered_budget(self):
        from bruh.checkpoints import make_checkpoint, validate_checkpoint
        report = self.run_stage(stop_after=1)
        cp = make_checkpoint("run-9", self.EXP_SOURCE, self.DUP_A,
                             self.manifest(), report)
        tampered = json.loads(json.dumps(cp))
        tampered["budget"]["attempts_remaining"] = 99
        self.assertTrue(any("internally inconsistent" in r for r in
                            validate_checkpoint(tampered)))
        tampered = json.loads(json.dumps(cp))
        tampered["attempts"] = []
        self.assertTrue(any("attempt count" in r for r in
                            validate_checkpoint(tampered)))

    def test_validate_rejects_unknown_pending_action(self):
        from bruh.checkpoints import make_checkpoint, validate_checkpoint
        report = self.run_stage(stop_after=1)
        cp = make_checkpoint("run-10", self.EXP_SOURCE, self.DUP_A,
                             self.manifest(), report)
        reasons = validate_checkpoint(dict(cp, pending_action="guess"))
        self.assertTrue(any("pending action" in r for r in reasons))


def revision_check(source):
    from bruh.checkpoints import revision
    return revision(source)


class TestResumeExperiment(unittest.TestCase):
    """Resume in a fresh process: claims get revalidated, never trusted."""

    EXP_SOURCE = TestExperimentRunner.EXP_SOURCE
    DUP_A = TestExperimentRunner.DUP_A
    invoice_oracle = staticmethod(TestExperimentRunner.invoice_oracle)
    invoice_validator = staticmethod(TestExperimentRunner.invoice_validator)
    cand = staticmethod(TestExperimentRunner.cand)

    def manifest(self, limit=2):
        return {"version": 1,
                "candidates": [
                    self.cand("sum", "sum_rows"),
                    self.cand("group", "total_by_id")],
                "attempt_limit": limit,
                "effect": {"op": "remember"},
                "goal": "reconcile"}

    def stage_a(self, manifest=None):
        from bruh.experiments import run_experiment
        from bruh.checkpoints import make_checkpoint
        manifest = manifest or self.manifest()
        report = run_experiment(self.EXP_SOURCE, manifest, self.DUP_A,
                                self.invoice_oracle, stop_after=1)
        return make_checkpoint("handoff-1", self.EXP_SOURCE, self.DUP_A,
                               manifest, report)

    def resume(self, cp, **kwargs):
        from bruh.checkpoints import resume_experiment
        kwargs.setdefault("input_validator", self.invoice_validator)
        return resume_experiment(cp, self.EXP_SOURCE, self.DUP_A,
                                 self.invoice_oracle, **kwargs)

    def test_handoff_completes_without_transcript(self):
        cp = self.stage_a()
        res = self.resume(cp)
        self.assertTrue(res["ok"], res["reasons"])
        report = res["report"]
        self.assertEqual(report["outcome"], "verified")
        self.assertTrue(report["verified"])
        self.assertEqual(report["value"], 2000)
        self.assertTrue(report["rechecked"])
        self.assertTrue(report["resumed"])
        # The rejected sum attempt survives as recorded evidence; the group
        # candidate runs once. No rejected work is replayed.
        self.assertEqual([(a["candidate"], a["status"], a["value"])
                          for a in report["attempts"]],
                         [("sum", "rejected", 3200),
                          ("group", "verified", 2000)])
        self.assertEqual(report["cost"]["attempts_used"], 2)
        self.assertEqual(report["effect_proposal"], {"op": "remember"})

    def test_recheck_uses_fresh_run_not_stored_value(self):
        from bruh.experiments import run_experiment
        from bruh.checkpoints import make_checkpoint
        manifest = self.manifest()
        report = run_experiment(self.EXP_SOURCE, manifest, self.DUP_A,
                                self.invoice_oracle)
        cp = make_checkpoint("commit-1", self.EXP_SOURCE, self.DUP_A,
                             manifest, report)
        cp["value"] = 9999  # tampered claim: the recheck must ignore it
        res = self.resume(cp)
        self.assertTrue(res["ok"], res["reasons"])
        self.assertTrue(res["report"]["rechecked"])
        self.assertEqual(res["report"]["value"], 2000,
                         "the fresh checker-approved run decides, not the "
                         "stored claim")

    def test_recheck_failure_blocks_commit(self):
        from bruh.experiments import run_experiment
        from bruh.checkpoints import make_checkpoint, resume_experiment
        manifest = self.manifest()
        report = run_experiment(self.EXP_SOURCE, manifest, self.DUP_A,
                                self.invoice_oracle)
        cp = make_checkpoint("commit-2", self.EXP_SOURCE, self.DUP_A,
                             manifest, report)
        res = resume_experiment(cp, self.EXP_SOURCE, self.DUP_A,
                                lambda fixture, value: False)
        self.assertFalse(res["ok"])
        self.assertIsNone(res["report"])
        self.assertTrue(any("recheck before commit failed" in r
                            for r in res["reasons"]), res["reasons"])
        self.assertIn("restart", res["restart"].lower())

    def test_stale_checkpoint_cannot_resume(self):
        cp = self.stage_a()
        cases = [dict(fixture=[{"id": "C", "cents": 1}]),
                 dict(checker_version=2),
                 dict(policy_version=2),
                 dict(source=self.EXP_SOURCE + "\n")]
        for override in cases:
            from bruh.checkpoints import resume_experiment
            kwargs = {"source": self.EXP_SOURCE, "fixture": self.DUP_A}
            kwargs.update(override)
            res = resume_experiment(cp, kwargs["source"], kwargs["fixture"],
                                    self.invoice_oracle,
                                    checker_version=kwargs.get(
                                        "checker_version"),
                                    policy_version=kwargs.get(
                                        "policy_version"))
            self.assertFalse(res["ok"], f"{override} should be stale")
            self.assertIsNone(res["report"])
            self.assertTrue(res["reasons"])
            self.assertTrue(res["restart"], "a restart path must be offered")

    def test_spent_run_is_terminal_not_silently_resumable(self):
        cp = self.stage_a(self.manifest(limit=1))
        self.assertEqual(cp["budget"]["attempts_remaining"], 0)
        # A spent run with no verified result is a terminal state: the
        # checkpoint hands the decision to a human instead of pretending
        # resume could do anything.
        self.assertEqual(cp["pending_action"], "ask_human")
        self.assertTrue(cp["problem"])
        res = self.resume(cp)
        self.assertFalse(res["ok"])
        self.assertIsNone(res["report"])
        self.assertTrue(any("spent" in r for r in res["reasons"]),
                        res["reasons"])

    def test_ask_human_checkpoint_is_not_resumable(self):
        cp = self.stage_a()
        cp.update({"pending_action": "ask_human",
                   "problem": "which A record governs?",
                   "outcome": "unresolved"})
        res = self.resume(cp)
        self.assertFalse(res["ok"])
        self.assertIsNone(res["report"])
        self.assertTrue(any("which A record governs?" in r
                            for r in res["reasons"]), res["reasons"])

    def test_resume_rejects_non_callable_checker(self):
        from bruh.checkpoints import resume_experiment
        from bruh.experiments import ExperimentError
        cp = self.stage_a()
        with self.assertRaises(ExperimentError):
            resume_experiment(cp, self.EXP_SOURCE, self.DUP_A,
                              "not-callable")

    def test_resume_checks_input_before_continuing(self):
        cp = self.stage_a()
        calls = []

        def rejecting_validator(rows):
            calls.append(rows)
            return "row cents must be a non-negative integer"

        res = self.resume(cp, input_validator=rejecting_validator)
        self.assertEqual(len(calls), 1,
                         "the host validator must run on resume")
        self.assertFalse(res["ok"])
        report = res["report"] or {}
        self.assertFalse(report.get("verified"))
        self.assertIsNone(report.get("effect_proposal"))
        self.assertTrue(any("invalid_input" in r for r in res["reasons"]),
                        res["reasons"])

    def test_resume_checks_input_before_commit(self):
        from bruh.experiments import run_experiment
        from bruh.checkpoints import make_checkpoint, resume_experiment
        manifest = self.manifest()
        report = run_experiment(self.EXP_SOURCE, manifest, self.DUP_A,
                                self.invoice_oracle)
        cp = make_checkpoint("commit-screen", self.EXP_SOURCE, self.DUP_A,
                             manifest, report)
        calls = []

        def rejecting_validator(rows):
            calls.append(rows)
            return "row cents must be a non-negative integer"

        res = resume_experiment(cp, self.EXP_SOURCE, self.DUP_A,
                                self.invoice_oracle,
                                input_validator=rejecting_validator)
        self.assertEqual(len(calls), 1,
                         "the commit recheck path must screen first too")
        self.assertFalse(res["ok"])
        report = res["report"] or {}
        self.assertFalse(report.get("verified"))
        self.assertIsNone(report.get("effect_proposal"))

    def test_resume_conflict_check_blocks_continue(self):
        cp = self.stage_a()

        def asking(rows):
            return "which A record governs?"

        res = self.resume(cp, conflict_check=asking)
        self.assertFalse(res["ok"])
        self.assertTrue(any("governs" in r for r in res["reasons"]),
                        res["reasons"])
        report = res["report"] or {}
        self.assertIsNone(report.get("effect_proposal"))

    def test_allowance_must_agree_with_manifest(self):
        cp = self.stage_a(self.manifest(limit=1))
        # Tampered budget claims a wider allowance than the manifest: the
        # manifest governs and resume must refuse, never over-run.
        cp["budget"].update({"attempt_limit": 2, "attempts_remaining": 1})
        res = self.resume(cp)
        self.assertFalse(res["ok"])
        self.assertTrue(any("manifest" in r for r in res["reasons"]),
                        res["reasons"])

    def test_reverified_report_can_be_checkpointed_again(self):
        from bruh.experiments import run_experiment
        from bruh.checkpoints import (make_checkpoint, validate_checkpoint,
                                      resume_experiment)
        manifest = self.manifest()
        report = run_experiment(self.EXP_SOURCE, manifest, self.DUP_A,
                                self.invoice_oracle)
        cp = make_checkpoint("rt-1", self.EXP_SOURCE, self.DUP_A, manifest,
                             report)
        res = resume_experiment(cp, self.EXP_SOURCE, self.DUP_A,
                                self.invoice_oracle,
                                input_validator=self.invoice_validator)
        self.assertTrue(res["ok"], res["reasons"])
        resumed = res["report"]
        # The commit recheck is verification, not a new strategy attempt.
        self.assertEqual(len(resumed["attempts"]), 2)
        self.assertEqual(len(resumed["verification"]), 1)
        again = make_checkpoint("rt-2", self.EXP_SOURCE, self.DUP_A,
                                manifest, resumed)
        self.assertEqual(
            validate_checkpoint(again, source=self.EXP_SOURCE,
                                fixture=self.DUP_A),
            [], "a reverified report must round-trip through a new "
                "checkpoint cleanly")


class TestConflictAndStopAfter(unittest.TestCase):
    """Ambiguity gates and stage-local early stop in run_experiment."""

    EXP_SOURCE = TestExperimentRunner.EXP_SOURCE
    DUP_A = TestExperimentRunner.DUP_A
    invoice_oracle = staticmethod(TestExperimentRunner.invoice_oracle)
    invoice_validator = staticmethod(TestExperimentRunner.invoice_validator)
    cand = staticmethod(TestExperimentRunner.cand)

    def manifest(self, limit=2):
        return {"version": 1,
                "candidates": [
                    self.cand("sum", "sum_rows"),
                    self.cand("group", "total_by_id")],
                "attempt_limit": limit,
                "goal": "reconcile"}

    def run_exp(self, **kwargs):
        from bruh.experiments import run_experiment
        return run_experiment(
            self.EXP_SOURCE, kwargs.pop("manifest", None) or self.manifest(),
            kwargs.pop("fixture", None) or self.DUP_A, self.invoice_oracle,
            **kwargs)

    def test_conflict_question_stops_with_zero_attempts(self):
        r = self.run_exp(conflict_check=lambda f: "which record governs?")
        self.assertEqual(r["outcome"], "unresolved")
        self.assertEqual(r["problem"], "which record governs?")
        self.assertEqual(r["attempts"], [])
        self.assertEqual(r["cost"]["attempts_used"], 0)
        self.assertIsNone(r["effect_proposal"])

    def test_no_conflict_lets_the_run_proceed(self):
        r = self.run_exp(conflict_check=lambda f: None)
        self.assertEqual(r["outcome"], "verified")

    def test_conflict_check_must_be_callable(self):
        from bruh.experiments import run_experiment, ExperimentError
        with self.assertRaises(ExperimentError):
            run_experiment(self.EXP_SOURCE, self.manifest(), self.DUP_A,
                           self.invoice_oracle, conflict_check="nope")

    def test_input_validator_runs_before_conflict_check(self):
        called = []

        def conflict(fixture):
            called.append(fixture)
            return "which record governs?"

        r = self.run_exp(fixture=[{"id": 5, "cents": 1}],
                         input_validator=self.invoice_validator,
                         conflict_check=conflict)
        self.assertEqual(r["outcome"], "invalid_input")
        self.assertEqual(called, [], "invalid input short-circuits first")

    def test_stop_after_halts_within_host_limit(self):
        r = self.run_exp(manifest=self.manifest(limit=2), stop_after=1)
        self.assertEqual(r["cost"]["attempts_used"], 1)
        self.assertEqual([a["candidate"] for a in r["attempts"]], ["sum"])
        self.assertEqual(r["outcome"], "rejected")

    def test_stop_after_larger_than_limit_is_capped(self):
        r = self.run_exp(manifest=self.manifest(limit=1), stop_after=5)
        self.assertEqual(r["cost"]["attempts_used"], 1)

    def test_stop_after_none_runs_the_full_allowance(self):
        r = self.run_exp(stop_after=None)
        self.assertEqual(r["outcome"], "verified")
        self.assertEqual(r["cost"]["attempts_used"], 2)


class TestReceiptStore(unittest.TestCase):
    """One transaction: write + receipt, keyed by (run_id, effect_id)."""

    def setUp(self):
        from bruh.store import ReceiptStore
        self.store = ReceiptStore()
        self.addCleanup(self.store.close)

    def test_commit_returns_receipt(self):
        receipt = self.store.commit("run-1", "remember", {"verified_total": 2000})
        self.assertEqual(receipt, {"run_id": "run-1", "effect_id": "remember",
                                   "payload": {"verified_total": 2000},
                                   "status": "committed"})
        self.assertEqual(self.store.get_receipt("run-1", "remember"), receipt)

    def test_identical_repeat_returns_original_receipt(self):
        first = self.store.commit("run-1", "remember", {"verified_total": 2000})
        again = self.store.commit("run-1", "remember", {"verified_total": 2000})
        self.assertEqual(first, again)

    def test_key_order_difference_is_the_identical_request(self):
        first = self.store.commit("run-1", "remember", {"a": 1, "b": 2})
        again = self.store.commit("run-1", "remember", {"b": 2, "a": 1})
        self.assertEqual(first, again)

    def test_same_id_different_content_fails_and_keeps_original(self):
        from bruh.store import EffectConflict
        original = self.store.commit("run-1", "remember", {"verified_total": 2000})
        with self.assertRaises(EffectConflict):
            self.store.commit("run-1", "remember", {"verified_total": 9999})
        self.assertEqual(self.store.get_receipt("run-1", "remember"), original)

    def test_distinct_ids_are_independent(self):
        self.store.commit("run-1", "remember", {"v": 1})
        self.store.commit("run-2", "remember", {"v": 1})
        self.store.commit("run-1", "other", {"v": 9999})
        self.assertEqual(self.store.get_receipt("run-2", "remember")["payload"],
                         {"v": 1})
        self.assertEqual(self.store.get_receipt("run-1", "other")["payload"],
                         {"v": 9999})

    def test_unknown_receipt_is_none(self):
        self.assertIsNone(self.store.get_receipt("run-x", "nope"))

    def test_empty_ids_are_rejected(self):
        for bad in ("", None, 5):
            with self.assertRaises(ValueError):
                self.store.commit(bad, "remember", {})
            with self.assertRaises(ValueError):
                self.store.commit("run-1", bad, {})

    def test_file_backed_store_survives_restart(self):
        import os
        import tempfile
        from bruh.store import ReceiptStore
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: os.remove(os.path.join(tmp, "receipts.db")))
        path = os.path.join(tmp, "receipts.db")
        first = ReceiptStore(path)
        receipt = first.commit("run-9", "effect-1", {"x": 1})
        first.close()
        second = ReceiptStore(path)
        self.addCleanup(second.close)
        self.assertEqual(second.get_receipt("run-9", "effect-1"), receipt)
        self.assertEqual(second.commit("run-9", "effect-1", {"x": 1}), receipt)


class TestGoldenProtocol(unittest.TestCase):
    """Golden request/response pairs stay true across refactors."""

    def golden_pairs(self):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "golden", "protocol_pairs.json")
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)

    def test_all_golden_pairs_match(self):
        pairs = self.golden_pairs()
        self.assertTrue(pairs)
        lines = [p["request"] if "request" in p else p["raw"] for p in pairs]
        replies = TestAgentProtocol._drive(requests=lines)
        self.assertEqual(len(replies), len(pairs))
        for pair, reply in zip(pairs, replies):
            with self.subTest(comment=pair["comment"]):
                if "response" in pair:
                    self.assertEqual(reply, pair["response"])
                else:
                    self.assertIn(pair["error_contains"],
                                  reply.get("error", ""),
                                  f"reply {reply!r}")

    def test_features_command_is_additive(self):
        replies = TestAgentProtocol._drive(
            requests=[{"cmd": "features"}, {"cmd": "eval", "source": "1"}])
        self.assertEqual(replies[0]["schema"], 1)
        self.assertIn("features", replies[0]["commands"])
        # Old commands keep their response shapes.
        self.assertEqual(replies[1], {"ok": True, "result": "1",
                                      "output": []})



if __name__ == "__main__":
    unittest.main(verbosity=2)
