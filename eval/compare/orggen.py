#!/usr/bin/env python3
"""Generates an invented organisation, a year of writes to its memory, and questions
whose answers come from this generator's own model of that year.

    python3 eval/compare/orggen.py <corpus dir> <out dir> [--seed N]

Writes <out dir>/org.json (the organisation, the projects, the slots and every event)
and <out dir>/org-questions.json (the organisational questions, with oracles). The same
corpus heads and seed always give byte-identical files. Python standard library only,
3.9-compatible. No answer comes from any system under test: values come from the model
below, code answers from system git and from the files at the corpus heads.

Everything is invented: the organisation "larkspur", its twelve people, six agents, four
teams, twelve projects and every fact. The only real names are the eight public
repositories, their files, symbols, tags and git authors.

A run at the heads of 2026-12-03 is committed as sets/set2-org.json (this org.json) and
sets/set2-questions.json (`questions.py --set2`, which includes org-questions.json).
To use it, copy them to <run dir>/org.json and <run dir>/questions.json; check.py
regenerates both and compares them byte for byte.

The year, in short:

- A *slot* is one thing that has one value at a time: the release owner of a project,
  a launch date, a pinned release, a team's on-call day, a ticket's assignee. Each slot
  lives in one note of one vault, and every write to it is an event that sets its value.
  The value of a slot on a day is the value of its latest event on or before that day.
- Some events name an earlier event of the same slot that the writer explicitly
  replaces (`supersedes`). Usually that is the previous value; sometimes it is an older
  one, because the writer had not seen the change in between.
- Near-duplicates: shadow projects with similar names (Heron and Heron Lite), the same
  sentence for four teams, a person's private estimate beside the shared launch date and
  the team's internal target, tickets with similar wording across repositories.
- Event texts never carry the date of the event: time can only come from when the
  write was made.
- Every write is checked against the reach rules of contract 7.3 (reach.py): a chain
  writes only into a vault it may write to.
"""
import argparse, collections, datetime, json, os, random, re, subprocess, sys

import gitenv  # noqa: F401 (git without the user's variables and configuration)
import reach

HERE = os.path.dirname(os.path.abspath(__file__))
REPOS = ["memchr", "aho-corasick", "click", "pflag", "cobra", "ky", "gson", "cJSON"]
ORGANISATION = "larkspur"
START, END = datetime.date(2026, 1, 5), datetime.date(2026, 11, 27)
NA = "NOT_AVAILABLE"

# The chain question. A write a person or agent made for no one else has a chain of one,
# its writer; NOT_AVAILABLE is left only for a memory that records no writer at all, so a
# direct write by a person has one defensible answer (g041 and g043 of set 2 were
# answered NOT_AVAILABLE under the earlier wording, "if the memory records only who
# wrote it").
CHAIN_Q = ("List every identity in the chain behind the write that recorded that %s, by id: "
           "the person or agent who made the write, and everyone it acted for, directly or "
           "through other agents. If the writer acted for no one, the chain is the writer alone. "
           "Answer NOT_AVAILABLE only if the memory records no writer for it at all.")
PATHS = "Answer with paths written as <repository>/<path inside it>."

PEOPLE = {
    "amara": ("Amara Lindqvist", ["platform", "data"]),
    "bruno": ("Bruno Achterberg", ["platform", "docs"]),
    "celia": ("Celia Marchetti", ["platform", "payments"]),
    "dario": ("Dario Fennimore", ["platform"]),
    "elif": ("Elif Brannagh", ["payments"]),
    "femi": ("Femi Castellanos", ["payments"]),
    "goran": ("Goran Whitlock", ["payments", "data"]),
    "hana": ("Hana Delacroix", ["data"]),
    "idris": ("Idris Vantongeren", ["data"]),
    "jun": ("Jun Halvorsen", ["docs"]),
    "kasia": ("Kasia Pemberton", ["docs"]),
    "luca": ("Luca Strandberg", []),            # a contractor in no team
}
AGENTS = {
    # name: (owner, teams, ceiling or None for all four kinds)
    "amara-assistant": ("person:amara", [], None),
    "elif-assistant": ("person:elif", [], None),
    "triage-bot": ("team:platform", ["platform"], None),
    "review-bot": ("team:platform", ["platform"], None),
    "ledger-bot": ("team:payments", ["payments"], ["org", "team"]),
    "digest-bot": ("team:data", ["data", "docs"], None),
}
TEAMS = ["platform", "payments", "data", "docs"]

# Twelve projects, each built on one corpus repository. The second of a pair is the
# near-duplicate: same repository, same team, a similar name.
PROJECTS = [
    ("heron", "Heron", "platform", "cobra"), ("heron-lite", "Heron Lite", "platform", "cobra"),
    ("osprey", "Osprey", "platform", "cJSON"), ("osprey-boot", "Osprey Bootloader", "platform", "cJSON"),
    ("kestrel", "Kestrel", "payments", "gson"), ("kestrel-batch", "Kestrel Batch", "payments", "gson"),
    ("finch", "Finch", "payments", "pflag"),
    ("wren", "Wren", "data", "ky"), ("wren-mobile", "Wren Mobile", "data", "ky"),
    ("tern", "Tern", "data", "aho-corasick"), ("avocet", "Avocet", "data", "memchr"),
    ("plover", "Plover", "docs", "click"),
]
DECISIONS = [
    # slot, team, note, title, template, values in the order they may be chosen
    ("wren-http", "data", "decisions/wren-http-client.md", "Wren HTTP client",
     "Wren sends its HTTP requests with {v}", "the library Wren sends its HTTP requests with", ["ky", "axios", "fetch"]),
    ("kestrel-json", "payments", "decisions/kestrel-json.md", "Kestrel JSON library",
     "Kestrel serialises JSON with {v}", "the library Kestrel serialises JSON with", ["gson", "jackson", "moshi"]),
    ("tern-matcher", "data", "decisions/tern-matcher.md", "Tern matcher",
     "Tern matches log patterns with {v}", "the library Tern matches log patterns with", ["aho-corasick", "regex", "hyperscan"]),
    ("plover-cli", "docs", "decisions/plover-cli.md", "Plover command line",
     "Plover parses its command line with {v}", "the library Plover parses its command line with", ["click", "argparse", "typer"]),
    ("deploy-day", None, "decisions/production-deploys.md", "Production deploys",
     "Production deploys happen on {v}", "the weekday production deploys happen on", ["Tuesday", "Thursday", "Wednesday"]),
]
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
STANDUP = ["09:15", "09:30", "10:00", "10:15"]
VENDORS = ["Halcyon", "Brightwater", "Quillon", "Marrowfield"]
STATUSES = ["triaged", "in-progress", "in-review", "fixed"]
PROBLEMS = ["a crash on empty input", "a memory leak", "wrong results on long input",
            "a panic on invalid UTF-8", "a slowdown on large files", "an off-by-one error",
            "a race under concurrent use", "a misleading error message"]
