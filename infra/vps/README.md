# VPS operations

Use this guide to check or repair the Ubuntu ARM64 host (`a1arm`).
Its [Compose stack](compose.yml) runs Caddy, Vaultwarden, and Uptime Kuma
in `/srv/my-server`. Provisioning and repairs are manual.

[Check both apps](#check-both-apps) · [Check routes](#check-routes) ·
[Restore data](backup/README.md#restore-to-a-separate-directory) ·
[Rotate the release key](#restricted-release-access)

## Check both apps

Choose the check that matches your task.

| Task | Action | Expected result |
| --- | --- | --- |
| Validate local edits | Run `bash infra/vps/check.sh` from the repository root | Compose, Caddy, scripts, and Ansible pass locally |
| Check live releases | On `main`, choose **Actions → Deploy home services → Run workflow** and select `check_vps` | `vps_preflight` passes for both apps |
| Check backup freshness | [Inspect the backup journal](backup/README.md#check-the-last-backup) | Verified restore within 26 hours |

Local validation needs Ansible Core, Docker Compose v2, Python 3, and Caddy 2.
The live check needs the home runner and [restricted access](#restricted-release-access).
It checks SSH, image pins, settings, health, and backups without pulling
images or restarting containers.

**`verify-live.sh` starts a real backup**, including retention pruning.
Use `check_vps` for read-only verification.

## Where settings live

| Service | Configuration and recovery |
| --- | --- |
| Vaultwarden | [Encrypted environment](vaultwarden/config.env) and [Compose](compose.yml) supply the settings. Apply changes with the [operator playbook](#update-vaultwarden-settings). Restic backs up the deployed environment and vault data. |
| Uptime Kuma | Edit monitors, notifications and status pages in the private dashboard. Restore the complete `uptime-kuma` directory, including `kuma.db` and `db-config.json`. |
| VPS Caddy | [Routes](caddy/Caddyfile) and [bindings](compose.yml) live in Git. The [IPv6 helper](enable-ipv6.sh) renders the override. Restic excludes Caddy's Docker volumes. Allow for certificate issuance on a fresh host. |
| Backups | The [job and timer](backup/) live in Git. Keep [recovery credentials](backup/README.md#recovery-credentials) on a second machine. |

## Update Vaultwarden settings

Only the home and MacBook operator keys can decrypt the [SOPS file](vaultwarden/config.env).
Use the admin panel for diagnostics and user management. **Saving settings there
creates `/data/config.json` and overrides the environment.** If that happens,
review the overrides privately, transfer intentional changes to SOPS and
preserve the old file outside the data directory before applying.

1. From the repository root, edit with `sops infra/vps/vaultwarden/config.env`.
   Keep literal values single-quoted, especially the admin token hash.
   Compose fixes `DOMAIN` and `SIGNUPS_ALLOWED`. Omitted settings use the
   application defaults. Review the encrypted diff and commit it.
2. Use operator SSH access and the [installed release helper](#restricted-release-access).
   Preview and then apply the reviewed settings. A push alone leaves the VPS unchanged.

   ```bash
   ansible-playbook -i infra/vps/inventory.yml infra/vps/vaultwarden.yml --check
   ansible-playbook -i infra/vps/inventory.yml infra/vps/vaultwarden.yml
   ```

3. A changed environment briefly interrupts vault sync. The playbook requires
   a recent verified backup, checks the current image, and recreates only
   Vaultwarden. On failure it attempts to restore the previous file and container
   configuration. Check vault login and sync. A second preview should report
   `changed=0`. To undo a successful change, revert the encrypted settings
   in Git and apply again.

Never print the rendered Compose environment or place plaintext in Git.

## Public Caddy

The VPS loads `tcp_bbr` at boot. Only Caddy selects BBR in its network
namespace. Serve HTTP/1.1 and HTTP/2 over TCP on both address families.
HTTP/3 uses UDP and bypasses TCP congestion control.

1. Run `bash infra/vps/check.sh`. On an existing host, prepare the module
   with `ansible-playbook -i infra/vps/inventory.yml infra/vps/playbook.yml --tags caddy_bbr`.
   Fresh provisioning includes this step.
2. Save the current stack, Caddyfile, IPv6 override if present and
   [release helper](#restricted-release-access) together before replacing
   them. Keep the assigned address in the rendered override. Update the
   helper checksum for any base Compose edit and install it separately.
3. In `/srv/my-server`, run `docker compose config --quiet` and validate
   the Caddyfile with `docker compose exec -T caddy caddy validate --config /etc/caddy/Caddyfile`.
   Run `docker compose up -d --no-deps --pull never caddy` for binding or
   sysctl changes. This briefly interrupts public connections.
4. Confirm `docker compose exec -T caddy cat /proc/sys/net/ipv4/tcp_congestion_control`
   prints `bbr`. Check `docker compose port --protocol udp caddy 443` has
   no mapping. Verify HTTPS with HTTP/2 and HTTP/1.1 over each published
   address, [check routes](#check-routes) and [check both apps](#check-both-apps).
   If verification fails, restore the saved files together and recreate
   only Caddy with `--force-recreate` added to the command above.

## Check routes

If the vault and status page work but home apps fail, check the link from
[VPS Caddy](caddy/Caddyfile) to the [home gateway](home-gateway.Caddyfile).
Only the VPS should reach the gateway on Tailscale TCP `9080`.

From the VPS, use the original `Host` header for each [gateway check](repair.yml).
Append `.haivita.top` to each name.

| Host | Path | Expected HTTP response |
| --- | --- | --- |
| `image` | `/api/server/ping` | `200` |
| `jellyfin` | `/health` | `200` |
| `seerr` | `/api/v1/settings/public` | `200` |
| `file` | `/api/resources?source=Files&path=/` | `401` without credentials |
| `frigate` | `/api/config` | `401` without credentials |
| `home` | `/api/` | `401` without credentials |
| `vault` or an unknown name | `/alive` or `/` respectively | `404` |

- **Public access** — Check vault login and sync, Kuma status, uploads,
  playback, requests, and notifications. Public `vault.haivita.top/admin`
  and `up.haivita.top/dashboard` must return `404`.
- **Private monitors** — Kuma uses public DNS for public sites. Its 11
  private names reach home Caddy over Tailscale TCP `443`. Check the latest
  heartbeat and its age in the private dashboard at `up.haivita.top`.
- **Cameras and automation** — Check [Frigate playback](../DEPLOYMENT-CHECKLIST.md#if-you-change-frigate)
  and Home Assistant login and WebSockets. Keep home Caddy's DNS challenge
  for certificate renewal. Only the final hop to Frigate on `8971` skips
  verification of its self-signed certificate.

## Recreate a missing home gateway

On the home host, confirm Tailscale is up, home Caddy is running and the
`multimedia`, `tools` and `webserver` Docker networks exist. From the repo root
run `bash infra/vps/create-gateway.sh`. It reuses the home Caddy image,
copies the [gateway configuration](home-gateway.Caddyfile) and binds TCP
`9080` only on the home Tailscale address. Docker rejects an existing name.

[Check the routes](#check-routes) from the VPS. If a new gateway fails those
checks, stop the new container and inspect its logs before retrying.
For an existing gateway, use the repair procedure below.

## Repair the gateway and backup job

**Expect a brief interruption to remote home traffic.** This repair runs
a real backup and restarts the dedicated home gateway. It leaves DNS and
application data in place.

1. Confirm the stack and `vps-home-gateway` are running. If the gateway
   is missing, [recreate it](#recreate-a-missing-home-gateway) first.
2. From the NixOS checkout as the owner, run the repair. It needs SSH to
   `a1arm`, noninteractive privilege escalation there, and the cached
   Ansible Core version in [repair-live.sh](repair-live.sh).

   ```bash
   bash infra/vps/repair-live.sh
   ```

3. Look for `PASS backup restore and eight-host proxy configuration`.
   The script requires a fresh restore receipt, tests routes from the VPS,
   and reloads VPS Caddy.
4. [Verify the routes](#check-routes). On failure, inspect the private
   receipts in `~/.local/state/vps-repair.*` before retrying.

## Restricted release access

The home runner uses a dedicated Ed25519 key for `ubuntu@100.65.7.33`.
The [forced command](update.py) reads one pair of old and new image pins
at a time. **Never give Actions the operator key.**

<details>
<summary>Set up or rotate the dedicated key</summary>

1. Set the Actions variable `VPS_UPDATES_ENABLED=false`. Verify
   [known_hosts](known_hosts) over an existing trusted connection.
2. Compare `COMPOSE_SHA` in [update.py](update.py) with the reviewed
   [stack file](compose.yml). Install the helper separately on the VPS as
   root-owned `/usr/local/sbin/my-server-update` with mode `0755`.
   Review the checksum after each stack edit and reinstall any changed helper.
3. Generate the dedicated key in a private temporary directory. In the
   `ubuntu` user's `~/.ssh/authorized_keys`, put these options, one space,
   and the public key on a single line.

   ```text
   restrict,from="100.109.243.34",command="sudo -n /usr/bin/python3 -I /usr/local/sbin/my-server-update"
   ```

4. From the home checkout, set the shell variable `key` to the dedicated
   private key path. Check both apps.

   ```bash
   VPS_UPDATE_KEY="$(cat "$key")" python3 -B -m scripts.updates.vps --check
   ```

5. Confirm both apps pass and the key can't run an unrelated command.
   Store the private key as the Actions secret `VPS_UPDATE_KEY`.
6. Run [the live check](#check-both-apps) on `main`. After it passes, remove
   the temporary copy, revoke the previous key, and set `VPS_UPDATES_ENABLED=true`.

</details>

To revoke access, disable VPS updates, remove the dedicated public key
from the VPS, and delete the Actions secret. For a failed release, see
[recovery](../../docs/updates.md#recovery).

## Host maintenance

Run these tasks only during an approved maintenance window. Keep provider
console access available and verify Anbox and LXD connectivity afterward.

<details>
<summary>Prepare the host or repair Anbox startup</summary>

1. Verify SSH and Tailscale access. Record Anbox dashboard and instance
   connectivity. Resolve pending reboots before provisioning.
2. Review the cloud firewall and Docker forwarding rules. Reserve public
   TCP `80` and `443` for Caddy on `enp0s6`. Keep Kuma TCP
   `3001` private. Preserve the Anbox management listeners and LXD bridge.
3. Confirm IDs `19001` and `19002` and subnet `172.30.251.0/24` are free
   for the stack. [Host checks](host_check.py) reject conflicting bindings.
4. From the repository root, run the [playbook](playbook.yml). By default
   it prepares the host without activating the stack.

   ```bash
   ansible-playbook -i infra/vps/inventory.yml infra/vps/playbook.yml
   ```

For **first activation on a replacement host**, restore the
[application directories and vault environment](backup/README.md#replace-live-data)
and verify the [release pins](images/compose.yml) support both databases.
Confirm the old host is offline and the home gateway accepts the replacement
VPS address. Append `-e vps_activate=true -e home_tailnet_ip=100.109.243.34`
to the playbook command. Activation refuses an existing stack `.env`.
If startup fails after writing it, inspect the stack before retrying.
[Set up backups](backup/README.md#set-up-backups) and verify both apps.

For **Anbox startup only**, append `--tags anbox_boot` to the command.
The appliance daemon and NATS must already be healthy. The drop-ins wait
up to 60 seconds for Tailscale IPv4 on future starts without restarting
either service. Check `amc list` and `lxc list --all-projects` after reboot.

To undo the wait, remove only `50-my-server-tailscale.conf` from those two
unit drop-in directories and reload systemd.

</details>

<details>
<summary>Enable public IPv6 on an IPv4-only stack</summary>

1. Confirm the global IPv6 address on `enp0s6`, default route, and Oracle
   Cloud ingress rules. The [helper](enable-ipv6.sh) refuses to overwrite
   an existing override.
2. From the home checkout, replace `ADDRESS` with the assigned IPv6 address
   without a prefix length. The helper recreates only Caddy with its cached
   image and retains IPv4.

   ```bash
   bash infra/vps/enable-ipv6.sh ADDRESS
   ```

3. Expect all seven external HTTPS checks to pass before publishing apex
   and wildcard AAAA records. Check outbound IPv6 separately.
4. Use plain `docker compose` in `/srv/my-server` so `compose.override.yml`
   loads automatically.

If local health fails, the helper restores IPv4. If only external checks
fail, the bindings stay in place. Check cloud ingress, the Ubuntu firewall,
and Docker proxy support. Withdraw AAAA records and wait for DNS caches to
expire before removing the override.

</details>
