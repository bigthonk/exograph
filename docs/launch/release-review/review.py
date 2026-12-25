#!/usr/bin/env python3
"""Runs the release checks of one candidate on this machine, and says go or hold per platform.

    python3 docs/launch/release-review/review.py check --dist dist --original original --source source
    python3 docs/launch/release-review/review.py decide

`check` runs suites that are in the repository already, on the archive in `--dist`, from a
checkout of the candidate's commit. It writes results/<target>.json. `decide` reads
candidate.json and results/ and prints the table in README.md. Nothing is published, tagged
or uploaded. README.md has the preparation. Python standard library only, 3.9 or later.
"""

import argparse
import concurrent.futures
import hashlib
import json
import os
import pathlib
import platform
import re
import subprocess
import sys
import tarfile
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
TARGETS = {
    "x86_64-unknown-linux-musl": "Linux x86-64",
    "aarch64-unknown-linux-musl": "Linux arm64",
    "aarch64-apple-darwin": "macOS Apple silicon",
    "x86_64-apple-darwin": "macOS Intel",
}
# What must pass on every platform before its archive is offered, and what it stands for.
CHECKS = {
    "install": "Clean install, and over 0.1.0",
    "handoff": "Offline handoff, team isolation, restore",
    "upgrade": "Backup, upgrade, interruption, way back",
    "first_atlas": "First run: a memory grows on the Atlas, restart",
    "first_minutes": "Published quickstart and empty Atlas (#766)",
    "access": "Leaving a team ends access in an open session (#744)",
    "atlas_704": "A repository's map keeps its height (#704)",
    "atlas_705": "The Atlas follows the dark theme (#705)",
    "atlas_706": "A phone reaches a repository's files (#706)",
}
# The browser journeys behind some checks, by a part of their title. Each has to pass both
# on `exograph ui` and signed in to a hosted server, unless it belongs to one alone.
JOURNEYS = {
    "atlas_704": ("the code map fills its panel and keeps its height",),
    "atlas_705": ("the map, its key, a subgraph and the code map follow the theme",),
    "atlas_706": ("swipes pan the full screen map and scroll past the inline map",),
    "first_minutes": ("record, correct, restart and a cited recall, then the note",
                      "by keyboard alone, the first note takes the place of the steps",
                      "a memory that has notes is left as it is"),
}
LOCAL_ONLY = JOURNEYS["first_minutes"][:1]
TOKEN = re.compile(r"(token=)[^\s\"'&]+")
STAMP = re.compile(rb"exograph-revision=([0-9a-f]{40});")


class Refused(Exception):
    """The inputs are not the candidate's, so nothing was run."""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def this_target():
    system, machine = os.uname().sysname, os.uname().machine
    if system == "Darwin" and machine == "x86_64":
        # A Python under Rosetta says x86_64 on Apple silicon.
        said = subprocess.run(["sysctl", "-n", "sysctl.proc_translated"], capture_output=True, text=True).stdout
        machine = "arm64" if said.strip() == "1" else machine
    arch = {"arm64": "aarch64", "amd64": "x86_64"}.get(machine, machine)
    return arch + {"Linux": "-unknown-linux-musl", "Darwin": "-apple-darwin"}.get(system, "-" + system)


def sums(text):
    return {name: value for value, name in (line.split() for line in text.splitlines())}


def binary_of(dist, candidate, target, pinned):
    """The archive's SHA-256 and its executable, when they are the candidate's."""
    if (dist / "SHA256SUMS").read_text() != pinned:
        raise Refused("SHA256SUMS is not the candidate's")
    stem = "exograph-%s-%s" % (candidate["name"], target)
    for name in (stem + ".tar.gz", "install.sh"):
        if digest((dist / name).read_bytes()) != sums(pinned).get(name):
            raise Refused("%s does not have its checksum" % name)
    with tarfile.open(dist / (stem + ".tar.gz")) as archive:
        binary = archive.extractfile(stem + "/exograph").read()
    if {s.decode() for s in STAMP.findall(binary)} != {candidate["revision"]}:
        raise Refused("the executable does not name the candidate's commit")
    return sums(pinned)[stem + ".tar.gz"], binary


