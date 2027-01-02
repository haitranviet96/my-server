"""Only compare immutable manifests for the target architecture. No code from PR branches runs here."""
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INVENTORY = json.loads((ROOT / "services/inventory.json").read_text())
RENOVATE = json.loads((ROOT / "renovate.json").read_text())
PROJECTS = set(INVENTORY["home"] + INVENTORY["manual"])
BASELINES = json.loads(Path(__file__).with_name("baselines.json").read_text())
VPS_PATH = "infra/vps/images/compose.yml"
VPS_IMAGES = {"vaultwarden": "vaultwarden/server", "uptime-kuma": "louislam/uptime-kuma"}
DIGEST = r"sha256:[0-9a-f]{64}"
STABLE = r"([1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
VERSION = "v?" + STABLE
IMAGE = re.compile(r"( +image: |FROM )([a-z0-9][a-z0-9./_-]*)(:[\w.-]+)?(@sha256:[0-9a-f]{64})?( AS builder)?")
EXTRA = {"frigate": "hwaccel.yml", "jellyfin": "transcode.yml",
         "immich": "docker-compose-pgadmin.yml", "caddy": "Dockerfile"}


class ReviewRequired(ValueError):
    """Policy decision safe to show on a pull request."""


def require(ok, reason):
    if not ok:
        raise ReviewRequired(reason)


def validate_vps_pin(service, pin):
    repo = VPS_IMAGES[service]
    require(re.fullmatch(rf"{re.escape(repo)}:{STABLE}@{DIGEST}", pin), "unexpected VPS image pin")


def vps_pins(text):
    pins = {}
    for service, repo in VPS_IMAGES.items():
        matches = re.findall(rf"^  {service}:\n    image: ({re.escape(repo)}:[^\s]+)$", text, re.M)
        require(len(matches) == 1, "unexpected VPS image pin")
        validate_vps_pin(service, matches[0])
        pins[service] = matches[0]
    return pins


LOCK = "infra/flake.lock"
IMMICH = "services/immich/compose.yml"
APPS = {"ghcr.io/immich-app/immich-server", "ghcr.io/immich-app/immich-machine-learning"}


def verify_lock(before, after):
    old, new = json.loads(before), json.loads(after)
    require(isinstance(old, dict) and isinstance(new, dict) and isinstance(old.get("nodes"), dict)
            and isinstance(new.get("nodes"), dict), "invalid flake lock")
    changed = False
    for name, node in old["nodes"].items():
        previous = node.get("locked")
        current = new["nodes"].get(name)
        require(isinstance(current, dict), "flake input removed")
        if previous == current.get("locked"):
            continue
        updated = current.get("locked")
        require(isinstance(previous, dict) and previous.get("type") == "github"
                and isinstance(updated, dict), "unexpected flake input")
        require(isinstance(updated.get("rev"), str) and re.fullmatch("[0-9a-f]{40}", updated["rev"])
                and updated["rev"] != previous["rev"]
                and isinstance(updated.get("narHash"), str)
                and re.fullmatch(r"sha256-[A-Za-z0-9+/]{43}=", updated["narHash"])
                and updated["narHash"] != previous["narHash"]
                and type(updated.get("lastModified")) is int
                and updated["lastModified"] >= previous["lastModified"], "invalid flake revision")
        for key in ("rev", "narHash", "lastModified"):
            previous[key] = updated[key]
        changed = True
    require(changed and old == new, "only existing flake input revisions may change")


def change(path, before, after):
    if path == LOCK:
        verify_lock(before, after)
        return before, after
    if path == VPS_PATH:
        old, new = vps_pins(before), vps_pins(after)
        changed = [key for key in old if old[key] != new[key]]
        require(len(changed) == 1, "expected one VPS service")
        key = changed[0]
        require(before.replace(old[key], new[key], 1) == after, "unexpected VPS edit")
        return old[key], new[key]

    parts = path.split("/")
    require(len(parts) == 3 and parts[0] == "services" and parts[1] in PROJECTS, "unknown service")
    _, project, filename = parts
    # Existing PRs can outlive a change to Renovate's scan scope.
    require(f"services/{project}/**" not in RENOVATE["ignorePaths"], "service excluded from Renovate")
    require(filename in ("compose.yml", EXTRA.get(project)), "unsupported manifest")
    pairs = set()
    for x, y in image_edits(before, after):
        if x[3] != y[3]:
            require(all(re.fullmatch(VERSION, (m[3] or "")[1:]) for m in (x, y)),
                    "channel or variant change")
        ref = x[2] + (x[3] or "")
        digest = x[4][1:] if x[4] else BASELINES.get(ref)
        require(digest and re.fullmatch(DIGEST, digest), "no recorded baseline for this image. Compare the proposed digest with the running image before merging")
        pairs.add((ref + "@" + digest, y[2] + (y[3] or "") + y[4]))
    if path == IMMICH and any(a.split(":")[0] in APPS for a, _ in pairs):
        require(len(pairs) == 2 and {a.split(":")[0] for a, _ in pairs} == APPS,
                "both Immich applications must update together")
        return tuple(zip(*sorted(pairs)))
    require(len(pairs) == 1, "expected one image update")
    return pairs.pop()


