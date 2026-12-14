"""Offline tests for scripts/closeout_editor.sh: stub editor, stub closeout, throwaway key, temp HOME."""
import glob
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASS = "correct horse battery"
EDITOR = r"""#!/usr/bin/env bash
case "${EDITOR_MODE:-good}" in
  good)  printf '%s\n' "$PASS_TO_WRITE" > "$1" ;;
  short) printf 'short\n' > "$1" ;;
  empty) : > "$1" ;;
  chmod) printf '%s\n' "$PASS_TO_WRITE" > "$1"; chmod 644 "$1" ;;
  hang)  printf '%s\n' "$PASS_TO_WRITE" > "$1"; touch "$MARK_DIR/editor-started"; exec sleep 60 ;;
esac
"""
CLOSEOUT = """#!/usr/bin/env bash
echo "ran skip=${SKIP_OFFSITE:-} passfile=${BK_PASS_FILE:-none}" > "$MARK_DIR/closeout-ran"
exit "${CLOSEOUT_RC:-0}"
"""


def sh(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def exists_marker(d, name):
    return os.path.exists(os.path.join(d, name))


class Wrapper(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t, True)
        self.home, self.stub, self.repo, self.mark = (os.path.join(self.t, d) for d in ("home", "stub", "repo", "mark"))
        for d in (self.stub, self.repo, self.mark, os.path.join(self.home, ".mobile-agent-testers"), os.path.join(self.repo, "scripts")):
            os.makedirs(d)
        self.priv = os.path.join(self.home, ".mobile-agent-testers", "me_fork.pem")
        sh(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", self.priv])
        with open(os.path.join(self.repo, "results_public.pem"), "w") as f:
            f.write(sh(["openssl", "pkey", "-in", self.priv, "-pubout"]).stdout)
        for name in ("key_backup.sh", "closeout_editor.sh"):
            shutil.copy(os.path.join(ROOT, "scripts", name), os.path.join(self.repo, "scripts"))
        for path, body in ((os.path.join(self.repo, "scripts", "closeout.sh"), CLOSEOUT), (os.path.join(self.stub, "editor"), EDITOR),
                           (os.path.join(self.stub, "gh"), "#!/usr/bin/env bash\necho me/fork\n")):
            with open(path, "w") as f:
                f.write(body)
            os.chmod(path, 0o755)
        sh(["git", "-C", self.repo, "init", "-q"])
        self.decoy = os.path.join(self.home, ".bkpass.mine"); self.other = os.path.join(self.home, "notes.txt")
        for p in (self.decoy, self.other):
            with open(p, "w") as f:
                f.write("keep")
        self.backup = os.path.join(self.home, "results-key-backup.p8")

    def env(self, **extra):
        base = dict(os.environ, HOME=self.home, PATH=self.stub + ":" + os.environ["PATH"], MAT_PROMPT_STDIN="1",
                    EDITOR_CMD=os.path.join(self.stub, "editor"), PASS_TO_WRITE=PASS, MARK_DIR=self.mark)
        base.update(extra)
        return base

    def run_wrapper(self, **extra):
        return subprocess.run(["bash", "scripts/closeout_editor.sh"], cwd=self.repo, env=self.env(**extra),
                              capture_output=True, text=True, stdin=subprocess.DEVNULL)

    def leftovers(self):
        return [f for f in glob.glob(os.path.join(self.home, ".bkpass.*")) if f != self.decoy]

    def assert_other_files_untouched(self):
        self.assertTrue(os.path.exists(self.decoy) and os.path.exists(self.other))
        self.assertEqual(self.leftovers(), [])

    def test_success_backs_up_verifies_deletes_then_runs_closeout(self):
        r = self.run_wrapper()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.exists(self.backup))
        self.assertTrue(exists_marker(self.mark, "closeout-ran"))
        with open(os.path.join(self.mark, "closeout-ran")) as f:
            self.assertEqual(f.read().strip(), "ran skip=1 passfile=none")   # file already gone and not passed on
        self.assertNotIn(PASS, r.stdout + r.stderr)
        self.assert_other_files_untouched()

    def test_short_or_empty_passphrase_stops_before_closeout(self):
        for mode in ("short", "empty"):
            r = self.run_wrapper(EDITOR_MODE=mode)
            self.assertNotEqual(r.returncode, 0, mode)
            self.assertFalse(exists_marker(self.mark, "closeout-ran"), mode)
            self.assertFalse(os.path.exists(self.backup), mode)
            self.assert_other_files_untouched()

    def test_wrong_mode_after_editing_is_refused_and_cleaned(self):
        r = self.run_wrapper(EDITOR_MODE="chmod")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("mode 600", r.stderr)
        self.assertFalse(exists_marker(self.mark, "closeout-ran"))
        self.assert_other_files_untouched()

    def test_existing_backup_is_verified_with_the_passphrase(self):
        self.assertEqual(self.run_wrapper().returncode, 0)
        os.remove(os.path.join(self.mark, "closeout-ran"))
        r = self.run_wrapper(PASS_TO_WRITE="another wrong passphrase")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(exists_marker(self.mark, "closeout-ran"))   # agents never start on a backup that does not verify
        self.assertTrue(os.path.exists(self.backup))                 # and the existing backup is left alone
        self.assertEqual(self.run_wrapper().returncode, 0)
        self.assert_other_files_untouched()

    def test_file_is_deleted_when_closeout_fails(self):
        r = self.run_wrapper(CLOSEOUT_RC="3")
        self.assertNotEqual(r.returncode, 0)
        self.assert_other_files_untouched()

    def test_terminate_while_editing_deletes_the_file_and_stops_the_editor(self):
        p = subprocess.Popen(["bash", "scripts/closeout_editor.sh"], cwd=self.repo, env=self.env(EDITOR_MODE="hang"),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True)
        for _ in range(100):
            if exists_marker(self.mark, "editor-started"):
                break
            time.sleep(0.1)
        self.assertTrue(exists_marker(self.mark, "editor-started"))
        self.assertEqual(len(self.leftovers()), 1)   # the passphrase is in the temp file at this point
        p.send_signal(signal.SIGTERM)
        out, err = p.communicate(timeout=20)
        self.assertEqual(p.returncode, 143)
        self.assertNotIn(PASS, out + err)
        self.assertFalse(exists_marker(self.mark, "closeout-ran"))
        self.assert_other_files_untouched()


if __name__ == "__main__":
    unittest.main()
