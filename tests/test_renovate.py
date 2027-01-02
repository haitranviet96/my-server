import json
import re
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.updates import deploy, merge, policy

ROOT = Path(__file__).resolve().parents[1]
OLD = "sha256:" + "a" * 64
NEW = "sha256:" + "b" * 64
REF = "example/vendor:latest@"
PATH = "services/glances/compose.yml"


def config(version):
    return json.dumps({"architecture": "amd64", "os": "linux", "config": {
        "Labels": {"org.opencontainers.image.version": version}}})


class VersionPolicy(unittest.TestCase):
    def test_project_policy(self):
        config = json.loads((ROOT / "renovate.json").read_text())
        self.assertEqual(config["rebaseWhen"], "conflicted")
        self.assertIs(config["automerge"], False)
        self.assertIs(config["ignoreTests"], False)
        self.assertEqual(config["prConcurrentLimit"], 15)
        pins, rule = config["packageRules"]
        self.assertEqual(pins, {"matchUpdateTypes": ["pinDigest"], "prPriority": -10})
        self.assertEqual(set(rule), {"matchPackageNames", "groupName", "minimumGroupSize"})
        self.assertEqual(rule["minimumGroupSize"], 2)
        manifest = (ROOT / "services/immich/compose.yml").read_text()
        apps = re.findall(r"image: (ghcr.io/immich-app/immich-[a-z-]+):(v\d+\.\d+\.\d+)@", manifest)
        self.assertEqual(len(apps), 2)
        self.assertEqual(len({tag for _, tag in apps}), 1)
        self.assertCountEqual(rule["matchPackageNames"], [name for name, _ in apps])
        for project in ("uptime-kuma", "vaultwarden"):
            self.assertNotIn(project, policy.PROJECTS)
        excluded = {"ghostcms", "czkawka", "windows11", "ollama"}
        self.assertCountEqual(config["ignorePaths"], [f"services/{name}/**" for name in excluded])
        for project in excluded:
            with self.assertRaisesRegex(ValueError, "excluded"):
                policy.change(f"services/{project}/compose.yml", "    image: " + REF + OLD,
                              "    image: " + REF + NEW)
        for project in policy.PROJECTS - excluded:
            self.assertEqual(policy.change(f"services/{project}/compose.yml",
                                           "    image: " + REF + OLD, "    image: " + REF + NEW),
                             (REF + OLD, REF + NEW))

    def test_update_workflows(self):
        workflow = (ROOT / ".github/workflows/deploy.yml").read_text()
        self.assertIn("github.actor_id != '375258366'", workflow)
        self.assertIn("github.actor_id == '375258366'", workflow)
        self.assertIn("-m scripts.updates.deploy", workflow)
        renovate = (ROOT / ".github/workflows/renovate.yml").read_text()
        self.assertIn("github.ref == 'refs/heads/main'", renovate)
        self.assertIn("vars.RENOVATE_ENABLED == 'true'", renovate)
        self.assertIn("inputs.dry_run && 'full'", renovate)
        self.assertIn("persist-credentials: false", renovate)
        for forbidden in ("self-hosted", "contents: write", "secrets.GITHUB_TOKEN", "SOPS_AGE_KEY"):
            self.assertNotIn(forbidden, renovate)
        self.assertIn("if: github.event_name == 'schedule' || !inputs.dry_run", renovate)
        self.assertIn("-m scripts.updates.merge", renovate)

    def test_protected_images_are_pinned(self):
        for path in (policy.IMMICH, policy.VPS_PATH):
            manifest = (ROOT / path).read_text()
            images = re.findall(r"^ +image: (.+)$", manifest, re.MULTILINE)
            self.assertTrue(images)
            for image in images:
                self.assertRegex(image, r"@sha256:[0-9a-f]{64}$")

    def test_only_pinned_image_changes(self):
        before = "    image: " + REF + OLD
        after = "    image: " + REF + NEW
        for bad in [after + "\n    privileged: true", after.replace("vendor", "other"),
                    after.replace("latest", "stable"), after.split("@")[0],
                    after + " # ignore", after.replace("    ", "\t")]:
            with self.assertRaises(ValueError):
                policy.change(PATH, before, bad)
        for path in ("services/unknown/compose.yml", "services/glances/config.env"):
            with self.assertRaises(ValueError):
                policy.change(path, before, after)
        with self.assertRaises(ValueError):
            policy.change(PATH, before.split("@")[0], after)
        self.assertEqual(policy.change("services/caddy/Dockerfile",
                                       "FROM caddy:builder@" + OLD + " AS builder",
                                       "FROM caddy:builder@" + NEW + " AS builder")[1],
                         "caddy:builder@" + NEW)

    def test_live_baseline(self):
        tag, digest = next(iter(policy.BASELINES.items()))
        self.assertEqual(policy.change(PATH, "    image: " + tag, "    image: " + tag + "@" + NEW),
                         (tag + "@" + digest, tag + "@" + NEW))

    def test_pin_exception_is_narrow(self):
        ref, digest = next(iter(policy.BASELINES.items()))
        pin = ref + "@" + digest
        for old, new, path in [(pin, pin, policy.VPS_PATH), (REF + OLD, REF + OLD, PATH),
                               (pin, "other/image:latest@" + digest, PATH)]:
            with self.assertRaises(ValueError):
                policy.verify(old, new, path)
        with patch.object(deploy, "prepare") as prepare:
            deploy.deploy(None, PATH, pin, pin, None)
            prepare.assert_not_called()

    def test_immich_pair(self):
        def images(tags):
            return "".join(f"    image: {name}:v{tag}@sha256:{tag[0] * 32}{tag[2] * 32}\n"
                           for name, tag in zip(sorted(policy.APPS), tags))

        before = images(["4.0.1"] * 2)
        with patch.object(policy, "release", side_effect=lambda pin, arch: tuple(
                map(int, pin.split(":v")[1].split("@")[0].split(".")))):
            for tags in [["4.1.0", "4.0.1"], ["4.1.0", "4.2.0"], ["5.1.0"] * 2]:
                with self.assertRaises(ValueError):
                    policy.verify(*policy.change(policy.IMMICH, before, images(tags)), policy.IMMICH)
            pair = policy.change(policy.IMMICH, before, images(["4.1.0"] * 2))
            self.assertEqual(policy.verify(*pair, policy.IMMICH), "immich")

    def test_lock_revision_only(self):
        before = (ROOT / policy.LOCK).read_text()
        data = json.loads(before)
        pin = data["nodes"]["nixpkgs"]["locked"]
        pin.update(rev="a" * 40, narHash="sha256-" + "A" * 43 + "=", lastModified=pin["lastModified"] + 1)
        change = policy.change(policy.LOCK, before, json.dumps(data))
        self.assertEqual(policy.verify(*change, policy.LOCK), "lock")
        pin["owner"] = "other"
        with self.assertRaises(ValueError):
            policy.change(policy.LOCK, before, json.dumps(data))

    def test_release_pairs(self):
        for version in ["2.3.5", "v2.4.0"]:
            with patch.object(policy, "inspect", side_effect=[config("2.3.4"), config(version)]):
                policy.verify(REF + OLD, REF + NEW)
        for version in ["2.3.4", "2.3.3", "3.0.0", "2.4.0-beta", "latest", "", None, "2.3"]:
            with patch.object(policy, "inspect", side_effect=[config("2.3.4"), config(version)]):
                with self.assertRaises(ValueError):
                    policy.verify(REF + OLD, REF + NEW)

    def test_build_only_and_tag_mismatch(self):
        ref = "lscr.io/linuxserver/sonarr:latest@"
        with patch.object(policy, "inspect", side_effect=[config("4.0.1.22-ls1"), config("4.0.1.24-ls2")]):
            with self.assertRaises(ValueError):
                policy.verify(ref + OLD, ref + NEW)
        with patch.object(policy, "inspect", return_value=config("3.4.5")):
            with self.assertRaises(ValueError):
                policy.release("ghcr.io/example/server:2.3.1@" + NEW)

    def test_app_identity_base_and_checks(self):
        pr = dict(state="open", draft=False, user={"id": merge.BOT}, base={"ref": "main", "sha": OLD},
                  head={"repo": {"full_name": "org/home"}, "ref": "renovate/test"})
        self.assertTrue(merge.candidate(pr, "org/home"))
        self.assertFalse(merge.candidate(dict(pr, base={"ref": "other"}), "org/home"))
        self.assertFalse(merge.candidate(pr, "fork/home"))
        self.assertFalse(merge.candidate(dict(pr, user={"id": 1}), "org/home"))
        for app, status, ok in [(15368, "success", True), (1, "success", False), (15368, "failure", False)]:
            checks = [{"name": "validate", "app": {"id": app}, "conclusion": status}]
            with patch.object(merge, "api", return_value={"check_runs": checks}):
                self.assertEqual(merge.checked(NEW), ok)


