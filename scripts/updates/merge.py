"""Merge validated private-app updates sequentially from trusted main."""
import json
import os
import subprocess
import time

from scripts.updates.policy import LOCK, VPS_PATH, ReviewRequired, change, require, verify

BOT = 375258366


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def api(path, *args):
    repo = os.environ["GITHUB_REPOSITORY"]
    return json.loads(subprocess.check_output(["gh", "api", f"repos/{repo}/{path}", *args]))


def candidate(pr, repo):
    # PR base metadata can lag main. review_path compares against the actual tip.
    return (pr["state"] == "open" and not pr["draft"] and pr["user"]["id"] == BOT
            and pr["base"]["ref"] == "main"
            and pr["head"]["repo"] and pr["head"]["repo"]["full_name"] == repo
            and pr["head"]["ref"].startswith("renovate/"))


def checked(head):
    runs = api(f"commits/{head}/check-runs")["check_runs"]
    checks = [c for c in runs if c["name"] == "validate" and c["app"]["id"] == 15368]
    return bool(checks) and all(c["conclusion"] == "success" for c in checks)


def fetch(ref):
    git("-c", "credential.helper=!gh auth git-credential", "fetch", "--no-tags", "origin", ref)
    return git("rev-parse", "FETCH_HEAD")


def related(path, changed):
    if changed == "README.md" or changed.startswith("docs/"):
        return False
    if path == LOCK:
        return True
    if changed.startswith("services/") and changed.count("/") >= 2:
        return path.startswith("services/") and path.split("/")[1] == changed.split("/")[1]
    if changed == VPS_PATH and path.startswith("services/"):
        return False
    return True


def review_path(base, head):
    ancestor = git("merge-base", base, head)
    paths = git("diff", "--no-renames", "--name-only", ancestor, head).splitlines()
    require(len(paths) == 1, "multiple files")
    path = paths[0]
    changes = git("diff", "--no-renames", "--name-only", ancestor, base).splitlines()
    return path, any(related(path, name) for name in changes)


def ready_pr(number, base, repo):
    deadline = time.monotonic() + 300
    updating = None
    fetched = None
    while True:
        pr = api(f"pulls/{number}")
        require(candidate(pr, repo), "PR identity, state or target branch changed")
        head = pr["head"]["sha"]
        state = pr["mergeable_state"]
        if head != fetched:
            # Only inspect Git objects. Never check out a PR or run its scripts.
            require(fetch(f"refs/pull/{number}/head") == head, "PR changed")
            fetched = head
            path, refresh = review_path(base, head)
            if path == LOCK:
                deadline = time.monotonic() + 1800
            if refresh:
                require(not updating, "still behind main after branch update")
                api(f"pulls/{number}/update-branch", "-X", "PUT", "-f", "expected_head_sha=" + head)
                updating = head
        if head != updating:
            if state == "clean" and checked(head):
                return pr
            require(state in ("unknown", "blocked", "clean", "behind"), f"branch state {state}")
        require(time.monotonic() + 20 <= deadline, "waiting for branch update or validation")
        time.sleep(20)


def review(pr, base):
    head = pr["head"]["sha"]
    path, refresh = review_path(base, head)
    require(not refresh, "related changes on main require fresh validation")
    require(all(git("ls-tree", rev, "--", path).startswith("100644 blob ") for rev in (base, head)),
            "new file or mode change")
    old, new = change(path, *(subprocess.check_output(["git", "show", f"{rev}:{path}"]).decode()
                              for rev in (base, head)))
    if path == VPS_PATH:
        require(os.environ.get("VPS_UPDATES_ENABLED") == "true", "VPS releases disabled")
    return verify(old, new, path)


MARKER = "<!-- renovate-release-review -->"


