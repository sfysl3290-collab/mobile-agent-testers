#!/usr/bin/env bash
# One command for a terminal that swallows hidden input: you type the backup passphrase in your editor
# (a private temp file), the key backup is made AND verified, the temp file is deleted, and only then
# closeout.sh runs the real Android + iOS agents.   Usage: bash scripts/closeout_editor.sh
# The passphrase is never printed or passed on a command line. The only file this script deletes is
# the temp file it created itself. (A kill -9 cannot be caught: if one happens, delete ~/.bkpass.* by hand.)
set -euo pipefail
umask 077
case $- in *x*) echo "ERROR: refusing to run with xtrace" >&2; exit 1 ;; esac
die() { echo "ERROR: $*" >&2; exit 1; }
ROOT=$(git rev-parse --show-toplevel 2>/dev/null) || die "run it inside the repository clone"
[ -f "$ROOT/scripts/key_backup.sh" ] && [ -f "$ROOT/scripts/closeout.sh" ] || die "scripts missing: git pull --ff-only"
[ -n "${HOME:-}" ] && [ -d "$HOME" ] || die "HOME is not set"
PF=""
cleanup() {   # deletes ONLY the file created below: absolute path, in $HOME, our own name pattern, regular file, no symlink
  local f=$PF; PF=""
  [ -n "$f" ] || return 0
  case "$f" in "$HOME"/.bkpass.*) ;; *) return 0 ;; esac
  [ -f "$f" ] && [ ! -L "$f" ] || return 0
  shred -u -- "$f" 2>/dev/null || rm -f -- "$f"
}
EP=""
stop_editor() { [ -z "$EP" ] || kill "$EP" 2>/dev/null || true; EP=""; }
trap 'stop_editor; cleanup' EXIT
trap 'stop_editor; cleanup; exit 130' INT
trap 'stop_editor; cleanup; exit 143' TERM HUP
PF=$(mktemp "$HOME/.bkpass.XXXXXX")
chmod 600 "$PF"
check_file() {
  [ -f "$PF" ] && [ ! -L "$PF" ] || die "the passphrase file changed type"
  [ "$(stat -c %a "$PF" 2>/dev/null || stat -f %Lp "$PF")" = 600 ] || die "the passphrase file is not mode 600"
  case "$(cd "$(dirname "$PF")" && pwd -P)/" in "$ROOT"/*) die "the passphrase file is inside the repository" ;; esac
}
check_file
echo "Type the backup passphrase (at least 12 characters) on the FIRST line, save (Ctrl+S) and close the tab."
echo "It is shown only in your own editor, and the file is deleted as soon as the backup is verified."
# a GUI editor runs in the background and is waited for with `wait`, so a TERM/INT/HUP is handled at once
if [ -n "${EDITOR_CMD:-}" ]; then $EDITOR_CMD "$PF" & EP=$!; wait "$EP" || true; EP=""
elif command -v code >/dev/null 2>&1; then code --wait "$PF" & EP=$!; wait "$EP" || true; EP=""
else "${EDITOR:-nano}" "$PF"; fi
check_file
[ -s "$PF" ] || die "the passphrase file is empty: nothing was done"
export BK_PASS_FILE="$PF"
OFFSITE="$HOME/results-key-backup.p8"
if [ -e "$OFFSITE" ]; then
  echo "A backup already exists: verifying it with this passphrase."
else
  bash "$ROOT/scripts/key_backup.sh" export
fi
bash "$ROOT/scripts/key_backup.sh" verify "$OFFSITE"   # the agents never start unless this passes
cleanup
unset BK_PASS_FILE
SKIP_OFFSITE=1 bash "$ROOT/scripts/closeout.sh"
