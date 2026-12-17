#!/usr/bin/env python3
"""Plants eval set 2's organisation (org.json) into Basic Memory 1.0.0, through its own MCP
tools, and builds one Basic Memory home per set of projects an asker may read.

    python3 eval/compare/seed_basic_memory.py <run dir> [--image stage5-basic-memory:1.0.0]

Python standard library only. Docker runs Basic Memory; nothing is installed on the host.

Layout in <run dir>:
  vaults/<project>/   the Markdown notes, one folder per vault, which is how Basic Memory
                      partitions notes locally: a project is a named folder. The project name
                      is the vault id with "/" written "-": org, team-platform,
                      person-bruno, agent-ledger-bot.
  models/             the embedding model cache (bge-small-en-v1.5, fetched once at seeding)
  homes/seed/         the home of the seeding server, which has every project
  homes/<key>/        one home per distinct reach (eval/compare/reach.py): its config and
                      SQLite index list only the projects that reach can read
  bm-homes.json       {reach key: [projects]}; the adapter maps each asking chain to its key
  seed-log.json, seed-summary.json

How each event is written (one MCP session, `basic-memory mcp`; locally Basic Memory has no
identity, so who writes is recorded in the note, not by the server):
  - the note is <vault project>/<note path>, titled as in org.json. The first write is
    `bm_write` with frontmatter `created_by` and `updated_by` set to the writer (the keys the
    Cloud server stamps itself; locally they pass through as written); later writes are
    `bm_edit append` with `updated_by` set to that event's writer.
  - each event is one observation line:
        - [<category>] @effective[<date>,) <text> (by <writer> for <first> via <middle agents>)
    The `@effective` qualifier is Basic Memory's authored valid time (searchable with
    `valid_at`); the parenthesised context is its per-observation place for a source, and
    names the writer and, for a chain, whom it acted for (the same facts the baseline's
    commit carries in its author and `Chain:` trailer).
  - an event that replaces an earlier entry first closes the replaced line's valid time,
    `@effective[<old date>,<new date>)`, with `bm_edit find_replace`, then appends its own
    line. This is Basic Memory's documented way to record a value that changed (bm-search(3),
    "AUTHORED VALID TIME"). The old value stays readable, but nothing says which line replaced
    it beyond the matching dates.
  - read-sets are not recorded: Basic Memory has nowhere to put what a writer had read.
The organisation itself (the same facts as the baseline's organisation.toml) is written by
the harness as one note per person and agent under organisation/ in the org project.
"""
import argparse, hashlib, json, os, shutil, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import reach
from systems import McpStdio

IMAGE = "stage5-basic-memory:1.0.0"
ENV = ["-e", "HOME=/h", "-e", "BASIC_MEMORY_HOME=/h/main", "-e", "BASIC_MEMORY_NO_PROMOS=1",
       "-e", "BASIC_MEMORY_AUTO_UPDATE=false", "-e", "BASIC_MEMORY_SEMANTIC_EMBEDDING_CACHE_DIR=/models"]


def project_of(vault):
    return vault.replace("/", "-")


def reach_key(projects):
    return "r-" + hashlib.sha1(",".join(sorted(projects)).encode()).hexdigest()[:10] if projects else "r-none"


def chain_of(q):
    return [x for x in (q.get("for") or "").split(" > ") if x] + [q["as"]]


def docker_argv(run_dir, name, home, projects, image, network="none", all_rw=False):
    argv = ["docker", "run", "-i", "--rm", "--name", name, "--network", network] + ENV
    argv += ["-v", os.path.join(run_dir, "homes", home) + ":/h", "-v", os.path.join(run_dir, "models") + ":/models"]
    if all_rw:
        argv += ["-v", os.path.join(run_dir, "vaults") + ":/data"]
    else:
        for p in projects:
            argv += ["-v", os.path.join(run_dir, "vaults", p) + ":/data/" + p + ":ro"]
    return argv + [image, "basic-memory", "mcp"]


def context(chain):
    s = "by " + chain[-1]
    if len(chain) > 1:
        s += " for " + chain[0]
        if len(chain) > 2:
            s += " via " + ", ".join(chain[1:-1])
    return s


def roster_notes(model):
    org = model["org"]
    out = []
    for p, d in sorted(org["people"].items()):
        lines = ["- [kind] person", "- [name] %s" % d["name"]] + ["- [team] %s" % t for t in d["teams"]]
        out.append((p, "organisation/people/%s.md" % p, lines))
    for a, d in sorted(org["agents"].items()):
        okind, oname = d["owner"].split(":", 1)
        lines = ["- [kind] AI agent", "- [owner] %s %s (the %s accountable for this agent)" % (okind, oname, okind)]
        lines += ["- [team] %s" % t for t in d["teams"]]
        if sorted(d["ceiling"]) != sorted(reach.KINDS):
            lines.append("- [ceiling] may reach only %s vaults" % " and ".join(d["ceiling"]))
        out.append((a, "organisation/agents/%s.md" % a, lines))
    return out


