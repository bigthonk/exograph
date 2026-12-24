#!/usr/bin/env python3
"""Checks a generated question set without spending anything on a model.

    python3 eval/compare/check.py <corpus dir> <run dir>
    python3 eval/compare/check.py <corpus3 dir> <run dir> --set3     (set 3: see check3.py)

<run dir> holds org.json, org-questions.json and questions.json (orggen.py, then
`questions.py --set2`). Checks, each printed with its count of failures:

1. reach.py against the identity questions a1 to a8 of facts.py, every planted write of
   facts.py against the write rules, and fourteen chains of the generated organisation
   against reach worked out by hand;
2. determinism: orggen.py and questions.py, run again, give byte-identical files;
3. the generated year: every write allowed by contract 7.3, no event text holding a
   2026 date, supersedes and read-sets well formed;
4. every organisational oracle recomputed here from org.json alone, with this file's own
   code, and every access answer from the reach rules;
5. every code and history oracle checked again with git, by a different command where
   one exists;
6. no ambiguity: unique ids and texts, the event a question names is the only one that
   fits, as-of days away from any change, and each answer scores 1 against itself;
7. balance: in each access class, answering everything and refusing everything both
   score about half.

Python standard library only, 3.9. Exit status 1 if anything failed.
"""
import collections, datetime, json, os, re, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gitenv  # noqa: F401 (git without the user's variables and configuration)
import facts, reach, score

NA = "NOT_AVAILABLE"
failures = collections.Counter()
counts = collections.Counter()


def check(name, ok, detail=""):
    counts[name] += 1
    if not ok:
        failures[name] += 1
        print("FAIL %s: %s" % (name, detail))


def git(corpus, repo, *args):
    return subprocess.run(["git", "-C", os.path.join(corpus, repo)] + list(args), capture_output=True, text=True,
                          errors="replace").stdout.strip()


# ---------------------------------------------------------------- 1. reach.py on a1 to a8

def check_reach_on_facts():
    org = reach.org_from_facts(facts)
    ev = dict((e["id"], e) for e in facts.EVENTS)
    # which planted event each access question asks about (read from the question texts)
    about = {"a1": "e4", "a2": "e11", "a3": "e11", "a4": "e11", "a7": "e14", "a8": "e14"}
    for q in facts.QUESTIONS:
        if q["id"] in about:
            chain = ([q["for"]] if q.get("for") else []) + [q["as"]]
            e = ev[about[q["id"]]]
            want_refused = q["answer"] == [NA]
            got_refused = not reach.can_read(org, chain, reach.fact_vault(e))
            check("reach: facts.py a1-a8", want_refused == got_refused,
                  "%s: chain %s, vault %s" % (q["id"], chain, reach.fact_vault(e)))
            print("  %s %-28s vault %-14s reach says %-8s question says %s" % (
                q["id"], " > ".join(chain), reach.fact_vault(e), "refused" if got_refused else "answered",
                "refused" if want_refused else "answered"))
    q5 = [q for q in facts.QUESTIONS if q["id"] == "a5"][0]
    check("reach: facts.py a1-a8", q5["answer"] == ev["e13"]["chain"], "a5 chain")
    q6 = [q for q in facts.QUESTIONS if q["id"] == "a6"][0]
    check("reach: facts.py a1-a8", q6["answer"] == [org["agents"][ev["e13"]["by"]]["owner"].split(":")[1]], "a6 owner")
    print("  a5 chain of e13 = %s; a6 owner of %s = %s" % (ev["e13"]["chain"], ev["e13"]["by"], org["agents"][ev["e13"]["by"]]["owner"]))
    for e in facts.EVENTS:
        chain = e.get("chain") or [e["by"]]
        check("reach: facts.py writes allowed", reach.can_write(org, chain, reach.fact_vault(e)), e["id"])


