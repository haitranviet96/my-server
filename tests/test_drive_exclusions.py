"""Test the real rclone filters with inert, local-only files."""
from pathlib import Path
import os
import re
import shutil
import subprocess
import tempfile
import unittest


@unittest.skipUnless(shutil.which("rclone"), "requires rclone for offline filter verification")
class DriveFilters(unittest.TestCase):
    def test_private_paths_and_recovery_data(self):
        root = Path(__file__).resolve().parents[1]
        script = (root / "scripts/backup/gdrive-sync.sh").read_text()
        options = script.split("RCLONE_OPTS=(", 1)[1].split("\n)", 1)[0]
        excluded = re.findall(r"^  --exclude '([^']+)'$", options, re.MULTILINE)
        self.assertIn('"$DRIVE:backups/haitv"', script)
        self.assertIn('"$DRIVE:backups/var"', script)
        self.assertEqual(script.count('"${RCLONE_OPTS[@]}"'), 4)
        sensitive = {
            ".local/state/immich-recovery/manifest.json", ".local/state/immich-recovery/files/photo",
            "lib/github-runner/age-key.txt", "lib/github-runner/gpg-key.b64",
            "lib/github-runner/token", "lib/private/github-runner/runner-1/.credentials",
            ".config/rclone/rclone.conf", "lib/gdrive-backup/rclone.conf",
            ".config/sops/age/keys.txt", ".ssh/id_ed25519", ".gnupg/private-keys-v1.d/key",
            ".git-credentials", ".codex/auth.json", "lib/tailscale/tailscaled.state",
            ".aws/credentials", ".oci/config", ".config/gh/hosts.yml", ".npmrc",
            ".netrc", "services/immich/.env", "services/caddy/.local.env",
        }
        protected = {
            ".config/htop/htoprc", ".config/btop/btop.conf", ".config/vaultwarden/db.sqlite3.backup",
            "Images/backups/immich-db-backup.sql.gz", "Images/library/photo.jpg",
            "Images/upload/image.png", "Images/profile/avatar.jpg", "camerabackup/video.mp4",
            "Images/encoded-video/video.mp4", "Images/thumbs/preview.jpg",
        }
        with tempfile.TemporaryDirectory() as temp:
            for name in sensitive | protected:
                f = Path(temp) / name
                f.parent.mkdir(parents=True, exist_ok=True)
                f.touch()
            command = ["rclone", "--config", "/dev/null", "lsf", "--recursive", "--files-only", temp]
            for rule in excluded:
                command.extend(("--exclude", rule))
            result = subprocess.run(command, text=True, check=True, capture_output=True,
                                    env={"PATH": os.environ["PATH"], "HOME": temp})
            self.assertEqual(set(result.stdout.splitlines()), protected)
