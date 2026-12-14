#!/usr/bin/env bash
# For a terminal where pasting the Claude token does not work: paste it in your EDITOR instead.
#   bash scripts/token_editor.sh
# A private temp file (~/.cltoken.XXXXXX, mode 600, outside the repo) opens in your editor; the token goes
# into the CLAUDE_CODE_OAUTH_TOKEN secret only if that secret does not exist yet (closeout.sh never replaces
# one); the file is deleted (also on failure, Ctrl+C, TERM, HUP); then closeout.sh runs the real agents.
# The token is never printed or put on a command line. kill -9 cannot be caught: delete ~/.cltoken.* by hand.
set -euo pipefail
umask 077
case $- in *x*) echo "ERROR: refusing to run with xtrace" >&2; exit 1 ;; esac
die() { echo "ERROR: $*" >&2; exit 1; }
ROOT=$(git rev-parse --show-toplevel 2>/dev/null) || die "run it inside the repository clone"
[ -f "$ROOT/scripts/closeout.sh" ] || die "scripts missing: git pull --ff-only"
[ -n "${HOME:-}" ] && [ -d "$HOME" ] || die "HOME is not set"
PF=""; EP=""
cleanup() {   # deletes ONLY the file created below: in $HOME, our own name pattern, regular file, no symlink
  local f=$PF; PF=""
  [ -n "$f" ] || return 0
  case "$f" in "$HOME"/.cltoken.*) ;; *) return 0 ;; esac
  [ -f "$f" ] && [ ! -L "$f" ] || return 0
  shred -u -- "$f" 2>/dev/null || rm -f -- "$f"
}
stop_editor() { [ -z "$EP" ] || kill "$EP" 2>/dev/null || true; EP=""; }
trap 'stop_editor; cleanup' EXIT
trap 'stop_editor; cleanup; exit 130' INT
trap 'stop_editor; cleanup; exit 143' TERM HUP
PF=$(mktemp "$HOME/.cltoken.XXXXXX")
chmod 600 "$PF"
check_file() {
  [ -f "$PF" ] && [ ! -L "$PF" ] || die "the token file changed type"
  [ "$(stat -c %a "$PF" 2>/dev/null || stat -f %Lp "$PF")" = 600 ] || die "the token file is not mode 600"
  case "$(cd "$(dirname "$PF")" && pwd -P)/" in "$ROOT"/*) die "the token file is inside the repository" ;; esac
}
check_file
echo "Paste your Claude token (the one from 'claude setup-token') on the FIRST line, save (Ctrl+S) and close the tab."
echo "It is shown only in your own editor, and the file is deleted right after it is stored."
if [ -n "${EDITOR_CMD:-}" ]; then $EDITOR_CMD "$PF" & EP=$!; wait "$EP" || true; EP=""
elif command -v code >/dev/null 2>&1; then code --wait "$PF" & EP=$!; wait "$EP" || true; EP=""
else "${EDITOR:-nano}" "$PF"; fi
check_file
[ -s "$PF" ] || die "the token file is empty: nothing was done"
# closeout.sh --check validates the token, stores it only if the secret is missing, and runs nothing else
CLAUDE_TOKEN_FILE="$PF" SKIP_OFFSITE=1 bash "$ROOT/scripts/closeout.sh" --check
cleanup
SKIP_OFFSITE=1 bash "$ROOT/scripts/closeout.sh"
