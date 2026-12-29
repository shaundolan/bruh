"""Test suite for the web view: session hardening + steering worker.

Run with:  python tests/test_web.py
       or: python -m pytest tests/test_web.py -v

Two layers are tested:

  1. server.py — the bridge. Controlled child scripts (echo / hang / die)
     stand in for real workers so lifecycle behaviour (timeouts, reaping,
     resets, idle eviction, concurrency, shutdown) is deterministic. HTTP
     validation is exercised against a real loopback server on port 0.

  2. steering_worker.py — the flagship reconcile experiment over its
     JSON-lines protocol, in a relocated state directory (tempdir), proving
     the human can see WHY 3200 was rejected and decide on 2000.
"""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WEB_DIR = os.path.join(ROOT, "apps", "web")
SERVER_PY = os.path.join(WEB_DIR, "server.py")
WORKER_PY = os.path.join(WEB_DIR, "steering_worker.py")

_spec = importlib.util.spec_from_file_location("bruh_web_server", SERVER_PY)
srv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(srv)

PY = sys.executable

# --- controlled child scripts ----------------------------------------------

ECHO_CHILD = r"""
import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        req = json.loads(line)
    except ValueError:
        continue
    sys.stdout.write(json.dumps({"ok": True, "echo": req}) + "\n")
    sys.stdout.flush()
"""

HANG_CHILD = r"""
import sys
sys.stdin.readline()          # accept the request ...
import time
time.sleep(3600)              # ... then never answer
"""

DIE_CHILD = r"""
import sys
sys.stdin.readline()
sys.exit(3)
"""

CHILD_DIR = None


def _write_children():
    global CHILD_DIR
    CHILD_DIR = tempfile.mkdtemp(prefix="bruh_web_children_")
    for name, body in (("echo_child.py", ECHO_CHILD),
                       ("hang_child.py", HANG_CHILD),
                       ("die_child.py", DIE_CHILD)):
        with open(os.path.join(CHILD_DIR, name), "w", encoding="utf-8") as fh:
            fh.write(body)


def _child_argv(name):
    return [PY, os.path.join(CHILD_DIR, name)]


class TestAgentSession(unittest.TestCase):
    """One worker process, one channel: timeouts, reaping, death, reset."""

    def setUp(self):
        _write_children()

    def test_send_timeout_closes_and_reaps(self):
        session = srv.AgentSession(argv=_child_argv("hang_child.py"))
        started = time.monotonic()
        with self.assertRaises(srv.SessionTimeout):
            session.send({"cmd": "ping"}, timeout=0.5)
        self.assertGreaterEqual(time.monotonic() - started, 0.4)
        # the child must be reaped, not a zombie or a hidden worker
        self.assertIsNotNone(session.proc.poll())
        self.assertTrue(session.closed)

    def test_dead_child_raises_session_dead(self):
        session = srv.AgentSession(argv=_child_argv("die_child.py"))
        with self.assertRaises(srv.SessionDead):
            session.send({"cmd": "ping"}, timeout=5)
        self.assertIsNotNone(session.proc.poll())

    def test_close_is_idempotent(self):
        session = srv.AgentSession(argv=_child_argv("echo_child.py"))
        session.close()
        session.close()          # must not raise
        self.assertIsNotNone(session.proc.poll())

    def test_echo_round_trip(self):
        session = srv.AgentSession(argv=_child_argv("echo_child.py"))
        try:
            resp = session.send({"cmd": "ping", "n": 1}, timeout=5)
            self.assertTrue(resp["ok"])
            self.assertEqual(resp["echo"]["cmd"], "ping")
        finally:
            session.close()

    def test_fast_sequential_input_stays_ordered(self):
        # rapid calculator-style input: many requests, one session, one
        # answer each, in order - no interleaving, no dropped replies
        session = srv.AgentSession(argv=_child_argv("echo_child.py"))
        try:
            for n in range(25):
                resp = session.send({"cmd": "press", "n": n}, timeout=5)
                self.assertTrue(resp["ok"])
                self.assertEqual(resp["echo"]["n"], n)
        finally:
            session.close()


