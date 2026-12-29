"""Did Dispatch ship its 60-second retry override? Replay the forge and check tagged source."""

import argparse
import json
import os
from pathlib import Path
import re
import tempfile

import expected
import run

FIXTURE = Path(__file__).parent / "fixture"
REPO = "example.test/juniper/dispatch"
COPY = "https://" + REPO + "/pull/14#discussion_r3101"
CHANGE = "5729c6803d5078b4ec1c0be03bd32cf8b0525626"

# Invented build records, independent of the refs in dispatch.fi. The last
# artifact has a tag and release date but no record of the input commit.
BUILDS = {
    "dispatch-v1": ("2026-03-03T10:12:00Z", "6405f1c24bd94f56b56fff0db6bbf243cdf27e08"),
    "dispatch-v2": ("2026-03-04T12:00:00Z", "bddc3813b796d8d2779c0418dfe1321d9d0b65d2"),
    "dispatch-legacy": ("2026-03-04T12:00:00Z", "98be45b93462df445a44dad748ee7b0a1ae098fe"),
    "dispatch-backport": ("2026-03-04T12:00:00Z", "0e703e5962304fd090c51dbd0942eec6bd6c74a6"),
    "dispatch-guarded": ("2026-03-04T12:00:00Z", "e4fb925a0128703f6d3db6aaf4c279dd03287650"),
    "dispatch-reverted": ("2026-03-04T12:00:00Z", "259fcf79f997bb7ae9c68d2e27cf1123a2a39c61"),
    "dispatch-unverified": ("2026-03-04T12:00:00Z", None),
}


def history(directory):
    run.git(directory, "init", "-q", "--bare", "-b", "main", "--object-format=sha1")
    with (FIXTURE / "dispatch.fi").open("rb") as stream:
        run.git(directory, "fast-import", "--quiet", "--done", stdin=stream)


def backport(directory, commits):
    """Check a unique -x claim against the original parent-to-child change."""
    marker = f"(cherry picked from commit {CHANGE})"
    claims = []
    for rev in commits:
        message = run.git(directory, "show", "-s", "--format=%B", rev)
        if rev != CHANGE and message.rstrip("\n").endswith("\n" + marker):
            claims.append(rev)
    if not claims:
        return {"status": "not_declared"}
    if len(claims) != 1:
        return {"status": "uncertain", "commits": claims}
    candidate, = claims

    # Raw recursive diffs include every changed path, mode and full before/after
    # object ID. No whitespace folding, path filter or match on the final text.
    def delta(rev):
        return run.git(directory, "diff-tree", "-r", "--raw", "--no-abbrev",
                       "--no-commit-id", "--no-renames", rev)

    original = delta(CHANGE)
    exact = original and delta(candidate) == original
    return {"status": "exact" if exact else "uncertain", "commit": candidate}


def artifact(directory, tag):
    """Only a matching lightweight tag and full build pin can identify the source."""
    unknown = {"provenance": "unknown", "change_in_history": "unknown",
               "backport_in_history": {"status": "unknown"}, "code": None}
    _, commit = BUILDS[tag]
    if not re.fullmatch("[0-9a-f]{40}", commit or ""):
        return unknown
    try:
        target = run.git(directory, "show-ref", "--verify", "--hash", "refs/tags/" + tag).strip()
        if target != commit or run.git(directory, "cat-file", "-t", commit).strip() != "commit":
            return unknown
    except RuntimeError:
        return unknown

    result = dict(unknown, provenance="verified")
    # A missing object or an incomplete walk cannot establish absence.
    try:
        if (run.git(directory, "rev-parse", "--is-shallow-repository").strip() == "false"
                and run.git(directory, "cat-file", "-t", CHANGE).strip() == "commit"):
            commits = run.git(directory, "rev-list", commit).splitlines()
            result["change_in_history"] = "present" if CHANGE in commits else "absent"
            result["backport_in_history"] = backport(directory, commits)
    except RuntimeError:
        pass

    # Read the tagged tree separately. A later revert would leave the change
    # in history. Recognise only the complete functions used by this fixture.
    try:
        code = run.git(directory, "cat-file", "blob", commit + ":retry.py")
    except RuntimeError:
        return result
    match = re.fullmatch(r"def retry_delay\(attempt\):\n    return ([1-9][0-9]*)\n", code)
    guarded = re.fullmatch(r"def retry_delay\(attempt\):\n    if (attempt > 1):\n"
                           r"        return ([1-9][0-9]*)\n    return ([1-9][0-9]*)\n", code)
    if match:
        result["code"] = {"anchor": "code://%s/retry.py#L2@%s" % (REPO, commit),
                          "seconds": int(match[1])}
    elif guarded:
        result["code"] = {"anchor": f"code://{REPO}/retry.py#L1-L4@{commit}",
                          "seconds": None, "guard": guarded[1],
                          "then_seconds": int(guarded[2]), "else_seconds": int(guarded[3])}
    return result