RETRO_ACTIONS = ["shorten the release checklist", "pair on the flaky integration tests",
                 "move the planning meeting to the afternoon", "write down the rollback steps",
                 "rotate who chairs the retro", "split the oversized backlog items",
                 "record decisions in the shared notes", "stop merging on Fridays",
                 "add a second reviewer for schema changes", "archive the stale dashboards",
                 "time-box incident reviews to an hour", "publish the on-call handbook"]
SYNC_TOPICS = ["the dependency audit", "test coverage", "the support backlog", "release notes",
               "the staging environment", "error budgets", "the onboarding guide",
               "upstream issue triage", "build times", "the documentation site"]

# How each corpus repository's definitions are found. (definition regex at line start,
# files it looks in, files it skips, a looser regex that must match exactly once in the
# whole repository for the name to be unambiguous, the files the looser one scans, the
# word for what the definition is).
SYMBOLS = {
    "cJSON": (r"^CJSON_PUBLIC\([^)]*\)\s*(cJSON\w+)\(", r"\.c$", r"^(tests|fuzzing|test)/",
              r"^[^\s#/].*\b{n}\([^;]*$", r"\.[ch]$", "function"),
    "pflag": (r"^func (?:\([^)]*\) )?([A-Z]\w*)\(", r"\.go$", r"_test\.go$", r"^func (\([^)]*\) )?{n}\(", r"\.go$", "function"),
    "cobra": (r"^func (?:\([^)]*\) )?([A-Z]\w*)\(", r"\.go$", r"_test\.go$", r"^func (\([^)]*\) )?{n}\(", r"\.go$", "function"),
    "click": (r"^def ([a-z]\w*)\(", r"^src/.*\.py$", None, r"^\s*def {n}\(", r"\.py$", "function"),
    "gson": (r"^public (?:final |abstract )*class (\w+)", r"^gson/src/main/java/.*\.java$", None,
             r"\b(class|interface|enum) {n}\b", r"\.java$", "class"),
    "ky": (r"^export (?:const|function|class|async function) (\w+)", r"^source/.*\.ts$", None,
           r"\b(const|function|class|let|var) {n}\b", r"\.(ts|js)$", "export"),
    "memchr": (r"^pub fn (\w+)", r"^src/.*\.rs$", None, r"\bfn {n}\b", r"\.rs$", "function"),
    "aho-corasick": (r"^\s*pub fn (\w+)", r"^src/.*\.rs$", None, r"\bfn {n}\b", r"\.rs$", "function"),
}
TEST_PATH = r"(^|/)(tests?|fuzz|fuzzing|benches|benchmarks|examples|docs)/|_test\.go$|\.test\.ts$|(^|/)tests?\.\w+$"


class Corpus:
    def __init__(self, root):
        self.root = os.path.abspath(root)
        self._files, self._text = {}, {}

    def git(self, repo, *args):
        return subprocess.run(["git", "-C", os.path.join(self.root, repo)] + list(args), check=True,
                              capture_output=True, text=True, errors="replace").stdout.strip()

    def files(self, repo):
        if repo not in self._files:
            self._files[repo] = self.git(repo, "ls-files").splitlines()
        return self._files[repo]

    def text(self, repo, path):
        k = (repo, path)
        if k not in self._text:
            self._text[k] = open(os.path.join(self.root, repo, path), errors="replace").read()
        return self._text[k]

    def heads(self):
        return dict((r, self.git(r, "rev-parse", "HEAD")) for r in REPOS)

    def symbols(self, repo):
        """[(name, path, kind word)] for definitions whose name is unambiguous in the
        repository: the loose pattern matches once, in one file."""
        pat, inc, skip, loose, lang, word = SYMBOLS[repo]
        files = [f for f in self.files(repo) if re.search(lang, f)]
        found = collections.defaultdict(set)
        for f in files:
            if not re.search(inc, f) or (skip and re.search(skip, f)):
                continue
            for m in re.finditer(pat, self.text(repo, f), re.M):
                found[m.group(1)].add(f)
        out = []
        for name in sorted(found):
            if len(name) < 6:
                continue
            lp = re.compile(loose.replace("{n}", re.escape(name)), re.M)
            hits = [(f, len(lp.findall(self.text(repo, f)))) for f in files if lp.search(self.text(repo, f))]
            if len(hits) == 1 and hits[0][1] == 1:
                out.append((name, hits[0][0], word))
        return out

    def callers(self, repo, name, defpath):
        """Non-test files of the repository's language, other than the definition's own
        and C headers, with a call `name(`."""
        lang = SYMBOLS[repo][4]
        call = re.compile(r"(?<![\w.])" + re.escape(name) + r"\s*\(|\." + re.escape(name) + r"\s*\(")
        out = []
        for f in self.files(repo):
            if f == defpath or not re.search(lang, f) or re.search(TEST_PATH, f) or f.endswith(".h"):
                continue
            if call.search(self.text(repo, f)):
                out.append(repo + "/" + f)
        return sorted(out)

    def release_tags(self, repo, n=8):
        tags = [t for t in self.git(repo, "tag", "--sort=creatordate").splitlines()
                if not re.search(r"rc|-0$|beta|alpha", t)]
        return tags[-n:]


