"""Test monitoring deployments without a Docker daemon or any real keys."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Monitoring(unittest.TestCase):
    def deploy(self, name, failure=""):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "private"
            work.mkdir()
            log = root / "log"
            log.touch()
            for tool, script in {
                "sops": """
                    test "$SOPS_AGE_KEY" = fixture
                    test "$FAIL" != decrypt
                    echo VALUE=sensitive-fixture
                """,
                "docker": """
                    test -z "${SOPS_AGE_KEY:-}"
                    echo "$*" >> "$LOG"
                    case "$1" in
                      compose)
                        if [[ $NAME == speedtest-tracker ]]; then
                          grep -q sensitive-fixture "$(dirname "$5")/config.env"
                        fi
                        case "$*" in
                          *"config --format json")
                            echo '{"name":"tools","services":{"'"$NAME"'":{"container_name":"'"$NAME"'","image":"example","volumes":[{"source":"/data","target":"/srv"}]}}}' ;;
                          *"config --hash"*) echo "$NAME expected" ;;
                          *"up -d"*) test "$FAIL" != up ;;
                          *) exit 2 ;;
                        esac ;;
                      inspect)
                        if [[ "$*" == *--format* ]]; then
                          echo sha256:abc
                        else
                          hash=old
                          if [[ $FAIL == unchanged ]]; then hash=expected; fi
                          mount=/data
                          if [[ $FAIL == mount ]]; then mount=/wrong; fi
                          echo '[{"Image":"sha256:abc","State":{"Running":true},"Mounts":[{"Source":"'"$mount"'","Destination":"/srv","RW":true}],"Config":{"Labels":{"com.docker.compose.project":"tools","com.docker.compose.service":"'"$NAME"'","com.docker.compose.config-hash":"'"$hash"'"}}}]'
                        fi ;;
                      image) if [[ $FAIL == image ]]; then echo wrong; else echo sha256:abc; fi ;;
                      network) test "$FAIL" != network ;;
                      exec) test "$FAIL" != http ;;
                      *) exit 2 ;;
                    esac
                """,
            }.items():
                executable = root / tool
                executable.write_text("#!/usr/bin/env bash\nset -eu\n" + script)
                executable.chmod(0o700)
            env = dict(os.environ, PATH=f"{root}:{os.environ['PATH']}", TMPDIR=str(work),
                       LOG=str(log), NAME=name, FAIL=failure,
                       SOPS_AGE_KEY="fixture" if name == "speedtest-tracker" else "")
            result = subprocess.run(["bash", "scripts/deploy/monitoring.sh", name],
                                    cwd=ROOT, env=env, capture_output=True, text=True)
            self.assertEqual(list(work.iterdir()), [])
            self.assertNotIn("sensitive-fixture", result.stdout + result.stderr + log.read_text())
            return result.returncode, log.read_text()

    def test_targeted_update_and_http_checks(self):
        for name in ("scrutiny", "speedtest-tracker"):
            code, log = self.deploy(name)
            self.assertEqual(code, 0, log)
            self.assertIn(f"up -d --no-deps --pull never --no-build --wait --wait-timeout 180 {name}", log)
            self.assertEqual(log.count("exec caddy curl"), 2)

    def test_filebrowser_reloads_bound_config_even_with_same_compose_hash(self):
        code, log = self.deploy("filebrowser", "unchanged")
        self.assertEqual(code, 0, log)
        self.assertIn("--project-directory /home/haitv/my-server/services/filebrowser", log)
        self.assertIn("--force-recreate filebrowser", log)
        self.assertIn("cmp -s - /home/filebrowser/config.yaml", log)

    def test_skip_matching_configuration(self):
        code, log = self.deploy("scrutiny", "unchanged")
        self.assertEqual(code, 0)
        self.assertNotIn(" up ", log)

    def test_preflight_blocks_changes(self):
        for failure in ("mount", "image", "decrypt", "network", "http"):
            code, log = self.deploy("speedtest-tracker", failure)
            self.assertNotEqual(code, 0)
            self.assertNotIn(" up ", log)
        self.assertEqual(self.deploy("immich"), (1, ""))
        self.assertEqual(self.deploy("uptime-kuma"), (1, ""))

    def test_failure_does_not_downgrade(self):
        code, log = self.deploy("scrutiny", "up")
        self.assertNotEqual(code, 0)
        self.assertEqual(log.count(" up "), 1)
        self.assertNotIn(" down", log)
