"""Replay maintainer push decisions with a local Git history and real Compose hashes."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts.updates import policy


ROOT = Path(__file__).resolve().parents[1]
OTHER = "sha256:" + "a" * 64
PROWLARR = "lscr.io/linuxserver/prowlarr:latest"


class ImagePlan(unittest.TestCase):
    def test_maintainer_push(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)

            def git(*args):
                return subprocess.check_output(["git", *args], cwd=root, text=True).strip()

            git("init", "-q")
            git("config", "user.name", "Test")
            git("config", "user.email", "test@example.org")
            home = ["prowlarr", "jellyfin", "immich", "sonarr"]
            services = root / "services"
            for name in home:
                (services / name).mkdir(parents=True)
                (services / name / "compose.yml").write_text("    env_file: ../docker.env\n")
            (services / "inventory.json").write_text(json.dumps(dict(home=home, manual=[])))
            (services / "docker.env").write_text("TZ=UTC\n")
            media = services / "prowlarr/compose.yml"
            video = services / "jellyfin/transcode.yml"
            protected = services / "immich/compose.yml"
            media.write_text(f"    image: {PROWLARR}\n    env_file: ../docker.env\n")
            video.write_text("    image: lscr.io/linuxserver/jellyfin:latest\n    image: jellyfin/jellyfin:latest\n")
            protected.write_text("    image: docker.io/valkey/valkey:9@sha256:" + "b" * 64 + "\n")
            git("add", ".")
            git("commit", "-qm", "base")

            def push():
                before = git("rev-parse", "HEAD")
                git("add", ".")
                git("commit", "-qm", "change")
                summary = root / ".git/summary"
                summary.write_text("")
                output = subprocess.check_output(
                    ["python3", "-B", "-m", "scripts.deploy.plan", "--automatic", "--before", before],
                    cwd=root, text=True, env=dict(os.environ, PYTHONPATH=str(ROOT),
                                                  GITHUB_STEP_SUMMARY=str(summary)))
                return dict(line.split("=", 1) for line in output.splitlines()), summary.read_text()

            media.write_text(media.read_text().replace(PROWLARR, PROWLARR + "@" + OTHER))
            video.write_text(video.read_text().replace(":latest", ":latest@" + OTHER))
            protected.write_text(protected.read_text().replace("b" * 64, "a" * 64))
            (services / "sonarr/config.yml").write_text("setting: true\n")
            plan, summary = push()
            self.assertEqual(plan["manual"], "immich jellyfin prowlarr")
            self.assertIn("Manual image review", summary)
            self.assertEqual(plan["services"], "sonarr")
            self.assertEqual(plan["protected"], "")
            self.assertEqual(plan["video"], "")

            media.write_text(media.read_text().replace("@" + OTHER, ""))
            self.assertEqual(push()[0]["services"], "prowlarr")
            pin = PROWLARR + "@" + policy.BASELINES[PROWLARR]
            media.write_text(media.read_text().replace(PROWLARR, pin))
            plan, summary = push()
            self.assertEqual(plan["pins"], "prowlarr")
            self.assertEqual(plan["services"], "")
            self.assertIn("No restart", summary)

            media.write_text(media.read_text().replace(pin, PROWLARR + "@" + OTHER) + "    restart: always\n")
            video.write_text(video.read_text().replace("a" * 64, "c" * 64))
            (services / "docker.env").write_text("TZ=Asia/Bangkok\n")
            plan, _ = push()
            self.assertEqual(plan["manual"], "")
            self.assertEqual(plan["video"], "jellyfin")
            self.assertIn("prowlarr", plan["services"].split())


class ConfigHash(unittest.TestCase):
    def test_only_the_recorded_pin_accepts_a_tag_only_hash(self):
        with tempfile.TemporaryDirectory() as temp:
            manifest = Path(temp) / "compose.yml"
            compose = ["docker", "compose", "--env-file", "/dev/null", "-f", str(manifest)]
            template = "services:\n  prowlarr:\n    image: "
            manifest.write_text(template + PROWLARR + "\n")
            original = subprocess.check_output([*compose, "config", "--hash", "prowlarr"], text=True)
            for digest, extra, matches in [(policy.BASELINES[PROWLARR], "", True),
                                           (OTHER, "", False),
                                           (policy.BASELINES[PROWLARR], "    restart: always\n", False)]:
                pin = PROWLARR + "@" + digest
                manifest.write_text(template + pin + "\n" + extra)
                result = subprocess.check_output(
                    ["bash", "scripts/deploy/config-hash.sh", "prowlarr", original.split()[1],
                     pin, *compose], cwd=ROOT, text=True)
                self.assertEqual(result == original, matches)