def comment(number, reason):
    # Only edit our own review comment. Renovate manages the PR description.
    body = (f"{MARKER}\n**Automatic merge paused**\n\n{reason[0].upper() + reason[1:]}.\n\n"
            "The next live scan will check this PR again.")
    page = 1
    while True:
        comments = api(f"issues/{number}/comments?per_page=100&page={page}")
        for item in comments:
            if item["user"]["id"] == BOT and item["body"].startswith(MARKER):
                if item["body"] != body:
                    api(f"issues/comments/{item['id']}", "-X", "PATCH", "-f", "body=" + body)
                return
        if len(comments) < 100:
            break
        page += 1
    api(f"issues/{number}/comments", "-X", "POST", "-f", "body=" + body)


def hold(decisions, number, exc, repo):
    reason = str(exc) if isinstance(exc, ReviewRequired) else "GitHub, Git or registry verification failed"
    decisions[number] = f"Held for review — {reason}"
    print(f"PR #{number} held for review: {reason}")
    try:
        if candidate(api(f"pulls/{number}"), repo):
            comment(number, reason)
    except (ValueError, KeyError, subprocess.SubprocessError):
        print(f"::warning::Could not post the merge decision on PR #{number}")


def main():
    decisions = {}
    try:
        scan(decisions)
    finally:
        if "GITHUB_STEP_SUMMARY" in os.environ:
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
                print("## Renovate merge decisions\n", file=summary)
                if not decisions:
                    print("No eligible app PRs found before the scan ended.", file=summary)
                for number, reason in decisions.items():
                    print(f"- #{number} — {reason}", file=summary)


def merge_checked(pr, base):
    n = pr["number"]
    rules = api("rules/branches/main")
    require(any(r["type"] == "required_status_checks"
                and {"context": "validate", "integration_id": 15368}
                in r["parameters"]["required_status_checks"] for r in rules), "validation rule missing")
    require(api("branches/main")["commit"]["sha"] == base, "main advanced")
    result = api(f"pulls/{n}/merge", "-X", "PUT", "-f", "merge_method=squash",
                 "-f", "sha=" + pr["head"]["sha"])
    require(result["merged"], "GitHub declined merge")
    return result


def scan(decisions):
    base, repo = os.environ["GITHUB_SHA"], os.environ["GITHUB_REPOSITORY"]
    require(git("rev-parse", "HEAD") == base, "unexpected workflow revision")
    prs = api("pulls?state=open&base=main&per_page=100")
    # Leave the potentially long NixOS build until after the image updates.
    numbers = [pr["number"] for pr in sorted(prs, key=lambda pr: "lock-file-maintenance" in pr["head"]["ref"])
               if candidate(pr, repo)]
    decisions.update(dict.fromkeys(numbers, "Deferred until the next scan"))
    for n in numbers:
        try:
            pr = ready_pr(n, base, repo)
            target = review(pr, base)
        except (ValueError, KeyError, subprocess.SubprocessError) as exc:
            hold(decisions, n, exc, repo)
            continue
        decisions[n] = "Verified but merge did not complete. Check the workflow log."
        try:
            result = merge_checked(pr, base)
        except (ValueError, KeyError, subprocess.SubprocessError) as exc:
            hold(decisions, n, exc, repo)
            raise
        decisions[n] = {
            "pin": "Merged initial pin matching recorded baseline. No deployment.",
            "lock": "Merged validated NixOS lock update. Activation remains manual.",
            "immich": "Merged matching Immich upgrades. Rollout remains manual.",
        }.get(target, f"Merged verified {target} patch or minor upgrade.")
        print(f"Merged PR #{n}")
        # A lease prevents deleting a new update pushed under the same name.
        ref = "refs/heads/" + pr["head"]["ref"]
        try:
            git("-c", "credential.helper=!gh auth git-credential", "push",
                f"--force-with-lease={ref}:{pr['head']['sha']}", "origin", ":" + ref)
        except subprocess.CalledProcessError:
            decisions[n] += " Check branch cleanup. The branch may have changed or already been deleted."
            print(f"::warning::Could not delete the merged branch for PR #{n}")
        # Compare remaining PRs with the new main without changing the trusted checkout.
        base = result["sha"]
        require(fetch("refs/heads/main") == base, "main advanced outside this scan")


if __name__ == "__main__":
    main()
