# Ubuntu VPS

The `a1arm` SSH alias points to Ubuntu 26 on Arm with 4 OCPUs, 24 GB RAM
and a 10 TB monthly traffic allowance. After migration the VPS serves Vaultwarden and the
public `haivita` status page. Immich, Jellyfin and Seerr still run at home.

From the repository root, run `bash infra/vps/check.sh` with Ansible Core,
Docker Compose v2, Python 3 and Caddy 2 installed. This only validates files.

## Anbox boot order

The appliance daemon and NATS bind Tailscale TCP 443 and 4004. Both must be
healthy before provisioning. The playbook adds a 60-second IPv4 address wait
for those two services on future starts. It reloads systemd without restarting
the running services. To apply only this fix, use the playbook with
`--tags anbox_boot`. To revert it, remove only `50-my-server-tailscale.conf`
from those two unit drop-in directories and reload systemd. Check
`amc list` and `lxc list --all-projects` after the next reboot.

## Prepare

1. Verify SSH, Tailscale and provider console access. Record the current Anbox
   dashboard and instance connectivity before changing the host. Coordinate
   any pending reboot and check Anbox and LXD again afterward. Keep their
   management interfaces and bridge in place.
2. Review the existing forwarding rules and cloud firewall before installing
   Docker. Allow inbound TCP 80 and 443 and UDP 443 only for the intended
   public gateway. Do not rely on UFW alone for Docker published ports.
   Restrict Kuma TCP 3001 to management devices on the tailnet. Restrict the
   VPS to the gateway on TCP 9080 and private HTTPS checks on TCP 443.
