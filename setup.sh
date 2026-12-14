#!/usr/bin/env bash
# One-time setup of a testers repo (run it from the repo you created from this template):
#  1. creates the key pair that encrypts results (private half stays on this machine)
#  2. sets the ARTIFACT_PASSPHRASE secret (only if it does not exist yet)
#  3. asks for your Claude token (subscription) or API key and stores it as a secret (only if none exists)
#  4. commits and pushes the public key (only that file, only to the default branch)
#
# Safety rules, in the order they are enforced:
#  - nothing is written before the target repository is confirmed and every read has succeeded;
#  - a failed read of the existing secrets stops the script (it never means "no secrets");
#  - an existing secret or private key is never replaced; a repo that already publishes a results
#    key we do not hold the private half of is never overwritten (that would orphan its results);
#  - the private key stays under ~/.mobile-agent-testers (mode 600, folder 700), never in the repo;
#  - secrets travel only through stdin and hidden prompts: no argv, no logs, no xtrace.
set -euo pipefail
umask 077
ulimit -c 0 2>/dev/null || true
case $- in *x*) echo "Refusing to run with xtrace (set -x / bash -x): it would print secrets." >&2; exit 1 ;; esac

TEMPLATE_REPO=pierridotite/mobile-agent-testers
TEMPLATE_KEY_SHA=3852fd09efc2d4fca26e8154e0595b241b82b850ddcc78bbee2961b03fb3a551
TMPD=""
VALUE=""
trap 'VALUE=""; [ -n "$TMPD" ] && rm -rf "$TMPD"' EXIT
die() { echo "ERROR: $*" >&2; exit 1; }
lower() { printf '%s' "$1" | tr '[:upper:]' '[:lower:]'; }
sha_of() { openssl dgst -sha256 | awk '{print $NF}'; }   # hash of stdin; openssl only: works on macOS too

command -v gh >/dev/null || die "Install the GitHub CLI first: https://cli.github.com"
command -v openssl >/dev/null || die "openssl is required"
command -v git >/dev/null || die "git is required"
gh auth status >/dev/null 2>&1 || die "Run: gh auth login"
git rev-parse --is-inside-work-tree >/dev/null 2>&1 || die "Run this from inside your clone of the testers repo"
ROOT=$(git rev-parse --show-toplevel)
cd "$ROOT"

# ---- 1. which repository? gh and origin must agree, and never the upstream template ----------
REPO=$(gh repo view --json nameWithOwner -q .nameWithOwner) || die "gh cannot resolve this repository"
ORIGIN_URL=$(git config --get remote.origin.url 2>/dev/null) || die "this clone has no 'origin' remote"   # as configured: 'git remote get-url' would apply insteadOf rewrites
ORIGIN_REPO=$(printf '%s' "$ORIGIN_URL" | sed -E 's#^(https?://[^/]+/|git@[^:]+:|ssh://git@[^/]+/)##; s#\.git$##')
[ "$(lower "$REPO")" = "$(lower "$ORIGIN_REPO")" ] ||
  die "gh targets '$REPO' but origin is '$ORIGIN_REPO'. Run 'gh repo set-default $ORIGIN_REPO' and retry."
[ "$(lower "$REPO")" != "$(lower "$TEMPLATE_REPO")" ] ||
  die "this is the upstream template ($TEMPLATE_REPO), not your own repo. Create yours with 'Use this template' and clone it."
BRANCH=$(git symbolic-ref --short HEAD 2>/dev/null) || die "detached HEAD: check out your default branch"
DEFAULT_BRANCH=$(gh repo view --json defaultBranchRef -q .defaultBranchRef.name) || die "cannot read the default branch"
[ "$BRANCH" = "$DEFAULT_BRANCH" ] ||
  die "you are on '$BRANCH', but the default branch is '$DEFAULT_BRANCH'. Switch to it: the workflows run from there."
git diff --cached --quiet || die "files are already staged in this clone. Commit or unstage them first (git restore --staged .)."
UP=$(git rev-parse --abbrev-ref --symbolic-full-name '@{u}' 2>/dev/null) || die "'$BRANCH' has no upstream branch"
[ "$UP" = "origin/$BRANCH" ] || die "'$BRANCH' tracks '$UP', expected 'origin/$BRANCH'"
[ "$(git rev-list --count '@{u}..HEAD')" = 0 ] ||
  die "this clone has commits that are not pushed yet; the push at the end would publish them. Push or reset them first."

# ---- 2. read everything we need BEFORE any write (fail closed) --------------------------------
SECRETS=$(gh secret list -R "$REPO" -L 1000 --json name -q '.[].name' 2>&1) ||
  die "could not read the existing secrets of $REPO (${SECRETS%%$'\n'*}). Nothing was changed. Needs repo admin access: check 'gh auth status' and retry."
has_secret() { printf '%s\n' "$SECRETS" | grep -qx "$1"; }

