# Home deployment and recovery

## Before the first rollout

- Run `bash scripts/validate.sh` and `nixos-rebuild build --flake ./infra#myserver --no-link` from the repository root. Include the new files when committing. A push to `main` can change running services.
- Prepare SOPS access before first boot. The installed host needs an age identity matching a recipient of `infra/secrets.yaml`. For an existing host, preserve its SSH host key securely. For a new host, provision an identity and update the SOPS recipients before installation. The installer does not recover private keys.
- Verify the runner registration token is available through sops-nix at `/run/secrets/github_runner_token`. Never put a PAT in the installer arguments or export a GPG key for a runner. Revoke unused legacy credentials after verifying the replacement.
- Check the owner and permissions of any legacy `age-key.txt`, `gpg-key.b64` and `token` under `/var/lib/github-runner`. The NixOS tmpfiles rules restrict existing files to root and mode `0600`. If other users could read them, rotate affected credentials and check past backups. File permissions cannot revoke earlier copies.
- Before installation, review the target disks in `infra/disko.nix`. A fresh installation can erase data. Verify backups and retain a working boot generation before changing the host.
- Confirm storage mounts, Docker networks and the single ephemeral `nixos-runner-1` registration. The runner has Docker access. Restrict workflow edits to trusted maintainers.

## Main branch checks

Preview the committed diff with `python3 scripts/deploy/plan.py --automatic --before "$(git rev-parse origin/main)"`. Check the base revision before pushing. A mixed change can also deploy services.

For home NixOS inputs and the Drive script, hosted validation evaluates the desired system path. The home runner compares it with the active, booted and default systems and checks the running kernel modules. This job never switches or reboots the host.

A mismatch fails verification. Review the printed paths and the proposed change before scheduling any manual activation or reboot. Retain a known-good generation for rollback. After resolving the mismatch, rerun the failed job for the intended revision. Check scheduled backup results separately.