3. Run `ansible-playbook -i infra/vps/inventory.yml infra/vps/playbook.yml`
   only during the approved provisioning window. The playbook prepares the
   host and leaves the stack stopped. It checks enp0s6, selects its local
   IPv4 address behind Oracle NAT, and rejects wildcard listeners and
   collisions with the dedicated Docker subnet. Caddy publishes only on
   that address. Keep the existing tailnet listener on 443 intact.
   The playbook uses [Docker forwarding protection](https://docs.docker.com/engine/network/packet-filtering-firewalls/)
   before package installation and refuses a conflicting daemon file.
   Recheck Anbox connectivity before proceeding. UID/GID 19001 and 19002
   must be free on the host.
   Configure the home gateway through a separately reviewed deployment
   using `services/caddy/tailnet.yml`. The current home workflow dispatch
   only checks runner readiness. Test port 9080 from the VPS using each
   permitted Host header. Verify unknown hosts and Vaultwarden return 404.
   Record previous DNS values, lower TTLs and retain verified backups.
4. At cutover remove the home Caddyfile's `dynamic_dns` block and redeploy
   Caddy. Remove the old public wildcard records and home router forwards.
   Configure private DNS for retained home management routes. Keep the
   Cloudflare DNS challenge for private HTTPS. Remove Vaultwarden and Kuma
   from the home automation inventory and disable the home vault export
   before retiring their home data directories.

## Combined cutover after Kuma migration

Run from the NixOS checkout after the isolated ARM vault restore, with
access to the provider console and DNS. Confirm the VPS public address,
Oracle TCP 80 and 443 ingress and the tailnet policy before stopping home.
Keep TCP 3001 private. Pause competing deployments. Do not combine the
standalone home gateway below with the optional tailnet.yml binding on
the same port.

```bash
bash infra/vps/cutover.sh --live
```

The default `--check` mode reads configuration and validates syntax only.
Live mode records the current DNS answers in a private state directory.
Save the Cloudflare record and proxy settings separately for rollback.
The script keeps the current home proxy and starts a separate restricted
gateway on the home Tailscale IP, port 9080. It checks all three media
routes and denies other hosts before stopping home Vaultwarden. It copies
the stopped data, including the signing key, saved settings and any WAL,
omitting the stale standalone export, transient export workspace and
shared-memory index. It checks hashes, SOPS settings and SQLite, runs the
existing Ansible activation with backups enabled and requires a fresh
verified restore. No DNS or provider settings are changed.

If the transfer fails before activation, the helper tries to restart home.
Inspect the partial VPS files before retrying. Once activation begins it
leaves home stopped on errors. Check VPS state and reconcile writes before
rollback. Keep the old data until the new service has passed login and sync.

Point only `vault`, `up`, `image`, `jellyfin` and `seerr` under
   `haivita.top` at the VPS. Use DNS-only records for direct TLS issuance
   and remove stale AAAA records. Allow for a short outage while DNS and
   certificates converge. Verify vault login and sync, Kuma history,
   large uploads, playback, requests and Telegram delivery. Public
   `vault…/admin` and `up…/dashboard` must return 404. Use
   `http://<VPS-Tailscale-IP>:3001` for private Kuma administration.
   Check the provider's traffic counter after the first days of streaming.

## Roll back

Stop the VPS stack with `docker compose stop` in `/srv/my-server`.
If the VPS accepted writes, copy the final application data back to the
stopped home services and restore home ownership first. Restore the previous
DNS records and home proxy, then restart the home services. Never run the
two vault copies as concurrent writers. Retain VPS data until verified.

## Temporary Kuma handoff before the public DNS cutover

Keep this phase separate from full activation. Confirm the independent Drive
restore, the isolated ARM rehearsal, the off-server recovery copy and the
tailnet access policy for TCP 3001. Avoid concurrent home deployments.
On the home server run `bash infra/vps/kuma/handoff.sh` as the owner.
It uses noninteractive sudo over SSH to a1arm. The VPS needs empty Kuma
storage and the cached 2.2.1 ARM image. Home administration moves to
`http://<VPS-Tailscale-IP>:3001`. The public hostname stays on home Caddy.

A temporary Node process on the VPS verifies outbound HTTPS to the existing
status page and the inbound status relay before stopping the home writer.
The helper then copies the stopped data, checks hashes, SQLite and counts,
starts the VPS service, and attaches a status-only proxy on the home Docker
network. The stopped home container must stay stopped. The home monitoring
deployment helper rejects a stopped container. Remove Kuma from the home
deployment inventory before retiring that container. Avoid manual Compose
starts or any other redeployment of the old service.

If activation fails, the helper attempts to stop the VPS writer and confirms
it is no longer running before restarting home. On an ambiguous SSH failure
inspect both hosts before any restart. For a later rollback, stop the VPS
service from /srv/my-server/kuma-stage, preserve both copies and reconcile
new history and configuration first. Remove only the temporary home relay
`kuma-status-relay` and start the original home container after confirming
the VPS is stopped. A partial VPS copy must be inspected and moved aside
before retrying. The staged and final Compose projects deliberately share
the same project, bridge, service name and data directory. After final
activation use the full stack file and retire the temporary relay once
public DNS points to the VPS.

## Post-activation backup repair and seven-host routing

For an already activated stack with the dedicated home gateway, run
`bash infra/vps/repair-live.sh` from the NixOS checkout as the owner.
The repair installs the backup unit and script, runs the real encrypted
backup and requires the new verified restore receipt. It then validates
and restarts only the home gateway, checks routes from a1arm and reloads
VPS Caddy. It never runs the data handoff or changes DNS. The home gateway
briefly interrupts remote media traffic. Receipts are stored privately
under ~/.local/state/vps-repair.*.

Frigate uses the existing home Caddy HTTPS site with its trusted hostname
and authenticated 8971 upstream. Retain that internal site and DNS-01 TLS
renewal when removing dynamic DNS. Its existing final local hop skips
verification of Frigate's self-signed certificate. Keep port 5000 private.
Home Assistant uses its existing LAN endpoint. Verify live camera playback,
both logins and Home Assistant WebSockets after public TLS is issued.

## Public IPv6

After assigning a global unicast address to enp0s6 and checking the IPv6
route and OCI ingress rules, run `bash infra/vps/enable-ipv6.sh ADDRESS`
from the NixOS repository root. Supply the assigned host address without a
CIDR suffix. This installs compose.override.yml in /srv/my-server, recreates
only Caddy with its cached image, and retains the IPv4 mappings. Use plain
`docker compose` there so the override loads automatically. The existing
Tailscale listener and the app data directories are unchanged.

On a VPS-local health failure the helper restores IPv4. If an external test
fails after local checks passed, the bindings stay for diagnosis and DNS
remains unchanged. Check OCI IPv6 rules, Ubuntu firewall and Docker proxy
support. Check outbound IPv6 separately. Publish apex and wildcard AAAA only
after external HTTPS passes. Before removing the override, withdraw AAAA
and allow caches to expire. Do not reuse the old residential IPv6 address.

## Private Kuma checks after public DNS cutover

From the home checkout run `bash infra/vps/kuma/routes.sh` as the owner.
The helper checks the live HTTPS monitor inventory, compares rendered Compose
settings and replaces only Kuma using its existing image. The eleven private
names use home Caddy over Tailscale TCP 443. Allow this route as well as the
gateway on TCP 9080. Public names still use the VPS. No monitor credentials,
HTTP success criteria, DNS records or database rows are edited by the helper.

A startup or resolver failure restores the saved Compose file and starts Kuma
again. For later rollback, check for subsequent edits, restore the printed
backup as /srv/my-server/compose.yml and run
`docker compose up -d --no-deps --pull never --wait uptime-kuma` there.
The age and status report is a separate check. Investigate stale or failed
monitors before claiming recovery. In the private dashboard pause the retired
WUD and dashboard checks and remove them from the public page, retaining history.

## Restricted release access

The home runner connects to `ubuntu@100.65.7.33` with a dedicated Ed25519 key. Verify [known_hosts](known_hosts) against the VPS host key over an existing trusted connection before enabling access. The [update command](update.py) accepts only the two [release pins](images/compose.yml) on stdin. The full Compose stack and application credentials stay on the VPS. See [release policy and recovery](../../docs/updates.md).

For initial setup or rotation, pause releases with the GitHub Actions variable `VPS_UPDATES_ENABLED=false`. Install the reviewed helper as root-owned `/usr/local/sbin/my-server-update` with mode 0755. Review the expected SHA-256 in the helper after any change to `compose.yml`. Reinstall the helper separately when it changes.

Generate a dedicated key in a private temporary directory. Prefix its public key on a single line in Ubuntu's `~/.ssh/authorized_keys` with the following options, followed by a space.

```text
restrict,from="100.109.243.34",command="sudo -n /usr/bin/python3 -I /usr/local/sbin/my-server-update"
```

From home, run `VPS_UPDATE_KEY="$(cat "$key")" python3 -B -m scripts.updates.vps --check` with `key` pointing to the dedicated private key. Confirm both apps pass and an unrelated command is refused. Store that key as the GitHub Actions secret `VPS_UPDATE_KEY`, remove the temporary copy and revoke any previous dedicated public key. Run the read-only `check_vps` workflow dispatch on main, then set `VPS_UPDATES_ENABLED=true`. To revoke access, disable the variable, remove the dedicated authorized key and delete the secret. Never use the operator key in Actions.
