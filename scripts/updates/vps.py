"""Send immutable image references to the restricted VPS update command."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from scripts.updates.policy import ROOT, VPS_PATH, change, merged, require, validate_vps_pin, verify, vps_pins


def requests(check):
    if check:
        return [[pin, pin] for pin in vps_pins((ROOT / VPS_PATH).read_text()).values()]
    path, old, new = merged()
    require(path == VPS_PATH, "expected a VPS release")
    return [[old, new]]


def selected_pin(service):
    pins = vps_pins((ROOT / VPS_PATH).read_text())
    require(service in pins, "unknown VPS service")
    return pins[service]


def previous_release(service):
    # Find the change to this pin even after other apps or unrelated files changed.
    pin = selected_pin(service)
    revision = subprocess.check_output([
        "git", "log", "--first-parent", "-1", "--format=%H", "-S", pin, "--", VPS_PATH,
    ], cwd=ROOT, text=True).strip()
    require(revision, "missing VPS release history")
    before, after = (subprocess.check_output(
        ["git", "show", f"{revision}{suffix}:{VPS_PATH}"], cwd=ROOT, text=True)
        for suffix in ("^1", ""))
    old, new = change(VPS_PATH, before, after)
    require(new == pin, "unexpected VPS target")
    verify(old, new, VPS_PATH)
    print(f"Verified {old} -> {new}")
    return old


def manual_request(action, service, previous):
    pin = selected_pin(service)
    if action == "verify":
        return [pin, pin]
    require(action == "deploy" and previous and previous != pin, "missing verified upgrade")
    validate_vps_pin(service, previous)
    return [previous, pin]


def main():
    key = os.environ.pop("VPS_UPDATE_KEY", "")
    args = sys.argv[1:]
    if len(args) == 2 and args[0] == "--plan":
        previous = previous_release(args[1])
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print(f"previous={previous}", file=output)
        return
    if len(args) == 3 and args[0] == "--manual":
        pairs = [manual_request(args[1], args[2], os.getenv("PREVIOUS"))]
    else:
        require(args in ([], ["--check"]), "unknown VPS command")
        pairs = requests(bool(args))
    require(key, "missing restricted VPS update key")
    with tempfile.TemporaryDirectory(dir="/dev/shm") as tmp:
        identity = Path(tmp) / "key"
        identity.write_text(key.strip() + "\n")
        identity.chmod(0o600)
        for request in pairs:
            subprocess.run([
                "ssh", "-F", "/dev/null", "-T", "-S", "none", "-i", str(identity),
                "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none",
                "-o", "ClearAllForwardings=yes", "-o", "StrictHostKeyChecking=yes",
                "-o", f"UserKnownHostsFile={ROOT}/infra/vps/known_hosts",
                "-o", "GlobalKnownHostsFile=/dev/null", "-o", "ConnectTimeout=10",
                "ubuntu@100.65.7.33", "my-server-update",
            ], text=True, input=json.dumps(request) + "\n", check=True, timeout=2100)


if __name__ == "__main__":
    main()
