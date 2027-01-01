"""Exercise the repository ignore rules without local Git excludes or real credentials."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class EnvironmentFiles(unittest.TestCase):
    def test_ignored_and_force_added_files(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp)
            env = {"HOME": temp, "PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1"}

            def run(*args, check=True):
                return subprocess.run(args, cwd=repo, env=env, check=check, text=True, capture_output=True)

            run("git", "init", "-q")
            shutil.copy(ROOT / ".gitignore", repo)
            (repo / "scripts").mkdir()
            shutil.copy(ROOT / "scripts/validate.sh", repo / "scripts")
            (repo / "services/immich").mkdir(parents=True)
            for path in (".env", "services/immich/.env", "services/immich/config.env",
                         "services/immich/pgadmin.env", "services/docker.env"):
                (repo / path).touch()
            run("git", "add", "services")
            self.assertEqual(run("git", "ls-files").stdout.splitlines(), [
                "services/docker.env", "services/immich/config.env", "services/immich/pgadmin.env",
            ])
            for path in (".env", "services/immich/.env"):
                run("git", "check-ignore", path)
                run("git", "add", "--force", path)
                result = run("bash", "scripts/validate.sh", check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Unexpected tracked .env file", result.stderr)
                run("git", "update-index", "--force-remove", path)
