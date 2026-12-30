"""Offline assertions for rendered Compose bindings and host conflict checks."""
import json
import sys

from host_check import check_ports, check_routes, ingress, require


def rejected(fn, *args):
    try:
        fn(*args)
    except SystemExit:
        return
    raise SystemExit(f"{fn.__name__} accepted an unsafe fixture")


config = json.load(sys.stdin)
services = config["services"]
addr = "192.0.2.10"
tail = "100.64.0.2"
actual = sorted((name, port["host_ip"], int(port["published"]), port["target"], port["protocol"])
                for name, service in services.items() for port in service.get("ports", []))
require(actual == sorted([
    ("caddy", addr, 80, 80, "tcp"), ("caddy", addr, 443, 443, "tcp"),
    ("caddy", addr, 443, 443, "udp"), ("uptime-kuma", tail, 3001, 3001, "tcp"),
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
    rejected(check_ports, addr, [f"udp UNCONN 0 100 {host}:443 *:*"], set())
print("VPS bindings, identities and conflict checks passed")
