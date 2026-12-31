"""Exercise generated sections and the hosted README requirement offline."""
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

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

    def test_validation_checks_pr_and_push_bases(self):
        workflow = (readme.ROOT / ".github/workflows/validate.yml").read_text()
        self.assertIn("fetch-depth: 0", workflow)
        self.assertIn("github.event.pull_request.base.sha || github.event.before", workflow)
        self.assertIn("github.event.pull_request.user.id || github.actor_id", workflow)
        self.assertIn('scripts.readme --base "${README_BASE:-}"', (readme.ROOT / "scripts/validate.sh").read_text())


class ReadmeChanges(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True).strip()

    def commit(self, files):
        for path, content in files.items():
            file = self.root / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(content)
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.git("init", "-q")
        self.image = "services/glances/compose.yml"
        self.line = "    image: vendor/app:latest@sha256:"
        self.base = self.commit({"README.md": "Home server\n", self.image: self.line + "a" * 64 + "\n"})

    def test_whole_change_needs_a_readme_edit(self):
        self.commit({"infra/modules/recover-gateway.sh": "exit 0\n", "README.md": "Home  server\n\n"})
        with self.assertRaisesRegex(ValueError, "Update README"):
            readme.check_change(self.base, None, self.root)
        self.commit({"README.md": "Home server and gateway recovery\n"})
        readme.check_change(self.base, None, self.root)

    def test_documentation_only_and_deleted_code(self):
        docs = self.commit({"docs/updates.md": "Guide"})
        readme.check_change(self.base, None, self.root)
        (self.root / self.image).unlink()
        self.commit({"docs/updates.md": "More details"})
        with self.assertRaisesRegex(ValueError, "Update README"):
            readme.check_change(docs, None, self.root)

    def test_only_single_manifest_app_changes_get_the_exception(self):
        author = str(readme.merge.BOT)
        self.commit({self.image: self.line + "b" * 64 + "\n"})
        readme.check_change(self.base, author, self.root)
        with self.assertRaisesRegex(ValueError, "Update README"):
            readme.check_change(self.base, "123", self.root)
        self.commit({self.image: self.line + "b" * 64 + "\n    restart: always\n"})
        with self.assertRaises(ValueError):
            readme.check_change(self.base, author, self.root)
        self.commit({"scripts/validate.sh": "exit 0\n"})
        with self.assertRaisesRegex(ValueError, "Update README"):
            readme.check_change(self.base, author, self.root)
