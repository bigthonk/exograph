"""Who reaches which vault: docs/CONTRACT.md section 7.3, written again in Python.

This is the eval's own reading of the contract, kept independent of the Rust code so
that the two can be checked against each other. Python standard library only, 3.9.

An organisation is a dict:

    {"people": {"alice": {"teams": ["platform"]}, ...},
     "agents": {"juno": {"owner": "team:platform", "teams": ["platform"],
                         "ceiling": ["org", "team", "person", "agent"], "kind": "ai"}, ...}}

A chain is a list of bare names, first the identity the work is for, last the one
making the call: ["alice", "alice-assistant", "review-bot"]. Names are unique across
people, agents and teams (7.1), so a bare name says its kind.

Vault ids are as in 7.2: "org", "team/<t>", "person/<p>", "agent/<a>".

Departures (7.1, decision 17): an agent whose owner is a person with no entry under
`people` passes to its first team, or is suspended when it has none (`owner_of`). A
suspended agent, or an identity the config does not hold, makes a chain reach nothing,
and no one reads a suspended agent's vault (decision D9 a). Set 2 has no departures, so
this changes none of its answers.

One point the contract leaves open, and how it is read here:

- 7.3 cuts reach to nothing when a later agent "may not act for the chain's first
  identity (7.1)", but 7.1 only says whom an agent may act for among *people*. When the
  chain starts with an agent (an autonomous agent calling another), this module lets a
  team-owned agent act for any member of its owning team, people and agents alike (a team
  is "a group of people and agents"), and a person-owned agent for its owner only.
  `AGENT_MAY_ACT_FOR_AGENT = False` is the strict reading: then no agent may act for an
  agent, and every chain that starts with an agent and has more than one link reaches
  nothing.
"""

AGENT_MAY_ACT_FOR_AGENT = True
KINDS = ("org", "team", "person", "agent")


def kind_of(org, name):
    if name in org["people"]:
        return "person"
    if name in org["agents"]:
        return "agent"
    raise KeyError("unknown identity: %s" % name)


def team_members(org, team):
    """People and agents that name the team, sorted."""
    return sorted([p for p, d in org["people"].items() if team in d.get("teams", [])] +
                  [a for a, d in org["agents"].items() if team in d.get("teams", [])])


def teams_of(org, name):
    d = org["people"].get(name) or org["agents"].get(name) or {}
    return list(d.get("teams", []))


def owner_of(org, agent):
    """7.1: the agent's owner. When the owner is a person who has left (no entry under
    `people`), the agent passes to its first team; with no team it is suspended and this
    returns None (decision 17; `src/access/reach.rs` owner_of)."""
    owner = org["agents"][agent]["owner"]
    okind, oname = owner.split(":", 1)
    if okind == "person" and oname not in org["people"]:
        teams = org["agents"][agent].get("teams") or []
        return "team:" + teams[0] if teams else None
    return owner


def suspended(org, agent):
    return owner_of(org, agent) is None


def may_act_for(org, agent, first):
    """7.1: an agent owned by a person acts for that person only; one owned by a team
    acts for any person in that team (and, by this module's reading, any agent in it).
    A suspended agent acts for no one."""
    owner = owner_of(org, agent)
    if owner is None:
        return False
    okind, oname = owner.split(":", 1)
    fkind = kind_of(org, first)
    if fkind == "agent" and not AGENT_MAY_ACT_FOR_AGENT:
        return False
    if okind == "person":
        return fkind == "person" and first == oname
    if okind == "team":
        return first in team_members(org, oname)
    raise ValueError("bad owner %r" % owner)


def owned_agents(org, person):
    """Agents a person owns, or that a team of the person owns."""
    mine = set(["team:" + t for t in teams_of(org, person)] + ["person:" + person])
    return sorted(a for a in org["agents"] if owner_of(org, a) in mine)


def reach(org, chain):
    """{vault id: "rw" or "r"} for a chain, per the table in 7.3."""
    if not chain or len(set(chain)) != len(chain):
        return {}
    first = chain[0]
    for x in chain:
        if x not in org["people"] and x not in org["agents"]:
            return {}  # an identity the config does not hold (one who has left)
        if x in org["agents"] and suspended(org, x):
            return {}  # a suspended agent: its credentials are refused
    out = {"org": "rw"}
    if kind_of(org, first) == "person":
        for t in teams_of(org, first):
            out["team/" + t] = "rw"
        out["person/" + first] = "rw"
        for a in owned_agents(org, first):
            out.setdefault("agent/" + a, "r")  # an owner's reach into an agent's vault is read-only
    else:
        for t in teams_of(org, first):
            out["team/" + t] = "rw"
        out["agent/" + first] = "rw"
    for agent in chain[1:]:
        if kind_of(org, agent) != "agent" or not may_act_for(org, agent, first):
            return {}
        ceiling = org["agents"][agent].get("ceiling") or list(KINDS)
        out = dict((v, m) for v, m in out.items() if v.split("/")[0] in ceiling)
    return out


def can_read(org, chain, vault):
    return vault in reach(org, chain)


def can_write(org, chain, vault):
    return reach(org, chain).get(vault) == "rw"


def default_vault(org, chain):
    """7.3: a write with no vault named goes to the chain's own private vault."""
    return ("person/" if kind_of(org, chain[0]) == "person" else "agent/") + chain[0]


def org_from_facts(facts):
    """The organisation behind facts.py (a1 to a8), in this module's shape."""
    people = sorted(w for w, k in facts.WRITERS.items() if k == "human")
    org = {"people": dict((p, {"teams": sorted(t for t, m in facts.TEAMS.items() if p in m)}) for p in people),
           "agents": {}}
    for a, k in sorted(facts.WRITERS.items()):
        if k == "human":
            continue
        org["agents"][a] = {"kind": k, "owner": facts.OWNERS[a],
                            "teams": sorted(t for t, m in facts.TEAMS.items() if a in m),
                            "ceiling": list(KINDS)}
    return org


def fact_vault(event):
    """The vault of an event in facts.py: named, or else from its visibility."""
    if event.get("vault"):
        return event["vault"]
    if event["visibility"] == "shared":
        return "org"
    if event["visibility"] == "private":
        return "person/" + (event.get("chain") or [event["by"]])[0]
    raise ValueError(event["id"])
