"""Exercise the watchdog's Drive branch without running a backup or sending alerts."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


MODULES = Path(__file__).resolve().parents[1] / "infra/modules"


class DriveHealth(unittest.TestCase):
    def check_drive(self, state, hours, success_age):
        watchdog = (MODULES / "alert.nix").read_text()
        branch = watchdog.split("# 5.", 1)[1].split("\n", 1)[1].split("# 6.", 1)[0]
        now = 1_800_000_000
        with tempfile.TemporaryDirectory() as temp:
            stamp = Path(temp) / "last-success"
            stamp.write_text(str(now - success_age * 3600))
            branch = branch.replace("/var/lib/backup-status/gdrive-last-success", '"$STAMP"')
            script = """
                set -euo pipefail
                MAX_AGE=$((25 * 3600))
                ISSUES=()
                systemctl() {
                    [[ "$*" == "show --timestamp=unix -p ActiveState -p ExecMainStartTimestamp gdrive-backup.service" ]] || return 1
                    echo "ActiveState=$STATE"
                    echo "ExecMainStartTimestamp=$START"
                }
            """ + branch + '\nprintf "%s\\n" "$DRIVE_SUMMARY" "${ISSUES[@]}"'
            result = subprocess.run(
                ["bash", "-c", script], check=True, text=True, capture_output=True,
                env=dict(os.environ, STAMP=str(stamp), STATE=state, NOW=str(now),
                         START="" if hours is None else f"@{now - hours * 3600}"),
            )
            return result.stdout.splitlines()

    def test_copy_status(self):
        # State, hours since start, hours since success, expected issue.
        for state, start, success, issue in (
            ("activating", 2, 27, None),
            ("activating", 7, 12, "running for 7h"),
            ("activating", None, 10, "start time"),
            ("inactive", 30, 26, "last succeeded 26h ago"),
            ("inactive", 8, 3, None),
        ):
            with self.subTest(state=state, start=start):
                summary, *issues = self.check_drive(state, start, success)
                if issue:
                    self.assertIn(issue, issues[0])
                else:
                    self.assertEqual(issues, [])
                    self.assertIn("still running" if state == "activating" else "succeeded", summary)

    def test_timeout_triggers_failure_alert_between_daily_checks(self):
        storage = (MODULES / "storage/flake.nix").read_text()
        service = storage.split("systemd.services.gdrive-backup =", 1)[1].split("systemd.timers.", 1)[0]
        self.assertIn('TimeoutStartSec = "6h";', service)
        self.assertIn('onFailure = [ "unit-failure-alert@%n.service" ];', service)