def image_edits(before, after):
    """Parse pinned image replacements without deciding release eligibility."""
    old, new = before.splitlines(True), after.splitlines(True)
    require(len(old) == len(new), "not an image-only diff")
    edits = []
    for a, b in zip(old, new):
        if a == b:
            continue
        x, y = (IMAGE.fullmatch(line.removesuffix("\n")) for line in (a, b))
        require(x and y and x[1] == y[1] and x[2] == y[2] and x[5] == y[5]
                and y[4] and a.endswith("\n") == b.endswith("\n"), "unexpected edit or missing pin")
        edits.append((x, y))
    require(edits, "no image changes")
    return edits


def matching_initial_pins(before, after):
    """Return False for other pinned replacements and reject configuration edits."""
    return all(not old[4] and old[3] == new[3]
               and BASELINES.get(old[2] + (old[3] or "")) == new[4][1:]
               for old, new in image_edits(before, after))


def inspect(ref, mode, arch):
    # Keep the GitHub App token out of the registry process.
    return subprocess.check_output(
        ["skopeo", "--override-os", "linux", "--override-arch", arch, "inspect",
         "--no-creds", "--retry-times", "2", mode, "docker://" + ref], timeout=90, stderr=subprocess.DEVNULL,
        env={"PATH": os.environ["PATH"], "HOME": os.environ["HOME"]})


def release(pin, arch="amd64"):
    ref, digest = pin.split("@")
    repo, _, tag = ref.partition(":")
    if "/" not in repo:
        repo = "docker.io/library/" + repo
    elif "." not in repo.split("/")[0]:
        repo = "docker.io/" + repo
    cfg = json.loads(inspect(repo + "@" + digest, "--config", arch))
    require(cfg.get("architecture") == arch and cfg.get("os") == "linux", "wrong platform")
    config = cfg["config"]
    label = (config.get("Labels") or {}).get("org.opencontainers.image.version")
    versions = []
    if label:
        pattern = VERSION
        if repo.startswith("lscr.io/linuxserver/"):
            pattern += r"(?:\.\d+)?(?:_v\d+\.\d+\.\d+)?-ls\d+"
        elif repo == "docker.io/nicolargo/glances":
            pattern += r"(?:\.\d+)?"
        m = re.fullmatch(pattern, label)
        require(m, "unknown or pre-release version label")
        versions.append(tuple(map(int, m.groups())))
    key = {"docker.io/valkey/valkey": "VALKEY_VERSION", "docker.io/library/caddy": "CADDY_VERSION",
           "docker.io/library/mysql": "MYSQL_VERSION", "docker.io/library/ghost": "GHOST_VERSION",
           "docker.io/vaultwarden/server": "VW_VERSION"}.get(repo)
    for entry in config.get("Env") or []:
        if key and entry.startswith(key + "="):
            m = re.fullmatch(VERSION, entry.split("=", 1)[1])
            require(m, "unsupported embedded release")
            versions.append(tuple(map(int, m.groups())))
    tagged = re.fullmatch(VERSION, tag)
    if tagged:
        if not versions or arch == "arm64" or repo in APPS:
            raw = inspect(repo + ":" + tag, "--raw", arch)
            require("sha256:" + hashlib.sha256(raw).hexdigest() == digest, "tag does not resolve to pin")
        versions.append(tuple(map(int, tagged.groups())))
    require(len(set(versions)) == 1, "missing or conflicting release evidence")
    return versions[0]


def verify(old, new, path=None):
    if path == LOCK:
        verify_lock(old, new)
        return "lock"
    if path == IMMICH and isinstance(old, tuple):
        for pins in (old, new):
            tags = {pin.split("@")[0].split(":")[-1] for pin in pins}
            require(len(tags) == 1 and re.fullmatch(VERSION, next(iter(tags))),
                    "Immich versions must match")
        for start, end in zip(old, new):
            verify(start, end)
        return "immich"
    # change() produces identical references only when adding a missing pin.
    if path and path != VPS_PATH and old == new:
        ref, digest = old.split("@")
        require(BASELINES.get(ref) == digest, "pin does not match recorded baseline")
        return "pin"
    require(old.split("@")[1] != new.split("@")[1], "unchanged artifact")
    arch = "arm64" if path == VPS_PATH else "amd64"
    start, end = release(old, arch), release(new, arch)
    versions = " → ".join(".".join(map(str, v)) for v in (start, end))
    require(start[0] == end[0] and start < end, f"{versions} is not a stable patch or minor upgrade")
    print(f"Confirmed {start} -> {end}")
    return "vps" if path == VPS_PATH else "home"


def merged():
    base = os.environ["BEFORE"]
    require(re.fullmatch("[0-9a-f]{40}", base), "invalid base")
    parent = subprocess.check_output(["git", "rev-parse", "HEAD^1"], text=True).strip()
    require(parent == base, "expected one merge")
    paths = subprocess.check_output(["git", "diff", "--name-only", "--no-renames", base, "HEAD"],
                                    text=True).splitlines()
    require(len(paths) == 1, "expected one changed file")
    path = paths[0]
    old, new = change(path, *(subprocess.check_output(["git", "show", f"{rev}:{path}"]).decode()
                              for rev in (base, "HEAD")))
    return path, old, new


if __name__ == "__main__":
    path, old, new = merged()
    target = verify(old, new, path)
    if target in ("lock", "immich"):
        print(f"target={target}. Verified merge. Apply manually.")
    if target == "pin":
        print("Initial pin matches recorded baseline. Skipping deployment.")
    if "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print("target=" + target, file=output)
