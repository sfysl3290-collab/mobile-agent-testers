"""setup.ps1 tests: static regressions plus a sandboxed run under PowerShell when it is installed.

Offline, free, fake data only. In the sandbox run `gh` is a stub on PATH, git talks to a local bare
repo, and the home folder is a temp folder: nothing reaches GitHub or Anthropic and no real key or
secret is involved. The run is skipped (never reported as passed) when no PowerShell is available.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SETUP = os.environ.get("SETUP_PS1_UNDER_TEST") or os.path.join(ROOT, "setup.ps1")
TEMPLATE_KEY_SHA = "3852fd09efc2d4fca26e8154e0595b241b82b850ddcc78bbee2961b03fb3a551"
# The template's public key, fixed here: the repo's own results_public.pem stops being the template's
# once setup has run, and the sandbox must start from the template state.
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
WINDOWS = sys.platform.startswith("win")
REPO = "test-owner/testers"


def read_script():
    return slurp(SETUP)


def powershells():
    """Every PowerShell that can run the script here: Windows PowerShell 5.1 and/or PowerShell 7."""
    found = []
    override = os.environ.get("PWSH_BIN")
    if override:
        found.append(override)
    for name in (["powershell", "pwsh"] if WINDOWS else ["pwsh"]):
        path = shutil.which(name)
        if path and path not in found:
            found.append(path)
    return found


def double_quoted_strings(script):
    """Contents of "..." literals, comments stripped line by line (setup.ps1 has no here-strings)."""
    out = []
    for line in script.splitlines():
        code = re.sub(r"\s#\s.*$", "", line)
        out.extend(re.findall(r'"((?:[^"`]|`.)*)"', code))
    return out


class StaticRegressions(unittest.TestCase):
    def setUp(self):
        self.script = read_script()

    def test_variable_followed_by_punctuation_is_braced_inside_strings(self):
        # PowerShell 7 reads "$branch?" as a variable named "branch?" (empty), and "$x:y" as a scoped
        # variable: the prompt then silently loses the branch name. Variables must be ${braced} there.
        bad = []
        for text in double_quoted_strings(self.script):
            for m in re.finditer(r"\$(?!env:|\()([A-Za-z_]\w*)([?:])", text):
                bad.append(m.group(0) + " in: " + text[:80])
        self.assertEqual(bad, [], "unbraced variable followed by ? or : inside a double-quoted string")

    def test_final_confirmation_names_the_branch_it_will_push_to(self):
        self.assertIn("origin/${branch}? Type 'yes'", self.script)

    def test_secure_string_is_read_with_the_portable_bstr_call(self):
        # PtrToStringAuto is wrong whenever the platform's "auto" charset is not UTF-16 (non-Windows
        # PowerShell 7 returns one character); PtrToStringBSTR is right everywhere.
        self.assertNotIn("PtrToStringAuto", self.script)
        self.assertIn("SecureStringToBSTR", self.script)
        self.assertIn("PtrToStringBSTR", self.script)
        self.assertIn("ZeroFreeBSTR", self.script)


class TemplateKeyFixture(unittest.TestCase):
    def test_fixed_template_pem_is_the_template_key(self):
        import hashlib
        self.assertEqual(hashlib.sha256(TEMPLATE_PEM.encode()).hexdigest(), TEMPLATE_KEY_SHA)


class AclFailClosed(unittest.TestCase):
    def test_every_icacls_call_is_checked_so_a_failed_lockdown_stops_the_script(self):
        lines = read_script().splitlines()
        calls = [i for i, l in enumerate(lines) if re.match(r"\s*icacls\b", l)]
        self.assertGreaterEqual(len(calls), 2)
        for i in calls:
            self.assertIn("$LASTEXITCODE -ne 0", lines[i + 1], "icacls result ignored: a failed lockdown would be silent")
            self.assertIn("Fail", lines[i + 1])


PARSE_SNIPPET = r"""
$e = $null; $t = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($env:SETUP_PS1, [ref]$t, [ref]$e)
if ($e.Count -gt 0) { $e | ForEach-Object { Write-Output ("PARSE: " + $_.Message) }; exit 3 }
$odd = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.VariableExpressionAst] -and $n.VariablePath.UserPath -match '[?]$' }, $true)
if ($odd.Count -gt 0) { $odd | ForEach-Object { Write-Output ("ODDVAR: " + $_.Extent.Text) }; exit 4 }
Write-Output "OK"
"""


@unittest.skipUnless(powershells(), "no PowerShell installed: parse check not run")
class ParseWithRealPowerShell(unittest.TestCase):
    def test_parses_without_errors_and_without_question_mark_variables(self):
        for ps in powershells():
            with self.subTest(shell=ps):
                env = dict(os.environ, SETUP_PS1=SETUP, POWERSHELL_TELEMETRY_OPTOUT="1")
                p = subprocess.run([ps, "-NoProfile", "-Command", PARSE_SNIPPET], env=env,
                                   capture_output=True, text=True, timeout=120)
                self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
                self.assertIn("OK", p.stdout)


GH_STUB_SH = r"""#!/usr/bin/env bash
echo "gh $*" >> "$STUB_DIR/calls.log"
case "$*" in
  "auth status"*) exit 0 ;;
  *nameWithOwner*) echo "$GH_REPO" ;;
  *defaultBranchRef*) echo main ;;
  *visibility*) echo PUBLIC ;;
  "secret list"*) printf '%s' "$GH_SECRETS" | tr ',' '\n' ;;
  "secret set"*) cat > /dev/null; echo "secret set called: $*" >> "$STUB_DIR/sets.log" ;;
  *) echo "unexpected gh call: $*" >&2; exit 2 ;;
