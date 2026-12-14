"""Supply-chain guards for .github/workflows (offline, no network).

- Every `uses:` is pinned to a full 40-hex commit SHA: a tag (@v4) can be moved to other code,
  and the agent steps of these workflows hold the Claude credential.
- Every workflow declares `permissions:` at the top level, so the GITHUB_TOKEN never falls back
  to the repository's default (which can be read/write).
"""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
USES = re.compile(r"^\s*(?:-\s*)?uses:\s*([^\s#]+)")


class WorkflowPins(unittest.TestCase):
    def test_there_are_workflows(self):
        self.assertTrue(WORKFLOWS, "no workflow found: the checks below would pass on nothing")

    def test_every_action_is_pinned_to_a_commit_sha(self):
        seen = 0
        for wf in WORKFLOWS:
            for n, line in enumerate(wf.read_text(encoding="utf-8").splitlines(), 1):
                m = USES.match(line)
                if not m:
                    continue
                ref = m.group(1)
                if ref.startswith("./") or ref.startswith("docker://"):
                    continue
                seen += 1
                self.assertRegex(ref, r"@[0-9a-f]{40}$", f"{wf.name}:{n} is not pinned to a commit SHA: {ref}")
        self.assertGreater(seen, 0, "no `uses:` line was found: the pattern no longer matches the files")

    def test_every_workflow_declares_top_level_permissions(self):
        for wf in WORKFLOWS:
            text = wf.read_text(encoding="utf-8")
            self.assertRegex(text, r"(?m)^permissions:", f"{wf.name} has no top-level permissions block")


if __name__ == "__main__":
    unittest.main()