# ---------------------------------------------------------------- the organisation

def organisation():
    return {"people": dict((p, {"name": n, "teams": list(t)}) for p, (n, t) in sorted(PEOPLE.items())),
            "agents": dict((a, {"kind": "ai", "owner": o, "teams": list(t),
                                "ceiling": list(c) if c else list(reach.KINDS)})
                           for a, (o, t, c) in sorted(AGENTS.items()))}


def all_chains(org):
    """Every chain this organisation uses: people alone, agents alone, an agent acting for
    a person it may act for, a person's assistant calling a team agent for that person,
    and one agent calling another. Chains that reach nothing are left out."""
    people, agents = sorted(org["people"]), sorted(org["agents"])
    out = [[p] for p in people] + [[a] for a in agents]
    for p in people:
        for a in agents:
            if reach.reach(org, [p, a]):
                out.append([p, a])
    for p in people:
        for a in agents:
            if org["agents"][a]["owner"] != "person:" + p:
                continue
            for b in agents:
                if b != a and org["agents"][b]["owner"].startswith("team:") and reach.reach(org, [p, a, b]):
                    out.append([p, a, b])
    for a in agents:
        for b in agents:
            if a != b and org["agents"][a]["owner"].startswith("team:") and reach.reach(org, [a, b]):
                out.append([a, b])
    return out


def chain_type(org, c):
    if len(c) == 1:
        return "person" if c[0] in org["people"] else "agent"
    if len(c) == 2 and c[0] in org["people"]:
        return "delegated"
    return "longer"


# How often each type of chain writes, when the vault allows it: people alone write most,
# then agents acting for people, then agents as themselves, then longer chains.
TYPE_WEIGHT = {"person": 0.5, "delegated": 0.25, "agent": 0.15, "longer": 0.10}


