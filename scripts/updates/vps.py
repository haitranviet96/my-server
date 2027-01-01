"""Send immutable image references to the restricted VPS update command."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from scripts.updates.policy import ROOT, VPS_PATH, merged, require, vps_pins


def requests(check):
    if check:
        return [[pin, pin] for pin in vps_pins((ROOT / VPS_PATH).read_text()).values()]
    path, old, new = merged()
    require(path == VPS_PATH, "expected a VPS release")
    return [[old, new]]


def main():
    require(sys.argv[1:] in ([], ["--check"]), "expected no arguments or --check")
    key = os.environ.pop("VPS_UPDATE_KEY", "")
    require(key, "missing restricted VPS update key")
    with tempfile.TemporaryDirectory(dir="/dev/shm") as tmp:
        identity = Path(tmp) / "key"
        identity.write_text(key.strip() + "\n")
        identity.chmod(0o600)
        for request in requests(bool(sys.argv[1:])):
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
