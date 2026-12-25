#!/usr/bin/env python3
"""Plants the generated organisation (orggen.py) into the baseline workspace and,
optionally, an Exograph root.

    python3 eval/compare/seed2.py <run dir> <corpus dir> [--exograph <binary> (--v2 | --v3)]

<run dir> holds org.json from orggen.py. Python standard library only, 3.9.

Baseline: <run dir>/workspace/
  repos/<name>        links to the corpus checkouts
  notes/              a git repository. Each event is one commit, authored and committed
                      by its writer (the last identity of the chain) on the event's date.
                      A note sits at notes/<vault>/<note>, so it is visible which vault it
                      was in, but a folder has no access control: every vault is readable.
                      A line holds only what the writer wrote: "- [category] text", no
                      date and no signature. A write that replaces an earlier entry edits
                      that line in place, so the old value survives only in git history;
                      any other write appends a line. Every commit message carries a
                      `Chain:` trailer naming the identity the write was for and each agent
                      that acted (`person:bruno`, or `person:amara > agent:amara-assistant`),
                      as a git workflow would carry co-authors. What the writer had read is not
                      recorded: a folder has nowhere to put it.
  organisation.toml   the people, teams and agents with their owners and kinds: the same
                      facts Exograph is configured with, so neither side has to guess who
                      is an AI agent or who answers for one.

Exograph, `--v2`: written to contract version 2 (docs/CONTRACT.md section 7), which the
server implements (frozen on 2026-12-05). What it does:
  - exograph.toml schema 2: `organisation`, `[people.<name>] teams`, `[agents.<name>]`
    with `kind`, `owner`, `teams` and `ceiling` (only when not all four kinds), and the
    `[[repo]]` tables of contract section 1. No `[vault]` table: vaults live under
    <root>/vaults/.
  - one session per event: `exograph serve --root <root> --as <kind>:<last identity>`,
    plus `--for <kind>:<identity>` once for each earlier identity of the chain, in chain
    order (the flag repeats; see `exograph --help`).
  - `read {vault, note}` for each note of the event's read-set, in that session, before
    the write, so the server records the read-set itself;
  - `read {vault, note, verbosity: "detailed"}` for the target note's checksum, then
    `note_append {vault, note, expected_checksum | title, observations: [{category, text,
    provenance: "stated", date, effective_from, unsourced}]}` with `date` and
    `effective_from` the event's date;
  - `supersedes` as a pointer (contract 4.4): the replacing line is written with category
    `supersedes` and its text ends with `[[<note title>#^<line id>]]`, where the line id
    is `written[0].line_id` from the AppendResult of the replaced event. The replacing
    line therefore loses its own category (fact, decision, ...); 4.4 gives pointer
    semantics only to `endorsed`, `supersedes` and `contradiction` lines. Stores seeded
    before decision 70 hold `[superseded]` lines instead, which the server reads the same.

Exograph, `--v3` (eval set 3, orggen3.py): as `--v2`, but the organisation changes
over the three years. Before each event, exograph.toml is rewritten when the config in
force on the event's day differs from the last one written (people who have not joined
yet, or have left, have no `[people]` table; their agents stay listed with their owner,
which contract 7.1 reads as an owner who left). Each session is a new `exograph serve`,
so each event is written under the config of its day. At the end the file holds the
config at the end of the period. A withdrawal (`retracts`) is written like any other
replacement: a `supersedes` pointer line whose text says the value is withdrawn, since
the contract has no withdrawal kind. Credentials are not used (decision D10 c defers the
revoked-credential questions). The baseline also gets `organisation-history.toml`: every
join and departure with its date, and what became of the departed owner's agents.
"""
import argparse, json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gitenv  # noqa: F401 (git without the user's variables and configuration)
from systems import McpStdio

EMAIL = "%s@larkspur.example"


def roster_toml(model):
    org = model["org"]
    out = ['# The organisation behind the notes: the same people, teams and agents Exograph is',
           '# configured with (exograph.toml). Written by the eval harness, not by a writer.',
           'organisation = "%s"' % model["organisation"]]
    for p, d in sorted(org["people"].items()):
        out += ['', '[people.%s]' % p, 'name = "%s"' % d["name"], 'kind = "human"',
                'teams = %s' % json.dumps(d["teams"])]
    for a, d in sorted(org["agents"].items()):
        out += ['', '[agents.%s]' % a, 'kind = "%s"' % d["kind"], 'owner = "%s"' % d["owner"],
                'teams = %s' % json.dumps(d["teams"])]
        if sorted(d["ceiling"]) != sorted(["org", "team", "person", "agent"]):
            out.append('ceiling = %s' % json.dumps(d["ceiling"]))
    return "\n".join(out) + "\n"


