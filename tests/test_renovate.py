import json
import unittest
from pathlib import Path


class RenovatePolicy(unittest.TestCase):
    def test_only_stable_helper_releases_can_automerge(self):
        config = json.loads((Path(__file__).resolve().parents[1] / "renovate.json").read_text())
        for key in ("automerge", "platformAutomerge", "ignoreTests"):
            self.assertIs(config[key], False)
        allowed = {
            "ghcr.io/flaresolverr/flaresolverr": "services/flaresolverr/compose.yml",
            "nicolargo/glances": "services/glances/compose.yml",
        }
        for rule in config["packageRules"]:
            if not rule.get("automerge"):
                continue
            self.assertEqual(rule["matchManagers"], ["docker-compose"])
            package, = rule["matchPackageNames"]
            self.assertEqual(rule["matchFileNames"], [allowed.pop(package)])
            self.assertCountEqual(rule["matchUpdateTypes"], ["patch", "minor"])
            for key in ("matchCurrentValue", "matchNewValue"):
                pattern = rule[key]
                self.assertTrue(pattern.startswith("/^") and pattern.endswith("$/"))
                for tag in ("v3.5.2", "1.12.0"):
                    self.assertRegex(tag, pattern[1:-1])
                for tag in ("latest", "stable", "2", "0.9.1", "v0.1.1", "2.0.1-rc1", "1.2.3-alpine"):
                    self.assertNotRegex(tag, pattern[1:-1])
        self.assertFalse(allowed)
