# Renovate updates

Use this guide to decide whether a pull request needs your review and
what can restart after a merge. For a failed rollout, go to [recovery](#recovery).

When enabled, [Renovate](../.github/workflows/renovate.yml) runs daily
at 06:17 Bangkok time. It can have 15 PRs open
at once. Initial digest pins have lower priority than release updates and
use separate branches. Both count toward the same limit. The private
GitHub App processes eligible PRs sequentially with no merge count limit.
It squash-merges each approved update and deletes its Renovate branch
only if the branch still points to the reviewed commit. Enable squash
merging in the repository settings. Check cleanup warnings in the run summary.
Renovate rebases on conflicts. The merge script reuses a passing check
when only the root README, docs or a separate service changed on main.
Changes to the same service or shared inputs trigger a branch update
and fresh validation. Lock PRs refresh after any change outside those docs.
The run summary lists decisions for each candidate. When a live scan holds
a PR, the app explains why in a comment. It edits that comment only when
the reason changes.

## Decide who reviews a PR

| Change | Decision |
| --- | --- |
| First home pin matching the recorded image and tag | Auto-merge without deployment |
| One stable patch or minor upgrade within the same nonzero major | Eligible for automatic review |
| Matching stable Immich server and ML patch or minor upgrade | Auto-merge both together, roll out manually |
| Major version, prerelease, rebuild, variant switch, or other grouped update | Review manually |
| Missing or conflicting version evidence, or unknown starting image | Review manually |
| Monday NixOS lock refresh | Auto-merge revision updates after the [hosted build](#weekly-nixos-updates) |

A digest identifies an exact image. **A different digest alone doesn't
prove a version upgrade.** The [release policy](../scripts/updates/policy.py)
compares both images on `linux/amd64` for home or `linux/arm64` for the VPS.

<details>
<summary>Why is an image PR still open?</summary>

- **Checks pending.** The [merge script](../scripts/updates/merge.py) on
  trusted `main` polls every 20 seconds for up to five minutes per PR
  or 30 minutes for a flake lock build. Later scans
  reconsider pending PRs. Renovate's own auto-merge is off.
- **Branch changed.** The private app's PR must be free of conflicts.
  GitHub Actions must pass `validate` on the exact commit being merged.
- **Image unknown.** Except for the Immich pair, each PR must pin one image in one supported file.
  For a first pin, check the [recorded baseline](../scripts/updates/baselines.json)
  against the deployed image. A committed digest takes precedence.
- **Version unclear.** An exact version tag that resolves to the digest can
  supply missing version evidence. Renovate groups the two
  Immich application images once both have updates. Both version tags must
  match and resolve to the proposed digests. Apply the pair manually
  after checking release notes and backups.
- **VPS releases paused.** Both automatic merge and deployment of
  [VPS pins](../infra/vps/images/compose.yml) require `VPS_UPDATES_ENABLED=true`.

</details>

## Check what deployed

Follow both **Renovate** and **Deploy home services** in Actions.
A successful merge can still leave the old version running.

- **Maintainer merge** — For home projects with only pinned image edits,
  the [ordinary home plan](../infra/DEPLOYMENT-CHECKLIST.md) reports matching
  first pins as `pins` and other changes as `manual`. Check the summary even
  when the run succeeds. The runner leaves these containers alone. A change
  to the same project's configuration still selects its ordinary jobs.
  Reconcile a manually merged VPS pin on the VPS yourself.
- **Private app pin** — The push workflow checks the digest against the
  recorded baseline again. A match selects `target=pin` and skips both
  deployment jobs. This compares a saved snapshot and does not query the host.
- **Immich application pair or NixOS lock** — The push checks the merge
  again and skips both release jobs. The running system stays unchanged.
- **Other private app upgrade** — The push workflow rechecks the release.
  The home runner updates only the affected running service. If home is
  offline, VPS releases wait while the VPS continues serving traffic.

### Home releases

Renovate skips Ghost CMS (including its MySQL image), Czkawka, Windows 11,
Ollama and Open WebUI.
Stopped services and inactive hardware profiles stay off.

The [home job](../scripts/updates/deploy.py) checks the Compose project,
configuration, health, media activity, and previous registry image.
After replacement, it checks the image, mounts, and readiness.
Resolve configuration drift, missing credentials, or a legacy Caddy mount
before retrying.

### VPS release checks

Only **Vaultwarden** and **Uptime Kuma** qualify. The
[release manifest](../infra/vps/images/compose.yml) supplies ARM64 image
pins. **Never deploy it as a stack.** The [live stack](../infra/vps/compose.yml)
reads `/srv/my-server/.env`.

1. Hosted jobs verify vendor tags and digests before and after merge.
2. The home runner sends the old and new pins over Tailscale to the
   [restricted command](../infra/vps/update.py).
3. The command checks the Compose checksum, app identity, mounts, settings,
   and health. It requires an active timer, a successful idle backup job,
   and a verified restore within **26 hours**.
4. The VPS independently verifies the new image, retains the old one, and
   writes `version@sha256:…` to the selected app's entry in `.env`.
5. Compose recreates that app and waits for health. Expect a brief
   interruption. Caddy and the other app keep running.

To check both apps without deployment, run the [read-only VPS check](../infra/vps/README.md#check-both-apps).

### Weekly NixOS updates

On Mondays, Renovate can refresh [flake.lock](../infra/flake.lock) for
`nixos-unstable`. Flake revisions don't follow patch or minor version rules.

The hosted [validate job](../.github/workflows/validate.yml) builds the
full NixOS system before merge. Only revisions, timestamps and hashes of
existing GitHub inputs can change automatically. Review other changes manually.
Activation and reboot remain manual. After activation,
[check the host paths](../infra/DEPLOYMENT-CHECKLIST.md#if-host-verification-fails).

## Recovery

**Preserve app data first.** The saved image tag
`my-server-rollback/CONTAINER:previous` can't reverse a database migration.
Use the container name from the failed job in place of `CONTAINER`.

1. Pause the affected automation. Set `VPS_UPDATES_ENABLED=false` for VPS
   releases or `RENOVATE_ENABLED=false` for scheduled scans. Avoid live
   manual scans and cancel active runs separately.
2. Check the failed job and running image. For VPS failures, compare the
   repository pin, private `.env`, and running container. The new pin can
   remain on disk after a failed restart.
3. Check schema compatibility before reverting. Only FlareSolverr, Glances,
   and Caddy attempt automatic image rollback. For stateful apps, restore
   matching data if needed. See [VPS recovery](../infra/vps/backup/README.md).
4. Verify readiness and the intended version before resuming automation.

## Set up the GitHub App

The workflow uses the same locked Renovate package as validation on a
GitHub-hosted runner. [Repository configuration](../renovate.json) alone
doesn't install the app.

<details>
<summary>Configure permissions, preview a scan, and enable the schedule</summary>

1. Require PRs and the GitHub Actions `validate` check on `main`.
   Leave “Require branches to be up to date before merging” off. This applies
   to all PRs. The app checks related changes itself and has no bypass.
2. [Register a private GitHub App](https://github.com/settings/apps/new)
   under the repository owner. Use a unique name and the repository URL.
   Limit installation to this account, disable webhooks, and leave callbacks
   and event subscriptions empty.
3. Grant only the [app permissions](https://docs.renovatebot.com/modules/platform/github/#running-as-a-github-app)
   listed here. GitHub supplies metadata read access automatically.

   | Access | Repository permissions |
   | --- | --- |
   | Read and write | Contents, Pull requests, Issues |
   | Read only | Administration, Checks, Commit statuses |

4. Install the app only on this repository. Generate a private key.
   In **Settings → Secrets and variables → Actions**, add both values.

   | Name | Type | Value |
   | --- | --- | --- |
   | `RENOVATE_PRIVATE_KEY` | Secret | Entire PEM private key |
   | `RENOVATE_CLIENT_ID` | Variable | App client ID |

   Never commit the PEM or store it as a variable.
5. On `main`, select **Actions → Renovate → Run workflow**. Leave preview
   selected. Confirm authentication, repository scope, and proposed changes.
   Preview doesn't create PRs.
6. Set the repository variable `RENOVATE_ENABLED=true` for scheduled scans.
   To run immediately, clear preview on a manual run. Check the first PR's
   `validate` result, backups, and subsequent push run.

To retire the integration, pause scans, cancel active runs, uninstall the
app, and delete its secret. For VPS access, see [restricted release access](../infra/vps/README.md#restricted-release-access).

</details>
