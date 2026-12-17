#!/usr/bin/env python3 -I
"""Indexing status of the pushed repositories (as their pusher). Appends a line to logs/index-status.jsonl."""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ph import req, secret
who = sys.argv[1] if len(sys.argv) > 1 else "alice"
c, b = req("GET", "/api/v1/local-repos", token=secret(who + ".jwt"))
now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
rows = {r["name"]: {"state": r.get("state"), "files": r.get("files"), "indexing": r.get("indexing"), "codeGraph": (r.get("indexing") or {}).get("codeGraph")} for r in b["repos"]}
open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "index-status.jsonl"), "a").write(json.dumps({"at": now, "repos": rows}) + "\n")
for n, r in sorted(rows.items()):
    i = r["indexing"] or {}
    print("%-13s %-9s files=%-4s done=%-4s inprog=%-3s queued=%-4s failed=%-3s skipped=%-3s total=%-4s graph=%s" % (
        n, r["state"], r["files"], i.get("completed"), i.get("inProgress"), i.get("queued"), i.get("failed"), i.get("skipped"), i.get("total"), i.get("codeGraph")))
