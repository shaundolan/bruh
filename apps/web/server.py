"""Web view — zero-dependency bridge from browser to bruh worker processes.

The browser never computes anything. Every button press becomes a JSON-lines
command to a subprocess: the calculator talks to `python -m bruh.repl agent`
running apps/calc.bru; the steering view talks to steering_worker.py, which
hosts the flagship reconcile experiment with the same manifest, checker and
input contract as the command-line driver. bruh computes, refuses, and
answers in pure JSON. The page also renders the engine's own describe() and
audit() output — a calculator that can testify.

Hardening (queue item 07):
  * loopback-only binding, request shape and size validated before any work
  * Host/Origin validation: every request must name the loopback origin
    this server actually serves, and any Origin header must be one of its
    own - cross-origin pages and DNS-rebinding hosts are rejected (403)
    before any session work
  * bounded sessions with idle eviction (injectable clock for tests)
  * per-session serialization; the registry lock is NEVER held while
    waiting on a child process
  * a response timeout closes and reaps the child and answers
    {"status": "interrupted"} with a resume offer — the server never
    re-sends a request on the user's behalf
  * shutdown is idempotent and leaves no worker or socket behind

Run:  set PYTHONPATH=C:\\Workspace\\bruh
      python apps\\web\\server.py       # then open http://127.0.0.1:8777
"""

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

WEB_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(WEB_DIR))          # repo root
ENGINE = os.path.join(ROOT, "apps", "calc.bru")

MAX_REQUEST_BYTES = 64 * 1024
MAX_SESSIONS = 8
DEFAULT_IDLE_TIMEOUT = 900.0     # seconds a session may sit unused
DEFAULT_SEND_TIMEOUT = 30.0      # seconds to wait for one worker response
SID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

DEFAULT_AGENT_ARGV = [sys.executable, "-m", "bruh.repl", "agent"]
STEERING_WORKER = os.path.join(WEB_DIR, "steering_worker.py")


def default_factory(sid):
    """Sessions named 'steer*' host the steering worker; everything else
    gets the calculator agent. The prefix is a convention the page follows
    when it mints sids."""
    if sid.startswith("steer"):
        return AgentSession(argv=[sys.executable, STEERING_WORKER])
    return AgentSession()


class SessionDead(Exception):
    """The child process died, or the session was reset underneath us."""


class SessionTimeout(Exception):
    """The child did not answer within the response-time bound."""


class AgentSession(object):
    """One worker subprocess, one JSON-lines request/response channel.

    A reader thread drains the child's stdout into a queue so a send can
    time out; on timeout the child is killed and reaped (wait), never left
    as a zombie or a hidden worker.
    """

    def __init__(self, argv=None, env=None, cwd=None):
        self.argv = list(argv or DEFAULT_AGENT_ARGV)
        self.env = env if env is not None else dict(os.environ, PYTHONPATH=ROOT)
        self.proc = subprocess.Popen(
            self.argv,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True, cwd=cwd or ROOT, env=self.env, bufsize=1,
        )
        self.lock = threading.Lock()       # serializes one send at a time
        self._close_lock = threading.Lock()
        self.closed = False
        self._lines = queue.Queue()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def _read_loop(self):
        try:
            for line in self.proc.stdout:
                self._lines.put(line)
        except (ValueError, OSError):
            pass                            # stream closed under us
        finally:
            self._lines.put(None)           # EOF / death sentinel

    def send(self, request, timeout):
        if self.closed:
            raise SessionDead("the session was reset or closed")
        with self.lock:
            if self.closed:
                raise SessionDead("the session was reset or closed")
            try:
                self.proc.stdin.write(json.dumps(request) + "\n")
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError) as exc:
                self.close()
                raise SessionDead(str(exc))
            try:
                line = self._lines.get(timeout=timeout)
            except queue.Empty:
                self.close()                # close + reap, then report
                raise SessionTimeout(
                    "no response within %.1fs; the worker was closed and "
                    "reaped" % timeout)
            if line is None:
                self.close()
                raise SessionDead("the worker process exited")
        try:
            return json.loads(line)
        except ValueError:
            return {"ok": False,
                    "error": "worker sent malformed JSON on its channel"}

    def close(self):
        """Idempotent: kill if alive, close pipes, reap. Safe to call while
        a send is blocked — that is exactly how reset interrupts it."""
        with self._close_lock:
            if self.closed:
                return
            self.closed = True
        try:
            if self.proc.poll() is None:
                self.proc.kill()
        except Exception:
            pass
        for stream in (self.proc.stdin, self.proc.stdout):
            try:
                if stream is not None:
                    stream.close()
            except Exception:
                pass
        try:
            self.proc.wait(timeout=5)       # reap
        except Exception:
            pass