esac
"""
ICACLS_STUB_SH = "#!/usr/bin/env bash\nexit 0\n"
GH_STUB_PS1 = r"""
$line = "gh " + ($args -join " ")
Add-Content -Path (Join-Path $env:STUB_DIR "calls.log") -Value $line
$a = $args -join " "
if ($a -like "auth status*") { exit 0 }
elseif ($a -like "*nameWithOwner*") { Write-Output $env:GH_REPO; exit 0 }
elseif ($a -like "*defaultBranchRef*") { Write-Output "main"; exit 0 }
elseif ($a -like "*visibility*") { Write-Output "PUBLIC"; exit 0 }
elseif ($a -like "secret list*") { $env:GH_SECRETS -split "," | Where-Object { $_ } | ForEach-Object { Write-Output $_ }; exit 0 }
elseif ($a -like "secret set*") { $null = [Console]::In.ReadToEnd(); Add-Content -Path (Join-Path $env:STUB_DIR "sets.log") -Value $line; exit 0 }
else { [Console]::Error.WriteLine("unexpected gh call: $a"); exit 2 }
"""


def slurp(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def git(cwd, *args, check=True):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=check)


@unittest.skipUnless(powershells() and shutil.which("git") and (WINDOWS or shutil.which("openssl")),
                     "needs PowerShell, git and openssl: sandbox run not executed")
class SandboxedRun(unittest.TestCase):
    """Full run with every secret already present, so the only writes are a new private key in a
    temp home and one commit of results_public.pem to a local bare 'remote'."""

    def build(self, tmp):
        stub = os.path.join(tmp, "bin"); home = os.path.join(tmp, "home")
        work = os.path.join(tmp, "work"); bare = os.path.join(tmp, "remote.git")
        for d in (stub, home, work):
            os.makedirs(d)
        if WINDOWS:
            with open(os.path.join(stub, "gh.ps1"), "w") as f:
                f.write(GH_STUB_PS1)
        else:
            for name, body in (("gh", GH_STUB_SH), ("icacls", ICACLS_STUB_SH)):
                p = os.path.join(stub, name)
                with open(p, "w") as f:
                    f.write(body)
                os.chmod(p, 0o755)
        git(tmp, "init", "-q", "--bare", "-b", "main", bare)
        git(work, "init", "-q", "-b", "main")
        git(work, "config", "user.email", "t@example.invalid"); git(work, "config", "user.name", "tester")
        git(work, "config", "core.autocrlf", "false")
        with open(os.path.join(work, "results_public.pem"), "w", newline="\n") as f:
            f.write(TEMPLATE_PEM)
        git(work, "add", "-A"); git(work, "commit", "-q", "-m", "base")
        git(work, "remote", "add", "origin", "https://github.com/" + REPO + ".git")
        git(work, "config", "url." + bare.replace("\\", "/") + ".insteadOf", "https://github.com/" + REPO + ".git")
        git(work, "push", "-q", "origin", "main"); git(work, "branch", "-q", "-u", "origin/main", "main")
        env = dict(os.environ, STUB_DIR=stub, GH_REPO=REPO, CONFIRM_REPO=REPO, POWERSHELL_TELEMETRY_OPTOUT="1",
                   GH_SECRETS="ARTIFACT_PASSPHRASE,CLAUDE_CODE_OAUTH_TOKEN",
                   HOME=home, USERPROFILE=home, USERNAME=os.environ.get("USERNAME", "tester"),
                   PATH=stub + os.pathsep + os.environ.get("PATH", ""))
        env.pop("ROTATE_KEY", None)
        if WINDOWS:
            env["HOMEDRIVE"], env["HOMEPATH"] = os.path.splitdrive(home)
        return env, work, bare, home, stub

    def home_is_sandboxed(self, ps, env, home):
        p = subprocess.run([ps, "-NoProfile", "-Command", "Write-Output $HOME"], env=env, capture_output=True,
                           text=True, timeout=60)
        return os.path.normcase(os.path.realpath(p.stdout.strip())) == os.path.normcase(os.path.realpath(home))

    def test_new_key_is_private_published_key_is_public_and_secrets_untouched(self):
        for ps in powershells():
            with self.subTest(shell=ps), tempfile.TemporaryDirectory() as tmp:
                env, work, bare, home, stub = self.build(tmp)
                if not self.home_is_sandboxed(ps, env, home):
                    self.skipTest("this PowerShell does not honour the sandbox home folder: not risking the real one")
                p = subprocess.run([ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", SETUP], cwd=work, env=env,
                                   input="yes\nyes\n", capture_output=True, text=True, timeout=300)
                out = p.stdout + p.stderr
                self.assertEqual(p.returncode, 0, out)
                # regression: the final prompt names the branch it pushes to. Windows consoles do not echo
                # Read-Host prompts into a redirected stdout, so there the static test covers the text.
                if not WINDOWS:
                    self.assertIn("origin/main? Type 'yes'", out)
                # every gh call is bound to the confirmed repo, and no secret was written (all existed)
                calls = slurp(os.path.join(stub, "calls.log"))
                self.assertIn("secret list -R " + REPO, calls)
                self.assertFalse(os.path.exists(os.path.join(stub, "sets.log")), "an existing secret was set again")
                # the private key lives in the home folder only, and the repo contains no private material
                keys = [os.path.join(dp, f) for dp, _, fs in os.walk(home) for f in fs if f.endswith(".pem")]
                self.assertEqual(len(keys), 1, keys)
                self.assertIn("PRIVATE KEY", slurp(keys[0]))
                if WINDOWS:
                    acl = subprocess.run(["icacls", keys[0]], capture_output=True, text=True).stdout
                    for broad in ("Everyone", "BUILTIN\\Users", "Authenticated Users"):
                        self.assertNotIn(broad, acl, "the private key is readable by " + broad + ":\n" + acl)
                self.assertEqual(git(work, "status", "--porcelain").stdout.strip(), "")
                shown = git(bare, "show", "--stat", "--format=%s", "main").stdout
                self.assertIn("Add results public key", shown)
                self.assertIn("results_public.pem", shown)
                self.assertEqual(shown.count("|"), 1, "the commit must touch exactly one file:\n" + shown)
                pub = git(bare, "show", "main:results_public.pem").stdout
                self.assertIn("BEGIN PUBLIC KEY", pub); self.assertNotIn("PRIVATE", pub)
                import hashlib
                self.assertNotEqual(hashlib.sha256(pub.replace("\r\n", "\n").encode()).hexdigest(), TEMPLATE_KEY_SHA)
                self.assertNotIn("BEGIN PRIVATE KEY", git(bare, "log", "-p", "main").stdout)

    def test_second_run_keeps_the_key_and_publishes_nothing(self):
        for ps in powershells():
            with self.subTest(shell=ps), tempfile.TemporaryDirectory() as tmp:
                env, work, bare, home, stub = self.build(tmp)
                if not self.home_is_sandboxed(ps, env, home):
                    self.skipTest("this PowerShell does not honour the sandbox home folder")
                run = lambda inp: subprocess.run([ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", SETUP],
                                                 cwd=work, env=env, input=inp, capture_output=True, text=True, timeout=300)
                self.assertEqual(run("yes\nyes\n").returncode, 0)
                key = [os.path.join(dp, f) for dp, _, fs in os.walk(home) for f in fs if f.endswith(".pem")][0]
                before = slurp(key); head = git(bare, "rev-parse", "main").stdout
                second = run("")
                self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
                self.assertEqual(slurp(key), before, "the private key was replaced")
                self.assertEqual(git(bare, "rev-parse", "main").stdout, head, "a second commit was pushed")
                self.assertIn("nothing to commit", second.stdout)


if __name__ == "__main__":
    unittest.main()