KEYDIR="$HOME/.mobile-agent-testers"
PRIV="$KEYDIR/${REPO//\//_}.pem"
case "$PRIV" in "$ROOT"/*) die "the private key path ($PRIV) is inside the repo: refusing" ;; esac
COMMITTED_SHA=""
if git cat-file -e HEAD:results_public.pem 2>/dev/null; then COMMITTED_SHA=$(git show HEAD:results_public.pem | sha_of); fi

# ---- 3. plan and explicit confirmation of the target -------------------------------------------
echo "Setting up agent testers for $REPO (branch $BRANCH)"
if [ "$(gh repo view -R "$REPO" --json visibility -q .visibility 2>/dev/null)" = PRIVATE ]; then
  echo "Note: $REPO is private. GitHub's runners are only free for public repos: here each macOS minute counts ten times against your Actions minutes."
fi
echo "Plan (secret names only, values are never shown):"
if [ -f "$PRIV" ]; then echo "  private key        : exists, kept ($PRIV)"; else echo "  private key        : will be created ($PRIV)"; fi
if has_secret ARTIFACT_PASSPHRASE; then echo "  ARTIFACT_PASSPHRASE: exists, kept"; else echo "  ARTIFACT_PASSPHRASE: will be set"; fi
if has_secret CLAUDE_CODE_OAUTH_TOKEN || has_secret ANTHROPIC_API_KEY; then echo "  Claude credential  : exists, kept"; else echo "  Claude credential  : will be asked and set"; fi
if [ "${CONFIRM_REPO:-}" != "$REPO" ]; then
  read -rp "Type the repository name ($REPO) to continue: " ANS
  [ "$ANS" = "$REPO" ] || die "repository not confirmed: nothing was changed"
fi

# ---- 4. the key pair: never replace, never orphan existing results -----------------------------
TMPD=$(mktemp -d)
mkdir -p "$KEYDIR"; chmod 700 "$KEYDIR"
NEW_KEY=""
if [ -e "$PRIV" ]; then
  [ -f "$PRIV" ] || die "$PRIV exists but is not a file: not touching it"
  chmod 600 "$PRIV"
  openssl pkey -in "$PRIV" -noout 2>/dev/null || die "$PRIV exists but is not a readable private key: not replacing it. Restore your backup."
else
  if [ -n "$COMMITTED_SHA" ] && [ "$COMMITTED_SHA" != "$TEMPLATE_KEY_SHA" ] && [ "${ROTATE_KEY:-}" != "I-UNDERSTAND-OLD-RESULTS-WILL-BE-LOST" ]; then
    die "$REPO already publishes its own results key, but this machine has no private key for it ($PRIV). A new key would make every earlier encrypted result impossible to decrypt. Restore the private key to that path. To rotate on purpose: ROTATE_KEY=I-UNDERSTAND-OLD-RESULTS-WILL-BE-LOST ./setup.sh"
  fi
  NEWK=$(mktemp "$KEYDIR/.new.XXXXXX")
  openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:4096 -out "$NEWK" || { rm -f "$NEWK"; die "key generation failed"; }
  [ ! -e "$PRIV" ] || { rm -f "$NEWK"; die "$PRIV appeared meanwhile: not replacing it"; }
  mv "$NEWK" "$PRIV"; chmod 600 "$PRIV"
  NEW_KEY=1
  echo "Private key created: $PRIV (mode 600). It never leaves this machine and is never committed."
fi
openssl pkey -in "$PRIV" -pubout -out "$TMPD/pub.pem" || die "cannot derive the public key"
PUB_SHA=$(sha_of < "$TMPD/pub.pem")
# prove the pair really works the way scripts/collect.sh uses it (RSA-OAEP) before anything is published
CHECK=$(openssl rand -hex 16)
printf '%s' "$CHECK" | openssl pkeyutl -encrypt -pubin -inkey "$TMPD/pub.pem" -pkeyopt rsa_padding_mode:oaep -out "$TMPD/c.bin" 2>/dev/null &&
  [ "$(openssl pkeyutl -decrypt -inkey "$PRIV" -pkeyopt rsa_padding_mode:oaep -in "$TMPD/c.bin" 2>/dev/null)" = "$CHECK" ] ||
  die "the key pair failed an encrypt/decrypt self-test: not publishing anything"
if [ -n "$COMMITTED_SHA" ] && [ "$COMMITTED_SHA" != "$TEMPLATE_KEY_SHA" ] && [ "$COMMITTED_SHA" != "$PUB_SHA" ]; then
  die "the public key in the repo does not match your private key ($PRIV): not overwriting it. Restore the right private key, or rotate on purpose with ROTATE_KEY=I-UNDERSTAND-OLD-RESULTS-WILL-BE-LOST."
fi
if [ -n "$NEW_KEY" ]; then
  echo "Fingerprint of the new public key: $PUB_SHA"
  [ -z "${CODESPACES:-}" ] || echo "WARNING: this is a Codespace. Deleting the Codespace deletes this key and your results become unreadable."
  echo "Back the private key up NOW (password manager or encrypted drive). Without it, results cannot be decrypted."
  read -rp "Type 'yes' once the private key is backed up: " ANS
  [ "$ANS" = yes ] || die "backup not confirmed. The key stays at $PRIV; run this script again after backing it up (nothing was published)."
fi

# ---- 5. secrets: set only what is absent, always bound to the confirmed repo ------------------
if has_secret ARTIFACT_PASSPHRASE; then
  echo "Secret ARTIFACT_PASSPHRASE already exists: kept"
else
  PASS=$(openssl rand -hex 32) && [ "${#PASS}" = 64 ] || die "could not generate the passphrase"
  printf '%s' "$PASS" | gh secret set ARTIFACT_PASSPHRASE -R "$REPO"
  PASS=""
  echo "Secret ARTIFACT_PASSPHRASE set"
fi
if has_secret CLAUDE_CODE_OAUTH_TOKEN || has_secret ANTHROPIC_API_KEY; then
  echo "A Claude credential already exists: kept"
else
  echo
  echo "Claude access. Either:"
  echo "  1) a Claude Pro/Max subscription: run 'claude setup-token' in another terminal and paste the token"
  echo "  2) an Anthropic API key (pay per token)"
  CHOICE=""
  while [ "$CHOICE" != 1 ] && [ "$CHOICE" != 2 ]; do read -rp "Choose 1 or 2: " CHOICE; done
  if [ "$CHOICE" = 1 ]; then
    NAME=CLAUDE_CODE_OAUTH_TOKEN PREFIX=sk-ant-oat KIND="token from claude setup-token"
    command -v claude >/dev/null || echo "Claude Code is not installed here: npm install -g @anthropic-ai/claude-code, then claude setup-token"
  else
    NAME=ANTHROPIC_API_KEY PREFIX=sk-ant-api KIND="Anthropic API key"
    command -v curl >/dev/null || die "curl is required to check an API key before saving it"
  fi
  TRIES=0
  while :; do
    TRIES=$((TRIES + 1)); [ "$TRIES" -le 3 ] || die "no valid credential after 3 tries: nothing was saved"
    read -rsp "Paste it (hidden): " VALUE; echo
    VALUE=$(printf '%s' "$VALUE" | tr -d '[:space:]')
    if [ -z "$VALUE" ]; then echo "Nothing pasted, try again."; continue; fi
    if ! printf '%s' "$VALUE" | grep -Eq "^${PREFIX}[0-9A-Za-z_-]{20,}\$"; then
      echo "That does not look like a $KIND (expected $PREFIX... with letters, digits, - or _ only). Not saved."; continue
    fi
    if [ "$CHOICE" = 2 ]; then
      # free endpoint, no tokens used; the key goes through stdin, not the command line
      STATUS=$(printf 'x-api-key: %s\nanthropic-version: 2023-06-01\n' "$VALUE" |
        curl -s -m 15 -o /dev/null -w '%{http_code}' -H @- https://api.anthropic.com/v1/models || true)
      case "$STATUS" in
        200) echo "Key checked with Anthropic." ;;
        401|403) echo "Anthropic refused this key ($STATUS): paste another one."; continue ;;
        *) echo "Could not verify the key with Anthropic (HTTP ${STATUS:-none}): not saved. Check your network and retry."; continue ;;
      esac
    else
      echo "Note: a subscription token cannot be checked for free; a wrong one shows up as an error in the first run."
    fi
    break
  done
  printf '%s' "$VALUE" | gh secret set "$NAME" -R "$REPO"
  VALUE=""
  echo "Secret $NAME set"
fi

# ---- 6. publish the public key: that one file, to the default branch, after a last confirmation
if [ -z "$COMMITTED_SHA" ] || [ "$COMMITTED_SHA" = "$TEMPLATE_KEY_SHA" ]; then
  grep -q 'BEGIN PUBLIC KEY' "$TMPD/pub.pem" && ! grep -q 'PRIVATE' "$TMPD/pub.pem" || die "refusing to publish: that file is not a public key"
  git diff --cached --quiet || die "files got staged meanwhile: aborting before the commit"
  read -rp "Commit ONLY results_public.pem and push it to origin/$BRANCH? Type 'yes': " ANS
  [ "$ANS" = yes ] || die "not committed. Your secrets are set; run this script again to publish the key."
  cp "$TMPD/pub.pem" results_public.pem
  git add -- results_public.pem
  git commit -q -m "Add results public key" -- results_public.pem
  git push -q origin "HEAD:refs/heads/$BRANCH" || die "push failed. The commit is local only: fix access and run 'git push origin $BRANCH'."
  echo "Public key committed and pushed"
else
  echo "The repo already publishes the matching public key: nothing to commit"
fi
cat <<MSG

Done. Run the demo (2 Android + 2 iOS testers on the demo app, about 20 min):
  gh workflow run agent-testers.yml
Follow it:
  gh run watch
Then download and decrypt the reports:
  bash scripts/collect.sh \$(gh run list --workflow agent-testers.yml -L 1 --json databaseId -q '.[0].databaseId')
MSG
