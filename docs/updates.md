# Renovate updates

Use this guide to decide whether a pull request needs your review and
what can restart after a merge. For a failed rollout, go to [recovery](#recovery).

When enabled, [Renovate](../.github/workflows/renovate.yml) runs daily at
**06:17 Bangkok time**. It can have four PRs open at once. The private
GitHub App can merge **at most one** verified image update per live scan.

## Decide who reviews a PR

| Change | Decision |
| --- | --- |
| One stable patch or minor upgrade within the same nonzero major | Eligible for automatic review |
| Major version, prerelease, rebuild, variant switch, or grouped update | Review manually |
| Missing or conflicting version evidence, or unknown starting image | Review manually |
| Monday NixOS lock refresh | [Review the hosted build](#weekly-nixos-updates) and merge manually |

A digest identifies an exact image. **A different digest alone doesn't
prove a version upgrade.** The [release policy](../scripts/updates/policy.py)
compares both images on `linux/amd64` for home or `linux/arm64` for the VPS.

<details>
<summary>Why is an image PR still open?</summary>

- **Checks pending.** The [merge script](../scripts/updates/merge.py) on
  trusted `main` polls every 20 seconds for up to five minutes. Later scans
  reconsider pending PRs. Renovate's own auto-merge is off.
- **Branch changed.** The private app's PR must be clean and up to date.
  GitHub Actions must pass `validate` on the exact commit being merged.
- **Image unknown.** The PR must pin one image in one supported file.
  For a first pin, check the [recorded baseline](../scripts/updates/baselines.json)
  against the deployed image. A committed digest takes precedence.
- **Version unclear.** An exact version tag that resolves to the digest can
  supply missing version evidence. Review Immich server and machine learning
  variables together because Renovate skips those interpolated references.
- **VPS releases paused.** Both automatic merge and deployment of
  [VPS pins](../infra/vps/images/compose.yml) require `VPS_UPDATES_ENABLED=true`.

</details>

## Check what deployed

Follow both **Renovate** and **Deploy home services** in Actions.
A successful merge can still leave the old version running.

- **Maintainer merge** — The [ordinary home plan](../infra/DEPLOYMENT-CHECKLIST.md)
  applies. Reconcile a manually merged VPS pin on the VPS yourself.
- **Private app merge** — The push workflow rechecks the release.
  The home runner updates only the affected running service. If home is
  offline, VPS releases wait while the VPS continues serving traffic.

### Home releases

All [listed projects](../services/inventory.json) qualify for review,
including manual projects. Stopped services and inactive hardware profiles
stay off.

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

1. Review the input revisions and affected services.
2. Confirm the hosted [validate job](../.github/workflows/validate.yml)
   builds the full NixOS system for the lock PR.
3. After merging manually, [check the host paths](../infra/DEPLOYMENT-CHECKLIST.md#if-host-verification-fails).
   Activation and reboot are manual.

The [README check](../scripts/readme.py) exempts the private app's
lock-only or qualifying image-only change. For a maintainer merge, validation
checks the linked PR, author, merge commit, and second parent. This exception
grants no deployment rights.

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
   Require up-to-date branches. Give the app no bypass.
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
6. Set the repository variable `RENOVATE_ENABLED=true` for daily scans.
   To run immediately, clear preview on a manual run. Check the first PR's
   `validate` result, backups, and subsequent push run.

To retire the integration, pause scans, cancel active runs, uninstall the
app, and delete its secret. For VPS access, see [restricted release access](../infra/vps/README.md#restricted-release-access).

</details>