class TestSessionManager(unittest.TestCase):
    """The registry: no global lock while waiting, bounded, evictable."""

    def setUp(self):
        _write_children()

    def _manager(self, **kw):
        def factory(sid):
            script = {"hang": "hang_child.py"}.get(sid, "echo_child.py")
            return srv.AgentSession(argv=_child_argv(script))
        return srv.SessionManager(factory=factory, **kw)

    def test_concurrent_sessions_progress_independently(self):
        """A hung session must not block another session's send: the
        registry lock is never held while waiting on a child."""
        manager = self._manager(send_timeout=30)
        outcome = {}

        def blocked_send():
            try:
                manager.get("hang").send({"cmd": "slow"}, timeout=30)
                outcome["result"] = "answered"
            except srv.SessionDead:
                outcome["result"] = "reset"
            except Exception as exc:              # noqa: BLE001
                outcome["result"] = "error:%s" % exc

        thread = threading.Thread(target=blocked_send, daemon=True)
        thread.start()
        time.sleep(0.5)                            # let the hang send block
        resp = manager.get("echo").send({"cmd": "fast"}, timeout=5)
        self.assertTrue(resp["ok"])                # answered while hung
        self.assertTrue(thread.is_alive())         # hang send still blocked
        manager.reset("hang")                      # unblocks it via kill
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(outcome.get("result"), "reset")
        manager.shutdown_all()

    def test_reset_during_outstanding_request_kills_promptly(self):
        manager = self._manager(send_timeout=30)
        session = manager.get("hang")
        outcome = {}

        def blocked():
            try:
                session.send({"cmd": "slow"}, timeout=30)
                outcome["result"] = "answered"
            except srv.SessionDead:
                outcome["result"] = "dead"

        thread = threading.Thread(target=blocked, daemon=True)
        thread.start()
        time.sleep(0.5)
        started = time.monotonic()
        manager.reset("hang")
        thread.join(timeout=10)
        self.assertEqual(outcome.get("result"), "dead")
        self.assertLess(time.monotonic() - started, 8)   # prompt, not timeout
        self.assertIsNotNone(session.proc.poll())        # reaped
        manager.shutdown_all()

    def test_idle_eviction_with_fake_clock(self):
        clock = [1000.0]
        manager = self._manager(idle_timeout=10, now=lambda: clock[0])
        old = manager.get("a")
        old_proc = old.proc
        clock[0] = 2000.0                          # 1000s later
        manager.get("b")                           # any get() sweeps first
        self.assertTrue(old.closed)
        self.assertIsNotNone(old_proc.poll())      # evicted child reaped
        self.assertEqual(manager.count(), 1)

    def test_lru_bound_evicts_oldest(self):
        manager = self._manager(max_sessions=2)
        a = manager.get("a")
        manager.get("b")
        manager.get("c")                           # pool full -> evict LRU
        self.assertTrue(a.closed)
        self.assertIsNotNone(a.proc.poll())
        self.assertEqual(manager.count(), 2)
        manager.shutdown_all()

    def test_repeated_shutdown_is_idempotent(self):
        manager = self._manager()
        sessions = [manager.get("a"), manager.get("b")]
        manager.shutdown_all()
        manager.shutdown_all()                     # second call must be safe
        manager.shutdown_all()
        self.assertEqual(manager.count(), 0)
        for session in sessions:
            self.assertTrue(session.closed)
            self.assertIsNotNone(session.proc.poll())

    def test_get_after_reset_mints_fresh_session(self):
        manager = self._manager()
        first = manager.get("a")
        manager.reset("a")
        second = manager.get("a")
        self.assertIsNot(first, second)
        self.assertFalse(second.closed)
        resp = second.send({"cmd": "ping"}, timeout=5)
        self.assertTrue(resp["ok"])
        manager.shutdown_all()


