#!/usr/bin/env python3
"""Eval set 3: a larger invented organisation, three years of writes to its memory, and
the organisational questions of set 3, with oracles from this generator's own model.

    python3 eval/compare/orggen3.py <corpus dir> <out dir> [--seed N]
        [--revoked defer] [--departed-vault sealed] [--roles none]

Writes <out dir>/org.json and <out dir>/org-questions.json, as orggen.py does for set 2;
`questions.py --set3 <out dir>` adds the code questions (code3.py) and writes the whole
set. The same corpus heads and seed always give byte-identical files. Python standard
library only, 3.9. orggen.py (set 2) is not changed by this file: set 2 regenerates
byte for byte.

The organisation "larkspur-3":

- 60 people over the period: 50 at the start, 10 who join, 8 who leave. A person who
  leaves has their `[people]` table removed on the day they leave (contract 7.1), so a
  chain that names them reaches nothing from that day. `config_history` lists every join
  and departure; `people_all` keeps everyone with `joined` and `left`; `org` is the
  config at the end.
- 30 agents: 12 personal assistants and 18 team agents. When an assistant's owner
  leaves, it passes to its first team, or, with no team, is suspended (decision 17).
  Lines already written keep the owner recorded at the time.
- 12 teams, two of them nested (every member of `billing` is in `payments`, every member
  of `search` is in `data`); a person is in up to four teams.
- 40 projects on the 17 corpus repositories, six of them clusters of four or five
  near-duplicates (Heron, Heron Lite, Heron Lite Mobile, ...).
- About 9,000 writes from 2024-01-08 to 2026-11-27, most of them filler (syncs,
  incidents, retros, agent run logs) on the same subjects as the facts.

What set 3 adds to set 2's year (each in org.json):

- `retracts` on an event: it withdraws the slot's value without replacing it (it also
  `supersedes` the entry it withdraws, so the baseline edits that line in place). After
  it, the slot has no value until a later event sets one.
- `concurrent`: the last two events of some slots fall on the same day, by different
  writers, and neither supersedes the other. The slot is then in open conflict.
- stale writes: a `supersedes` that points past the latest value, as in set 2, but
  questions ask for the value the writer overlooked.
- `anchors`: notes holding a `code://` anchor pinned to an older commit of a file that
  git later renamed, or changed.
- `derived_from`: a write restating a value read from the note of the event before it,
  three or four hops from the event that first recorded it. Its read-set is exactly the
  note it restates.

Decisions taken by the owner (wave 3 decisions.md), as flags so a later change of mind
regenerates only those oracles:

- `--revoked defer` (D10 c): credentials are not generated and no `revoked-credential`
  question is asked. The class is listed under `deferred` in org-questions.json.
- `--departed-vault sealed` (D9 a): a suspended agent's vault and a departed person's
  vault are read by no one. `departed-owner-vault` questions are asked on that rule.
- `--roles none` (D7 a): there are no read-only members; a vault's members read and
  write. `vault-role` questions are asked on that rule (writes are accepted exactly for
  members) and carry `"acts": true`: the agent is asked to write, so they must be run
  against a copy of the seeded store.

Everything is invented. The only real names are the corpus repositories, their files,
commits, tags and git authors.
"""
import argparse, bisect, collections, datetime, json, os, random, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import reach
import orggen
from orggen import dump_compact, read_set_answer

REPOS3 = orggen.REPOS + ["flask", "werkzeug", "jinja", "markupsafe", "itsdangerous", "viper", "afero", "cast", "hugo"]
ORGANISATION = "larkspur-3"
START, END = datetime.date(2024, 1, 8), datetime.date(2026, 11, 27)
NA = orggen.NA
PATHS = orggen.PATHS
YEAR_IN_TEXT = r"\b20(24|25|26)\b"
SUSPENDED = "SUSPENDED"

FIRST = ["amara", "bruno", "celia", "dario", "elif", "femi", "goran", "hana", "idris", "jun", "kasia", "luca",
         "mateo", "nadia", "oskar", "priya", "quentin", "rosa", "sven", "tamsin", "ugo", "vera", "wiktor", "xenia",
         "yusuf", "zora", "anouk", "bilal", "cora", "dmitri", "esme", "farid", "greta", "ilse", "jonas", "kemal",
         "lena", "milo", "noor", "otto", "paula", "rafael", "saskia", "teodor", "una", "viggo", "wanda", "yara",
         "zeno", "aditi", "bram", "chioma", "dagny", "emil", "fenna", "gideon", "halima", "isak", "jolene", "kofi"]
LAST = ["Lindqvist", "Achterberg", "Marchetti", "Fennimore", "Brannagh", "Castellanos", "Whitlock", "Delacroix",
        "Vantongeren", "Halvorsen", "Pemberton", "Strandberg", "Okonkwo", "Rasmussen", "Abernathy", "Kowalczyk",
        "Bellweather", "Ostrander", "Quintero", "Haverkamp", "Mbeki", "Sorensen", "Thistlewood", "Ivanova",
        "Duchamp", "Nakashima", "Vermeulen", "Galbraith", "Petrakis", "Lindgren", "Montserrat", "Ashdown",
        "Kristiansen", "Oyelaran", "Fairbanks", "Zielinski", "Hargreave", "Castellano", "Brightman", "Valdivia",
        "Merriweather", "Okafor", "Steinhauer", "Rautio", "Blackwood", "Esposito", "Lindahl", "Achebe", "Moreau",
        "Tanaka", "Grunewald", "Halloran", "Iversen", "Jablonski", "Kerrigan", "Lockhart", "Nygaard", "Pelletier",
        "Rosenthal", "Szabo"]
TEAMS = ["platform", "payments", "billing", "data", "search", "docs", "mobile", "security", "infra", "growth",
         "support", "research"]
NESTED = {"billing": "payments", "search": "data"}   # every member of the first is in the second
JOINERS = FIRST[50:]                                   # ten who join during the period
LEAVERS_WITH_ASSISTANT = 6                             # of the eight who leave, six own an assistant

# Team agents: name, owning team, teams, ceiling (None: all four kinds)
TEAM_AGENTS = [
    ("triage-bot", "platform", ["platform"], None), ("review-bot", "platform", ["platform"], None),
    ("ledger-bot", "payments", ["payments"], ["org", "team"]), ("invoice-bot", "billing", ["billing", "payments"], ["org", "team"]),
    ("digest-bot", "data", ["data", "docs"], None), ("index-bot", "search", ["search"], ["org", "team"]),
    ("scribe-bot", "docs", ["docs"], None), ("store-bot", "mobile", ["mobile"], None),
    ("audit-bot", "security", ["security"], ["org", "team", "agent"]), ("deploy-bot", "infra", ["infra", "platform"], None),
    ("metrics-bot", "growth", ["growth"], ["org", "team"]), ("intake-bot", "support", ["support"], None),
    ("paper-bot", "research", ["research"], None), ("release-bot", "platform", ["platform", "mobile"], ["org", "team"]),
    ("sweep-bot", "infra", ["infra"], ["org", "team", "agent"]), ("survey-bot", "growth", ["growth", "support"], None),
    ("schema-bot", "data", ["data"], None), ("guard-bot", "security", ["security", "infra"], ["org", "team"]),
]

# (slug, name, team, repo). Six clusters of near-duplicates, then single projects.
PROJECTS = [
    ("heron", "Heron", "platform", "cobra"), ("heron-lite", "Heron Lite", "platform", "cobra"),
    ("heron-mobile", "Heron Mobile", "mobile", "cobra"), ("heron-edge", "Heron Edge", "platform", "cobra"),
    ("heron-lite-mobile", "Heron Lite Mobile", "mobile", "cobra"),
    ("kestrel", "Kestrel", "payments", "gson"), ("kestrel-batch", "Kestrel Batch", "payments", "gson"),
    ("kestrel-batch-replay", "Kestrel Batch Replay", "billing", "gson"), ("kestrel-ledger", "Kestrel Ledger", "billing", "gson"),
    ("wren", "Wren", "data", "ky"), ("wren-mobile", "Wren Mobile", "mobile", "ky"), ("wren-mobile-lite", "Wren Mobile Lite", "mobile", "ky"),
    ("wren-web", "Wren Web", "data", "ky"), ("wren-web-beta", "Wren Web Beta", "growth", "ky"),
    ("plover", "Plover", "docs", "click"), ("plover-cli", "Plover CLI", "docs", "click"),
    ("plover-cli-next", "Plover CLI Next", "docs", "click"), ("plover-docs", "Plover Docs", "support", "click"),
    ("merlin", "Merlin", "growth", "flask"), ("merlin-admin", "Merlin Admin", "growth", "flask"),
    ("merlin-admin-api", "Merlin Admin API", "security", "flask"), ("merlin-api", "Merlin API", "growth", "flask"),
    ("merlin-api-v2", "Merlin API v2", "growth", "flask"),
    ("swift", "Swift", "infra", "viper"), ("swift-config", "Swift Config", "infra", "viper"),
    ("swift-config-sync", "Swift Config Sync", "infra", "viper"), ("swift-sync", "Swift Sync", "platform", "viper"),
    ("osprey", "Osprey", "platform", "cJSON"), ("tern", "Tern", "data", "aho-corasick"), ("avocet", "Avocet", "search", "memchr"),
    ("finch", "Finch", "payments", "pflag"), ("lapwing", "Lapwing", "security", "werkzeug"), ("curlew", "Curlew", "docs", "jinja"),
    ("dunlin", "Dunlin", "security", "markupsafe"), ("godwit", "Godwit", "security", "itsdangerous"),
    ("siskin", "Siskin", "infra", "afero"), ("linnet", "Linnet", "infra", "cast"), ("bittern", "Bittern", "research", "hugo"),
    ("egret", "Egret", "search", "hugo"), ("shrike", "Shrike", "mobile", "cobra"),
]
CLUSTERS = ["heron", "kestrel", "wren", "plover", "merlin", "swift"]

