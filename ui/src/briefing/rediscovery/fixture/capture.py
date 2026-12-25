#!/usr/bin/env python3
"""Captures what a real server answers for the rediscovery fixture root.

The tests and the example page in this folder run over these answers, so what they assert
is what the server serves. The root is `root/` beside this file: invented notes, with
their stamps typed in, so the answers are the same on every run and no model, network or
key is needed. The server is started as `eval/briefing/capture.py` starts it.

    python3 ui/src/briefing/rediscovery/fixture/capture.py --binary <exograph>
    python3 ui/src/briefing/rediscovery/fixture/capture.py --binary <exograph> --check

The first rewrites `lantern.json` (then run `npx prettier --write` on it), the second
exits 1 when a new capture says otherwise.
"""

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, *[os.pardir] * 5))
OUT = os.path.join(HERE, "lantern.json")
VAULT = "team/lantern"


def briefing():
    """The briefing's own capture script, for its server start and its paging."""
    path = os.path.join(REPO_ROOT, "eval", "briefing", "capture.py")
    spec = importlib.util.spec_from_file_location("briefing_capture", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def capture(binary):
    shared = briefing()
    work = tempfile.mkdtemp(prefix="rediscovery-capture-")
    root = os.path.join(work, "root")
    proc = None
    try:
        shutil.copytree(os.path.join(HERE, "root"), root)
        subprocess.run([binary, "sync", "--root", root, "--no-fetch"], check=True,
                       capture_output=True, timeout=shared.LIMIT)
        proc, api = shared.start(binary, root)
        graph = shared.pages(api, "graph", vault=VAULT)
        reads, lines, links = {}, {}, {}
        for page in graph:
            for vault in page["vaults"]:
                for folder in vault.get("folders", []):
                    for note in folder["notes"]:
                        path = note["path"]
                        reads[path] = api.call(
                            "read", {"vault": VAULT, "note": path, "verbosity": "detailed"})
                        for line in reads[path].get("lines", []):
                            key = "%s\n%s" % (path, line["loc"]["line_id"])
                            # What check.ts asks of one line before it is shown.
                            lines[key] = api.call("read", {
                                "vault": VAULT, "note": path, "lines": line["loc"]["lines"],
                                "verbosity": "detailed"})
                            links[key] = api.call("links", {
                                "vault": VAULT, "note": path, "line_id": line["loc"]["line_id"],
                                "kind": ["relation"], "direction": "out", "limit": 50,
                                "verbosity": "concise"})
        return {
            "about": "Answers of a real server for the root beside this file, as %s. "
                     "Written by capture.py: do not edit." % shared.CALLER,
            "session": api.get("session"),
            "graph": graph,
            "review": {kind: shared.pages(api, "review", kind=kind, limit=200)
                       for kind in ("inference", "drift")},
            "reads": reads,
            "lines": lines,
            "links": links,
        }
    finally:
        if proc:
            proc.kill()
            proc.wait()
        shutil.rmtree(work, ignore_errors=True)


def comparable(answers):
    """The capture without what a new build changes and the notes do not: the version."""
    copy = json.loads(json.dumps(answers))
    copy["session"]["server"]["version"] = ""
    return copy


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", required=True, help="an exograph built with --features ui")
    parser.add_argument("--check", action="store_true", help="compare with the committed capture")
    args = parser.parse_args()
    answers = capture(args.binary)
    if args.check:
        with open(OUT, encoding="utf-8") as f:
            same = comparable(json.load(f)) == comparable(answers)
        print("%s: a new capture against lantern.json" % ("PASS" if same else "FAIL"))
        sys.exit(0 if same else 1)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(answers, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print("wrote lantern.json")


if __name__ == "__main__":
    main()
