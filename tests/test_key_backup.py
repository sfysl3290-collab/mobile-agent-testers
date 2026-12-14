"""Offline tests for scripts/key_backup.sh: throwaway key, temp HOME, gh stub."""
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GH = "#!/usr/bin/env bash\necho me/fork\n"
PASS = "correct horse battery"


def sh(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def slurp(p):
    with open(p) as f:
        return f.read()


class KeyBackup(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t, True)
        self.home = os.path.join(self.t, "home"); self.stub = os.path.join(self.t, "stub"); self.repo = os.path.join(self.t, "repo")
        for d in (self.stub, self.repo, os.path.join(self.home, ".mobile-agent-testers"), os.path.join(self.repo, "scripts")):
            os.makedirs(d)
        self.priv = os.path.join(self.home, ".mobile-agent-testers", "me_fork.pem")
        sh(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", self.priv])
        with open(os.path.join(self.repo, "results_public.pem"), "w") as f:
            f.write(sh(["openssl", "pkey", "-in", self.priv, "-pubout"]).stdout)
        shutil.copy(os.path.join(ROOT, "scripts", "key_backup.sh"), os.path.join(self.repo, "scripts"))
        with open(os.path.join(self.stub, "gh"), "w") as f:
            f.write(GH)
        os.chmod(os.path.join(self.stub, "gh"), 0o755)
        sh(["git", "-C", self.repo, "init", "-q"])
        self.out = os.path.join(self.home, "results-key-backup.p8")

    def run_script(self, args, stdin):
        env = dict(os.environ, HOME=self.home, PATH=self.stub + ":" + os.environ["PATH"])
        return subprocess.run(["bash", "scripts/key_backup.sh", *args], cwd=self.repo, env=env, input=stdin,
                              capture_output=True, text=True)

    def test_export_then_verify(self):
        before = slurp(self.priv)
        r = self.run_script(["export"], f"{PASS}\n{PASS}\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(slurp(self.priv), before)
        body = slurp(self.out)
        self.assertIn("BEGIN ENCRYPTED PRIVATE KEY", body)
        self.assertNotIn(PASS, r.stdout + r.stderr)
        self.assertEqual(oct(os.stat(self.out).st_mode & 0o777), "0o600")
        self.assertEqual(self.run_script(["verify"], PASS + "\n").returncode, 0)
        bad = self.run_script(["verify"], "wrong passphrase!!\n")
        self.assertNotEqual(bad.returncode, 0)

    def test_never_overwrites_and_rejects_weak_or_mismatched(self):
        self.assertEqual(self.run_script(["export"], f"{PASS}\n{PASS}\n").returncode, 0)
        first = slurp(self.out)
        self.assertNotEqual(self.run_script(["export"], f"{PASS}\n{PASS}\n").returncode, 0)
        self.assertEqual(slurp(self.out), first)
        os.remove(self.out)
        self.assertNotEqual(self.run_script(["export"], "short\nshort\n").returncode, 0)
        self.assertNotEqual(self.run_script(["export"], f"{PASS}\nother other other\n").returncode, 0)
        self.assertFalse(os.path.exists(self.out))

    def test_refuses_path_inside_repo(self):
        r = self.run_script(["export", os.path.join(self.repo, "k.p8")], f"{PASS}\n{PASS}\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.repo, "k.p8")))


if __name__ == "__main__":
    unittest.main()
