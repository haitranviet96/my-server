"""Only compare immutable linux/amd64 manifests. No code from PR branches runs here."""
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INVENTORY = json.loads((ROOT / "services/inventory.json").read_text())
PROJECTS = set(INVENTORY["home"] + INVENTORY["manual"])
BASELINES = json.loads(Path(__file__).with_name("baselines.json").read_text())
DIGEST = r"sha256:[0-9a-f]{64}"
VERSION = r"v?([1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
IMAGE = re.compile(r"( +image: |FROM )([a-z0-9][a-z0-9./_-]*)(:[\w.-]+)?(@sha256:[0-9a-f]{64})?( AS builder)?")
EXTRA = {"frigate": "hwaccel.yml", "jellyfin": "transcode.yml",
         "immich": "docker-compose-pgadmin.yml", "caddy": "Dockerfile"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def change(path, before, after):
    parts = path.split("/")
    require(len(parts) == 3 and parts[0] == "services" and parts[1] in PROJECTS, "unknown service")
    _, project, filename = parts
    require(filename in ("compose.yml", EXTRA.get(project)), "unsupported manifest")
    old, new = before.splitlines(True), after.splitlines(True)
    require(len(old) == len(new), "not an image-only diff")
    pairs = set()
    for a, b in zip(old, new):
        if a == b:
            continue
        x, y = (IMAGE.fullmatch(line.removesuffix("\n")) for line in (a, b))
        require(x and y and x[1] == y[1] and x[2] == y[2] and x[5] == y[5]
                and y[4] and a.endswith("\n") == b.endswith("\n"), "unexpected edit or missing pin")
        if x[3] != y[3]:
            require(all(re.fullmatch(VERSION, (m[3] or "")[1:]) for m in (x, y)),
                    "channel or variant change")
        ref = x[2] + (x[3] or "")
        digest = x[4][1:] if x[4] else BASELINES.get(ref)
        require(digest and re.fullmatch(DIGEST, digest), "review initial pin without a baseline")
        pairs.add((ref + "@" + digest, y[2] + (y[3] or "") + y[4]))
    require(len(pairs) == 1, "expected one image update")
    return pairs.pop()


def inspect(ref, mode):
    # Keep the GitHub App token out of the registry process.
    return subprocess.check_output(
        ["skopeo", "--override-os", "linux", "--override-arch", "amd64", "inspect",
         mode, "docker://" + ref], timeout=45, stderr=subprocess.DEVNULL,
        env={"PATH": os.environ["PATH"], "HOME": os.environ["HOME"]})


def release(pin):
    ref, digest = pin.split("@")
    repo, _, tag = ref.partition(":")
    if "/" not in repo:
        repo = "docker.io/library/" + repo
    elif "." not in repo.split("/")[0]:
        repo = "docker.io/" + repo
    cfg = json.loads(inspect(repo + "@" + digest, "--config"))
    require(cfg.get("architecture") == "amd64" and cfg.get("os") == "linux", "wrong platform")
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
        if not versions:
            raw = inspect(repo + ":" + tag, "--raw")
            require("sha256:" + hashlib.sha256(raw).hexdigest() == digest, "tag does not resolve to pin")
        versions.append(tuple(map(int, tagged.groups())))
    require(len(set(versions)) == 1, "missing or conflicting release evidence")
    return versions[0]


def verify(old, new):
    require(old.split("@")[1] != new.split("@")[1], "unchanged artifact")
    start, end = release(old), release(new)
    require(start[0] == end[0] and start < end, "not a stable patch or minor upgrade")
    print(f"Confirmed {start} -> {end}")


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
    verify(*merged()[1:])
