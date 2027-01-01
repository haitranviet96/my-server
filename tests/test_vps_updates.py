"""Simulate a trusted GitHub review and isolated VPS application replacements."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from infra.vps import update
from scripts.updates import policy, vps

PINS = """services:
  vaultwarden:
    image: vaultwarden/server:1.37.5@sha256:{}
  uptime-kuma:
    image: louislam/uptime-kuma:2.2.1@sha256:{}
""".format("a" * 64, "b" * 64)
RAW = b"fixture manifest"
DIGEST = "sha256:" + hashlib.sha256(RAW).hexdigest()
REPO = "louislam/uptime-kuma"
OLD = policy.vps_pins(PINS)["uptime-kuma"]
NEW = REPO + ":2.3.0@" + DIGEST


class Pins(unittest.TestCase):
    def test_scan_scope_and_target(self):
        config = json.loads((policy.ROOT / "renovate.json").read_text())
        self.assertIn(policy.VPS_PATH, config["includePaths"])
        self.assertNotIn("infra/vps/compose.yml", config["includePaths"])
        self.assertTrue(config["nix"]["lockFileMaintenance"]["enabled"])
        self.assertIn("infra/flake.nix", config["includePaths"])
        self.assertIn("nix", config["enabledManagers"])
        self.assertEqual(set(policy.VPS_IMAGES.values()), set(update.APPS))
        self.assertEqual(update.COMPOSE_SHA, hashlib.sha256(
            (policy.ROOT / "infra/vps/compose.yml").read_bytes()).hexdigest())
        self.assertEqual(len(vps.requests(True)), 2)
        for old, same in vps.requests(True):
            self.assertEqual(old, same)
            update.parse(json.dumps([old, same]))
        with patch.object(vps, "merged", return_value=("services/glances/compose.yml", OLD, NEW)):
            with self.assertRaises(ValueError):
                vps.requests(False)

    def test_one_exact_version_in_one_manifest(self):
        after = PINS.replace(OLD, NEW)
        self.assertEqual(policy.change(policy.VPS_PATH, PINS, after), (OLD, NEW))
        for bad in (after + "    privileged: true\n", after.replace(REPO, "other/image"),
                    after.replace("2.3.0", "latest"), after.replace("2.3.0", "2.3.0-rc"),
                    after.replace("@" + DIGEST, ""), after.replace("vaultwarden/server:", "wrong:")):
            with self.assertRaises(ValueError):
                policy.change(policy.VPS_PATH, PINS, bad)
        for path in ("infra/vps/compose.yml", "infra/flake.lock"):
            with self.assertRaises(ValueError):
                policy.change(path, PINS, after)

    def test_registry_checks_arm64_and_exact_tag(self):
        info = json.dumps(dict(architecture="arm64", os="linux", config={}))
        with patch.object(policy, "inspect", side_effect=[info, RAW]) as inspect:
            self.assertEqual(policy.release(NEW, "arm64"), (2, 3, 0))
            self.assertEqual(inspect.call_args.args, ("docker.io/" + REPO + ":2.3.0", "--raw", "arm64"))
        with patch.object(policy, "inspect", side_effect=[info, b"another tag"]):
            with self.assertRaisesRegex(ValueError, "tag"):
                policy.release(NEW, "arm64")
        with patch.object(policy, "inspect", return_value=info):
            with self.assertRaisesRegex(ValueError, "platform"):
                policy.release(NEW)
        with patch.object(policy, "release", side_effect=[(2, 2, 1), (2, 3, 0)]) as release:
            policy.verify(OLD, NEW, policy.VPS_PATH)
            release.assert_called_with(NEW, "arm64")

    def test_workflow_credentials_are_separate(self):
        workflow = (policy.ROOT / ".github/workflows/deploy.yml").read_text()
        home, remote = workflow.split("  vps_release:")
        self.assertIn("needs.plan.outputs.target == 'home'", home)
        self.assertNotIn("VPS_UPDATE_KEY", home)
        self.assertIn("needs.plan.outputs.target == 'vps'", remote)
        self.assertIn("vars.VPS_UPDATES_ENABLED == 'true'", remote)
        self.assertNotIn("SOPS_AGE_KEY", remote)
        self.assertIn("scripts.updates.vps --check", remote)


class ForcedCommand(unittest.TestCase):
    def test_reject_untrusted_input(self):
        self.assertEqual(update.parse(json.dumps([OLD, NEW])), (REPO, OLD, NEW))
        for bad in [NEW + "; id", NEW.replace(REPO, "unknown/app"), NEW.replace("2.3.0", "3.0.0"),
                    NEW.replace("2.3.0", "2.1.0"), NEW.replace("2.3.0", "2.3.0-rc"),
                    NEW.replace(DIGEST, OLD.split("@")[1]), NEW.split("@")[0]]:
            with self.assertRaises(ValueError):
                update.parse(json.dumps([OLD, bad]))

    def test_preflight_and_backup_failure_never_write(self):
        with patch.object(update, "check"), patch.object(update, "backup") as backup, \
                patch.object(update, "run") as run:
            update.update(REPO, OLD, OLD)
            backup.side_effect = ValueError("stale backup")
            with self.assertRaisesRegex(ValueError, "stale backup"):
                update.update(REPO, OLD, NEW)
            run.assert_not_called()

    def test_single_service_and_no_automatic_downgrade(self):
        for service, pin in policy.vps_pins(PINS).items():
            repo, version = pin.split(":", 1)
            variable = update.APPS[repo][1]
            old = version.split("@")[0]
            new = repo + ":" + old.split(".")[0] + ".999.0@" + DIGEST
            before = ("cid", "old", {"image": pin})
            target = {"Id": "new", "RepoDigests": [repo + "@" + DIGEST]}
            for fail in (False, True):
                with tempfile.TemporaryDirectory() as directory, patch.object(update, "backup"), \
                        patch.object(update, "check", side_effect=[before, before,
                                     ValueError("unhealthy") if fail else None]), \
                        patch.object(update, "run") as run, \
                        patch.object(update, "config", return_value={"image": new}), \
                        patch.object(update, "image", side_effect=[target, target, {"Id": "old"}]):
                    cwd = Path.cwd()
                    os.chdir(directory)
                    try:
                        Path(".env").write_text(f"OTHER=keep\n{variable}={old}\n")
                        if fail:
                            with self.assertRaisesRegex(ValueError, "unhealthy"):
                                update.update(repo, pin, new)
                        else:
                            update.update(repo, pin, new)
                        self.assertEqual(Path(".env").read_text(),
                                         f"OTHER=keep\n{variable}={new.split(':', 1)[1]}\n")
                    finally:
                        os.chdir(cwd)
                    calls = [c.args for c in run.call_args_list if "up" in c.args]
                    self.assertEqual(len(calls), 1)
                    self.assertEqual(calls[0][-1], service)
                    self.assertIn("--no-deps", calls[0])
                    self.assertIn("never", calls[0])
