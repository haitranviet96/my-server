# my-server

This repository manages an x86-64 NixOS home server and an ARM64 Ubuntu VPS. Use this guide to trace a request, identify which data has a backup, and check what a merge can restart. It describes the configuration in Git. Check the running hosts separately before a rollout.

| Where to start | What it controls |
| --- | --- |
| [Home flake](infra/flake.nix) and [modules](infra/modules/) | The `myserver` host, storage, networking, Docker, virtual machines, UPS, and alerts |
| [Home services](services/) and [inventory](services/inventory.json) | Compose projects and their eligibility for home automation |
| [VPS playbook](infra/vps/playbook.yml) and [stack](infra/vps/compose.yml) | Public Caddy, Vaultwarden, and Uptime Kuma on `a1arm` |
| [Workflows](.github/workflows/) and [deployment scripts](scripts/deploy/) | Pull request checks, deployments, and live verification |

See the [infrastructure review](docs/infrastructure-review.md) for access controls, backup monitoring, and deployment gaps to check before rollout.

## How requests reach the apps

Public DNS points clients at the VPS. [VPS Caddy](infra/vps/caddy/Caddyfile) terminates HTTPS. It serves Vaultwarden and the public Kuma status page locally, so those routes can keep working during a home outage. It sends selected requests over Tailscale to a dedicated [home gateway](infra/vps/home-gateway.Caddyfile).

```mermaid
flowchart TD
    Public["Internet client"] -->|HTTPS| Edge["VPS Caddy"]
    Edge -->|vault| Vault["Vaultwarden"]
    Edge -->|up| Status["Kuma public status page"]
    Edge -->|Tailscale TCP 9080| Gateway["vps-home-gateway"]
    Gateway --> Apps["Immich, Jellyfin, Seerr"]
    Gateway --> HA["Home Assistant"]
    Gateway -->|frigate| Home["Home Caddy"]
    Home -->|HTTPS 8971| Frigate["Frigate"]
    Private["LAN or Tailscale client"] -->|Private HTTPS| Home
    Private -. DNS .-> Resolver["Home Unbound"]
    Home --> Apps
    Home --> HA
    Home --> Tools["Private tools"]
    Home -->|Tailscale TCP 3001| Admin["Kuma dashboard"]
```

**Public access.** VPS Caddy blocks the Vaultwarden admin path and limits Kuma to status resources. The dedicated gateway checks the VPS source address and the requested hostname. It returns 404 for other requests. Keep the [optional Caddy overlay](services/caddy/tailnet.yml) disabled when the dedicated gateway owns port 9080.

**Private access.** Clients using [Unbound](infra/modules/split-dns.nix) get the LAN or Tailscale IPv4 address of [home Caddy](services/caddy/Caddyfile) for the names in its local views. The resolver gives no AAAA or HTTPS records for those names. For example, a local Jellyfin stream stays at home. Private `up` requests reach the Kuma dashboard through home Caddy. Vaultwarden keeps its public address.

**Monitoring.** Unbound gives the VPS the public DNS view. Kuma uses [explicit host mappings](infra/vps/compose.yml) to reach private tools through home Caddy on TCP 443. This lets Kuma test the public path for the other sites.

<!-- BEGIN routes -->

| Route under `haivita.top` | Names |
| --- | --- |
| Public, served on the VPS | `up`, `vault` |
| Public, forwarded to home | `frigate`, `home`, `image`, `jellyfin`, `seerr` |
| Private DNS, also public | `frigate`, `home`, `image`, `jellyfin`, `seerr`, `up` |
| Private DNS only | `bazarr`, `disk`, `file`, `glances`, `mon`, `portainer`, `prowlarr`, `qbit`, `radarr`, `sonarr`, `speed` |

<!-- END routes -->

### Home startup and gateway recovery

Docker [checks writable mounts](infra/modules/virtualization.nix) before restoring containers. The `docker-networks` unit creates missing `multimedia`, `tools`, and `webserver` networks. The home runner waits for that unit.

The [firewall rule](infra/modules/networking.nix) preserves the VPS source address for the gateway's TCP 9080 traffic. If Docker tries to bind before the Tailscale address exists, the [recovery unit](infra/modules/recover-gateway.sh) retries only the existing gateway with the expected binding and error. A missing container requires separate provisioning.

If Vaultwarden works but the forwarded apps return 404, check the gateway's listener and the source address it sees. If only local clients take the public route, check which resolver they use. [The split DNS check](scripts/check-split-dns.sh) queries the home listeners directly.

## Storage and recovery

[Disko](infra/disko.nix) defines the system disk. The [storage module](infra/modules/storage/flake.nix) pools two Btrfs data disks at `/mnt/data` with mergerfs. A separate pool at `/mnt/frigate_media` writes recordings to SSD first. The daily mover transfers older files to disk 1.

```mermaid
flowchart TD
    System["Home and var snapshots"] -->|btrbk| BS["BackupSystem"]
    VM["VM disk snapshots"] -->|Latest only| BS
    Data["Disk 1 archived and mydata snapshots"] -->|btrbk| BD["BackupData"]
    System --> Filter["Filtered rclone copy"]
    Data --> Filter
    Filter --> Drive["Home files on Google Drive"]
    VPS["VPS app files and SQLite exports"] --> Restic["Encrypted Restic repository on Drive"]
    Restic --> Verify["Restore and verify before pruning"]
```