def history_toml(model):
    """Set 3: who joined and who left, and when, so the baseline knows what Exograph's
    config history knows."""
    org = model["org"]
    out = ['# Changes to the organisation over the period, in date order. A person who left has',
           '# no [people] table in organisation.toml from that day. Written by the eval harness.']
    for h in model["config_history"]:
        p = h.get("join") or h.get("leave")
        out += ['', '[[change]]', 'date = "%s"' % h["date"], '%s = "%s"' % ("joined" if "join" in h else "left", p),
                'name = "%s"' % model["people_all"][p]["name"], 'teams = %s' % json.dumps(model["people_all"][p]["teams"])]
        if "leave" in h:
            for a, d in sorted(org["agents"].items()):
                if d["owner"] == "person:" + p:
                    out.append('agent.%s = "%s"' % (a, ("passed to team:" + d["teams"][0]) if d["teams"] else
                                                    "suspended: no team, no owner until one is named"))
    return "\n".join(out) + "\n"


def org_on(model, day):
    """Set 3: the config in force on a day (orggen3.org_on)."""
    people = dict((p, {"name": x["name"], "teams": x["teams"]}) for p, x in sorted(model["people_all"].items())
                  if (x["joined"] is None or x["joined"] <= day) and (x["left"] is None or day < x["left"]))
    return dict(model, org={"people": people, "agents": model["org"]["agents"]})


def git(cwd, *args, **kw):
    return subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"] + list(args),
                          cwd=cwd, check=True, capture_output=True, text=True, **kw).stdout


