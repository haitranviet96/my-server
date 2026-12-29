"""Exercise the committed Compose inputs with a fake Docker daemon."""
import os
import shutil
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class DeployHelpers(unittest.TestCase):
    def deploy(self, service, failure=""):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / "log"
            log.touch()
            docker = root / "docker"
            docker.write_text("""#!/usr/bin/env bash
set -eu
echo "$*" >> "$LOG"
case "$1" in
  network) test "$FAIL" != network ;;
  inspect)
    if [[ "$*" == *Mounts* ]]; then
      echo '[{"Source":"/mnt/data","Destination":"/Data","RW":false},{"Source":"/home/haitv/.config/glances/glances.conf","Destination":"/etc/glances/glances.conf"}]'
    elif [[ "$FAIL" == project ]]; then
      echo "sha256:abc other $NAME"
    else
      echo "sha256:abc $PROJECT $NAME"
    fi ;;
  image) test "$2" = tag ;;
  compose)
    if [[ "$*" == *"config --format json"* ]]; then
      exec "$REAL_DOCKER" "$@"
    elif [[ "$*" == *rollback.json* ]]; then
      jq -e --arg n "$NAME" '.services[$n].pull_policy == "never"' "$7"
    else
      test "$FAIL" != health
    fi ;;
  *) exit 1 ;;
esac
""")
            docker.chmod(0o700)
            env = dict(os.environ, NAME=service, LOG=str(log), FAIL=failure,
                       PROJECT="webserver" if service == "glances" else "multimedia",
                       REAL_DOCKER=shutil.which("docker"), PATH=f"{root}:{os.environ['PATH']}")
            result = subprocess.run(["bash", "scripts/deploy/helpers.sh", service],
                                    env=env, cwd=ROOT, capture_output=True, text=True)
            return result.returncode, log.read_text()

    def test_reject_other_services(self):
        for name in ("caddy", "nixos", "../", "immich", "glances flaresolverr"):
            self.assertEqual(self.deploy(name), (1, ""))

    def test_preflight_failure_stops_before_up(self):
        for name, cause in (("glances", "project"), ("flaresolverr", "network")):
            code, log = self.deploy(name, cause)
            self.assertNotEqual(code, 0)
            self.assertNotIn(" up ", log)

    def test_targeted_up_and_image_rollback(self):
        for name in ("glances", "flaresolverr"):
            code, log = self.deploy(name)
            self.assertEqual(code, 0, log)
            self.assertIn(f"image tag sha256:abc my-server-rollback/{name}:previous", log)
            self.assertTrue(log.rstrip().endswith(f"up -d --no-deps --wait --wait-timeout 180 {name}"))
            self.assertNotIn(" down", log)
            code, log = self.deploy(name, "health")
            self.assertNotEqual(code, 0)
            self.assertIn("rollback.json", log)
            self.assertTrue(log.rstrip().endswith(f"--wait-timeout 90 {name}"))
