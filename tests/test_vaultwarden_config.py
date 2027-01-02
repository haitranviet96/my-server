"""Exercise the operator settings switch without real credentials or Docker."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from infra.vps.vaultwarden import apply


class VaultSettings(unittest.TestCase):
    def setUp(self):
        private = tempfile.TemporaryDirectory()
        self.addCleanup(private.cleanup)
        self.env = Path(private.name) / "vaultwarden.env"
        self.env.write_bytes(b"old")
        self.override = self.env.with_name("config.json")
        self.enterContext(patch.object(apply, "OVERRIDE", self.override))

    def test_refuse_admin_override_without_restart(self):
        self.override.write_text("{}")
        with self.assertRaisesRegex(ValueError, "config.json"):
            apply.install(self.env, b"new", self.fail)
        self.assertEqual(self.env.read_bytes(), b"old")

    def test_private_replacement(self):
        seen = []
        apply.install(self.env, b"new", lambda: seen.append(self.env.read_bytes()))
        self.assertEqual(seen, [b"new"])
        self.assertEqual(self.env.stat().st_mode & 0o777, 0o600)

    def test_failed_health_restores_previous_environment(self):
        seen = []

        def restart():
            seen.append(self.env.read_bytes())
            if len(seen) == 1:
                raise ValueError("unhealthy")

        with self.assertRaisesRegex(ValueError, "unhealthy"):
            apply.install(self.env, b"new", restart)
        self.assertEqual(seen, [b"new", b"old"])
        self.assertEqual(self.env.read_bytes(), b"old")
