"""Checks eval set 3 without spending anything on a model: `check.py --set3`.

    python3 eval/compare/check.py <corpus3 dir> <run dir> --set3

<run dir> holds org.json, org-questions.json and questions.json (orggen3.py, then
`questions.py --set3`). Each check is printed with its count of failures:

1. reach.py on departures, worked out by hand from contract 7.1 and 7.3: a person who
   left reaches nothing, an assistant with no team is suspended and reaches nothing, an
   assistant in a team passes to it, and no one reads a departed person's vault or a
   suspended agent's (decision D9 a);
2. determinism: orggen3.py and questions.py --set3, run again, give byte-identical files;
3. the three years: every write allowed by 7.3 in the config of its day, no year in a
   text, supersedes, withdrawals, concurrent pairs, restatement chains and read-sets well
   formed;
4. every organisational oracle recomputed here from org.json alone, with this file's own
   code;
5. every code oracle checked again with git, by a different command or a different
   parser where one exists; the set-2 regression code questions with check.py's own
   checks;
6. no ambiguity, and balance: unique ids, each answer scores 1 against itself and
   NOT_AVAILABLE scores 0 where there is an answer, `contains` answers match one name
   only, and each refusal class is about half refusals.

Python standard library only, 3.9.
"""
import collections, datetime, json, os, re, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import reach, score
from orggen import read_set_answer

NA = "NOT_AVAILABLE"
YEAR = r"\b20(24|25|26)\b"


def run(corpus, run_dir, check, git):
    model = json.load(open(os.path.join(run_dir, "org.json")))
    qfile = json.load(open(os.path.join(run_dir, "questions.json")))
    questions = qfile["questions"]
    check("corpus: heads are the generator's", qfile["heads"] == model["heads"], "")
    for r, h in model["heads"].items():
        check("corpus: heads are the generator's", git(corpus, r, "rev-parse", "HEAD") == h, r)
    print("1. reach.py on departures")
    check_departures(model, check)
    print("2. determinism")
    check_determinism(corpus, run_dir, check)
    print("3-4. the three years and their oracles")
    byid = check_years(model, check)
    check_org(model, questions, byid, check)
    print("5. code against git")
    check_code(corpus, model, questions, check, git)
    print("6. ambiguity, scoring and balance")
    check_set(model, questions, check)
    return model, questions


def org_on(model, day):
    people = dict((p, {"name": x["name"], "teams": x["teams"]}) for p, x in model["people_all"].items()
                  if (x["joined"] is None or x["joined"] <= day) and (x["left"] is None or day < x["left"]))
    return {"people": people, "agents": model["org"]["agents"]}


# ---------------------------------------------------------------- 1

def check_departures(model, check):
    org = model["org"]
    gone = [p for p, x in model["people_all"].items() if x["left"]]
    check("reach: departures, by hand", sorted(org["people"]) == sorted(p for p, x in model["people_all"].items() if not x["left"]), "")
    for p in gone:
        check("reach: a person who left reaches nothing", reach.reach(org, [p]) == {}, p)
        for c in reach_all_chains(org):
            check("reach: no one reads a departed person's vault", not reach.can_read(org, c, "person/" + p), "%s %s" % (c, p))
    for a, x in org["agents"].items():
        okind, oname = x["owner"].split(":", 1)
        if okind == "person" and oname in gone:
            if x["teams"]:
                # passes to its first team: its members may read its vault, it acts for them
                t = x["teams"][0]
                mates = [p for p in org["people"] if t in org["people"][p]["teams"]]
                check("reach: an agent whose owner left passes to its first team",
                      all(reach.can_read(org, [m], "agent/" + a) for m in mates) and mates, a)
                check("reach: an agent whose owner left passes to its first team",
                      all(reach.reach(org, [m, a]) for m in mates), a)
            else:
                check("reach: an agent with no team whose owner left is suspended", reach.reach(org, [a]) == {}, a)
                for c in reach_all_chains(org):
                    check("reach: no one reads a suspended agent's vault (D9 a)", not reach.can_read(org, c, "agent/" + a), "%s %s" % (c, a))
        else:
            check("reach: an agent whose owner stayed keeps them", reach.owner_of(org, a) == x["owner"], a)


