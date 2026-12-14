#!/usr/bin/env bash
# One command to close the project on YOUR machine (Codespace): checks, backs up your key, stores
# your Claude token if missing, runs the real Android + iOS agents, collects and verifies results.
#   bash scripts/closeout.sh            everything
#   bash scripts/closeout.sh --check    checks, key backup and credential only (no run)
# Never prints a secret or key, never replaces or deletes one, never uses a paid API key.
set -euo pipefail
umask 077
case $- in *x*) echo "ERROR: refusing to run with xtrace (it would print secrets)" >&2; exit 1 ;; esac
die() { echo "ERROR: $*" >&2; exit 1; }
ok()  { echo "  ok  $*"; }
MODE=${1:-all}; case "$MODE" in all|--check) ;; *) die "usage: bash scripts/closeout.sh [--check]" ;; esac
for c in gh openssl git python3; do command -v "$c" >/dev/null || die "$c is not installed"; done
gh auth status >/dev/null 2>&1 || die "gh is not logged in (run: gh auth login)"
REPO=$(gh repo view --json nameWithOwner -q .nameWithOwner)
[ "$REPO" != "pierridotite/mobile-agent-testers" ] || die "this is the upstream template, not your fork"
echo "Repository: $REPO"
ROOT=$(git rev-parse --show-toplevel); cd "$ROOT"

# 1. code state: main, clean, same as origin
[ "$(git rev-parse --abbrev-ref HEAD)" = main ] || die "not on main (git switch main)"
git diff --quiet && git diff --cached --quiet || die "uncommitted changes in this clone"
git fetch -q origin main
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] || die "main differs from origin/main (git pull --ff-only)"
ok "main is clean and equals origin/main"

# 2. private key matches the published public key (only fingerprints of PUBLIC data are shown)
KEYDIR="$HOME/.mobile-agent-testers"; PRIV="$KEYDIR/${REPO//\//_}.pem"
[ -f "$PRIV" ] || die "private key not found at $PRIV; restore your backup, nothing was created"
pubfp() { openssl dgst -sha256 -r | cut -c1-16; }
A=$(openssl pkey -in "$PRIV" -pubout -outform DER 2>/dev/null | pubfp) || die "private key unreadable"
B=$(openssl pkey -pubin -in results_public.pem -outform DER 2>/dev/null | pubfp) || die "results_public.pem unreadable"
[ -n "$A" ] && [ "$A" = "$B" ] || die "the private key does not match results_public.pem: stop, results could not be decrypted"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
head -c 32 /dev/urandom > "$T/p"
openssl pkeyutl -encrypt -pubin -inkey results_public.pem -pkeyopt rsa_padding_mode:oaep -in "$T/p" -out "$T/e"
openssl pkeyutl -decrypt -inkey "$PRIV" -pkeyopt rsa_padding_mode:oaep -in "$T/e" -out "$T/d"
cmp -s "$T/p" "$T/d" || die "encrypt/decrypt round trip failed"
ok "private key matches the published public key (fingerprint $A); OAEP round trip works"

# 3. backup (copy only: the original is never touched) and restore check
BK="$KEYDIR/backup"; mkdir -p "$BK"; chmod 700 "$BK"
BF="$BK/$(basename "$PRIV").$A"
[ -e "$BF" ] || { cp "$PRIV" "$BF.partial.$$" && chmod 600 "$BF.partial.$$" && mv -n "$BF.partial.$$" "$BF"; rm -f "$BF.partial.$$"; }
cmp -s "$PRIV" "$BF" || die "backup $BF differs from the key: left alone, investigate"
C=$(openssl pkey -in "$BF" -pubout -outform DER 2>/dev/null | pubfp)
[ "$C" = "$A" ] || die "backup does not restore to the same key"
ok "backup verified: $BF (same machine: for an offsite copy run bash scripts/key_backup.sh export)"

# 3b. offsite copy of the key (encrypted with a passphrase you choose; asked once, only if none exists yet)
if [ ! -e "$HOME/results-key-backup.p8" ] && [ "${SKIP_OFFSITE:-}" != 1 ]; then
  echo "No offsite key backup yet: creating one now."
  bash "$ROOT/scripts/key_backup.sh" export
fi

# 4. secrets: names only
# In a Codespace, GITHUB_TOKEN is a limited token that cannot read repository secrets. Probe, and if only
# that environment token is the problem, use the credentials stored by `gh auth login` instead.
probe() { "$@" secret list -R "$REPO" >/dev/null 2>"$T/gh.err"; }
if ! probe gh; then
  if [ -n "${GITHUB_TOKEN:-}${GH_TOKEN:-}" ] && probe env -u GITHUB_TOKEN -u GH_TOKEN gh; then
    echo "  note: the GITHUB_TOKEN/GH_TOKEN of this environment cannot list secrets; using the stored gh login instead"
    unset GITHUB_TOKEN GH_TOKEN
  else
    die "cannot list secrets (fail closed). gh said: $(head -c 300 "$T/gh.err" | tr '\n' ' ')
       Fix (an account step, once): unset GITHUB_TOKEN GH_TOKEN; gh auth login -h github.com -s repo -s workflow; then run this command again."
  fi
