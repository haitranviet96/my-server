"""Verify the running host or request installation for the next boot."""
import os
from pathlib import Path
import socket
import sys

PROFILE = Path("/nix/var/nix/profiles/system")
ACTIVE = Path("/run/current-system")
BOOTED = Path("/run/booted-system")


def stage(revision, expected):
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(5100)
        client.connect("/run/my-server-boot.sock")
        client.sendall(f"{revision} {expected}\n".encode())
        if client.recv(1) != b"?":
            sys.exit("Build or revision check failed. Inspect the my-server-boot@*.service journal.")
        client.sendall(b"y")
        if client.recv(1) != b"1":
            sys.exit("Staging failed. Check the my-server-boot@*.service journal before retrying.")


def execute(action, revision, expected):
    if action not in ("verify", "deploy") or not expected:
        sys.exit("Expected verify or deploy and a validated system path")
    if action == "deploy":
        stage(revision, expected)

    print(f"Expected {expected}")
    for link in (PROFILE, ACTIVE, BOOTED):
        actual = link.resolve(strict=True)
        print(f"{link} -> {actual}")
        if (action == "verify" or link == PROFILE) and str(actual) != expected:
            sys.exit(f"{link} differs from the validated system")
    if action == "verify":
        if not (BOOTED / "kernel-modules/lib/modules" / os.uname().release).is_dir():
            sys.exit("Running kernel modules missing")
    else:
        print("Next boot configured. Reboot manually and run verify.")


if __name__ == "__main__":
    execute(sys.argv[1], os.environ["GITHUB_SHA"], os.environ["EXPECTED_SYSTEM"])