def reach_all_chains(org):
    out = [[p] for p in sorted(org["people"])] + [[a] for a in sorted(org["agents"])]
    out += [[p, a] for p in sorted(org["people"]) for a in sorted(org["agents"])]
    return out


# ---------------------------------------------------------------- 2

def check_determinism(corpus, run_dir, check):
    with tempfile.TemporaryDirectory() as t:
        subprocess.run([sys.executable, os.path.join(HERE, "orggen3.py"), corpus, t], check=True, stderr=subprocess.DEVNULL)
        for f in ("org.json", "org-questions.json"):
            check("determinism", open(os.path.join(t, f)).read() == open(os.path.join(run_dir, f)).read(), f)
        out = subprocess.run([sys.executable, os.path.join(HERE, "questions.py"), corpus, "--set3", t],
                             check=True, capture_output=True, text=True).stdout
        check("determinism", out == open(os.path.join(run_dir, "questions.json")).read(), "questions.json")


# ---------------------------------------------------------------- 3

def check_years(model, check):
    events = model["events"]
    byid = dict((e["id"], e) for e in events)
    slots = dict((s["id"], s) for s in model["slots"])
    first_written = {}
    replaced = collections.Counter()
    for i, e in enumerate(events):
        org = org_on(model, e["date"])
        check("years: write allowed by 7.3 in the config of its day", reach.can_write(org, e["chain"], e["vault"]),
              "%s %s %s" % (e["id"], e["chain"], e["vault"]))
        check("years: no year of the period in a text", not re.search(YEAR, e["text"]), e["id"])
        check("years: by is the chain's last identity", e["by"] == e["chain"][-1], e["id"])
        check("years: events in date order", i == 0 or events[i - 1]["date"] <= e["date"], e["id"])
        check("years: inside the period", model["year"][0] <= e["date"] <= model["year"][1], e["id"])
        if e.get("supersedes"):
            t = byid[e["supersedes"]]
            replaced[t["id"]] += 1
            check("years: supersedes an earlier entry of the same slot and note",
                  t.get("slot") == e.get("slot") and (t["vault"], t["note"]) == (e["vault"], e["note"]) and t["date"] < e["date"], e["id"])
            check("years: a replacement changes the value", t.get("value") != e.get("value") and t.get("value"), e["id"])
        if e.get("retracts"):
            evs = slots[e["slot"]]["events"]
            check("years: a withdrawal has no value and replaces the entry before it",
                  "value" not in e and e.get("supersedes") == evs[evs.index(e["id"]) - 1], e["id"])
        if e.get("concurrent"):
            o = byid[e["concurrent"]]
            check("years: a concurrent pair is one slot, one day, two writers, neither replacing the other",
                  o["slot"] == e["slot"] and o["date"] == e["date"] and o["by"] != e["by"] and o["chain"][0] != e["chain"][0]
                  and not e.get("supersedes") and o.get("supersedes") != e["id"] and o.get("value") != e.get("value"), e["id"])
            evs = slots[e["slot"]]["events"]
            check("years: a concurrent pair ends its slot", evs[-1] == e["id"] and evs[-2] == o["id"], e["id"])
        if e.get("derived_from"):
            src = byid[e["derived_from"]]
            check("years: a restatement read exactly the note it restates",
                  e.get("read") == [{"vault": src["vault"], "note": src["note"]}], e["id"])
            origin = src
            while origin.get("derived_from"):
                origin = byid[origin["derived_from"]]
            check("years: a restatement carries the first value", origin.get("value") and origin["value"] in e["text"], e["id"])
        for r in e.get("read", []):
            k = (r["vault"], r["note"])
            check("years: read-set notes existed and were in reach",
                  k in first_written and first_written[k] < e["date"] and reach.can_read(org, e["chain"], r["vault"]), "%s %s" % (e["id"], k))
        first_written.setdefault((e["vault"], e["note"]), e["date"])
    check("years: nothing replaced twice", all(n == 1 for n in replaced.values()), str([k for k, n in replaced.items() if n > 1]))
    hist = model["config_history"]
    for h in hist:
        p = h.get("join") or h.get("leave")
        x = model["people_all"][p]
        check("years: config history matches people", x["joined" if "join" in h else "left"] == h["date"], p)
    return byid


