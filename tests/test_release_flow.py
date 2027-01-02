"""Exercise review, merge and push verification with a local Git remote."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts.updates import merge, policy, vps

REPO = "test/server"
IMAGE = "services/glances/compose.yml"
CHECK = {"context": "validate", "integration_id": 15368}


class ReleaseFlow(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(temp.name)
        # Keep simulated merge decisions in the fixture, away from the CI job summary.
        self.enterContext(patch.dict(os.environ, GITHUB_STEP_SUMMARY="test-summary",
                                    GITHUB_OUTPUT="test-output"))
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.git("remote", "add", "origin", temp.name)
        self.pins = (policy.ROOT / policy.VPS_PATH).read_text()
        for path, data in [(IMAGE, "    image: nicolargo/glances:latest@sha256:" + "a" * 64),
                           (policy.VPS_PATH, self.pins), ("infra/flake.lock", "{}")]:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(data)
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD")
        self.merges = []
        self.comments = []

    def git(self, *args):
        return subprocess.check_output(["git", *args], text=True, stderr=subprocess.PIPE).strip()

    def api(self, path, *args):
        if path.startswith("issues/1/comments?"):
            return self.comments
        if path == "issues/1/comments":
            self.assertEqual(args[:3], ("-X", "POST", "-f"))
            self.comments.append(dict(id=12, user={"id": merge.BOT}, body=args[-1][5:]))
            return {}
        if path.startswith("pulls?"):
            return [self.pr]
        if path == "pulls/1":
            return self.pr
        if path == f"commits/{self.head}/check-runs":
            return {"check_runs": [{"name": "validate", "app": {"id": 15368}, "conclusion": "success"}]}
        if path == "rules/branches/main":
            return [{"type": "required_status_checks", "parameters": {
                "strict_required_status_checks_policy": False, "required_status_checks": [CHECK]}}]
        if path == "branches/main":
            return {"commit": {"sha": self.git("rev-parse", "main")}}
        self.assertEqual(path, "pulls/1/merge")
        self.assertEqual(args, ("-X", "PUT", "-f", "merge_method=squash", "-f", "sha=" + self.head))
        self.git("merge", "--squash", self.head)
        self.git("commit", "-qm", "squashed release")
        self.merges.append(self.head)
        return {"merged": True, "sha": self.git("rev-parse", "main")}

    def candidate(self, path, data):
        self.git("switch", "-qc", "renovate/test")
        Path(path).write_text(data)
        self.git("commit", "-qam", "release")
        self.head = self.git("rev-parse", "HEAD")
        self.git("update-ref", "refs/pull/1/head", self.head)
        self.git("switch", "-q", "main")
        self.pr = dict(state="open", number=1, draft=False, user={"id": merge.BOT},
                       base={"ref": "main", "sha": self.base}, mergeable_state="clean",
                       head={"repo": {"full_name": REPO}, "ref": "renovate/test", "sha": self.head})

    def scan(self, enabled=False, arch="amd64", version="1.2.4"):
        with patch.dict(os.environ, GITHUB_SHA=self.base, GITHUB_REPOSITORY=REPO,
                        VPS_UPDATES_ENABLED=str(enabled).lower(), BEFORE=self.base), \
                patch.object(merge, "api", side_effect=self.api), \
                patch.object(policy, "release", side_effect=[(1, 2, 3), tuple(map(int, version.split(".")))] * 2) as read:
            merge.main()
            if not self.merges:
                return
            self.assertEqual(self.merges, [self.head])
            path, old, new = policy.merged()
            policy.verify(old, new, path)
            self.assertEqual([call.args for call in read.call_args_list], [(old, arch), (new, arch)] * 2)
            if arch == "arm64":
                self.assertEqual(vps.requests(False), [[old, new]])
            return path

    def test_recorded_pin_merges_without_deployment(self):
        ref, digest = next(iter(policy.BASELINES.items()))
        line = "    image: " + ref
        Path(IMAGE).write_text(line)
        self.git("commit", "-qam", "unpinned image")
        self.base = self.git("rev-parse", "HEAD")
        self.candidate(IMAGE, line + "@" + digest)
        with patch.dict(os.environ, GITHUB_SHA=self.base, GITHUB_REPOSITORY=REPO,
                        BEFORE=self.base, GITHUB_STEP_SUMMARY="summary", GITHUB_OUTPUT="output"), \
                patch.object(merge, "api", side_effect=self.api), patch.object(policy, "release") as read:
            merge.main()
            read.assert_not_called()
            self.assertEqual(self.merges, [self.head])
            self.assertIn("#1 — Merged initial pin", Path("summary").read_text())
            subprocess.run([sys.executable, policy.__file__], check=True)
            self.assertEqual(Path("output").read_text(), "target=pin\n")

    def test_two_unrelated_merges_reuse_validated_heads(self):
        self.candidate(IMAGE, Path(IMAGE).read_text().replace("a" * 64, "b" * 64))
        first = self.pr
        first["head"]["ref"] = "renovate/first"
        self.git("branch", "-m", "renovate/test", "renovate/first")
        self.git("switch", "-qc", "renovate/second")
        pin = policy.vps_pins(self.pins)["vaultwarden"]
        Path(policy.VPS_PATH).write_text(self.pins.replace(pin, "vaultwarden/server:1.999.0@sha256:" + "c" * 64))
        self.git("commit", "-qam", "second")
        stale = self.git("rev-parse", "HEAD")
        self.git("update-ref", "refs/pull/2/head", stale)
        self.git("switch", "-q", "main")
        second = dict(first, number=2, head=dict(first["head"], sha=stale, ref="renovate/second"))
        checks = []

        def api(path, *args):
            if path.startswith("pulls?"):
                return [first, second]
            if path == "pulls/2":
                # GitHub retains the original base SHA after the first PR merges.
                self.assertNotEqual(second["base"]["sha"], self.git("rev-parse", "main"))
                return second
            self.assertNotEqual(path, "pulls/2/update-branch")
            if path.startswith("commits/"):
                self.head = path.split("/")[1]
                checks.append(self.head)
            return self.api(path.replace("pulls/2/merge", "pulls/1/merge"), *args)

        with patch.dict(os.environ, GITHUB_SHA=self.base, GITHUB_REPOSITORY=REPO,
                        VPS_UPDATES_ENABLED="true"), patch.object(merge, "api", side_effect=api), \
                patch.object(merge.time, "sleep"), \
                patch.object(policy, "release", side_effect=[(1, 2, 3), (1, 2, 4)] * 2):
            merge.main()
        self.assertEqual(stale, second["head"]["sha"])
        self.assertEqual(checks, [first["head"]["sha"], second["head"]["sha"]])
        self.assertEqual(self.merges, checks)
        self.assertEqual(self.git("branch", "--list", "renovate/*"), "")
        self.assertEqual(self.git("rev-parse", "HEAD~2"), self.base)

    def test_related_changes_refresh_before_validation(self):
        self.candidate(IMAGE, Path(IMAGE).read_text().replace("a" * 64, "b" * 64))
        stale = self.head
        Path("services/glances/config.yml").write_text("changed")
        self.git("add", ".")
        self.git("commit", "-qm", "related config")
        self.base = self.pr["base"]["sha"] = self.git("rev-parse", "HEAD")

        def api(path, *args):
            if path == "pulls/1/update-branch":
                self.assertEqual(args[-1], "expected_head_sha=" + stale)
                self.git("switch", "-q", "renovate/test")
                self.git("merge", "-qm", "refresh", "main")
                self.head = self.pr["head"]["sha"] = self.git("rev-parse", "HEAD")
                self.git("update-ref", "refs/pull/1/head", self.head)
                self.git("switch", "-q", "main")
                return {}
            self.assertNotEqual(path, f"commits/{stale}/check-runs")
            return self.api(path, *args)

        with patch.dict(os.environ, GITHUB_SHA=self.base, GITHUB_REPOSITORY=REPO), \
                patch.object(merge, "api", side_effect=api), patch.object(merge.time, "sleep"), \
                patch.object(policy, "release", side_effect=[(1, 2, 3), (1, 2, 4)]):
            merge.main()
        self.assertNotEqual(stale, self.head)
        self.assertEqual(self.merges, [self.head])

    def test_shared_inputs(self):
        for path in ("README.md", "docs/updates.md", "services/sonarr/compose.yml"):
            self.assertFalse(merge.related(IMAGE, path))
        for path in ("services/docker.env", "scripts/updates/policy.py", ".github/workflows/validate.yml",
                     policy.LOCK, "services/glances/config.yml"):
            self.assertTrue(merge.related(IMAGE, path))

    def test_cleanup_preserves_reused_branch(self):
        self.candidate(IMAGE, Path(IMAGE).read_text().replace("a" * 64, "b" * 64))
        # Simulate a different branch tip at cleanup time.
        self.git("update-ref", "refs/heads/renovate/test", self.base)
        self.assertEqual(self.scan(), IMAGE)
        self.assertEqual(self.git("rev-parse", "renovate/test"), self.base)
        self.assertIn("Check branch cleanup", Path("test-summary").read_text())

    def test_home_patch_and_major(self):
        self.candidate(IMAGE, Path(IMAGE).read_text().replace("a" * 64, "b" * 64))
        with patch.dict(os.environ, GITHUB_STEP_SUMMARY="summary"):
            self.assertIsNone(self.scan(version="2.0.0"))
            self.assertIn("1.2.3 → 2.0.0", self.comments[0]["body"])
            self.assertIn("#1 — Held for review", Path("summary").read_text())
            self.assertIn("not a stable patch or minor upgrade", Path("summary").read_text())
        self.assertEqual(self.scan(), IMAGE)

    def test_hold_comment_is_owned_and_reused(self):
        self.comments.append(dict(id=11, user={"id": 1}, body=merge.MARKER))
        with patch.object(merge, "api", side_effect=self.api) as api:
            merge.comment(1, "missing version")
            merge.comment(1, "missing version")
            self.assertEqual(len(self.comments), 2)
            api.side_effect = [self.comments, {}]
            merge.comment(1, "missing baseline")
            self.assertEqual(api.call_args.args[:3], ("issues/comments/12", "-X", "PATCH"))
            self.assertIn("Missing baseline", api.call_args.args[-1])

    def test_pending_checks_retried(self):
        self.candidate(IMAGE, Path(IMAGE).read_text().replace("a" * 64, "b" * 64))
        self.pr["mergeable_state"] = "blocked"
        with patch.object(merge.time, "sleep", side_effect=lambda _: self.pr.update(mergeable_state="clean")) as wait:
            self.assertEqual(self.scan(), IMAGE)
            wait.assert_called_once_with(20)

    def test_pending_checks_cannot_wait_forever(self):
        self.candidate(IMAGE, Path(IMAGE).read_text().replace("a" * 64, "b" * 64))
        self.pr["mergeable_state"] = "blocked"
        with patch.object(merge.time, "monotonic", side_effect=[0, 301]), patch.object(merge.time, "sleep") as wait:
            self.assertIsNone(self.scan())
            wait.assert_not_called()

    def test_vps_gate_and_minor(self):
        pin = policy.vps_pins(self.pins)["vaultwarden"]
        new = "vaultwarden/server:1.999.0@sha256:" + "c" * 64
        self.candidate(policy.VPS_PATH, self.pins.replace(pin, new))
        self.assertIsNone(self.scan())
        self.assertEqual(self.scan(True, "arm64", "1.3.0"), policy.VPS_PATH)

    def test_invalid_nix_lock_is_held(self):
        self.candidate("infra/flake.lock", json.dumps({"version": 7}))
        self.assertIsNone(self.scan(True))
