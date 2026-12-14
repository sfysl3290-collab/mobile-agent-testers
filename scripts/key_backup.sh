#!/usr/bin/env bash
# Make a passphrase-protected copy of your results private key that is safe to take OUT of this
# machine (a Codespace can be deleted, and then the key is gone for good).
#   bash scripts/key_backup.sh export   writes ~/results-key-backup.p8 (encrypted), verifies it
#   bash scripts/key_backup.sh verify [file]   checks a backup restores to the published key
#   bash scripts/key_backup.sh restore [file]   recreates the key file ONLY if it is missing (never overwrites)
# The original key is only read. The backup is encrypted (PKCS#8, AES-256), is never inside the
# repo, and the passphrase is asked hidden: it is not stored anywhere, keep it in a password manager.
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
pubfp() { openssl dgst -sha256 -r | cut -c1-16; }
PUB=$(openssl pkey -pubin -in "$ROOT/results_public.pem" -outform DER 2>/dev/null | pubfp)
if [ "$CMD" = export ]; then
  [ -f "$PRIV" ] || die "private key not found at $PRIV"
  [ ! -e "$OUT" ] || die "$OUT already exists: not overwriting (move it or pass another path)"
  [ "$(openssl pkey -in "$PRIV" -pubout -outform DER 2>/dev/null | pubfp)" = "$PUB" ] || die "the key does not match results_public.pem"
  read -rsp "New backup passphrase (min 12 chars): " P1; echo; read -rsp "Repeat it: " P2; echo
  [ "$P1" = "$P2" ] && [ "${#P1}" -ge 12 ] || { unset P1 P2; die "passphrases differ or are too short"; }
  export BK_PASS="$P1"; unset P1 P2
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
  read -rsp "Backup passphrase: " BK_PASS; echo; export BK_PASS
  openssl pkey -in "$F" -passin env:BK_PASS -out "$TMP" 2>/dev/null || { unset BK_PASS; die "wrong passphrase or damaged backup"; }
  unset BK_PASS
  [ "$(openssl pkey -in "$TMP" -pubout -outform DER 2>/dev/null | pubfp)" = "$PUB" ] || die "this backup is not the key of results_public.pem: nothing was restored"
  chmod 600 "$TMP"; mv -n "$TMP" "$PRIV"; [ ! -e "$TMP" ] || die "could not place the key"
  echo "Restored $PRIV (matches the published key $PUB)"
else
  F=${2:-$HOME/results-key-backup.p8}; [ -f "$F" ] || die "no file at $F"
  read -rsp "Backup passphrase: " BK_PASS; echo; export BK_PASS
  R=$(openssl pkey -in "$F" -passin env:BK_PASS -pubout -outform DER 2>/dev/null | pubfp) || true; unset BK_PASS
  [ "$R" = "$PUB" ] && echo "OK: the backup restores to the published key ($PUB)" || die "this backup does NOT match the published key"
fi