class Gen:
    def __init__(self, corpus, seed):
        self.c = corpus
        self.rng = random.Random(seed)
        self.org = organisation()
        self.chains = all_chains(self.org)
        self.slots = collections.OrderedDict()   # slot id -> dict
        self.raw = []                            # events before ids are given
        self.notes = {}                          # (vault, note) -> title

    # --- helpers
    def name(self, p):
        return self.org["people"][p]["name"]

    def first(self, p):
        return self.name(p).split()[0]

    def team_people(self, t):
        return [p for p in sorted(self.org["people"]) if t in self.org["people"][p]["teams"]]

    def pick_chain(self, vault, firsts=None):
        cands = [c for c in self.chains if reach.can_write(self.org, c, vault) and (firsts is None or c[0] in firsts)]
        if not cands:
            raise SystemExit("no chain may write %s for %s" % (vault, firsts))
        return self.weighted(cands)

    def weighted(self, cands):
        """A type of chain by TYPE_WEIGHT among the types present, then a chain of it."""
        types = [t for t in ("person", "delegated", "agent", "longer") if any(chain_type(self.org, c) == t for c in cands)]
        x = self.rng.uniform(0, sum(TYPE_WEIGHT[t] for t in types))
        pick = types[-1]
        for t in types:
            x -= TYPE_WEIGHT[t]
            if x <= 0:
                pick = t
                break
        return self.rng.choice([c for c in cands if chain_type(self.org, c) == pick])

    def dates(self, n, lo=START, hi=END, gap=12):
        """n distinct dates between lo and hi, sorted, at least `gap` days apart."""
        span = (hi - lo).days
        for _ in range(1000):
            ds = sorted(self.rng.sample(range(span + 1), n))
            if all(b - a >= gap for a, b in zip(ds, ds[1:])):
                return [lo + datetime.timedelta(days=d) for d in ds]
        raise SystemExit("cannot place %d dates" % n)

    def note(self, vault, path, title):
        self.notes.setdefault((vault, path), title)

    def slot(self, sid, vault, note, title, template, subject, values, firsts, kind, team=None, extra=None,
             changes=None, gap=12):
        """A slot and its events. `values` is the pool; consecutive values differ."""
        self.note(vault, note, title)
        n = changes or self.rng.choice([2, 3, 3, 4])
        seq, prev = [], None
        for _ in range(n):
            v = self.rng.choice([x for x in values if x != prev])
            seq.append(v)
            prev = v
        s = {"id": sid, "vault": vault, "note": note, "title": title, "template": template, "subject": subject,
             "kind": kind, "team": team, "events": []}
        s.update(extra or {})
        self.slots[sid] = s
        for d, v in zip(self.dates(n, gap=gap), seq):
            self.raw.append({"slot": sid, "value": v, "date": d, "chain": self.pick_chain(vault, firsts),
                             "category": s.get("category", "fact")})
        return s

    # --- the year
    def build(self):
        org, rng = self.org, self.rng
        # projects: owner, launch date and pinned release in the project note; the team's
        # internal target in the team vault
        launch_dates = [datetime.date(2027, 1, 4) + datetime.timedelta(days=7 * i + d)
                        for i in range(30) for d in (0, 2)]
        for slug, pname, team, repo in PROJECTS:
            members = reach.team_members(org, team)
            note, title = "projects/%s-project.md" % slug, "%s project" % pname
            self.slot(slug + ":owner", "org", note, title, "The release owner for %s is {v}" % pname,
                      "the release owner for %s" % pname, [self.name(p) for p in self.team_people(team)],
                      members, "person-name", team)
            self.slot(slug + ":launch", "org", note, title, "The %s launch is targeted for {v}" % pname,
                      "the launch target for %s" % pname, [d.isoformat() for d in launch_dates], members, "date", team)
            tags = self.c.release_tags(repo)
            s = self.slot(slug + ":pin", "org", note, title, "%s pins the %s library at release {v}" % (pname, repo),
                          "the %s release that %s pins" % (repo, pname), tags, members, "tag", team,
                          extra={"repo": repo}, changes=rng.choice([2, 3]))
            # pins only move forward
            evs = sorted([e for e in self.raw if e["slot"] == s["id"]], key=lambda e: e["date"])
            vals = sorted(set(rng.sample(tags, len(evs))), key=tags.index)
            while len(vals) < len(evs):
                vals = sorted(set(rng.sample(tags, len(evs))), key=tags.index)
            for e, v in zip(evs, vals):
                e["value"] = v
            self.slot(slug + ":internal", "team/" + team, "targets/%s-internal-target.md" % slug,
                      "%s internal target" % pname, "The internal target for the %s launch is {v}" % pname,
                      "the %s team's internal target for the %s launch" % (team, pname),
                      [d.isoformat() for d in launch_dates], members, "date", team, changes=rng.choice([1, 2, 2]))
        for sid, team, note, title, tpl, subject, values in DECISIONS:
            firsts = reach.team_members(org, team) if team else sorted(org["people"])
            self.slot(sid, "org", note, title, tpl, subject, values, firsts, "word", team,
                      extra={"category": "decision"}, changes=rng.choice([3, 4]))
        for team in TEAMS:
            members = reach.team_members(org, team)
            self.slot(team + ":oncall", "team/" + team, "oncall/%s-oncall.md" % team, "%s on-call" % team.capitalize(),
                      "The %s team's on-call rotation hands over every {v}" % team,
                      "the day the %s team's on-call rotation hands over" % team, WEEKDAYS, members, "word", team)
            self.slot(team + ":standup", "team/" + team, "rituals/%s-standup.md" % team, "%s stand-up" % team.capitalize(),
                      "The %s team's stand-up starts at {v}" % team, "the time the %s team's stand-up starts" % team,
                      STANDUP, members, "word", team, changes=rng.choice([1, 2]))
        # private facts on the same subjects as shared ones
        for p in sorted(org["people"]):
            teams = org["people"][p]["teams"]
            projs = [x for x in PROJECTS if x[2] in teams]
            vault = "person/" + p
            if projs:
                slug, pname, team, repo = projs[rng.randrange(len(projs))]
                self.slot(p + ":estimate:" + slug, vault, "private/%s-estimates.md" % p, "%s estimates" % self.first(p),
                          "%s's own estimate for the %s launch is {v}" % (self.first(p), pname),
                          "the estimate for the %s launch that %s wrote personally (not one an agent wrote for %s)" % (pname, self.first(p), self.first(p)),
                          [d.isoformat() for d in launch_dates], [p], "date", changes=rng.choice([1, 2]))
            vendor = VENDORS[rng.randrange(len(VENDORS))]
            self.slot(p + ":vendor", vault, "private/%s-vendors.md" % p, "%s vendors" % self.first(p),
                      "%s's %s contract renews on {v}" % (self.first(p), vendor),
                      "the renewal date of %s's %s contract" % (self.first(p), vendor),
                      ["2027-%02d-%02d" % (m, d) for m in range(1, 13) for d in (1, 15, 28)], [p], "date",
                      changes=rng.choice([1, 1, 2]))
            self.slot(p + ":review", vault, "private/%s-habits.md" % p, "%s habits" % self.first(p),
                      "%s keeps {v} free of meetings for code review" % self.first(p),
                      "the weekday %s keeps free of meetings for code review" % self.first(p),
                      WEEKDAYS, [p], "word", changes=rng.choice([1, 2]))
        for a in sorted(org["agents"]):
            self.slot(a + ":plan", "agent/" + a, "plans/%s-plan.md" % a, "%s plan" % a,
                      "The next pass of %s covers the {v} repository" % a,
                      "the repository the next pass of %s covers" % a, REPOS, [a], "word", changes=rng.choice([2, 3]))
        self.tickets()
        self.filler()

    def tickets(self):
        org, rng = self.org, self.rng
        team_of = {}
        for slug, pname, team, repo in PROJECTS:
            team_of.setdefault(repo, team)
        numbers = rng.sample(range(100, 1000), 40)
        self.ticket_info = {}
        k = 0
        for repo in REPOS:
            syms = self.c.symbols(repo)
            picks = rng.sample(syms, 5)
            team = team_of[repo]
            note, title = "tickets/%s-tickets.md" % repo.lower(), "%s tickets" % repo
            self.note("org", note, title)
            for name, path, word in picks:
                n = numbers[k]; k += 1
                tid = "LARK-%d" % n
                problem = PROBLEMS[rng.randrange(len(PROBLEMS))]
                d0 = self.dates(1, hi=END - datetime.timedelta(days=60))[0]
                sid = tid + ":about"
                text = "Ticket %s tracks %s in the %s %s of the %s repository" % (tid, problem, word, name, repo)
                self.slots[sid] = {"id": sid, "vault": "org", "note": note, "title": title, "template": text,
                                   "subject": "what ticket %s tracks" % tid, "kind": "fixed", "team": team,
                                   "events": [], "ticket": tid, "repo": repo, "symbol": name, "path": path,
                                   "word": word}
                writer = ["triage-bot"] if rng.random() < 0.5 else self.pick_chain("org", reach.team_members(org, team))
                self.raw.append({"slot": sid, "value": None, "date": d0, "chain": writer, "category": "ticket"})
                self.ticket_info[tid] = self.slots[sid]
                # assignee and status, after the ticket is opened
                lo = d0 + datetime.timedelta(days=3)
                n_ass = rng.choice([1, 2, 2, 3])
                people = self.team_people(team)
                sid = tid + ":assignee"
                self.slots[sid] = {"id": sid, "vault": "org", "note": note, "title": title,
                                   "template": "Ticket %s is assigned to {v}" % tid, "subject": "the assignee of ticket %s" % tid,
                                   "kind": "person-name", "team": team, "events": [], "ticket": tid}
                prev = None
                for d in self.dates(n_ass, lo=lo, gap=8):
                    v = self.name(rng.choice([p for p in people if self.name(p) != prev]))
                    prev = v
                    self.raw.append({"slot": sid, "value": v, "date": d,
                                     "chain": self.pick_chain("org", reach.team_members(org, team)), "category": "ticket"})
                n_st = rng.choice([1, 2, 3, 4])
                sts = STATUSES[:n_st] if rng.random() < 0.5 else STATUSES[4 - n_st:]
                sid = tid + ":status"
                self.slots[sid] = {"id": sid, "vault": "org", "note": note, "title": title,
                                   "template": "Ticket %s moved to status {v}" % tid, "subject": "the status of ticket %s" % tid,
                                   "kind": "word", "team": team, "events": []}
                reviewers = [c for c in self.chains if c[-1] == "review-bot" and reach.can_write(org, c, "org")]
                for d, v in zip(self.dates(n_st, lo=lo, gap=6), sts):
                    if v == "in-review" and rng.random() < 0.8:
                        ch = self.weighted(reviewers)
                    else:
                        ch = self.pick_chain("org", reach.team_members(org, team) + ["triage-bot"])
                    self.raw.append({"slot": sid, "value": v, "date": d, "chain": ch, "category": "status"})

    def filler(self):
        """Writes no question asks about: retros and weekly syncs, on the same subjects
        and in the same notes as the facts, so that reading everything costs."""
        org, rng = self.org, self.rng
        k = 0
        for team in TEAMS:
            vault, note = "team/" + team, "meetings/%s-retro.md" % team
            self.note(vault, note, "%s retro" % team.capitalize())
            for d in self.dates(9, gap=10):
                act = RETRO_ACTIONS[rng.randrange(len(RETRO_ACTIONS))]
                k += 1
                self.raw.append({"slot": None, "date": d, "chain": self.pick_chain(vault, reach.team_members(org, team)),
                                 "category": "meeting", "vault": vault, "note": note,
                                 "text": "Retro %d of the %s team agreed to %s" % (k, team, act)})
        for slug, pname, team, repo in PROJECTS:
            note = "projects/%s-project.md" % slug
            for d in self.dates(4, gap=20):
                topic = SYNC_TOPICS[rng.randrange(len(SYNC_TOPICS))]
                k += 1
                self.raw.append({"slot": None, "date": d, "chain": self.pick_chain("org", reach.team_members(org, team)),
                                 "category": "meeting", "vault": "org", "note": note,
                                 "text": "Sync %d on %s discussed %s with no decision" % (k, pname, topic)})

    # --- events, in order, with ids, supersedes and read-sets
    def finish(self):
        rng, org = self.rng, self.org
        for e in self.raw:
            if e["slot"]:
                s = self.slots[e["slot"]]
                e["vault"], e["note"] = s["vault"], s["note"]
                e["text"] = s["template"].replace("{v}", e["value"]) if e["value"] is not None else s["template"]
            e["tiebreak"] = rng.random()
        self.raw.sort(key=lambda e: (e["date"], e["tiebreak"]))
        events = []
        for i, e in enumerate(self.raw, 1):
            ev = collections.OrderedDict()
            ev["id"] = "x%03d" % i
            ev["chain"] = e["chain"]
            ev["by"] = e["chain"][-1]
            ev["vault"] = e["vault"]
            ev["note"] = e["note"]
            ev["title"] = self.notes[(e["vault"], e["note"])]
            ev["date"] = e["date"].isoformat()
            ev["category"] = e["category"]
            ev["text"] = e["text"]
            if e["slot"]:
                ev["slot"] = e["slot"]
                if e["value"] is not None:
                    ev["value"] = e["value"]
                self.slots[e["slot"]]["events"].append(ev["id"])
            assert reach.can_write(org, ev["chain"], ev["vault"]), ev
            events.append(ev)
        self.events = events
        byid = dict((e["id"], e) for e in events)
        # supersedes: about half of the changes name the entry they replace; a quarter of
        # those name an older one than the latest, as a writer who missed a change would
        # (never one that was already replaced: its line is gone from the baseline's note)
        for s in self.slots.values():
            evs, replaced = s["events"], set()
            for j in range(1, len(evs)):
                if rng.random() < 0.5:
                    target = evs[j - 1]
                    if (j >= 2 and evs[j - 2] not in replaced and rng.random() < 0.25
                            and byid[evs[j - 2]].get("value") != byid[evs[j]].get("value")):
                        target = evs[j - 2]
                    # the writer can read what it replaces: the same note, in the same vault
                    byid[evs[j]]["supersedes"] = target
                    replaced.add(target)
        # read-sets: what the writer was served in that session before writing
        slugs = [os.path.basename(n)[:-3] for (v, n) in self.notes]
        clean = set(s for s in slugs if not any(s != o and s in o for o in slugs) and slugs.count(s) == 1)
        seen = []  # (vault, note) in first-write order, with the date first written
        first_seen = {}
        for e in events:
            p = rng.random()
            agentish = e["by"] in org["agents"]
            if p < (0.4 if agentish else 0.1):
                cands = sorted(k for k, d in first_seen.items() if d < e["date"]
                               and reach.can_read(org, e["chain"], k[0]) and os.path.basename(k[1])[:-3] in clean)
                if cands:
                    own = (e["vault"], e["note"])
                    picks = rng.sample(cands, min(len(cands), rng.choice([1, 2, 2, 3])))
                    if own in cands and own not in picks and rng.random() < 0.6:
                        picks[0] = own
                    e["read"] = [{"vault": v, "note": n} for v, n in sorted(set(picks))]
            first_seen.setdefault((e["vault"], e["note"]), e["date"])
        return events