fi
SECRETS=$(gh secret list -R "$REPO" 2>/dev/null | cut -f1) || die "cannot list secrets (fail closed)"
has() { printf '%s\n' "$SECRETS" | grep -qx "$1"; }
has ARTIFACT_PASSPHRASE || die "ARTIFACT_PASSPHRASE is missing: run bash setup.sh first"
ok "ARTIFACT_PASSPHRASE exists"
if has ANTHROPIC_API_KEY && [ "${ALLOW_API_KEY:-}" != 1 ]; then die "ANTHROPIC_API_KEY is set: runs could bill a paid API. Remove it yourself, or set ALLOW_API_KEY=1"; fi
if ! has CLAUDE_CODE_OAUTH_TOKEN; then
  if [ -n "${CLAUDE_TOKEN_FILE:-}" ]; then
    [ -f "$CLAUDE_TOKEN_FILE" ] || die "CLAUDE_TOKEN_FILE is not a file"
    [ "$(stat -c %a "$CLAUDE_TOKEN_FILE" 2>/dev/null || stat -f %Lp "$CLAUDE_TOKEN_FILE")" = 600 ] || die "chmod 600 $CLAUDE_TOKEN_FILE first"
    TOKEN=$(head -n1 "$CLAUDE_TOKEN_FILE")
  else
    echo
    echo "THE ONE STEP: create your subscription token (run 'claude setup-token' wherever you can sign in),"
    echo "then paste it here. It is hidden and goes straight into the GitHub secret."
    echo "(If this terminal swallows hidden input: put the token in a file you create, chmod 600, and run: CLAUDE_TOKEN_FILE=<file> bash scripts/closeout.sh)"
    printf 'Token: ' >&2
    if [ "${MAT_PROMPT_STDIN:-}" != 1 ] && { : </dev/tty; } 2>/dev/null; then IFS= read -rs TOKEN </dev/tty || true; else IFS= read -rs TOKEN || true; fi
    printf '\n' >&2
    echo "  received ${#TOKEN} characters" >&2
  fi
  TOKEN=$(printf '%s' "$TOKEN" | tr -d '[:space:]')   # a pasted trailing space or newline must not end up in the secret
  case "$TOKEN" in sk-ant-oat*) ;; *) unset TOKEN; die "that does not look like a setup-token (sk-ant-oat...)" ;; esac
  [ "${#TOKEN}" -ge 40 ] || { unset TOKEN; die "token too short"; }
  printf '%s' "$TOKEN" | gh secret set CLAUDE_CODE_OAUTH_TOKEN -R "$REPO" >/dev/null; unset TOKEN
  gh secret list -R "$REPO" | cut -f1 | grep -qx CLAUDE_CODE_OAUTH_TOKEN || die "the secret was not stored"
fi
ok "CLAUDE_CODE_OAUTH_TOKEN exists"
[ "$MODE" = --check ] && { echo "Checks done: nothing was run."; exit 0; }

# 5. real run: one Android persona and one iOS persona, with the model (subscription token)
START=$(date -u +%Y-%m-%dT%H:%M:%SZ)
gh workflow run agent-testers.yml -R "$REPO" --ref main -f android_personas=malik -f ios_personas=clara -f map=none >/dev/null
RUN=""
for _ in $(seq 1 30); do
  RUN=$(gh run list -R "$REPO" --workflow agent-testers.yml --branch main --event workflow_dispatch -L 5 \
        --json databaseId,createdAt -q "[.[]|select(.createdAt>=\"$START\")]|sort_by(.createdAt)|reverse|.[0].databaseId // empty")
  [ -n "$RUN" ] && break; sleep 5
done
[ -n "$RUN" ] || die "the run did not appear"
echo "Run $RUN started: https://github.com/$REPO/actions/runs/$RUN"
gh run watch "$RUN" -R "$REPO" --interval 30 >/dev/null 2>&1 || true
echo "Jobs:"; gh run view "$RUN" -R "$REPO" --json jobs -q '.jobs[]|"  \(.conclusion)\t\(.name)"'

# 6. collect, decrypt, verify that the agents really ran
bash scripts/collect.sh "$RUN"
# An agent counts only if its output is a finished model result: is_error false and at least one turn.
# (The workflow keeps the job green when the agent fails, so the file alone proves nothing.)
N=0; BAD=0
for f in runs/"$RUN"/*/results/agent-output.json; do
  [ -f "$f" ] || continue
  if python3 -I - "$f" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1]))
except Exception:
    sys.exit(1)
sys.exit(0 if isinstance(d, dict) and d.get("is_error") is False and int(d.get("num_turns") or 0) >= 1 else 1)
PY
  then N=$((N+1)); else BAD=$((BAD+1)); echo "  agent did not finish with a model result: $f"; fi
done
echo "Agent outputs with a real model result: $N (failed or empty: $BAD)"
CONC=$(gh run view "$RUN" -R "$REPO" --json conclusion -q .conclusion)
if [ "$N" -ge 2 ] && [ "$CONC" = success ]; then echo "RESULT: Android and iOS agents produced decrypted results in runs/$RUN (run conclusion: success)"
else echo "RESULT: NOT complete (run conclusion: ${CONC:-unknown}, agent outputs: $N): see the jobs above and runs/$RUN"; exit 1; fi
