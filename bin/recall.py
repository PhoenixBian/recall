#!/usr/bin/env python3
"""
recall — search and resume past Claude Code sessions.

Usage:
    recall                          list 20 most recent sessions
    recall <kw> [<kw>...]           search by keyword(s) (AND)
    recall -n 50 <kw>               return up to 50 results
    recall -p PROJECT               filter to one project
    recall --list-projects          list all projects with session counts
    recall --json <kw>              JSON output (for tools)
    recall --pick <kw>              picker mode: stdout = "<sid>\n<cwd>"
                                    used by the shell function to resume

The shell function `recall` calls this with --pick, captures stdout,
then runs `cd <cwd> && claude --resume <sid>`.
"""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

DEFAULT_CONFIG_PATH = Path.home() / ".recall" / "config.json"
DEFAULT_DB = Path.home() / ".recall" / "recall.db"
DEFAULT_LIMIT = 20
PREVIEW_LEN = 38
SNIPPET_RADIUS = 40


def err(*a, **kw):
    print(*a, file=sys.stderr, **kw)


def load_db_path() -> Path:
    if DEFAULT_CONFIG_PATH.exists():
        try:
            cfg = json.loads(DEFAULT_CONFIG_PATH.read_text())
            return Path(cfg.get("db_path", DEFAULT_DB)).expanduser()
        except Exception:
            pass
    return DEFAULT_DB


def project_label(project: str, cwd: str | None) -> str:
    """Friendly project label: prefer basename of cwd, fall back to encoded name."""
    if cwd:
        return Path(cwd).name or cwd
    # encoded form: -Users-foo-bar -> bar
    parts = [p for p in project.split("-") if p]
    return parts[-1] if parts else project


def list_recent(conn, limit, project_filter=None, offset=0):
    sql = """
        SELECT session_id, project, cwd, date, last_ts, first_user_text,
               msg_count, is_archived
        FROM sessions
    """
    params = []
    if project_filter:
        sql += " WHERE project LIKE ?"
        params.append(f"%{project_filter}%")
    sql += " ORDER BY last_ts DESC, date DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    return [dict(zip(
        ("session_id", "project", "cwd", "date", "last_ts", "first_user_text",
         "msg_count", "is_archived"),
        row,
    )) for row in conn.execute(sql, params).fetchall()]


def get_session_detail(conn, session_id):
    """Return {meta: {...}, messages: [...]} for one session."""
    meta_row = conn.execute("""
        SELECT session_id, project, cwd, date, last_ts, git_branch, model,
               first_user_text, msg_count, is_archived
        FROM sessions WHERE session_id = ?
    """, (session_id,)).fetchone()
    if not meta_row:
        return None
    cols = ("session_id", "project", "cwd", "date", "last_ts", "git_branch",
            "model", "first_user_text", "msg_count", "is_archived")
    meta = dict(zip(cols, meta_row))
    meta["project_label"] = project_label(meta["project"], meta.get("cwd"))

    msg_rows = conn.execute("""
        SELECT role, content, timestamp
        FROM messages
        WHERE session_id = ?
        ORDER BY id
    """, (session_id,)).fetchall()
    messages = [{"role": r, "content": c, "timestamp": t} for r, c, t in msg_rows]
    return {"meta": meta, "messages": messages}


def search(conn, terms, limit, project_filter=None, offset=0):
    """Multi-keyword AND, returns sessions ordered by most recent matching message."""
    where_parts = ["m.content LIKE ?" for _ in terms]
    params = [f"%{t}%" for t in terms]
    if project_filter:
        where_parts.append("s.project LIKE ?")
        params.append(f"%{project_filter}%")
    where_sql = " AND ".join(where_parts)

    sql = f"""
        SELECT s.session_id, s.project, s.cwd, s.date, s.last_ts,
               s.first_user_text, s.msg_count, s.is_archived,
               MAX(m.id) as last_hit_id
        FROM messages m
        JOIN sessions s ON s.session_id = m.session_id
        WHERE {where_sql}
        GROUP BY s.session_id
        ORDER BY last_hit_id DESC
        LIMIT ? OFFSET ?
    """
    params.extend([limit, offset])
    rows = conn.execute(sql, params).fetchall()
    cols = ("session_id", "project", "cwd", "date", "last_ts",
            "first_user_text", "msg_count", "is_archived", "last_hit_id")
    items = [dict(zip(cols, r)) for r in rows]

    # Attach snippets
    for item in items:
        snippet_row = conn.execute(
            "SELECT content FROM messages WHERE id=?", (item["last_hit_id"],)
        ).fetchone()
        item["snippet"] = make_snippet(snippet_row[0], terms) if snippet_row else ""

    return items