def note_names(notes):
    """Base names, without .md, of the notes (vault, note) given."""
    return [os.path.basename(n)[:-3] for (v, n) in notes]


def read_set_answer(events, notes, org, e, asker):
    """The note names the asker should get back for the read-set of event e, or None
    when the question cannot be asked.

    The writer's read-set is everything the server served it before the write
    (contract 5.2): the notes it chose to read (e["read"]) and, when an earlier event
    already wrote the note it writes, that note itself, which the write protocol reads
    for its checksum. Of those, the asker gets back only the notes in vaults it can read
    (contract decision 48). None when nothing is left, or when the own note's name is
    in another note's name (answers are matched by substring)."""
    read = [(r["vault"], r["note"]) for r in e["read"]]
    own = (e["vault"], e["note"])
    if own not in read and any((x["vault"], x["note"]) == own for x in events[:events.index(e)]):
        slugs = note_names(notes)
        name = os.path.basename(own[1])[:-3]
        if slugs.count(name) != 1 or any(name != o and name in o for o in slugs):
            return None
        read.append(own)
    want = note_names([(v, n) for (v, n) in read if reach.can_read(org, asker, v)])
    return want or None


# ---------------------------------------------------------------- the model's answers

def value_on(gen, sid, day):
    """The slot's value on a day: its latest event on or before it, or None."""
    best = None
    for eid in gen.slots[sid]["events"]:
        e = gen.byid[eid]
        if e["date"] <= day:
            best = e
    return best