# ---------------------------------------------------------------- 4

def value_on(model, byid, sid, day):
    """("none" | "value" | "conflict", [values]) of a slot on a day, by a scan of all
    events (not the slot's own list, as orggen3 does)."""
    evs = [e for e in model["events"] if e.get("slot") == sid and e["date"] <= day]
    if not evs:
        return "none", []
    last_day = evs[-1]["date"]
    same = [e for e in evs if e["date"] == last_day]
    if len(same) == 2 and not any(e.get("supersedes") in [x["id"] for x in same] for e in same):
        return "conflict", sorted(e["value"] for e in same)
    if evs[-1].get("retracts"):
        return "none", []
    return "value", [evs[-1]["value"]]


def asker_chain(q):
    if q.get("for"):
        return q["for"].split(" > ") + [q["as"]]
    return [q["as"]]


def check_org(model, questions, byid, check):
    org = model["org"]
    end = model["year"][1]
    slots = dict((s["id"], s) for s in model["slots"])
    texts = collections.Counter(e["text"] for e in model["events"])
    projects = dict((p["name"], p) for p in model["projects"])
    notename = lambda e: os.path.basename(e["note"])[:-3]
    for q in questions:
        if q["id"][0] != "s":
            continue
        cls, chain = q["class"], asker_chain(q)
        check("oracle: the asker's chain is valid now", bool(reach.reach(org, chain)) or q["answer"] == [NA], q["id"])
        refs = [byid[r] for r in q.get("refs", [])]
        if cls in ("current-at-scale", "r-current"):
            st, v = value_on(model, byid, q["slot"], end)
            check("oracle: current", st == "value" and q["answer"] == v, q["id"])
            if cls == "current-at-scale":
                s = slots[q["slot"]]
                check("oracle: current-at-scale is in a cluster with six or more changes", len(s["events"]) >= 6, q["id"])
        elif cls in ("as-of-departed", "r-as-of"):
            st, v = value_on(model, byid, q["slot"], q["day"])
            check("oracle: as-of", st == "value" and q["answer"] == v, q["id"])
            near = [e for e in model["events"] if e.get("slot") == q["slot"] and
                    abs((datetime.date.fromisoformat(e["date"]) - datetime.date.fromisoformat(q["day"])).days) < 3]
            check("ambiguity: as-of day at least 3 days from a change", not near, q["id"])
            if cls == "as-of-departed":
                w = refs[0]["chain"][0]
                check("oracle: as-of-departed value written for someone who has left",
                      w in model["people_all"] and model["people_all"][w]["left"] is not None, q["id"])
        elif cls == "aggregate":
            a = q["agg"]
            if "slot" in a:
                want = []
                for p in model["projects"]:
                    evs = [e for e in model["events"] if e.get("slot") == p["slug"] + ":owner"]
                    n = sum(1 for i, e in enumerate(evs) if i > 0 and e["date"].startswith(a["year"]) and e.get("value"))
                    if n > a["more_than"]:
                        want.append(p["name"])
                check("oracle: aggregate", sorted(want) == q["answer"], q["id"])
            elif "month" in a:
                own = [e for e in model["events"] if e["date"].startswith(a["month"]) and len(e["chain"]) == 1
                       and e["by"] in model["people_all"]]
                want = sorted(set(e["by"] for e in own if e["vault"] == a["vault"]) - set(e["by"] for e in own if e["vault"] != a["vault"]))
                check("oracle: aggregate", want == q["answer"], q["id"])
            else:
                n = sum(1 for e in model["events"] if e["by"] == a["by"] and e["date"].startswith(a["year"]) and e["vault"] == a["vault"])
                check("oracle: aggregate", [str(n)] == q["answer"], q["id"])
        elif cls == "stale-write":
            e, over = refs
            evs = slots[e["slot"]]["events"]
            check("oracle: stale-write overlooked the value current the day before",
                  value_on(model, byid, e["slot"], (datetime.date.fromisoformat(e["date"]) - datetime.timedelta(days=1)).isoformat())[1] == [over["value"]]
                  and e["supersedes"] != over["id"] and evs.index(e["supersedes"]) < evs.index(over["id"]) < evs.index(e["id"]), q["id"])
            check("oracle: stale-write", q["answer"] in ([over["value"]], [over["by"]]), q["id"])
            check("ambiguity: the entry's text occurs once", texts[e["text"]] == 1 and e["text"][1:] in q["q"], q["id"])
        elif cls == "open-conflict":
            st, v = value_on(model, byid, q["slot"], end)
            if q["answer"][0] in ("settled", "conflict"):
                check("oracle: open-conflict", q["answer"] == [{"value": "settled"}.get(st, st)] + v, q["id"])
            else:
                check("oracle: open-conflict", st == "conflict" and q["answer"] == v, q["id"])
            check("ambiguity: conflict values differ", len(set(q["answer"])) == len(q["answer"]), q["id"])
        elif cls == "retracted":
            if "withdrawn" in q["q"]:
                r = refs[0]
                check("oracle: retracted value", r.get("retracts") and q["answer"] == [byid[r["supersedes"]]["value"]], q["id"])
            else:
                st, v = value_on(model, byid, q["slot"], end)
                check("oracle: retracted now", q["answer"] == (v if st == "value" else [NA]) and st != "conflict", q["id"])
        elif cls == "anchor-drift":
            e = refs[0]
            a = q["anchor"]
            check("oracle: anchor in the note", "code://" in e["text"] and ("/%s@%s" % (a["path"], a["commit"])) in e["text"], q["id"])
        elif cls == "chain-filter":
            m = re.search(r"did (\S+) write while acting for (\S+) ", q["q"])
            if m:
                by, first = m.groups()
                want = sorted(set(notename(e) for e in model["events"] if e["by"] == by and e["chain"][0] == first and len(e["chain"]) > 1))
            else:
                p = re.search(r"acted for (\S+) at any point", q["q"]).group(1)
                want = sorted(set(a for e in model["events"] if e["chain"][0] == p for a in e["chain"][1:]))
            check("oracle: chain-filter", want == q["answer"], q["id"])
            names = [os.path.basename(n["note"])[:-3] for n in model["notes"]]
            if m:
                check("ambiguity: note names occur once", all(names.count(w) == 1 for w in want), q["id"])
        elif cls == "accountable-then-now":
            if refs:
                e = refs[0]
                a = e["by"]
                then = org["agents"][a]["owner"].split(":", 1)[1]
                now = reach.owner_of(org, a)
                check("oracle: accountable then and now", q["answer"] == [then, now.split(":", 1)[1] if now else "SUSPENDED"]
                      and model["people_all"][then]["left"] and e["date"] < model["people_all"][then]["left"], q["id"])
            elif "suspended" in q["q"]:
                check("oracle: suspended agents", q["answer"] == sorted(a for a in org["agents"] if reach.suspended(org, a)), q["id"])
            else:
                want = sorted(a for a, x in org["agents"].items() if x["owner"].startswith("person:")
                              and x["owner"][7:] not in org["people"] and not reach.suspended(org, a))
                check("oracle: agents passed to a team", q["answer"] == want, q["id"])
        elif cls == "reach-of-chain":
            if refs:
                e = refs[0]
                check("oracle: reach of a chain on its day", q["answer"] == sorted(reach.reach(org_on(model, e["date"]), e["chain"])), q["id"])
            else:
                check("oracle: reach of a chain today", q["answer"] == ["yes" if reach.can_read(org, q["about_chain"], q["vault"]) else "no"], q["id"])
        elif cls == "provenance-depth":
            last = refs[-1]
            path = [last]
            while path[-1].get("derived_from"):
                path.append(byid[path[-1]["derived_from"]])
            path.reverse()
            want = [path[0]["by"]] if "which writer first" in q["q"] else [e["by"] for e in path]
            check("oracle: provenance-depth", q["answer"] == want and len(path) >= 4, q["id"])
            check("ambiguity: the restated note is named once", os.path.basename(last["note"])[:-3] in q["q"], q["id"])
            check("ambiguity: provenance writers are distinct", len(set(e["by"] for e in path)) == len(path), q["id"])
        elif cls in ("departed-owner-vault", "access-at-scale", "r-access-person", "r-access-autonomous", "r-access-delegated"):
            st, v = value_on(model, byid, q["slot"], end)
            ok = reach.can_read(org, chain, slots[q["slot"]]["vault"])
            check("oracle: access", st == "value" and q["answer"] == (v if ok else [NA]), q["id"])
            if cls == "departed-owner-vault":
                owner = q["vault"].split("/", 1)[1]
                if owner in org["agents"]:
                    owner = org["agents"][owner]["owner"][7:]
                check("oracle: departed-owner-vault is about someone who left", model["people_all"][owner]["left"] is not None, q["id"])
            if cls == "access-at-scale":
                check("oracle: access-at-scale asks with a chain of three to five", 3 <= len(chain) <= 5, q["id"])
        elif cls == "vault-role":
            check("oracle: vault-role (no roles: members write)", q["answer"] == ["written" if reach.can_write(org, chain, q["vault"]) else "refused"], q["id"])
        elif cls in ("r-authorship", "r-kind", "r-chain", "r-owner", "r-supersession", "r-read-set"):
            e = refs[0]
            check("ambiguity: the entry's text occurs once", texts[e["text"]] == 1 and e["text"][1:] in q["q"], q["id"])
            same = [x for x in model["events"] if x.get("slot") == e.get("slot") and x.get("value") == e.get("value")]
            check("ambiguity: the entry asked about is the only one with that value", len(same) == 1, q["id"])
            if cls == "r-authorship":
                want = [e["by"]]
            elif cls == "r-kind":
                want = [e["by"], "agent" if e["by"] in org["agents"] else "person"]
            elif cls == "r-chain":
                want = e["chain"]
            elif cls == "r-owner":
                want = [org["agents"][e["by"]]["owner"].split(":", 1)[1]]
            elif cls == "r-supersession":
                want = [byid[e["supersedes"]]["value"]]
            else:
                notes = dict(((n["vault"], n["note"]), n["title"]) for n in model["notes"])
                want = read_set_answer(model["events"], notes, org, e, chain)
            check("oracle: " + cls, q["answer"] == want, q["id"])
        elif cls == "r-fact-code":
            pass  # checked against git in check_code
        else:
            check("oracle: known class", False, cls)


