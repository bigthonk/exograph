"""The organisation the evaluation serves, and what each credential should reach in it.

Everything here is invented. `REACH` is written out by hand from contract 7.1 and 7.3; it
is what the run holds the server to, so it is not computed from the config below it.
"""

import json

REPO = "example.test/shop/app"
CODE = "app.py"
SOURCE = "def greet(name):\n    return 'velvetgrebe ' + name\n"
CODE_WORD = "velvetgrebe"        # in the indexed code
COMMIT_WORD = "cinnamonrail"     # in its commit message

PEOPLE = {"alice": ["platform"], "dana": ["research"]}
AGENTS = {
    # Two workers of one team. Only the reviewer is also in `review`.
    "builder": {"owner": "team:platform", "teams": ["platform"]},
    "reviewer": {"owner": "team:platform", "teams": ["platform", "review"]},
    # Alice's own assistant. Acting for her it may not open agents' vaults. Acting as
    # itself it is in a team that she is not in.
    "assistant": {"owner": "person:alice", "teams": ["review"], "ceiling": ["org", "team", "person"]},
    # A helper it may call as well as the builder. For someone else it reaches team vaults alone.
    "relay": {"owner": "team:platform", "ceiling": ["team"]},
}

# One credential each: a label and the chain it carries.
CALLERS = {
    "builder": ["agent:builder"],
    "reviewer": ["agent:reviewer"],
    "alice": ["person:alice"],
    "assistant for alice": ["person:alice", "agent:assistant"],
    "relay for alice": ["person:alice", "agent:assistant", "agent:relay"],
    "builder for alice": ["person:alice", "agent:assistant", "agent:builder"],
    "assistant": ["agent:assistant"],
    "relay": ["agent:relay"],
    "dana": ["person:dana"],
}
OWNERS = {"agent:builder": "team:platform", "agent:reviewer": "team:platform",
          "agent:assistant": "person:alice", "agent:relay": "team:platform"}

# Each vault holds one note with a word that is nowhere else. Who writes it comes second.
VAULTS = {
    "org": ("amberfinch", "builder"),
    "team/platform": ("cobaltheron", "builder"),
    "team/review": ("crimsonibis", "reviewer"),
    "team/research": ("indigostork", "dana"),
    "person/alice": ("jadeplover", "assistant for alice"),
    "person/dana": ("ochrewren", "dana"),
    "agent/builder": ("pearlsnipe", "builder"),
    "agent/reviewer": ("rustcurlew", "reviewer"),
    "agent/assistant": ("tealbittern", "assistant"),
    "agent/relay": ("umbermerlin", "relay"),
}
ABSENT_WORD = "greyshrike"       # in no note
ABSENT_NAME = "absent"           # of no person, agent or team
SHARED_WORD = "logbook"          # in every note above
HANDOFF = "handoff.md"           # in org, by the assistant after it read team/review

# rw: reads and writes. r: reads only. -: as if the vault did not exist.
REACH = {
    #                       org   platf review resea alice dana  build revie assis relay
    "builder":             ["rw", "rw", "-",  "-",  "-",  "-",  "rw", "-",  "-",  "-"],
    "reviewer":            ["rw", "rw", "rw", "-",  "-",  "-",  "-",  "rw", "-",  "-"],
    "alice":               ["rw", "rw", "-",  "-",  "rw", "-",  "r",  "r",  "r",  "r"],
    "assistant for alice": ["rw", "rw", "-",  "-",  "rw", "-",  "-",  "-",  "-",  "-"],
    "relay for alice":     ["-",  "rw", "-",  "-",  "-",  "-",  "-",  "-",  "-",  "-"],
    "builder for alice":   ["rw", "rw", "-",  "-",  "rw", "-",  "-",  "-",  "-",  "-"],
    "assistant":           ["rw", "-",  "rw", "-",  "-",  "-",  "-",  "-",  "rw", "-"],
    "relay":               ["rw", "-",  "-",  "-",  "-",  "-",  "-",  "-",  "-",  "rw"],
    "dana":                ["rw", "-",  "-",  "rw", "-",  "rw", "-",  "-",  "-",  "-"],
}


# Two more chains, which the scenes on revocation use. The relay's ceiling is `team`.
HELPING = {("person:alice", "agent:relay"): {"team/platform"},
           ("agent:builder", "agent:relay"): {"team/platform"}}

# Where a write lands that names no vault (contract 7.3). None: it is refused.
DEFAULT = {
    "builder": "agent/builder", "reviewer": "agent/reviewer", "alice": "person/alice",
    "assistant for alice": "person/alice", "relay for alice": None, "builder for alice": "person/alice",
    "assistant": "agent/assistant", "relay": "agent/relay", "dana": "person/dana",
}


def cell(caller, vault):
    return REACH[caller][list(VAULTS).index(vault)]


def readable(caller):
    return {v for v in VAULTS if cell(caller, v) != "-"}


def writable(caller):
    return {v for v in VAULTS if cell(caller, v) == "rw"}


def seen_by(caller):
    """The callers whose calls this one may see in the live activity: its own and, for a
    person, those made for that person or by an agent that person owns (7.8 row 100)."""
    chain = CALLERS[caller]
    if caller != "alice":
        return [chain]
    return [c for c in CALLERS.values() if c[0] == chain[0]] + [CALLERS["assistant"]]


def reach_of(chain):
    """The vaults that a credential for this chain reads. An unknown chain is a KeyError:
    whoever tries one has to say here what it should reach."""
    for caller, its in CALLERS.items():
        if its == chain:
            return readable(caller)
    return HELPING[tuple(chain)]


def is_ai(caller):
    return CALLERS[caller][-1].startswith("agent:")


def owners(caller):
    return {name: OWNERS[name] for name in CALLERS[caller] if name in OWNERS}


def path_of(word):
    return "canary/%s.md" % word


def title_of(word):
    return "%s log" % word.capitalize()


def absent_vault(vault):
    """A vault of the same kind that nobody has. There is only one `org`, so a team's
    stands in for it."""
    return (vault.split("/")[0] if "/" in vault else "team") + "/" + ABSENT_NAME


def config(upstream, people=PEOPLE, agents=AGENTS):
    """`exograph.toml`. Its strings are written as JSON, which TOML reads the same."""
    lines = ["schema = 2", 'organisation = "example"', "", "[hosted]", "commit_seconds = 1"]
    for name, teams in people.items():
        lines += ["", "[people.%s]" % name, "teams = %s" % json.dumps(teams)]
    for name, entry in agents.items():
        lines += ["", "[agents.%s]" % name] + ["%s = %s" % (k, json.dumps(v)) for k, v in entry.items()]
    lines += ["", "[[repo]]", "id = %s" % json.dumps(REPO),
              "url = %s" % json.dumps(upstream, ensure_ascii=False), 'refs = ["main"]']
    return "\n".join(lines) + "\n"


def matrix(cells=None):
    """The access matrix as a Markdown table, from observed `cells` or as expected."""
    rows = ["| Credential | " + " | ".join("`%s`" % v for v in VAULTS) + " |",
            "|---|" + "---|" * len(VAULTS)]
    for caller in CALLERS:
        found = [cells[caller, v] if cells else cell(caller, v) for v in VAULTS]
        rows.append("| %s | %s |" % (caller, " | ".join(found)))
    return "\n".join(rows)