class TestHTTP(unittest.TestCase):
    """Validation and structured statuses over a real loopback server."""

    @classmethod
    def setUpClass(cls):
        _write_children()

        def factory(sid):
            script = {"hang": "hang_child.py"}.get(sid, "echo_child.py")
            return srv.AgentSession(argv=_child_argv(script))

        cls.manager = srv.SessionManager(factory=factory, send_timeout=0.5)
        cls.server = srv.make_server(port=0, manager=cls.manager)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever,
                                      daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join(timeout=10)
        cls.manager.shutdown_all()
        cls.server.server_close()

    def _post(self, body, raw=False, headers=None):
        data = body if raw else json.dumps(body).encode("utf-8")
        hdrs = {"Content-Type": "application/json"}
        if headers:
            hdrs.update(headers)
        request = urllib.request.Request(
            "http://127.0.0.1:%d/api" % self.port, data=data,
            headers=hdrs, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def _get(self, path):
        request = urllib.request.Request(
            "http://127.0.0.1:%d%s" % (self.port, path))
        try:
            with urllib.request.urlopen(request, timeout=10) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()

    def test_valid_request_round_trip(self):
        status, resp = self._post({"sid": "http-echo", "req": {"cmd": "ping"}})
        self.assertEqual(status, 200)
        self.assertTrue(resp["ok"])
        self.assertEqual(resp["echo"]["cmd"], "ping")

    def test_bad_json_body_is_400(self):
        status, resp = self._post(b"{not json", raw=True)
        self.assertEqual(status, 400)
        self.assertIn("JSON", resp["error"])

    def test_oversized_body_is_400(self):
        body = b"x" * (srv.MAX_REQUEST_BYTES + 1)
        status, resp = self._post(body, raw=True)
        self.assertEqual(status, 400)
        self.assertIn(str(srv.MAX_REQUEST_BYTES), resp["error"])

    def test_bad_sid_is_400(self):
        for bad in ("", "../etc", "has space", 123, None, "x" * 65):
            status, resp = self._post({"sid": bad, "req": {"cmd": "ping"}})
            self.assertEqual(status, 400, "sid %r should be rejected" % (bad,))

    def test_req_not_object_is_400(self):
        status, resp = self._post({"sid": "ok-sid", "req": [1, 2]})
        self.assertEqual(status, 400)
        self.assertIn("req", resp["error"])

    def test_cross_origin_post_is_403(self):
        # A browser page from another origin cannot eval against the API.
        status, resp = self._post(
            {"sid": "cross-origin", "req": {"cmd": "ping"}},
            headers={"Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        self.assertIn("cross-origin", resp["error"])
        self.assertNotIn("cross-origin", self.manager._sessions)

    def test_same_origin_post_is_allowed(self):
        status, resp = self._post(
            {"sid": "same-origin", "req": {"cmd": "ping"}},
            headers={"Origin": "http://127.0.0.1:%d" % self.port})
        self.assertEqual(status, 200)
        self.assertTrue(resp["ok"])

    def test_rebinding_host_is_403(self):
        # DNS rebinding: the connection arrives at loopback but the Host
        # header names an attacker-chosen hostname - reject before any
        # session work, even without an Origin header.
        status, resp = self._post(
            {"sid": "rebind", "req": {"cmd": "ping"}},
            headers={"Host": "evil.example"})
        self.assertEqual(status, 403)
        self.assertNotIn("rebind", self.manager._sessions)

    def test_timeout_returns_interrupted_with_resume_offer(self):
        status, resp = self._post({"sid": "hang", "req": {"cmd": "slow"}})
        self.assertEqual(status, 200)
        self.assertFalse(resp["ok"])
        self.assertEqual(resp["status"], "interrupted")
        self.assertTrue(resp["offer_resume"])
        self.assertIn("reaped", resp["message"])
        # no auto-resend: the next identical request gets a FRESH session
        status2, resp2 = self._post({"sid": "hang2", "req": {"cmd": "x"}})
        self.assertEqual(status2, 200)

    def test_dead_child_returns_dead_status(self):
        # 'die' sid routes to the die child via a one-off manager session
        session = srv.AgentSession(argv=_child_argv("die_child.py"))
        self.manager._sessions["diesid"] = session
        self.manager._last_used["diesid"] = self.manager.now()
        status, resp = self._post({"sid": "diesid", "req": {"cmd": "ping"}})
        self.assertEqual(status, 200)
        self.assertEqual(resp["status"], "dead")
        self.assertTrue(resp["offer_resume"])

    def test_static_routes(self):
        status, body = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn(b"<html", body.lower())
        status, body = self._get("/engine")
        self.assertEqual(status, 200)
        self.assertIn(b"calc", body.lower())
        status, _ = self._get("/nope")
        self.assertEqual(status, 404)


class TestSteeringWorker(unittest.TestCase):
    """End-to-end over the JSON-lines protocol: the human can see why 3200
    was rejected and decide on 2000 — in a relocated state directory."""

    @classmethod
    def setUpClass(cls):
        cls.state_dir = tempfile.mkdtemp(prefix="bruh_web_state_")
        env = dict(os.environ, PYTHONPATH=ROOT)
        cls.proc = subprocess.Popen(
            [PY, WORKER_PY, cls.state_dir],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8",
            cwd=ROOT, env=env)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.proc.stdin.close()
            cls.proc.wait(timeout=10)
        except Exception:
            cls.proc.kill()
            cls.proc.wait(timeout=5)

    def send(self, req):
        self.proc.stdin.write(json.dumps(req) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            err = self.proc.stderr.read()
            self.fail("worker died: %s" % err)
        return json.loads(line)

    def test_full_steering_sequence(self):
        # fresh status: goal, candidates, assumptions, no checkpoint
        r = self.send({"cmd": "status"})
        self.assertTrue(r["ok"])
        self.assertEqual(r["goal"], "total unique invoices in integer cents")
        names = [c["name"] for c in r["candidates"]]
        self.assertEqual(names, ["sum every row", "group by id"])
        self.assertIn("unique", r["candidates"][0]["assumption"])
        self.assertIsNone(r["checkpoint"])
        self.assertIsNone(r["receipt"])

        # trial on the rows fixture: 3200 REJECTED with derived evidence
        r = self.send({"cmd": "trial", "fixture": "rows"})
        self.assertTrue(r["ok"])
        self.assertEqual(r["outcome"], "rejected")
        self.assertEqual(len(r["attempts"]), 1)
        first = r["attempts"][0]
        self.assertEqual(first["candidate"], "sum every row")
        self.assertEqual(first["value"], 3200)
        self.assertFalse(first["verdict"])
        # the human must be able to identify WHY: 2000 vs 3200, dup id A
        self.assertIn("3200", r["explanation"])
        self.assertIn("2000", r["explanation"])
        self.assertIn("'A'", r["explanation"])
        self.assertEqual(r["pending_action"], "continue")
        self.assertEqual(r["budget"]["attempts_used"], 1)

        # unknown fixture is refused, not guessed
        r = self.send({"cmd": "trial", "fixture": "nonsense"})
        self.assertFalse(r["ok"])
        self.assertIn("nonsense", r["error"])

        # resume: re-screen, spend attempt 2, the 2000 verifies, write proposed
        r = self.send({"cmd": "resume"})
        self.assertTrue(r["ok"])
        self.assertEqual(r["outcome"], "verified")
        self.assertEqual(r["value"], 2000)
        self.assertTrue(r["verified"])
        self.assertEqual(r["effect_proposal"], {"op": "remember"})

        # commit: the write happens exactly once, idempotently
        r = self.send({"cmd": "commit"})
        self.assertTrue(r["ok"])
        self.assertEqual(r["receipt"]["payload"], {"verified_total": 2000})
        self.assertEqual(r["receipt"]["status"], "committed")
        r2 = self.send({"cmd": "commit"})
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["receipt"], r["receipt"])

        # replay: the recorded attempt reproduces; nothing else was written
        r = self.send({"cmd": "replay"})
        self.assertTrue(r["ok"])
        self.assertEqual(r["differences"], "none")
        self.assertTrue(r["store_unchanged"])
        self.assertEqual(r["attempts"][0]["value"], 3200)

        # status now shows the checkpoint and the receipt
        r = self.send({"cmd": "status"})
        self.assertIsNotNone(r["checkpoint"])
        self.assertEqual(r["checkpoint"]["attempts_used"], 2)
        self.assertEqual(r["receipt"]["payload"], {"verified_total": 2000})

        # reset: everything wiped, back to fresh
        r = self.send({"cmd": "reset"})
        self.assertTrue(r["ok"])
        r = self.send({"cmd": "status"})
        self.assertIsNone(r["checkpoint"])
        self.assertIsNone(r["receipt"])

        # conflict fixture: the host asks the human instead of guessing
        r = self.send({"cmd": "trial", "fixture": "conflict"})
        self.assertTrue(r["ok"])
        self.assertEqual(r["outcome"], "unresolved")
        self.assertEqual(r["attempts"], [])          # zero attempts spent
        self.assertIn("which record governs", r["problem"])
        self.assertEqual(r["pending_action"], "ask_human")

        # commit on a fresh session refuses: no verified result in memory
        r = self.send({"cmd": "commit"})
        self.assertFalse(r["ok"])
        self.assertIn("resume", r["error"])

        # unknown command: structured error, worker stays alive
        r = self.send({"cmd": "nope"})
        self.assertFalse(r["ok"])
        self.assertIn("unknown command", r["error"])
        r = self.send({"cmd": "status"})
        self.assertTrue(r["ok"])

    def test_state_files_live_in_state_dir(self):
        # web state must never leak into the repo working tree; after the
        # sequence above, reset wiped receipts.db and the conflict trial
        # re-created checkpoint + session memory
        names = os.listdir(self.state_dir)
        self.assertIn("checkpoint.json", names)
        self.assertIn("session.json", names)
        self.assertNotIn("receipts.db", names)       # wiped by reset
        repo_state = os.path.join(WEB_DIR, "state")
        self.assertFalse(os.path.exists(repo_state)
                         and os.listdir(repo_state))


if __name__ == "__main__":
    unittest.main(verbosity=2)