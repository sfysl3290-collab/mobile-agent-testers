"""setup.sh, offline: stand-ins for gh, git and curl, answers typed on stdin."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FAKE_GH = """#!/usr/bin/env bash
case "$*" in
  "auth status") exit 0 ;;
  "repo view --json nameWithOwner -q .nameWithOwner") echo "someone/testers" ;;
  "repo view --json defaultBranchRef -q .defaultBranchRef.name") echo "main" ;;
  "repo view -R someone/testers --json visibility -q .visibility") echo "$FAKE_VISIBILITY" ;;
  "secret list -R someone/testers --json name -q .[].name") echo "ARTIFACT_PASSPHRASE" ;;
  "secret set "*" -R someone/testers") cat > "$FAKE_SECRETS/$3" ;;
  *) echo "unexpected gh call: $*" >&2; exit 1 ;;
esac
"""
# a clean clone on main of someone/testers, no staged or unpushed work, and the public key
# already committed (it is the one derived from the test's own private key)
FAKE_GIT = """#!/usr/bin/env bash
case "$*" in
  "rev-parse --is-inside-work-tree") echo true ;;
  "rev-parse --show-toplevel") pwd ;;
  "config --get remote.origin.url") echo "https://github.com/someone/testers.git" ;;
  "symbolic-ref --short HEAD") echo main ;;
  "rev-parse --abbrev-ref --symbolic-full-name @{u}") echo origin/main ;;
  "rev-list --count @{u}..HEAD") echo 0 ;;
  "show HEAD:results_public.pem") openssl pkey -in "$HOME/.mobile-agent-testers/someone_testers.pem" -pubout ;;
  *) exit 0 ;;   # diff --cached --quiet, cat-file -e ...
esac
"""
# Anthropic answers 401 to a key containing "bad", 200 otherwise; logs its arguments
FAKE_CURL = """#!/usr/bin/env bash
echo "$*" >> "$FAKE_SECRETS/curl-args"
if grep -q bad; then printf 401; else printf 200; fi
"""


TOKEN = "sk-ant-oat01-" + "t" * 24
KEY_GOOD = "sk-ant-api03-" + "g" * 24
KEY_BAD = "sk-ant-api03-" + "bad" * 8


class Setup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = Path(tempfile.mkdtemp())
        keys = cls.home / ".mobile-agent-testers"
        keys.mkdir()
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                        "-out", str(keys / "someone_testers.pem")], check=True, capture_output=True)

    def run_setup(self, answers, visibility="PUBLIC"):
        work = Path(tempfile.mkdtemp())
        bin_dir, secrets = work / "bin", work / "secrets"
        bin_dir.mkdir()
        secrets.mkdir()
        for name, body in (("gh", FAKE_GH), ("git", FAKE_GIT), ("curl", FAKE_CURL)):
            (bin_dir / name).write_text(body)
            (bin_dir / name).chmod(0o755)
        shutil.copy(ROOT / "setup.sh", work / "setup.sh")
        env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(self.home),
               "FAKE_SECRETS": str(secrets), "FAKE_VISIBILITY": visibility,
               "CONFIRM_REPO": "someone/testers"}
        proc = subprocess.run(["bash", "setup.sh"], cwd=work, input=answers, capture_output=True,
                              text=True, env=env)
        return proc, secrets

    def test_subscription_token_after_a_wrong_choice_and_an_empty_paste(self):
        proc, secrets = self.run_setup("5\n1\n\n  " + TOKEN + " \n")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual((secrets / "CLAUDE_CODE_OAUTH_TOKEN").read_text(), TOKEN)
        self.assertIn("Nothing pasted", proc.stdout)
        self.assertNotIn("Warning", proc.stdout)
        self.assertFalse((secrets / "curl-args").exists())   # tokens are not checked online
        self.assertIn("about 20 min", proc.stdout)
        self.assertIn("gh run watch", proc.stdout)

    def test_api_key_refused_then_accepted_never_on_the_command_line(self):
        proc, secrets = self.run_setup("2\n" + KEY_BAD + "\n" + KEY_GOOD + "\n")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual((secrets / "ANTHROPIC_API_KEY").read_text(), KEY_GOOD)
        self.assertIn("Anthropic refused this key (401)", proc.stdout)
        self.assertIn("Key checked with Anthropic", proc.stdout)
        self.assertNotIn("sk-ant", (secrets / "curl-args").read_text())

    def test_rejects_an_unexpected_prefix_and_warns_about_a_private_repo(self):
        proc, secrets = self.run_setup("1\nsomething-else\n" + TOKEN + "\n", visibility="PRIVATE")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("does not look like", proc.stdout)
        self.assertIn("someone/testers is private", proc.stdout)
        self.assertEqual((secrets / "CLAUDE_CODE_OAUTH_TOKEN").read_text(), TOKEN)   # the bad one was never saved


class SetupPowerShell(unittest.TestCase):
    def setUp(self):
        self.script = (ROOT / "setup.ps1").read_text(encoding="utf-8")
        self.code_lines = [
            line.split("#", 1)[0].strip()
            for line in self.script.splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]

    def test_gh_secret_set_uses_stdin_never_command_line_body(self):
        secret_calls = [line for line in self.code_lines if re.search(r"\bgh\s+secret\s+set\b", line)]
        self.assertGreaterEqual(len(secret_calls), 2)
        targets = set()
        for line in secret_calls:
            self.assertIsNone(
                re.search(r"(?:^|\s)(?:--body|-b)(?:\s|=|$)", line),
                f"setup.ps1 passes a secret on gh's command line: {line}",
            )
            match = re.search(r"\|\s*gh\s+secret\s+set\s+(ARTIFACT_PASSPHRASE|\$name)(?:\s+-R\s+\$repo)?\s*$", line)
            self.assertIsNotNone(match, f"expected secret to be piped on stdin to gh secret set: {line}")
            targets.add(match.group(1))
        self.assertEqual(targets, {"ARTIFACT_PASSPHRASE", "$name"})

    def test_clears_plaintext_secret_variables_and_bstr(self):
        self.assertIn("Remove-Variable passphrase", self.script)
        self.assertIn("Remove-Variable plain", self.script)
        self.assertIn("ZeroFreeBSTR", self.script)


class SecretListFlags(unittest.TestCase):
    """`gh secret list` has no --limit/-L flag (it lists every secret): passing one makes
    setup stop with "unknown shorthand flag: 'L'" before doing anything."""

    def test_no_limit_flag_on_secret_list(self):
        for name in ("setup.sh", "setup.ps1"):
            for line in (ROOT / name).read_text(encoding="utf-8").splitlines():
                if "secret list" in line:
                    self.assertNotRegex(line, r"\s(-L|--limit)\b", f"{name}: {line.strip()}")


if __name__ == "__main__":
    unittest.main()
