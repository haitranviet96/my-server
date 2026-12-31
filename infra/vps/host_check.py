"""Read-only Ubuntu host checks before any package or network changes."""
import grp
import ipaddress
import json
from pathlib import Path
import pwd
import subprocess
import sys

POOL = ipaddress.ip_network("172.30.251.0/24")
TAILNET = ipaddress.ip_network("100.64.0.0/10")
BRIDGE = "br-myserver-vps"
IDS = (19001, 19002)


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def ip(*args):
    return json.loads(subprocess.check_output(["ip", "-j", "-4", *args]))


def ingress(routes, addresses):
    require(len(routes) == 1 and routes[0].get("dev") == "enp0s6",
            "Review the VPS default IPv4 interface")
    candidates = [a["local"] for link in addresses if link["ifname"] == "enp0s6"
                  for a in link["addr_info"] if a.get("scope") == "global"]
    require(len(candidates) == 1, "Expected one global-scope IPv4 address on enp0s6")
    addr = ipaddress.IPv4Address(candidates[0])
    require(not (addr.is_unspecified or addr.is_loopback or addr.is_link_local
                 or addr.is_multicast or addr in TAILNET or addr in POOL),
            "Unsafe ingress address")
    return str(addr)


def check_routes(routes):
    for route in routes:
        dst = route.get("dst")
        if dst in (None, "default", "0.0.0.0/0") or route.get("dev") == BRIDGE:
            continue
        require(not ipaddress.ip_network(dst, strict=False).overlaps(POOL),
                "Dedicated VPS bridge subnet overlaps an existing route")


def check_ports(addr, lines, existing):
    for line in lines:
        proto, _, _, _, local, *_ = line.split()
        host, port = local.rsplit(":", 1)
        if (proto, port) not in {("tcp", "80"), ("tcp", "443"), ("udp", "443")}:
            continue
        host = host.strip("[]")
        require(host not in ("*", "::", "0.0.0.0"), "Wildcard listener conflicts with Caddy")
        require(host != addr or (proto, port) in existing, f"Occupied Caddy port {proto}/{port}")


def public_v6(addresses):
    return {str(ipaddress.IPv6Address(a["local"]))
            for link in addresses if link.get("ifname") == "enp0s6"
            for a in link.get("addr_info", []) if a.get("scope") == "global"
            and ipaddress.IPv6Address(a["local"]).is_global
            and not any(a.get(k) for k in ("temporary", "tentative", "deprecated", "dadfailed"))}


def existing_bindings(addr, ipv6):
    if not Path("/var/run/docker.sock").exists():
        return set()
    ids = subprocess.check_output([
        "docker", "ps", "-q", "--filter", "label=com.docker.compose.project=my-server-vps",
        "--filter", "label=com.docker.compose.service=caddy"], text=True).split()
    bindings = set()
    for cid in ids:
        ports = json.loads(subprocess.check_output([
            "docker", "inspect", "-f", "{{json .NetworkSettings.Ports}}", cid]))
        for key, entries in ports.items():
            for item in entries or []:
                if item["HostIp"] in ipv6:
                    continue
                require(item["HostIp"] == addr, "Review existing gateway bindings before proceeding")
                bindings.add((key.split("/")[1], item["HostPort"]))
    return bindings


def main():
    require(not Path("/var/run/reboot-required").exists(),
            "Reboot pending. Coordinate with Anbox and LXD before provisioning")
    for identifier in IDS:
        for lookup in (pwd.getpwuid, grp.getgrgid):
            try:
                lookup(identifier)
            except KeyError:
                continue
            sys.exit(f"UID or GID {identifier} already assigned on the host")
    addr = ingress(ip("route", "show", "default"), ip("addr", "show"))
    check_routes(ip("route", "show", "table", "all"))
    check_ports(addr, subprocess.check_output(["ss", "-H", "-lntu"], text=True).splitlines(),
                existing_bindings(addr, public_v6(json.loads(subprocess.check_output(
                    ["ip", "-j", "-6", "addr", "show", "dev", "enp0s6"])))))
    print(addr)


if __name__ == "__main__":
    main()