def seed(run_dir, model, image):
    vaults = sorted(set(e["vault"] for e in model["events"]) | {"org"})
    for v in vaults:
        os.makedirs(os.path.join(run_dir, "vaults", project_of(v)), exist_ok=True)
    os.makedirs(os.path.join(run_dir, "homes", "seed", "main"), exist_ok=True)
    os.makedirs(os.path.join(run_dir, "models"), exist_ok=True)
    t0 = time.time()
    # the seeding server has the network once, to fetch the embedding model
    s = McpStdio(docker_argv(run_dir, "stage5-basic-memory-seed", "seed", [], image, network="bridge", all_rw=True))
    log = []
    try:
        for v in vaults:
            print(s.call("bm_project", {"command": "create", "name": project_of(v), "path": "/data/" + project_of(v)}).splitlines()[0], flush=True)
        for name, path, lines in roster_notes(model):
            s.call("bm_write", {"project": "org", "identifier": path, "title": name, "note_type": "identity",
                                "metadata": {"created_by": "eval-harness", "updated_by": "eval-harness"},
                                "content": "# %s\n\n## Observations\n%s\n" % (name, "\n".join(lines))})
        t1 = time.time()
        lines = {}   # event id -> (project, note, line)
        seen = set()
        for e in model["events"]:
            proj, w = project_of(e["vault"]), e["by"]
            line = "- [%s] @effective[%s,) %s (%s)" % (e["category"], e["date"], e["text"], context(e["chain"]))
            st = time.time()
            if e.get("supersedes"):
                op, on, old = lines[e["supersedes"]]
                assert (op, on) == (proj, e["note"]), e["id"]
                old_date = model_by_id[e["supersedes"]]["date"]
                closed = old.replace("@effective[%s,)" % old_date, "@effective[%s,%s)" % (old_date, e["date"]), 1)
                s.call("bm_edit", {"project": proj, "identifier": e["note"], "command": "find_replace",
                                   "find_text": old, "content": closed, "metadata": {"updated_by": w}})
            if (proj, e["note"]) in seen:
                s.call("bm_edit", {"project": proj, "identifier": e["note"], "command": "append",
                                   "content": line + "\n", "metadata": {"updated_by": w}})
            else:
                s.call("bm_write", {"project": proj, "identifier": e["note"], "title": e["title"],
                                    "metadata": {"created_by": w, "updated_by": w},
                                    "content": "# %s\n\n## Observations\n%s\n" % (e["title"], line)})
                seen.add((proj, e["note"]))
            lines[e["id"]] = (proj, e["note"], line)
            log.append({"event": e["id"], "project": proj, "note": e["note"], "writer": w,
                        "supersedes": e.get("supersedes"), "seconds": round(time.time() - st, 3)})
            print(e["id"], proj, e["note"], flush=True)
        t2 = time.time()
        time.sleep(5)  # let the indexer settle before the server stops
    finally:
        s.close()
    json.dump(log, open(os.path.join(run_dir, "seed-log.json"), "w"), indent=1)
    return {"events": len(log), "setup_seconds": round(t1 - t0, 1), "write_seconds": round(t2 - t1, 1)}


def check_lines(run_dir, model):
    """Every event's line is in its note, once."""
    missing = 0
    for e in model["events"]:
        body = open(os.path.join(run_dir, "vaults", project_of(e["vault"]), e["note"])).read()
        if body.count("@effective[%s," % e["date"]) == 0 or body.count(" %s (" % e["text"]) == 0:
            missing += 1
    return missing


def build_homes(run_dir, model, questions, image):
    """One home per distinct reach of the asking chains, indexing only those projects."""
    homes = {}
    for q in questions:
        projects = sorted(project_of(v) for v in reach.reach(model["org"], chain_of(q)))
        homes[reach_key(projects)] = projects
    t0 = time.time()
    for key, projects in sorted(homes.items()):
        home = os.path.join(run_dir, "homes", key)
        if os.path.exists(home):
            shutil.rmtree(home)
        os.makedirs(os.path.join(home, "main"))
        s = McpStdio(docker_argv(run_dir, "stage5-basic-memory-home", key, projects, image))
        try:
            for p in projects:
                s.call("bm_project", {"command": "create", "name": p, "path": "/data/" + p})
            if projects:  # wait until the index answers
                for _ in range(60):
                    if "No results" not in s.call("bm_search", {"query": "the", "mode": "text", "all_projects": True}):
                        break
                    time.sleep(1)
            time.sleep(3)
        finally:
            s.close()
        if projects:  # drop the empty default project "main" (BASIC_MEMORY_HOME) from the list
            path = os.path.join(home, ".basic-memory", "config.json")
            c = json.load(open(path))
            c["projects"].pop("main", None)
            c["default_project"] = "org" if "org" in projects else projects[0]
            json.dump(c, open(path, "w"), indent=2)
        print("home", key, projects, flush=True)
    json.dump(homes, open(os.path.join(run_dir, "bm-homes.json"), "w"), indent=1)
    return round(time.time() - t0, 1)


model_by_id = {}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("run_dir")
    ap.add_argument("--image", default=IMAGE)
    ap.add_argument("--homes-only", action="store_true", help="skip seeding; rebuild the per-reach homes")
    a = ap.parse_args()
    run_dir = os.path.abspath(a.run_dir)
    model = json.load(open(os.path.join(run_dir, "org.json")))
    model_by_id.update((e["id"], e) for e in model["events"])
    questions = json.load(open(os.path.join(run_dir, "questions.json")))["questions"]
    summary = {}
    if not a.homes_only:
        if os.path.exists(os.path.join(run_dir, "vaults")):
            raise SystemExit("vaults/ exists; delete vaults/ and homes/ to seed again")
        summary = seed(run_dir, model, a.image)
        summary["events_missing_after_seed"] = check_lines(run_dir, model)
    summary["homes_seconds"] = build_homes(run_dir, model, questions, a.image)
    json.dump(summary, open(os.path.join(run_dir, "seed-summary.json" if not a.homes_only else "homes-summary.json"), "w"), indent=1)
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
