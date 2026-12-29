#!/usr/bin/env python3
"""Captures what a real server answers for the turnstile of eval/resolution_cases.

The follow-up tests beside this file read these answers, so that what they assert is what
the server serves for a late correction and not a shape somebody typed. The lines are the
events of `eval/resolution_cases/arrivals.py`, as that file writes them, under one question
that the follow-up is about. Each reading has the lines written down by its day:

    cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
    python3 ui/src/briefing/followups/fixture/capture.py            # rewrites turnstile.json
    python3 ui/src/briefing/followups/fixture/capture.py --check    # exits 1 when a new capture differs

`--binary` names another build. After a rewrite, format the file with
`(cd ui && npx prettier --write src/briefing/followups/fixture/turnstile.json)`.
No model, network or key is used, and each reading gets a temporary home of its own.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, *[os.pardir] * 5))
OUT = os.path.join(HERE, "turnstile.json")
sys.path[:0] = [os.path.join(REPO_ROOT, "eval", "resolution_cases"), os.path.join(REPO_ROOT, "eval", "briefing")]

import arrivals  # noqa: E402
import capture as briefing  # noqa: E402
import oracle  # noqa: E402

CALLER = "person:nora"
QUESTION = "- [question] Is the turnstile open? #stated (by:nora 2026-01-09) (2026-01-09)"
# Neither replaces nor endorses the report: it only names it.
PROPOSAL = ("- [proposal] Fit a second turnstile beside [[Entrance#^%s]] #inferred (by:scout 2026-03-09) (2026-03-09)"
            % arrivals.line_id("report"))
# The days of the three arrivals, and the first of them again after an edit that changes
# the note's checksum and every line number below it.
READINGS = {
    "2026-03-09": ("2026-03-09", []),
    "2026-03-10": ("2026-03-10", []),
    "2026-03-11": ("2026-03-11", []),
    "2026-03-09 edited": ("2026-03-09", [PROPOSAL]),
}


def read(binary, recorded, extra):
    keys = [key for key in arrivals.HISTORY if arrivals.EVENTS[key].written <= recorded]
    work = tempfile.mkdtemp(prefix="followups-capture-")
    root = os.path.join(work, "root")
    vault = os.path.join(root, "vaults", arrivals.VAULT)
    proc = None
    try:
        os.makedirs(os.path.join(vault, "projects"))
        os.makedirs(os.path.join(vault, "sources"))
        shutil.copyfile(os.path.join(oracle.ROOT, "exograph.toml"), os.path.join(root, "exograph.toml"))
        for key in keys:
            with open(os.path.join(vault, "sources", key + ".md"), "w", encoding="utf-8") as out:
                out.write(arrivals.source(key))
        lines = extra + [QUESTION] + [arrivals.quote(key) for key in keys]
        with open(os.path.join(vault, arrivals.NOTE), "w", encoding="utf-8") as out:
            out.write(arrivals.HEADER + "".join(line + "\n" for line in lines))
        env = {"PATH": os.environ["PATH"], "HOME": work, "GIT_CONFIG_NOSYSTEM": "1"}
        done = subprocess.run([binary, "sync", "--root", root, "--no-fetch"], env=env, cwd=work,
                              capture_output=True, text=True, timeout=briefing.LIMIT)
        if done.returncode != 0:
            raise RuntimeError("exograph sync failed: %s%s" % (done.stdout, done.stderr))
        briefing.CALLER = CALLER
        proc, api = briefing.start(binary, root)
        graph = briefing.pages(api, "graph", vault=arrivals.VAULT)
        reads = {}
        for page in graph:
            for shown in page["vaults"]:
                for folder in shown.get("folders", []):
                    for note in folder["notes"]:
                        reads[note["path"]] = api.call(
                            "read", {"vault": arrivals.VAULT, "note": note["path"], "verbosity": "detailed"})
        review = {kind: briefing.pages(api, "review", kind=kind, limit=200) for kind in ("inference", "drift")}
        return {"graph": graph, "reads": reads, "review": review}
    finally:
        if proc is not None:
            proc.kill()
            proc.wait()
        shutil.rmtree(work, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--binary", default=os.path.join(REPO_ROOT, "rattle", "rust", "target", "debug", "exograph"))
    parser.add_argument("--check", action="store_true", help="compare with turnstile.json and write nothing")
    args = parser.parse_args()
    binary = os.path.abspath(args.binary)
    answers = {
        "vault": arrivals.VAULT,
        "note": arrivals.NOTE,
        "lines": dict({key: arrivals.line_id(key) for key in arrivals.HISTORY},
                      question=oracle.digest(QUESTION[2:].encode())[:12],
                      proposal=oracle.digest(PROPOSAL[2:].encode())[:12]),
        "readings": {name: read(binary, recorded, extra) for name, (recorded, extra) in READINGS.items()},
    }
    if args.check:
        with open(OUT, encoding="utf-8") as kept:
            same = json.load(kept) == answers
        print("turnstile.json %s a new capture" % ("matches" if same else "DIFFERS from"))
        return 0 if same else 1
    with open(OUT, "w", encoding="utf-8") as out:
        json.dump(answers, out, indent=2, sort_keys=True, ensure_ascii=False)
        out.write("\n")
    print("wrote %s" % os.path.relpath(OUT, REPO_ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
