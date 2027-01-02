import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts.deploy import nixos
from scripts.updates import policy, vps


class ManualWorkflows(unittest.TestCase):
    def test_dispatch_guards(self):
        for name in ("nixos", "vps"):
            workflow = (policy.ROOT / f".github/workflows/manual-{name}.yml").read_text()
            for guard in ("workflow_dispatch:", "default: verify", "group: deploy-home\n  queue: max",
                          "github.ref == 'refs/heads/main'", "uses: ./.github/workflows/validate.yml",
                          "ref: refs/heads/main", '$(git rev-parse HEAD) != "$GITHUB_SHA"'):
                self.assertIn(guard, workflow)
            self.assertNotIn("SOPS_AGE_KEY", workflow)
            if name == "nixos":
                self.assertNotIn("secrets.", workflow)
                self.assertIn("needs.validate.outputs.toplevel", workflow)
            else:
                self.assertIn("vars.VPS_UPDATES_ENABLED != 'true'", workflow)
                self.assertIn("fetch-depth: 0", workflow)
                self.assertIn("needs: [validate, release]", workflow)
                self.assertEqual(workflow.count("secrets.VPS_UPDATE_KEY"), 1)
                for service in policy.VPS_IMAGES:
                    self.assertIn(f"          - {service}\n", workflow)

    def test_verify_does_not_stage_and_deploy_allows_pending_reboot(self):
        with patch.object(nixos, "stage") as stage, patch.object(Path, "resolve",
                side_effect=[Path("/new"), Path("/old"), Path("/old")] * 2):
            nixos.execute("deploy", "revision", "/new")
            with self.assertRaises(SystemExit):
                nixos.execute("verify", "revision", "/new")
            with self.assertRaises(SystemExit):
                nixos.execute("switch", "revision", "/new")
            stage.assert_called_once_with("revision", "/new")

    def test_only_current_matching_build_can_be_staged(self):
        revision = "a" * 40
        target = "/nix/store/" + "b" * 32 + "-nixos-system-test"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            commands = {
                "git": '''case "$1" in
                  clone) mkdir "${@: -1}" ;;
                  rev-parse) echo "$HEAD_SHA" ;;
                  ls-remote) printf '%s\\trefs/heads/main\\n' "$MAIN_SHA" ;;
                  *) exit 1 ;;
                esac''',
                "nix": 'test "$1" = build',
                "readlink": 'echo "$SYSTEM"',
                "nixos-rebuild": 'echo "$@" >> "$LOG"',
            }
            for name, body in commands.items():
                program = root / name
                program.write_text("#!/usr/bin/env bash\n" + body + "\n")
                program.chmod(0o700)
            log = root / "calls"
            env = dict(os.environ, PATH=directory + ":" + os.environ["PATH"], LOG=str(log),
                       HEAD_SHA=revision, MAIN_SHA=revision, SYSTEM=target)
            for overrides, reply in [({"HEAD_SHA": "stale"}, "y"), ({"MAIN_SHA": "moved"}, "y"),
                                     ({"SYSTEM": "/other"}, "y"), ({}, ""), ({}, "y")]:
                result = subprocess.run(["bash", policy.ROOT / "infra/modules/stage-nixos.sh"],
                                        input=f"{revision} {target}\n{reply}", env=env | overrides,
                                        text=True, capture_output=True, timeout=5)
                if overrides or not reply:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse(log.exists())
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, "?1")
                    self.assertEqual(log.read_text(), "boot --no-write-lock-file --flake ./infra#myserver\n")


class ManualVPS(unittest.TestCase):
    def test_verify_uses_identical_pins_and_deploy_requires_matching_repo(self):
        pins = policy.vps_pins((policy.ROOT / policy.VPS_PATH).read_text())
        for service, pin in pins.items():
            self.assertEqual(vps.manual_request("verify", service, None), [pin, pin])
            wrong = next(other for other in pins.values() if other != pin)
            for previous in (wrong, None, pin, "latest"):
                with self.assertRaises(ValueError):
                    vps.manual_request("deploy", service, previous)
        with self.assertRaises(ValueError):
            vps.manual_request("deploy", "caddy", None)

    def test_plan_checks_previous_release_and_arm64_policy(self):
        after = (policy.ROOT / policy.VPS_PATH).read_text()
        new = policy.vps_pins(after)["vaultwarden"]
        old = "vaultwarden/server:1.0.0@sha256:" + "a" * 64
        before = after.replace(new, old)
        with patch.object(subprocess, "check_output", side_effect=["abc", before, after]) as git, \
                patch.object(vps, "verify") as verify:
            previous = vps.previous_release("vaultwarden")
            self.assertIn("--first-parent", git.call_args_list[0].args[0])
            self.assertIn(new, git.call_args_list[0].args[0])
            self.assertIn("abc^1:" + policy.VPS_PATH, git.call_args_list[1].args[0])
            verify.assert_called_once_with(old, new, policy.VPS_PATH)
            self.assertEqual(vps.manual_request("deploy", "vaultwarden", previous), [old, new])
