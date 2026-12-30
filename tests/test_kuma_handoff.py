"""All network and container operations in the owner handoff are simulated."""
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest


FAKE = r"""#!/usr/bin/env bash
echo "${0##*/} $*" >> "$HOME/events"
case "${0##*/} $*" in
  "ssh "*"tailscale ip -4") echo 100.64.0.2 ;;
  "ssh "*"sudo -n bash -se")
    body=$(cat)
    if [[ $body == *'compose stop'* ]]; then
      echo stop-vps >> "$HOME/events"
      [[ $FAIL != disconnect ]]
    fi ;;
  "ssh "*"setpriv "*) cat >/dev/null; echo '0|0' ;;
  "ssh "*"run -d "*) echo abcdef012345 ;;
  "ssh "*"up -d "*) [[ $FAIL != disconnect && $FAIL != start ]] ;;
  "ssh "*"tee "*|"ssh "*"sha256sum "*|"ssh "*"python3 -") cat >/dev/null ;;
  "docker inspect "*"State.Health"*) echo healthy ;;
  "docker inspect "*Mounts*) echo "$HOME/.config/uptime-kuma" ;;
  "docker inspect "*RestartPolicy*) echo unless-stopped ;;
  "docker inspect "*State.Running*) echo false ;;
  "docker inspect "*State.ExitCode*) echo 0 ;;
  "docker inspect "*) echo old ;;
  "docker exec old node "*) echo 2.2.1 ;;
  "docker create "*) echo relay ;;
  "docker exec "*dashboard) echo 404 ;;
  "docker exec "*kuma-status-relay*) echo kuma-probe ;;
  "docker exec "*heartbeat*) echo '{"heartbeatList":{"1":[]}}' ;;
  "docker exec "*) echo '{"config":{"slug":"haivita"}}' ;;
  "rsync "*) [[ $FAIL != copy ]] ;;
esac
"""


class HandoffTest(unittest.TestCase):
    def run_case(self, failure):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            src = home / ".config/uptime-kuma"
            src.mkdir(parents=True)
            db = sqlite3.connect(src / "kuma.db")
            db.executescript("CREATE TABLE monitor(id); CREATE TABLE heartbeat(id);")
            db.close()
            for name in ("ssh", "rsync", "docker", "caddy"):
                exe = home / name
                exe.write_text(FAKE)
                exe.chmod(0o700)
            result = subprocess.run(
                ["bash", "infra/vps/kuma/handoff.sh"],
                env=dict(os.environ, HOME=tmp, PATH=tmp + ":" + os.environ["PATH"], FAIL=failure),
                capture_output=True, text=True, timeout=25,
            )
            self.assertEqual(result.returncode == 0, not failure, result.stderr)
            events = (home / "events").read_text()
            self.assertIn("docker stop -t 90 old", events)
            return events

    def test_success(self):
        events = self.run_case("")
        self.assertIn("network connect --alias uptime-kuma", events)
        self.assertNotIn("docker start old", events)

    def test_copy_failure(self):
        events = self.run_case("copy")
        self.assertIn("docker start old", events)
        self.assertNotIn(" up -d ", events)

    def test_remote_failure(self):
        events = self.run_case("start")
        self.assertLess(events.index("stop-vps"), events.index("docker start old"))

    def test_unconfirmed_stop(self):
        events = self.run_case("disconnect")
        self.assertIn("stop-vps", events)
        self.assertNotIn("docker start old", events)
