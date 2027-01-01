"""Generate the README tables and check that code changes include documentation."""
import argparse
import json
import re
import subprocess
from pathlib import Path

from scripts.deploy import plan
from scripts.updates import merge, policy

ROOT = Path(__file__).resolve().parents[1]


def table(heading, rows):
    lines = [f"| {heading} | Names |", "| --- | --- |"]
    for label, names in rows:
        entries = ", ".join(f"`{name}`" for name in sorted(names))
        lines.append(f"| {label} | {entries or 'None'} |")
    return "\n".join(lines)


def deployment_table(root):
    home = set(plan.inventory(root))
    manual = json.loads((root / "services/inventory.json").read_text())["manual"]
    changes = {f"services/{name}/compose.yml" for name in home}
    deploy = set(plan.automatic(root, changes))
    verify = set(plan.video_checks(root, changes) + plan.protected_checks(root, changes)
                 + plan.gateway_checks(root, changes))
    return table("Ordinary push to `main`", [
        ("Deploy selected services", deploy),
        ("Verify running services only", verify),
        ("Inventory only, no home job", home - deploy - verify),
        ("Manual projects", manual),
    ])


def route_table(root):
    # Read only the site labels and the explicit home gateway host matchers.
    public = (root / "infra/vps/caddy/Caddyfile").read_text()
    gateway = (root / "infra/vps/home-gateway.Caddyfile").read_text()
    dns = (root / "infra/modules/split-dns.nix").read_text()
    sites = re.search(r"\bsites\s*=\s*\[([^]]+)\];", re.sub(r"#.*", "", dns))
    local = set(re.findall(r'"([a-z0-9-]+)"', sites[1])) if sites else set()
    # Top-level Caddy site blocks have unindented headers and closing braces.
    blocks = re.findall(r"^([^#\s].*?)[ \t]+\{[ \t]*\n([\s\S]*?)^\}", public, re.M)
    direct, forwarded = set(), set()
    for header, body in blocks:
        group = forwarded if "reverse_proxy http://{$HOME_TAILNET_IP}:9080" in body else direct
        for address in header.split(","):
            site = re.fullmatch(r"([a-z0-9-]+)\.haivita\.top", address.strip())
            if not site:
                raise ValueError("Review the public Caddy site names")
            group.add(site[1])
    allowed = set(re.findall(r"^\s*@[\w-]+ host ([a-z0-9-]+)\.haivita\.top\s*$", gateway, re.M))
    if not direct or not forwarded or not local or forwarded != allowed or direct & forwarded:
        raise ValueError("Review the VPS site blocks and home gateway host matchers")
    public_names = direct | forwarded
    return table("Route under `haivita.top`", [
        ("Public, served on the VPS", direct),
        ("Public, forwarded to home", forwarded),
        ("Private DNS, also public", local & public_names),
        ("Private DNS only", local - public_names),
    ])


def render(text, root=ROOT):
    for name, generate in (("routes", route_table), ("deployments", deployment_table)):
        start = f"<!-- BEGIN {name} -->"
        end = f"<!-- END {name} -->"
        if text.count(start) != 1 or text.count(end) != 1 or text.index(end) < text.index(start):
            raise ValueError(f"Expected one ordered pair of README markers for {name}")
        before, _, rest = text.partition(start)
        _, _, after = rest.partition(end)
        text = f"{before}{start}\n\n{generate(root)}\n\n{end}{after}"
    return text


def check_change(base, author, root=ROOT):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root).decode()

    if not re.fullmatch("[0-9a-f]{40}", base):
        raise ValueError("Expected the full base commit SHA")
    paths = git("diff", "--no-renames", "--name-only", "-z", base, "HEAD", "--").split("\0")[:-1]
    if all(path.endswith(".md") for path in paths):
        return
    if "README.md" in paths:
        if not git("ls-tree", base, "--", "README.md"):
            return
        old = git("show", f"{base}:README.md")
        new = git("show", "HEAD:README.md")
        if old.split() != new.split():
            return
    # The app cannot add documentation to an image-only or lock-only PR.
    if author == str(merge.BOT) and len(paths) == 1:
        path = paths[0]
        if all(git("ls-tree", rev, "--", path).startswith("100644 blob ") for rev in (base, "HEAD")):
            if path == "infra/flake.lock":
                return
            policy.change(path, git("show", f"{base}:{path}"), git("show", f"HEAD:{path}"))
            return
    raise ValueError("Update README.md in the same change. Describe the behavior, checks or recovery steps.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="refresh the generated tables in place")
    mode.add_argument("--base", help="also check the committed diff from this full SHA to HEAD")
    parser.add_argument("--author", help="GitHub pull request author or push actor ID")
    args = parser.parse_args()
    path = ROOT / "README.md"
    original = path.read_text()
    try:
        expected = render(original)
        if original != expected:
            if not args.write:
                raise ValueError("README tables are stale. Run python3 -B -m scripts.readme --write")
            path.write_text(expected)
        if args.base:
            check_change(args.base, args.author)
    except ValueError as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
