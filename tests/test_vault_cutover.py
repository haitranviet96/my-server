"""Exercise the owner script with synthetic credentials and fake host commands."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

FAKE = r"""#!/usr/bin/env bash
echo "${0##*/} $*" >> "$HOME/events"
case "${0##*/} $*" in
  "ssh "*"tailscale ip -4") echo 100.64.0.2 ;;
  "ssh "*) cat >/dev/null
    if [[ -e $HOME/activated ]]; then
      [[ $FAIL != backup ]] || exit 1
      if [[ $FAIL != empty ]]; then printf 'Verified VPS restore of %064d\n' 1; fi
    fi ;;
  "tailscale "*) echo 100.64.0.1 ;;
  "sops "*) echo ADMIN_TOKEN=dummy ;;
  "docker compose "*) echo '{"services":{"vaultwarden":{"environment":{"ADMIN_TOKEN":"dummy"}}}}' ;;
  "docker inspect "*Config.Env*) echo '["ADMIN_TOKEN=dummy"]' ;;
  "docker inspect "*State.Health*) echo healthy ;;
  "docker inspect "*RestartPolicy*) echo unless-stopped ;;
  "docker inspect "*Mounts*) echo "$HOME/.config/vaultwarden" ;;
  "docker inspect "*State.Running*) echo false ;;
  "docker inspect "*ExitCode*) echo 0 ;;
  "docker inspect "*) echo old ;;
  "docker exec "*) echo 'Vaultwarden 1.37.5' ;;
  "docker create "*) echo gateway ;;
  "rsync "*) [[ $FAIL != transfer ]] ;;
  "uvx "*vps_activate=true*) touch "$HOME/activated"; [[ $FAIL != activation ]] ;;
esac
"""


class VaultCutoverTest(unittest.TestCase):
    def simulate(self, failure="", mode="--live"):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            src = home / ".config/vaultwarden"
            src.mkdir(parents=True)
            (home / ".local/state").mkdir(parents=True)
            for f in ("rsa_key.pem", "db.sqlite3"):
                (src / f).write_text("fixture")
            (src / "config.json").write_text('{"domain":"https://vault.haivita.top","signups_allowed":false}')
            for name in ("docker", "tailscale", "ssh", "rsync", "sops", "uvx", "dig", "caddy"):
                cmd = home / name
                cmd.write_text(FAKE)
                cmd.chmod(0o700)
            result = subprocess.run(
                ["bash", "infra/vps/cutover.sh", mode],
                env=dict(os.environ, HOME=tmp, PATH=tmp + ":" + os.environ["PATH"], FAIL=failure),
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(result.returncode == 0, not failure, result.stderr)
            return (home / "events").read_text()

    def test_check(self):
        events = self.simulate(mode="--check")
        self.assertNotIn("sudo", events)
        self.assertNotIn("docker stop", events)

    def test_transfer_failure(self):
        events = self.simulate("transfer")
        self.assertIn("docker start old", events)
        self.assertNotIn("vps_activate=true", events)

    def test_no_restart_after_activation_attempt(self):
        for failure in ("activation", "backup", "empty", ""):
            events = self.simulate(failure)
            self.assertLess(events.index("docker stop"), events.index("rsync -rtp"))
            self.assertLess(events.index("sha256sum"), events.index("vps_activate=true"))
            self.assertNotIn("docker start old", events)
