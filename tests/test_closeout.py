"""Offline tests for scripts/closeout.sh: gh is a stub, HOME is a temp folder, keys are throwaway."""
import os
import pty
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "closeout.sh")
REPO = "me/fork"
GH = r"""#!/usr/bin/env bash
echo "gh $*" >> "$STUB_DIR/calls.log"
case "$1 $2" in
  "auth status") exit 0 ;;
  "repo view") echo "$GH_REPO" ;;
  "secret list") if [ -n "${GH_STUB_BAD_ENV:-}" ] && [ -n "${GITHUB_TOKEN:-}${GH_TOKEN:-}" ]; then echo "HTTP 403: Resource not accessible by integration" >&2; exit 1; fi
    if [ -n "${GH_STUB_NO_LOGIN:-}" ]; then echo "To get started with GitHub CLI, please run:  gh auth login" >&2; exit 1; fi
    { printf '%s\n' "${GH_SECRETS:-}" | tr ',' '\n'; cat "$STUB_DIR/sets.log" 2>/dev/null; } | sed 's/$/\t2026-01-01/' ;;
  "secret set") cat > "$STUB_DIR/secret.$3"; GH_SECRETS="$GH_SECRETS,$3"; echo "$3" >> "$STUB_DIR/sets.log" ;;
  "workflow run") echo "dispatch $*" >> "$STUB_DIR/dispatch.log" ;;
  "run list") echo 4242 ;;
  "run watch") exit 0 ;;
  "run view") case "$*" in *conclusion*) echo "${RUN_CONCLUSION:-success}" ;; *) echo "  success	android (malik)"; echo "  success	ios (clara)" ;; esac ;;
  *) echo "unexpected gh call: $*" >&2; exit 2 ;;
esac
"""
COLLECT = """#!/usr/bin/env bash
for p in a b; do mkdir -p "runs/$1/$p/results"
  if [ -n "$STUB_AGENT_FAIL" ]; then echo '{"type":"result","is_error":true,"num_turns":0,"result":"auth"}' > "runs/$1/$p/results/agent-output.json"
  else echo '{"type":"result","subtype":"success","is_error":false,"num_turns":7,"result":"ok"}' > "runs/$1/$p/results/agent-output.json"; fi
done
"""


def slurp(p):
    with open(p) as f:
        return f.read()


