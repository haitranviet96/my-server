"""Apply one verified image revision to an existing, matching Compose service."""
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from scripts.updates.policy import ROOT, merged, require

MEDIA = {"bazarr": 6767, "prowlarr": 9696, "qbittorrent": 8080, "radarr": 7878, "sonarr": 8989}
HTTP = {**MEDIA, "speedtest-tracker": 80, "scrutiny": 8080,
        "filebrowser": 8080, "jellyfin": 8096, "seerr": 5055,
        "czkawka": 5800, "pgadmin4_container": 80, "ollama": 11434, "open-webui": 8080}
REVERSIBLE = {"flaresolverr", "glances", "caddy"}


def run(*args, env=None, timeout=300):
    # Compose output and Docker inspect data can contain credentials.
    result = subprocess.run(args, env=env, timeout=timeout, capture_output=True)
    if result.returncode:
        raise RuntimeError(f"{args[0]} {args[1]} failed (exit {result.returncode})")
    return result.stdout.decode().strip()


def inspect(name):
    return json.loads(run("docker", "inspect", "--type", "container", name))[0]


def image_id(ref):
    return run("docker", "image", "inspect", "--format", "{{.Id}}", ref)


def mounts(info):
    return sorted((m["Source"], m["Destination"], m["RW"]) for m in info["Mounts"]
                  if m["Type"] != "tmpfs")


def media(name, action):
    run("bash", "-ec", 'source scripts/deploy/media-checks.sh; service=$1; port=$2; '
        'if [[ $3 == idle ]]; then check_idle; else check_paths "$3"; fi',
        "media", name, str(MEDIA[name]), action)


def health(name, expected, bindings):
    live = inspect(name)
    require(live["Image"] == expected and live["State"]["Status"] == "running"
            and mounts(live) == bindings, "image, storage or runtime mismatch")
    healthcheck = live["State"].get("Health")
    if healthcheck:
        require(healthcheck["Status"] == "healthy", "container unhealthy")
    if name in MEDIA:
        media(name, "after")
    if name in HTTP:
        suffix = {"jellyfin": "/health", "seerr": "/api/v1/settings/public"}
        run("docker", "exec", "caddy", "curl", "-fsS", "--max-time", "6", "-o", "/dev/null",
            f"http://{name}:{HTTP[name]}{suffix.get(name, '/')}")
    elif name == "portainer":
        run("docker", "exec", "caddy", "curl", "-kfsS", "--max-time", "6",
            "https://portainer:9443/api/status")
    elif name == "ghost-db":
        run("docker", "exec", name, "mysqladmin", "ping", "--silent")
    elif name == "ghost":
        run("docker", "exec", name, "node", "-e",
            "fetch('http://127.0.0.1:2368/',{redirect:'manual'}).then(r=>process.exit(r.status>=400?1:0))",
            timeout=15)
    elif name == "windows11":
        run("curl", "-fsS", "--max-time", "6", "http://127.0.0.1:8006/")
    elif name == "caddy":
        run("bash", "scripts/deploy/verify-gateway.sh")
    else:
        require(healthcheck, "no readiness probe available")


def ready(name, expected, bindings):
    for attempt in range(20):
        try:
            health(name, expected, bindings)
            return
        except (RuntimeError, ValueError, subprocess.TimeoutExpired):
            if attempt == 19:
                raise
            time.sleep(3)


def update(compose, key, name, previous, target, bindings, directory):
    rollback = f"my-server-rollback/{name}:previous"
    run("docker", "image", "tag", previous, rollback)
    require(image_id(rollback) == previous, "could not retain previous image")
    args = ["up", "-d", "--no-deps", "--no-build", "--pull", "never",
            "--wait", "--wait-timeout", "180", key]
    try:
        run(*compose, *args)
        ready(name, target, bindings)
    except (RuntimeError, ValueError, subprocess.TimeoutExpired):
        if name in REVERSIBLE:
            override = directory / "rollback.json"
            override.write_text(json.dumps({"services": {key: {"image": rollback}}}))
            run(*compose, "-f", str(override), *args)
            ready(name, previous, bindings)
            print("Restored previous image and verified readiness")
        else:
            print(f"Previous image retained as {rollback}. Check data migrations before recovery.")
        raise


