"""Simulate Docker restore and the late appearance of the Tailscale address."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "infra/modules/recover-gateway.sh"
FAILURE = ("exited failed to set up container networking: driver failed programming "
           "external connectivity: failed to bind host port 100.109.243.34:9080/tcp: "
           "cannot assign requested address")
BINDING = '{"9080/tcp":[{"HostIp":"100.109.243.34","HostPort":"9080"}]}'


class GatewayRecovery(unittest.TestCase):
    def simulate(self, state=FAILURE, binding=BINDING, ip="100.109.243.34", cid="gateway-id"):
        with tempfile.TemporaryDirectory() as temp:
            for name, body in {
                "docker": """
case "$1" in
  ps) test "$*" = 'ps -aq --no-trunc --filter name=^/vps-home-gateway$' && echo "$CID" ;;
  inspect) case "$3" in *PortBindings*) echo "$BINDING";; *) echo "$STATE";; esac ;;
  start) echo "$*" ;;
  *) exit 2 ;;
esac
""",
                "ip": 'echo "3: tailscale0 inet $IP/32 scope global tailscale0"',
            }.items():
                executable = Path(temp) / name
                executable.write_text("#!/usr/bin/env bash\n" + body)
                executable.chmod(0o700)
            env = dict(os.environ, PATH=temp + ":" + os.environ["PATH"], STATE=state,
                       BINDING=binding, IP=ip, CID=cid)
            result = subprocess.run(["bash", SCRIPT], env=env, capture_output=True, text=True)
            return result.returncode, result.stdout.strip()

    def test_wait_for_exact_address_then_recover(self):
        self.assertEqual(self.simulate(ip="100.109.243.3"), (1, ""))
        self.assertEqual(self.simulate(), (0, "start gateway-id"))

    def test_skip_missing_running_stopped_or_unrelated_failure(self):
        self.assertEqual(self.simulate(cid=""), (0, ""))
        for state in ("running ", "exited ", "exited permission denied", "paused "):
            self.assertEqual(self.simulate(state=state), (0, ""))

    def test_never_start_a_wildcard_listener(self):
        self.assertEqual(self.simulate(binding=BINDING.replace("100.109.243.34", "0.0.0.0")),
                         (0, ""))
