# My homelab

My photos, movies, and camera recordings live on **two 14 TB drives at home**.
My password vault and status page live on **an ARM server in Oracle Cloud**.
I can reboot the home server, watch it go offline in Uptime Kuma, and still
sync my passwords.

![A NixOS home server connected over Tailscale to an ARM64 Ubuntu VPS in Oracle Cloud](docs/homelab.svg)

## The machines

| Hardware and software | Home server | Oracle Cloud VPS |
| --- | --- | --- |
| **Compute** | AMD Ryzen 7 PRO 5750G · 8 cores, 16 threads | ARM64 · 4 OCPUs |
| **Memory** | 16 GiB DDR4 ECC | 24 GB |
| **System** | [NixOS](infra/flake.nix) on an ASRock B550M Pro4 | [Ubuntu 26.04](infra/vps/playbook.yml) |
| **Main workloads** | Immich, Jellyfin, Seerr, Frigate, Home Assistant | Caddy, Vaultwarden, Uptime Kuma |

The Ryzen's integrated Radeon GPU handles [Jellyfin transcoding](services/jellyfin/transcode.yml)
and [Frigate video decoding](services/frigate/hwaccel.yml). That saves a
dedicated graphics card. [Network UPS Tools](infra/modules/ups.nix) monitors
the CyberPower CP1500 AVR that powers the home server during an outage.

The VPS gives me a view from outside my own network. Kuma checks public
sites through public DNS and reaches private tools over Tailscale.

## One address, two routes

I use the same Jellyfin address everywhere, `jellyfin.haivita.top`.

- **On the couch**, [Unbound](infra/modules/split-dns.nix) returns a local
  address. The entire stream stays on my LAN.
- **Away from home**, [Caddy on the VPS](infra/vps/caddy/Caddyfile) handles
  HTTPS and forwards the request over Tailscale.

Public Caddy serves HTTP/2 and HTTP/1.1 over TCP with BBR. On my connection,
large downloads were faster with this setup than with HTTP/3. Only the
Caddy container changes its TCP congestion control.

```mermaid
flowchart TD
    Internet["Internet"] -->|HTTPS| Edge
    subgraph Cloud["Oracle Cloud"]
        Edge["Public Caddy"] --> Vault["Vaultwarden"]
        Edge --> Status["Kuma status page"]
    end
    Edge -->|Tailscale| Gateway
    Private["LAN or Tailscale clients"] -->|HTTPS| Proxy
    subgraph Home["Home network"]
        Gateway["Home gateway"] --> Apps["File Browser<br/>Immich · Jellyfin<br/>Seerr · Home Assistant"]
        Gateway -->|Frigate requests| Proxy["Home Caddy"]
        Proxy --> Apps
        Proxy --> Cameras["Frigate"]
        Proxy --> Tools["Private tools"]
    end
    Proxy -->|Tailscale| Dashboard["Kuma dashboard on VPS"]
```

The [home gateway](infra/vps/home-gateway.Caddyfile) accepts requests
from the VPS for six hostnames. [Home Caddy](services/caddy/Caddyfile)
handles private tools. That split lets `up.haivita.top` show visitors a
public status page and give me the full Kuma dashboard through private DNS.

<details>
<summary>Explore the public and private routes</summary>

<!-- BEGIN routes -->

| Route under `haivita.top` | Names |
| --- | --- |
| Public, served on the VPS | `up`, `vault` |
| Public, forwarded to home | `file`, `frigate`, `home`, `image`, `jellyfin`, `seerr` |
| Private DNS, also public | `file`, `frigate`, `home`, `image`, `jellyfin`, `seerr`, `up` |
| Private DNS only | `bazarr`, `disk`, `glances`, `mon`, `portainer`, `prowlarr`, `qbit`, `radarr`, `sonarr`, `speed` |

<!-- END routes -->

</details>

## How I use the disks

[mergerfs](infra/modules/storage/flake.nix) presents **28 TB of raw capacity**
at `/mnt/data`. Each drive keeps its own Btrfs filesystem, so I can give
personal files and replaceable media different backup policies.

| Drive | Role |
| --- | --- |
| Samsung 850 EVO · 250 GB SSD | NixOS, VM disks, and incoming camera recordings |
| WD Ultrastar · 14 TB | Personal files, archives, and older camera footage |
| WD Ultrastar · 14 TB | Media library |
| Toshiba · 500 GB + 2 TB | Separate system and data backup targets |

**The cameras write to SSD first.** At noon, a [systemd job](infra/modules/storage/flake.nix)
moves older footage to the hard drive. Frigate sees both locations as
one library, so moving a recording doesn't change its path.

**Only two folders in the pool get snapshot backups.** [btrbk](infra/modules/storage/btrbk.conf)
replicates `archived` and `mydata` from the first disk. [rclone](scripts/backup/gdrive-sync.sh)
copies selected files to Google Drive. If either folder appears on the
second disk, [a Telegram alert](infra/modules/alert.nix) warns me that
files there could miss their backups.

On the VPS, [Restic](infra/vps/backup/backup.sh) encrypts the vault and
Kuma backups. Each night the job restores the snapshot it just made and
checks both SQLite databases before pruning older copies.

## How I manage both machines

- **[NixOS](infra/flake.nix)** lets me build the whole home system from a
  flake and keep a previous generation ready for rollback.
- **[Ansible](infra/vps/playbook.yml)** lets me configure Ubuntu around
  existing Anbox and LXD services while preserving their network settings.
- **[Docker Compose](services/)** keeps each app's configuration together.
  At boot, [systemd checks the mounts](infra/modules/virtualization.nix)
  before Docker starts, so a missing drive can't silently redirect writes
  to the system SSD.
- **[SOPS and age](.sops.yaml)** let me version encrypted settings alongside
  the services that need them. Only my operator keys decrypt
  [Vaultwarden settings](infra/vps/README.md#update-vaultwarden-settings).
  I apply them separately from automated image updates.
- **[Renovate](docs/updates.md) and [GitHub Actions](.github/workflows/deploy.yml)**
  check image versions for each CPU architecture. The private app can merge
  multiple validated changes in a daily scan. Verified patch and minor
  upgrades can deploy. Matching initial pins need no restart. When I merge
  an image change myself, the plan flags it for manual review so a digest
  change alone cannot trigger an upgrade. I use the [manual workflow](.github/workflows/manual.yml)
  to verify or deploy one home service from `main`, including paired Immich
  upgrades. A [VPS workflow](.github/workflows/manual-vps.yml) uses the
  restricted release key to update one app at a time. The
  [NixOS workflow](.github/workflows/manual-nixos.yml) can prepare the next
  boot. A local systemd service fetches `main` independently and checks the
  build against hosted validation. I choose when to reboot.

<details>
<summary>See which home services deploy on a configuration change</summary>

<!-- BEGIN deployments -->

| Ordinary push to `main` | Names |
| --- | --- |
| Deploy selected services | `bazarr`, `filebrowser`, `flaresolverr`, `glances`, `prowlarr`, `qbittorrent`, `radarr`, `scrutiny`, `sonarr`, `speedtest-tracker` |
| Verify running services only | `caddy`, `frigate`, `immich`, `jellyfin`, `seerr` |
| Inventory only, no home job | `netdata`, `portainer` |
| Manual projects | `czkawka`, `ghostcms`, `ollama`, `windows11` |

<!-- END deployments -->

</details>

## Operations guides

[Home deployment](infra/DEPLOYMENT-CHECKLIST.md) ·
[Release policy and rollback](docs/updates.md) ·
[VPS operations](infra/vps/README.md) ·
[Backup and recovery](infra/vps/backup/README.md)