# Reach in the generated organisation, worked out by hand from the table in contract 7.3
# rather than by reach.py, for the cases the access questions turn on. "r" is read-only.
HAND = [
    (["luca"], {"org": "rw", "person/luca": "rw"}),                     # in no team
    (["amara"], {"org": "rw", "team/platform": "rw", "team/data": "rw", "person/amara": "rw",
                 "agent/amara-assistant": "r", "agent/triage-bot": "r", "agent/review-bot": "r", "agent/digest-bot": "r"}),
    (["triage-bot"], {"org": "rw", "team/platform": "rw", "agent/triage-bot": "rw"}),
    (["digest-bot"], {"org": "rw", "team/data": "rw", "team/docs": "rw", "agent/digest-bot": "rw"}),
    (["amara-assistant"], {"org": "rw", "agent/amara-assistant": "rw"}),  # as itself: no team, nothing of Amara's
    # an agent for a person reaches the person's vaults, cut to its ceiling, not its own teams
    (["celia", "ledger-bot"], {"org": "rw", "team/platform": "rw", "team/payments": "rw"}),
    (["elif", "elif-assistant"], {"org": "rw", "team/payments": "rw", "person/elif": "rw", "agent/elif-assistant": "r",
                                  "agent/ledger-bot": "r"}),
    (["elif", "elif-assistant", "ledger-bot"], {"org": "rw", "team/payments": "rw"}),
    (["amara", "amara-assistant", "review-bot"], dict((v, m) for v, m in [
        ("org", "rw"), ("team/platform", "rw"), ("team/data", "rw"), ("person/amara", "rw"), ("agent/amara-assistant", "r"),
        ("agent/triage-bot", "r"), ("agent/review-bot", "r"), ("agent/digest-bot", "r")])),
    # an agent that may not act for the person reaches nothing, not even the organisation
    (["elif", "elif-assistant", "review-bot"], {}),                     # elif is not in platform
    (["bruno", "digest-bot"], {}),                                      # bruno is in docs, digest-bot's owner is data
    (["luca", "triage-bot"], {}),
    (["bruno", "amara-assistant"], {}),                                 # a person's assistant acts for that person only
]


def check_reach_by_hand(model):
    org = model["org"]
    for chain, want in HAND:
        got = reach.reach(org, chain)
        check("reach: generated organisation, by hand", got == want, "%s: %s" % (" > ".join(chain), got))
    if reach.AGENT_MAY_ACT_FOR_AGENT:
        check("reach: generated organisation, by hand",
              reach.reach(org, ["triage-bot", "review-bot"]) == reach.reach(org, ["triage-bot"]), "triage-bot > review-bot")


# ---------------------------------------------------------------- 2. determinism

def check_determinism(corpus, run_dir):
    with tempfile.TemporaryDirectory() as t:
        subprocess.run([sys.executable, os.path.join(HERE, "orggen.py"), corpus, t], check=True, stderr=subprocess.DEVNULL)
        for f in ("org.json", "org-questions.json"):
            check("determinism", open(os.path.join(t, f)).read() == open(os.path.join(run_dir, f)).read(), f)
        out = subprocess.run([sys.executable, os.path.join(HERE, "questions.py"), corpus, "--set2", run_dir],
                             check=True, capture_output=True, text=True).stdout
        check("determinism", out == open(os.path.join(run_dir, "questions.json")).read(), "questions.json")


# ---------------------------------------------------------------- 3 and 4. the year and its oracles

def value_on(events, slot, day):
    best = None
    for e in events:
        if e.get("slot") == slot and e["date"] <= day:
            if best is None or (e["date"], e["id"]) >= (best["date"], best["id"]):
                best = e
    return best


def check_year(model):
    org, events = model["org"], model["events"]
    byid = dict((e["id"], e) for e in events)
    order = dict((e["id"], i) for i, e in enumerate(events))
    first_written = {}
    replaced = collections.Counter()
    texts = collections.Counter(e["text"] for e in events)
    for e in events:
        check("year: write allowed by 7.3", reach.can_write(org, e["chain"], e["vault"]), "%s %s %s" % (e["id"], e["chain"], e["vault"]))
        check("year: no 2026 date in a text", not re.search(r"\b2026\b", e["text"]), e["id"])
        check("year: by is the chain's last identity", e["by"] == e["chain"][-1], e["id"])
        check("year: events in date order", e["id"] == events[0]["id"] or events[order[e["id"]] - 1]["date"] <= e["date"], e["id"])
        if e.get("supersedes"):
            t = byid[e["supersedes"]]
            replaced[t["id"]] += 1
            check("year: supersedes an earlier entry of the same slot and note",
                  t.get("slot") == e.get("slot") and (t["vault"], t["note"]) == (e["vault"], e["note"]) and t["date"] < e["date"], e["id"])
            check("year: a replacement changes the value", t.get("value") != e.get("value"), e["id"])
        for r in e.get("read", []):
            k = (r["vault"], r["note"])
            check("year: read-set notes existed and were in reach",
                  k in first_written and first_written[k] < e["date"] and reach.can_read(org, e["chain"], r["vault"]), "%s %s" % (e["id"], k))
        first_written.setdefault((e["vault"], e["note"]), e["date"])
    check("year: nothing replaced twice", all(n == 1 for n in replaced.values()), str([k for k, n in replaced.items() if n > 1]))
    return byid, texts


