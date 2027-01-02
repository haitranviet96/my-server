"""Select home workloads from a Git diff, using a fixed allowlist."""
import argparse
import json
import re
import subprocess
from pathlib import Path


def inventory(root):
    data = json.loads((root / "services/inventory.json").read_text())
    names = data["home"] + data["manual"]
    if len(set(names)) != len(names) or any(
        not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name)
        or not (root / "services" / name / "compose.yml").is_file()
        for name in names
    ):
        raise ValueError("Invalid, missing or duplicate service in inventory")
    return data["home"]


def select(root, changes, requested=""):
    home = inventory(root)
    if requested:
        if requested == "nixos":
            return [], True
        if requested not in home:
            raise ValueError("Choose a managed home service or nixos")
        return [requested], False

    services = []
    for name in home:
        folder = f"services/{name}/"
        shared_env = "services/docker.env" in changes and "../docker.env" in (
            root / folder / "compose.yml"
        ).read_text()
        if shared_env or any(path.startswith(folder) for path in changes):
            services.append(name)
    return services, host_changed(changes)


def host_changed(changes):
    return any(
        (path.startswith("infra/") and not path.startswith("infra/vps/")
         and path.endswith((".nix", ".lock", ".conf", "secrets.yaml")))
        or path in {"infra/modules/recover-gateway.sh", "scripts/backup/gdrive-sync.sh"}
        for path in changes
    )


def video_checks(root, changes):
    selected, _ = select(root, changes)
    return [name for name in ("frigate", "jellyfin") if name in selected]


def protected_checks(root, changes):
    selected, _ = select(root, changes)
    return [name for name in ("immich",) if name in selected]


def gateway_checks(root, changes):
    selected, _ = select(root, changes)
    checks = [name for name in ("seerr", "caddy") if name in selected]
    if "infra/vps/home-gateway.Caddyfile" in changes:
        checks.append("vps-home-gateway")
    return checks


def automatic(root, changes):
    selected, _ = select(root, changes)
    allowed = (
        "flaresolverr", "glances", "filebrowser", "scrutiny",
        "prowlarr", "qbittorrent", "radarr", "sonarr", "bazarr", "speedtest-tracker",
    )
    return [name for name in allowed if name in selected]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--before")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--service")
    mode.add_argument("--automatic", action="store_true")
    args = parser.parse_args()
    changed = set()
    if not args.service:
        if not args.before or not re.fullmatch("[a-f0-9]{40}", args.before):
            parser.error("Expected a push base SHA or a managed service")
        if args.before == "0" * 40:
            parser.error("Cannot determine a safe deployment diff for a new branch")
        diff = subprocess.check_output(
            ["git", "diff", "--no-renames", "--name-only", "-z", args.before, "HEAD", "--"]
        )
        changed = set(diff.decode().split("\0"))
    if args.automatic:
        selected, rebuild = automatic(Path.cwd(), changed), False
        print("verify_host=" + str(host_changed(changed)).lower())
        print("gateway=" + " ".join(gateway_checks(Path.cwd(), changed)))
        print("protected=" + " ".join(protected_checks(Path.cwd(), changed)))
        print("video=" + " ".join(video_checks(Path.cwd(), changed)))
    else:
        selected, rebuild = select(Path.cwd(), changed, args.service)
    print("services=" + " ".join(selected))
    print("rebuild=" + str(rebuild).lower())