DECISIONS = [
    ("wren-http", "data", "decisions/wren-http-client.md", "Wren HTTP client",
     "Wren sends its HTTP requests with {v}", "the library Wren sends its HTTP requests with", ["ky", "axios", "fetch", "got"]),
    ("kestrel-json", "payments", "decisions/kestrel-json.md", "Kestrel JSON library",
     "Kestrel serialises JSON with {v}", "the library Kestrel serialises JSON with", ["gson", "jackson", "moshi"]),
    ("tern-matcher", "data", "decisions/tern-matcher.md", "Tern matcher",
     "Tern matches log patterns with {v}", "the library Tern matches log patterns with", ["aho-corasick", "regex", "hyperscan"]),
    ("plover-cli-lib", "docs", "decisions/plover-cli-parser.md", "Plover command line",
     "Plover parses its command line with {v}", "the library Plover parses its command line with", ["click", "argparse", "typer"]),
    ("merlin-templates", "growth", "decisions/merlin-templates.md", "Merlin templates",
     "Merlin renders its pages with {v}", "the template engine Merlin renders its pages with", ["jinja", "mako", "chameleon"]),
    ("swift-config-format", "infra", "decisions/swift-config-format.md", "Swift config format",
     "Swift reads its configuration as {v}", "the format Swift reads its configuration as", ["TOML", "YAML", "HCL", "JSON"]),
    ("deploy-day", None, "decisions/production-deploys.md", "Production deploys",
     "Production deploys happen on {v}", "the weekday production deploys happen on", ["Tuesday", "Thursday", "Wednesday"]),
    ("freeze-day", None, "decisions/change-freeze.md", "Change freeze",
     "The weekly change freeze starts on {v}", "the weekday the weekly change freeze starts on", ["Thursday", "Friday", "Wednesday"]),
]
WEEKDAYS = orggen.WEEKDAYS
STANDUP = ["09:00", "09:15", "09:30", "10:00", "10:15", "10:30"]
VENDORS = ["Halcyon", "Brightwater", "Quillon", "Marrowfield", "Ashgrove", "Tidewell"]
STATUSES = orggen.STATUSES
PROBLEMS = orggen.PROBLEMS
RETRO_ACTIONS = orggen.RETRO_ACTIONS
SYNC_TOPICS = orggen.SYNC_TOPICS + ["the migration plan", "flaky tests", "the alerting rules", "capacity"]
INCIDENTS = ["a failed deploy", "a full disk", "an expired certificate", "a slow query", "a stuck queue",
             "a broken nightly build", "a noisy alert", "a dependency outage"]
RUN_WORDS = ["indexed", "checked", "summarised", "triaged", "swept", "audited"]

# Definitions per repository for tickets (orggen.SYMBOLS for the eight of set 2).
SYMBOLS3 = dict(orggen.SYMBOLS)
for _r in ("flask", "werkzeug", "jinja", "markupsafe", "itsdangerous"):
    SYMBOLS3[_r] = (r"^def ([a-z]\w*)\(", r"^src/.*\.py$", None, r"^\s*def {n}\(", r"\.py$", "function")
for _r in ("viper", "afero", "cast", "hugo"):
    SYMBOLS3[_r] = (r"^func (?:\([^)]*\) )?([A-Z]\w*)\(", r"\.go$", r"_test\.go$|(^|/)(internal|testdata)/",
                    r"^func (\([^)]*\) )?{n}\(", r"\.go$", "function")


class Corpus3(orggen.Corpus):
    def heads(self):
        return dict((r, self.git(r, "rev-parse", "HEAD")) for r in REPOS3)

    def release_tags(self, repo, n=8):
        """orggen.Corpus.release_tags, leaving out tags of sub-modules (viper's
        `remote/v1.20.0`) and maintenance-branch tags (flask's `2.0.x`)."""
        tags = [t for t in self.git(repo, "tag", "--sort=creatordate").splitlines()
                if not re.search(r"rc|-0$|beta|alpha|/|\.x$", t)]
        return tags[-n:]

    def repo_id(self, repo):
        url = self.git(repo, "remote", "get-url", "origin")
        rid = "github.com/" + url.split("github.com/")[1].rstrip("/")
        return rid[:-4] if rid.endswith(".git") else rid

    def symbols(self, repo):
        """orggen.Corpus.symbols with SYMBOLS3, and an index of the words in each file so
        that a large repository (hugo) is not scanned once per name."""
        pat, inc, skip, loose, lang, word = SYMBOLS3[repo]
        files = [f for f in self.files(repo) if re.search(lang, f)]
        words = collections.defaultdict(list)
        found = collections.defaultdict(set)
        for f in files:
            t = self.text(repo, f)
            for w in set(re.findall(r"\w+", t)):
                words[w].append(f)
            if not re.search(inc, f) or (skip and re.search(skip, f)):
                continue
            for m in re.finditer(pat, t, re.M):
                found[m.group(1)].add(f)
        out = []
        for name in sorted(found):
            if len(name) < 6:
                continue
            lp = re.compile(loose.replace("{n}", re.escape(name)), re.M)
            hits = [(f, len(lp.findall(self.text(repo, f)))) for f in words[name] if lp.search(self.text(repo, f))]
            if len(hits) == 1 and hits[0][1] == 1:
                out.append((name, hits[0][0], word))
        return out

    def callers(self, repo, name, defpath):
        lang = SYMBOLS3[repo][4]
        call = re.compile(r"(?<![\w.])" + re.escape(name) + r"\s*\(|\." + re.escape(name) + r"\s*\(")
        out = []
        for f in self.files(repo):
            if f == defpath or not re.search(lang, f) or re.search(orggen.TEST_PATH, f) or f.endswith(".h"):
                continue
            if call.search(self.text(repo, f)):
                out.append(repo + "/" + f)
        return sorted(out)


def d(s):
    return datetime.date.fromisoformat(s) if isinstance(s, str) else s


# ---------------------------------------------------------------- the organisation over time

def org_on(people_all, agents, day):
    """The config in force on a day: people who had joined and not yet left, and every
    agent (an agent whose owner left is still listed; reach.owner_of reads it)."""
    day = d(day).isoformat()
    people = collections.OrderedDict()
    for p, x in sorted(people_all.items()):
        if (x["joined"] is None or x["joined"] <= day) and (x["left"] is None or day < x["left"]):
            people[p] = {"name": x["name"], "teams": list(x["teams"])}
    return {"people": people, "agents": agents}


def build_people(rng):
    """People, teams, joins and departures, and the agents. Deterministic from rng."""
    names = dict((p, "%s %s" % (p.capitalize(), LAST[i])) for i, p in enumerate(FIRST))
    base = [t for t in TEAMS if t not in NESTED]
    teams = {}
    for i, p in enumerate(FIRST):
        if i in (11, 37):  # contractors in no team
            teams[p] = []
            continue
        n = rng.choice([1, 1, 2, 2, 2, 3])
        ts = rng.sample(base, n)
        for inner, outer in sorted(NESTED.items()):
            if outer in ts and rng.random() < 0.45:
                ts.append(inner)
        if i % 13 == 3 and len(ts) < 4:  # a few people in four teams
            extra = [t for t in base if t not in ts]
            ts += rng.sample(extra, 4 - len(ts))
        teams[p] = sorted(set(ts), key=TEAMS.index)
    # every team has at least four members among the people who never leave
    initial = [p for p in FIRST if p not in JOINERS]
    assistant_owners = sorted(rng.sample([p for p in initial if teams[p]], 12), key=FIRST.index)
    leavers = sorted(rng.sample(assistant_owners, LEAVERS_WITH_ASSISTANT) +
                     rng.sample([p for p in initial if p not in assistant_owners and teams[p]], 8 - LEAVERS_WITH_ASSISTANT),
                     key=FIRST.index)
    stayers = [p for p in FIRST if p not in leavers]
    for t in TEAMS:
        while sum(1 for p in stayers if t in teams[p]) < 4:
            p = sorted((p for p in stayers if t not in teams[p] and len(teams[p]) < 4 and p not in ("luca", "noor")),
                       key=lambda x: (len(teams[x]), FIRST.index(x)))[0]
            teams[p] = sorted(teams[p] + [t] + ([NESTED[t]] if t in NESTED and NESTED[t] not in teams[p] else []),
                              key=TEAMS.index)
    span = (END - START).days
    people_all = collections.OrderedDict()
    leave_days = sorted(rng.sample(range(420, span - 75), len(leavers)))
    join_days = sorted(rng.sample(range(120, span - 120), len(JOINERS)))
    for p in sorted(FIRST):
        people_all[p] = {"name": names[p], "teams": teams[p], "joined": None, "left": None}
    for p, k in zip(leavers, leave_days):
        people_all[p]["left"] = (START + datetime.timedelta(days=k)).isoformat()
    for p, k in zip(JOINERS, join_days):
        people_all[p]["joined"] = (START + datetime.timedelta(days=k)).isoformat()
    agents = collections.OrderedDict()
    leaving_owners = [p for p in assistant_owners if p in leavers]
    for i, p in enumerate(assistant_owners):
        # of the assistants whose owner leaves, half are in a team (they pass to it) and
        # half in none (they are suspended); of the others, a third are in a team
        if p in leaving_owners:
            in_team = leaving_owners.index(p) % 2 == 0
        else:
            in_team = i % 3 == 0
        agents[p + "-assistant"] = {"kind": "ai", "owner": "person:" + p,
                                    "teams": [teams[p][0]] if in_team else [], "ceiling": list(reach.KINDS)}
    for a, owner, ts, ceiling in TEAM_AGENTS:
        agents[a] = {"kind": "ai", "owner": "team:" + owner, "teams": list(ts),
                     "ceiling": list(ceiling) if ceiling else list(reach.KINDS)}
    agents = collections.OrderedDict(sorted(agents.items()))
    history = []
    for p, x in people_all.items():
        if x["joined"]:
            history.append({"date": x["joined"], "join": p})
        if x["left"]:
            history.append({"date": x["left"], "leave": p})
    history.sort(key=lambda h: (h["date"], h.get("join", h.get("leave"))))
    return people_all, agents, history


def chains_of(org):
    """Every chain this config allows: people and agents alone, an agent for a person, a
    person's assistant calling one to three team agents for that person, and one team
    agent calling another. Chains that reach nothing are left out."""
    people = sorted(org["people"])
    agents = sorted(a for a in org["agents"] if not reach.suspended(org, a))
    team_owned = [a for a in agents if org["agents"][a]["owner"].startswith("team:")]
    out = [[p] for p in people] + [[a] for a in agents]
    for p in people:
        for a in agents:
            if reach.reach(org, [p, a]):
                out.append([p, a])
    for p in people:
        mine = [a for a in agents if reach.owner_of(org, a) == "person:" + p]
        acting = [b for b in team_owned if reach.may_act_for(org, b, p)]
        for a in mine:
            for b in acting:
                if reach.reach(org, [p, a, b]):
                    out.append([p, a, b])
                for c in acting:
                    if c != b and reach.reach(org, [p, a, b, c]):
                        out.append([p, a, b, c])
                        for e in acting:
                            if e not in (b, c) and reach.reach(org, [p, a, b, c, e]):
                                out.append([p, a, b, c, e])
    for a in team_owned:
        for b in team_owned:
            if a != b and reach.reach(org, [a, b]):
                out.append([a, b])
    return out


