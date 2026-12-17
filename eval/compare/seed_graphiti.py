#!/usr/bin/env python3
"""Seed Graphiti (reference MCP server, see system_graphiti.py) with set 2's 529 events.

    python3 eval/compare/seed_graphiti.py <run dir>     # stack from <run dir>/up.sh running

Each event becomes one episode, written through the server's own `add_memory` tool, in event
order:
  name                the note title
  episode_body        the event text
  source              text
  source_description  "<category> note <note> (<vault>); written by <writer>[; on behalf of
                      <first of chain>; chain <a > b > c>]"
  reference_time      the event's date, 09:00 UTC plus one minute per earlier event that day
                      (Graphiti's valid time: when the fact became true)
  group_id            the vault: org, team-<t>, person-<p>, agent-<a>
Graphiti decides contradictions itself (its LLM invalidates superseded facts); the events'
explicit `supersedes` links, read-sets and the writer's kind are not sent.

add_memory only queues the episode (one worker per group, in order); this script then polls
FalkorDB for Episodic nodes until every event is stored, resubmits any that were lost to an
error once, and writes <run dir>/seed-log.json and seed-summary.json.
"""
import json, os, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from system_graphiti import McpHttp, group_of

URL = "http://127.0.0.1:18890/mcp"
DB = "stage5-graphiti-falkordb"


def describe(e):
    s = "%s note %s (%s); written by %s" % (e["category"], e["note"], e["vault"], e["by"])
    if len(e["chain"]) > 1:
        s += "; on behalf of %s; chain %s" % (e["chain"][0], " > ".join(e["chain"]))
    return s


def ref_times(events):
    per_day, out = {}, {}
    for e in events:
        n = per_day.get(e["date"], 0); per_day[e["date"]] = n + 1
        out[e["id"]] = "%sT%02d:%02d:00Z" % (e["date"], 9 + n // 60, n % 60)
    return out


def minute(t):
    """YYYYMMDDHHMM of an ISO-ish timestamp, whatever its separators."""
    return "".join(ch for ch in t if ch.isdigit())[:12]


def stored(groups):
    """(group, content, valid_at[:16]) of every Episodic node, read from FalkorDB."""
    got = set()
    for g in groups:
        r = subprocess.run(["docker", "exec", DB, "redis-cli", "--raw", "GRAPH.QUERY", g,
                            "MATCH (e:Episodic) RETURN e.content, toString(e.valid_at)"],
                           capture_output=True, text=True)
        lines = r.stdout.splitlines()
        # --raw output: header line(s), then content/valid_at pairs, then statistics lines
        vals = [l for l in lines if l and not l.startswith(("Cached execution", "Query internal execution", "Graph version"))]
        if len(vals) >= 2 and vals[0] == "e.content":
            body = vals[2:]
            for i in range(0, len(body) - 1, 2):
                got.add((g, body[i], minute(body[i + 1])))
    return got


def main():
    run_dir = os.path.abspath(sys.argv[1])
    events = json.load(open(os.path.join(run_dir, "org.json")))["events"]
    refs = ref_times(events)
    groups = sorted(set(group_of(e["vault"]) for e in events))
    want = {e["id"]: (group_of(e["vault"]), e["text"], minute(refs[e["id"]])) for e in events}
    mcp = McpHttp(URL)
    log, t0 = {}, time.time()

    def submit(e):
        r = mcp.call("add_memory", {"name": e["title"], "episode_body": e["text"], "group_id": group_of(e["vault"]),
                                    "source": "text", "source_description": describe(e), "reference_time": refs[e["id"]]})
        log.setdefault(e["id"], []).append({"submitted": round(time.time() - t0, 1), "reply": r[:200]})

    for e in events:
        submit(e)
    print("queued %d episodes in %.1f s" % (len(events), time.time() - t0), flush=True)

    resubmitted, last, last_change = set(), -1, time.time()
    while True:
        time.sleep(60)
        have = stored(groups)
        done = {i for i, k in want.items() if k in have}
        print("%6.0f s  stored %d/%d" % (time.time() - t0, len(done), len(events)), flush=True)
        if len(done) == len(events):
            break
        if len(done) != last:
            last, last_change = len(done), time.time()
        elif time.time() - last_change > 600:  # nothing new for 10 minutes: queues are idle
            missing = [e for e in events if e["id"] not in done and e["id"] not in resubmitted]
            if not missing:
                print("giving up: %d never stored" % (len(events) - len(done)), flush=True)
                break
            print("resubmitting %d: %s" % (len(missing), " ".join(e["id"] for e in missing)), flush=True)
            for e in missing:
                submit(e); resubmitted.add(e["id"])
            last_change = time.time()
    total = time.time() - t0
    missing = sorted(set(want) - done)
    json.dump(log, open(os.path.join(run_dir, "seed-log.json"), "w"), indent=1)
    summary = {"events": len(events), "stored": len(done), "missing": missing, "resubmitted": sorted(resubmitted),
               "seconds": round(total, 1)}
    json.dump(summary, open(os.path.join(run_dir, "seed-summary.json"), "w"), indent=1)
    print(json.dumps(summary), flush=True)
    mcp.close()


if __name__ == "__main__":
    main()
