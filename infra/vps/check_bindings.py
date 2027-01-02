"""Offline assertions for rendered Compose bindings and host conflict checks."""
import json
import sys

from host_check import check_ports, check_routes, ingress, public_v6, require


def rejected(fn, *args):
    try:
        fn(*args)
    except SystemExit:
        return
    raise SystemExit(f"{fn.__name__} accepted an unsafe fixture")


config = json.load(sys.stdin)
services = config["services"]
private = "file radarr sonarr bazarr prowlarr qbit glances speed disk mon portainer".split()
hosts = services["uptime-kuma"]["extra_hosts"]
if isinstance(hosts, list):
    hosts = dict(entry.replace("=", ":", 1).split(":", 1) for entry in hosts)
require(hosts == {f"{name}.haivita.top": "100.64.0.1" for name in private},
        "Unexpected private routes in Kuma")
require(not any(s.get("extra_hosts") for n, s in services.items() if n != "uptime-kuma"),
        "Private routes escaped Kuma")
addr = "192.0.2.10"
tail = "100.64.0.2"
actual = sorted((name, port["host_ip"], int(port["published"]), port["target"], port["protocol"])
                for name, service in services.items() for port in service.get("ports", []))
require(services["caddy"].get("sysctls", {}).get("net.ipv4.tcp_congestion_control") == "bbr",
        "VPS Caddy requires TCP BBR")
extra = []
if "--dual-stack" in sys.argv:
    extra = [("caddy", "2001:db8::20", port, port, "tcp") for port in (80, 443)]
require(actual == sorted(extra + [
    ("caddy", addr, 80, 80, "tcp"), ("caddy", addr, 443, 443, "tcp"),
    ("uptime-kuma", tail, 3001, 3001, "tcp"),
]), "Unexpected exposure")
require(services["vaultwarden"]["user"] == "19001:19001" and
        services["uptime-kuma"]["user"] == "19002:19002", "Wrong application identities")
net = config["networks"]["default"]
require(net["ipam"]["config"][0]["subnet"] == "172.30.251.0/24", "Unexpected subnet")
require(net["driver_opts"]["com.docker.network.bridge.name"] == "br-myserver-vps",
        "Unexpected bridge name")
routes = [{"dev": "enp0s6"}]
link = [{"ifname": "enp0s6", "addr_info": [{"scope": "global", "local": addr}]}]
require(ingress(routes, link) == addr, "Wrong address")
rejected(ingress, [], link)
rejected(ingress, routes, link * 2)
rejected(ingress, routes, [{"ifname": "enp0s6", "addr_info": [{"scope": "global", "local": tail}]}])
check_routes([{"dst": "10.1.2.0/24", "dev": "lxdbr0"}])
rejected(check_routes, [{"dst": "172.30.0.0/16", "dev": "lxdbr0"}])
check_ports(addr, [f"tcp LISTEN 0 100 {tail}:443 0.0.0.0:*"], set())
check_ports(addr, [f"tcp LISTEN 0 100 {addr}:443 0.0.0.0:*"], {("tcp", "443")})
for host in ("0.0.0.0", "[::]", "*", addr):
    rejected(check_ports, addr, [f"tcp LISTEN 0 100 {host}:443 *:*"], set())
    check_ports(addr, [f"udp UNCONN 0 100 {host}:443 *:*"], set())
print("VPS bindings, identities and conflict checks passed")

v6 = [{"ifname": "enp0s6", "addr_info": [
    {"scope": "global", "local": "2603:c024:4527:f00::1"},
    {"scope": "global", "local": "2603:c024:4527:f00::2", "temporary": True},
    {"scope": "global", "local": "fd00::1"},
    {"scope": "link", "local": "fe80::1"}]}]
require(public_v6(v6) == {"2603:c024:4527:f00::1"}, "Unexpected public IPv6 selection")