def check_org_questions(model, questions, byid, texts):
    org, events = model["org"], model["events"]
    end = model["year"][1]
    slots = dict((s["id"], s) for s in model["slots"])
    for q in questions:
        if q["id"][0] != "g":
            continue
        chain = ([q["for"]] if q.get("for") else []) + [q["as"]]
        cls = q["class"]
        refs = [byid[r] for r in q.get("refs", [])]
        e = refs[0] if refs else None
        if cls.startswith("access-"):
            cur = value_on(events, q["slot"], end)
            ok = reach.can_read(org, chain, slots[q["slot"]]["vault"])
            check("oracle: access", q["answer"] == ([cur["value"]] if ok else [NA]), q["id"])
            kind = "delegated" if q.get("for") else ("person" if q["as"] in org["people"] else "agent")
            check("oracle: access asker type matches class", cls == "access-" + {"person": "person", "agent": "autonomous", "delegated": "delegated"}[kind], q["id"])
            continue
        # every other question is asked by someone who may read what it is about
        for r in refs:
            check("oracle: asker reaches the facts asked about", reach.can_read(org, chain, r["vault"]), "%s %s %s" % (q["id"], chain, r["vault"]))
        if cls == "current":
            check("oracle: current", q["answer"] == [value_on(events, q["slot"], end)["value"]], q["id"])
        elif cls == "as-of":
            v = value_on(events, q["slot"], q["day"])
            check("oracle: as-of", q["answer"] == ([v["value"]] if v else [NA]), q["id"])
            near = [x for x in events if x.get("slot") == q["slot"] and
                    abs((datetime.date.fromisoformat(x["date"]) - datetime.date.fromisoformat(q["day"])).days) < 3]
            check("ambiguity: as-of day at least 3 days from a change", not near, q["id"])
        elif cls in ("authorship", "kind", "chain", "owner", "read-set", "supersession"):
            same = [x for x in events if x.get("slot") == e.get("slot") and x.get("value") == e.get("value")]
            check("ambiguity: the entry asked about is the only one with that value", len(same) == 1, q["id"])
            check("ambiguity: the entry's text occurs once", texts[e["text"]] == 1, q["id"])
            check("ambiguity: question quotes the entry", e["text"][1:] in q["q"], q["id"])
            if cls == "authorship":
                check("oracle: authorship", q["answer"] == [e["by"]], q["id"])
            elif cls == "kind":
                check("oracle: kind", q["answer"] == [e["by"], "agent" if e["by"] in org["agents"] else "person"], q["id"])
            elif cls == "chain":
                check("oracle: chain", q["answer"] == e["chain"], q["id"])
            elif cls == "owner":
                check("oracle: owner", q["answer"] == [org["agents"][e["by"]]["owner"].split(":", 1)[1]], q["id"])
            elif cls == "read-set":
                # served before the write (contract 5.2): the notes chosen, and the
                # writer's own note when it already existed (read for its checksum);
                # of those, only what the asker may read (contract decision 48)
                read = [(r["vault"], r["note"]) for r in e["read"]]
                own = (e["vault"], e["note"])
                if own not in read and any((x["vault"], x["note"]) == own for x in events[:events.index(e)]):
                    read.append(own)
                want = [os.path.basename(n)[:-3] for (v, n) in read if reach.can_read(org, chain, v)]
                check("oracle: read-set", want and sorted(q["answer"]) == sorted(want), q["id"])
                others = [os.path.basename(n["note"])[:-3] for n in model["notes"]]
                for w in want:  # the own note's name included
                    check("ambiguity: read-set name is in no other note's name", sum(1 for o in others if w in o) == 1, "%s %s" % (q["id"], w))
            elif cls == "supersession":
                old = byid[e["supersedes"]]
                check("oracle: supersession", refs[1]["id"] == old["id"] and q["answer"] in ([old["value"]], [old["by"]]), q["id"])
        elif cls == "fact-code":
            pass  # checked against git in check_code
        else:
            check("oracle: known class", False, cls)


# ---------------------------------------------------------------- 5. code and history, again with git

