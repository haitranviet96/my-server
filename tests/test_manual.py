import json
import unittest
from unittest.mock import patch

from scripts.deploy import manual


class ManualDeployment(unittest.TestCase):
    def test_choices_and_queue(self):
        workflow = (manual.ROOT / ".github/workflows/manual.yml").read_text()
        options = workflow.split("options:\n", 1)[1].split("      action:", 1)[0]
        services = [line.strip().removeprefix("- ") for line in options.splitlines()]
        self.assertEqual(services, sorted(manual.inventory(manual.ROOT)))
        for guard in ("default: verify", "group: deploy-home\n  queue: max",
                      "github.ref == 'refs/heads/main'", "needs: validate",
                      "ref: refs/heads/main", '$(git rev-parse HEAD) != "$GITHUB_SHA"'):
            self.assertIn(guard, workflow)

    def test_verify_never_deploys(self):
        with patch.object(manual, "verify") as verify, patch.object(manual, "script") as script, \
                patch.object(manual, "prepare") as prepare:
            for service in manual.inventory(manual.ROOT):
                manual.execute("verify", service, "")
                verify.assert_called_with(service)
            script.assert_not_called()
            prepare.assert_not_called()

    def test_explicit_media_deployment(self):
        with patch.object(manual, "verify") as verify, patch.object(manual, "script") as script:
            manual.execute("deploy", "prowlarr", "")
            script.assert_called_once_with("media", "prowlarr", "--deploy")
            verify.assert_called_once_with("prowlarr")
            for service in ("caddy", "netdata", "frigate", "portainer", "windows11", "../foo"):
                with self.assertRaises(ValueError):
                    manual.execute("deploy", service, "")

    def test_immich_rollout_excludes_dependencies(self):
        keys = ("immich-server", "immich-machine-learning", "redis", "database")
        config = {"name": "immich", "services": {
            key: {"container_name": key, "image": key + ":v1@" + "sha256:" + "a"*64,
                  "volumes": []} for key in keys}}
        live = {"State": {"Running": True}, "Image": "old", "Id": "id", "Mounts": []}
        with patch.object(manual, "live_container", return_value=live), \
                patch.object(manual, "inspect", return_value=live), \
                patch.object(manual, "image_id", return_value="old") as image, \
                patch.object(manual, "run", return_value=json.dumps(config)) as run:
            manual.rollout("immich", ["compose"])
            up = run.call_args.args
            self.assertEqual(up[:2], ("compose", "up"))
            self.assertIn("--no-deps", up)
            self.assertEqual(up[-2:], keys[:2])
            self.assertFalse(set(keys[2:]).intersection(up))
            manual.rollout("immich", ["compose"], include_valkey=True)
            self.assertEqual(run.call_args.args[-3:], ("redis", *keys[:2]))
            self.assertNotIn("database", run.call_args.args)
            image.return_value = "different"
            run.reset_mock()
            with self.assertRaises(ValueError):
                manual.rollout("immich", ["compose"])
            self.assertEqual(run.call_count, 1)