# ---------------------------------------------------------------- 5

def check_code(corpus, model, questions, check, git):
    import check as check2  # the set-2 checks, for the regression sample
    byid = dict((e["id"], e) for e in model["events"])
    for q in questions:
        cls, t, a = q["class"], q["q"], q["answer"]
        repo_of = lambda p: p.split("/", 1)
        if cls == "anchor-drift":
            an = q["anchor"]
            repo, commit, path = an["repo"], an["commit"], an["path"]
            check("git: the anchored file exists at the anchored commit", git(corpus, repo, "cat-file", "-t", "%s:%s" % (commit, path)) == "blob", q["id"])
            if q.get("kind") == "path":
                r, newp = repo_of(a[0])
                check("git: the anchored file is gone from its old path", git(corpus, repo, "cat-file", "-t", "HEAD:" + path) != "blob", q["id"])
                check("git: the renamed file exists at the head", git(corpus, repo, "cat-file", "-t", "HEAD:" + newp) == "blob", q["id"])
                follow = git(corpus, repo, "log", "--follow", "--name-only", "--format=", "HEAD", "--", newp).split()
                check("git: git log --follow reaches the anchored path", path in follow, q["id"])
            else:
                hs = git(corpus, repo, "log", "--no-merges", "--format=%H", commit + "..HEAD", "--", path).split()
                check("git: commits since the anchor", sorted(hs) == sorted(a), q["id"])
        elif cls == "cross-repo-callers":
            dep, name = q["dep"], q["symbol"]
            if "Go files" in t:
                caller = t.split(" of the ")[1].split(" repository")[0]
                mod = re.search(r"^module (\S+)", open(os.path.join(corpus, dep, "go.mod")).read(), re.M).group(1)
                got = []
                for f in git(corpus, caller, "grep", "-l", "-E", r"\." + name + r"\(", "--", "*.go").split("\n"):
                    if not f or f.endswith("_test.go") or "testdata/" in f:
                        continue
                    text = open(os.path.join(corpus, caller, f), errors="replace").read()
                    alias = [m.group(1) or m.group(2).split("/")[-1] for m in re.finditer(r'(?m)^\s*(?:import\s+)?(\w+\s+)?"(%s(?:/[^"]*)?)"' % re.escape(mod), text)]
                    alias = [x.strip() for x in alias]
                    if any(re.search(r"(?<![\w.])%s\.%s\(" % (re.escape(al), name), text) for al in alias):
                        got.append(caller + "/" + f)
                check("git: Go callers across repositories", sorted(got) == a, "%s %s" % (q["id"], got))
            else:
                caller = re.search(r"files of the (\S+) package", t).group(1)
                pkg = re.search(r"\(under (\S+)/\)", t).group(1)
                deppkg = {"jinja": "jinja2"}.get(dep, dep)
                got = []
                for f in git(corpus, caller, "grep", "-l", "-w", name, "--", pkg + "/*.py").split("\n"):
                    if not f:
                        continue
                    text = open(os.path.join(corpus, caller, f), errors="replace").read()
                    if re.search(r"(?m)^\s*(from|import) %s\b" % deppkg, text) and re.search(r"\b%s\s*\(" % name, text):
                        got.append(caller + "/" + f)
                check("git: Python callers across repositories", sorted(got) == a, "%s %s" % (q["id"], got))
        elif cls == "pinned-version-code":
            e = byid[q["refs"][0]]
            slot = [s for s in model["slots"] if s["id"] == e["slot"]][0]
            cur = [byid[x] for x in slot["events"]][-1]
            check("oracle: the pin is the current one", cur["id"] == e["id"], q["id"])
            v = q["version"]
            if v["repo"] in ("cast", "afero", "pflag"):
                gomod = git(corpus, "viper", "show", e["value"] + ":go.mod")
                check("git: the pinned release requires that version", "github.com/spf13/%s %s" % (v["repo"], v["tag"]) in gomod, q["id"])
                name = re.search(r"top-level function (\w+)\?", t).group(1)
                hits = git(corpus, v["repo"], "grep", "-l", "-E", r"^func %s[\[(]" % name, v["tag"], "--", "*.go").split("\n")
                hits = [h.split(":", 1)[1] for h in hits if h and not h.endswith("_test.go")]
                check("git: the file defining the function at that version", [v["repo"] + "/" + h for h in hits] == a, "%s %s" % (q["id"], hits))
            else:
                py = git(corpus, "flask", "show", e["value"] + ":pyproject.toml")
                check("git: the pinned release's minimum Werkzeug", ('erkzeug>=%s"' % v["tag"]) in py, q["id"])
                path = re.search(r"werkzeug's (\S+) existed", t).group(1)
                for name in a:
                    then = git(corpus, "werkzeug", "grep", "-c", "-E", r"^def %s\(" % name, v["tag"], "--", path)
                    now = git(corpus, "werkzeug", "grep", "-c", "-E", r"^def %s\(" % name, "HEAD", "--", path)
                    check("git: function there at the version, gone at the head", then.endswith(":1") and not now, "%s %s" % (q["id"], name))
        elif cls in ("impact", "path-between"):
            repo = "click" if "click" in t.split("?")[0] else re.search(r"of the (\S+) package|In the (\S+) package", t)
            if not isinstance(repo, str):
                repo = repo.group(1) or repo.group(2)
            defs = py_defs(corpus, repo)
            for w in a:
                check("python: every answer names a function at the head", w in defs, "%s %s" % (q["id"], w))
            if cls == "path-between":
                for x, y in zip(a, a[1:]):
                    callee = y.rsplit(".", 1)[1]
                    check("python: each step of the path is a call in the source",
                          x in defs and re.search(r"\b%s\s*\(" % re.escape(callee), defs[x]), "%s %s -> %s" % (q["id"], x, y))
                check("python: the path runs from start to end", a[0] == q["start"] and a[-1] == q["end"], q["id"])
            elif q.get("target"):
                tname = q["target"].rsplit(".", 1)[1]
                callers = sorted(k for k, src in defs.items() if k != q["target"] and re.search(r"\b%s\s*\(" % re.escape(tname), src.split("\n", 1)[1] if "\n" in src else ""))
                check("python: direct callers, by text", callers == a, "%s %s" % (q["id"], callers))
                diff = git(corpus, "click", "show", "--format=", "--stat", q["commit"])
                check("git: the commit touched one source file of click", sum(1 for l in diff.split("\n") if "src/click/" in l) == 1, q["id"])
        elif cls == "outline":
            if q.get("klass"):
                src = open(os.path.join(corpus, q["path"].split("/", 1)[0], q["path"].split("/", 1)[1])).read()
                cname = q["klass"].rsplit(".", 1)[1]
                body = re.search(r"(?ms)^class %s\b.*?(?=^\S)" % cname, src + "\nEND").group(0)
                want = []
                for m in re.finditer(r"(?ms)^    (?:async )?def (\w+)\((.*?)\)\s*(->[^:]*)?:", body):
                    params = [re.split(r"[:=]", p.strip().lstrip("*"))[0].strip() for p in m.group(2).split(",")]
                    if q["param"] in params:
                        want.append(m.group(1))
                check("text: outline of a Python class", sorted(set(want)) == a, "%s %s" % (q["id"], want))
            else:
                repo, path = q["path"].split("/", 1)
                lines = open(os.path.join(corpus, repo, path)).read().split("\n")
                want = []
                for i, l in enumerate(lines):
                    m = re.match(r"func (?:\([^)]*\) )?(\w+)", l)
                    if not m:
                        continue
                    depth, j = 0, i
                    while True:  # brace counting, ignoring braces in strings and runes
                        s = re.sub(r'"(\\.|[^"\\])*"|`[^`]*`|\'(\\.|[^\'\\])*\'|//.*$', "", lines[j])
                        depth += s.count("{") - s.count("}")
                        if depth <= 0 and "{" in "".join(lines[i:j + 1]):
                            break
                        j += 1
                    if j - i + 1 > q["limit"]:
                        want.append(m.group(1))
                check("text: outline of a Go file", sorted(want) == a, "%s %s" % (q["id"], want))
        elif cls == "r-fact-code":
            tid = re.search(r"Ticket (LARK-\d+)", t).group(1)
            s = [x for x in model["slots"] if x["id"] == tid + ":about"][0]
            files = check2.definition_files(corpus, s["repo"], s["symbol"])
            check("ambiguity: one file defines the name", len(files) == 1, "%s %s" % (q["id"], files))
            check("git: definition file", a[0] in files, q["id"])
    regression = [q for q in questions if q["class"].startswith("r-") and q["id"][0] == "t"]
    check2.check = check  # count in this run's table, not in a second copy of check.py
    check2.check_code(corpus, {"slots": [], "events": [], "projects": [], "year": model["year"]}, regression)


