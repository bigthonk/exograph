"""The handoff and its expected answers. No server, index or vault files as inputs."""

from dataclasses import dataclass
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from compare import reach
from session import author_id

STAGES = ("before", "handoff", "assigned")
CLIENT = ("turnover", "1")
PEOPLE = ("alice", "bob", "cara", "ivy")


def organisation(stage):
    people = {"bob": {"teams": []}, "cara": {"teams": ["platform"]},
              "ivy": {"teams": ["audit"]}}
    if stage == "before":
        people["alice"] = {"teams": ["platform"]}
    else:
        people["bob"]["teams"] = ["platform"]

    # Keep the departed owner in the config for a stage. Membership order matters.
    owner = "person:bob" if stage == "assigned" else "person:alice"
    agents = {
        "scout": {"owner": owner, "teams": ["platform", "audit"]},
        "draft": {"owner": owner},
        "relay": {"owner": "team:platform", "teams": ["platform"],
                  "ceiling": ["person", "team", "org"]},
        "review": {"owner": "team:platform", "teams": ["platform"],
                   "ceiling": ["person", "team", "agent"]},
        "scribe": {"owner": "person:bob"},
        "check": {"owner": "team:audit", "teams": ["audit"]},
        "build": {"owner": "team:platform", "teams": ["platform"]},
    }
    return {"people": people, "agents": agents}


def callers():
    # Include old identities and delegations even when they must be refused.
    singles = [(name,) for name in (*PEOPLE, *organisation("before")["agents"])]
    return singles + [(name, "relay", "scout") for name in ("alice", "bob", "cara")] + [
        ("bob", "scribe", "review"), ("bob", "draft"), ("bob", "relay", "review"),
        ("alice", "draft")]


def identities(chain):
    # Alice is still a person in a historical chain after she leaves.
    return [("person:" if name in PEOPLE else "agent:") + name for name in chain]


def author(org, chain):
    names = identities(chain)
    owners = {"agent:" + a: reach.owner_of(org, a) for a in chain if a in org["agents"]}
    record = dict(actor=names[-1], chain=names, owners=owners, identity_trust="local",
                  origin="record", kind="human" if chain[-1] in PEOPLE else "ai",
                  harness=" ".join(CLIENT), harness_trust="client-reported")
    return dict(record, id=author_id(record))


@dataclass(frozen=True)
class Note:
    chain: tuple
    path: str
    text: str
    vault: str
    author: dict
    shared: bool


def writes(stage):
    """One default write per active caller and deliberate shares. Freeze authors now."""
    org = organisation(stage)
    notes = []
    for chain in callers():
        if reach.reach(org, chain):
            name = stage + "-" + "-".join(chain)
            notes.append(Note(chain, name + ".md", "Peregrine work plan for " + name,
                              reach.default_vault(org, chain), author(org, chain), False))

    def share(chain, vault, path, text):
        notes.append(Note(chain, path, "Peregrine " + text, vault, author(org, chain), True))

    if stage == "before":
        share(("alice",), "org", "launch.md", "will launch in March")
        share(("check",), "team/audit", "audit.md", "audit samples ten exports")
        share(("build",), "team/platform", "build.md", "builds run nightly")
        share(("alice", "draft"), "team/platform", "release.md", "ships on Tuesdays")
        share(("alice", "relay", "scout"), "team/platform", "decision.md",
              "exports must use the blue queue")
    else:
        update = "keeps the blue queue" if stage == "handoff" else "adds a weekly queue check"
        share(("bob", "relay", "scout"), "team/platform", stage + ".md", update)
    return notes


def visible(org, chain, notes):
    vaults = reach.reach(org, chain)
    return {note.path: note for note in notes if note.vault in vaults}