def make_snippet(text: str, terms: list[str]) -> str:
    text = " ".join(text.split())
    if not text:
        return ""
    lower = text.lower()
    pos = -1
    for t in terms:
        p = lower.find(t.lower())
        if p >= 0 and (pos < 0 or p < pos):
            pos = p
    if pos < 0:
        return text[: SNIPPET_RADIUS * 2]
    start = max(0, pos - SNIPPET_RADIUS)
    end = min(len(text), pos + SNIPPET_RADIUS + 20)
    s = text[start:end]
    if start > 0:
        s = "…" + s
    if end < len(text):
        s = s + "…"
    return s


def render_human(items, with_snippet=False):
    if not items:
        err("（无结果）")
        return
    for i, item in enumerate(items, 1):
        proj = project_label(item["project"], item.get("cwd"))[:14]
        first = " ".join((item["first_user_text"] or "").split())[:PREVIEW_LEN]
        archive_mark = " 📦" if item.get("is_archived") else ""
        err(f"[{i:>2}] {item['date']}  {proj:<14}  ({item['msg_count']:>3}条){archive_mark}  {first}")
        if with_snippet and item.get("snippet"):
            err(f"     ↳ {item['snippet']}")


def list_projects(conn):
    rows = conn.execute("""
        SELECT project,
               (SELECT cwd FROM sessions s2 WHERE s2.project = s1.project AND s2.cwd IS NOT NULL LIMIT 1) as cwd,
               COUNT(*) as cnt,
               MAX(last_ts) as last
        FROM sessions s1
        GROUP BY project
        ORDER BY last DESC
    """).fetchall()
    for project, cwd, cnt, last in rows:
        label = project_label(project, cwd)
        last_short = (last or "")[:10]
        err(f"  {label:<22}  {cnt:>4} sessions  last: {last_short}")
    err(f"\n  total: {len(rows)} projects")


def prompt_select(items):
    while True:
        try:
            err(f"\n选择 [1-{len(items)}] 或 q 退出: ", end="", flush=True)
            ans = input().strip()
        except (EOFError, KeyboardInterrupt):
            err()
            return None
        if not ans or ans.lower() == "q":
            return None
        if ans.isdigit():
            n = int(ans)
            if 1 <= n <= len(items):
                return items[n - 1]
        err("无效选择")


def main():
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("-n", "--limit", type=int, default=DEFAULT_LIMIT)
    ap.add_argument("-p", "--project", type=str, default=None,
                    help="filter by project (substring match)")
    ap.add_argument("--list-projects", action="store_true")
    ap.add_argument("--json", action="store_true",
                    help="JSON output to stdout (for programmatic use)")
    ap.add_argument("--pick", action="store_true",
                    help="picker mode: prompt and emit '<sid>\\n<cwd>' to stdout")
    ap.add_argument("--db", type=Path, default=None)
    ap.add_argument("-h", "--help", action="store_true")
    ap.add_argument("terms", nargs="*")
    args = ap.parse_args()

    if args.help:
        err(__doc__)
        return 0

    db_path = args.db or load_db_path()
    if not db_path.exists():
        err(f"database not found: {db_path}")
        err("run `recall-indexer --bootstrap` first")
        return 2

    conn = sqlite3.connect(str(db_path))

    if args.list_projects:
        list_projects(conn)
        return 0

    if args.terms:
        items = search(conn, args.terms, args.limit, args.project)
        with_snippet = True
        header = f"== 搜「{' + '.join(args.terms)}」：{len(items)} 个匹配会话 =="
    else:
        items = list_recent(conn, args.limit, args.project)
        with_snippet = False
        header = f"== 最近 {len(items)} 个会话 =="

    if args.json:
        print(json.dumps(items, ensure_ascii=False, indent=2))
        return 0 if items else 1

    err(header)
    render_human(items, with_snippet)
    if not items:
        return 1

    if not args.pick:
        # Browse-only mode (no resume)
        return 0

    chosen = prompt_select(items)
    if not chosen:
        return 1

    sid = chosen["session_id"]
    cwd = chosen.get("cwd") or ""
    err(f"→ {chosen['date']}  {sid}")
    if cwd:
        err(f"   cwd: {cwd}")
        if not Path(cwd).exists():
            err("   ⚠ cwd does not exist on this machine, will resume in current dir")
            cwd = ""

    # Picker output: line 1 = session_id, line 2 = cwd (may be empty)
    print(sid)
    print(cwd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
