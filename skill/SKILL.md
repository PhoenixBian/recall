---
name: recall
description: Search past Claude Code sessions and resume any of them with one command. Use when the user wants to find a previous conversation by keyword, list recent sessions, or jump back into an old session to continue talking. Triggers — `/recall`, "find that session", "我之前那个对话", "翻一下聊天记录", "我们之前聊过 X", "继续上次聊的".
---

# recall

A local index of every Claude Code session on this machine, with three entry points: terminal CLI, browser GUI, and this skill.

## When to use this skill

Trigger when the user wants to:

- **Find a past session** by keyword (English or Chinese)
- **List recent sessions** across all projects
- **Resume an old session** to continue the conversation
- **Inspect what was discussed** in a previous session without resuming

Sample triggers:
- "/recall postgres index"
- "find the session where we discussed the auth refactor"
- "我之前问过你 React hydration 的问题，那个对话在哪？"
- "list my last 10 Claude sessions"
- "翻一下昨天那个聊天记录"

## How it works

The user has a local SQLite database at `{{INSTALL_DIR}}/recall.db` that indexes every `.jsonl` file under `~/.claude/projects/`. A launchd job re-indexes every 10 minutes.

The CLI lives at `{{INSTALL_DIR}}/bin/recall.py`. You invoke it via the **Bash** tool.

## What to do when triggered

### Step 1 — search

If the user gave keywords, run:

```bash
{{INSTALL_DIR}}/bin/recall.py --json --limit 10 <keywords>
```

If they want a list of recent sessions instead, run:

```bash
{{INSTALL_DIR}}/bin/recall.py --json --limit 20
```

The `--json` flag emits structured output to stdout. Each item has:

- `session_id` — UUID
- `project_label` — friendly project name (already computed)
- `cwd` — original working directory
- `date`, `last_ts`
- `first_user_text` — first user message in that session
- `msg_count`
- `is_archived` — 1 if the session is in `archived-sessions/`
- `snippet` — matching context (only present in search mode)

### Step 2 — present results

Render a numbered list to the user using the JSON. Show: date, project, message count, first user message preview, snippet (if searching). Keep it concise.

### Step 3 — resume on confirmation

When the user picks one (by number, by saying "the second one", etc.), resume it by running this Bash command:

```bash
cd "<cwd>" && env -u CLAUDECODE -u CLAUDE_CODE_ENTRYPOINT claude --resume "<session_id>"
```

**Important:** the `cwd` from the JSON must be used as the working directory before launching `claude --resume`, because Claude Code locates session files relative to the project directory.

If `cwd` is missing or doesn't exist on this machine, run `claude --resume "<session_id>"` from the user's current directory and warn them.

## Other modes

- **Browser GUI:** the user can also open `http://127.0.0.1:7878/` (auto-started by launchd) for a visual search-and-click interface. Mention this if they ask for "a UI" or "something visual".
- **Manual reindex:** if the user just had a long session and wants to search it immediately (faster than the 10-minute timer), run `{{INSTALL_DIR}}/bin/indexer.py --quiet`.
- **Project listing:** `{{INSTALL_DIR}}/bin/recall.py --list-projects` shows all known projects with session counts.

## Don'ts

- Don't read or parse the `.jsonl` files yourself — always go through the CLI, which has stable JSON output.
- Don't try to resume sessions whose `cwd` directory has been deleted — warn the user and ask whether to resume in a different directory.
- Don't reindex without being asked unless the user complains that recent sessions are missing.
