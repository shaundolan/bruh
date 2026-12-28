"""Web calculator — zero-dependency bridge from browser to bruh agent protocol.

The browser never computes anything. Every button press becomes a JSON-lines
command to a `python -m bruh.repl agent` subprocess; bruh computes, recovers
from errors, and answers in pure JSON. The page also renders the engine's
own describe() and audit() output — a calculator that can testify.

Run:  set PYTHONPATH=C:\\Workspace\\bruh
      python apps\\web\\server.py       # then open http://127.0.0.1:8777
"""

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

WEB_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(WEB_DIR))          # repo root
ENGINE = os.path.join(ROOT, "apps", "calc.bru")


class AgentSession:
    """One `bruh.repl agent` subprocess, one JSON-lines request/response channel."""

    def __init__(self):
        env = dict(os.environ, PYTHONPATH=ROOT)
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "bruh.repl", "agent"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True, cwd=ROOT, env=env, bufsize=1,
        )
        self.lock = threading.Lock()

    def send(self, request):
        with self.lock:
            self.proc.stdin.write(json.dumps(request) + "\n")
            self.proc.stdin.flush()
            line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError("agent process died")
        return json.loads(line)

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.stdout.close()
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()


SESSIONS = {}
SESSIONS_LOCK = threading.Lock()


def get_session(sid):
    with SESSIONS_LOCK:
        if sid not in SESSIONS:
            SESSIONS[sid] = AgentSession()
        return SESSIONS[sid]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # quiet
        pass

    def _respond(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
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
        length = int(self.headers.get("Content-Length", 0))
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
            sid = str(payload.get("sid", "default"))
            request = payload.get("req", {})
            if request.get("cmd") == "new":
                with SESSIONS_LOCK:
                    old = SESSIONS.pop(sid, None)
                if old:
                    old.close()
            resp = get_session(sid).send(request)
        except Exception as exc:  # never crash the bridge
            resp = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        self._respond(200, json.dumps(resp).encode("utf-8"), "application/json")


def make_server(port=8777):
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    # take the first numeric argument as the port; ignore stray args
    # (people paste trailing comments/URLs that some shells don't strip)
    port = 8777
    for arg in sys.argv[1:]:
        try:
            port = int(arg)
            break
        except ValueError:
            continue
    server = make_server(port)
    print(f"bruh web calculator on http://127.0.0.1:{port}  (engine: apps/calc.bru)")
    print("every keystroke is computed by a bruh agent process — Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        with SESSIONS_LOCK:
            for session in SESSIONS.values():
                session.close()