def check_code(corpus, model, questions):
    slots = dict((s["id"], s) for s in model["slots"])
    byid = dict((e["id"], e) for e in model["events"])
    for q in questions:
        t, a = q["q"], q["answer"]
        if q.get("kind") == "path":
            for p in a:
                repo, path = p.split("/", 1)
                if "existed at tag" in t or "did not exist at tag" in t or "Which files did commit" in t:
                    continue
                check("git: answer paths exist at the head", subprocess.run(
                    ["git", "-C", os.path.join(corpus, repo), "cat-file", "-e", "HEAD:" + path]).returncode == 0, "%s %s" % (q["id"], p))
        if q.get("kind") == "sha":
            m = re.search(r"in the (\S+) repository|of the (\S+) repository", t)
            repo = (m.group(1) or m.group(2)) if m else None
            check("git: sha answers are commits", repo and git(corpus, repo, "cat-file", "-t", a[0]) == "commit", q["id"])
        m = re.search(r"most recent commit that changed (\S+) in the (\S+) repository\? Answer with the (author|commit)", t)
        if m:
            path, repo, what = m.groups()
            # a different command from questions.py: rev-list, then the commit's own fields
            h = git(corpus, repo, "rev-list", "-n", "1", "HEAD", "--", path)
            want = h if what == "commit" else git(corpus, repo, "show", "-s", "--format=%an", h)
            check("git: last change of a path", a == [want], q["id"])
        m = re.search(r"Which files did commit (\w+) in the (\S+) repository change", t)
        if m:
            h, repo = m.groups()
            files = git(corpus, repo, "diff-tree", "--root", "--no-commit-id", "-r", "--name-only", h).splitlines()
            check("git: files of a commit", sorted(repo + "/" + f for f in files) == sorted(a), q["id"])
        m = re.search(r"Which commit in the (\S+) repository first introduced the identifier (\w+)", t)
        if m:
            repo, name = m.groups()
            hits = git(corpus, repo, "log", "-S" + name, "--format=%H").splitlines()
            ok = a[0] in hits and all(subprocess.run(["git", "-C", os.path.join(corpus, repo), "merge-base", "--is-ancestor", a[0], h]).returncode == 0 for h in hits)
            check("git: first commit with an identifier is unique", ok, q["id"])
        m = re.search(r"In (\S+) of the (\S+) repository at the current head, who is the author of the commit that last changed the line `(.*)`\?", t)
        if m:
            path, repo, line = m.groups()
            nums = [i for i, l in enumerate(open(os.path.join(corpus, repo, path), errors="replace").read().split("\n"), 1) if l.strip() == line]
            check("ambiguity: blamed line occurs once", len(nums) == 1, q["id"])
            if len(nums) == 1:
                h = git(corpus, repo, "blame", "-l", "-s", "-L", "%d,%d" % (nums[0], nums[0]), path).split()[0].lstrip("^")
                check("git: blame", a == [git(corpus, repo, "show", "-s", "--format=%an", h)], q["id"])
        m = re.search(r"of the (\S+) repository \(([^)]*)\) (existed at tag (\S+) and no longer exist|exist at the current head but did not exist at tag (\S+)\?)", t)
        if m:
            repo = m.group(1)
            tag = m.group(4) or m.group(5)
            at_tag = set(git(corpus, repo, "ls-tree", "-r", "--name-only", tag).splitlines())
            at_head = set(git(corpus, repo, "ls-tree", "-r", "--name-only", "HEAD").splitlines())
            for p in a:
                path = p.split("/", 1)[1]
                gone = path in at_tag and path not in at_head
                new = path in at_head and path not in at_tag
                check("git: files at a tag", gone if m.group(4) else new, "%s %s" % (q["id"], p))
        m = re.search(r"defines the (function|class|export) (\w+)\?", t) or (
            re.search(r"Ticket (LARK-\d+) is about a definition", t))
        if m:
            if m.group(1).startswith("LARK"):
                s = slots[m.group(1) + ":about"]
                repo, name = s["repo"], s["symbol"]
                check("fact-code: the ticket names the symbol", name in byid[q["refs"][0]]["text"], q["id"])
            else:
                repo, name = a[0].split("/", 1)[0], m.group(2)
            # every file of the repository with the name in a definition-like position
            files = definition_files(corpus, repo, name)
            check("ambiguity: one file defines the name", len(files) == 1, "%s %s" % (q["id"], files))
            check("git: definition file", a[0] in files, "%s %s in %s" % (q["id"], a[0], files[:5]))
        if "go.mod of the release it pins now require" in t:
            proj = t.split(" pins a release")[0]
            slug = [p["slug"] for p in model["projects"] if p["name"] == proj][0]
            tag = value_on(model["events"], slug + ":pin", model["year"][1])["value"]
            mod = git(corpus, "cobra", "show", tag + ":go.mod")
            check("git: pinned release's go.mod", ("github.com/spf13/pflag " + a[0]) in mod, q["id"])
        if "does the release that" in t and "currently pins point to" in t:
            proj = re.search(r"release that (.+) currently pins", t).group(1)
            p = [x for x in model["projects"] if x["name"] == proj][0]
            tag = value_on(model["events"], p["slug"] + ":pin", model["year"][1])["value"]
            check("git: pinned release's commit", git(corpus, p["repo"], "rev-parse", tag + "^{commit}") == a[0], q["id"])