def prepare(root, path, secret):
    project = path.split("/")[1]
    directory = root / project
    directory.mkdir()
    shutil.copy(ROOT / "services/docker.env", root)
    source = ROOT / "services" / project
    for f in source.iterdir():
        if f.is_file() and (f.suffix == ".yml" or f.name in ("Dockerfile", "Caddyfile", ".dockerignore")):
            shutil.copy(f, directory)
    pgadmin = path.endswith("/docker-compose-pgadmin.yml")
    encrypted = "pgadmin.env" if pgadmin else "config.env"
    envfile = directory / encrypted
    if (source / encrypted).exists():
        require(secret, "missing decryption identity")
        data = subprocess.check_output(["sops", "--decrypt", str(source / encrypted)],
                                       env={**os.environ, "SOPS_AGE_KEY": secret},
                                       stderr=subprocess.DEVNULL)
        require(data, "empty service environment")
        envfile.write_bytes(data)
    if project == "czkawka":
        # Avoid resolving the operator's bind mount under the ephemeral runner account.
        manifest = directory / "compose.yml"
        manifest.write_text(manifest.read_text().replace("$" + "{HOME}", "/home/haitv"))
    env = envfile if project in ("ghostcms", "immich") and not pgadmin else "/dev/null"
    manifest = directory / (Path(path).name if pgadmin else "compose.yml")
    compose = ["docker", "compose", "--env-file", str(env), "-f", str(manifest)]
    if project == "filebrowser":
        compose.extend(["--project-directory", "/home/haitv/my-server/services/filebrowser"])
    return directory, compose


def deploy(root, path, old, new, secret):
    if old == new:
        print("No image change. Skipping deployment.")
        return
    project = path.split("/")[1]
    directory, compose = prepare(root, path, secret)
    custom = path.endswith("/Dockerfile")
    file = directory / Path(path).name
    proposed = file.read_bytes()
    original = subprocess.check_output(["git", "show", "HEAD^1:" + path])
    if project == "czkawka":
        original = original.replace(b"$" + b"{HOME}", b"/home/haitv")
    file.write_bytes(original)
    base = json.loads(run(*compose, "config", "--format", "json"))
    file.write_bytes(proposed)
    result = json.loads(run(*compose, "config", "--format", "json"))
    keys = [k for k, v in result["services"].items() if v.get("image") == new or custom]
    if not keys and project in ("jellyfin", "frigate"):
        print("Only an inactive hardware profile changed")
        return
    require(len(keys) == 1, "expected exactly one active image target")
    key = keys[0]
    name = base["services"][key]["container_name"]
    running = run("docker", "ps", "--format", "{{.Names}}").splitlines()
    if name not in running:
        print(f"{name} inactive. No container started.")
        return
    live = inspect(name)
    labels = live["Config"]["Labels"]
    require(labels["com.docker.compose.project"] == base["name"]
            and labels["com.docker.compose.service"] == key, "unexpected project or service")
    previous = live["Image"]
    bindings = mounts(live)
    current_hash = labels["com.docker.compose.config-hash"]
    file.write_bytes(original)
    old_hash = run("bash", "scripts/deploy/config-hash.sh", key, current_hash,
                   "" if custom else old, *compose)
    file.write_bytes(proposed)
    require(old_hash == f"{key} {current_hash}", "live configuration drift, review overrides")
    if not custom:
        require(base["services"][key]["image"].split("@")[0] == old.split("@")[0],
                "wrong active profile")
        require(image_id(old) == previous, "running image differs from verified baseline")
    health(name, previous, bindings)
    if custom:
        # The current gateway still has a legacy bind mount. Never drop it silently.
        require(not any(m[1] == "/etc/caddy/Caddyfile" for m in bindings), "legacy gateway mount")
        run(*compose, "build", key, timeout=900)
        target = image_id(base["name"] + "-" + key)
    else:
        run("docker", "pull", new, timeout=900)
        target = image_id(new)
    if previous == target:
        print("Same platform image. No restart needed.")
        return
    if name in MEDIA:
        media(name, "idle")
    require(inspect(name)["Id"] == live["Id"], "container changed during pull")
    update(compose, key, name, previous, target, bindings, directory)
    print(f"{name} ready on verified image")


if __name__ == "__main__":
    os.umask(0o077)
    identity = os.environ.pop("SOPS_AGE_KEY", "")
    os.environ["COMPOSE_IGNORE_ORPHANS"] = "true"
    with tempfile.TemporaryDirectory(dir="/dev/shm") as work:
        deploy(Path(work), *merged(), identity)
