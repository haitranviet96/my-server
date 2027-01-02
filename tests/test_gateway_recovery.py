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


class GatewayCreation(unittest.TestCase):
    def simulate(self, failure="", address="100.109.243.34"):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            docker = home / "docker"
            docker.write_text("""#!/usr/bin/env bash
echo "$*" >> "$HOME/events"
[[ $1 != "$FAIL" ]] || exit 1
case $1 in
  inspect) echo local-image ;;
  exec) grep -q 'remote_ip' ;;
  create) echo new-id ;;
  port) echo 100.109.243.34:9080 ;;
esac
""")
            tailscale = home / "tailscale"
            tailscale.write_text('#!/usr/bin/env bash\necho "$ADDRESS"\n')
            for command in (docker, tailscale):
                command.chmod(0o700)
            events = home / "events"
            events.touch()
            result = subprocess.run(
                ["bash", "infra/vps/create-gateway.sh"], capture_output=True, text=True,
                env=dict(os.environ, HOME=temp, PATH=temp + ":" + os.environ["PATH"],
                         ADDRESS=address, FAIL=failure),
            )
            return result.returncode, events.read_text()

    def test_create_on_home_tailnet_only(self):
        status, events = self.simulate()
        self.assertEqual(status, 0)
        self.assertIn("--name vps-home-gateway", events)
        self.assertIn("--network multimedia -p 100.109.243.34:9080:9080", events)
        self.assertIn("-e VPS_TAILNET_IP=100.65.7.33 local-image", events)
        for network in ("tools", "webserver"):
            self.assertIn(f"network connect {network} new-id", events)
        self.assertLess(events.index("cp home-gateway.Caddyfile"), events.index("start new-id"))
        self.assertNotIn("rm -", events)

    def test_leave_existing_gateway_alone(self):
        self.assertEqual(self.simulate(address="100.64.0.1"), (1, ""))
        status, events = self.simulate("create")
        self.assertNotEqual(status, 0)
        self.assertNotIn("rm -", events)
        self.assertNotIn("start new-id", events)

    def test_remove_only_failed_new_container(self):
        for failure in ("network", "cp", "start", "port"):
            with self.subTest(failure=failure):
                status, events = self.simulate(failure)
                self.assertNotEqual(status, 0)
                self.assertEqual(events.splitlines()[-1], "rm -fv new-id")