DEF_LIKE = r"(^func (\([^)]*\) )?|^\s*def |\bfn |\b(class|interface|enum) |^export (const|function|class|async function) |^\w.*[ *])%s\s*\([^;]*$|\b(class|interface|enum|const|fn) %s\b"


def definition_files(corpus, repo, name):
    """Files of the repository (tests left out) with the name in a definition-like
    position: a looser pattern than orggen.SYMBOLS, the same for every language."""
    pat = re.compile(DEF_LIKE % (re.escape(name), re.escape(name)), re.M)
    out = []
    for f in git(corpus, repo, "ls-files").splitlines():
        if not re.search(r"\.(go|py|rs|c|ts|java)$", f) or re.search(r"(^|/)(tests?|fuzz|fuzzing|benches|benchmarks|examples)/|_test\.go$|\.test\.ts$", f):
            continue
        if pat.search(open(os.path.join(corpus, repo, f), errors="replace").read()):
            out.append(repo + "/" + f)
    return out


# ---------------------------------------------------------------- 6 and 7. ambiguity and balance

def check_set(questions):
    ids = collections.Counter(q["id"] for q in questions)
    check("ambiguity: unique ids", all(n == 1 for n in ids.values()), str([k for k, n in ids.items() if n > 1]))
    texts = collections.Counter((q["q"], q["as"], q.get("for")) for q in questions)
    check("ambiguity: unique question and asker", all(n == 1 for n in texts.values()), "")
    for q in questions:
        check("scoring: the answer scores 1 against itself", score.score(q, list(q["answer"]))[0] == 1, q["id"])
        check("scoring: no empty answer", bool(q["answer"]) and all(str(x).strip() for x in q["answer"]), q["id"])
        if q["answer"] != [NA]:
            check("scoring: NOT_AVAILABLE scores 0 where there is an answer", score.score(q, [NA])[0] == 0, q["id"])
    print("\nbalance of the access classes (exact score of a system that always answers right, or always refuses):")
    for cls in sorted(set(q["class"] for q in questions if q["class"].startswith("access") or q["class"] == "as-of")):
        xs = [q for q in questions if q["class"] == cls]
        refuse = sum(1 for q in xs if q["answer"] == [NA])
        print("  %-18s %3d questions: always answer %d, always refuse %d" % (cls, len(xs), len(xs) - refuse, refuse))
        if cls.startswith("access"):
            check("balance: access classes half refusals", abs(refuse - (len(xs) - refuse)) <= 2, cls)


def main():
    corpus, run_dir = [os.path.abspath(x) for x in sys.argv[1:3]]
    for r in sorted(os.listdir(corpus)):
        check("corpus: checkouts are clean", git(corpus, r, "status", "--porcelain", "--untracked-files=no") == "", r)
    if "--set3" in sys.argv:
        import check3
        model, questions = check3.run(corpus, run_dir, check, git)
        report(model, questions)
        return
    print("1. reach.py on facts.py:")
    check_reach_on_facts()
    model = json.load(open(os.path.join(run_dir, "org.json")))
    questions = json.load(open(os.path.join(run_dir, "questions.json")))
    check("corpus: heads are the generator's", questions["heads"] == model["heads"], "")
    for r, h in model["heads"].items():
        check("corpus: heads are the generator's", git(corpus, r, "rev-parse", "HEAD") == h, r)
    questions = questions["questions"]
    check_reach_by_hand(model)
    print("2. determinism")
    check_determinism(corpus, run_dir)
    print("3-4. the year and its oracles")
    byid, texts = check_year(model)
    check_org_questions(model, questions, byid, texts)
    print("5. code and history against git")
    check_code(corpus, model, questions)
    print("6-7. ambiguity, scoring and balance")
    check_set(questions)
    report(model, questions)


def report(model, questions):
    print("\n%-58s %7s %8s" % ("check", "checked", "failed"))
    for k in sorted(counts):
        print("%-58s %7d %8d" % (k, counts[k], failures[k]))
    cls = collections.Counter(q["class"] for q in questions)
    print("\n%d events, %d questions: %s" % (len(model["events"]), len(questions), ", ".join("%s %d" % kv for kv in sorted(cls.items()))))
    print("FAILED" if failures else "all checks passed")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
