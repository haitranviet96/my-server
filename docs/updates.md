# Renovate updates

Renovate opens up to four concurrent pull requests across home images under `services/`, two [VPS image pins](../infra/vps/images/compose.yml) and the NixOS flake. The [home inventory](../services/inventory.json) defines the projects eligible for release review, including manual projects. Renovate ignores the former home copies of Vaultwarden and Uptime Kuma. The configuration does not install the app or change GitHub settings.

## Run Renovate with GitHub Actions

The repository runs the Renovate CLI from the same locked Nix package as validation. It runs on GitHub-hosted Ubuntu runners. No Mend account, home runner or persistent service is needed.

1. Require pull requests and the GitHub Actions `validate` check on `main`. Give the app no bypass.
2. [Register a private GitHub App](https://github.com/settings/apps/new) under the repository owner. Pick a unique name, set the homepage to the repository URL, disable webhooks and choose installation only on this account. Leave callbacks and event subscriptions empty.
3. For this policy, grant **Contents**, **Pull requests** and **Issues** read and write. Grant **Administration**, **Checks** and **Commit statuses** read only. Metadata read access is automatic. Leave other permissions off. This setup omits workflow edits, alert integration and merge queues. See [Renovate GitHub authentication](https://docs.renovatebot.com/modules/platform/github/#running-as-a-github-app).
4. Install it on this repository only. Generate a private key. In repository Settings → Secrets and variables → Actions, add the entire PEM as secret `RENOVATE_PRIVATE_KEY` and the app client ID as variable `RENOVATE_CLIENT_ID`. Never commit the PEM or put it in a variable. The [token action](https://github.com/actions/create-github-app-token) scopes the installation token to this repository.
5. On `main`, open Actions → Renovate → Run workflow. Leave the preview checkbox selected. Confirm the run authenticates, scans only this repository and reports proposed changes without writing them. A preview cannot verify actual PR creation.
6. Set repository variable `RENOVATE_ENABLED` to `true` to enable the daily 06:17 Bangkok schedule. To run immediately, dispatch manually with preview unchecked. Confirm the first PR triggers `validate`. Review digest pins against the deployed images and check backups before any migration.

Set `RENOVATE_ENABLED` to `false` to pause scheduled scans. Manual dispatch remains available. Cancel active runs and uninstall the app to revoke access. Remove the private key secret if retiring the integration.

## Automatic review and deployment

The private app can merge one eligible PR per non-preview scan. When new PRs are waiting on validation or branch rules, the workflow rechecks them every 20 seconds for up to five minutes. Later scans reconsider outstanding PRs. Native Renovate auto-merge stays off. The workflow runs scripts/updates/merge.py on trusted main so a digest change alone never qualifies.

- Require a current, clean private-app PR with the GitHub Actions validate check on its exact head. Only one image in a home project or the VPS release manifest may change. A new digest must be pinned.
- Compare release metadata for both immutable images on the target platform. Home uses linux/amd64 and the VPS uses linux/arm64. Only stable, increasing patch or minor versions in the same nonzero major qualify. Unknown versions, rebuilds, prereleases, major changes, variant switches and grouped updates need human review. An exact version tag resolving to the digest can supply evidence when metadata is missing.
- The first pin of a moving tag needs a known digest from scripts/updates/baselines.json. The initial entries came from the running home host. Once pinned, the committed digest takes precedence. Review missing baselines manually. Coordinate Immich server and machine learning variables separately because Renovate skips those interpolated references.
- After merge the push workflow rechecks the release. Only pushes from the private bot use the release job. Human pushes retain the ordinary deployment selection. For a maintainer merge, validation checks the associated GitHub PR, merge SHA, second parent and author to recognize an app-only diff. This documentation exception never grants deployment rights. Stopped projects and inactive hardware profiles stay inactive.
- The home job checks Compose identity, configuration hash, health and media activity. It verifies the previous image for registry services. It updates only the changed service and checks image identity, mounts and readiness. Drift or missing credentials can block deployment after merge. Resolve the mismatch before retrying. Caddy's legacy mount requires reconciliation before automatic replacement.

## VPS release checks

The [release manifest](../infra/vps/images/compose.yml) is input to Renovate only. The [live stack](../infra/vps/compose.yml) still reads its private `.env`. Only Vaultwarden and Uptime Kuma qualify. The hosted jobs verify the exact vendor tag and digest on ARM64 before and after merge. The home runner passes the old and new pins to the [forced command](../infra/vps/update.py) over Tailscale. No workflow script is piped into a remote shell.

The command verifies the stack checksum, app identity, mounted data, effective settings, healthy state and a successful restore receipt within 26 hours. It refuses a running or failed backup. It resolves the new tag independently, compares its digest, retains the previous image, then replaces only the selected version in `/srv/my-server/.env` with `version@sha256:…`. Compose recreates just that app and waits for health. Caddy and the other app stay running. Allow a brief interruption to the updated service.

Use **Actions → Deploy home services → Run workflow** on `main` with **check_vps** selected to verify both pins, SSH access, health and backups without pulling images or changing containers. Leave `VPS_UPDATES_ENABLED` unset or false during setup or recovery. It gates both automatic merge and deployment for VPS pins. A manually merged VPS pin will need manual reconciliation. See [access setup and rotation](../infra/vps/README.md#restricted-release-access).

## Weekly NixOS updates

On Mondays in Bangkok the daily scan can refresh `infra/flake.lock` with Renovate's Nix lock maintenance. The host tracks `nixos-unstable`. Flake revisions do not have patch or minor semantics. Only a lock-only app PR gets the documentation exception. The hosted `validate` job evaluates the host and builds lock changes with `nix build --no-link --no-write-lock-file ./infra#nixosConfigurations.myserver.config.system.build.toplevel`. Review the input revisions, build result and service changes before merging.

The image merger rejects flake changes. After a manual merge, `verify_host` compares the desired system with the active, booted and default systems. A mismatch is expected until the operator activates the reviewed generation and reboots if necessary. No workflow switches the host or schedules a reboot.

## Recovery

A deployment may interrupt the affected service. Before replacement the job tags its current image as `my-server-rollback/<container>:previous`. FlareSolverr, Glances and Caddy attempt automatic image rollback on failure. For stateful applications the job fails and retains the image for recovery. Check schema compatibility and restore matching data from backup if needed before reverting an application. The tag alone cannot undo data changes.

For a failed VPS update, pause VPS updates and compare the recorded pins, the version in the private `.env` and the running container. The new pin stays on disk after replacement starts. Preserve app data and check migration compatibility before changing it back. Use the [verified backup procedure](../infra/vps/backup/README.md) if a matching database restore is needed. A failed health check never triggers an unattended database downgrade.

To pause scans set RENOVATE_ENABLED to false and avoid non-preview dispatches. Cancel in-progress runs separately. Monitor both Renovate and Deploy home services. Verify the first real app PR and its push run before relying on unattended updates.