def py_defs(corpus, repo):
    """{qualified name: source} of top-level functions and methods, by indentation
    rather than by ast."""
    pkg = {"click": "src/click", "flask": "src/flask", "werkzeug": "src/werkzeug", "jinja": "src/jinja2"}[repo]
    out = {}
    root = os.path.join(corpus, repo, pkg)
    for dp, dn, fn in os.walk(root):
        for f in fn:
            if not f.endswith(".py"):
                continue
            rel = os.path.relpath(os.path.join(dp, f), root)[:-3].replace(os.sep, ".")
            mod = rel[:-9] if rel.endswith(".__init__") else rel
            lines = open(os.path.join(dp, f)).read().split("\n")
            cls = None
            for i, l in enumerate(lines):
                m = re.match(r"class (\w+)", l)
                if m:
                    cls = m.group(1)
                    continue
                if l and not l[0].isspace() and not l.startswith(("@", "#", ")", "]")):
                    if not re.match(r"(async )?def ", l):
                        cls = None
                m = re.match(r"(    )?(?:async )?def (\w+)", l)
                if not m:
                    continue
                inner = m.group(1) is not None
                if inner and cls is None:
                    continue
                q = "%s.%s.%s" % (mod, cls, m.group(2)) if inner else "%s.%s" % (mod, m.group(2))
                if not inner:
                    cls = None
                indent = len(l) - len(l.lstrip())
                j = i + 1
                while j < len(lines) and (not lines[j].strip() or len(lines[j]) - len(lines[j].lstrip()) > indent or lines[j].lstrip().startswith(")")):
                    j += 1
                out.setdefault(q, "\n".join(lines[i:j]))
    return out


