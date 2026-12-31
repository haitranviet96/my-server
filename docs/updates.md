# Container image updates

Renovate opens up to four concurrent pull requests for container images under `services/`. The [home inventory](../services/inventory.json) defines the projects eligible for release review, including manual projects. Renovate ignores the former home copies of Vaultwarden and Uptime Kuma. The configuration does not install the app or change GitHub settings.

## Run Renovate with GitHub Actions

The repository runs the Renovate CLI from the same locked Nix package as validation. It runs on GitHub-hosted Ubuntu runners. No Mend account, home runner or persistent service is needed.

1. Require pull requests and the GitHub Actions `validate` check on `main`. Give the app no bypass.
2. [Register a private GitHub App](https://github.com/settings/apps/new) under the repository owner. Pick a unique name, set the homepage to the repository URL, disable webhooks and choose installation only on this account. Leave callbacks and event subscriptions empty.
3. For this container-only policy, grant **Contents**, **Pull requests** and **Issues** read and write. Grant **Administration**, **Checks** and **Commit statuses** read only. Metadata read access is automatic. Leave other permissions off. This setup omits workflow edits, alert integration and merge queues. See [Renovate GitHub authentication](https://docs.renovatebot.com/modules/platform/github/#running-as-a-github-app).
4. Install it on this repository only. Generate a private key. In repository Settings → Secrets and variables → Actions, add the entire PEM as secret `RENOVATE_PRIVATE_KEY` and the app client ID as variable `RENOVATE_CLIENT_ID`. Never commit the PEM or put it in a variable. The [token action](https://github.com/actions/create-github-app-token) scopes the installation token to this repository.
5. On `main`, open Actions → Renovate → Run workflow. Leave the preview checkbox selected. Confirm the run authenticates, scans only this repository and reports proposed changes without writing them. A preview cannot verify actual PR creation.
6. Set repository variable `RENOVATE_ENABLED` to `true` to enable the daily 06:17 Bangkok schedule. To run immediately, dispatch manually with preview unchecked. Confirm the first PR triggers `validate`. Review digest pins against the deployed images and check backups before any migration.

Set `RENOVATE_ENABLED` to `false` to pause scheduled scans. Manual dispatch remains available. Cancel active runs and uninstall the app to revoke access. Remove the private key secret if retiring the integration.

## Automatic review and deployment

The private app can merge one eligible PR per non-preview scan. Native Renovate auto-merge stays off. The workflow runs scripts/updates/merge.py on trusted main so a digest change alone never qualifies.

- Require a current, clean private-app PR with the GitHub Actions validate check on its exact head. Only one image in one inventory project may change. A new digest must be pinned.
- Compare linux/amd64 release metadata for both immutable images. Only stable, increasing patch or minor versions in the same nonzero major qualify. Unknown versions, rebuilds, prereleases, major changes, variant switches and grouped updates need human review. An exact version tag resolving to the digest can supply evidence when metadata is missing.
- The first pin of a moving tag needs a known digest from scripts/updates/baselines.json. The initial 14 entries come from the running host. Once pinned, the committed digest takes precedence. Review missing baselines manually. Coordinate Immich server and machine learning variables separately because Renovate skips those interpolated references.
- After merge the push workflow rechecks the release. Only pushes from the private bot use the release job. Human pushes retain the previous deployment selection. Stopped projects and inactive hardware profiles stay inactive.
- The home job checks Compose identity, configuration hash, health and media activity. It verifies the previous image for registry services. It updates only the changed service and checks image identity, mounts and readiness. Drift or missing credentials can block deployment after merge. Resolve the mismatch before retrying. Caddy's legacy mount requires reconciliation before automatic replacement.

## Recovery

A deployment may interrupt the affected service. Before replacement the job tags its current image as `my-server-rollback/<container>:previous`. FlareSolverr, Glances and Caddy attempt automatic image rollback on failure. For stateful applications the job fails and retains the image for recovery. Check schema compatibility and restore matching data from backup if needed before reverting an application. The tag alone cannot undo data changes.

To pause scans set RENOVATE_ENABLED to false and avoid non-preview dispatches. Cancel in-progress runs separately. Monitor both Renovate and Deploy home services. Verify the first real app PR and its push run before relying on unattended updates.
