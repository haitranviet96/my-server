"""Run one explicit home action from a validated main checkout."""
import argparse
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from scripts.deploy.plan import inventory
from scripts.updates.deploy import MEDIA, image_id, inspect, mounts, prepare, ready, run
from scripts.updates.policy import DIGEST, ROOT, require

APPS = {"immich": ("immich-server", "immich-machine-learning"),
        "jellyfin": ("jellyfin",), "seerr": ("seerr",)}
MONITORING = {"filebrowser", "scrutiny", "speedtest-tracker"}
HELPERS = {"glances", "flaresolverr"}


def script(name, *args, secret=""):
    env = os.environ.copy()
    if secret:
        env["SOPS_AGE_KEY"] = secret
    subprocess.run(["bash", f"scripts/deploy/{name}.sh", *args], check=True, env=env)


def live_container(config, key):
    name = config["services"][key]["container_name"]
    live = inspect(name)
    labels = live["Config"]["Labels"]
    require(labels["com.docker.compose.project"] == config["name"]
            and labels["com.docker.compose.service"] == key
            and live["State"]["Running"], f"Check {name} identity and running state")
    return live


def rollout(service, compose, include_valkey=False):
    config = json.loads(run(*compose, "config", "--format", "json"))
    keys = APPS[service]
    if include_valkey:
        require(service == "immich", "Valkey belongs to Immich")
        keys = ("redis", *keys)
    previous = {}
    for key, spec in config["services"].items():
        live = live_container(config, key)
        require(re.search("@" + DIGEST + "$", spec["image"]), "Expected pinned image")
        if key not in keys:
            require(service == "immich" and key in ("database", "redis"), "Unexpected dependency")
            try:
                expected_id = image_id(spec["image"])
            except RuntimeError:
                raise ValueError(f"Review {key} dependency. Its pin is unavailable locally.") from None
            require(live["Image"] == expected_id, f"Review {key} dependency drift")
        else:
            expected = sorted((v["source"], v["target"], not v.get("read_only"))
                              for v in spec.get("volumes", []))
            require(mounts(live) == expected, f"Review {key} storage changes on the host")
            previous[key] = live
        if "Health" in live["State"]:
            require(live["State"]["Health"]["Status"] == "healthy", f"Check {key} health")
    if service == "immich":
        versions = {config["services"][k]["image"].split("@")[0].split(":")[-1] for k in APPS[service]}
        require(len(versions) == 1, "Immich versions must match")
    run(*compose, "pull", *keys, timeout=1200)
    for key in keys:
        name = config["services"][key]["container_name"]
        require(inspect(name)["Id"] == previous[key]["Id"], "Container changed during pull")
        run("docker", "image", "tag", previous[key]["Image"], f"my-server-rollback/{name}:previous")
    run(*compose, "up", "-d", "--no-deps", "--no-build", "--pull", "never",
        "--wait", "--wait-timeout", "300", *keys, timeout=360)


def verify(service):
    if service in ("jellyfin", "frigate"):
        return script("verify-video", service)
    if service == "immich":
        return script("verify-protected", service)
    if service in ("seerr", "caddy"):
        return script("verify-gateway")
    compose = ["docker", "compose", "--env-file", "/dev/null", "-f",
               f"services/{service}/compose.yml"]
    config = json.loads(run(*compose, "config", "--no-env-resolution", "--format", "json"))
    live = live_container(config, service)
    try:
        expected = image_id(config["services"][service]["image"])
    except RuntimeError:
        raise ValueError(f"{service} Compose image is unavailable locally") from None
    require(live["Image"] == expected, "Running image differs from local Compose reference")
    if service not in ("speedtest-tracker", "filebrowser"):
        actual = live["Config"]["Labels"]["com.docker.compose.config-hash"]
        digest = run("bash", "scripts/deploy/config-hash.sh", service, actual,
                     config["services"][service]["image"], *compose)
        require(digest == f"{service} {actual}", "Review Compose configuration drift")
    if service == "glances":
        run("docker", "exec", service, "python3", "-c",
            "import socket; socket.create_connection(('127.0.0.1', 61209), 5).close()")
    elif service == "netdata":
        run("curl", "-fsS", "--max-time", "5", "http://127.0.0.1:19999/api/v1/info")
    else:
        ready(service, expected, mounts(live))
    if service == "filebrowser":
        require(run("docker", "exec", service, "cat", "/home/filebrowser/config.yaml")
                == (ROOT / "services/filebrowser/config.yaml").read_text().strip(),
                "Check the persistent File Browser configuration")


def execute(action, service, secret, include_valkey=False):
    require(not include_valkey or (service == "immich" and action == "deploy"),
            "Include Valkey only when deploying Immich")
    require(service in inventory(ROOT) and action in ("deploy", "verify"), "Invalid selection")
    if action == "deploy":
        if service in MEDIA:
            script("media", service, "--deploy")
        elif service in MONITORING:
            script("monitoring", service, secret=secret if service == "speedtest-tracker" else "")
        elif service in HELPERS:
            script("helpers", service)
        elif service in APPS:
            with tempfile.TemporaryDirectory(dir="/dev/shm") as work:
                _, compose = prepare(Path(work), f"services/{service}/compose.yml", secret)
                rollout(service, compose, include_valkey)
        else:
            raise ValueError(f"{service} is verify-only")
    verify(service)
    print(f"{service} verification passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["deploy", "verify"])
    parser.add_argument("service", choices=inventory(ROOT))
    args = parser.parse_args()
    os.umask(0o077)
    os.environ["COMPOSE_IGNORE_ORPHANS"] = "true"
    try:
        execute(args.action, args.service, os.environ.pop("SOPS_AGE_KEY", ""),
                os.environ.get("INCLUDE_VALKEY") == "true")
    except (RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"{args.action} {args.service} failed: {exc}") from None
