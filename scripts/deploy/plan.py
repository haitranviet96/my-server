"""Select home workloads from a Git diff, using a fixed allowlist."""
import argparse
import json
import os
import re
import subprocess
from pathlib import Path

from scripts.updates import policy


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
        or path in {
            "infra/modules/recover-gateway.sh", "infra/modules/stage-nixos.sh",
            "scripts/backup/gdrive-sync.sh",
        }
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


def image_plan(root, changes, before, head="HEAD"):
    """Separate maintainer image pins from ordinary configuration changes."""
    pins, manual = set(), set()
    remaining = changes.copy()
    home = inventory(root)
    # New, deleted and renamed manifests still need the ordinary checks.
    modified = subprocess.check_output(
        ["git", "diff", "--no-renames", "--diff-filter=M", "--name-only", "-z",
         before, head, "--", "services/"], cwd=root)
    for path in changes.intersection(modified.decode().split("\0")):
        parts = path.split("/")
        if len(parts) != 3 or parts[1] not in home:
            continue
        _, name, filename = parts
        if filename not in ("compose.yml", policy.EXTRA.get(name)):
            continue
        old, new = (subprocess.check_output(["git", "show", f"{rev}:{path}"], cwd=root).decode()
                    for rev in (before, head))
        try:
            matches = policy.matching_initial_pins(old, new)
        except policy.ReviewRequired:
            continue
        remaining.remove(path)
        if matches:
            pins.add(name)
        else:
            manual.add(name)
    # A shared env edit or another file in the same project still selects it.
    ordinary = set(select(root, remaining)[0])
    return remaining, sorted(pins - manual - ordinary), sorted(manual - ordinary)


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
        changed = set(diff.decode().split("\0")) - {""}
    if args.automatic:
        changed, pins, manual = image_plan(Path.cwd(), changed, args.before)
        print("pins=" + " ".join(pins))
        print("manual=" + " ".join(manual))
        if (pins or manual) and "GITHUB_STEP_SUMMARY" in os.environ:
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
                if pins:
                    print("Initial pins match recorded baselines. No restart for " +
                          ", ".join(pins) + ".", file=summary)
                if manual:
                    print("\n**Manual image review required** for " + ", ".join(manual) +
                          ". No rollout or live check ran for these projects. "
                          "Check the active profile and running digest before applying.", file=summary)
        selected, rebuild = automatic(Path.cwd(), changed), False
        print("verify_host=" + str(host_changed(changed)).lower())
        print("gateway=" + " ".join(gateway_checks(Path.cwd(), changed)))
        print("protected=" + " ".join(protected_checks(Path.cwd(), changed)))
        print("video=" + " ".join(video_checks(Path.cwd(), changed)))
    else:
        selected, rebuild = select(Path.cwd(), changed, args.service)
    print("services=" + " ".join(selected))
    print("rebuild=" + str(rebuild).lower())
