#!/usr/bin/env bash
#
# recall — install script
# Builds an index of every Claude Code session and sets up the `recall` command.
#
# Usage:
#   ./install.sh                  # interactive install
#   ./install.sh --no-launchd     # skip launchd registration
#   ./install.sh --no-web         # skip web server launchd
#   ./install.sh --no-skill       # skip Claude Code skill install
#   ./install.sh --no-shell       # skip ~/.zshrc shell function
#   ./install.sh --uninstall      # remove everything
#   RECALL_HOME=/custom/path ./install.sh
#
set -euo pipefail

# ---------- config ----------
RECALL_HOME="${RECALL_HOME:-$HOME/.recall}"
SOURCE_DIR="$(cd "$(dirname "$0")" && pwd)"
WEB_PORT="${RECALL_PORT:-7878}"

INSTALL_LAUNCHD=1
INSTALL_WEB=1
INSTALL_SKILL=1
INSTALL_SHELL=1
DO_UNINSTALL=0

for arg in "$@"; do
    case "$arg" in
        --no-launchd) INSTALL_LAUNCHD=0 ;;
        --no-web)     INSTALL_WEB=0 ;;
        --no-skill)   INSTALL_SKILL=0 ;;
        --no-shell)   INSTALL_SHELL=0 ;;
        --uninstall)  DO_UNINSTALL=1 ;;
        -h|--help)
            sed -n '2,15p' "$0" | sed 's|^# \?||'
            exit 0
            ;;
        *)
            echo "unknown option: $arg" >&2
            exit 1
            ;;
    esac
done

# ---------- helpers ----------
say()  { printf '\033[1;36m▸\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m✓\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!\033[0m %s\n' "$*" >&2; }
fail() { printf '\033[1;31m✗\033[0m %s\n' "$*" >&2; exit 1; }

OS="$(uname)"

# Pick a stable system python — avoid virtualenvs because they may vanish.
# Order: /opt/homebrew/bin/python3 → /usr/local/bin/python3 → /usr/bin/python3 → fallback to PATH.
pick_python() {
    local p
    for p in /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
        if [[ -x "$p" ]]; then
            "$p" -c "import sqlite3, json, http.server" 2>/dev/null && { echo "$p"; return; }
        fi
    done
    p="$(command -v python3 2>/dev/null || true)"
    if [[ -n "$p" ]]; then
        # Detect virtualenv shim and refuse it (parent of bin contains pyvenv.cfg)
        if [[ ! -f "$(dirname "$(dirname "$p")")/pyvenv.cfg" ]]; then
            "$p" -c "import sqlite3, json, http.server" 2>/dev/null && { echo "$p"; return; }
        fi
    fi
    echo ""
}
PY="$(pick_python)"
[[ -n "$PY" ]] || fail "no usable system python3 found (need stdlib sqlite3 + http.server)"

if ! command -v claude >/dev/null 2>&1; then
    warn "claude CLI not found in PATH — recall will install but \`recall <kw>\` cannot resume sessions until claude is installed"
fi

# ---------- uninstall ----------
if [[ "$DO_UNINSTALL" == "1" ]]; then
    say "uninstalling recall…"

    if [[ "$OS" == "Darwin" ]]; then
        for label in com.recall.indexer com.recall.web; do
            plist="$HOME/Library/LaunchAgents/${label}.plist"
            if [[ -f "$plist" ]]; then
                launchctl unload "$plist" 2>/dev/null || true
                rm -f "$plist"
                ok "removed launchd: $label"
            fi
        done
    fi

    for rc in "$HOME/.zshrc" "$HOME/.bashrc"; do
        [[ -f "$rc" ]] || continue
        if grep -q "# >>> recall >>>" "$rc"; then
            tmp="$(mktemp)"
            awk '/# >>> recall >>>/{flag=1} !flag; /# <<< recall <<</{flag=0}' "$rc" > "$tmp"
            mv "$tmp" "$rc"
            ok "removed shell function from $rc"
        fi
    done

    if [[ -d "$HOME/.claude/skills/recall" ]]; then
        rm -rf "$HOME/.claude/skills/recall"
        ok "removed Claude Code skill"
    fi

    if [[ -d "$RECALL_HOME" ]]; then
        warn "data directory not removed: $RECALL_HOME"
        warn "delete manually if you want to wipe the database"
    fi

    ok "uninstall complete"
    exit 0
fi

# ---------- install ----------
say "installing recall to $RECALL_HOME"
say "source: $SOURCE_DIR"

mkdir -p "$RECALL_HOME"/{bin,web,launchd,logs}

cp "$SOURCE_DIR/bin/"*.py        "$RECALL_HOME/bin/"
cp "$SOURCE_DIR/web/"*.py        "$RECALL_HOME/web/"
cp "$SOURCE_DIR/web/"*.html      "$RECALL_HOME/web/"
cp "$SOURCE_DIR/web/"*.css       "$RECALL_HOME/web/"
cp "$SOURCE_DIR/web/"*.js        "$RECALL_HOME/web/"
cp "$SOURCE_DIR/launchd/"*.template "$RECALL_HOME/launchd/" 2>/dev/null || true
chmod +x "$RECALL_HOME/bin/"*.py "$RECALL_HOME/web/"*.py
ok "files copied"

