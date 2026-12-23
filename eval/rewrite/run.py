#!/usr/bin/env python3
"""Measure the selected portable Exograph on local fixtures. JSON goes to stdout."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
EVAL = HERE.parent
SETS = EVAL / "compare/sets"
SOURCE = EVAL / "context_cost/fixture/vaults/org/sources/export-review-2026-12-08.md"
ACCESS = {"access-person", "access-autonomous", "access-delegated", "chain", "owner"}


def skipped(reason):
    return dict(status="skip", reason=reason)


def environment(work):
    # No inherited Git overrides, API keys, user configuration or persistent roots.
    return dict(PATH=os.environ.get("PATH", os.defpath), HOME=str(work), TMPDIR=str(work),
                GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="file")


def checked(work, binary, script, *args):
    command = [sys.executable, HERE / "checked.py", binary, EVAL / script, *args]
    try:
        return subprocess.run(command, cwd=work, env=environment(work),
                              capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(command, 124, "", f"{script} timed out after 600 seconds")


def failure(done):
    return dict(status="error", exit=done.returncode, detail=(done.stdout + done.stderr)[-2000:])


def local(work, binary, rows):
    done = checked(work, binary, "rewrite/local.py", binary, work, SOURCE)
    path = work / "session.json"
    if path.exists():
        rows.update(json.loads(path.read_text()))
    if done.returncode:
        name = next(k for k in ("setup", "source_read", "write", "rebuild")
                    if rows[k]["status"] != "pass")
        rows[name] = failure(done)
        return
    answers = work / "answers.json"
    n = len(json.loads(answers.read_text())["final"])
    replay = checked(work, binary, "session.py", work / "session", "--binary", binary, "--replay", answers)
    if replay.returncode or n == 0 or f"replayed {n} answers, {n} identical" not in replay.stdout:
        rows["rebuild"] = failure(replay)
    else:
        rows["rebuild"] = dict(status="pass", identical=n)


def access_results(done, counts):
    # A missing class, a truncated run or an unexpected total cannot pass.
    results = {}
    for name in sorted(ACCESS):
        matches = re.findall(rf"^{name}\s+(\d+) ok\s+(\d+) wrong$", done.stdout, re.M)
        if len(matches) != 1:
            results["set2/" + name] = failure(done)
            continue
        correct, wrong = map(int, matches[0])
        passed = correct == counts[name] > 0 and wrong == 0
        results["set2/" + name] = dict(status="pass" if passed else "error",
                                       correct=correct, wrong=wrong, expected=counts[name])
    if done.returncode:
        results["set2/access2"] = failure(done)
    return results


def fixture_hashes():
    files = [SOURCE, EVAL / "current/cases.json", EVAL / "time_axes/case.json",
             EVAL / "time_axes/expected.py"]
    for suite in ("current", "time_axes"):
        files.extend(p for p in (EVAL / suite / "root").rglob("*") if p.is_file())
    return {str(p.relative_to(EVAL)): sha256(p.read_bytes()).hexdigest() for p in files}


def prepare_set2(work, rows, inputs):
    for name in ("org.json", "questions.json"):
        data = (SETS / ("set2-" + name)).read_bytes()
        inputs["compare/sets/set2-" + name] = sha256(data).hexdigest()
        (work / name).write_bytes(data)
    questions = json.loads((work / "questions.json").read_bytes())["questions"]
    counts = Counter(q["class"] for q in questions)
    for name, count in counts.items():
        reason = "requires successful seeding" if name in ACCESS else "outside the no-model access check"
        rows["set2/" + name] = dict(skipped(reason), questions=count)
    return counts


def set2(work, binary, rows, counts):
    events = json.loads((work / "org.json").read_bytes())["events"]
    done = checked(work, binary, "rewrite/seed.py", binary, work)
    ids = [line.split()[0] for line in done.stdout.splitlines() if line.strip()]
    if done.returncode or not ids or ids != [e["id"] for e in events]:
        rows["set2/seed"] = failure(done)
        return
    rows["set2/seed"] = dict(status="pass", writes=len(ids))
    done = checked(work, binary, "compare/access2.py", work, binary)
    rows.update(access_results(done, counts))


def evaluate(binary, revision):
    rows = {key: skipped("requires successful setup") for key in
            ("setup", "source_read", "write", "rebuild", "current", "time_axes", "set2/seed")}
    rows["tier1/full"] = skipped("requires eight pinned public mirrors")
    rows["comparison/agent"] = skipped("paid model")
    rows["measure/sizes"] = skipped("legacy SQLite index")
    info = dict(path=str(binary), revision_as_given=revision)
    report = dict(binary=info, platform=f"{platform.system()} {platform.machine()}", classes=rows, inputs={})
    try:
        info["sha256"] = sha256(binary.read_bytes()).hexdigest()
        report["inputs"] = fixture_hashes()
        report["tools_sha256"] = sha256((EVAL.parent / "docs/contract/tools-v2.json").read_bytes()).hexdigest()
        with tempfile.TemporaryDirectory(prefix="rewrite-") as temp:
            work = Path(temp).resolve()
            checkout = subprocess.run(["git", "-C", EVAL, "rev-parse", "HEAD"], env=environment(work),
                                      capture_output=True, text=True)
            report["evaluation_revision"] = checkout.stdout.strip() if checkout.returncode == 0 else None
            counts = prepare_set2(work, rows, report["inputs"])
            info["version"] = subprocess.check_output(
                [binary, "--version"], cwd=work, env=environment(work), text=True, timeout=15).strip()
            local(work, binary, rows)
            if rows["setup"]["status"] == "pass":
                for name in ("current", "time_axes"):
                    done = checked(work, binary, name + "/run.py", "--binary", binary)
                    lines = done.stdout.strip().splitlines()
                    if done.returncode or not lines or not lines[-1].startswith("PASS"):
                        rows[name] = failure(done)
                    else:
                        rows[name] = dict(status="pass", output=lines[-2:] if name == "current" else lines)
                set2(work, binary, rows, counts)
        if sha256(binary.read_bytes()).hexdigest() != info["sha256"]:
            raise RuntimeError("selected binary changed during evaluation")
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError, KeyError) as error:
        rows["runner"] = dict(status="error", detail=str(error))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True, help="path to the portable rewrite")
    parser.add_argument("--revision", required=True, help="source revision of this build (caller supplied)")
    args = parser.parse_args()
    if not args.binary.is_file() or not os.access(args.binary, os.X_OK):
        parser.error("--binary must be an executable file")
    if not args.revision.strip():
        parser.error("--revision must name the build revision")
    report = evaluate(args.binary.resolve(), args.revision)
    print(json.dumps(report, indent=2, sort_keys=True))
    return int(any(row["status"] == "error" for row in report["classes"].values()))


if __name__ == "__main__":
    sys.exit(main())