The daily jobs use UTC+7. Check the [btrbk retention rules](infra/modules/storage/btrbk.conf) before changing backup capacity.

| Time | Job | Coverage |
| --- | --- | --- |
| 02:00 | `btrbk` | Replicates `/home`, `/var`, and `/var/lib/vms` to BackupSystem and disk 1's `archived` and `mydata` to BackupData. |
| 02:30 | [VPS backup](infra/vps/backup/backup.sh) | When enabled, backs up both apps and the vault environment, restores the snapshot, and checks SQLite before retention runs. |
| 04:00 | [Drive copy](scripts/backup/gdrive-sync.sh) | Copies selected files from four local snapshots at most 25 hours old. Local deletions don't delete remote files. |
| 06:30 | [Backup health check](infra/modules/alert.nix) | Checks timers, snapshot age, Drive completion, and disk health. Sends Telegram alerts and a Sunday summary. |
| 12:00 | `frigate-mover` | Moves files older than 15 minutes from SSD to the recording archive. |

**Recovery limits.** The btrbk policy omits disk 2 and the Frigate recording subvolume. The home Drive copy excludes VM images and several credential and data directories. Keep `archived` and `mydata` on disk 1. For the live vault and Kuma databases, use the [VPS restore guide](infra/vps/backup/README.md). Keep the old home copies stopped to avoid concurrent writers.

## What a merge can change

[Validate](.github/workflows/validate.yml) runs on GitHub-hosted Ubuntu. On matching pushes to `main`, [Deploy home services](.github/workflows/deploy.yml) validates again and selects jobs for one ephemeral home runner. Manual dispatch runs a readiness check.

```mermaid
flowchart TD
    PR["Pull request"] --> Checks["Hosted validation"]
    Checks -->|Merge affecting watched paths| Push["Push to main"]
    Push --> Validate["Hosted validation"]
    Validate --> Actor{"Private update app?"}
    Actor -->|No| Plan["Plan from changed paths"]
    Plan --> Deploy["Deploy selected home services"]
    Plan --> Probe["Verify selected live services"]
    Plan --> Host["Compare active, booted, and default NixOS systems"]
    Actor -->|Yes| Policy["Recheck one pinned image change"]
    Policy --> Release["Update matching active container"]
```

The [planner](scripts/deploy/plan.py) selects services by directory. A change to `services/docker.env` can select multiple consumers. These groups describe ordinary pushes, including pushes that select several jobs.

<!-- BEGIN deployments -->

| Ordinary push to `main` | Names |
| --- | --- |
| Deploy selected services | `bazarr`, `filebrowser`, `flaresolverr`, `glances`, `prowlarr`, `qbittorrent`, `radarr`, `scrutiny`, `sonarr`, `speedtest-tracker` |
| Verify running services only | `caddy`, `frigate`, `immich`, `jellyfin`, `seerr` |
| Inventory only, no home job | `netdata`, `portainer` |
| Manual projects | `czkawka`, `ghostcms`, `ollama`, `windows11` |

<!-- END deployments -->

The home workflow checks selected NixOS inputs against the evaluated system path. You control activation and reboot. [VPS provisioning and migration](infra/vps/README.md) use separate operator-run procedures. Review the [home deployment checklist](infra/DEPLOYMENT-CHECKLIST.md) before a maintenance window.

[Renovate](docs/updates.md) follows a separate release policy. An eligible app merge can update a running service even in a verification-only or manual group. The release job skips inactive containers. An image rollback cannot reverse a database migration.

## Validate a change

Run these commands at the repository root. Use Git, Bash, Python 3, jq, Docker Compose v2, and Nix with flakes enabled. Install rclone for the offline exclusion test. The VPS checks also need Caddy 2 and Ansible Core.

1. Run the local validation suite. It checks the README, shell scripts, workflows, Renovate, encrypted file structure, Compose, unit tests, and Nix evaluation.

   ```bash
   bash scripts/validate.sh
   ```

2. For VPS changes, check the Compose bindings, Caddy configuration, and playbook syntax locally.

   ```bash
   bash infra/vps/check.sh
   ```

3. Before merging, preview the ordinary deployment plan for committed changes. Confirm that `origin/main` is the intended base and check every selected job.

   ```bash
   python3 scripts/deploy/plan.py --automatic --before "$(git rev-parse origin/main)"
   ```

The checks should exit successfully without starting containers or switching the host. Keep credentials encrypted with SOPS and the [recipient policy](.sops.yaml). Validation checks the encrypted structure without requiring private keys.

## Keep this README current

Before finishing any change, review this README and the local `AGENTS.md` guide if present. Update the guide when commands, workflows, or contributor instructions change.

Include a README update with each code or configuration change. Edit the affected explanation, diagram, or verification instructions. Refresh the route and deployment tables with the following command. The generator preserves text outside the marked sections.

```bash
python3 -B -m scripts.readme --write
```

Run `python3 -B -m scripts.readme` to check the tables without writing. The hosted check also compares the whole pull request or matching push with its base. It rejects missing or whitespace-only README changes. Markdown-only edits and single-file image changes accepted by the private app's manifest policy are exempt from the edit requirement. Reviewers still need to check the prose and diagrams for accuracy.