def answer(directory, tag, questions, answers):
    """Join one caller's already scored answers by exact thread and release cutoff."""
    at, commit = BUILDS[tag]
    keys = [key for key, question in questions.items()
            if question == {"quote": COPY, "as_of": at, "require_edit": True}]
    if len(keys) != 1:
        raise RuntimeError("no unique dated question for " + tag)
    return {"repo": REPO, "tag": tag, "commit": commit, "as_of": at, "review": answers[keys[0]],
            "change": CHANGE, **artifact(directory, tag)}


def check(directory, case, exports, readers):
    """Score the complete citations against the exports and the known fixture graph."""
    dispatch = json.loads((FIXTURE / "dispatch.json").read_text(encoding="utf-8"))
    key = {
        "dispatch-v1": ("corrected", "absent", 20),
        "dispatch-v2": ("overridden", "present", 60),
        "dispatch-legacy": ("overridden", "absent", 15),
        "dispatch-backport": ("overridden", "absent", 60),
        "dispatch-guarded": ("overridden", "absent", None),
        "dispatch-reverted": ("overridden", "absent", 20),
        "dispatch-unverified": ("overridden", "unknown", None),
    }
    picked = {"status": "exact", "commit": BUILDS["dispatch-backport"][1]}
    backports = {
        "dispatch-backport": picked,
        "dispatch-guarded": {"status": "uncertain", "commit": BUILDS["dispatch-guarded"][1]},
        "dispatch-reverted": picked,
        "dispatch-unverified": {"status": "unknown"},
    }
    report = {}
    for person in ("sam", "lee"):
        answers = readers[person]["identity"]["answers"]
        advice = expected.identities(case, exports, dispatch, person)["answers"]
        report[person] = {}
        for tag, (question, status, seconds) in key.items():
            at, commit = BUILDS[tag]
            want = {"repo": REPO, "tag": tag, "commit": commit, "as_of": at,
                    "review": advice[question], "change": CHANGE, "change_in_history": status,
                    "backport_in_history": backports.get(tag, {"status": "not_declared"}),
                    "provenance": "verified" if commit else "unknown", "code": None}
            if seconds is not None:
                want["code"] = {"anchor": f"code://example.test/juniper/dispatch/retry.py#L2@{commit}",
                                "seconds": seconds}
            elif tag == "dispatch-guarded":
                want["code"] = {"anchor": f"code://example.test/juniper/dispatch/retry.py#L1-L4@{commit}",
                                "seconds": None, "guard": "attempt > 1", "then_seconds": 60, "else_seconds": 20}
            got = answer(directory, tag, case["identity"]["questions"], answers)
            if got != want:
                raise RuntimeError(f"{person} {tag}: {run.differences(want, got)}")
            report[person][tag] = got

    # A policy-only reader makes the same prediction for both of these builds.
    current, legacy = report["sam"]["dispatch-v2"], report["sam"]["dispatch-legacy"]
    guess = current["review"]["local"]["seconds"]
    if (current["review"] != legacy["review"] or guess != current["code"]["seconds"]
            or guess == legacy["code"]["seconds"]):
        raise RuntimeError("review alone must pass for v2 and fail for legacy")
    report["review_only"] = {"seconds": guess, "rejected_by": legacy["code"]}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="rattle/rust/target/debug/exograph")
    parser.add_argument("--tools", default="target/debug/examples")
    args = parser.parse_args()
    if (run.git_version() or (0, 0)) < run.GIT_NEEDED:
        parser.error("Git 2.32 or later required")
    with tempfile.TemporaryDirectory() as work:
        os.environ["HOME"] = work
        result = run.run(os.path.abspath(args.binary), os.path.abspath(args.tools), work)
        if result["problems"]:
            raise SystemExit("forge replay failed: " + str(result["problems"]))
        directory = os.path.join(work, "dispatch.git")
        history(directory)
        report = check(directory, *run.load(), result["identity"])
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
