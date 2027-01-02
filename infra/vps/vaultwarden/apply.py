"""Operator-only Vaultwarden settings update. Receive decrypted dotenv on stdin."""
import fcntl
import hashlib
import os
from pathlib import Path
import runpy
import sys
import tempfile


ENV = Path("/etc/my-server/vaultwarden.env")
OVERRIDE = Path("vaultwarden/config.json")


def check_overrides():
    if os.path.lexists(OVERRIDE):
        raise ValueError("Review admin config.json before applying Git settings")


def install(path, content, restart):
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        staged = Path(directory) / "candidate.env"
        previous = Path(directory) / "previous.env"
        staged.write_bytes(content)
        staged.chmod(0o600)
        os.link(path, previous)
        check_overrides()
        os.replace(staged, path)
        try:
            restart()
        except Exception:
            os.replace(previous, path)
            restart()
            raise


def lock_stack():
    os.umask(0o077)
    # Share the installed release helper's lock, image checks and health checks.
    release = runpy.run_path("/usr/local/sbin/my-server-update")
    os.chdir(release["STACK"])
    lock = os.open(".", os.O_DIRECTORY)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return release


def apply(release, pin, content, preview):
    require = release["require"]
    check_overrides()
    require(hashlib.sha256(Path("compose.yml").read_bytes()).hexdigest() == release["COMPOSE_SHA"],
            "Unexpected stack configuration")
    require(ENV.resolve() == ENV and ENV.is_file() and ENV.stat().st_uid == 0
            and ENV.stat().st_mode & 0o777 == 0o600, "Unexpected environment file")
    repo = "vaultwarden/server"
    _, _, current = release["check"](repo, pin)
    if ENV.read_bytes() == content:
        return "unchanged"
    release["backup"]()
    with tempfile.NamedTemporaryFile(dir="/dev/shm") as candidate:
        candidate.write(content)
        candidate.flush()
        os.environ["VAULTWARDEN_ENV_FILE"] = candidate.name
        try:
            wanted = release["config"]("vaultwarden")
        finally:
            del os.environ["VAULTWARDEN_ENV_FILE"]
    env = wanted["environment"]
    require(wanted == {**current, "environment": env}, "Unexpected service change")
    require(env.get("ADMIN_TOKEN", "").replace("$$", "$").startswith("$argon2")
            and not {"CONFIG_FILE", "ENV_FILE", "DISABLE_ADMIN_TOKEN"} & env.keys(),
            "Review admin token or settings source")
    if preview:
        return "changed"

    def restart():
        release["run"]("docker", "compose", "up", "-d", "--no-deps", "--no-build",
                       "--pull", "never", "--force-recreate", "--wait", "--wait-timeout",
                       "180", "vaultwarden", timeout=240)
        release["check"](repo, pin)

    install(ENV, content, restart)
    return "changed"


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[2] not in ("preview", "apply"):
        sys.exit("Expected a pin and preview or apply")
    print(apply(lock_stack(), sys.argv[1], sys.stdin.buffer.read(), sys.argv[2] == "preview"))