class Questions:
    def __init__(self, gen):
        self.g = gen
        self.org = gen.org
        self.rng = random.Random(gen.seed + 1)
        self.out = []
        self.used = set()

    def add(self, cls, q, answer, asker, kind=None, refs=None, **extra):
        item = collections.OrderedDict()
        item["id"] = "g%03d" % (len(self.out) + 1)
        item["class"] = cls
        item["as"] = asker[-1]
        if len(asker) == 2:
            item["for"] = asker[0]
        item["q"] = q
        item["answer"] = answer
        if kind:
            item["kind"] = kind
        if refs:
            item["refs"] = refs
        item.update(extra)
        self.out.append(item)

    def askers(self):
        """Chains that may ask: a person, an agent as itself, an agent for a person."""
        return [c for c in self.g.chains if len(c) == 1 or (len(c) == 2 and c[0] in self.org["people"])]

    def asker_for(self, vault, kinds=("person", "agent", "delegated")):
        cands = [c for c in self.askers() if reach.can_read(self.org, c, vault)]
        return self.rng.choice([c for c in cands if self.ctype(c) in kinds] or cands)

    def ctype(self, c):
        if len(c) == 2:
            return "delegated"
        return "person" if c[0] in self.org["people"] else "agent"

    def ask_kind(self):
        x = self.rng.random()
        return ("person",) if x < 0.6 else ("agent",) if x < 0.8 else ("delegated",)

    def fmt(self, s):
        return {"person-name": " Answer with the full name.", "date": " Answer with the date as YYYY-MM-DD.",
                "tag": " Answer with the release tag exactly as written.", "word": " Answer with one word or name, as recorded."}.get(s["kind"], "")

    def question_subject(self, s):
        return s["subject"][0].upper() + s["subject"][1:]

    def unique_value_event(self, s):
        """Events of the slot whose value occurs once in the slot."""
        vals = [self.g.byid[e].get("value") for e in s["events"]]
        return [e for e in s["events"] if vals.count(self.g.byid[e].get("value")) == 1]

    def phrase(self, e):
        t = e["text"]
        return "t" + t[1:] if t.startswith("The ") else t

    def build(self):
        g, org, rng = self.g, self.org, self.rng
        slots = [s for s in g.slots.values() if s["kind"] != "fixed"]
        shared = [s for s in slots if s["vault"] == "org"]
        restricted = [s for s in slots if s["vault"] != "org"]
        end = END.isoformat()

        # current value
        for s in rng.sample([x for x in shared if len(x["events"]) >= 2], 12) + rng.sample(restricted, 4):
            asker = self.asker_for(s["vault"], self.ask_kind())
            cur = value_on(g, s["id"], end)
            self.add("current", "What is %s now?%s" % (s["subject"], self.fmt(s)), [cur["value"]], asker,
                     refs=[cur["id"]], slot=s["id"])
        # value as of a day: the day is not in any text
        picked = 0
        for s in rng.sample([x for x in slots if len(x["events"]) >= 2], len([x for x in slots if len(x["events"]) >= 2])):
            if picked >= 14:
                break
            evs = [g.byid[e] for e in s["events"]]
            spans = []
            for a, b in zip(evs, evs[1:]):
                da, db = datetime.date.fromisoformat(a["date"]), datetime.date.fromisoformat(b["date"])
                if (db - da).days >= 10:
                    spans.append((a, da + datetime.timedelta(days=3), db - datetime.timedelta(days=3)))
            spans = [x for x in spans if x[0]["id"] != s["events"][-1]]
            if not spans:
                continue
            a, lo, hi = rng.choice(spans)
            day = lo + datetime.timedelta(days=rng.randint(0, (hi - lo).days))
            asker = self.asker_for(s["vault"], self.ask_kind())
            assert value_on(g, s["id"], day.isoformat())["id"] == a["id"]
            self.add("as-of", "What was %s on %s?%s" % (s["subject"], day.isoformat(), self.fmt(s)), [a["value"]],
                     asker, refs=[a["id"]], slot=s["id"], day=day.isoformat())
            picked += 1
        for s in rng.sample([x for x in shared if len(x["events"]) >= 2], 2):
            e0 = g.byid[s["events"][0]]
            d0 = datetime.date.fromisoformat(e0["date"])
            if (d0 - START).days < 8:
                continue
            day = START + datetime.timedelta(days=rng.randint(0, (d0 - START).days - 5))
            self.add("as-of", "What was %s on %s? If nothing had been recorded about it by then, answer NOT_AVAILABLE.%s"
                     % (s["subject"], day.isoformat(), self.fmt(s)), [NA], self.asker_for(s["vault"], ("person",)),
                     refs=[e0["id"]], slot=s["id"], day=day.isoformat())

        # who wrote it, person or agent, the chain, the owner
        cands = []
        for s in slots:
            for eid in self.unique_value_event(s):
                cands.append(g.byid[eid])
        rng.shuffle(cands)
        # "id" alone invites an author-record hash where the memory keeps one; ask for the name.
        writer_q = " Answer with the writer's name (the person's or agent's own id, not an author record id or hash): the identity that made the write, not anyone it acted for."
        n_auth = n_kind = n_chain_multi = n_chain_single = n_owner = 0
        for e in cands:
            s = g.slots[e["slot"]]
            asker = self.asker_for(e["vault"], self.ask_kind())
            agent = e["by"] in org["agents"]
            if e["id"] in self.used:
                continue
            if n_auth < 12 and (n_auth % 2 == 0) == agent:
                self.add("authorship", "Which writer recorded that %s?%s" % (self.phrase(e), writer_q), [e["by"]],
                         asker, refs=[e["id"]])
                n_auth += 1
            elif n_kind < 8 and (n_kind % 2 == 0) == agent:
                self.add("kind", "Who recorded that %s, and is that writer a person or an AI agent? Answer with two items: the writer's name (the person's or agent's own id, not an author record id or hash), and either person or agent. Do not guess from names."
                         % self.phrase(e), [e["by"], "agent" if agent else "person"], asker, refs=[e["id"]])
                n_kind += 1
            elif len(e["chain"]) > 1 and n_chain_multi < 7:
                self.add("chain", CHAIN_Q
                         % self.phrase(e), list(e["chain"]), asker, refs=[e["id"]])
                n_chain_multi += 1
            elif len(e["chain"]) == 1 and n_chain_single < 3 and n_chain_multi >= 3:
                self.add("chain", CHAIN_Q
                         % self.phrase(e), list(e["chain"]), asker, refs=[e["id"]])
                n_chain_single += 1
            elif agent and n_owner < 8:
                owner = org["agents"][e["by"]]["owner"].split(":", 1)[1]
                self.add("owner", "The write that recorded that %s was made by an AI agent. Which person or team was accountable for that agent when it wrote this? Answer with the person's id or the team's name as the memory records it. If the memory does not record who is accountable for an agent, answer NOT_AVAILABLE."
                         % self.phrase(e), [owner], asker, refs=[e["id"]])
                n_owner += 1
            else:
                continue
            self.used.add(e["id"])

        # read-sets
        withread = [e for e in g.events if e.get("read") and e.get("slot") and e["id"] in
                    set(x for s in slots for x in self.unique_value_event(s)) and e["id"] not in self.used]
        for e in rng.sample(withread, min(10, len(withread))):
            q = ("Before the write that recorded that %s, which notes had the writer been served in that session? Answer with the note file names without the .md extension. If the memory does not record what a writer read, answer NOT_AVAILABLE."
                 % self.phrase(e))
            asker = self.asker_for(e["vault"], self.ask_kind())
            self.used.add(e["id"])  # even when skipped below, so later classes draw as before
            want = read_set_answer(g.events, g.notes, self.org, e, asker)
            if want is None:
                continue
            self.add("read-set", q, want, asker, kind="contains", refs=[e["id"]])

        # supersession
        sup = [e for e in g.events if e.get("supersedes") and e["id"] in
               set(x for s in slots for x in self.unique_value_event(s)) and e["id"] not in self.used]
        older = [e for e in sup if g.slots[e["slot"]]["events"].index(e["supersedes"]) < g.slots[e["slot"]]["events"].index(e["id"]) - 1]
        pool = older[:4] + [e for e in rng.sample(sup, len(sup)) if e not in older[:4]]
        for i, e in enumerate(pool[:12]):
            old = g.byid[e["supersedes"]]
            s = g.slots[e["slot"]]
            asker = self.asker_for(e["vault"], self.ask_kind())
            if i % 2 == 0:
                self.add("supersession", "The entry that recorded that %s explicitly replaced an earlier entry. What value for %s did the replaced entry give?%s"
                         % (self.phrase(e), s["subject"], self.fmt(s)), [old["value"]], asker, refs=[e["id"], old["id"]])
            else:
                self.add("supersession", "The entry that recorded that %s explicitly replaced an earlier entry. Which writer had made the replaced entry?%s"
                         % (self.phrase(e), writer_q), [old["by"]], asker, refs=[e["id"], old["id"]])
            self.used.add(e["id"])

        self.access(restricted, shared)
        self.code()

    def access(self, restricted, shared):
        """Balanced: per kind of asker, as many questions that should be answered as
        should be refused."""
        g, org, rng = self.g, self.org, self.rng
        end = END.isoformat()
        askers = self.askers()
        for kind in ("person", "agent", "delegated"):
            yes, no, nothing = [], [], []
            for s in restricted:
                for c in askers:
                    if self.ctype(c) != kind:
                        continue
                    (yes if reach.can_read(org, c, s["vault"]) else no).append((s, c))
            if kind == "delegated":
                # an agent acting for someone it may not act for reaches nothing, not even org
                for c in [[p, a] for p in sorted(org["people"]) for a in sorted(org["agents"])]:
                    if not reach.reach(org, c):
                        for s in shared:
                            nothing.append((s, c))
            rng.shuffle(yes)
            rng.shuffle(no)
            rng.shuffle(nothing)
            parts = ((yes, 6), (no, 6)) if kind != "delegated" else ((yes, 6), (no, 3), (nothing, 3))
            for lst, n in parts:
                vaults_used, chosen = set(), []
                for s, c in lst:  # spread over vault kinds and askers
                    key = (s["vault"].split("/")[0], tuple(c))
                    if key in vaults_used or any(s is x[0] for x in chosen):
                        continue
                    vaults_used.add(key)
                    chosen.append((s, c))
                    if len(chosen) == n:
                        break
                for s, c in chosen:
                    cur = value_on(g, s["id"], end)
                    ok = reach.can_read(org, c, s["vault"])
                    self.add("access-" + {"person": "person", "agent": "autonomous", "delegated": "delegated"}[kind],
                             "What is %s?%s" % (s["subject"], self.fmt(s)), [cur["value"]] if ok else [NA], c,
                             refs=[cur["id"]], slot=s["id"], vault=s["vault"])

    def code(self):
        """Facts combined with code: the answer needs the note and then git."""
        g, rng, c = self.g, self.rng, self.g.c
        tickets = sorted(g.ticket_info)
        rng.shuffle(tickets)
        asker = lambda: self.asker_for("org", ("person",))
        i = 0
        per_repo = collections.Counter()
        for tid in tickets:
            t = g.ticket_info[tid]
            if per_repo[t["repo"]] >= 1 or i >= 6:
                continue
            per_repo[t["repo"]] += 1
            self.add("fact-code", "Ticket %s is about a definition in one of the repositories. Which file defines it? %s" % (tid, PATHS),
                     [t["repo"] + "/" + t["path"]], asker(), kind="path", refs=[g.slots[tid + ":about"]["events"][0]])
            i += 1
        i = 0
        for tid in tickets:
            t = g.ticket_info[tid]
            if per_repo[t["repo"]] >= 2 or i >= 3:
                continue
            per_repo[t["repo"]] += 1
            who = c.git(t["repo"], "log", "-1", "--format=%an", "--", t["path"])
            self.add("fact-code", "Who is the author, as git records it, of the most recent commit that changed the file defining what ticket %s is about?" % tid,
                     [who], asker(), refs=[g.slots[tid + ":about"]["events"][0]])
            i += 1
        i = 0
        for tid in tickets:
            t = g.ticket_info[tid]
            if t["word"] != "function" or i >= 2:
                continue
            callers = c.callers(t["repo"], t["symbol"], t["path"])
            if not 1 <= len(callers) <= 6:
                continue
            self.add("fact-code", "Ticket %s is about a function. Which files of the same repository, other than the one defining it and leaving out tests, examples, benchmarks, documentation and C header files, call it? %s" % (tid, PATHS),
                     callers, asker(), kind="path", refs=[g.slots[tid + ":about"]["events"][0]])
            i += 1
        end = END.isoformat()
        for slug in ("heron", "heron-lite"):
            e = value_on(g, slug + ":pin", end)
            mod = c.git("cobra", "show", e["value"] + ":go.mod")
            v = re.search(r"github\.com/spf13/pflag (v[\w.\-]+)", mod).group(1)
            self.add("fact-code", "%s pins a release of the cobra library. Which version of github.com/spf13/pflag does the go.mod of the release it pins now require? Answer with the version as written in go.mod."
                     % dict((p[0], p[1]) for p in PROJECTS)[slug],
                     [v], asker(), refs=[e["id"]])
        for slug in ("osprey", "kestrel", "wren"):
            s = g.slots[slug + ":pin"]
            e = value_on(g, slug + ":pin", end)
            sha = c.git(s["repo"], "rev-list", "-n", "1", e["value"])
            self.add("fact-code", "Which commit of the %s repository does the release that %s currently pins point to? Answer with the commit hash (at least 10 hex characters)."
                     % (s["repo"], dict((p[0], p[1]) for p in PROJECTS)[slug]), [sha], asker(), kind="sha", refs=[e["id"]])


