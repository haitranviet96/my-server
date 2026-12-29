"""Exercise deployment with real Compose parsing and a simulated Docker daemon."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

DOCKER = r"""#!/usr/bin/env bash
set -eu
echo "$1 ${2:-}" >> "$LOG"
case "$1" in
  compose)
    shift
    case "$*" in
      *"config --format json") exec "$REAL_DOCKER" compose "$@" ;;
      *"config --hash"*) echo "$NAME expected" ;;
      *"up -d"*)
        [[ "$*" == *"up -d --no-deps --pull never --no-build --wait --wait-timeout 180 $NAME" ]]
        echo "UPDATE $NAME" >> "$LOG"
        touch "$MARKER" ;;
      *) exit 2 ;;
    esac ;;
  inspect)
    if test -f "$MARKER"; then echo "$AFTER"; else echo "$BEFORE"; fi ;;
  image) echo "$IMAGE" ;;
  network) test "$2" = inspect ;;
  exec)
    if [[ "$2" == caddy ]]; then exit 0; fi
    if [[ "$4" == qbittorrent && "$5" == curl ]]; then
      case "$FAIL" in
        download) echo '[{"state":"downloading"}]' ;;
        incomplete) echo '[{"state":"stalledUP","progress":0.5}]' ;;
        noapi) exit 1 ;;
        *) echo '[]' ;;
      esac
    elif [[ "${8:-}" == check && "${9:-}" =~ ^(7878|8989)$ ]]; then
      if [[ "$FAIL" == queue ]]; then
        echo '{"totalRecords":1,"records":[{}]}'
      else
        echo '{"totalRecords":0,"records":[]}'
      fi
      case "$FAIL" in
        import) echo '[{"status":"started"}]' ;;
        unknown) echo '{}' ;;
        malformed) echo 'invalid' ;;
        *) echo '[{"status":"completed"}]' ;;
      esac
    elif [[ "$FAIL" == mask && "$*" == *" after" ]]; then
      exit 1
    fi ;;
  *) exit 2 ;;
esac
"""


class Media(unittest.TestCase):
    def deploy(self, name, failure=""):
        def mount(src, dst):
            return dict(Type="bind", Source=src, Destination=dst, RW=True)

        config = mount(f"/home/haitv/.config/{name}", "/config")
        old = [config]
        if name != "prowlarr":
            old.append(mount("/mnt/data", "/downloads" if name == "qbittorrent" else "/data"))
        new = old.copy()
        if name == "qbittorrent":
            new[1] = mount("/mnt/data/torrents", "/downloads/torrents")
        if name == "bazarr":
            new[1] = mount("/mnt/data/media", "/data/media")
        if failure == "mount":
            old[1] = mount("/other", "/data")

        def state(mounts):
            labels = {
                "com.docker.compose.project": "multimedia",
                "com.docker.compose.service": name,
                "com.docker.compose.config-hash": "expected" if failure == "same" else "old",
            }
            return json.dumps([dict(Config=dict(Labels=labels), Mounts=mounts,
                                    Image="sha256:abc", State=dict(Running=True))])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docker = root / "docker"
            docker.write_text(DOCKER)
            docker.chmod(0o700)
            log = root / "log"
            log.touch()
            env = dict(os.environ, PATH=f"{root}:{os.environ['PATH']}", NAME=name,
                       REAL_DOCKER=shutil.which("docker"), LOG=str(log), FAIL=failure,
                       BEFORE=state(old), AFTER=state(new), MARKER=str(root / "updated"),
                       IMAGE="wrong" if failure == "image" else "sha256:abc")
            result = subprocess.run(["bash", "scripts/deploy/media.sh", name],
                                    env=env, cwd=ROOT, capture_output=True, text=True)
            return result.returncode, log.read_text()

    def test_only_named_service_updated(self):
        for name in ("prowlarr", "qbittorrent", "radarr", "sonarr", "bazarr"):
            with self.subTest(name=name):
                code, log = self.deploy(name)
                self.assertEqual(code, 0, log)
                self.assertEqual(log.count(f"UPDATE {name}"), 1)

    def test_skip_and_reject(self):
        code, log = self.deploy("prowlarr", "same")
        self.assertEqual(code, 0)
        self.assertNotIn("UPDATE", log)
        self.assertEqual(self.deploy("jellyfin"), (1, ""))

    def test_fail_closed(self):
        for failure in ("download", "incomplete", "noapi", "queue", "import",
                        "unknown", "malformed", "mount", "image"):
            with self.subTest(failure=failure):
                code, log = self.deploy("radarr", failure)
                self.assertNotEqual(code, 0)
                self.assertNotIn("UPDATE", log)

    def test_bad_mask_stops_rollout(self):
        code, log = self.deploy("sonarr", "mask")
        self.assertNotEqual(code, 0)
        self.assertIn("UPDATE sonarr", log)