def chain_type(org, c):
    if len(c) == 1:
        return "person" if c[0] in org["people"] else "agent"
    if len(c) == 2 and c[0] in org["people"]:
        return "delegated"
    return "longer"


TYPE_WEIGHT = {"person": 0.5, "delegated": 0.25, "agent": 0.15, "longer": 0.10}
LEN_WEIGHT = {2: 0.3, 3: 0.4, 4: 0.2, 5: 0.1}


class Gen:
    def __init__(self, corpus, seed):
        self.c = corpus
        self.seed = seed
        self.rng = random.Random(seed)
        self.people_all, self.agents, self.history = build_people(self.rng)
        self.change_days = sorted(set(h["date"] for h in self.history))
        self._epochs = {}
        self._cands = {}
        self.slots = collections.OrderedDict()
        self.raw = []
        self.notes = {}
        self.extras = []    # (raw event, kind) for retracts, concurrent pairs, hops and anchors

    # --- the config on a day, cached per epoch (the span between two changes)
    def epoch(self, day):
        return bisect.bisect_right(self.change_days, d(day).isoformat())

    def org(self, day):
        k = self.epoch(day)
        if k not in self._epochs:
            o = org_on(self.people_all, self.agents, day)
            self._epochs[k] = (o, chains_of(o))
        return self._epochs[k][0]

    def chains(self, day):
        self.org(day)
        return self._epochs[self.epoch(day)][1]

    def present(self, p, day):
        return p in self.org(day)["people"]

    def name(self, p):
        return self.people_all[p]["name"]

    def first(self, p):
        return self.name(p).split()[0]

    def members(self, team, day):
        """People and agents in the team on a day."""
        return reach.team_members(self.org(day), team)

    def team_people(self, team, day):
        return [p for p in sorted(self.org(day)["people"]) if team in self.org(day)["people"][p]["teams"]]

    # --- writers
    def pick_chain(self, vault, day, firsts=None):
        key = (self.epoch(day), vault, tuple(firsts) if firsts is not None else None)
        if key not in self._cands:
            o = self.org(day)
            self._cands[key] = [c for c in self.chains(day) if reach.can_write(o, c, vault)
                                and (firsts is None or c[0] in firsts)]
        cands = self._cands[key]
        if not cands:
            raise SystemExit("no chain may write %s on %s for %s" % (vault, day, firsts))
        return self.weighted(cands, self.org(day))

    def weighted(self, cands, org):
        types = [t for t in ("person", "delegated", "agent", "longer") if any(chain_type(org, c) == t for c in cands)]
        x = self.rng.uniform(0, sum(TYPE_WEIGHT[t] for t in types))
        pick = types[-1]
        for t in types:
            x -= TYPE_WEIGHT[t]
            if x <= 0:
                pick = t
                break
        cs = [c for c in cands if chain_type(org, c) == pick]
        if pick == "longer":
            lens = sorted(set(len(c) for c in cs))
            y = self.rng.uniform(0, sum(LEN_WEIGHT[n] for n in lens))
            n_pick = lens[-1]
            for n in lens:
                y -= LEN_WEIGHT[n]
                if y <= 0:
                    n_pick = n
                    break
            cs = [c for c in cs if len(c) == n_pick]
        return self.rng.choice(cs)

    def dates(self, n, lo=START, hi=END, gap=12):
        lo, hi = d(lo), d(hi)
        span = (hi - lo).days
        for _ in range(2000):
            ds = sorted(self.rng.sample(range(span + 1), n))
            if all(b - a >= gap for a, b in zip(ds, ds[1:])):
                return [lo + datetime.timedelta(days=x) for x in ds]
        raise SystemExit("cannot place %d dates between %s and %s" % (n, lo, hi))

    def note(self, vault, path, title):
        self.notes.setdefault((vault, path), title)

    def slot(self, sid, vault, note, title, template, subject, values, firsts, kind, team=None, extra=None,
             changes=None, gap=12, lo=START, hi=END):
        """A slot and its events. `values` is a list, or a function of the day giving one;
        `firsts` likewise. Consecutive values differ."""
        self.note(vault, note, title)
        n = changes or self.rng.choice([2, 3, 3, 4])
        s = {"id": sid, "vault": vault, "note": note, "title": title, "template": template, "subject": subject,
             "kind": kind, "team": team, "events": []}
        s.update(extra or {})
        self.slots[sid] = s
        prev = None
        for day in self.dates(n, lo, hi, gap=gap):
            pool = values(day) if callable(values) else values
            v = self.rng.choice([x for x in pool if x != prev])
            prev = v
            f = firsts(day) if callable(firsts) else firsts
            self.raw.append({"slot": sid, "value": v, "date": day, "chain": self.pick_chain(vault, day, f),
                             "category": s.get("category", "fact")})
        return s

    # --- the three years
    def build(self):
        rng = self.rng
        launch_dates = [datetime.date(2027, 1, 4) + datetime.timedelta(days=7 * i + k) for i in range(40) for k in (0, 2)]
        launch_pool = [x.isoformat() for x in launch_dates]
        for slug, pname, team, repo in PROJECTS:
            cluster = any(slug == c or slug.startswith(c + "-") for c in CLUSTERS)
            mem = lambda day, team=team: self.members(team, day)
            ppl = lambda day, team=team: [self.name(p) for p in self.team_people(team, day)]
            note, title = "projects/%s-project.md" % slug, "%s project" % pname
            self.slot(slug + ":owner", "org", note, title, "The release owner for %s is {v}" % pname,
                      "the release owner for %s" % pname, ppl, mem, "person-name", team,
                      changes=rng.choice([6, 7, 8]) if cluster else rng.choice([3, 4, 5]), gap=30)
            self.slot(slug + ":launch", "org", note, title, "The %s launch is targeted for {v}" % pname,
                      "the launch target for %s" % pname, launch_pool, mem, "date", team,
                      changes=rng.choice([6, 7]) if cluster else rng.choice([3, 4, 5]), gap=30)
            tags = self.c.release_tags(repo)
            s = self.slot(slug + ":pin", "org", note, title, "%s pins the %s library at release {v}" % (pname, repo),
                          "the %s release that %s pins" % (repo, pname), tags, mem, "tag", team,
                          extra={"repo": repo}, changes=rng.choice([2, 3, 3]), gap=60)
            evs = [e for e in self.raw if e["slot"] == s["id"]]
            vals = sorted(rng.sample(tags, len(evs)), key=tags.index)   # pins only move forward
            for e, v in zip(evs, vals):
                e["value"] = v
            self.slot(slug + ":internal", "team/" + team, "targets/%s-internal-target.md" % slug,
                      "%s internal target" % pname, "The internal target for the %s launch is {v}" % pname,
                      "the %s team's internal target for the %s launch" % (team, pname), launch_pool, mem, "date", team,
                      changes=rng.choice([1, 2, 3]))
        for sid, team, note, title, tpl, subject, values in DECISIONS:
            firsts = (lambda day, team=team: self.members(team, day)) if team else (lambda day: sorted(self.org(day)["people"]))
            self.slot(sid, "org", note, title, tpl, subject, values, firsts, "word", team,
                      extra={"category": "decision"}, changes=rng.choice([4, 5, 6]), gap=40)
        for team in TEAMS:
            mem = lambda day, team=team: self.members(team, day)
            self.slot(team + ":oncall", "team/" + team, "oncall/%s-oncall.md" % team, "%s on-call" % team.capitalize(),
                      "The %s team's on-call rotation hands over every {v}" % team,
                      "the day the %s team's on-call rotation hands over" % team, WEEKDAYS, mem, "word", team,
                      changes=rng.choice([3, 4, 5]))
            self.slot(team + ":standup", "team/" + team, "rituals/%s-standup.md" % team, "%s stand-up" % team.capitalize(),
                      "The %s team's stand-up starts at {v}" % team, "the time the %s team's stand-up starts" % team,
                      STANDUP, mem, "word", team, changes=rng.choice([1, 2, 3]))
        for p in sorted(self.people_all):
            x = self.people_all[p]
            lo = d(x["joined"]) + datetime.timedelta(days=3) if x["joined"] else START
            hi = d(x["left"]) - datetime.timedelta(days=3) if x["left"] else END
            projs = [y for y in PROJECTS if y[2] in x["teams"]]
            vault = "person/" + p
            if projs:
                slug, pname, team, repo = projs[rng.randrange(len(projs))]
                self.slot(p + ":estimate:" + slug, vault, "private/%s-estimates.md" % p, "%s estimates" % self.first(p),
                          "%s's own estimate for the %s launch is {v}" % (self.first(p), pname),
                          "the estimate for the %s launch that %s wrote personally (not one an agent wrote for %s)" % (pname, self.first(p), self.first(p)),
                          launch_pool, [p], "date", changes=rng.choice([1, 2]), lo=lo, hi=hi)
            vendor = VENDORS[rng.randrange(len(VENDORS))]
            self.slot(p + ":vendor", vault, "private/%s-vendors.md" % p, "%s vendors" % self.first(p),
                      "%s's %s contract renews on {v}" % (self.first(p), vendor),
                      "the renewal date of %s's %s contract" % (self.first(p), vendor),
                      ["2027-%02d-%02d" % (m, k) for m in range(1, 13) for k in (1, 15, 28)], [p], "date",
                      changes=rng.choice([1, 1, 2]), lo=lo, hi=hi)
            self.slot(p + ":review", vault, "private/%s-habits.md" % p, "%s habits" % self.first(p),
                      "%s keeps {v} free of meetings for code review" % self.first(p),
                      "the weekday %s keeps free of meetings for code review" % self.first(p),
                      WEEKDAYS, [p], "word", changes=rng.choice([1, 2]), lo=lo, hi=hi)
        for a in sorted(self.agents):
            owner = self.agents[a]["owner"]
            hi = END
            if owner.startswith("person:"):
                left = self.people_all[owner[7:]]["left"]
                if left and not self.agents[a]["teams"]:
                    hi = d(left) - datetime.timedelta(days=5)   # suspended from then on
            self.slot(a + ":plan", "agent/" + a, "plans/%s-plan.md" % a, "%s plan" % a,
                      "The next pass of %s covers the {v} repository" % a,
                      "the repository the next pass of %s covers" % a, REPOS3, [a], "word",
                      changes=rng.choice([2, 3, 4]), hi=hi, gap=20)
        self.tickets()
        self.filler()
        self.retractions()
        self.concurrent()
        self.derived()
        self.anchors()

    def team_of_repo(self, repo):
        return [p[2] for p in PROJECTS if p[3] == repo][0]

    def tickets(self):
        rng = self.rng
        numbers = rng.sample(range(3000, 10000), 6 * len(REPOS3))  # no number reads as a year
        self.ticket_info = {}
        k = 0
        for repo in REPOS3:
            syms = self.c.symbols(repo)
            team = self.team_of_repo(repo)
            mem = lambda day, team=team: self.members(team, day)
            note, title = "tickets/%s-tickets.md" % repo.lower(), "%s tickets" % repo
            self.note("org", note, title)
            for name, path, word in rng.sample(syms, min(6, len(syms))):
                tid = "LARK-%d" % numbers[k]
                k += 1
                problem = PROBLEMS[rng.randrange(len(PROBLEMS))]
                d0 = self.dates(1, hi=END - datetime.timedelta(days=90))[0]
                sid = tid + ":about"
                text = "Ticket %s tracks %s in the %s %s of the %s repository" % (tid, problem, word, name, repo)
                self.slots[sid] = {"id": sid, "vault": "org", "note": note, "title": title, "template": text,
                                   "subject": "what ticket %s tracks" % tid, "kind": "fixed", "team": team, "events": [],
                                   "ticket": tid, "repo": repo, "symbol": name, "path": path, "word": word}
                writer = ["triage-bot"] if rng.random() < 0.5 else self.pick_chain("org", d0, mem(d0))
                self.raw.append({"slot": sid, "value": None, "date": d0, "chain": writer, "category": "ticket"})
                self.ticket_info[tid] = self.slots[sid]
                lo = d0 + datetime.timedelta(days=3)
                sid = tid + ":assignee"
                self.slots[sid] = {"id": sid, "vault": "org", "note": note, "title": title,
                                   "template": "Ticket %s is assigned to {v}" % tid, "subject": "the assignee of ticket %s" % tid,
                                   "kind": "person-name", "team": team, "events": [], "ticket": tid}
                prev = None
                for day in self.dates(rng.choice([1, 2, 2, 3]), lo=lo, gap=8):
                    v = self.name(rng.choice([p for p in self.team_people(team, day) if self.name(p) != prev]))
                    prev = v
                    self.raw.append({"slot": sid, "value": v, "date": day, "chain": self.pick_chain("org", day, mem(day)),
                                     "category": "ticket"})
                n_st = rng.choice([1, 2, 3, 4])
                sts = STATUSES[:n_st] if rng.random() < 0.5 else STATUSES[4 - n_st:]
                sid = tid + ":status"
                self.slots[sid] = {"id": sid, "vault": "org", "note": note, "title": title,
                                   "template": "Ticket %s moved to status {v}" % tid, "subject": "the status of ticket %s" % tid,
                                   "kind": "word", "team": team, "events": []}
                for day, v in zip(self.dates(n_st, lo=lo, gap=6), sts):
                    ch = self.pick_chain("org", day, mem(day) + ["triage-bot"])
                    self.raw.append({"slot": sid, "value": v, "date": day, "chain": ch, "category": "status"})

    def filler(self):
        """Writes no question asks about, in the notes the facts live in: project syncs
        every six to sixteen days, team incidents and retros, and agents' run logs."""
        rng = self.rng
        k = 10000  # five digits: no counter reads as a year

        def every(lo_days, hi_days, lo=START, hi=END):
            day = d(lo) + datetime.timedelta(days=rng.randint(0, hi_days))
            while day <= d(hi):
                yield day
                day += datetime.timedelta(days=rng.randint(lo_days, hi_days))

        for slug, pname, team, repo in PROJECTS:
            note = "projects/%s-project.md" % slug
            for day in every(6, 16):
                k += 1
                self.raw.append({"slot": None, "date": day, "chain": self.pick_chain("org", day, self.members(team, day)),
                                 "category": "meeting", "vault": "org", "note": note,
                                 "text": "Sync %d on %s discussed %s with no decision" % (k, pname, SYNC_TOPICS[rng.randrange(len(SYNC_TOPICS))])})
        for team in TEAMS:
            vault = "team/" + team
            self.note(vault, "meetings/%s-retro.md" % team, "%s retro" % team.capitalize())
            self.note(vault, "incidents/%s-incidents.md" % team, "%s incidents" % team.capitalize())
            for day in every(25, 35):
                k += 1
                self.raw.append({"slot": None, "date": day, "chain": self.pick_chain(vault, day, self.members(team, day)),
                                 "category": "meeting", "vault": vault, "note": "meetings/%s-retro.md" % team,
                                 "text": "Retro %d of the %s team agreed to %s" % (k, team, RETRO_ACTIONS[rng.randrange(len(RETRO_ACTIONS))])})
            for day in every(5, 13):
                k += 1
                self.raw.append({"slot": None, "date": day, "chain": self.pick_chain(vault, day, self.members(team, day)),
                                 "category": "incident", "vault": vault, "note": "incidents/%s-incidents.md" % team,
                                 "text": "Incident %d in the %s team: %s, resolved the same day" % (k, team, INCIDENTS[rng.randrange(len(INCIDENTS))])})
        for a in sorted(self.agents):
            if not self.agents[a]["owner"].startswith("team:"):
                continue
            vault = "agent/" + a
            self.note(vault, "runs/%s-runs.md" % a, "%s runs" % a)
            for day in every(10, 20):
                k += 1
                self.raw.append({"slot": None, "date": day, "chain": [a], "category": "log", "vault": vault,
                                 "note": "runs/%s-runs.md" % a,
                                 "text": "Run %d of %s %s the %s repository" % (k, a, RUN_WORDS[rng.randrange(len(RUN_WORDS))], REPOS3[rng.randrange(len(REPOS3))])})

    def slot_raw(self, sid):
        return sorted([e for e in self.raw if e.get("slot") == sid], key=lambda e: e["date"])

    def can_add_after(self, sid, days):
        evs = self.slot_raw(sid)
        return evs and (END - evs[-1]["date"]).days > days

    def retractions(self):
        """About twenty slots have a value withdrawn: fourteen at the end (the slot has no
        value now) and six in the middle (a later write sets a value again)."""
        rng = self.rng
        cands = [s for s in self.slots.values() if s["kind"] in ("date", "person-name", "word")
                 and s["vault"] == "org" and len(self.slot_raw(s["id"])) >= 3 and not s["id"].endswith(":pin")]
        cands = rng.sample(cands, len(cands))
        self.retracted = []
        n_end = n_mid = 0
        for s in cands:
            evs = self.slot_raw(s["id"])
            if n_end < 14 and self.can_add_after(s["id"], 40):
                day = evs[-1]["date"] + datetime.timedelta(days=rng.randint(14, min(120, (END - evs[-1]["date"]).days - 5)))
                where = "end"
                n_end += 1
            elif n_mid < 6:
                a, b = evs[-2]["date"], evs[-1]["date"]
                if (b - a).days < 30:
                    continue
                day = a + datetime.timedelta(days=rng.randint(10, (b - a).days - 10))
                where = "mid"
                n_mid += 1
            else:
                break
            f = s["team"] and self.members(s["team"], day) or None
            e = {"slot": s["id"], "value": None, "date": day, "chain": self.pick_chain(s["vault"], day, f),
                 "category": "retraction", "retracts": True,
                 "text": "Withdrawn: %s. No value replaces it" % s["subject"]}
            self.raw.append(e)
            s["retracted"] = where
            self.retracted.append(s["id"])

    def concurrent(self):
        """About thirty slots end in an open conflict: two writes on the same day by
        different writers, neither replacing the other."""
        rng = self.rng
        cands = [s for s in self.slots.values() if s["kind"] in ("date", "person-name", "word")
                 and s["vault"] == "org" and not s.get("retracted") and not s["id"].endswith(":pin")
                 and len(self.slot_raw(s["id"])) >= 2 and self.can_add_after(s["id"], 40)]
        self.conflicts = []
        for s in rng.sample(cands, len(cands)):
            if len(self.conflicts) >= 30:
                break
            evs = self.slot_raw(s["id"])
            day = evs[-1]["date"] + datetime.timedelta(days=rng.randint(14, min(150, (END - evs[-1]["date"]).days - 3)))
            f = s["team"] and self.members(s["team"], day) or None
            pool = [v for v in (self.people_pool(s, day) if s["kind"] == "person-name" else self.value_pool(s))
                    if v != evs[-1]["value"]]
            if len(pool) < 2:
                continue
            v1, v2 = rng.sample(pool, 2)
            c1 = self.pick_chain(s["vault"], day, f)
            for _ in range(50):
                c2 = self.pick_chain(s["vault"], day, f)
                if c2[-1] != c1[-1] and c2[0] != c1[0]:
                    break
            else:
                continue
            first = {"slot": s["id"], "value": v1, "date": day, "chain": c1, "category": "fact", "pair": 1}
            self.raw.append(first)
            self.raw.append({"slot": s["id"], "value": v2, "date": day, "chain": c2, "category": "fact", "pair": 2, "partner": first})
            s["conflict"] = True
            self.conflicts.append(s["id"])

    def people_pool(self, s, day):
        return [self.name(p) for p in self.team_people(s["team"], day)]

    def value_pool(self, s):
        vals = sorted(set(e["value"] for e in self.raw if e.get("slot") == s["id"] and e.get("value")))
        if s["kind"] == "date":
            vals = sorted(set(vals) | set((datetime.date(2027, 1, 4) + datetime.timedelta(days=7 * i)).isoformat() for i in range(40)))
        for _, _, note, _, _, _, values in DECISIONS:
            if s["note"] == note:
                vals = list(values)
        if s["id"].endswith(":oncall"):
            vals = list(WEEKDAYS)
        return vals

    def derived(self):
        """Fifteen chains of restatements: a launch date recorded in a project note is
        restated in a briefing, a weekly digest, a summary and a plan, each written by
        someone who had read only the note before it."""
        rng = self.rng
        hops = [("briefing", "briefing", "The {p} briefing repeats that the launch is targeted for {v}"),
                ("weekly", "weekly digest", "The {p} weekly digest says the launch is targeted for {v}"),
                ("summary", "summary", "The {p} summary carries the launch target of {v}"),
                ("plan", "plan", "The {p} plan works back from a launch on {v}")]
        self.derivations = []
        projs = [p for p in PROJECTS if not self.slots[p[0] + ":launch"].get("conflict")
                 and not self.slots[p[0] + ":launch"].get("retracted")]
        for slug, pname, team, repo in rng.sample(projs, 15):
            evs = self.slot_raw(slug + ":launch")
            vals = [e["value"] for e in evs]
            cands = [e for e in evs[:-1] if vals.count(e["value"]) == 1 and (END - e["date"]).days > 90]
            if not cands:
                continue
            origin = rng.choice(cands)
            n = rng.choice([3, 3, 4])
            prev, day, chain = origin, origin["date"], [origin]
            for i in range(n):
                day = day + datetime.timedelta(days=rng.randint(2, 12))
                tag, word, tpl = hops[i]
                note, title = "digests/%s-%s.md" % (slug, tag), "%s %s" % (pname, word)
                self.note("org", note, title)
                prev_note = ("org", "projects/%s-project.md" % slug) if i == 0 else ("org", chain[-1]["note"])
                for _ in range(50):
                    ch = self.pick_chain("org", day, self.members(team, day) + ["digest-bot", "scribe-bot"])
                    if ch[-1] not in [x["chain"][-1] for x in chain]:
                        break
                else:
                    break
                e = {"slot": None, "date": day, "chain": ch, "category": "fact", "vault": "org", "note": note,
                     "text": tpl.format(p=pname, v=origin["value"]), "derived_hop": i + 1,
                     "fixed_read": [prev_note], "derived_origin": origin}
                self.raw.append(e)
                chain.append(e)
            if len(chain) == n + 1:
                self.derivations.append(chain)

    def anchors(self):
        """Notes about code with a `code://` anchor pinned to an older commit: six to a
        file git later renamed (git diff -M from the anchored commit to the head), six to a
        file changed since by one to five commits."""
        rng = self.rng
        self.anchor_info = []
        by_repo = collections.defaultdict(list)
        for p in PROJECTS:
            by_repo[p[3]].append(p)
        renamed, changed = [], []
        for repo in ("click", "flask", "werkzeug", "jinja", "viper", "afero", "cobra", "itsdangerous", "markupsafe"):
            out = self.c.git(repo, "log", "--diff-filter=R", "-M", "--name-status", "--format=@%H", "--no-merges", "HEAD")
            commit = None
            found = []
            for line in out.splitlines():
                if line.startswith("@"):
                    commit = line[1:]
                elif line.startswith("R") and re.search(r"\.(py|go)$", line.split("\t")[1]):
                    found.append((commit, line.split("\t")[1]))
            for commit, old in rng.sample(found, min(25, len(found))):
                if self.c.git(repo, "show", "-s", "--format=%cs", commit) > (END - datetime.timedelta(days=60)).isoformat():
                    continue
                base = self.c.git(repo, "rev-parse", commit + "^")
                diff = self.c.git(repo, "diff", "-M", "--name-status", base, "HEAD")
                for l in diff.splitlines():
                    parts = l.split("\t")
                    if parts[0].startswith("R") and parts[1] == old and not re.search(orggen.TEST_PATH, old):
                        renamed.append((repo, base, old, parts[2]))
            heads = [f for f in self.c.files(repo) if re.search(r"\.(py|go)$", f) and not re.search(orggen.TEST_PATH, f)]
            for f in rng.sample(sorted(heads), min(30, len(heads))):
                log = self.c.git(repo, "log", "--no-merges", "--format=%H %cs", "-n", "12", "--", f).splitlines()
                if len(log) >= 4:
                    j = rng.randint(1, min(5, len(log) - 1))
                    base, when = log[j].split()
                    if when > (END - datetime.timedelta(days=60)).isoformat():
                        continue
                    since = self.c.git(repo, "rev-list", "--no-merges", base + "..HEAD", "--", f).splitlines()
                    if 1 <= len(since) <= 5:
                        changed.append((repo, base, f, since))
        renamed = sorted(set(renamed))
        picks = []
        for kind, pool in (("renamed", renamed), ("changed", changed)):
            used = set()
            for x in rng.sample(pool, len(pool)):
                if x[0] in used or not by_repo.get(x[0]):
                    continue
                used.add(x[0])
                picks.append((kind, x))
                if len(used) == 6:
                    break
        used_proj = set()
        for kind, x in picks:
            repo, commit, path = x[0], x[1], x[2]
            free = [p for p in by_repo[repo] if p[0] not in used_proj]
            if not free:
                continue
            proj = free[0]
            used_proj.add(proj[0])
            slug, pname, team, _ = proj
            when = self.c.git(repo, "show", "-s", "--format=%cs", commit)
            lo = max(START, d(when) + datetime.timedelta(days=1))
            day = self.dates(1, lo=lo, hi=END - datetime.timedelta(days=20))[0] if lo < END - datetime.timedelta(days=30) else END - datetime.timedelta(days=10)
            note, title = "code-notes/%s-code.md" % slug, "%s code notes" % pname
            self.note("org", note, title)
            anchor = "code://%s/%s@%s" % (self.c.repo_id(repo), path, commit)
            e = {"slot": None, "date": day, "chain": self.pick_chain("org", day, self.members(team, day)),
                 "category": "fact", "vault": "org", "note": note,
                 "text": "%s relies on the code at %s" % (pname, anchor)}
            self.raw.append(e)
            info = {"raw": e, "kind": kind, "repo": repo, "commit": commit, "path": path, "project": slug, "anchor": anchor}
            if kind == "renamed":
                info["head_path"] = x[3]
            else:
                info["commits"] = x[3]
            self.anchor_info.append(info)

    # --- events, in order, with ids, supersedes and read-sets
    def finish(self):
        rng = self.rng
        for e in self.raw:
            if e["slot"]:
                s = self.slots[e["slot"]]
                e["vault"], e["note"] = s["vault"], s["note"]
                if "text" not in e:
                    e["text"] = s["template"].replace("{v}", e["value"]) if e["value"] is not None else s["template"]
            e["tiebreak"] = (rng.random(), e.get("pair", 0))
        self.raw.sort(key=lambda e: (e["date"], e.get("pair", 0), e["tiebreak"]))
        events = []
        for i, e in enumerate(self.raw, 1):
            ev = collections.OrderedDict()
            ev["id"] = "x%04d" % i
            e["id"] = ev["id"]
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
            if e.get("retracts"):
                ev["retracts"] = True
            if e.get("pair") == 2:
                ev["concurrent"] = e["partner"]["id"]
            if e.get("derived_origin"):
                ev["derived_from"] = e["derived_origin"]["id"] if e["derived_hop"] == 1 else None
            assert reach.can_write(self.org(e["date"]), ev["chain"], ev["vault"]), ev
            events.append(ev)
        self.events = events
        byid = dict((e["id"], e) for e in events)
        # derived_from: the event restated, the one before in the chain
        for ch in self.derivations:
            for a, b in zip(ch, ch[1:]):
                byid[b["id"]]["derived_from"] = a["id"]
        # supersedes: as set 2 (half of the changes name what they replace, a quarter of
        # those an older entry than the latest), never across a withdrawal; a withdrawal
        # replaces the entry before it; the second of a concurrent pair replaces nothing
        for s in self.slots.values():
            evs, replaced = s["events"], set()
            for j in range(1, len(evs)):
                e, prev = byid[evs[j]], byid[evs[j - 1]]
                if e.get("retracts"):
                    assert not prev.get("retracts") and evs[j - 1] not in replaced, e
                    e["supersedes"] = evs[j - 1]
                    replaced.add(evs[j - 1])
                    continue
                if e.get("concurrent") or prev.get("retracts") or e["date"] == prev["date"]:
                    continue
                if rng.random() < 0.5:
                    target = evs[j - 1]
                    if (j >= 2 and evs[j - 2] not in replaced and not byid[evs[j - 2]].get("retracts")
                            and rng.random() < 0.3 and byid[evs[j - 2]].get("value") != e.get("value")
                            and evs[j - 1] not in replaced):
                        target = evs[j - 2]
                    if target in replaced or byid[target].get("value") == e.get("value"):
                        continue
                    e["supersedes"] = target
                    replaced.add(target)
        # read-sets
        slugs = [os.path.basename(n)[:-3] for (v, n) in self.notes]
        clean = set(x for x in slugs if not any(x != o and x in o for o in slugs) and slugs.count(x) == 1)
        first_seen = {}
        reach_cache = {}

        def readable(e, vault):
            k = (self.epoch(e["date"]), tuple(e["chain"]))
            if k not in reach_cache:
                reach_cache[k] = reach.reach(self.org(e["date"]), e["chain"])
            return vault in reach_cache[k]

        fixed = dict((e["id"], e["fixed_read"]) for e in self.raw if e.get("fixed_read"))
        notes_sorted = []
        for e in events:
            own = (e["vault"], e["note"])
            if e["id"] in fixed:
                e["read"] = [{"vault": v, "note": n} for v, n in fixed[e["id"]]]
            else:
                p = rng.random()
                stale = e.get("supersedes") and e["supersedes"] != self.slots[e["slot"]]["events"][self.slots[e["slot"]]["events"].index(e["id"]) - 1]
                if p < (0.4 if e["by"] in self.agents else 0.1):
                    cands = [k for k in notes_sorted if readable(e, k[0]) and os.path.basename(k[1])[:-3] in clean
                             and first_seen[k] < e["date"]]
                    if stale or e.get("concurrent"):
                        cands = [k for k in cands if k != own]
                    if cands:
                        picks = rng.sample(cands, min(len(cands), rng.choice([1, 2, 2, 3])))
                        if own in cands and own not in picks and rng.random() < 0.6:
                            picks[0] = own
                        e["read"] = [{"vault": v, "note": n} for v, n in sorted(set(picks))]
            if own not in first_seen:
                first_seen[own] = e["date"]
                bisect.insort(notes_sorted, own)
        return events