def judged(report, journeys, only_local=LOCAL_ONLY):
    """Why these journeys of a Playwright report did not all pass, or None."""
    seen = {}

    def walk(suite):
        for spec in suite.get("specs", []):
            for test in spec["tests"]:
                seen.setdefault((spec["title"], test["projectName"]), []).append(test["status"])
        for inner in suite.get("suites", []):
            walk(inner)

    for suite in report["suites"]:
        walk(suite)
    for part in journeys:
        for mode in ("local",) if part in only_local else ("local", "hosted"):
            found = [s for (title, project), all_ in seen.items() if part in title and project == mode for s in all_]
            if not found:
                return "no %s journey '%s'" % (mode, part)
            if set(found) != {"expected"}:
                return "%s journey '%s': %s" % (mode, part, ", ".join(sorted(set(found))))
    return None


def commands(args, name, target, binary, logs):
    """Each suite once: the checks it answers for, its command, folder and extra environment."""
    source, dist, original = args.source, args.dist, args.original
    archive = dist / ("exograph-%s-%s.tar.gz" % (name, target))
    both = ["--name", name, "--release", dist, "--original", original]
    py = sys.executable
    browser = ["npx", "playwright", "test", "-c", "e2e/playwright.config.ts"]

    def journeys(folder):
        # Both keep Playwright's own output, which can hold sign-in links, in the private folder.
        return dict(EXOGRAPH_BIN=str(binary), E2E_STRICT="1", E2E_OUT=str(logs / folder))

    atlas = "|".join(re.escape(t) for c in ("atlas_704", "atlas_705", "atlas_706") for t in JOURNEYS[c])
    return [
        (["install"], [py, "packaging/test_install.py", *both], source, {}),
        (["handoff"], [py, "eval/release_handoff/run.py", "--target", target, *both], source, {}),
        (["upgrade"], [py, "eval/launch_upgrade/run.py", *both], source, {}),
        (["first_atlas"], ["node", "eval/launch_archive/run.mjs", "--target", target,
                           "--archive", archive, "--manifest", dist / "SHA256SUMS"], source, {}),
        (["access"], [py, "eval/hosted_identity/run.py", "--binary", binary], source, {}),
        (["atlas_704", "atlas_705", "atlas_706"], [*browser, "repositories.e2e.ts", "-g", atlas + "|serves the UI"],
         source / "ui", journeys("atlas")),
        (["first_minutes"], [*browser, "first-five-minutes"], source / "ui", journeys("first")),
    ]


def run(suite, logs):
    """The result of each check that one suite answers for."""
    names, command, folder, extra = suite
    log = logs / (names[0] + ".log")
    start = time.monotonic()
    with open(log, "wb") as out:
        code = subprocess.run([str(c) for c in command], cwd=folder, env={**os.environ, **extra},
                              stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT).returncode
    seconds = round(time.monotonic() - start)
    if code:
        # On a machine that is gone afterwards, this is all that is left of the reason.
        end = log.read_text(encoding="utf-8", errors="replace").splitlines()[-30:]
        print("\n".join(["-- the end of %s:" % log.name, *(TOKEN.sub(r"\1...", line)[:400] for line in end)]), file=sys.stderr, flush=True)
    results = {}
    for name in names:
        wrong = None if code == 0 else "exit %d" % code
        if name in JOURNEYS:
            try:
                # A named reason first. Without one, the suite's own exit still counts.
                wrong = judged(load(pathlib.Path(extra["E2E_OUT"]) / "results.json"), JOURNEYS[name]) or wrong
            except (OSError, ValueError, KeyError):
                wrong = "no report"
        results[name] = dict(result="FAIL" if wrong else "PASS", seconds=seconds, **({"why": wrong} if wrong else {}))
    return results