def seed_baseline(run_dir, corpus, model):
    ws = os.path.join(run_dir, "workspace")
    notes = os.path.join(ws, "notes")
    if os.path.exists(os.path.join(notes, ".git")):
        print("baseline: %s already seeded; delete it to seed again" % notes)
        return
    os.makedirs(os.path.join(ws, "repos"), exist_ok=True)
    for r in sorted(os.listdir(corpus)):
        link = os.path.join(ws, "repos", r)
        if not os.path.lexists(link):
            os.symlink(os.path.join(corpus, r), link)
    open(os.path.join(ws, "organisation.toml"), "w").write(roster_toml(model))
    if model.get("config_history"):
        open(os.path.join(ws, "organisation-history.toml"), "w").write(history_toml(model))
    os.makedirs(notes)
    git(notes, "-c", "init.defaultBranch=main", "init", "-q")
    lines = {}       # (vault, note) -> [[event id, line]]
    per_day = {}
    for e in model["events"]:
        key = (e["vault"], e["note"])
        rel = os.path.join(e["vault"], e["note"])
        body = lines.setdefault(key, [])
        line = "- [%s] %s" % (e["category"], e["text"])
        if e.get("supersedes"):
            pos = [i for i, (eid, _) in enumerate(body) if eid == e["supersedes"]]
            assert len(pos) == 1, e
            body[pos[0]] = [e["id"], line]
        else:
            body.append([e["id"], line])
        path = os.path.join(notes, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write("# %s\n\n" % e["title"] + "".join(l + "\n" for _, l in body))
        n = per_day.get(e["date"], 0)
        per_day[e["date"]] = n + 1
        when = "%sT%02d:%02d:00+0000" % (e["date"], 9 + n // 60, n % 60)
        msg = "Update %s\n\nChain: %s" % (rel, " > ".join(ident(model, x) for x in e["chain"]))
        env = dict(os.environ, GIT_AUTHOR_NAME=e["by"], GIT_AUTHOR_EMAIL=EMAIL % e["by"], GIT_AUTHOR_DATE=when,
                   GIT_COMMITTER_NAME=e["by"], GIT_COMMITTER_EMAIL=EMAIL % e["by"], GIT_COMMITTER_DATE=when)
        git(notes, "add", rel, env=env)
        git(notes, "commit", "-q", "-m", msg, env=env)
    print("baseline: %d commits in %s" % (len(model["events"]), notes))


def ident(model, name):
    # A person who left is absent from the final roster but still wrote as
    # a person. Both the Git trailer and the server arguments use this name.
    people = model.get("people_all", model["org"]["people"])
    return ("person:" if name in people else "agent:") + name


def repo_tables(corpus):
    cfg = []
    for r in sorted(os.listdir(corpus)):
        origin = subprocess.run(["git", "-C", os.path.join(corpus, r), "remote", "get-url", "origin"],
                                capture_output=True, text=True, check=True).stdout.strip()
        rid = "github.com/" + origin.split("github.com/")[1].rstrip("/")
        if rid.endswith(".git"):
            rid = rid[:-4]
        cfg += ['', '[[repo]]', 'url = "file://%s"' % os.path.join(corpus, r), 'id = "%s"' % rid, 'refs = ["HEAD"]']
    return cfg


def exograph_config(model, corpus):
    org = model["org"]
    cfg = ['schema = 2', 'organisation = "%s"' % model["organisation"]]
    for p, d in sorted(org["people"].items()):
        cfg += ['', '[people.%s]' % p]
        if d["teams"]:
            cfg.append('teams = %s' % json.dumps(d["teams"]))
    for a, d in sorted(org["agents"].items()):
        cfg += ['', '[agents.%s]' % a, 'kind = "%s"' % d["kind"], 'owner = "%s"' % d["owner"]]
        if d["teams"]:
            cfg.append('teams = %s' % json.dumps(d["teams"]))
        if sorted(d["ceiling"]) != sorted(["org", "team", "person", "agent"]):
            cfg.append('ceiling = %s' % json.dumps(d["ceiling"]))
    cfg += repo_tables(corpus)
    return "\n".join(cfg) + "\n"


def serve_argv(binary, root, model, chain):
    argv = [binary, "serve", "--root", root, "--as", ident(model, chain[-1])]
    for x in chain[:-1]:
        argv += ["--for", ident(model, x)]
    return argv


def seed_exograph(run_dir, corpus, model, binary, v3=False):
    root = os.path.join(run_dir, "exo-root-v2")  # set 3: its own run dir
    if os.path.exists(os.path.join(root, "exograph.toml")):
        print("exograph: %s already seeded; delete it to seed again" % root)
        return
    os.makedirs(root, exist_ok=True)
    open(os.path.join(root, "exograph.toml"), "w").write(exograph_config(model, corpus))
    subprocess.run([binary, "sync", "--root", root], check=True, stdout=subprocess.DEVNULL)
    line_ids = {}
    written = None
    for e in model["events"]:
        if v3:
            cfg = exograph_config(org_on(model, e["date"]), corpus)
            if cfg != written:
                open(os.path.join(root, "exograph.toml"), "w").write(cfg)
                written = cfg
        where = {"vault": e["vault"], "note": e["note"]}
        s = McpStdio(serve_argv(binary, root, model, e["chain"]))
        try:
            for r in e.get("read", []):
                s.call("read", {"vault": r["vault"], "note": r["note"]})
            checksum = None
            try:
                checksum = json.loads(s.call("read", dict(where, verbosity="detailed")))["loc"]["checksum"]
            except RuntimeError:
                pass  # the note does not exist yet
            obs = {"category": e["category"], "text": e["text"], "provenance": "stated", "date": e["date"],
                   "effective_from": e["date"], "unsourced": "planted by eval/compare/seed2.py"}
            if e.get("supersedes"):
                obs["category"] = "supersedes"
                obs["text"] = "%s [[%s#^%s]]" % (e["text"], e["title"], line_ids[e["supersedes"]])
            args = dict(where, observations=[obs])
            if checksum:
                args["expected_checksum"] = checksum
            else:
                args["title"] = e["title"]
            got = json.loads(s.call("note_append", args))
            line_ids[e["id"]] = got["written"][0]["line_id"]
            print(e["id"], " > ".join(e["chain"]), e["vault"], e["note"], got.get("write_id", ""), flush=True)
        finally:
            s.close()
    if v3:
        open(os.path.join(root, "exograph.toml"), "w").write(exograph_config(model, corpus))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("run_dir")
    ap.add_argument("corpus")
    ap.add_argument("--exograph", help="the exograph binary; without it only the baseline is seeded")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--v2", action="store_true", help="contract version 2: vaults, --as and --for")
    g.add_argument("--v3", action="store_true", help="eval set 3: as --v2, with the config of each event's day")
    a = ap.parse_args()
    run_dir, corpus = os.path.abspath(a.run_dir), os.path.abspath(a.corpus)
    model = json.load(open(os.path.join(run_dir, "org.json")))
    seed_baseline(run_dir, corpus, model)
    if a.exograph:
        if not (a.v2 or a.v3):
            ap.error("--exograph needs --v2 or --v3")
        seed_exograph(run_dir, corpus, model, os.path.abspath(a.exograph), a.v3)


if __name__ == "__main__":
    main()
