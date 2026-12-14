"""Security tests for setup.sh: offline, free, fake data only.

`gh` and `curl` are replaced by stubs on PATH, git talks to a local bare repo, HOME is a temp
folder: nothing reaches GitHub or Anthropic, and no real key or secret is involved.
"""
import hashlib
import os
import shutil
import stat
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SETUP = os.environ.get("SETUP_UNDER_TEST") or os.path.join(ROOT, "setup.sh")
OWNER, NAME = "test-owner", "testers"
REPO = OWNER + "/" + NAME
# The template's public key (its sha256 is the TEMPLATE_KEY_SHA constant of setup.sh).
TEMPLATE_PEM = """-----BEGIN PUBLIC KEY-----
MIICIjANBgkqhkiG9w0BAQEFAAOCAg8AMIICCgKCAgEA3X2djV3eErUeK4P8cCKG
r5IKNQpcYXZ5HSLtFnn4qIVFRUQwi4dnO2jFDmmom8vWJJVsgRt1ZIZ4QlTjXBBq
zQXKSr1L6bQac1Q4BkVbRHT/advB1QoC8hESAWHI26Ph/xpZK8rZKc+7v361O18l
psll5XUAwcXg9MfObjDhowpVvy/v7usr+D2e3Y2Ded7qqWJY3KAr+3mlZqdrwAJg
CgT4YZjbDfP4BhCzb/DpOvxA/2SKMxRgtLouAR1UT/qTBTrvk0SjILYdZp9UpuPA
YUDdsNsX9YzuugEJ7nf9h3aWutAG2ikHMDHqN1W7k3rWuivSu9v8NzKnIxGEcmI0
mqXFBnPYFnSJ4RMIbcR9D4kHG+zqrfn6RSkMyihQzDTjO5M+dSLeCW9Phxnbyk9D
NZZgKwScO2BWz8QMj5C6KQ+nWVHFqO/+N78FEktsqlDxsUfZ98wuHFGaXrqNcKD3
WUm6M2Bdcj7L4QwsxpHcIoqSlmWHU5OKDCUxLt53m//jpIA1OiH9hRvsWpmgDa5b
Bd5u/W3JpWXJo2JGlHcjKv+Z0SE7fKMdscbv5RtuS/TtDRTz6AF7w1XsW/IwZsRN
Tks+4xQ3/5rjc353R/Ex+37DUCz+rvDCp55nq3ixCUYjTE0clzARUnHJtWzQG1/t
mV6LxJJEDkl3bWrLDsfqVlsCAwEAAQ==
-----END PUBLIC KEY-----
"""
GH_STUB = r"""#!/usr/bin/env bash
echo "gh $*" >> "$STUB_DIR/calls.log"
case "$1 $2" in
  "auth status") exit "${GH_AUTH_RC:-0}" ;;
  "repo view")
    case "$*" in
      *nameWithOwner*) echo "$GH_REPO" ;;
      *defaultBranchRef*) echo "${GH_DEFAULT:-main}" ;;
      *visibility*) echo PUBLIC ;;
      *) exit 2 ;;
    esac ;;
  "secret list")
    if [ -n "${GH_LIST_FAIL:-}" ]; then echo "HTTP 403: Resource not accessible" >&2; exit 1; fi
    printf '%s' "${GH_SECRETS:-}" | tr ',' '\n' ;;
  "secret set") cat > "$STUB_DIR/secret.$3"; echo "$3" >> "$STUB_DIR/sets.log" ;;
  *) echo "unexpected gh call: $*" >&2; exit 2 ;;
esac
"""
CURL_STUB = r"""#!/usr/bin/env bash
cat > /dev/null
echo curl >> "$STUB_DIR/curl.log"
printf '%s' "${CURL_CODE:-200}"
"""
GOOD_API = "sk-ant-api03-" + "A" * 30
GOOD_OAT = "sk-ant-oat01-" + "B" * 30


