"""Offline tests for scripts/token_editor.sh: stub editor and gh, throwaway key, temp HOME."""
import glob
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_closeout import COLLECT, GH  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN = "sk-ant-oat01-" + "T" * 40
EDITOR = r"""#!/usr/bin/env bash
case "${EDITOR_MODE:-good}" in
  good)  printf '  %s  \n' "$TOKEN_TO_WRITE" > "$1" ;;
  chmod) printf '%s\n' "$TOKEN_TO_WRITE" > "$1"; chmod 644 "$1" ;;
  empty) : > "$1" ;;
  hang)  printf '%s\n' "$TOKEN_TO_WRITE" > "$1"; touch "$MARK_DIR/editor-started"; exec sleep 60 ;;
esac
"""


def sh(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def slurp(p):
    with open(p) as f:
        return f.read()


class TokenEditor(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t, True)
        self.home, self.stub, self.repo, self.mark = (os.path.join(self.t, d) for d in ("home", "stub", "repo", "mark"))
        bare = os.path.join(self.t, "bare.git")
        for d in (self.stub, self.repo, self.mark, os.path.join(self.home, ".mobile-agent-testers"), os.path.join(self.repo, "scripts")):
            os.makedirs(d)
        priv = os.path.join(self.home, ".mobile-agent-testers", "me_fork.pem")
        sh(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", priv])
        with open(os.path.join(self.repo, "results_public.pem"), "w") as f:
            f.write(sh(["openssl", "pkey", "-in", priv, "-pubout"]).stdout)
        for name in ("closeout.sh", "token_editor.sh"):
            shutil.copy(os.path.join(ROOT, "scripts", name), os.path.join(self.repo, "scripts"))
        for path, body in ((os.path.join(self.repo, "scripts", "collect.sh"), COLLECT), (os.path.join(self.stub, "gh"), GH),
                           (os.path.join(self.stub, "editor"), EDITOR)):
            with open(path, "w") as f:
                f.write(body)
            os.chmod(path, 0o755)
        g = lambda *a: sh(["git", "-C", self.repo, "-c", "user.email=t@t", "-c", "user.name=t"] + list(a))  # noqa: E731
        sh(["git", "init", "-q", "--bare", bare]); g("init", "-q", "-b", "main"); g("add", "-A"); g("commit", "-qm", "x")
        g("remote", "add", "origin", bare); g("push", "-q", "-u", "origin", "main")
        self.decoy = os.path.join(self.home, ".cltoken.mine")
        with open(self.decoy, "w") as f:
            f.write("keep")
        self.secret = os.path.join(self.stub, "secret.CLAUDE_CODE_OAUTH_TOKEN")

    def env(self, **extra):
        e = dict(os.environ, HOME=self.home, STUB_DIR=self.stub, GH_REPO="me/fork", GH_SECRETS="ARTIFACT_PASSPHRASE",
                 PATH=self.stub + ":" + os.environ["PATH"], MAT_PROMPT_STDIN="1", EDITOR_CMD=os.path.join(self.stub, "editor"),
                 TOKEN_TO_WRITE=TOKEN, MARK_DIR=self.mark)
        e.update(extra)
        return e

    def run_script(self, **extra):
        return subprocess.run(["bash", "scripts/token_editor.sh"], cwd=self.repo, env=self.env(**extra), capture_output=True,
                              text=True, stdin=subprocess.DEVNULL)

    def left(self):
        return [f for f in glob.glob(os.path.join(self.home, ".cltoken.*")) if f != self.decoy]

    def clean(self):
        self.assertEqual(self.left(), [])
        self.assertTrue(os.path.exists(self.decoy))

    def test_stores_trimmed_token_deletes_file_and_starts_the_run(self):
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(slurp(self.secret), TOKEN)
        self.assertIn("android_personas=malik", slurp(os.path.join(self.stub, "dispatch.log")))
        self.assertNotIn(TOKEN, r.stdout + r.stderr)
        self.clean()

    def test_wrong_kind_of_key_is_never_stored_and_nothing_runs(self):
        r = self.run_script(TOKEN_TO_WRITE="sk-ant-api03-" + "A" * 40)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.stub, "sets.log")))
        self.assertFalse(os.path.exists(os.path.join(self.stub, "dispatch.log")))
        self.clean()

    def test_an_existing_secret_is_never_replaced(self):
        r = self.run_script(GH_SECRETS="ARTIFACT_PASSPHRASE,CLAUDE_CODE_OAUTH_TOKEN")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.stub, "sets.log")))
        self.clean()

    def test_wrong_mode_or_empty_file_stops_and_cleans(self):
        for mode in ("chmod", "empty"):
            r = self.run_script(EDITOR_MODE=mode)
            self.assertNotEqual(r.returncode, 0, mode)
            self.assertFalse(os.path.exists(os.path.join(self.stub, "dispatch.log")), mode)
            self.clean()

    def test_terminate_while_editing_deletes_the_file(self):
        p = subprocess.Popen(["bash", "scripts/token_editor.sh"], cwd=self.repo, env=self.env(EDITOR_MODE="hang"),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True)
        for _ in range(100):
            if os.path.exists(os.path.join(self.mark, "editor-started")):
                break
            time.sleep(0.1)
        self.assertEqual(len(self.left()), 1)
        p.send_signal(signal.SIGTERM)
        out, err = p.communicate(timeout=20)
        self.assertEqual(p.returncode, 143)
        self.assertNotIn(TOKEN, out + err)
        self.clean()


if __name__ == "__main__":
    unittest.main()
