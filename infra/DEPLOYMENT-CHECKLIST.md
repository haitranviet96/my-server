# Home deployment checklist

Before merging a home change, check which services the runner can restart.
For a private app merge, use the [release rules](../docs/updates.md) instead.
For an initial pin matching the recorded baseline, confirm the Renovate
run summary reports no deployment and both release jobs were skipped.

For app merges of paired Immich upgrades or NixOS lock revisions, confirm
the plan reports `immich` or `lock` and skips both release jobs. Track the
running versions separately until manual rollout or activation.

Changes to the [Vaultwarden environment](vps/README.md#update-vaultwarden-settings)
require a separate operator playbook run. Verify sync after applying them.

For [public Caddy changes](vps/README.md#public-caddy), check both address
families, the container's TCP settings and the release helper checksum.
Recreating the proxy briefly interrupts all public routes.

## Run one home service from main

Open **Actions → Manual home deployment → Run workflow** on `main`.
Select a service and start with **verify**. The run shares the home deployment
queue. If main advances during validation, start a fresh run.

- **Verify** checks the running image and readiness without pulling or restarting.
  Mutable tags use the local image. Speedtest Tracker skips secret comparison.
  File Browser checks the mounted configuration. Caddy and Seerr share gateway checks.
- **Deploy** applies the selected service and verifies it. Caddy, Frigate,
  Netdata and Portainer only support verification. Monitoring services and
  unpinned media services keep their existing images. Update the persistent
  File Browser checkout first.
- Confirm backups and allow downtime before deploying. Wait for idle media
  jobs and end active streams. Immich deploys server and machine learning
  together using encrypted settings from Git. PostgreSQL must already match.
  If Valkey differs, drain the queues and select **include_valkey** to apply
  its pin in the same run. A restart can discard pending work.
  Host-only environment overrides are excluded.
- If deployment fails, inspect the running containers before retrying.
  A partial rollout is possible. Follow [recovery](../docs/updates.md#recovery)
  and check migration compatibility before restoring any previous image.

## Prepare a NixOS generation from main

The first deployment needs the [local socket and runner group](modules/github-runners.nix).
Once the reviewed change is on `main`, activate it locally during a maintenance
window from a clean, current checkout with `sudo nixos-rebuild switch --flake ./infra#myserver`.
This can restart services including the runner. Confirm
`systemctl is-active my-server-boot.socket` before using **deploy**.

1. Open **Actions → Manual NixOS deployment** on `main`. **Verify** compares
   the default, active and booted paths with the hosted evaluation and checks
   kernel modules. A pending generation can cause a mismatch.
2. Confirm a known-good generation and console access. Choose **deploy** to
   set the next boot. The [helper](modules/stage-nixos.sh) fetches public
   `main` independently, checks the revision and build path, then runs
   `nixos-rebuild boot`. The running generation stays active.
3. Check the default profile in the run log. Reboot manually when ready and
   run **verify** again. If the run fails or is cancelled, inspect
   `journalctl -u 'my-server-boot@*.service'` and the default profile before
   rebooting. If necessary select the previous generation in the boot menu
   and restore the known-good configuration locally.

## Run one VPS app from main

Open **Actions → Manual VPS deployment** on `main`. Both host workflows
share the home deployment queue. Start a fresh run if `main` moves.

- Select **vaultwarden** or **uptime-kuma**. **Verify** checks the selected
  app against its current Git pin, including readiness and backup status.
  An unapplied pin will fail the image check. Use
  [check_vps](vps/README.md#check-both-apps) to verify both apps.
- Before **deploy**, confirm the [restricted key and helper](vps/README.md#check-both-apps)
  are installed, `VPS_UPDATES_ENABLED=true` and a brief interruption is safe.
  The workflow checks the latest pin change for the selected app against
  both ARM64 manifests. The remote helper requires the previous pin to be
  running and checks the backup before replacing that app. If already
  current, use **verify**. Other version drift requires operator review.
- Run **verify** again after deployment. For a failed rollout, inspect
  the live state and follow [recovery](../docs/updates.md#recovery).
  VPS configuration, Caddy and secrets remain operator tasks.

## Preview an ordinary push

Run from the repository root. The planner compares **committed changes**
from `origin/main` to `HEAD`. Confirm that `origin/main` is the intended base.

Update the [README](../README.md) and this checklist when the design or
operating procedures change. Validation checks the generated route and
deployment tables. If they are stale, run `python3 -B -m scripts.readme --write`
and review the diff before committing.

```bash
bash scripts/validate.sh
python3 -B -m scripts.deploy.plan --automatic --before "$(git rev-parse origin/main)"
```

Read the output alongside the [workflow path filters](../.github/workflows/deploy.yml).
One push can select several jobs.

| Output | What the home runner does |
| --- | --- |
| `pins` | Skips first pins matching the recorded image and tag. |
| `manual` | Leaves these projects untouched. Review the active profile and running digest separately. |
| `services` | Deploys the listed projects. Expect possible restarts. |
| `video` | Checks Frigate recordings or Jellyfin playback hardware. |
| `protected` | Checks Immich in place. |
| `gateway` | Checks Seerr, home Caddy, local HTTPS and the dedicated gateway. |
| `verify_host=true` | Compares NixOS system paths and checks kernel modules. |

Check the plan summary for image-only changes. Neither `pins` nor `manual`
confirms the live state. Keep pinned image edits separate from configuration
changes to the same project, which still select the ordinary jobs.

Empty service lists skip those jobs. Check the [service table](../README.md#how-i-manage-both-machines)
if a project is missing. A shared `services/docker.env` change can select multiple projects.

## Verify the result

1. In **Actions → Deploy home services**, open the run for the merged commit.
2. Compare the jobs that ran with the preview. Inspect any failed job before retrying.
3. Check scheduled backup results separately.

### If host verification fails

The hosted job evaluates the target system. The home runner checks the
active, booted, and default paths against it, stopping at the first mismatch.

1. Compare the printed paths with the intended revision. A mismatch is
   expected if the reviewed generation hasn't booted yet.
2. Keep a known-good generation for rollback. Schedule any activation or
   reboot manually. The workflow does neither.
3. Rerun the failed job for the intended revision after the paths match.

### If you change the home proxies

The runner compares both running Caddyfiles with the merged revision.
Rebuild home Caddy manually after changing its baked-in configuration.
The separate `vps-home-gateway` owns Tailscale port `9080`. The runner
checks its binding and that a request from home gets `404`. Use the
[VPS guide](vps/README.md#check-routes) to verify allowed requests from
the VPS, repair the gateway or recreate a missing container.

### If you change File Browser Quantum

1. Confirm the pool is mounted at `/mnt/data` and the private state directory
   `/home/haitv/.config/filebrowser-quantum` contains `database.sqlite`.
   Docker mounts [config.yaml](../services/filebrowser/config.yaml) read-only
   from `/home/haitv/my-server`. Keep that checkout current before deploying.
   To reload local edits, run `docker compose -f services/filebrowser/compose.yml up -d --force-recreate filebrowser` from the repository root.
2. Check that `docker exec caddy curl -fsS http://filebrowser:8080/health`
   succeeds. From both the LAN and the public internet, verify that the login
   page loads and signed-out requests to
   `https://file.haivita.top/api/resources?source=Files&path=/` return `401`.

### If you change Frigate

Keep port `5000` internal. Home Assistant uses the authenticated
[home Caddy route](../services/caddy/Caddyfile) to port `8971`.

1. Confirm validation rejects any published mapping to container port `5000`.
2. On the prepared home host, run `bash scripts/deploy/verify-video.sh frigate`.
   Expect active cameras and a recent decodable recording for each one.
3. Check camera playback and Home Assistant access. An unauthenticated
   request to `https://frigate.haivita.top/api/config` should return `401`.

## Prepare a first installation

**A fresh installation can erase disks.** Review [disk targets](disko.nix)
and verify backups before installation.

<details>
<summary>Check the build, credentials, and runner</summary>

1. Include all required files in the commit. From the repository root, build
   without activating the host.

   ```bash
   bash scripts/validate.sh
   nixos-rebuild build --flake ./infra#myserver --no-link
   ```

2. Prepare an age identity for [SOPS](../.sops.yaml) before first boot.
   Preserve the SSH host key securely for an existing host. For a new host,
   update the recipients for `infra/secrets.yaml`. The installer can't recover keys.
3. Confirm sops-nix provides `/run/secrets/github_runner_token`. Never pass
   a personal access token to the installer or export a GPG key for the runner.
4. Check any legacy `age-key.txt`, `gpg-key.b64`, or `token` in
   `/var/lib/github-runner`. Expect root ownership and mode `0600`.
   If others had access, rotate the credentials and check past backups.
   Revoke unused credentials after verifying their replacements.
5. Verify storage mounts and Docker networks. Confirm a single ephemeral
   `nixos-runner-1` registration. Restrict workflow edits to trusted maintainers
   because the runner has Docker access.

</details>
