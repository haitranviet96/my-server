"""Exercise generated README sections offline."""
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from scripts import readme


class ReadmeTables(unittest.TestCase):
    def test_generated_sections_preserve_prose_and_are_current(self):
        text = (readme.ROOT / "README.md").read_text()
        self.assertEqual(readme.render(text), text)
        stale = re.sub(r"<!-- BEGIN (\w+) -->.*?<!-- END \1 -->",
                       r"<!-- BEGIN \1 -->\nobsolete\n<!-- END \1 -->", text, flags=re.S)
        self.assertNotEqual(stale, text)
        self.assertEqual(readme.render("Intro\n" + stale + "\nNotes"), "Intro\n" + text + "\nNotes")

    def test_forwarded_hosts_must_match_the_gateway(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ("infra/vps/caddy/Caddyfile", "infra/vps/home-gateway.Caddyfile",
                         "infra/modules/split-dns.nix"):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text((readme.ROOT / name).read_text())
            gateway = root / "infra/vps/home-gateway.Caddyfile"
            gateway.write_text(gateway.read_text() + "\n@extra host extra.haivita.top\n")
            with self.assertRaisesRegex(ValueError, "gateway"):
                readme.route_table(root)

    def test_invalid_markers_fail_without_overwriting_prose(self):
        text = (readme.ROOT / "README.md").read_text()
        for marker in ("<!-- BEGIN routes -->", "<!-- END deployments -->"):
            with self.assertRaises(ValueError):
                readme.render(text.replace(marker, ""))
            with self.assertRaises(ValueError):
                readme.render(text + marker)

    def test_check_and_refresh_without_git_history(self):
        current = (readme.ROOT / "README.md").read_text()
        stale = current.replace("| Route under", "| Obsolete route under")
        with tempfile.TemporaryDirectory() as temp, patch.object(readme, "ROOT", Path(temp)):
            path = Path(temp) / "README.md"
            path.write_text(stale)
            with patch("sys.argv", ["scripts.readme"]):
                with self.assertRaisesRegex(SystemExit, "README tables are stale"):
                    readme.main()
                self.assertEqual(path.read_text(), stale)
                with patch("sys.argv", ["scripts.readme", "--write"]):
                    readme.main()
                self.assertEqual(path.read_text(), current)
                readme.main()