if [[ ! -f "$RECALL_HOME/config.json" ]]; then
    cat > "$RECALL_HOME/config.json" <<EOF
{
  "db_path": "$RECALL_HOME/recall.db",
  "claude_projects": "$HOME/.claude/projects",
  "state_path": "$RECALL_HOME/indexer_state.json",
  "web_port": $WEB_PORT,
  "exclude_projects": []
}
EOF
    ok "wrote default config: $RECALL_HOME/config.json"
else
    ok "config exists, keeping it: $RECALL_HOME/config.json"
fi

# ---------- bootstrap database ----------
say "bootstrapping database (first run scans every session)…"
"$PY" "$RECALL_HOME/bin/indexer.py" --config "$RECALL_HOME/config.json"

# ---------- shell function ----------
if [[ "$INSTALL_SHELL" == "1" ]]; then
    SHELL_RC="$HOME/.zshrc"
    [[ -f "$HOME/.bashrc" && ! -f "$HOME/.zshrc" ]] && SHELL_RC="$HOME/.bashrc"
    if [[ ! -f "$SHELL_RC" ]]; then
        SHELL_RC="$HOME/.zshrc"
        touch "$SHELL_RC"
    fi

    if grep -q "# >>> recall >>>" "$SHELL_RC"; then
        # Replace existing block
        tmp="$(mktemp)"
        awk '/# >>> recall >>>/{flag=1} !flag; /# <<< recall <<</{flag=0}' "$SHELL_RC" > "$tmp"
        mv "$tmp" "$SHELL_RC"
    fi

    cat >> "$SHELL_RC" <<EOF

# >>> recall >>>
# search and resume past Claude Code sessions
recall() {
    if [[ "\$1" == "--web" || "\$1" == "web" ]]; then
        shift
        $PY "$RECALL_HOME/web/server.py" --open "\$@"
        return
    fi
    if [[ "\$1" == "--reindex" || "\$1" == "reindex" ]]; then
        $PY "$RECALL_HOME/bin/indexer.py" --config "$RECALL_HOME/config.json"
        return
    fi
    local out sid cwd
    out=\$($PY "$RECALL_HOME/bin/recall.py" --pick "\$@") || return \$?
    [[ -z "\$out" ]] && return 1
    sid=\$(printf '%s\n' "\$out" | sed -n '1p')
    cwd=\$(printf '%s\n' "\$out" | sed -n '2p')
    [[ -n "\$cwd" && -d "\$cwd" ]] && cd "\$cwd"
    claude --resume "\$sid"
}
# <<< recall <<<
EOF
    ok "shell function added to $SHELL_RC"
fi

# ---------- launchd ----------
if [[ "$INSTALL_LAUNCHD" == "1" && "$OS" == "Darwin" ]]; then
    PLIST="$HOME/Library/LaunchAgents/com.recall.indexer.plist"
    sed -e "s|{{INSTALL_DIR}}|$RECALL_HOME|g" \
        -e "s|{{PYTHON}}|$PY|g" \
        "$RECALL_HOME/launchd/com.recall.indexer.plist.template" > "$PLIST"
    launchctl unload "$PLIST" 2>/dev/null || true
    launchctl load "$PLIST"
    ok "launchd registered: com.recall.indexer (every 600s)"
fi

if [[ "$INSTALL_WEB" == "1" && "$OS" == "Darwin" ]]; then
    PLIST="$HOME/Library/LaunchAgents/com.recall.web.plist"
    sed -e "s|{{INSTALL_DIR}}|$RECALL_HOME|g" \
        -e "s|{{PYTHON}}|$PY|g" \
        -e "s|{{PORT}}|$WEB_PORT|g" \
        "$RECALL_HOME/launchd/com.recall.web.plist.template" > "$PLIST"
    launchctl unload "$PLIST" 2>/dev/null || true
    launchctl load "$PLIST"
    ok "launchd registered: com.recall.web (port $WEB_PORT, auto-restart)"
fi

# ---------- Claude Code skill ----------
if [[ "$INSTALL_SKILL" == "1" && -d "$HOME/.claude" ]]; then
    SKILL_DIR="$HOME/.claude/skills/recall"
    mkdir -p "$SKILL_DIR"
    if [[ -f "$SOURCE_DIR/skill/SKILL.md" ]]; then
        sed "s|{{INSTALL_DIR}}|$RECALL_HOME|g" \
            "$SOURCE_DIR/skill/SKILL.md" > "$SKILL_DIR/SKILL.md"
        ok "Claude Code skill installed: $SKILL_DIR/SKILL.md"
    fi
fi

# ---------- summary ----------
echo
ok "recall is installed."
echo
echo "  Database:  $RECALL_HOME/recall.db"
echo "  Config:    $RECALL_HOME/config.json"
echo "  Logs:      $RECALL_HOME/logs/"
echo
echo "Three ways to use it:"
echo
echo "  1. Terminal:"
echo "       open a new shell  →  recall                # list recent"
echo "                             recall <keyword>     # search"
echo "                             recall --reindex     # manual reindex"
echo
if [[ "$INSTALL_WEB" == "1" && "$OS" == "Darwin" ]]; then
echo "  2. Browser (auto-started):"
echo "       http://127.0.0.1:$WEB_PORT/"
echo "       (or run: recall --web)"
else
echo "  2. Browser (run on demand):"
echo "       recall --web"
fi
echo
if [[ "$INSTALL_SKILL" == "1" ]]; then
echo "  3. Inside Claude Code:"
echo "       /recall <keyword>"
echo
fi
echo "To uninstall:  $0 --uninstall"
