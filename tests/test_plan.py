import unittest
from pathlib import Path

from scripts.deploy.plan import (
    automatic, gateway_checks, host_changed, inventory, protected_checks, select, video_checks,
)
from scripts.updates.policy import PROJECTS


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"
DEPLOY = (WORKFLOWS / "deploy.yml").read_text()


class HomePlan(unittest.TestCase):
    def test_host_inputs_only_verify(self):
        for path in ("infra/flake.nix", "infra/flake.lock", "infra/secrets.yaml",
                     "infra/modules/storage/btrbk.conf", "infra/modules/recover-gateway.sh",
                     "infra/modules/stage-nixos.sh", "scripts/backup/gdrive-sync.sh"):
            with self.subTest(path=path):
                self.assertTrue(host_changed({path}))
                self.assertEqual(automatic(ROOT, {path}), [])
        self.assertFalse(host_changed({"infra/vps/test.nix"}))

    def test_manual_and_vps_changes_do_not_select_home_services(self):
        changes = {
            "services/windows11/compose.yml", "services/ghostcms/config.env",
            "services/uptime-kuma/compose.yml", "services/vaultwarden/config.env",
            "infra/vps/compose.yml", ".github/workflows/deploy.yml",
        }
        self.assertEqual(select(ROOT, changes), ([], False))

    def test_gateway_config_only_selects_verification(self):
        changes = {"infra/vps/home-gateway.Caddyfile"}
        self.assertEqual(gateway_checks(ROOT, changes), ["vps-home-gateway"])
        self.assertEqual(select(ROOT, changes), ([], False))

    def test_shared_settings_only_reach_consumers(self):
        changes = {"services/docker.env"}
        self.assertEqual(automatic(ROOT, changes), [
            "scrutiny", "prowlarr", "qbittorrent", "radarr", "sonarr", "bazarr", "speedtest-tracker",
        ])
        self.assertEqual(video_checks(ROOT, changes), ["jellyfin"])
        self.assertEqual(protected_checks(ROOT, changes), ["immich"])
        self.assertEqual(gateway_checks(ROOT, changes), [])
        self.assertFalse(host_changed(changes))

    def test_mixed_push_separates_deployment_from_verification(self):
        changes = {
            "services/frigate/hwaccel.yml", "services/jellyfin/transcode.yml",
            "services/caddy/Caddyfile", "services/seerr/compose.yml",
            "services/immich/config.env", "services/radarr/compose.yml", "infra/flake.nix",
        }
        self.assertEqual(automatic(ROOT, changes), ["radarr"])
        self.assertEqual(video_checks(ROOT, changes), ["frigate", "jellyfin"])
        self.assertEqual(gateway_checks(ROOT, changes), ["seerr", "caddy"])
        self.assertEqual(protected_checks(ROOT, changes), ["immich"])
        self.assertTrue(host_changed(changes))

    def test_only_approved_services_deploy_automatically(self):
        allowed = {
            "glances", "flaresolverr", "filebrowser", "scrutiny", "speedtest-tracker",
            "prowlarr", "qbittorrent", "radarr", "sonarr", "bazarr",
        }
        for name in inventory(ROOT):
            self.assertEqual(automatic(ROOT, {f"services/{name}/compose.yml"}),
                             [name] if name in allowed else [])

    def test_explicit_service_selection(self):
        for name in inventory(ROOT):
            self.assertEqual(select(ROOT, set(), name), ([name], False))
        for name in ("../", "unknown", "vaultwarden", "uptime-kuma", "windows11", "foo bar"):
            with self.assertRaises(ValueError):
                select(ROOT, set(), name)


class WorkflowSafety(unittest.TestCase):
    def test_push_paths_match_inventory_and_host_inputs(self):
        paths = DEPLOY.split("    paths:\n", 1)[1].split("\npermissions:", 1)[0]
        paths = [line.strip().removeprefix("- ").strip("'\"") for line in paths.splitlines() if line.strip()]
        self.assertCountEqual(paths, [
            *(f"services/{project}/**" for project in PROJECTS),
            "services/docker.env", "infra/**/*.nix", "infra/**/*.lock", "infra/**/*.conf",
            "infra/**/secrets.yaml", "infra/modules/recover-gateway.sh", "infra/modules/stage-nixos.sh",
            "!infra/vps/**", "infra/vps/images/compose.yml",
            "infra/vps/home-gateway.Caddyfile", "scripts/backup/gdrive-sync.sh",
        ])

    def test_home_queue_policy(self):
        # actionlint currently needs an exception for queue: max.
        policy = DEPLOY.split("concurrency:", 1)[1].split("jobs:", 1)[0]
        self.assertEqual(policy.split(), ["group:", "deploy-home", "queue:", "max"])

    def test_untrusted_changes_stay_off_the_home_runner(self):
        validation = (WORKFLOWS / "validate.yml").read_text()
        self.assertIn("pull_request:", validation)
        self.assertIn("runs-on: ubuntu-latest", validation)
        self.assertNotIn("self-hosted", validation)
        self.assertNotIn("secrets.", validation)
        self.assertIn("branches: [main]", DEPLOY)
        self.assertIn("if: github.ref == 'refs/heads/main'", DEPLOY)
        self.assertIn("if: github.event_name == 'push'", DEPLOY)
        self.assertIn("needs: validate", DEPLOY)
        self.assertIn("--automatic", DEPLOY)
        for group in ("video", "protected", "gateway"):
            self.assertIn(f"bash scripts/deploy/verify-{group}.sh", DEPLOY)

    def test_home_verification_has_no_secrets_or_rebuild_access(self):
        public, speedtest = DEPLOY.split("- name: Deploy Speedtest Tracker")
        self.assertNotIn("secrets.", public.split("\njobs:", 1)[1])
        self.assertIn("secrets.SOPS_AGE_KEY", speedtest)
        host = DEPLOY.split("  verify_host:\n")[1].split("  verify_video:")[0]
        self.assertIn("needs.plan.outputs.verify_host == 'true'", host)
        self.assertIn("needs.validate.outputs.toplevel", host)
        for forbidden in ("sudo", "checkout@", "nixos-rebuild", "ssh "):
            self.assertNotIn(forbidden, host)

    def test_caddy_build_context_excludes_credentials(self):
        context = ROOT / "services/caddy"
        self.assertEqual((context / ".dockerignore").read_text().splitlines(),
                         ["*", "!Dockerfile", "!Caddyfile"])
        self.assertIn("COPY Caddyfile /etc/caddy/Caddyfile", (context / "Dockerfile").read_text())
        self.assertNotIn("9080", (context / "compose.yml").read_text())

    def test_vps_routes_stay_off_home_containers(self):
        gateway = (ROOT / "services/caddy/Caddyfile").read_text()
        self.assertNotIn(":9080", gateway)
        self.assertNotIn("reverse_proxy vaultwarden", gateway)
        self.assertNotIn("uptime-kuma:3001", gateway)
        self.assertIn("reverse_proxy 100.65.7.33:3001", gateway)