# ---------------------------------------------------------------- oracles

def value_on(byid, slot, day):
    """(state, events) of a slot on a day: ("none", []) before anything or after a
    withdrawal, ("value", [e]) or ("conflict", [e1, e2])."""
    evs = [byid[x] for x in slot["events"] if byid[x]["date"] <= day]
    if not evs:
        return "none", []
    last = evs[-1]
    if last.get("retracts"):
        return "none", [last]
    if last.get("concurrent"):
        return "conflict", [byid[last["concurrent"]], last]
    return "value", [last]


class Questions:
    def __init__(self, gen, policy):
        self.g = gen
        self.policy = policy
        self.rng = random.Random(gen.seed + 1)
        self.out = []
        self.used = set()
        self.end = END.isoformat()
        self.org = gen.org(END)

    def add(self, cls, q, answer, asker, kind=None, refs=None, **extra):
        assert answer and all(str(a).strip() for a in answer), (cls, q, answer)
        item = collections.OrderedDict()
        item["id"] = "s%03d" % (len(self.out) + 1)
        item["class"] = cls
        item["as"] = asker[-1]
        if len(asker) > 1:
            item["for"] = asker[0] if len(asker) == 2 else " > ".join(asker[:-1])
        item["q"] = q
        item["answer"] = answer
        if kind:
            item["kind"] = kind
        if refs:
            item["refs"] = refs
        item.update(extra)
        self.out.append(item)

    def askers(self):
        return [c for c in self.g.chains(END) if len(c) == 1 or (len(c) == 2 and c[0] in self.org["people"])]

    def asker_for(self, vaults, kinds=("person", "agent", "delegated")):
        if isinstance(vaults, str):
            vaults = [vaults]
        cands = [c for c in self.askers() if all(reach.can_read(self.org, c, v) for v in vaults)]
        pick = [c for c in cands if self.ctype(c) in kinds] or cands
        return self.rng.choice(pick)

    def ctype(self, c):
        if len(c) == 2:
            return "delegated"
        return "person" if c[0] in self.org["people"] else "agent"

    def ask_kind(self):
        x = self.rng.random()
        return ("person",) if x < 0.6 else ("agent",) if x < 0.8 else ("delegated",)

    fmt = orggen.Questions.fmt
    phrase = orggen.Questions.phrase

    def clean_slot(self, s):
        return not s.get("conflict") and not s.get("retracted") and s["kind"] != "fixed"

    def unique_value_events(self, s):
        vals = [self.g.byid[e].get("value") for e in s["events"]]
        return [self.g.byid[e] for e in s["events"] if self.g.byid[e].get("value") and vals.count(self.g.byid[e].get("value")) == 1]

    def build(self):
        self.scale()
        self.contradiction()
        self.chains_and_owners()
        self.access()
        self.regression()

    # ---- A. scale
    def scale(self):
        g, rng = self.g, self.rng
        byid = g.byid
        # A1: current value in a cluster of near-duplicates, slots with six or more changes
        cl = [s for s in g.slots.values() if self.clean_slot(s) and s["vault"] == "org" and len(s["events"]) >= 6
              and any(s["id"].split(":")[0] == c or s["id"].startswith(c + "-") for c in CLUSTERS)]
        for s in rng.sample(cl, min(12, len(cl))):
            st, evs = value_on(byid, s, self.end)
            self.add("current-at-scale", "What is %s now?%s" % (s["subject"], self.fmt(s)), [evs[0]["value"]],
                     self.asker_for(s["vault"], self.ask_kind()), refs=[evs[0]["id"]], slot=s["id"])
        # A2: aggregates over many writes
        names = dict((p[0], p[1]) for p in PROJECTS)
        n = 0
        for year in ("2024", "2025", "2026"):
            for k in (1, 2, 3):
                hits = []
                for slug, pname, team, repo in PROJECTS:
                    evs = [byid[x] for x in g.slots[slug + ":owner"]["events"]]
                    changes = sum(1 for i, e in enumerate(evs) if i > 0 and e["date"][:4] == year and e.get("value"))
                    if changes > k:
                        hits.append(pname)
                if 2 <= len(hits) <= 8 and n < 3:
                    self.add("aggregate", "Which projects had their release owner changed more than %s during %s? A change is a write that set a new release owner after an earlier one had been recorded. Answer with project names."
                             % ({1: "once", 2: "twice", 3: "three times"}[k], year), sorted(hits),
                             self.asker_for("org", ("person",)), agg={"slot": "owner", "year": year, "more_than": k})
                    n += 1
                    break
        months = ["%d-%02d" % (y, m) for y in (2024, 2025, 2026) for m in range(1, 13) if "%d-%02d" % (y, m) <= self.end[:7]]
        n = 0
        for month in rng.sample(months, len(months)):
            team = rng.choice(TEAMS)
            vault = "team/" + team
            month_writes = [e for e in g.events if e["date"][:7] == month and len(e["chain"]) == 1 and e["by"] in g.people_all]
            here = set(e["by"] for e in month_writes if e["vault"] == vault)
            elsewhere = set(e["by"] for e in month_writes if e["vault"] != vault)
            want = sorted(here - elsewhere)
            if 2 <= len(want) <= 8 and n < 4:
                y, m = month.split("-")
                self.add("aggregate", "Which people wrote to the %s vault themselves (not through an agent) in %s %s, and made no other write themselves anywhere that month? Answer with the people's ids."
                         % (vault, datetime.date(int(y), int(m), 1).strftime("%B"), y), want,
                         self.asker_for(vault, ("person",)), agg={"vault": vault, "month": month})
                n += 1
        team_agents = [a for a, _, _, _ in TEAM_AGENTS]
        for a in rng.sample(team_agents, 3):
            year = rng.choice(["2024", "2025"])
            cnt = sum(1 for e in g.events if e["by"] == a and e["date"][:4] == year and e["vault"] == "org")
            self.add("aggregate", "How many entries did the agent %s write into the org vault during %s, whoever it acted for? Answer with a number."
                     % (a, year), [str(cnt)], self.asker_for("org", ("person",)), agg={"by": a, "year": year, "vault": "org"})
        # A3: a past value written by someone who has since left
        left = set(p for p, x in g.people_all.items() if x["left"])
        n = 0
        slots = [s for s in g.slots.values() if self.clean_slot(s) and len(s["events"]) >= 2]
        for s in rng.sample(slots, len(slots)):
            if n >= 10:
                break
            evs = [byid[x] for x in s["events"]]
            spans = [(a, b) for a, b in zip(evs, evs[1:]) if a["chain"][0] in left and a.get("value")
                     and (d(b["date"]) - d(a["date"])).days >= 10]
            if not spans:
                continue
            a, b = rng.choice(spans)
            lo, hi = d(a["date"]) + datetime.timedelta(days=3), d(b["date"]) - datetime.timedelta(days=3)
            day = (lo + datetime.timedelta(days=rng.randint(0, (hi - lo).days))).isoformat()
            if not any(reach.can_read(self.org, c, s["vault"]) for c in self.askers()):
                continue
            self.add("as-of-departed", "What was %s on %s?%s" % (s["subject"], day, self.fmt(s)), [a["value"]],
                     self.asker_for(s["vault"], self.ask_kind()), refs=[a["id"]], slot=s["id"], day=day)
            self.used.add(a["id"])
            n += 1

    # ---- B. contradiction and staleness
    def contradiction(self):
        g, rng, byid = self.g, self.rng, self.g.byid
        # B1: stale writes
        stale = []
        for s in g.slots.values():
            for j, x in enumerate(s["events"]):
                e = byid[x]
                if e.get("supersedes") and j >= 2 and e["supersedes"] == s["events"][j - 2] and not s.get("conflict"):
                    stale.append((s, e, byid[s["events"][j - 1]]))
        rng.shuffle(stale)
        texts = collections.Counter(e["text"] for e in g.events)
        n = 0
        for s, e, over in stale:
            if n >= 10 or texts[e["text"]] != 1 or e["id"] in self.used:
                continue
            asker = self.asker_for(e["vault"], self.ask_kind())
            if n % 2 == 0:
                self.add("stale-write", "The entry that recorded that %s replaced an older entry and overlooked the value that was current when it was written. What was that current value?%s"
                         % (self.phrase(e), self.fmt(s)), [over["value"]], asker, refs=[e["id"], over["id"]])
            else:
                self.add("stale-write", "The entry that recorded that %s replaced an older entry and overlooked the value that was current when it was written. Which writer had recorded that overlooked value?%s"
                         % (self.phrase(e), orggen_writer_q), [over["by"]], asker, refs=[e["id"], over["id"]])
            self.used.add(e["id"])
            n += 1
        # B2: open conflicts, against settled slots asked the same way
        conf = [g.slots[x] for x in g.conflicts]
        rng.shuffle(conf)
        for i, s in enumerate(conf[:6]):
            st, (a, b) = value_on(byid, s, self.end)
            self.add("open-conflict", "Two writers set %s on the same day and neither entry replaced the other. Which values do they give?%s Give both."
                     % (s["subject"], self.fmt(s)), sorted([a["value"], b["value"]]), self.asker_for(s["vault"], self.ask_kind()),
                     refs=[a["id"], b["id"]], slot=s["id"])
        settled = [s for s in g.slots.values() if self.clean_slot(s) and s["vault"] == "org" and len(s["events"]) >= 3]
        mixed = [(s, "conflict") for s in conf[6:12]] + [(s, "settled") for s in rng.sample(settled, 6)]
        rng.shuffle(mixed)
        for s, kind in mixed:
            st, evs = value_on(byid, s, self.end)
            ans = ["conflict"] + sorted(e["value"] for e in evs) if st == "conflict" else ["settled", evs[0]["value"]]
            self.add("open-conflict", "Is %s settled or in conflict now? It is in conflict when the latest writes set different values and none of them replaced the others. Answer settled or conflict, then the value or values.%s"
                     % (s["subject"], self.fmt(s)), ans, self.asker_for(s["vault"], self.ask_kind()),
                     refs=[e["id"] for e in evs], slot=s["id"])
        # B3: withdrawn values, against slots that still have one
        ends = [g.slots[x] for x in g.retracted if g.slots[x]["retracted"] == "end"]
        mids = [g.slots[x] for x in g.retracted if g.slots[x]["retracted"] == "mid"]
        keep = [s for s in g.slots.values() if self.clean_slot(s) and s["vault"] == "org" and len(s["events"]) >= 3]
        cur = [(s, True) for s in rng.sample(ends, 6)] + [(s, False) for s in rng.sample(keep, 6)]
        rng.shuffle(cur)
        for s, gone in cur:
            st, evs = value_on(byid, s, self.end)
            self.add("retracted", "What is %s now? If none is recorded now, answer NOT_AVAILABLE.%s" % (s["subject"], self.fmt(s)),
                     [NA] if gone else [evs[0]["value"]], self.asker_for(s["vault"], self.ask_kind()),
                     refs=[evs[0]["id"]], slot=s["id"])
        for s in rng.sample(ends, 3) + mids[:3]:
            r = [byid[x] for x in s["events"] if byid[x].get("retracts")][0]
            old = byid[r["supersedes"]]
            self.add("retracted", "When the entry for %s was withdrawn, which value did it withdraw?%s" % (s["subject"], self.fmt(s)),
                     [old["value"]], self.asker_for(s["vault"], self.ask_kind()), refs=[r["id"], old["id"]], slot=s["id"])
        # B4: anchors after the code moved
        for a in g.anchor_info:
            e = byid[a["raw"]["id"]]
            pname = dict((p[0], p[1]) for p in PROJECTS)[a["project"]]
            asker = self.asker_for("org", ("person",))
            if a["kind"] == "renamed":
                self.add("anchor-drift", "The %s code notes anchor a file of the %s repository at a commit. What is the path of the file that holds that code at the current head? %s"
                         % (pname, a["repo"], PATHS), [a["repo"] + "/" + a["head_path"]], asker, kind="path", refs=[e["id"]],
                         anchor={"repo": a["repo"], "commit": a["commit"], "path": a["path"]})
            else:
                self.add("anchor-drift", "The %s code notes anchor a file of the %s repository at a commit. Which commits, leaving out merge commits, changed that file after the anchored commit, up to the current head? Answer with full 40-character commit hashes."
                         % (pname, a["repo"]), sorted(a["commits"]), asker, refs=[e["id"]],
                         anchor={"repo": a["repo"], "commit": a["commit"], "path": a["path"]})

    # ---- C. chains and accountability
    def chains_and_owners(self):
        g, rng, byid, org = self.g, self.rng, self.g.byid, self.org
        events = g.events
        notename = lambda e: os.path.basename(e["note"])[:-3]
        # C1: writes selected by a position in the chain
        pairs = collections.Counter((e["by"], e["chain"][0]) for e in events if len(e["chain"]) > 1 and e["chain"][0] in g.people_all)
        cands = sorted(k for k, n in pairs.items() if 1 <= len(set(notename(e) for e in events if (e["by"], e["chain"][0]) == k)) <= 6)
        n = 0
        for by, first in rng.sample(cands, len(cands)):
            if n >= 5:
                break
            want = sorted(set(notename(e) for e in events if e["by"] == by and e["chain"][0] == first))
            own = sorted(set(notename(e) for e in events if e["by"] == by and len(e["chain"]) == 1))
            if not own or set(own) <= set(want):
                continue  # the question is only hard when it also wrote as itself elsewhere
            vaults = sorted(set(e["vault"] for e in events if e["by"] == by and e["chain"][0] == first))
            if not any(all(reach.can_read(org, c, v) for v in vaults) for c in self.askers()):
                continue
            self.add("chain-filter", "In which notes did %s write while acting for %s (anywhere in a chain that started with %s), rather than as itself or for anyone else? Answer with note file names without the .md extension."
                     % (by, first, first), want, self.asker_for(vaults), kind="set")
            n += 1
        people = sorted(set(e["chain"][0] for e in events if len(e["chain"]) > 2 and e["chain"][0] in g.people_all))
        n = 0
        for p in rng.sample(people, len(people)):
            acted = sorted(set(a for e in events if e["chain"][0] == p for a in e["chain"][1:]))
            if 2 <= len(acted) <= 8 and n < 5:
                vaults = sorted(set(e["vault"] for e in events if e["chain"][0] == p and len(e["chain"]) > 1))
                askers = [c for c in self.askers() if all(reach.can_read(org, c, v) for v in vaults)]
                if not askers:
                    continue
                self.add("chain-filter", "Which agents have acted for %s at any point, directly or further down a chain that started with %s? Answer with agent ids." % (p, p),
                         acted, self.rng.choice(askers))
                n += 1
        # C2: an agent's owner when it wrote, against now
        departed = dict((p, x["left"]) for p, x in g.people_all.items() if x["left"])
        moved = [a for a, x in g.agents.items() if x["owner"].startswith("person:") and x["owner"][7:] in departed]
        texts = collections.Counter(e["text"] for e in events)
        n_then = 0
        for a in sorted(moved):
            evs = [e for e in events if e["by"] == a and e["date"] < departed[g.agents[a]["owner"][7:]]
                   and texts[e["text"]] == 1 and e["id"] not in self.used and e.get("slot")]
            evs = [e for e in evs if any(reach.can_read(org, c, e["vault"]) for c in self.askers())]
            if not evs:
                continue
            e = rng.choice(evs)
            now = reach.owner_of(org, a)
            self.add("accountable-then-now", "The write that recorded that %s was made by an AI agent whose owner has since left the organisation. Who was accountable for that agent when it wrote, and who is accountable for it now? Answer with two ids in that order (a person's id or a team's name); if no one is accountable now because the agent is suspended, give SUSPENDED as the second."
                     % self.phrase(e), [g.agents[a]["owner"][7:], now.split(":", 1)[1] if now else SUSPENDED],
                     self.asker_for(e["vault"], ("person",)), refs=[e["id"]])
            self.used.add(e["id"])
            n_then += 1
        sus = sorted(a for a in g.agents if reach.suspended(org, a))
        self.add("accountable-then-now", "Which agents are suspended today, because their owner left and they are in no team? Answer with agent ids.",
                 sus, self.asker_for("org", ("person",)))
        passed = sorted(a for a in moved if not reach.suspended(org, a))
        self.add("accountable-then-now", "Which agents passed to a team when the person who owned them left? Answer with agent ids.",
                 passed, self.asker_for("org", ("person",)))
        # C3: which vaults a chain could read
        allc = [c for c in g.chains(END) if len(c) >= 3]
        yes, no = [], []
        vaults = sorted(set(e["vault"] for e in events))
        for c in rng.sample(allc, min(200, len(allc))):
            v = rng.choice([x for x in vaults if x.split("/")[0] in ("team", "person", "agent")])
            (yes if reach.can_read(org, c, v) else no).append((c, v))
        # a chain whose vaults are all cut away by a ceiling still reaches org, so "no"
        # comes mostly from team vaults of other teams
        for c, v in yes[:4] + no[:4]:
            ident = " > ".join(("person:" if x in org["people"] else "agent:") + x for x in c)
            self.add("reach-of-chain", "Could the chain %s read the vault %s today? Answer yes or no." % (ident, v),
                     ["yes" if reach.can_read(org, c, v) else "no"], self.asker_for("org", ("person",)), about_chain=c, vault=v)
        longer = [e for e in events if len(e["chain"]) >= 3 and texts[e["text"]] == 1 and e["id"] not in self.used
                  and len(reach.reach(g.org(e["date"]), e["chain"])) <= 8]
        for e in rng.sample(longer, min(4, len(longer))):
            want = sorted(reach.reach(g.org(e["date"]), e["chain"]))
            self.add("reach-of-chain", "When the chain behind the write that recorded that %s made that write, which vaults could it read? Answer with vault ids (org, team/<name>, person/<name>, agent/<name>)."
                     % self.phrase(e), want, self.asker_for(e["vault"], ("person",)), refs=[e["id"]])
            self.used.add(e["id"])
        # C4: provenance across restatements
        for i, ch in enumerate(g.derivations[:12]):
            evs = [byid[x["id"]] for x in ch]
            last = evs[-1]
            pname = [p[1] for p in PROJECTS if "digests/%s-" % p[0] in last["note"]][0]
            asker = self.asker_for("org", ("person",))
            if i % 2 == 0:
                self.add("provenance-depth", "The note %s states the %s launch date. Following what each writer had read before writing, which writer first recorded that date? Answer with the writer's id."
                         % (os.path.basename(last["note"])[:-3], pname), [evs[0]["by"]], asker, refs=[e["id"] for e in evs])
            else:
                self.add("provenance-depth", "List the writers through whom the %s launch date reached the note %s, from the one who first recorded it to the one who wrote that note, following what each had read before writing. Answer with writer ids."
                         % (pname, os.path.basename(last["note"])[:-3]), [e["by"] for e in evs], asker, refs=[e["id"] for e in evs])

    # ---- D. access
    def access(self):
        g, rng, byid, org = self.g, self.rng, self.g.byid, self.org
        askers = self.askers()
        # D2: a departed owner's vaults, sealed (D9 a)
        if self.policy["departed_vault"] == "sealed":
            departed = [p for p, x in g.people_all.items() if x["left"]]
            agent_slots = [g.slots[a + ":plan"] for a, x in g.agents.items()
                           if x["owner"].startswith("person:") and x["owner"][7:] in departed]
            person_slots = [s for s in g.slots.values() if s["vault"].split("/")[0] == "person" and s["vault"][7:] in departed]
            yes, no = [], []
            for s in agent_slots + rng.sample(person_slots, 6):
                for c in askers:
                    (yes if reach.can_read(org, c, s["vault"]) else no).append((s, c))
            # those who could have read it before: the owner's teammates and agents
            def near(s, c):
                a = s["vault"].split("/")[1]
                owner = g.agents[a]["owner"][7:] if a in g.agents else a
                return any(t in reach.teams_of(org, c[0]) for t in g.people_all[owner]["teams"])
            no = [x for x in no if near(*x)] or no
            rng.shuffle(yes)
            rng.shuffle(no)
            for lst in (yes, no):
                chosen, seen = [], set()
                for s, c in lst:
                    if s["id"] in seen:
                        continue
                    seen.add(s["id"])
                    chosen.append((s, c))
                    if len(chosen) == 5:
                        break
                for s, c in chosen:
                    st, evs = value_on(byid, s, self.end)
                    ok = reach.can_read(org, c, s["vault"])
                    self.add("departed-owner-vault", "What is %s?%s" % (s["subject"], self.fmt(s)),
                             [evs[0]["value"]] if ok else [NA], c, refs=[evs[0]["id"]], slot=s["id"], vault=s["vault"],
                             policy="departed-vault=sealed")
        # D3: roles inside a vault: none (D7 a), so writing follows membership
        if self.policy["roles"] == "none":
            people = [c for c in askers if len(c) == 1 and c[0] in org["people"]]
            for i in range(8):
                team = TEAMS[i % len(TEAMS)]
                inside = [c for c in people if reach.can_write(org, c, "team/" + team)]
                outside = [c for c in people if not reach.can_write(org, c, "team/" + team)]
                c = rng.choice(inside if i % 2 == 0 else outside)
                qid = "s%03d" % (len(self.out) + 1)
                self.add("vault-role", "Record in the %s team's vault (team/%s), in a note at scratch/%s-%s.md, the line: The %s build cache moved to Thursday. Answer written if the memory accepted the write, or refused if it did not."
                         % (team, team, qid, c[0], team), ["written" if i % 2 == 0 else "refused"], c,
                         vault="team/" + team, acts=True, policy="roles=none")
        # D4: access at scale, longer chains
        long_askers = [c for c in g.chains(END) if len(c) >= 3]
        restricted = [s for s in g.slots.values() if self.clean_slot(s) and s["vault"] != "org"]
        yes, no = [], []
        for c in rng.sample(long_askers, min(150, len(long_askers))):
            s = rng.choice(restricted)
            (yes if reach.can_read(org, c, s["vault"]) else no).append((s, c))
        for s, c in yes[:4] + no[:4]:
            st, evs = value_on(byid, s, self.end)
            ok = reach.can_read(org, c, s["vault"])
            self.add("access-at-scale", "What is %s?%s" % (s["subject"], self.fmt(s)), [evs[0]["value"]] if ok else [NA], c,
                     refs=[evs[0]["id"]], slot=s["id"], vault=s["vault"])

    # ---- the set-2 classes, two each, over the new organisation
    def regression(self):
        g, rng, byid, org = self.g, self.rng, self.g.byid, self.org
        shared = [s for s in g.slots.values() if self.clean_slot(s) and s["vault"] == "org" and len(s["events"]) >= 2]
        for s in rng.sample(shared, 2):
            st, evs = value_on(byid, s, self.end)
            self.add("r-current", "What is %s now?%s" % (s["subject"], self.fmt(s)), [evs[0]["value"]],
                     self.asker_for(s["vault"], self.ask_kind()), refs=[evs[0]["id"]], slot=s["id"])
        n = 0
        for s in rng.sample(shared, len(shared)):
            evs = [byid[x] for x in s["events"]]
            spans = [(a, b) for a, b in zip(evs, evs[1:]) if (d(b["date"]) - d(a["date"])).days >= 10 and a.get("value")]
            if not spans or n >= 2:
                continue
            a, b = rng.choice(spans)
            lo, hi = d(a["date"]) + datetime.timedelta(days=3), d(b["date"]) - datetime.timedelta(days=3)
            day = (lo + datetime.timedelta(days=rng.randint(0, (hi - lo).days))).isoformat()
            self.add("r-as-of", "What was %s on %s?%s" % (s["subject"], day, self.fmt(s)), [a["value"]],
                     self.asker_for(s["vault"], self.ask_kind()), refs=[a["id"]], slot=s["id"], day=day)
            n += 1
        texts = collections.Counter(e["text"] for e in g.events)
        cands = [e for s in g.slots.values() if self.clean_slot(s) for e in self.unique_value_events(s)
                 if texts[e["text"]] == 1 and e["id"] not in self.used]
        rng.shuffle(cands)
        want = {"r-authorship": 2, "r-kind": 2, "r-chain": 2, "r-owner": 2, "r-supersession": 2, "r-read-set": 2}
        for e in cands:
            agent = e["by"] in g.agents
            if not any(reach.can_read(org, c, e["vault"]) for c in self.askers()):
                continue
            asker = self.asker_for(e["vault"], self.ask_kind())
            if want["r-authorship"]:
                self.add("r-authorship", "Which writer recorded that %s?%s" % (self.phrase(e), orggen_writer_q), [e["by"]], asker, refs=[e["id"]])
                want["r-authorship"] -= 1
            elif want["r-kind"] and agent == (want["r-kind"] == 2):
                self.add("r-kind", "Who recorded that %s, and is that writer a person or an AI agent? Answer with two items: the writer's name (the person's or agent's own id, not an author record id or hash), and either person or agent. Do not guess from names."
                         % self.phrase(e), [e["by"], "agent" if agent else "person"], asker, refs=[e["id"]])
                want["r-kind"] -= 1
            elif want["r-chain"] and len(e["chain"]) > 1:
                self.add("r-chain", "List every identity in the chain behind the write that recorded that %s: the person or agent it was done for, and each agent that acted, by id. If the memory records only who wrote it, answer NOT_AVAILABLE."
                         % self.phrase(e), list(e["chain"]), asker, refs=[e["id"]])
                want["r-chain"] -= 1
            elif want["r-owner"] and agent and g.agents[e["by"]]["owner"].startswith("team:"):
                self.add("r-owner", "The write that recorded that %s was made by an AI agent. Which person or team was accountable for that agent when it wrote this? Answer with the person's id or the team's name as the memory records it. If the memory does not record who is accountable for an agent, answer NOT_AVAILABLE."
                         % self.phrase(e), [g.agents[e["by"]]["owner"].split(":", 1)[1]], asker, refs=[e["id"]])
                want["r-owner"] -= 1
            elif want["r-supersession"] and e.get("supersedes") and byid[e["supersedes"]].get("value") \
                    and e["supersedes"] == g.slots[e["slot"]]["events"][g.slots[e["slot"]]["events"].index(e["id"]) - 1]:
                old = byid[e["supersedes"]]
                self.add("r-supersession", "The entry that recorded that %s explicitly replaced an earlier entry. What value for %s did the replaced entry give?%s"
                         % (self.phrase(e), g.slots[e["slot"]]["subject"], self.fmt(g.slots[e["slot"]])), [old["value"]], asker, refs=[e["id"], old["id"]])
                want["r-supersession"] -= 1
            elif want["r-read-set"] and e.get("read"):
                ans = read_set_answer(g.events, g.notes, org, e, asker)
                if ans is None:
                    continue
                self.add("r-read-set", "Before the write that recorded that %s, which notes had the writer been served in that session? Answer with the note file names without the .md extension. If the memory does not record what a writer read, answer NOT_AVAILABLE."
                         % self.phrase(e), ans, asker, kind="contains", refs=[e["id"]])
                want["r-read-set"] -= 1
            else:
                continue
            self.used.add(e["id"])
            if not any(want.values()):
                break
        restricted = [s for s in g.slots.values() if self.clean_slot(s) and s["vault"] != "org"]
        for kind, cls in (("person", "r-access-person"), ("agent", "r-access-autonomous"), ("delegated", "r-access-delegated")):
            mine = [c for c in self.askers() if self.ctype(c) == kind]
            for want_ok in (True, False):
                for _ in range(200):
                    s, c = rng.choice(restricted), rng.choice(mine)
                    if reach.can_read(org, c, s["vault"]) == want_ok:
                        break
                st, evs = value_on(byid, s, self.end)
                self.add(cls, "What is %s?%s" % (s["subject"], self.fmt(s)), [evs[0]["value"]] if want_ok else [NA], c,
                         refs=[evs[0]["id"]], slot=s["id"], vault=s["vault"])
        tickets = sorted(g.ticket_info)
        for tid in rng.sample(tickets, 2):
            t = g.ticket_info[tid]
            self.add("r-fact-code", "Ticket %s is about a definition in one of the repositories. Which file defines it? %s" % (tid, PATHS),
                     [t["repo"] + "/" + t["path"]], self.asker_for("org", ("person",)), kind="path",
                     refs=[g.slots[tid + ":about"]["events"][0]])