def check(args):
    candidate, pinned = load(args.candidate), (args.candidate.parent / "SHA256SUMS").read_text()
    target = this_target()
    if target not in TARGETS:
        raise Refused("no archive is built for this machine (%s)" % target)
    head = subprocess.run(["git", "-C", args.source, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    if head != candidate["revision"]:
        raise Refused("--source is at %s, not at the candidate's commit" % (head or "no commit"))
    archive, binary = binary_of(args.dist, candidate, target, pinned)
    logs = pathlib.Path(tempfile.mkdtemp(prefix="release-review-"))
    program = logs / "exograph"
    program.write_bytes(binary)
    program.chmod(0o755)
    suites = commands(args, candidate["name"], target, program, logs)
    print("%d suites, %d at a time. Logs, which can hold sign-in links: %s" % (len(suites), args.jobs, logs),
          file=sys.stderr)
    results = {}
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        for done in concurrent.futures.as_completed([pool.submit(run, s, logs) for s in suites]):
            for name, result in done.result().items():
                results[name] = result
                print("%s %-14s %4d s  %s" % (result["result"], name, result["seconds"], result.get("why", "")),
                      file=sys.stderr, flush=True)
    report = dict(target=target, name=candidate["name"], revision=candidate["revision"], archive_sha256=archive,
                  binary_sha256=digest(binary), system=("macOS " + platform.mac_ver()[0]) if platform.system() == "Darwin" else platform.system(),
                  checks={name: results[name] for name in CHECKS})
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / (target + ".json")).write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    return 1 if any(r["result"] != "PASS" for r in results.values()) else 0


def missing(candidate, pinned, target, result):
    """The checks without a pass on this platform's archive of this candidate."""
    if result is None:
        return list(CHECKS)
    archive = sums(pinned).get("exograph-%s-%s.tar.gz" % (candidate["name"], target))
    if archive is None or (result["target"], result["revision"], result["archive_sha256"]) != (
            target, candidate["revision"], archive):
        return list(CHECKS)                 # of another build: stale
    return [c for c in CHECKS if result["checks"].get(c, {}).get("result") != "PASS"]


def decide(candidate, pinned, results):
    """One row per platform. A platform is go only with every check and no open hold."""
    for h in candidate["holds"]:
        # A misspelt hold must not turn into a go.
        known = h["targets"] == "all" or (isinstance(h["targets"], list) and h["targets"] and set(h["targets"]) <= set(TARGETS))
        if h["holds"] not in ("distribution", "retirement") or not known:
            raise Refused("hold %s has an unknown kind or platform" % h["id"])
    rows = []
    for target in TARGETS:
        lacks = missing(candidate, pinned, target, results.get(target))
        if target not in candidate["installed"]:
            lacks.insert(0, "Release install job")
        holds = [h["id"] for h in candidate["holds"]
                 if h["holds"] == "distribution" and (h["targets"] == "all" or target in h["targets"])]
        rows.append((target, lacks, holds, "HOLD" if lacks or holds else "GO"))
    return rows


def table(rows):
    lines = ["| Platform | Checks on this archive | Open holds | Decision |", "| --- | --- | --- | --- |"]
    for target, lacks, holds, verdict in rows:
        said = "All %d passed" % len(CHECKS) if not lacks else (
            "None passed" if set(CHECKS) <= set(lacks) else "Without a pass: " + ", ".join(lacks))
        lines.append("| %s `%s` | %s | %s | **%s** |" % (TARGETS[target], target, said, ", ".join(holds) or "None", verdict))
    return "\n".join(lines) + "\n"


def stored(folder):
    return {t: load(folder / (t + ".json")) for t in TARGETS if (folder / (t + ".json")).exists()}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--candidate", type=pathlib.Path, default=HERE / "candidate.json",
                    help="the candidate, with its SHA256SUMS beside it")
    sub = ap.add_subparsers(dest="do", required=True)
    c = sub.add_parser("check", help="run the checks for this machine's archive")
    c.add_argument("--dist", type=lambda p: pathlib.Path(p).resolve(), required=True, help="the candidate's six files")
    c.add_argument("--original", type=lambda p: pathlib.Path(p).resolve(), required=True, help="the files of v0.1.0")
    c.add_argument("--source", type=lambda p: pathlib.Path(p).resolve(), required=True,
                   help="a clean checkout of the candidate's commit, with ui/ built")
    c.add_argument("--out", type=pathlib.Path, help="folder for the record; results/ beside the candidate by default")
    c.add_argument("--jobs", type=int, default=max(1, min(7, (os.cpu_count() or 1) // 4)), help="suites at a time")
    sub.add_parser("decide", help="print the decision for each platform")
    args = ap.parse_args()
    folder = args.candidate.parent
    try:
        if args.do == "check":
            args.out = args.out or folder / "results"
            return check(args)
        print(table(decide(load(args.candidate), (folder / "SHA256SUMS").read_text(), stored(folder / "results"))), end="")
        return 0
    except (Refused, OSError, KeyError) as e:
        print("refused: %s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
