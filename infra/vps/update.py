#!/usr/bin/python3
"""Root-owned forced command. Accept only one old/new image pair on stdin."""
import fcntl
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
from pathlib import Path

STACK = Path("/srv/my-server")
# Require review of stack changes before using this command with a different Compose file.
COMPOSE_SHA = "15e695038f5d4f2df4689a322c418e966765c72d2ab382039e7706bb65763f97"
APPS = {
    "vaultwarden/server": ("vaultwarden", "VAULTWARDEN_VERSION", "/data"),
    "louislam/uptime-kuma": ("uptime-kuma", "KUMA_VERSION", "/app/data"),
}
PIN = re.compile(r"([a-z-]+/[a-z-]+):([1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)@(sha256:[0-9a-f]{64})")
COMPOSE = ("docker", "compose")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def parse(line):
    pair = json.loads(line)
    require(isinstance(pair, list) and len(pair) == 2 and all(isinstance(x, str) for x in pair),
            "expected two pins")
    a, b = map(PIN.fullmatch, pair)
    require(a and b and a[1] == b[1] and a[1] in APPS, "invalid image")
    require(a[0] == b[0] or (a[2] == b[2] and a[5] != b[5] and
            (int(a[3]), int(a[4])) < (int(b[3]), int(b[4]))), "invalid release")
    return a[1], *pair


def run(*args, timeout=60):
    # Never forward inspect output, rendered secrets or Compose diagnostics to Actions.
    result = subprocess.run(args, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=timeout)
    require(result.returncode == 0, f"{args[0]} {args[1]} failed")
    return result.stdout.strip()


def image(ref):
    info = json.loads(run("docker", "image", "inspect", ref))[0]
    require(info["Architecture"] == "arm64" and info["Os"] == "linux", "wrong platform")
    return info


def config(service, env=".env"):
    def render(*files):
        return json.loads(run(*COMPOSE, "--env-file", env, *files, "config", "--format", "json"))["services"][service]

    wanted = render("-f", "compose.yml")
    require(wanted == render(), "unexpected Compose override")
    return wanted


def check(repo, pin):
    service, _, mount = APPS[repo]
    cid = run(*COMPOSE, "ps", "-q", service)
    require(re.fullmatch("[0-9a-f]{64}", cid), "expected one running container")
    live = json.loads(run("docker", "inspect", "--type", "container", cid))[0]
    wanted = config(service)
    labels = live["Config"]["Labels"]
    require(labels["com.docker.compose.project"] == "my-server-vps"
            and labels["com.docker.compose.service"] == service, "wrong project")
    require(wanted["image"] in (pin, pin.split("@")[0])
            and live["Config"]["Image"] == wanted["image"], "unexpected image reference")
    current = image(pin)
    require(current["Id"] == live["Image"], "running image differs from release pin")
    require(live["State"]["Running"] and live["State"]["Health"]["Status"] == "healthy",
            "app is not healthy")
    require([(m["Type"], m["Source"], m["Destination"], m["RW"]) for m in live["Mounts"]]
            == [("bind", str(STACK / service), mount, True)], "unexpected data mount")
    require(live["Config"]["User"] == wanted["user"], "unexpected app user")
    if service == "vaultwarden":
        # Compose v2 escapes literal dollars in config (including the PHC token).
        # Compare every effective value without logging secrets or relying on that hash.
        expected = dict(item.split("=", 1) for item in current["Config"]["Env"])
        expected.update({k: v.replace("$$", "$") for k, v in wanted["environment"].items()})
        require(expected == dict(item.split("=", 1) for item in live["Config"]["Env"]),
                "vault environment drift")
        settings = json.loads(run(*COMPOSE, "exec", "-T", service, "curl", "-fsS", "--max-time",
                                  "6", "http://127.0.0.1:80/api/config"))
        require(settings["environment"]["vault"] == "https://vault.haivita.top"
                and settings["settings"]["disableUserRegistration"] is True, "vault settings changed")
    else:
        require(run(*COMPOSE, "config", "--hash", service)
                == service + " " + labels["com.docker.compose.config-hash"], "Kuma configuration drift")
    return cid, current["Id"], wanted


def backup():
    run("systemctl", "is-active", "my-server-backup.timer")
    require(run("systemctl", "show", "my-server-backup.service", "--value", "-p", "ActiveState")
            == "inactive", "backup is running or unavailable")
    require(run("systemctl", "show", "my-server-backup.service", "--value", "-p", "Result")
            == "success", "last backup failed")
    receipt = run("journalctl", "-u", "my-server-backup.service", "--since", "26 hours ago",
                  "--no-pager", "-o", "cat", "--grep", "^Verified VPS restore of ", "-n", "1")
    require(re.fullmatch(r"Verified VPS restore of [a-f0-9]{64}", receipt), "no recent verified restore")


def update(repo, old, new):
    service, variable, _ = APPS[repo]
    before = check(repo, old)
    backup()
    if old == new:
        print(f"{service} passed read-only release checks")
        return
    original = Path(".env").read_bytes()
    previous = old.split(":")[1].split("@")[0]
    pattern = rb"^" + variable.encode() + rb"=" + re.escape(previous.encode()) + rb"(?:@sha256:[a-f0-9]{64})?$"
    changed, count = re.subn(pattern, (variable + "=" + new.split(":", 1)[1]).encode(), original, flags=re.M)
    require(count == 1, "unexpected version setting")
    with tempfile.TemporaryDirectory(dir=".") as directory:
        staged = Path(directory) / "release.env"
        staged.write_bytes(changed)
        wanted = config(service, str(staged))
        require(wanted == {**before[2], "image": new}, "unexpected Compose change")
        # Resolve the exact vendor tag independently of the SSH client.
        tag = new.split("@")[0]
        run("docker", "pull", tag, timeout=900)
        target = image(tag)
        require(repo + "@" + new.split("@")[1] in target["RepoDigests"]
                and image(new)["Id"] == target["Id"] != before[1], "release digest mismatch")
        require(check(repo, old) == before and Path(".env").read_bytes() == original, "state changed")
        rollback = f"my-server-rollback/{service}:previous"
        run("docker", "image", "tag", before[1], rollback)
        require(image(rollback)["Id"] == before[1], "previous image unavailable")
        print(f"Keeping {rollback}. Check migrations before recovery.", flush=True)
        os.replace(staged, ".env")
        run(*COMPOSE, "up", "-d", "--no-deps", "--no-build", "--pull", "never",
            "--wait", "--wait-timeout", "180", service, timeout=240)
        check(repo, new)
        print(f"{service} healthy on verified ARM64 release")


def main():
    os.umask(0o077)
    os.chdir(STACK)
    require(platform.machine() == "aarch64" and os.geteuid() == 0, "wrong host")
    require(hashlib.sha256(Path("compose.yml").read_bytes()).hexdigest() == COMPOSE_SHA,
            "review VPS Compose changes")
    request = parse(sys.stdin.readline(512))
    lock = os.open(".", os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        update(*request)
    finally:
        os.close(lock)


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, ValueError, TypeError, subprocess.TimeoutExpired) as error:
        sys.exit(str(error) if type(error) is ValueError else "VPS release check failed")
