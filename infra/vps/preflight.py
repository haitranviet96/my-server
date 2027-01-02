"""Read-only checks before activating the restored VPS services."""

from contextlib import closing
from ipaddress import ip_address, ip_network
import os
from pathlib import Path
import sqlite3
import stat
import sys


def check_database(path, query):
    if path.resolve() != path or (path.stat().st_uid, path.stat().st_gid) != (os.getuid(), os.getgid()):
        sys.exit(f"Expected a restored database owned by the application at {path}")
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            sys.exit(f"SQLite integrity check failed for {path}")
        if not db.execute(query).fetchone():
            sys.exit(f"Failed application data check for {path}")


def preflight(home, vps, data=Path("/srv/my-server"), env=Path("/etc/my-server/vaultwarden.env")):
    tailnet = ip_network("100.64.0.0/10")
    if home == vps or any(ip_address(ip) not in tailnet for ip in (home, vps)):
        sys.exit("Expected two different Tailscale IPv4 addresses")
    if os.path.lexists(data / "vaultwarden/config.json"):
        sys.exit("Review Vaultwarden admin overrides before activating Git settings")
    info = env.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid
            or stat.S_IMODE(info.st_mode) != 0o600 or not info.st_size):
        sys.exit(f"{env} must be a nonempty root-owned file with mode 0600")

    # Drop privileges independently so neither service needs access to the other.
    checks = [
        (19001, "vaultwarden", "rsa_key.pem", "db.sqlite3", "SELECT 1 FROM users LIMIT 1"),
        (19002, "uptime-kuma", "db-config.json", "kuma.db",
         "SELECT 1 FROM status_page WHERE slug = 'haivita' AND published = 1"),
    ]
    for uid, folder, required, database, query in checks:
        directory = data / folder
        info = directory.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_gid != uid
                or stat.S_IMODE(info.st_mode) != 0o700):
            sys.exit(f"Expected a private directory owned by {uid} at {directory}")
        pid = os.fork()
        if pid == 0:
            os.setgroups([])
            os.setgid(uid)
            os.setuid(uid)
            path = directory / required
            if (path.resolve() != path or not path.is_file() or not path.stat().st_size
                    or not os.access(path, os.R_OK)):
                sys.exit(f"Missing or unreadable application file {path}")
            check_database(directory / database, query)
            os._exit(0)
        if os.waitpid(pid, 0)[1] != 0:
            sys.exit(f"Failed preflight checks for {folder}")


if __name__ == "__main__":
    preflight(*sys.argv[1:])
