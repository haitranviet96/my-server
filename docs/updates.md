# Container image updates

Renovate opens up to four concurrent pull requests for container images under `services/`. Updates require review except for the narrow helper policy below. The configuration does not install the app or change GitHub settings.

## Run Renovate with GitHub Actions

The repository runs the Renovate CLI from the same locked Nix package as validation. It runs on GitHub-hosted Ubuntu runners. No Mend account, home runner or persistent service is needed.

1. Require pull requests and the GitHub Actions `validate` check on `main`. Give the app no bypass.
2. [Register a private GitHub App](https://github.com/settings/apps/new) under the repository owner. Pick a unique name, set the homepage to the repository URL, disable webhooks and choose installation only on this account. Leave callbacks and event subscriptions empty.
3. For this container-only policy, grant **Contents**, **Pull requests** and **Issues** read and write. Grant **Administration**, **Checks** and **Commit statuses** read only. Metadata read access is automatic. Leave other permissions off. This setup omits workflow edits, alert integration and merge queues. See [Renovate GitHub authentication](https://docs.renovatebot.com/modules/platform/github/#running-as-a-github-app).
4. Install it on this repository only. Generate a private key. In repository Settings → Secrets and variables → Actions, add the entire PEM as secret `RENOVATE_PRIVATE_KEY` and the app client ID as variable `RENOVATE_CLIENT_ID`. Never commit the PEM or put it in a variable. The [token action](https://github.com/actions/create-github-app-token) scopes the installation token to this repository.
5. On `main`, open Actions → Renovate → Run workflow. Leave the preview checkbox selected. Confirm the run authenticates, scans only this repository and reports proposed changes without writing them. A preview cannot verify actual PR creation.
6. Set repository variable `RENOVATE_ENABLED` to `true` to enable the daily 06:17 Bangkok schedule. To run immediately, dispatch manually with preview unchecked. Confirm the first PR triggers `validate`. Review digest pins against the deployed images and check backups before any migration.

Set `RENOVATE_ENABLED` to `false` to pause scheduled scans. Manual dispatch remains available. Cancel active runs and uninstall the app to revoke access. Remove the private key secret if retiring the integration.

## Review each change

Check the diff and the automatic selection from the PR checkout with a fresh base.

```sh
git fetch origin main
python3 scripts/deploy/plan.py --automatic --before "$(git rev-parse origin/main)"
```

Merging can restart workloads listed in `services`. The video, protected and gateway jobs only verify existing deployments. Other services require manual deployment. A passing PR check does not test the new image on the host.

Renovate scans Compose files, hardware profiles, Jellyfin's `transcode.yml` and Dockerfile base images. It skips the Immich server and machine learning image references containing `IMMICH_VERSION`. Review those tags and digests together and keep the encrypted version setting aligned.

## Helper auto-merge

Renovate may merge a passing patch or minor PR for FlareSolverr or Glances only in that helper’s own Compose file. Both tags must be stable three-part versions with a nonzero major, optionally prefixed with `v`. Glances currently uses `latest` and stays manual. Digest-only changes, initial pins, major releases and stateful applications require review.

Keep `validate` required on `main` without bypass. Renovate checks status on its runs, so a passing PR can wait until a later scan. Merging selects the helper for deployment. The runner saves the previous image and retries it if Compose fails to start a healthy replacement. Review any failed deployment even when rollback succeeds.

To pause automation, disable the schedule and cancel any active run. Remove the helper rules to return to manual review before resuming scans.