def sh(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


class Closeout(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t, True)
        self.home = os.path.join(self.t, "home"); self.stub = os.path.join(self.t, "stub")
        self.repo = os.path.join(self.t, "repo"); bare = os.path.join(self.t, "bare.git")
        for d in (self.home, self.stub, self.repo, os.path.join(self.home, ".mobile-agent-testers")):
            os.makedirs(d, exist_ok=True)
        self.priv = os.path.join(self.home, ".mobile-agent-testers", "me_fork.pem")
        sh(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", self.priv])
        pub = sh(["openssl", "pkey", "-in", self.priv, "-pubout"]).stdout
        with open(os.path.join(self.repo, "results_public.pem"), "w") as f:
            f.write(pub)
        os.makedirs(os.path.join(self.repo, "scripts"))
        shutil.copy(SCRIPT, os.path.join(self.repo, "scripts", "closeout.sh"))
        with open(os.path.join(self.repo, "scripts", "collect.sh"), "w") as f:
            f.write(COLLECT)
        with open(os.path.join(self.stub, "gh"), "w") as f:
            f.write(GH)
        os.chmod(os.path.join(self.stub, "gh"), 0o755)
        g = lambda *a: sh(["git", "-C", self.repo, "-c", "user.email=t@t", "-c", "user.name=t"] + list(a))
        sh(["git", "init", "-q", "--bare", bare]); g("init", "-q", "-b", "main"); g("add", "-A"); g("commit", "-qm", "x")
        g("remote", "add", "origin", bare); g("push", "-q", "-u", "origin", "main")
        self.g = g

    def run_script(self, *args, secrets="ARTIFACT_PASSPHRASE,CLAUDE_CODE_OAUTH_TOKEN", stdin=subprocess.DEVNULL, **extra):
        env = dict(os.environ, HOME=self.home, STUB_DIR=self.stub, GH_REPO=REPO, GH_SECRETS=secrets,
                   PATH=self.stub + ":" + os.environ["PATH"], MAT_PROMPT_STDIN="1", SKIP_OFFSITE="1", **extra)
        return subprocess.run(["bash", "scripts/closeout.sh", *args], cwd=self.repo, env=env,
                              capture_output=True, text=True, stdin=stdin)

    def test_check_ok_backs_up_and_leaks_nothing(self):
        before = slurp(self.priv)
        r = self.run_script("--check")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(slurp(self.priv), before)
        bk = os.path.join(self.home, ".mobile-agent-testers", "backup")
        self.assertEqual(len(os.listdir(bk)), 1)
        self.assertNotIn("PRIVATE KEY", r.stdout + r.stderr)
        self.assertEqual(self.run_script("--check").returncode, 0)  # idempotent, still one backup
        self.assertEqual(len(os.listdir(bk)), 1)

    def test_key_mismatch_stops(self):
        sh(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", self.priv])
        r = self.run_script("--check")
        self.assertNotEqual(r.returncode, 0); self.assertIn("does not match", r.stderr)

    def test_missing_key_creates_nothing(self):
        os.remove(self.priv)
        r = self.run_script("--check")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(self.priv))

    def test_paid_api_key_refused(self):
        r = self.run_script("--check", secrets="ARTIFACT_PASSPHRASE,CLAUDE_CODE_OAUTH_TOKEN,ANTHROPIC_API_KEY")
        self.assertNotEqual(r.returncode, 0); self.assertIn("paid API", r.stderr)

    def test_missing_token_without_terminal_sets_nothing(self):
        r = self.run_script("--check", secrets="ARTIFACT_PASSPHRASE")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.stub, "sets.log")))

    def test_dirty_clone_refused(self):
        with open(os.path.join(self.repo, "results_public.pem"), "a") as f:
            f.write("\n")
        self.assertNotEqual(self.run_script("--check").returncode, 0)

    def ask_token(self, token):
        """Run --check with a real pseudo-terminal, typing the token at the hidden prompt."""
        master, slave = pty.openpty()
        env = dict(os.environ, HOME=self.home, STUB_DIR=self.stub, GH_REPO=REPO, GH_SECRETS="ARTIFACT_PASSPHRASE",
                   PATH=self.stub + ":" + os.environ["PATH"], MAT_PROMPT_STDIN="1", SKIP_OFFSITE="1")
        p = subprocess.Popen(["bash", "scripts/closeout.sh", "--check"], cwd=self.repo, env=env, stdin=slave,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        os.close(slave)
        import time
        time.sleep(1.5)
        os.write(master, (token + "\n").encode())
        out, err = p.communicate(timeout=30)
        os.close(master)
        return p.returncode, out + err

    def test_token_prompt_stores_trimmed_and_never_echoes(self):
        tok = "sk-ant-oat01-" + "Z" * 40
        rc, out = self.ask_token("  " + tok + "  ")
        self.assertEqual(rc, 0, out)
        self.assertEqual(slurp(os.path.join(self.stub, "secret.CLAUDE_CODE_OAUTH_TOKEN")), tok)
        self.assertNotIn(tok, out)

    def test_token_file_mode(self):
        tok = "sk-ant-oat01-" + "Q" * 40
        tf = os.path.join(self.t, "tf")
        with open(tf, "w") as f:
            f.write(tok + "\n")
        os.chmod(tf, 0o644)
        self.assertNotEqual(self.run_script("--check", secrets="ARTIFACT_PASSPHRASE", CLAUDE_TOKEN_FILE=tf).returncode, 0)
        os.chmod(tf, 0o600)
        r = self.run_script("--check", secrets="ARTIFACT_PASSPHRASE", CLAUDE_TOKEN_FILE=tf)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(slurp(os.path.join(self.stub, "secret.CLAUDE_CODE_OAUTH_TOKEN")), tok)
        self.assertNotIn(tok, r.stdout + r.stderr)

    def test_creates_offsite_backup_once_via_key_backup(self):
        shutil.copy(os.path.join(ROOT, "scripts", "key_backup.sh"), os.path.join(self.repo, "scripts"))
        self.g("add", "-A"); self.g("commit", "-qm", "kb"); self.g("push", "-q")
        PASS = "correct horse battery"
        env = dict(os.environ, HOME=self.home, STUB_DIR=self.stub, GH_REPO=REPO,
                   GH_SECRETS="ARTIFACT_PASSPHRASE,CLAUDE_CODE_OAUTH_TOKEN", PATH=self.stub + ":" + os.environ["PATH"],
                   MAT_PROMPT_STDIN="1")
        r = subprocess.run(["bash", "scripts/closeout.sh", "--check"], cwd=self.repo, env=env, input=f"{PASS}\n{PASS}\n",
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.home, "results-key-backup.p8")))
        self.assertNotIn(PASS, r.stdout + r.stderr)
        # second run: a backup exists, nothing is asked
        r = subprocess.run(["bash", "scripts/closeout.sh", "--check"], cwd=self.repo, env=env, input="",
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("No offsite key backup yet", r.stdout)

    def test_bad_token_is_not_stored(self):
        rc, out = self.ask_token("sk-ant-api03-" + "Y" * 40)
        self.assertNotEqual(rc, 0)
        self.assertFalse(os.path.exists(os.path.join(self.stub, "sets.log")))

    def test_limited_environment_token_falls_back_to_the_stored_login(self):
        r = self.run_script("--check", GITHUB_TOKEN="ghu_limitedcodespacetoken", GH_STUB_BAD_ENV="1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("using the stored gh login", r.stdout)
        self.assertNotIn("ghu_limitedcodespacetoken", r.stdout + r.stderr)

    def test_no_working_login_fails_closed_with_the_gh_message_and_sets_nothing(self):
        r = self.run_script("--check", GITHUB_TOKEN="ghu_x", GH_STUB_BAD_ENV="1", GH_STUB_NO_LOGIN="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("cannot list secrets", r.stderr)
        self.assertIn("gh auth login", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.stub, "sets.log")))

    def test_incomplete_run_exits_nonzero(self):
        r = self.run_script(RUN_CONCLUSION="failure")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("NOT complete", r.stdout)

    def test_green_run_with_failed_agents_is_not_success(self):
        # the workflow stays green when the agent fails (no credential): the output file alone must not count
        r = self.run_script(STUB_AGENT_FAIL="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("NOT complete", r.stdout)
        self.assertIn("agent did not finish with a model result", r.stdout)
        self.assertNotIn("RESULT: Android and iOS agents produced", r.stdout)

    def test_full_run_dispatches_and_verifies(self):
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        d = slurp(os.path.join(self.stub, "dispatch.log"))
        self.assertIn("android_personas=malik", d); self.assertIn("ios_personas=clara", d)
        self.assertIn("RESULT: Android and iOS agents produced decrypted results", r.stdout)


if __name__ == "__main__":
    unittest.main()
