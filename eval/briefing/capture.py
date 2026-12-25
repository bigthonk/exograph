#!/usr/bin/env python3
"""Captures what a real server answers for the briefing's fixture root.

The briefing's tests in `ui/src/briefing/` run over these answers, so that what they
assert is what the server serves and not a shape somebody typed. The root is `root/`
beside this file: invented notes, with their stamps typed in, so the answers are the
same on every run and no model, network or key is needed.

    cargo build --locked --bin exograph
    python3 eval/briefing/capture.py            # rewrites ui/src/briefing/fixture/harbor.json
    python3 eval/briefing/capture.py --check    # exits 1 when a new capture says otherwise

`--binary` names another build. After a rewrite, format the file with
`(cd ui && npx prettier --write src/briefing/fixture/harbor.json)`.
"""

import argparse
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
OUT = os.path.join(REPO_ROOT, "ui", "src", "briefing", "fixture", "harbor.json")
CALLER = "person:alice"
LIMIT = 120     # seconds for the sync or for the server to start: each takes about one
LINK = re.compile(r"(http://127\.0\.0\.1:\d+)/#token=(\S+)")


class Api:
    def __init__(self, base, token):
        self.base, self.token = base, token

    def ask(self, request):
        request.add_header("Authorization", "Bearer " + self.token)
        try:
            with urllib.request.urlopen(request, timeout=LIMIT) as answer:
                return json.load(answer)
        except urllib.error.HTTPError as error:
            raise RuntimeError("%s answered %d: %s" % (
                request.full_url.replace(self.base, ""), error.code, error.read().decode())) from error

    def get(self, route, **query):
        tail = "?" + urllib.parse.urlencode(query) if query else ""
        return self.ask(urllib.request.Request("%s/api/%s%s" % (self.base, route, tail)))

    def call(self, tool, args):
        return self.ask(urllib.request.Request(
            "%s/api/%s" % (self.base, tool), data=json.dumps(args).encode(),
            headers={"Content-Type": "application/json"}))


def start(binary, root):
    """`exograph ui` on a free port; the link it prints holds the token of this run."""
    proc = subprocess.Popen([binary, "ui", "--root", root, "--as", CALLER, "--port", "0"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    # A thread reads what the server prints, to its end: the wait for the link is then
    # bounded whatever the server does, and the server never blocks on a full pipe.
    lines = queue.Queue()

    def drain():
        for line in proc.stderr:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=drain, daemon=True).start()
    deadline = time.time() + LIMIT
    seen = []
    while True:
        try:
            line = lines.get(timeout=max(0.0, deadline - time.time()))
        except queue.Empty:
            break
        if line is None:
            break
        seen.append(line)
        link = LINK.search(line)
        if link:
            return proc, Api(link.group(1), link.group(2))
    proc.kill()
    proc.wait()
    raise RuntimeError("exograph ui printed no link: %s" % "".join(seen))


def pages(api, route, **query):
    """Every page of a read route, as the list of its answers."""
    out, cursor = [], None
    while True:
        page = api.get(route, **dict(query, **({"cursor": cursor} if cursor else {})))
        out.append(page)
        if not page.get("more"):
            return out
        cursor = page["cursor"]


def capture(binary):
    work = tempfile.mkdtemp(prefix="briefing-capture-")
    root = os.path.join(work, "root")
    proc = None
    try:
        shutil.copytree(os.path.join(HERE, "root"), root)
        done = subprocess.run([binary, "sync", "--root", root, "--no-fetch"],
                              capture_output=True, text=True, timeout=LIMIT)
        if done.returncode != 0:
            raise RuntimeError("exograph sync failed: %s%s" % (done.stdout, done.stderr))
        proc, api = start(binary, root)
        session = api.get("session")
        overview = api.get("graph")
        vaults, folders, reads = {}, {}, {}
        for entry in overview["vaults"]:
            vault = entry["id"]
            listed = pages(api, "graph", vault=vault)
            vaults[vault] = listed
            # A project can be one folder: what the server answers for each, as asked.
            folders[vault] = {}
            for page in listed:
                for shown in page["vaults"]:
                    for folder in shown.get("folder_index", []):
                        if folder["path"] and folder["path"] not in folders[vault]:
                            folders[vault][folder["path"]] = pages(
                                api, "graph", vault=vault, folder=folder["path"])
            for page in listed:
                for shown in page["vaults"]:
                    for folder in shown.get("folders", []):
                        for note in folder["notes"]:
                            reads["%s\n%s" % (vault, note["path"])] = api.call(
                                "read", {"vault": vault, "note": note["path"], "verbosity": "detailed"})
        review = {kind: pages(api, "review", kind=kind, limit=200) for kind in ("inference", "drift")}
        # The root's notes are typed by hand, so no agent's write is in the log.
        activity = pages(api, "activity", limit=100)
        return {
            "about": "Answers of a real server for eval/briefing/root, as %s. "
                     "Written by eval/briefing/capture.py: do not edit." % CALLER,
            "session": session,
            "overview": overview,
            "vaults": vaults,
            "folders": folders,
            "reads": reads,
            "review": review,
            "activity": activity,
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
    parser.add_argument("--binary", default=os.path.join(REPO_ROOT, "target", "debug", "exograph"))
    parser.add_argument("--check", action="store_true", help="compare with the committed capture")
    args = parser.parse_args()
    if not os.path.exists(args.binary):
        sys.exit("no binary at %s: build one, or name it with --binary" % args.binary)
    answers = capture(args.binary)
    if args.check:
        with open(OUT, encoding="utf-8") as f:
            committed = json.load(f)
        if comparable(committed) != comparable(answers):
            print("FAIL: a new capture differs from %s" % os.path.relpath(OUT, REPO_ROOT))
            sys.exit(1)
        print("PASS: a new capture says the same as %s" % os.path.relpath(OUT, REPO_ROOT))
        return
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(answers, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print("wrote %s" % os.path.relpath(OUT, REPO_ROOT))


if __name__ == "__main__":
    main()
