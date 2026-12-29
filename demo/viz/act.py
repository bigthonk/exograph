#!/usr/bin/env python3
"""A scripted MCP session through the tap, for recordings and tests: a stand-in for
Claude Code that makes real tool calls as one chain.

    act.py --root R [--exograph B] [--events DIR] --step 3c
    act.py --root R --as agent:amara-assistant --for person:amara --calls '[{"tool":"search","args":{...}}]'

--step takes a step of demo/scenario/beats.json: its session identity (or each call's)
and its calls, with $line:<key> looked up in <root>/seeded.json and {"$from": [i, "a.b"]}
taken from the result of call i. Prints {"chain", "calls": [{"tool", "ok", "result"}]}
as JSON. The session goes through demo/viz/tap.py, so the viz sees it.
Python standard library only, 3.9 or later.
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
import mcp  # noqa: E402


def dig(obj, path):
    for part in path.split("."):
        if isinstance(obj, list):
            obj = obj[int(part)]
        else:
            obj = obj[part]
    return obj


def resolve(x, seeded, results):
    if isinstance(x, str) and x.startswith("$line:"):
        return (seeded.get(x[6:]) or {}).get("line_id", x)
    if isinstance(x, dict):
        if set(x) == {"$from"}:
            i, path = x["$from"]
            return dig(results[i], path)
        return {k: resolve(v, seeded, results) for k, v in x.items()}
    if isinstance(x, list):
        return [resolve(v, seeded, results) for v in x]
    return x


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--exograph", "--binary", dest="exograph", default=os.environ.get("EXOGRAPH_BINARY") or
                    os.path.join(REPO, "rattle", "rust", "target", "release", "exograph"))
    ap.add_argument("--events", help="event directory; default <root>/viz/events")
    ap.add_argument("--step", help="a step id of demo/scenario/beats.json, e.g. 3c")
    ap.add_argument("--beat3", action="store_true", help="the same as --step 3c")
    ap.add_argument("--beats", default=os.path.join(REPO, "demo", "scenario", "beats.json"))
    ap.add_argument("--as", dest="as_", help="caller identity, with --calls")
    ap.add_argument("--for", dest="for_", action="append", default=[])
    ap.add_argument("--calls", help="a JSON list of {tool, args}")
    ap.add_argument("--no-tap", action="store_true", help="talk to exograph directly (for comparisons)")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    events = a.events or os.path.join(root, "viz", "events")
    seeded = {}
    try:
        seeded = json.load(open(os.path.join(root, "seeded.json"))).get("lines") or {}
    except (OSError, ValueError):
        pass
    if a.beat3:
        a.step = "3c"
    if a.step:
        steps = {s["id"]: s for s in json.load(open(a.beats)).get("steps") or []}
        if a.step not in steps:
            sys.exit("act: no step %s in %s" % (a.step, a.beats))
        w = steps[a.step].get("with") or {}
        sess = w.get("session") or {}
        calls = w.get("calls") or []
        who = sess.get("as") or calls[0].get("as")
        fors = sess.get("for") or calls[0].get("for") or []
    else:
        if not (a.as_ and a.calls):
            sys.exit("act: give --step, or --as and --calls")
        who, fors, calls = a.as_, a.for_, json.loads(a.calls)
    serve = [a.exograph, "serve", "--root", root, "--as", who]
    for f in fors:
        serve += ["--for", f]
    argv = serve if a.no_tap else [sys.executable, os.path.join(HERE, "tap.py"), "--events", events, "--"] + serve
    try:
        c = mcp.Client(argv, timeout=20, name="exograph-viz-act")
    except mcp.ChildError as e:
        print(json.dumps({"chain": fors + [who], "error": {"code": "refused", "message": e.message}}))
        sys.exit(1)
    out, results = [], []
    try:
        for call in calls:
            args = resolve(call.get("args") or {}, seeded, results)
            raw = c.call_raw(call["tool"], args)
            body = raw.get("structuredContent")
            if body is None:
                try:
                    body = json.loads(raw["content"][0]["text"])
                except Exception:
                    body = {}
            results.append(body)
            out.append({"tool": call["tool"], "args": args, "ok": not raw.get("isError"), "result": body})
    finally:
        c.close()
    print(json.dumps({"chain": fors + [who], "calls": out}))


if __name__ == "__main__":
    main()