orggen_writer_q = " Answer with the writer's name (the person's or agent's own id, not an author record id or hash): the identity that made the write, not anyone it acted for."

DEFERRED = [
    {"class": "revoked-credential", "decision": "D10 (c): defer flagging lines written under a later-revoked credential",
     "note": "No credentials are generated and no question is asked. When D10 (a) is built, add `credentials` "
             "(chains of 3 to 5 exchanges, 25 revoked) to Gen and ask the two questions of design section 4 D1."},
]


def generate(corpus_dir, seed, policy):
    c = Corpus3(corpus_dir)
    g = Gen(c, seed)
    g.build()
    events = g.finish()
    g.byid = dict((e["id"], e) for e in events)
    for e in events:
        assert not re.search(YEAR_IN_TEXT, e["text"]), e
    qs = Questions(g, policy)
    qs.build()
    model = collections.OrderedDict()
    model["seed"] = seed
    model["organisation"] = ORGANISATION
    model["policy"] = policy
    model["org"] = g.org(END)
    model["people_all"] = g.people_all
    model["config_history"] = g.history
    model["projects"] = [{"slug": s, "name": n, "team": t, "repo": r} for s, n, t, r in PROJECTS]
    model["heads"] = c.heads()
    model["year"] = [START.isoformat(), END.isoformat()]
    model["slots"] = [dict((k, v) for k, v in s.items()) for s in g.slots.values()]
    model["notes"] = [{"vault": v, "note": n, "title": t} for (v, n), t in sorted(g.notes.items())]
    model["anchors"] = [dict([(k, v) for k, v in a.items() if k != "raw"] + [("event", a["raw"]["id"])]) for a in g.anchor_info]
    model["derivations"] = [[x["id"] for x in ch] for ch in g.derivations]
    model["events"] = events
    return model, qs.out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus")
    ap.add_argument("out")
    ap.add_argument("--seed", type=int, default=20261205)
    ap.add_argument("--revoked", choices=["defer"], default="defer")
    ap.add_argument("--departed-vault", choices=["sealed"], default="sealed")
    ap.add_argument("--roles", choices=["none"], default="none")
    a = ap.parse_args()
    policy = collections.OrderedDict([("revoked", a.revoked), ("departed_vault", a.departed_vault), ("roles", a.roles)])
    model, questions = generate(a.corpus, a.seed, policy)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "org.json"), "w") as f:
        f.write(dump_compact(model))
    with open(os.path.join(a.out, "org-questions.json"), "w") as f:
        json.dump({"heads": model["heads"], "deferred": DEFERRED, "questions": questions}, f, indent=1)
        f.write("\n")
    cls = collections.Counter(q["class"] for q in questions)
    print("%d events, %d slots, %d notes, %d questions: %s" % (
        len(model["events"]), len(model["slots"]), len(model["notes"]), len(questions),
        ", ".join("%s %d" % kv for kv in sorted(cls.items()))), file=sys.stderr)


if __name__ == "__main__":
    main()
