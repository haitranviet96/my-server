"""Merge at most one validated private-app update per scan from trusted main."""
import json
import os
import subprocess
import time

from scripts.updates.policy import VPS_PATH, change, require, verify

BOT = 375258366


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def api(path, *args):
    repo = os.environ["GITHUB_REPOSITORY"]
    return json.loads(subprocess.check_output(["gh", "api", f"repos/{repo}/{path}", *args]))


def candidate(pr, base, repo):
    return (pr["state"] == "open" and not pr["draft"] and pr["user"]["id"] == BOT
            and pr["base"]["ref"] == "main" and pr["base"]["sha"] == base
            and pr["head"]["repo"] and pr["head"]["repo"]["full_name"] == repo
            and pr["head"]["ref"].startswith("renovate/"))


def checked(head):
    runs = api(f"commits/{head}/check-runs")["check_runs"]
    checks = [c for c in runs if c["name"] == "validate" and c["app"]["id"] == 15368]
    return bool(checks) and all(c["conclusion"] == "success" for c in checks)


def ready_prs(base, repo):
    # Renovate often opens a PR seconds before this step. Poll only this batch,
    # re-reading the author, base and exact head before accepting a green check.
    pending = [pr["number"] for pr in api("pulls?state=open&base=main&per_page=100")
               if candidate(pr, base, repo)]
    deadline = time.monotonic() + 300
    while pending:
        waiting = []
        for number in pending:
            pr = api(f"pulls/{number}")
            if not candidate(pr, base, repo):
                continue
            state = pr["mergeable_state"]
            if state == "clean" and checked(pr["head"]["sha"]):
                yield pr
            elif state in ("unknown", "blocked", "clean"):
                waiting.append(number)
            else:
                print(f"PR #{number} held for review: {state}")
        if not waiting:
            return
        if time.monotonic() + 20 > deadline:
            print(f"Still waiting for validation or branch rules: {waiting}")
            return
        print(f"Waiting for validation or branch rules: {waiting}", flush=True)
        time.sleep(20)
        pending = waiting


def review(pr, base):
    number, head = pr["number"], pr["head"]["sha"]
    # Only read blobs. Never check out the candidate or execute PR-provided scripts.
    git("-c", "credential.helper=!gh auth git-credential", "fetch", "--no-tags", "origin",
        f"refs/pull/{number}/head")
    require(git("rev-parse", "FETCH_HEAD") == head, "PR changed")
    require(git("merge-base", base, head) == base, "stale base")
    paths = git("diff", "--no-renames", "--name-only", base, head).splitlines()
    require(len(paths) == 1, "multiple files")
    path = paths[0]
    require(path != "infra/flake.lock", "NixOS inputs require manual review")
    require(all(git("ls-tree", rev, "--", path).startswith("100644 blob ") for rev in (base, head)),
            "new file or mode change")
    old, new = change(path, *(subprocess.check_output(["git", "show", f"{rev}:{path}"]).decode()
                              for rev in (base, head)))
    if path == VPS_PATH:
        require(os.environ.get("VPS_UPDATES_ENABLED") == "true", "VPS releases disabled")
    verify(old, new, path)
    print(f"Verified PR #{number} in {path}")


def main():
    base, repo = os.environ["GITHUB_SHA"], os.environ["GITHUB_REPOSITORY"]
    require(git("rev-parse", "HEAD") == base, "unexpected workflow revision")
    candidates = 0
    for pr in ready_prs(base, repo):
        candidates += 1
        n = pr["number"]
        try:
            review(pr, base)
        except (ValueError, KeyError, subprocess.SubprocessError) as exc:
            print(f"PR #{n} held for review: {exc}")
            continue
        rules = api("rules/branches/main")
        require(any(r["type"] == "required_status_checks"
                    and r["parameters"]["strict_required_status_checks_policy"]
                    and {"context": "validate", "integration_id": 15368}
                    in r["parameters"]["required_status_checks"] for r in rules), "validation rule missing")
        require(api("branches/main")["commit"]["sha"] == base, "main advanced")
        result = api(f"pulls/{n}/merge", "-X", "PUT", "-f", "merge_method=merge",
                     "-f", "sha=" + pr["head"]["sha"])
        require(result["merged"], "GitHub declined merge")
        print(f"Merged PR #{n}")
        break
    else:
        print(f"No merge. Reviewed {candidates} current app PR(s).")


if __name__ == "__main__":
    main()
