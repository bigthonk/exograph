"""Select CI jobs from complete Git trees and check their Actions results."""

import json
import os
import re
import subprocess
import sys


# These docs have consumers in the site and comparison checks, or are prose only.
# In particular, don't include the contracts, audit harnesses or demo scorecard.
PROSE = {
    "README.md", "CONTRIBUTING.md", "demo/README.md", "docs/ARCHITECTURE.md",
    "docs/BENCHMARKS.md", "docs/DEPENDENCIES.md", "docs/GUIDE.md", "docs/IDEAS.md",
    "docs/RATTLE.md", "docs/VISION.md", "docs/WHY.md",
}
FOLDERS = ("docs/archive/", "docs/contributing/", "docs/decisions/", "docs/launch/",
           "docs/proposals/", "docs/research/", "docs/stories/", "docs/support/", "docs/ui/")


def editorial(path):
    return (path in PROSE or path.startswith("site/") or
            (path.startswith(FOLDERS) and path.endswith(".md") and path != "docs/ui/DESIGN.md"))


def route(paths):
    if paths and all(editorial(path) for path in paths):
        return "editorial"
    if paths and all(path.startswith(("ui/src/", "ui/e2e/", "ui/public/")) or
                     path == "ui/index.html" for path in paths):
        return "ui"
    return "full"


def classify(event, ref, base, head, cwd="."):
    if not ((event == "push" and ref == "refs/heads/main") or
            (event == "pull_request" and re.fullmatch(r"refs/pull/\d+/merge", ref))):
        return "full"
    if not all(re.fullmatch("[0-9a-f]{40}", sha) and sha != "0" * 40 for sha in (base, head)):
        return "full"
    try:
        if event == "pull_request":
            # An older ancestor could hide a path restored to its old contents.
            parents = subprocess.check_output(
                ["git", "show", "-s", "--format=%P", head, "--"],
                cwd=cwd, stderr=subprocess.PIPE, text=True).split()
            if len(parents) != 2 or parents[0] != base:
                return "full"
        else:
            subprocess.run(["git", "merge-base", "--is-ancestor", base, head],
                           cwd=cwd, check=True, stderr=subprocess.PIPE)
        # A rename must include the old name. NUL is the only safe path separator.
        diff = subprocess.check_output(
            ["git", "diff", "--no-renames", "--ignore-submodules=none", "--name-only",
             "-z", base, head, "--"], cwd=cwd)
        return route([os.fsdecode(path) for path in diff.split(b"\0") if path])
    except (OSError, subprocess.CalledProcessError):
        print("Cannot establish the range. Running everything.", file=sys.stderr)
        return "full"


def passed(needs):
    selected = {
        "full": {"rust", "rewrite", "props", "demo", "web"},
        "ui": {"content", "web"},
        "editorial": {"content", "checks"},
    }
    plan = needs.get("scope", {}).get("outputs", {}).get("route")
    if plan not in selected:
        return False
    required = {"scope", "comparison", "scripts", "deny"} | selected[plan]
    return required <= needs.keys() and all(
        job["result"] == "success" or (name not in required and job["result"] == "skipped")
        for name, job in needs.items()
    )


if __name__ == "__main__":
    if sys.argv[1:] == ["check"]:
        needs = json.loads(os.environ["NEEDS"])
        print({name: job["result"] for name, job in needs.items()})
        if not passed(needs):
            sys.exit("A required check did not pass or the route is missing")
    else:
        plan = classify(os.environ["GITHUB_EVENT_NAME"], os.environ["GITHUB_REF"],
                        os.environ["BASE"], os.environ["GITHUB_SHA"])
        print(f"CI scope: {plan}")
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            print(f"route={plan}", file=output)