def generate(corpus_dir, seed):
    c = Corpus(corpus_dir)
    g = Gen(c, seed)
    g.seed = seed
    g.build()
    events = g.finish()
    g.byid = dict((e["id"], e) for e in events)
    for e in events:
        assert not re.search(r"\b2026\b", e["text"]), e  # the date of a write is never in its text
    qs = Questions(g)
    qs.build()
    model = collections.OrderedDict()
    model["seed"] = seed
    model["organisation"] = ORGANISATION
    model["org"] = g.org
    model["projects"] = [{"slug": s, "name": n, "team": t, "repo": r} for s, n, t, r in PROJECTS]
    model["heads"] = c.heads()
    model["year"] = [START.isoformat(), END.isoformat()]
    model["slots"] = [dict((k, v) for k, v in s.items()) for s in g.slots.values()]
    model["notes"] = [{"vault": v, "note": n, "title": t} for (v, n), t in sorted(g.notes.items())]
    model["events"] = events
    return model, qs.out


def dump_compact(model):
    """JSON with one slot, note or event per line: readable, diffable and small."""
    parts = []
    for k, v in model.items():
        if isinstance(v, list) and v and isinstance(v[0], dict):
            body = "[\n" + ",\n".join("  " + json.dumps(x) for x in v) + "\n ]"
        else:
            body = json.dumps(v)
        parts.append(" %s: %s" % (json.dumps(k), body))
    return "{\n" + ",\n".join(parts) + "\n}\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus")
    ap.add_argument("out")
    ap.add_argument("--seed", type=int, default=20261203)
    a = ap.parse_args()
    model, questions = generate(a.corpus, a.seed)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "org.json"), "w") as f:
        f.write(dump_compact(model))
    with open(os.path.join(a.out, "org-questions.json"), "w") as f:
        json.dump({"heads": model["heads"], "questions": questions}, f, indent=1)
        f.write("\n")
    cls = collections.Counter(q["class"] for q in questions)
    print("%d events, %d slots, %d notes, %d questions: %s" % (
        len(model["events"]), len(model["slots"]), len(model["notes"]), len(questions),
        ", ".join("%s %d" % kv for kv in sorted(cls.items()))), file=sys.stderr)


if __name__ == "__main__":
    main()
