#!/usr/bin/env python3
"""
recall web server — local HTTP frontend for searching and resuming sessions.

Routes:
    GET  /                      → index.html
    GET  /app.js, /style.css    → static assets
    GET  /api/recent?limit=20   → JSON of most recent sessions
    GET  /api/search?q=xxx      → JSON search results (multi-keyword via space)
    GET  /api/projects          → JSON list of projects with counts
    POST /api/resume            → body {session_id, cwd} → spawn new Terminal
    GET  /api/health            → ping

Spawn-on-resume strategy:
    macOS: AppleScript via osascript opens a new Terminal.app window
           that runs `cd <cwd> && claude --resume <sid>` and brings it forward.
    Linux/Windows: not yet implemented, use the CLI entry point instead.

Usage:
    python3 server.py                  # default port 7878
    python3 server.py --port 9999
    python3 server.py --open           # auto-open browser
"""

import argparse
import json
import platform
import shlex
import subprocess
import sys
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# Make `recall` library importable
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bin"))
import recall  # noqa: E402

WEB_DIR = Path(__file__).resolve().parent
DEFAULT_PORT = 7878
DEFAULT_LIMIT = 30


def open_in_terminal(sid: str, cwd: str | None) -> tuple[bool, str]:
    """Spawn a new Terminal window running claude --resume <sid> at <cwd>."""
    system = platform.system()
    parts = []
    if cwd and Path(cwd).exists():
        parts.append(f"cd {shlex.quote(cwd)}")
    parts.append(f"claude --resume {shlex.quote(sid)}")
    bash_cmd = " && ".join(parts)

    if system == "Darwin":
        # AppleScript string escape
        apple = bash_cmd.replace("\\", "\\\\").replace('"', '\\"')
        script = (
            f'tell application "Terminal" to do script "{apple}"\n'
            f'tell application "Terminal" to activate'
        )
        try:
            subprocess.run(["osascript", "-e", script], check=True,
                           capture_output=True, text=True, timeout=10)
            return True, f"opened: {bash_cmd}"
        except subprocess.CalledProcessError as e:
            return False, f"osascript failed: {e.stderr or e}"
        except FileNotFoundError:
            return False, "osascript not found (macOS only)"
    return False, f"spawn-on-resume not implemented for {system} — use the `recall` CLI"


def db_conn():
    import sqlite3
    db_path = recall.load_db_path()
    if not db_path.exists():
        raise FileNotFoundError(f"database not found: {db_path}")
    return sqlite3.connect(str(db_path))


def enrich(item):
    """Add a friendly project label to an item dict."""
    item["project_label"] = recall.project_label(item.get("project", ""), item.get("cwd"))
    return item


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        # quiet
        pass

    def _send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path, content_type: str):
        if not path.exists():
            self.send_error(404)
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        path = url.path
        qs = urllib.parse.parse_qs(url.query)

        if path == "/" or path == "/index.html":
            self._send_file(WEB_DIR / "index.html", "text/html; charset=utf-8")
            return
        if path == "/app.js":
            self._send_file(WEB_DIR / "app.js", "application/javascript; charset=utf-8")
            return
        if path == "/style.css":
            self._send_file(WEB_DIR / "style.css", "text/css; charset=utf-8")
            return

        if path == "/api/health":
            self._send_json(200, {"ok": True, "system": platform.system()})
            return

        try:
            conn = db_conn()
        except FileNotFoundError as e:
            self._send_json(500, {"error": str(e)})
            return

        try:
            if path == "/api/recent":
                limit = int(qs.get("limit", [DEFAULT_LIMIT])[0])
                offset = int(qs.get("offset", [0])[0])
                project = qs.get("project", [None])[0]
                items = recall.list_recent(conn, limit, project, offset)
                self._send_json(200, [enrich(x) for x in items])
                return

            if path == "/api/search":
                q = qs.get("q", [""])[0].strip()
                if not q:
                    self._send_json(400, {"error": "missing q"})
                    return
                limit = int(qs.get("limit", [DEFAULT_LIMIT])[0])
                offset = int(qs.get("offset", [0])[0])
                project = qs.get("project", [None])[0]
                terms = q.split()
                items = recall.search(conn, terms, limit, project, offset)
                self._send_json(200, [enrich(x) for x in items])
                return

            if path.startswith("/api/session/"):
                sid = path[len("/api/session/"):]
                detail = recall.get_session_detail(conn, sid)
                if not detail:
                    self._send_json(404, {"error": "session not found"})
                    return
                self._send_json(200, detail)
                return

            if path == "/api/projects":
                rows = conn.execute("""
                    SELECT project,
                           (SELECT cwd FROM sessions s2 WHERE s2.project = s1.project
                            AND s2.cwd IS NOT NULL LIMIT 1) as cwd,
                           COUNT(*) as cnt,
                           MAX(last_ts) as last
                    FROM sessions s1
                    GROUP BY project
                    ORDER BY last DESC
                """).fetchall()
                payload = [{
                    "project": p,
                    "label": recall.project_label(p, cwd),
                    "cwd": cwd,
                    "count": cnt,
                    "last": last,
                } for p, cwd, cnt, last in rows]
                self._send_json(200, payload)
                return
        finally:
            conn.close()

        self.send_error(404)

    def do_POST(self):
        url = urllib.parse.urlparse(self.path)
        if url.path != "/api/resume":
            self.send_error(404)
            return

        length = int(self.headers.get("Content-Length", 0))
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except json.JSONDecodeError:
            self._send_json(400, {"error": "invalid json"})
            return

        sid = body.get("session_id")
        cwd = body.get("cwd")
        if not sid:
            self._send_json(400, {"error": "missing session_id"})
            return

        ok, msg = open_in_terminal(sid, cwd)
        self._send_json(200 if ok else 500, {"ok": ok, "message": msg})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--open", action="store_true", help="open browser on start")
    args = ap.parse_args()

    addr = ("127.0.0.1", args.port)
    server = ThreadingHTTPServer(addr, Handler)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"recall web server → {url}", file=sys.stderr)
    print(f"  database: {recall.load_db_path()}", file=sys.stderr)
    print("  ctrl-c to stop", file=sys.stderr)

    if args.open:
        try:
            webbrowser.open(url)
        except Exception:
            pass

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped.", file=sys.stderr)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
