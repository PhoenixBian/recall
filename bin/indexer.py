#!/usr/bin/env python3
"""
recall indexer — scan ~/.claude/projects/ and build a searchable session database.

Scans every project under ~/.claude/projects/, parses .jsonl session logs,
extracts user + assistant text (drops tool_use / tool_result / thinking),
and writes them to a SQLite database with FTS5 full-text search.

Usage:
    indexer.py                        # incremental update using config defaults
    indexer.py --config /path.json    # custom config
    indexer.py --bootstrap            # full rebuild, ignore state
    indexer.py --quiet                # suppress progress
"""

import argparse
import json
import re
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

DEFAULT_CONFIG = {
    "db_path": str(Path.home() / ".recall" / "recall.db"),
    "claude_projects": str(Path.home() / ".claude" / "projects"),
    "state_path": str(Path.home() / ".recall" / "indexer_state.json"),
    "exclude_projects": [],
}

STOPWORDS = {
    "的", "了", "是", "在", "我", "有", "和", "就", "不", "人", "都", "一",
    "一个", "上", "也", "很", "到", "说", "要", "去", "你", "会", "着",
    "没有", "看", "好", "自己", "这", "他", "她", "它", "们", "那", "这个",
    "那个", "什么", "怎么", "可以", "没", "把",
    "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
    "have", "has", "had", "do", "does", "did", "will", "would", "could",
    "should", "may", "might", "can", "shall", "to", "of", "in", "for", "on",
    "with", "at", "by", "from", "it", "this", "that", "not", "but", "and",
    "or", "if", "then",
}


def load_config(path: Path) -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if path and path.exists():
        try:
            user_cfg = json.loads(path.read_text())
            cfg.update(user_cfg)
        except Exception as e:
            print(f"[warn] failed to read config {path}: {e}", file=sys.stderr)
    # Expand ~
    for key in ("db_path", "claude_projects", "state_path"):
        cfg[key] = str(Path(cfg[key]).expanduser())
    return cfg


def load_state(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text())
        except Exception:
            pass
    return {}


def save_state(path: Path, state: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False))
    tmp.replace(path)


def discover_jsonl(projects_root: Path, exclude: set):
    """Yield (project_name, jsonl_path, is_archived) for every session log."""
    if not projects_root.exists():
        return
    for project_dir in sorted(projects_root.iterdir()):
        if not project_dir.is_dir():
            continue
        if project_dir.name in exclude:
            continue
        # Active
        for f in project_dir.glob("*.jsonl"):
            yield project_dir.name, f, False
        # Archived (older than 7 days, moved by archive-sessions.py)
        archived = project_dir / "archived-sessions"
        if archived.exists():
            for f in archived.glob("*.jsonl"):
                yield project_dir.name, f, True


def clean_text(text: str) -> str:
    text = re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.DOTALL)
    text = re.sub(r"<ide_opened_file>.*?</ide_opened_file>\s*", "", text, flags=re.DOTALL)
    text = re.sub(r"<ide_selection>.*?</ide_selection>\s*", "", text, flags=re.DOTALL)
    return text.strip()


def extract_text(content) -> str:
    if isinstance(content, str):
        return clean_text(content)
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", "").strip())
            elif isinstance(block, str):
                parts.append(block.strip())
        return clean_text("\n".join(p for p in parts if p))
    return ""


def parse_session(filepath: Path) -> dict | None:
    """Parse one .jsonl session file."""
    messages = []
    first_user_text = None
    cwd = None
    session_date = None
    last_ts = None
    git_branch = None
    model = None

    try:
        f = open(filepath, "r", encoding="utf-8")
    except OSError:
        return None

    with f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue

            # Capture cwd from any record that has it
            if cwd is None and rec.get("cwd"):
                cwd = rec["cwd"]
            if git_branch is None and rec.get("gitBranch"):
                git_branch = rec["gitBranch"]

            if rec.get("type") not in ("user", "assistant"):
                continue

            msg = rec.get("message", {})
            if model is None and isinstance(msg, dict):
                model = msg.get("model")
            role = msg.get("role", rec["type"])
            text = extract_text(msg.get("content", ""))
            if not text:
                continue

            ts = rec.get("timestamp", "")
            if ts:
                last_ts = ts
                if session_date is None:
                    try:
                        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                        session_date = dt.strftime("%Y-%m-%d")
                    except (ValueError, TypeError):
                        pass

            if role == "user" and first_user_text is None:
                first_user_text = text

            messages.append({"role": role, "text": text, "timestamp": ts})

    if not messages:
        return None

    if session_date is None:
        session_date = datetime.fromtimestamp(filepath.stat().st_mtime).strftime("%Y-%m-%d")

    return {
        "session_id": filepath.stem,
        "cwd": cwd,
        "date": session_date,
        "last_ts": last_ts or "",
        "git_branch": git_branch or "",
        "model": model or "",
        "first_user_text": first_user_text or messages[0]["text"],
        "messages": messages,
    }