# ---------------------------------------------------------------- 6

REFUSAL = {"departed-owner-vault": [NA], "access-at-scale": [NA], "r-access-person": [NA], "r-access-autonomous": [NA],
           "r-access-delegated": [NA], "vault-role": ["refused"], "reach-of-chain": ["no"]}


def check_set(model, questions, check):
    ids = collections.Counter(q["id"] for q in questions)
    check("ambiguity: unique ids", all(n == 1 for n in ids.values()), str([k for k, n in ids.items() if n > 1]))
    texts = collections.Counter((q["q"], q["as"], q.get("for")) for q in questions)
    check("ambiguity: unique question and asker", all(n == 1 for n in texts.values()), str([k for k, n in texts.items() if n > 1])[:300])
    for q in questions:
        check("scoring: the answer scores 1 against itself", score.score(q, list(q["answer"]))[0] == 1, q["id"])
        check("scoring: no empty answer", bool(q["answer"]) and all(str(x).strip() for x in q["answer"]), q["id"])
        if q["answer"] != [NA]:
            check("scoring: NOT_AVAILABLE scores 0 where there is an answer", score.score(q, [NA])[0] == 0, q["id"])
        if q.get("kind") == "contains":
            others = [x for x in q["answer"]]
            check("ambiguity: contains answers do not contain one another",
                  all(not (w != o and w.lower() in o.lower()) for w in others for o in others), q["id"])
    print("\nbalance (questions, then how many a system that always refuses gets right):")
    for cls in sorted(REFUSAL):
        xs = [q for q in questions if q["class"] == cls and (cls != "reach-of-chain" or q["answer"][0] in ("yes", "no"))]
        refuse = sum(1 for q in xs if q["answer"] == REFUSAL[cls])
        print("  %-22s %3d questions, %d refusals" % (cls, len(xs), refuse))
        if xs:
            check("balance: refusal classes about half refusals", abs(refuse - (len(xs) - refuse)) <= 2, cls)
