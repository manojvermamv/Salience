"""Offline tests for commit-bound GitHub inspection."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import verify_repository as verifier
else:
    import verify_repository as verifier


class RepositoryRefs(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(directory.name)
        self.enterContext(patch.dict(os.environ, {"GITHUB_TOKEN": "fake-token", "GIT_CONFIG_GLOBAL": os.devnull}))
        self.git("init", "-q")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.org",
                 "commit", "-qm", "fixture", "--allow-empty")
        self.sha = self.git("rev-parse", "HEAD")
        self.urls = []
        self.metadata = {"default_branch": "release/next"}
        self.enterContext(patch.object(verifier, "urlopen", self.respond))
        self.log = io.StringIO()
        self.enterContext(redirect_stdout(self.log))
        self.enterContext(redirect_stderr(self.log))

    def git(self, *args):
        return subprocess.check_output(["git", *args], text=True).strip()

    def respond(self, request, timeout):
        url = request.full_url
        self.urls.append(url)
        if "/check-runs?" in url:
            data = {"check_runs": [{"name": name, "app": {"id": 15368}, "id": 1,
                                    "head_sha": self.sha, "status": "completed", "conclusion": "success"}
                                   for name in ["verify", "p0-regression"]]}
        elif url.endswith("/protection"):
            data = {}
        elif "/rules" in url:
            data = []
        else:
            data = self.metadata
        return io.BytesIO(json.dumps(data).encode())

    def inspect(self, *args):
        with patch.object(sys, "argv", ["verify_repository.py", "--output", "report.json", *args]):
            # Empty branch protection must still hold the merge.
            self.assertEqual(verifier.main(), 1)
        return json.loads(Path("report.json").read_text())

    def test_fork_default_branch_and_commit_bind_every_request(self):
        self.git("remote", "add", "origin", "git@github.com:fork/Project.git")
        report = self.inspect()
        base = "https://api.github.com/repos/fork/Project"
        self.assertIn(base + "/branches/release%2Fnext/protection", self.urls)
        self.assertIn(base + "/rules/branches/release%2Fnext", self.urls)
        self.assertIn(base + "/commits/" + self.sha + "/check-runs?per_page=100", self.urls)
        self.assertTrue(all(url == base or url.startswith(base + "/") for url in self.urls))
        self.assertEqual(report["repository"], "fork/Project")
        self.assertEqual(report["target_branch"], "release/next")
        self.assertEqual(report["commit"], self.sha)
        self.assertEqual(report["ci_status"], "PASS")
        self.assertEqual(report["merge_status"], "HELD")

    def test_https_origin_never_discloses_credentials(self):
        self.git("remote", "add", "origin", "https://user:secret@github.com/team/name.git")
        report = self.inspect()
        self.assertEqual(report["repository"], "team/name")
        for secret in ["secret", "fake-token"]:
            self.assertNotIn(secret, self.log.getvalue() + str(self.urls) + str(report))

    def test_explicit_target_without_origin_or_metadata_and_stale_ci(self):
        self.git("tag", "candidate")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.org",
                 "commit", "-qm", "later", "--allow-empty")
        self.sha = self.git("rev-parse", "HEAD")
        report = self.inspect("--repository", "org/repo", "--target-branch", "stable", "--commit", "candidate")
        self.assertEqual(report["commit"], self.git("rev-parse", "candidate"))
        self.assertEqual(report["ci_status"], "NOT RUN")
        self.assertIn("https://api.github.com/repos/org/repo/branches/stable/protection", self.urls)
        self.assertEqual(len(self.urls), 4)

    def test_invalid_inputs_fail_before_network(self):
        self.git("remote", "add", "origin", "https://secret@github.com.invalid/team/repo")
        for args in [[], ["--repository", "../repo"], ["--repository", "team/repo?query"],
                     ["--repository", "team/repo", "--target-branch", "../other"],
                     ["--repository", "team/repo", "--commit=--all"],
                     ["--repository", "team/repo", "--commit", "HEAD^{tree}"]]:
            with self.subTest(args=args), self.assertRaises(SystemExit):
                self.inspect(*args)
        self.assertFalse(self.urls)
        self.assertNotIn("secret", self.log.getvalue())

    def test_missing_or_invalid_default_branch_stops_inspection(self):
        for self.metadata in [{}, {"default_branch": "bad..branch"}]:
            with self.subTest(metadata=self.metadata), self.assertRaises(SystemExit):
                self.inspect("--repository", "team/repo")
        self.assertEqual(self.urls, ["https://api.github.com/repos/team/repo"] * 2)


if __name__ == "__main__":
    unittest.main()