def init_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            session_id      TEXT PRIMARY KEY,
            project         TEXT NOT NULL,
            cwd             TEXT,
            date            TEXT NOT NULL,
            last_ts         TEXT,
            git_branch      TEXT,
            model           TEXT,
            first_user_text TEXT,
            msg_count       INTEGER NOT NULL,
            is_archived     INTEGER NOT NULL DEFAULT 0
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_date ON sessions(date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_project ON sessions(project)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_last_ts ON sessions(last_ts)")

    conn.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id  TEXT NOT NULL,
            role        TEXT NOT NULL,
            content     TEXT NOT NULL,
            timestamp   TEXT,
            FOREIGN KEY (session_id) REFERENCES sessions(session_id)
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_role ON messages(role)")

    # FTS5 over message content (Chinese works via LIKE fallback in CLI; FTS for English/code)
    conn.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
            content,
            content='messages',
            content_rowid='id',
            tokenize='unicode61'
        )
    """)

    conn.commit()
    return conn


def upsert_session(conn: sqlite3.Connection, session: dict, project: str, is_archived: bool):
    sid = session["session_id"]

    # Delete old rows for this session (full re-index)
    old_ids = [r[0] for r in conn.execute(
        "SELECT id FROM messages WHERE session_id=?", (sid,)
    ).fetchall()]
    if old_ids:
        # Delete from FTS first
        conn.executemany(
            "INSERT INTO messages_fts(messages_fts, rowid, content) "
            "SELECT 'delete', id, content FROM messages WHERE id=?",
            [(i,) for i in old_ids],
        )
        conn.execute("DELETE FROM messages WHERE session_id=?", (sid,))
    conn.execute("DELETE FROM sessions WHERE session_id=?", (sid,))

    conn.execute("""
        INSERT INTO sessions
            (session_id, project, cwd, date, last_ts, git_branch, model,
             first_user_text, msg_count, is_archived)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        sid, project, session.get("cwd"), session["date"], session.get("last_ts"),
        session.get("git_branch"), session.get("model"),
        session.get("first_user_text", "")[:500], len(session["messages"]),
        1 if is_archived else 0,
    ))

    for msg in session["messages"]:
        cur = conn.execute(
            "INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, ?, ?, ?)",
            (sid, msg["role"], msg["text"], msg.get("timestamp", "")),
        )
        conn.execute(
            "INSERT INTO messages_fts(rowid, content) VALUES (?, ?)",
            (cur.lastrowid, msg["text"]),
        )


def main():
    ap = argparse.ArgumentParser(description="recall indexer")
    ap.add_argument("--config", type=Path, default=Path.home() / ".recall" / "config.json")
    ap.add_argument("--bootstrap", action="store_true", help="full rebuild, ignore state")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    cfg = load_config(args.config)
    state_path = Path(cfg["state_path"])
    state = {} if args.bootstrap else load_state(state_path)
    db_path = Path(cfg["db_path"])

    def log(msg):
        if not args.quiet:
            print(msg, file=sys.stderr)

    log(f"[{datetime.now().strftime('%H:%M:%S')}] recall indexer starting")
    log(f"  projects: {cfg['claude_projects']}")
    log(f"  database: {db_path}")

    projects_root = Path(cfg["claude_projects"])
    exclude = set(cfg.get("exclude_projects", []))

    conn = init_db(db_path)

    files = list(discover_jsonl(projects_root, exclude))
    log(f"  found {len(files)} session files across "
        f"{len({p for p, _, _ in files})} projects")

    processed = skipped = empty = 0
    t0 = time.time()

    for project, filepath, is_archived in files:
        sid = filepath.stem
        try:
            mtime = filepath.stat().st_mtime
        except OSError:
            continue

        state_key = f"{project}/{sid}"
        if state.get(state_key) == mtime:
            skipped += 1
            continue

        session = parse_session(filepath)
        if session is None:
            empty += 1
            state[state_key] = mtime
            continue

        upsert_session(conn, session, project, is_archived)
        state[state_key] = mtime
        processed += 1

        if processed % 50 == 0:
            conn.commit()
            save_state(state_path, state)
            log(f"  ... {processed} processed")

    conn.commit()
    save_state(state_path, state)
    conn.close()

    elapsed = time.time() - t0
    log(f"[{datetime.now().strftime('%H:%M:%S')}] done: "
        f"{processed} updated, {skipped} skipped, {empty} empty, "
        f"in {elapsed:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
