import unittest
from pathlib import Path

from scripts.deploy.plan import automatic, gateway_checks, inventory, protected_checks, select, video_checks


class HomePlan(unittest.TestCase):
    root = Path(__file__).resolve().parents[1]

    def test_home_queue_policy(self):
        lines = (self.root / ".github/workflows/deploy.yml").read_text().splitlines()
        policy = []
        for line in lines[lines.index("concurrency:") + 1:]:
            line = line.partition("#")[0].rstrip()
            if line and not line.startswith(" "):
                break
            if line:
                policy.append(line.strip())
        self.assertCountEqual(policy, ["group: deploy-home", "queue: max"])

    def test_shared_settings_only_reach_consumers(self):
        services, rebuild = select(self.root, {"services/docker.env"})
        self.assertIn("jellyfin", services)
        self.assertNotIn("caddy", services)
        self.assertNotIn("czkawka", services)
        self.assertFalse(rebuild)

    def test_no_surprise_redeploys(self):
        changes = {
            "services/windows11/compose.yml", "services/ghostcms/config.env",
            "infra/vps/compose.yml", ".github/workflows/deploy.yml",
            "services/homepage", "services/wud/compose.yml",
        }
        self.assertEqual(select(self.root, changes), ([], False))

    def test_new_services_and_host(self):
        changes = {"services/frigate/hwaccel.yml", "services/seerr/compose.yml",
                   "services/caddy/Caddyfile", "scripts/backup/gdrive-sync.sh"}
        self.assertEqual(select(self.root, changes), (["frigate", "seerr", "caddy"], True))
        self.assertEqual(select(self.root, {"infra/modules/hardware.nix"}), ([], True))

    def test_renovate_stays_on_hosted_main(self):
        workflow = (self.root / ".github/workflows/renovate.yml").read_text()
        triggers = workflow.split("\non:\n")[1].split("\npermissions:")[0]
        self.assertEqual([line.strip() for line in triggers.splitlines()
                          if line.startswith("  ") and not line.startswith("   ")],
                         ["schedule:", "workflow_dispatch:"])
        for required in ("github.ref == 'refs/heads/main'", "runs-on: ubuntu-latest",
                         "vars.RENOVATE_ENABLED == 'true'", "default: true",
                         "inputs.dry_run && 'full'", "persist-credentials: false",
                         "RENOVATE_REPOSITORIES: ${{ github.repository }}",
                         "RENOVATE_TOKEN: ${{ steps.app.outputs.token }}"):
            self.assertIn(required, workflow)
        for forbidden in ("self-hosted", "contents: write", "secrets.GITHUB_TOKEN",
                          "SOPS_AGE_KEY", "scripts/deploy/"):
            self.assertNotIn(forbidden, workflow)

    def test_only_approved_pushes_deploy_on_home(self):
        folder = self.root / ".github/workflows"
        self.assertEqual({path.name for path in folder.iterdir()
                          if path.suffix in {".yml", ".yaml"}}, {"validate.yml", "deploy.yml", "renovate.yml"})
        validation = (folder / "validate.yml").read_text()
        self.assertIn("  pull_request:", validation)
        self.assertIn("runs-on: ubuntu-latest", validation)
        self.assertNotIn("self-hosted", validation)
        self.assertNotIn("secrets.", validation)
        self.assertNotIn("  push:", validation)
        workflow = (folder / "deploy.yml").read_text()
        triggers = workflow.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
        self.assertEqual(triggers.split(), [
            "workflow_dispatch:", "push:", "branches:", "[main]", "paths:",
            "-", "'services/flaresolverr/**'", "-", "'services/glances/**'",
            "-", "'services/filebrowser/**'", "-", "'services/scrutiny/**'",
            "-", "'services/speedtest-tracker/**'",
            "-", "'services/bazarr/**'", "-", "'services/prowlarr/**'",
            "-", "'services/qbittorrent/**'", "-", "'services/radarr/**'",
            "-", "'services/sonarr/**'", "-", "'services/frigate/**'",
            "-", "'services/jellyfin/**'", "-", "'services/immich/**'",
            "-", "'services/seerr/**'",
            "-", "'services/caddy/**'",
            "-", "'services/netdata/**'",
            "-", "'services/portainer/**'",
            "-", "'services/czkawka/**'",
            "-", "'services/ghostcms/**'",
            "-", "'services/ollama/**'",
            "-", "'services/windows11/**'",
            "-", "'services/docker.env'",
            "-", "'infra/**/*.nix'",
            "-", "'infra/**/*.lock'",
            "-", "'infra/**/*.conf'",
            "-", "'infra/**/secrets.yaml'",
            "-", "'!infra/vps/**'",
            "-", "'scripts/backup/gdrive-sync.sh'",
        ])
        self.assertIn("if: github.event_name == 'push'", workflow)
        self.assertIn("if: github.event_name == 'workflow_dispatch'", workflow)
        self.assertIn("--automatic", workflow)
        self.assertNotIn("nixos.sh", workflow)
        self.assertIn("if: github.ref == 'refs/heads/main'", workflow)
        self.assertIn("runs-on: [self-hosted, home, nixos, docker]", workflow)
        public, speedtest = workflow.split("- name: Deploy Speedtest Tracker")
        self.assertNotIn("secrets.", public.split("\njobs:", 1)[1])
        self.assertIn("secrets.SOPS_AGE_KEY", speedtest)
        self.assertIn("run: bash scripts/deploy/monitoring.sh speedtest-tracker", speedtest)
        self.assertIn("needs: validate", workflow)

    def test_host_verification_is_read_only(self):
        workflow = (self.root / ".github/workflows/deploy.yml").read_text()
        job = workflow.split("  verify_host:\n")[1].split("  verify_video:")[0]
        self.assertIn("needs.plan.outputs.verify_host == 'true'", job)
        self.assertIn("needs.validate.outputs.toplevel", job)
        for forbidden in ("sudo", "checkout@", "nixos-rebuild", "secrets.", "ssh "):
            self.assertNotIn(forbidden, job)
        for path in ("infra/flake.nix", "infra/flake.lock", "infra/secrets.yaml",
                     "infra/modules/storage/btrbk.conf", "scripts/backup/gdrive-sync.sh"):
            self.assertEqual(select(self.root, {path}), ([], True))
            self.assertEqual(automatic(self.root, {path}), [])
        self.assertEqual(select(self.root, {"infra/vps/test.nix"}), ([], False))

    def test_automatic_targets_are_limited_to_approved_services(self):
        unrelated = {"infra/flake.nix", "services/immich/compose.yml",
                     "services/jellyfin/compose.yml", "scripts/backup/gdrive-sync.sh"}
        self.assertEqual(automatic(self.root, unrelated), [])
        media = ["prowlarr", "qbittorrent", "radarr", "sonarr", "bazarr"]
        self.assertEqual(automatic(self.root, {"services/docker.env"}),
                         ["scrutiny", *media, "speedtest-tracker"])
        self.assertEqual(automatic(self.root, {f"services/{s}/compose.yml" for s in media}), media)
        for name in ("glances", "flaresolverr", "filebrowser", "scrutiny", "speedtest-tracker", *media):
            self.assertEqual(automatic(self.root, unrelated | {f"services/{name}/compose.yml"}), [name])
        self.assertEqual(automatic(self.root, unrelated | {"services/glances/compose.yml",
                                                        "services/flaresolverr/compose.yml"}),
                         ["flaresolverr", "glances"])

    def test_vps_apps_are_excluded_from_home_deployments(self):
        paths = {"services/uptime-kuma/compose.yml", "services/vaultwarden/config.env"}
        self.assertEqual(select(self.root, paths), ([], False))
        self.assertEqual(automatic(self.root, paths), [])
        self.assertEqual(protected_checks(self.root, paths), [])
        gateway = (self.root / "services/caddy/Caddyfile").read_text()
        self.assertNotIn("reverse_proxy vaultwarden", gateway)
        self.assertNotIn("uptime-kuma:3001", gateway)
        self.assertIn("reverse_proxy 100.65.7.33:3001", gateway)

    def test_video_changes_only_verify(self):
        changes = {"services/frigate/hwaccel.yml", "services/jellyfin/transcode.yml"}
        self.assertEqual(video_checks(self.root, changes), ["frigate", "jellyfin"])
        self.assertEqual(automatic(self.root, changes), [])
        self.assertEqual(video_checks(self.root, {"services/docker.env"}), ["jellyfin"])
        self.assertEqual(automatic(self.root, changes | {"services/radarr/compose.yml"}), ["radarr"])
        workflow = (self.root / ".github/workflows/deploy.yml").read_text()
        job = workflow.split("  verify_video:\n")[1].split("  deploy:\n")[0]
        self.assertIn("bash scripts/deploy/verify-video.sh", job)
        self.assertNotIn("secrets.", job)

    def test_only_immich_is_verified_at_home(self):
        changes = {"services/immich/config.env", "services/vaultwarden/compose.yml"}
        self.assertEqual(protected_checks(self.root, changes), ["immich"])
        self.assertEqual(automatic(self.root, changes), [])
        self.assertEqual(video_checks(self.root, changes), [])
        self.assertEqual(protected_checks(self.root, {"services/docker.env"}), ["immich"])
        workflow = (self.root / ".github/workflows/deploy.yml").read_text()
        job = workflow.split("  verify_protected:\n")[1].split("  deploy:\n")[0]
        self.assertIn("bash scripts/deploy/verify-protected.sh", job)
        self.assertNotIn("secrets.", job)
        for app, count in (("immich", 4), ("vaultwarden", 1)):
            manifest = (self.root / "services" / app / "compose.yml").read_text()
            images = [line for line in manifest.splitlines() if line.startswith("    image:")]
            self.assertEqual(len(images), count)
            for line in images:
                self.assertRegex(line, r"@sha256:[0-9a-f]{64}$")

    def test_gateway_changes_are_verification_only(self):
        changes = {"services/caddy/Caddyfile", "services/jellyseerr/compose.yml", "services/seerr/compose.yml"}
        self.assertEqual(gateway_checks(self.root, changes), ["seerr", "caddy"])
        self.assertEqual(automatic(self.root, changes), [])
        self.assertEqual(gateway_checks(self.root, {"services/docker.env"}), [])
        self.assertEqual(len(inventory(self.root)), 17)
        workflow = (self.root / ".github/workflows/deploy.yml").read_text()
        job = workflow.split("  verify_gateway:\n")[1].split("  deploy:\n")[0]
        self.assertIn("bash scripts/deploy/verify-gateway.sh", job)
        self.assertNotIn("secrets.", job)

    def test_caddy_build_context_excludes_credentials(self):
        context = self.root / "services/caddy"
        self.assertEqual((context / ".dockerignore").read_text().splitlines(),
                         ["*", "!Dockerfile", "!Caddyfile"])
        self.assertIn("COPY Caddyfile /etc/caddy/Caddyfile", (context / "Dockerfile").read_text())
        self.assertNotIn("9080", (context / "compose.yml").read_text())

    def test_dispatch_is_allowlisted(self):
        for name in inventory(self.root):
            self.assertEqual(select(self.root, set(), name), ([name], False))
        for name in ("../", "jellyseerr", "wud", "homepage", "vaultwarden", "uptime-kuma", "windows11", "foo bar"):
            with self.assertRaises(ValueError):
                select(self.root, set(), name)
