# Closing out a fork: checks, key backup, real run

This page covers the two scripts that take a fork from "set up" to "verified end to end". Both
run on **your** machine (a Codespace works) and never print, upload, replace or delete a key or a secret.

## One command

```bash
git pull --ff-only && bash scripts/closeout.sh
```

`closeout.sh` creates the encrypted offsite key backup itself the first time (it asks the backup passphrase once, hidden, twice to confirm) and asks for the Claude token only if the secret is missing.

**Token pasted in your editor instead.** If pasting into the terminal does nothing, `bash scripts/token_editor.sh` opens a private temp file (`~/.cltoken.XXXXXX`, mode 600, outside the repository) in your editor. The token is stored in the `CLAUDE_CODE_OAUTH_TOKEN` secret only if that secret is missing (`closeout.sh` never replaces one), the file is deleted (also on failure or a signal; only that exact file), and then `closeout.sh` starts the real agents. The token is never printed or put on a command line.

**Passphrase typed in your editor instead (one command).** `bash scripts/closeout_editor.sh` creates a private temp file `~/.bkpass.XXXXXX` (mode 600, outside the repository), opens it in your editor, makes and **verifies** the key backup (an existing backup is verified instead), deletes the temp file (also on failure, Ctrl+C, TERM or HUP; only that exact file, never another), and only then runs `closeout.sh`. The agents never start unless the backup verified. The passphrase is never printed or put on a command line. A `kill -9` cannot be caught: delete `~/.bkpass.*` by hand if that ever happens.

**If the terminal swallows hidden input.** Both prompts read from the terminal itself (`/dev/tty`) and print how many characters arrived (never which). If that still fails, put the value in a file you create in your editor (outside the repository), `chmod 600` it, and pass it: `BK_PASS_FILE=<file> bash scripts/closeout.sh` for the backup passphrase and `CLAUDE_TOKEN_FILE=<file>` for the token. Both refuse a file that is not mode 600. Delete those files afterwards.

`scripts/closeout.sh` (`--check` stops before any run):

1. `main` is clean and equals `origin/main`.
2. Your private key (`~/.mobile-agent-testers/<owner>_<repo>.pem`) matches the committed `results_public.pem` (only fingerprints of the **public** key are shown) and an OAEP encrypt/decrypt round trip works.
3. A verified, copy-only backup is kept in `~/.mobile-agent-testers/backup/`.
4. Secret **names** are listed. `ARTIFACT_PASSPHRASE` must exist. If `ANTHROPIC_API_KEY` exists it stops (paid API) unless you set `ALLOW_API_KEY=1`.
5. If `CLAUDE_CODE_OAUTH_TOKEN` is missing it asks for the token once, hidden (create it with `claude setup-token`, it uses your subscription), trims it, checks the `sk-ant-oat` prefix and stores it with `gh secret set` from stdin.
6. Only then it dispatches `agent-testers.yml` (one Android persona `malik`, one iOS persona `clara`, `map=none`, so the agents use the model), waits, runs `scripts/collect.sh`, and prints `RESULT: ...`. It exits non-zero unless the run concluded `success` and both `agent-output.json` files exist.

A Codespace can be deleted, and then the key is gone. Keep a copy elsewhere:

## Offsite key backup

```bash
bash scripts/key_backup.sh export     # ~/results-key-backup.p8, PKCS#8 AES-256, passphrase asked hidden twice
bash scripts/key_backup.sh verify     # does the file restore to the published key?
bash scripts/key_backup.sh restore    # recreates the key file ONLY if it is missing
```

`export` writes aside and moves the file into place only after it restores to the published key; it never overwrites a file, never writes inside the repository, and only reads the original key. Download the `.p8` from the file explorer and keep it with its passphrase in a password manager. It is a private key: do not commit or share it.

Restoring on a new machine: clone the fork, put the `.p8` in your home folder, run `bash scripts/key_backup.sh restore`, then `bash scripts/collect.sh <run id>` works as before.

## What is verified, and what is not

Verified (CI and offline tests, no real key or secret): `tests/test_closeout.py` and `tests/test_key_backup.py` (key mismatch, missing key, paid key refused, token prompt on a real pseudo-terminal, no overwrite, wrong passphrase, backup usable to decrypt, incomplete run exits 1).

Observed on GitHub Actions: the Android agent job with `map=robot` (no model) passes and its encrypted artifact uploads (run 49287112339); the iOS build passes on `macos-15-intel`.

**Not yet proven**: an Android and an iOS agent run with the model, and decrypting a real result with the real key. That needs the subscription token, which only you can create. Until `closeout.sh` prints `RESULT: Android and iOS agents produced decrypted results`, treat the real agent run as untested.

## Known limit

Expo SDK 58 for the demo app (pull request #7) does not build for iOS on Xcode 26.3 (`expo-modules-jsi` 58.0.24, Swift 6 data race error). The demo app on `main` is unaffected.