def read(path, mode="r", **kw):
    with open(path, mode, **kw) as f:
        return f.read()


def sha(data):
    return hashlib.sha256(data).hexdigest()


class SetupSecurity(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp(prefix="setup-sec-")
        self.addCleanup(shutil.rmtree, self.t, True)
        self.home = os.path.join(self.t, "home")
        self.bin = os.path.join(self.t, "bin")
        self.stub = os.path.join(self.t, "stub")
        for d in (self.home, self.bin, self.stub):
            os.makedirs(d)
        for name, body in (("gh", GH_STUB), ("curl", CURL_STUB)):
            p = os.path.join(self.bin, name)
            with open(p, "w") as f:
                f.write(body)
            os.chmod(p, 0o755)
        self.bare = os.path.join(self.t, "remote.git")
        self.work = os.path.join(self.t, "work")
        self.priv = os.path.join(self.home, ".mobile-agent-testers", OWNER + "_" + NAME + ".pem")
        self.git("init", "-q", "--bare", self.bare, cwd=self.t)
        self.git("symbolic-ref", "HEAD", "refs/heads/main", cwd=self.bare)
        self.git("init", "-q", self.work, cwd=self.t)
        self.git("checkout", "-q", "-b", "main")
        with open(os.path.join(self.work, "results_public.pem"), "w") as f:
            f.write(TEMPLATE_PEM)
        with open(os.path.join(self.work, "README.md"), "w") as f:
            f.write("x\n")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "init")
        self.set_origin(OWNER, NAME)
        self.git("push", "-q", "-u", "origin", "main")

    # -- helpers ---------------------------------------------------------------------------
    def env(self, **extra):
        e = dict(os.environ)
        e.update(HOME=self.home, PATH=self.bin + os.pathsep + os.environ["PATH"], STUB_DIR=self.stub,
                 GH_REPO=REPO, CONFIRM_REPO=REPO, GIT_TERMINAL_PROMPT="0",
                 GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test",
                 GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.test")
        for k in ("CODESPACES", "ROTATE_KEY", "GH_LIST_FAIL", "GH_SECRETS", "GH_DEFAULT", "CURL_CODE", "GH_AUTH_RC"):
            e.pop(k, None)
        e.update(extra)
        return e

    def git(self, *args, **kw):
        cwd = kw.pop("cwd", self.work)
        return subprocess.run(("git",) + args, cwd=cwd, env=self.env(), check=True,
                              capture_output=True, text=True).stdout.strip()

    def set_origin(self, owner, name):
        url = "https://github.com/%s/%s.git" % (owner, name)
        if "origin" in self.git("remote").split():
            self.git("remote", "set-url", "origin", url)
        else:
            self.git("remote", "add", "origin", url)
        self.git("config", "url.file://%s.insteadOf" % self.bare, url)

    def run_setup(self, stdin="", cmd=None, **env):
        return subprocess.run(cmd or ["bash", SETUP], cwd=self.work, env=self.env(**env), input=stdin,
                              capture_output=True, text=True, timeout=300)

    def make_key(self):
        os.makedirs(os.path.dirname(self.priv), mode=0o700, exist_ok=True)
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                        "-out", self.priv], check=True, capture_output=True)
        os.chmod(self.priv, 0o600)
        return self.pub_of(self.priv)

    def pub_of(self, priv):
        return subprocess.run(["openssl", "pkey", "-in", priv, "-pubout"], check=True,
                              capture_output=True).stdout

    def sets(self):
        p = os.path.join(self.stub, "sets.log")
        return read(p).split() if os.path.exists(p) else []

    def secret_value(self, name):
        return read(os.path.join(self.stub, "secret." + name))

    def head(self):
        return self.git("rev-parse", "HEAD")

    def assert_untouched(self, head0):
        self.assertEqual(self.head(), head0)
        self.assertEqual(self.git("rev-parse", "origin/main"), head0)
        self.assertEqual(self.sets(), [])
        self.assertEqual(read(os.path.join(self.work, "results_public.pem")), TEMPLATE_PEM)

    # -- tests -------------------------------------------------------------------------------
    def test_syntax(self):
        self.assertEqual(subprocess.run(["bash", "-n", SETUP]).returncode, 0)

    def test_template_constant_matches_template_key(self):
        with open(SETUP) as f:
            self.assertIn(sha(TEMPLATE_PEM.encode()), f.read())

    def test_xtrace_refused(self):
        r = self.run_setup(cmd=["bash", "-x", SETUP])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("xtrace", r.stderr)
        self.assertEqual(self.sets(), [])

    def test_secret_list_failure_changes_nothing(self):
        head0 = self.head()
        r = self.run_setup(GH_LIST_FAIL="1")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Nothing was changed", r.stderr)
        self.assert_untouched(head0)
        self.assertFalse(os.path.exists(self.priv))

    def test_existing_secrets_and_key_are_never_replaced(self):
        pub = self.make_key()
        key_sha = sha(read(self.priv, "rb"))
        r = self.run_setup(stdin="yes\n", GH_SECRETS="ARTIFACT_PASSPHRASE,CLAUDE_CODE_OAUTH_TOKEN")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.sets(), [])                      # no secret written at all
        self.assertEqual(sha(read(self.priv, "rb")), key_sha)
        self.assertEqual(read(os.path.join(self.work, "results_public.pem"), "rb"), pub)

    def test_only_missing_secret_is_set(self):
        self.make_key()
        r = self.run_setup(stdin="yes\n", GH_SECRETS="CLAUDE_CODE_OAUTH_TOKEN")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.sets(), ["ARTIFACT_PASSPHRASE"])
        self.assertRegex(self.secret_value("ARTIFACT_PASSPHRASE"), r"^[0-9a-f]{64}$")

    def test_wrong_confirmation_writes_nothing(self):
        head0 = self.head()
        r = self.run_setup(stdin="not-the-repo\n", CONFIRM_REPO="")
        self.assertNotEqual(r.returncode, 0)
        self.assert_untouched(head0)
        self.assertFalse(os.path.exists(self.priv))

    def test_wrong_target_repository_refused(self):
        head0 = self.head()
        r = self.run_setup(GH_REPO="someone/else", CONFIRM_REPO="someone/else")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("origin", r.stderr)
        self.assert_untouched(head0)

    def test_upstream_template_refused(self):
        self.set_origin("pierridotite", "mobile-agent-testers")
        head0 = self.head()
        r = self.run_setup(GH_REPO="pierridotite/mobile-agent-testers", CONFIRM_REPO="pierridotite/mobile-agent-testers")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("upstream template", r.stderr)
        self.assertEqual(self.sets(), [])
        self.assertEqual(self.head(), head0)

    def test_staged_files_abort_and_are_not_committed(self):
        with open(os.path.join(self.work, "other.txt"), "w") as f:
            f.write("keep out\n")
        self.git("add", "other.txt")
        head0 = self.head()
        r = self.run_setup()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("staged", r.stderr)
        self.assertEqual(self.head(), head0)
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "other.txt")
        self.assertEqual(self.sets(), [])

    def test_non_default_branch_refused(self):
        self.git("checkout", "-q", "-b", "feature")
        r = self.run_setup()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("default branch", r.stderr)
        self.assertEqual(self.sets(), [])

    def test_unpushed_commits_are_not_published(self):
        with open(os.path.join(self.work, "local.txt"), "w") as f:
            f.write("private work\n")
        self.git("add", "local.txt")
        self.git("commit", "-q", "-m", "local only")
        remote0 = self.git("rev-parse", "origin/main")
        r = self.run_setup()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not pushed", r.stderr)
        self.assertEqual(self.git("rev-parse", "origin/main"), remote0)
        self.assertEqual(self.sets(), [])

    def test_commit_contains_only_the_public_key(self):
        self.make_key()
        with open(os.path.join(self.work, "README.md"), "a") as f:
            f.write("unstaged edit\n")
        with open(os.path.join(self.work, "untracked.txt"), "w") as f:
            f.write("u\n")
        r = self.run_setup(stdin="yes\n", GH_SECRETS="ARTIFACT_PASSPHRASE,ANTHROPIC_API_KEY")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.git("show", "--name-only", "--format=", "HEAD"), "results_public.pem")
        self.assertEqual(self.git("rev-parse", "origin/main"), self.head())
        self.assertIn("README.md", self.git("status", "--porcelain"))       # still uncommitted
        self.assertEqual(self.git("rev-parse", "main"), self.git("--git-dir", self.bare, "rev-parse", "main", cwd=self.t))

    def test_declining_the_commit_leaves_history_untouched(self):
        self.make_key()
        head0 = self.head()
        r = self.run_setup(stdin="no\n", GH_SECRETS="ARTIFACT_PASSPHRASE,ANTHROPIC_API_KEY")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.head(), head0)
        self.assertEqual(read(os.path.join(self.work, "results_public.pem")), TEMPLATE_PEM)

    def test_new_key_is_private_and_works_and_no_secret_leaks(self):
        r = self.run_setup(stdin="yes\n2\n%s\nyes\n" % GOOD_API)
        out = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, out)
        # permissions: folder 700, key 600
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(self.priv)).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(self.priv).st_mode), 0o600)
        # secrets written exactly once each, with the real values, only via stdin
        self.assertEqual(sorted(self.sets()), ["ANTHROPIC_API_KEY", "ARTIFACT_PASSPHRASE"])
        self.assertEqual(self.secret_value("ANTHROPIC_API_KEY"), GOOD_API)
        # the key pair really round-trips the way scripts/collect.sh decrypts
        pub = os.path.join(self.t, "pub.pem")
        with open(pub, "wb") as f:
            f.write(read(os.path.join(self.work, "results_public.pem"), "rb"))
        enc = subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", pub,
                              "-pkeyopt", "rsa_padding_mode:oaep"], input=b"sample", check=True, capture_output=True).stdout
        dec = subprocess.run(["openssl", "pkeyutl", "-decrypt", "-inkey", self.priv,
                              "-pkeyopt", "rsa_padding_mode:oaep"], input=enc, check=True, capture_output=True).stdout
        self.assertEqual(dec, b"sample")
        # no leak: terminal output, call log, git history, working tree
        pem_body = read(self.priv).split("\n")[1]
        passphrase = self.secret_value("ARTIFACT_PASSPHRASE")
        history = self.git("log", "-p", "--all")
        tree = "".join(read(os.path.join(dp, fn), errors="ignore")
                       for dp, _, fns in os.walk(self.work) if ".git" not in dp for fn in fns)
        calls = read(os.path.join(self.stub, "calls.log"))
        for blob in (out, history, tree, calls):
            self.assertNotIn(GOOD_API, blob)
            self.assertNotIn(passphrase, blob)
            self.assertNotIn(pem_body, blob)
            self.assertNotIn("PRIVATE KEY", blob)
        self.assertEqual(self.git("show", "--name-only", "--format=", "HEAD"), "results_public.pem")

    def test_existing_published_key_is_never_orphaned(self):
        other = os.path.join(self.t, "other.pem")
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", other],
                       check=True, capture_output=True)
        with open(os.path.join(self.work, "results_public.pem"), "wb") as f:
            f.write(self.pub_of(other))
        self.git("add", "results_public.pem")
        self.git("commit", "-q", "-m", "someone's own key")
        self.git("push", "-q", "origin", "main")
        head0 = self.head()
        r = self.run_setup(stdin="yes\n")            # no local private key on this machine
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("impossible to decrypt", r.stderr)
        self.assertFalse(os.path.exists(self.priv))
        self.assertEqual(self.head(), head0)
        self.assertEqual(self.sets(), [])

    def test_local_key_must_match_published_key(self):
        other = os.path.join(self.t, "other.pem")
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", other],
                       check=True, capture_output=True)
        with open(os.path.join(self.work, "results_public.pem"), "wb") as f:
            f.write(self.pub_of(other))
        self.git("add", "results_public.pem")
        self.git("commit", "-q", "-m", "published key")
        self.git("push", "-q", "origin", "main")
        key_sha = None
        self.make_key()                                # a different local key
        key_sha = sha(read(self.priv, "rb"))
        head0 = self.head()
        r = self.run_setup(stdin="yes\n", GH_SECRETS="ARTIFACT_PASSPHRASE,ANTHROPIC_API_KEY")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("does not match", r.stderr)
        self.assertEqual(sha(read(self.priv, "rb")), key_sha)
        self.assertEqual(self.head(), head0)

    def test_corrupt_existing_private_key_is_not_replaced(self):
        os.makedirs(os.path.dirname(self.priv), mode=0o700)
        with open(self.priv, "w") as f:
            f.write("not a key\n")
        r = self.run_setup()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(read(self.priv), "not a key\n")
        self.assertEqual(self.sets(), [])

    def test_unbacked_new_key_publishes_nothing(self):
        head0 = self.head()
        r = self.run_setup(stdin="no\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.head(), head0)
        self.assertEqual(self.sets(), [])

    def test_api_key_is_verified_before_saving(self):
        self.make_key()
        for code in ("401", "000"):
            shutil.rmtree(self.stub); os.makedirs(self.stub)
            r = self.run_setup(stdin="2\n%s\n%s\n%s\n" % ((GOOD_API,) * 3), GH_SECRETS="ARTIFACT_PASSPHRASE", CURL_CODE=code)
            self.assertNotEqual(r.returncode, 0, code)
            self.assertEqual(self.sets(), [], code)
            self.assertNotIn(GOOD_API, r.stdout + r.stderr)

    def test_malformed_credentials_are_rejected(self):
        self.make_key()
        r = self.run_setup(stdin="2\nhello\nsk-ant-api\nsk-ant-oat01-" + "C" * 30 + "\n", GH_SECRETS="ARTIFACT_PASSPHRASE")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.sets(), [])
        r = self.run_setup(stdin="1\nsk-ant-api03-" + "C" * 30 + "\nx\ny\n", GH_SECRETS="ARTIFACT_PASSPHRASE")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.sets(), [])

    def test_subscription_token_saved_without_calling_anthropic(self):
        self.make_key()
        r = self.run_setup(stdin="1\n%s\nyes\n" % GOOD_OAT, GH_SECRETS="ARTIFACT_PASSPHRASE")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.sets(), ["CLAUDE_CODE_OAUTH_TOKEN"])
        self.assertEqual(self.secret_value("CLAUDE_CODE_OAUTH_TOKEN"), GOOD_OAT)
        self.assertFalse(os.path.exists(os.path.join(self.stub, "curl.log")))
        self.assertNotIn(GOOD_OAT, r.stdout + r.stderr)

    def test_secret_writes_are_bound_to_the_confirmed_repo(self):
        self.make_key()
        self.run_setup(stdin="yes\n", GH_SECRETS="CLAUDE_CODE_OAUTH_TOKEN")
        calls = read(os.path.join(self.stub, "calls.log")).splitlines()
        writes = [c for c in calls if c.startswith("gh secret set")]
        self.assertTrue(writes)
        for c in writes:
            self.assertIn("-R " + REPO, c)

    def test_no_secret_is_written_when_gh_is_not_logged_in(self):
        r = self.run_setup(GH_AUTH_RC="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.sets(), [])


class CollectInputChecks(unittest.TestCase):
    def test_collect_rejects_a_non_numeric_run_id(self):
        r = subprocess.run(["bash", os.path.join(ROOT, "scripts", "collect.sh"), "../../etc"],
                           capture_output=True, text=True, timeout=30)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("run id", r.stderr)


if __name__ == "__main__":
    unittest.main()
