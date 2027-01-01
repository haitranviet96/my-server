# my-server

An **x86-64 NixOS server at home** runs photo storage, media streaming, and camera recording. An **ARM64 Ubuntu VPS** handles public HTTPS and monitors the home network over Tailscale. Vaultwarden and Uptime Kuma run on the VPS so the vault and status page can stay online during a home outage.

## Architecture

```mermaid
flowchart TD
    Internet["Internet"] -->|HTTPS| Edge
    subgraph VPS["Ubuntu VPS"]
        Edge["Public Caddy"] --> Local["Vaultwarden and Kuma status page"]
    end
    subgraph Home["Home network"]
        Gateway["Home gateway"] --> Apps["Immich, Jellyfin, Seerr<br/>and Home Assistant"]
        Gateway -->|Frigate| Caddy["Home Caddy"]
        Caddy --> Apps
        Caddy --> Camera["Frigate"]
        Caddy --> Tools["Private tools"]
    end
    Edge -->|Tailscale| Gateway
    Private["LAN or Tailscale clients"] -->|HTTPS| Caddy
```

**One hostname, two paths.** Split DNS lets you use `jellyfin.haivita.top` wherever you are.

- **On the internet**, [VPS Caddy](infra/vps/caddy/Caddyfile) forwards requests over Tailscale. The [home gateway](infra/vps/home-gateway.Caddyfile) checks the VPS address and requested hostname before routing traffic to Jellyfin.
- **On the LAN**, [Unbound](infra/modules/split-dns.nix) resolves the same name to [home Caddy](services/caddy/Caddyfile). The stream stays on the local network.

[Uptime Kuma](infra/vps/compose.yml) checks public sites through public DNS and private tools over Tailscale. At `up.haivita.top`, public visitors see the status page and private clients reach the dashboard through home Caddy.

<details>
<summary>View public and private routes</summary>

<!-- BEGIN routes -->

| Route under `haivita.top` | Names |
| --- | --- |
| Public, served on the VPS | `up`, `vault` |
| Public, forwarded to home | `frigate`, `home`, `image`, `jellyfin`, `seerr` |
| Private DNS, also public | `frigate`, `home`, `image`, `jellyfin`, `seerr`, `up` |
| Private DNS only | `bazarr`, `disk`, `file`, `glances`, `mon`, `portainer`, `prowlarr`, `qbit`, `radarr`, `sonarr`, `speed` |

<!-- END routes -->

</details>

## Hosts and storage

| Host | Configuration | Backups |
| --- | --- | --- |
| **Home** | [NixOS](infra/flake.nix) configures networking, disks, virtual machines, and Docker. [Compose](services/) defines each service. | [btrbk](infra/modules/storage/btrbk.conf) replicates selected Btrfs snapshots to local backup disks. [rclone](scripts/backup/gdrive-sync.sh) copies selected files to Google Drive. |
| **VPS** | [Ansible](infra/vps/playbook.yml) provisions Ubuntu. A [Compose stack](infra/vps/compose.yml) runs Caddy, Vaultwarden, and Kuma. | When enabled, [Restic](infra/vps/backup/README.md) stores encrypted backups on Google Drive. The job verifies a restore before pruning snapshots. |

[mergerfs](infra/modules/storage/flake.nix) presents two home disks as `/mnt/data`. Only disk 1’s `archived` and `mydata` subvolumes in that pool have snapshot backups. Frigate writes recordings to an SSD first, then a daily job moves older footage to disk 1 outside the backup policy.

## How changes reach the hosts

[GitHub Actions](.github/workflows/validate.yml) validates pull requests on hosted runners. On a matching push to `main`, the [planner](scripts/deploy/plan.py) maps changed paths to jobs. A [runner at home](.github/workflows/deploy.yml) updates selected Compose services, checks others in place, and compares NixOS system paths when host inputs change.

[Renovate](docs/updates.md) scans daily. The private GitHub App waits up to five minutes for pending checks and can merge one verified, stable patch or minor image upgrade per scan. The home runner updates only the affected running service, including eligible manual or verification-only projects. For Vaultwarden and Uptime Kuma it sends the [ARM64 release pins](infra/vps/images/compose.yml) over Tailscale to a [restricted VPS command](infra/vps/update.py). The command requires a recent verified restore. A home outage delays updates while the VPS keeps serving traffic.

On Mondays Renovate can also open a PR to refresh [NixOS flake inputs](infra/flake.lock). Hosted CI builds the system for lock changes. **Flake merges, NixOS activation, reboots and VPS provisioning remain manual.**

<details>
<summary>View deployment behavior by service</summary>

<!-- BEGIN deployments -->

| Ordinary push to `main` | Names |
| --- | --- |
| Deploy selected services | `bazarr`, `filebrowser`, `flaresolverr`, `glances`, `prowlarr`, `qbittorrent`, `radarr`, `scrutiny`, `sonarr`, `speedtest-tracker` |
| Verify running services only | `caddy`, `frigate`, `immich`, `jellyfin`, `seerr` |
| Inventory only, no home job | `netdata`, `portainer` |
| Manual projects | `czkawka`, `ghostcms`, `ollama`, `windows11` |

<!-- END deployments -->

</details>

## Check a change

Keep credentials encrypted with [SOPS](.sops.yaml). If routes or services change, refresh the tables with `python3 -B -m scripts.readme --write`. Run the checks from the repository root without deploying anything.

```bash
bash scripts/validate.sh
bash infra/vps/check.sh  # For VPS changes
```

To check both live VPS apps without restarting them, run **Deploy home services** on `main` with **check_vps** selected. See [release checks and recovery](docs/updates.md) for prerequisites.

Use the [home deployment checklist](infra/DEPLOYMENT-CHECKLIST.md) to preview the plan before merging. See the [VPS guide](infra/vps/README.md) for provisioning and recovery.