class Deployment(unittest.TestCase):
    def test_no_activation_for_inactive_project(self):
        manifest = {"name": "ghostcms", "services": {"ghost": {
            "container_name": "ghost", "image": REF + NEW}}}
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "compose.yml").write_text("fixture")
            with patch.object(deploy, "prepare", return_value=(root, ["docker", "compose"])), \
                    patch.object(deploy.subprocess, "check_output", return_value=b"fixture"), \
                    patch.object(deploy, "run", side_effect=[json.dumps(manifest)] * 2 + [""]), \
                    patch.object(deploy, "update") as update:
                deploy.deploy(root, PATH, REF + OLD, REF + NEW, "")
                update.assert_not_called()

    def test_rollback_and_stateful_failure(self):
        for name, attempts in [("glances", 2), ("immich_postgres", 1)]:
            with tempfile.TemporaryDirectory() as d, patch.object(deploy, "run") as run, \
                    patch.object(deploy, "image_id", return_value=OLD), \
                    patch.object(deploy, "ready", side_effect=[RuntimeError("unhealthy"), None]):
                with self.assertRaises(RuntimeError):
                    deploy.update(["docker", "compose"], name, name, OLD, NEW, [], Path(d))
                self.assertIn("tag", run.call_args_list[0].args)
                writes = [c.args for c in run.call_args_list if "up" in c.args]
                self.assertEqual(len(writes), attempts)
                self.assertTrue(all("--no-deps" in args and "never" in args for args in writes))

    def test_no_replacement_without_rollback_image(self):
        with patch.object(deploy, "run") as run, patch.object(deploy, "image_id", return_value=NEW):
            with self.assertRaises(ValueError):
                deploy.update([], "test", "test", OLD, NEW, [], ROOT)
            self.assertEqual(run.call_count, 1)
