#!/usr/bin/env bash
# Make a passphrase-protected copy of your results private key that is safe to take OUT of this
# machine (a Codespace can be deleted, and then the key is gone for good).
#   bash scripts/key_backup.sh export   writes ~/results-key-backup.p8 (encrypted), verifies it
#   bash scripts/key_backup.sh verify [file]   checks a backup restores to the published key
#   bash scripts/key_backup.sh restore [file]   recreates the key file ONLY if it is missing (never overwrites)
# The original key is only read. The backup is encrypted (PKCS#8, AES-256), is never inside the
# repo, and the passphrase is asked hidden: it is not stored anywhere, keep it in a password manager.
# If your terminal swallows hidden input: BK_PASS_FILE=<a 600 file you created, outside the repo> bash scripts/key_backup.sh export
set -euo pipefail
umask 077
case $- in *x*) echo "ERROR: refusing to run with xtrace" >&2; exit 1 ;; esac
die() { echo "ERROR: $*" >&2; exit 1; }
CMD=${1:-}; case "$CMD" in export|verify|restore) ;; *) die "usage: bash scripts/key_backup.sh export|verify|restore [file]" ;; esac
command -v openssl >/dev/null || die "openssl is not installed"
ROOT=$(git rev-parse --show-toplevel); [ -f "$ROOT/results_public.pem" ] || die "run it inside the repository clone"
REPO=$(gh repo view --json nameWithOwner -q .nameWithOwner)
PRIV="$HOME/.mobile-agent-testers/${REPO//\//_}.pem"
OUT=${2:-$HOME/results-key-backup.p8}
case "$(cd "$(dirname "$OUT")" 2>/dev/null && pwd)/" in "$ROOT"/*) die "the backup must not be inside the repository" ;; esac
# Hidden input is read from the terminal itself (/dev/tty), so it works even when stdin is not the
# terminal (chained commands, wrappers). Each entry reports how many characters arrived, never which.
ask() {
  local v=""
  printf '%s' "$1" >&2
  if [ "${MAT_PROMPT_STDIN:-}" != 1 ] && { : </dev/tty; } 2>/dev/null; then IFS= read -rs v </dev/tty || true
  else IFS= read -rs v || true; fi
  printf '\n' >&2
  v=${v%$'\r'}
  printf -v "$2" '%s' "$v"
}
passfile() {   # BK_PASS_FILE: a file YOU created (mode 600, outside the repo); only its first line is used
  [ -f "$BK_PASS_FILE" ] || die "BK_PASS_FILE=$BK_PASS_FILE is not a file"
  case "$(cd "$(dirname "$BK_PASS_FILE")" && pwd)/" in "$ROOT"/*) die "BK_PASS_FILE must not be inside the repository" ;; esac
  [ "$(stat -c %a "$BK_PASS_FILE" 2>/dev/null || stat -f %Lp "$BK_PASS_FILE")" = 600 ] || die "chmod 600 $BK_PASS_FILE first"
  BK_PASS=$(head -n1 "$BK_PASS_FILE"); BK_PASS=${BK_PASS%$'\r'}
}
newpass() {
  if [ -n "${BK_PASS_FILE:-}" ]; then
    passfile; [ "${#BK_PASS}" -ge 12 ] || die "the passphrase in $BK_PASS_FILE has ${#BK_PASS} characters: 12 are needed"; return
  fi
  local t P1 P2
  for t in 1 2 3; do
    ask "New backup passphrase (at least 12 characters): " P1
    echo "  received ${#P1} characters" >&2
    [ "${#P1}" -ge 12 ] || { echo "  too short, try again" >&2; continue; }
    ask "Repeat it: " P2; echo "  received ${#P2} characters" >&2
    [ "$P1" = "$P2" ] && { BK_PASS=$P1; return; }
    echo "  the two entries differ, try again" >&2
  done
  die "no valid passphrase after 3 tries. If this terminal swallows hidden input, create a file with the passphrase in your editor, chmod 600 it, and run: BK_PASS_FILE=<that file> bash scripts/key_backup.sh $CMD"
}
oldpass() {
  if [ -n "${BK_PASS_FILE:-}" ]; then passfile; return; fi
  ask "Backup passphrase: " BK_PASS; echo "  received ${#BK_PASS} characters" >&2
}
pubfp() { openssl dgst -sha256 -r | cut -c1-16; }
PUB=$(openssl pkey -pubin -in "$ROOT/results_public.pem" -outform DER 2>/dev/null | pubfp)
if [ "$CMD" = export ]; then
  [ -f "$PRIV" ] || die "private key not found at $PRIV"
  [ ! -e "$OUT" ] || die "$OUT already exists: not overwriting (move it or pass another path)"
  [ "$(openssl pkey -in "$PRIV" -pubout -outform DER 2>/dev/null | pubfp)" = "$PUB" ] || die "the key does not match results_public.pem"
  newpass; export BK_PASS
  TMP="$OUT.partial.$$"; trap 'rm -f "$TMP"' EXIT   # written aside, moved into place only once verified
  openssl pkcs8 -topk8 -v2 aes-256-cbc -iter 600000 -in "$PRIV" -out "$TMP" -passout env:BK_PASS
  [ "$(openssl pkey -in "$TMP" -passin env:BK_PASS -pubout -outform DER 2>/dev/null | pubfp)" = "$PUB" ] || { unset BK_PASS; die "the backup does not restore to the same key: nothing was kept"; }
  unset BK_PASS; chmod 600 "$TMP"; mv -n "$TMP" "$OUT"; [ ! -e "$TMP" ] || die "could not place the backup at $OUT"
  echo "Backup written and verified: $OUT (fingerprint $PUB)"
  echo "Now download it OUT of the Codespace: Explorer > right-click the file > Download, and keep it with the passphrase in your password manager."
elif [ "$CMD" = restore ]; then
  F=${2:-$HOME/results-key-backup.p8}; [ -f "$F" ] || die "no file at $F"
  [ ! -e "$PRIV" ] || die "$PRIV already exists: not touching it"
  mkdir -p "$(dirname "$PRIV")"; TMP="$PRIV.partial.$$"; trap 'rm -f "$TMP"' EXIT
  oldpass; export BK_PASS
  openssl pkey -in "$F" -passin env:BK_PASS -out "$TMP" 2>/dev/null || { unset BK_PASS; die "wrong passphrase or damaged backup"; }
  unset BK_PASS
  [ "$(openssl pkey -in "$TMP" -pubout -outform DER 2>/dev/null | pubfp)" = "$PUB" ] || die "this backup is not the key of results_public.pem: nothing was restored"
  chmod 600 "$TMP"; mv -n "$TMP" "$PRIV"; [ ! -e "$TMP" ] || die "could not place the key"
  echo "Restored $PRIV (matches the published key $PUB)"
else
  F=${2:-$HOME/results-key-backup.p8}; [ -f "$F" ] || die "no file at $F"
  oldpass; export BK_PASS
  R=$(openssl pkey -in "$F" -passin env:BK_PASS -pubout -outform DER 2>/dev/null | pubfp) || true; unset BK_PASS
  [ "$R" = "$PUB" ] && echo "OK: the backup restores to the published key ($PUB)" || die "this backup does NOT match the published key"
fi