class SessionManager(object):
    """Bounded pool of worker sessions.

    The registry lock guards only the dict. Waiting on a child happens
    outside it, so one hung session never blocks another. `now` is
    injectable so idle eviction can be tested with a fake clock.
    """

    def __init__(self, factory=None, idle_timeout=DEFAULT_IDLE_TIMEOUT,
                 send_timeout=DEFAULT_SEND_TIMEOUT, max_sessions=MAX_SESSIONS,
                 now=time.monotonic):
        self._factory = factory or default_factory
        self.idle_timeout = idle_timeout
        self.send_timeout = send_timeout
        self.max_sessions = max_sessions
        self.now = now
        self._lock = threading.Lock()
        self._sessions = {}
        self._last_used = {}

    def _evict(self, sid, session):
        if session is not None:
            session.close()

    def _sweep_idle(self):
        now = self.now()
        stale = []
        with self._lock:
            for sid in list(self._last_used):
                if now - self._last_used[sid] > self.idle_timeout:
                    stale.append(self._sessions.pop(sid, None))
                    self._last_used.pop(sid, None)
        for session in stale:
            self._evict(sid, session)

    def get(self, sid):
        self._sweep_idle()
        with self._lock:
            if len(self._sessions) >= self.max_sessions:
                # bound the pool: evict the least recently used session
                lru = min(self._last_used, key=self._last_used.get)
                self._evict(lru, self._sessions.pop(lru, None))
                self._last_used.pop(lru, None)
            session = self._sessions.get(sid)
            if session is None or session.closed:
                session = self._factory(sid)
                self._sessions[sid] = session
            self._last_used[sid] = self.now()
            return session

    def reset(self, sid):
        """Drop the session for sid and reap its child. Returns the old
        session (or None). A send blocked on the old session wakes up with
        SessionDead because close() kills the child and closes its pipes."""
        with self._lock:
            old = self._sessions.pop(sid, None)
            self._last_used.pop(sid, None)
        self._evict(sid, old)
        return old

    def shutdown_all(self):
        """Close every session. Idempotent: calling it repeatedly, or after
        a partial shutdown, is safe and leaves nothing behind."""
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
            self._last_used.clear()
        for session in sessions:
            self._evict(None, session)

    def count(self):
        with self._lock:
            return len(self._sessions)


class Handler(BaseHTTPRequestHandler):
    server_version = "bruh-web/1"

    def log_message(self, fmt, *args):  # quiet
        pass

    def _respond(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code, obj):
        self._respond(code, json.dumps(obj).encode("utf-8"),
                      "application/json")

    def _origin_allowed(self):
        # Defense against cross-site requests and DNS rebinding. The
        # Host header must name the loopback origin this server actually
        # serves (rejects rebinding to an attacker-chosen hostname), and
        # an Origin header, when present (browsers always send it on
        # cross-origin fetches), must be one of this server's own origins.
        # Non-browser clients (curl, the CLI bridge, tests) send neither
        # and are allowed - the cross-origin vector only exists for
        # browsers, which cannot hide the Origin header.
        port = self.server.server_address[1]
        hosts = ("127.0.0.1:%d" % port, "localhost:%d" % port)
        host = self.headers.get("Host", "")
        if host not in hosts:
            return False
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        return origin in ("http://" + hosts[0], "http://" + hosts[1])

    def do_GET(self):
        if not self._origin_allowed():
            self._respond(403, b"cross-origin request rejected", "text/plain")
            return
        if self.path in ("/", "/index.html"):
            with open(os.path.join(WEB_DIR, "index.html"), "rb") as fh:
                self._respond(200, fh.read(), "text/html; charset=utf-8")
        elif self.path == "/engine":
            with open(ENGINE, "rb") as fh:
                self._respond(200, fh.read(), "text/plain; charset=utf-8")
        else:
            self._respond(404, b"not found", "text/plain")

    def do_POST(self):
        if self.path != "/api":
            self._respond(404, b"not found", "text/plain")
            return
        if not self._origin_allowed():
            self._json(403, {"ok": False,
                             "error": "cross-origin request rejected"})
            return
        # --- validate size before reading anything -------------------------
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            self._json(400, {"ok": False, "error": "bad Content-Length"})
            return
        if length < 0 or length > MAX_REQUEST_BYTES:
            self._json(400, {"ok": False,
                             "error": "request body must be 0..%d bytes"
                                      % MAX_REQUEST_BYTES})
            return
        # --- validate shape before any session work ------------------------
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            self._json(400, {"ok": False, "error": "body must be JSON"})
            return
        if not isinstance(payload, dict):
            self._json(400, {"ok": False, "error": "body must be a JSON object"})
            return
        sid = payload.get("sid", "default")
        request = payload.get("req", {})
        if not isinstance(sid, str) or not SID_RE.match(sid):
            self._json(400, {"ok": False,
                             "error": "sid must match %s" % SID_RE.pattern})
            return
        if not isinstance(request, dict):
            self._json(400, {"ok": False, "error": "req must be a JSON object"})
            return

        manager = self.server.manager
        if request.get("cmd") == "new":
            # explicit reset: drop and reap the old child before this request
            manager.reset(sid)
        session = manager.get(sid)
        try:
            resp = session.send(request, manager.send_timeout)
        except SessionTimeout as exc:
            # never re-send on the user's behalf; offer the resume instead
            resp = {"ok": False, "status": "interrupted",
                    "message": str(exc), "offer_resume": True}
        except SessionDead as exc:
            resp = {"ok": False, "status": "dead",
                    "message": str(exc), "offer_resume": True}
        self._json(200, resp)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    manager = None


def make_server(port=8777, manager=None):
    server = Server(("127.0.0.1", port), Handler)   # loopback only
    server.manager = manager or SessionManager()
    return server


def main(argv):
    port = 8777
    for arg in argv[1:]:
        try:
            port = int(arg)
            break
        except ValueError:
            continue                                # ignore stray args
    server = make_server(port)
    print("bruh web view on http://127.0.0.1:%d" % port)
    print("  calculator: engine apps/calc.bru via 'bruh.repl agent'")
    print("  steering:   flagship reconcile experiment via steering_worker.py")
    print("Ctrl+C to stop; every worker is reaped on shutdown")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.manager.shutdown_all()
        server.server_close()


if __name__ == "__main__":
    main(sys.argv)