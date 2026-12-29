# Container image updates

Renovate opens up to four concurrent pull requests for container images under `services/`. Every merge needs a human decision. The configuration does not install the app or change GitHub settings.

## Enable updates

1. Protect `main` with a pull request requirement and the GitHub Actions check `validate`. Keep Renovate subject to both rules.
2. Enable the [Renovate GitHub App](https://docs.renovatebot.com/getting-started/installing-onboarding/) for this repository only.
3. Review initial digest pins against the images in use. A moving tag such as `latest`, `stable` or `2` may resolve to a different image. Review the release notes and check backup and recovery options before accepting a migration.

## Review each change

Check the diff and the automatic selection from the PR checkout with a fresh base.

```sh
git fetch origin main
python3 scripts/deploy/plan.py --automatic --before "$(git rev-parse origin/main)"
```

Merging can restart workloads listed in `services`. The video, protected and gateway jobs only verify existing deployments. Other services require manual deployment. A passing PR check does not test the new image on the host.

Renovate scans Compose files, hardware profiles, Jellyfin's `transcode.yml` and Dockerfile base images. It skips the Immich server and machine learning image references containing `IMMICH_VERSION`. Review those tags and digests together and keep the encrypted version setting aligned.

## Future helper automation

Keep auto-merge off until the required check is enforced and a separate policy change is reviewed. Only FlareSolverr and Glances are candidates for tested minor and patch updates between stable, nonzero-major versions. Glances currently uses a digest with `latest`, so it remains ineligible. Always review major releases, digest-only changes and stateful services manually.
