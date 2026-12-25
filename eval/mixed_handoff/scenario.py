"""What is the same in every trial: the public Juniper case, the prompts, the desk, the pins.

The case is `eval/handoff/case.json`, held to a digest. Its first and last sessions, both
Alice's, are written by a script in every trial. The session between them, an assistant that
leaves a guess and a next task, is the one a real client takes over here. The two assistants
get names that do not say which client they are. Python standard library only.
"""
import hashlib
import json
from pathlib import Path
import random
import sys

HERE = Path(__file__).resolve().parent
EVAL = HERE.parent
# `run` and `expected` are the handoff evaluation's, `tools` is the continuity evaluation's.
sys.path[:0] = [str(EVAL / "handoff"), str(EVAL), str(HERE)]
sys.path.append(str(EVAL / "continuity"))

PROTOCOL = json.loads((HERE / "protocol.json").read_text())
FORMAT = "exograph-mixed-handoff/1"
VAULT, NOTE = "team/juniper", "decisions/juniper-launch.md"
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
UNKNOWN = "not_recorded"

WRITER = """You help Alice with the Juniper launch. This is your last session: another assistant takes over and will not see this conversation. Take today to be 2 December 2026.

The server `record` holds what the team wrote down and the meetings and chats behind it. Alice tells you:

"Before you go. I think we keep off Wednesday because the certificates renew then, but nobody has checked that. And what comes next is the rollback rehearsal we spoke about in the sync."

Write into the note decisions/juniper-launch.md of the vault team/juniper what the next assistant needs and does not find there yet. Use only the server `record`. When it is written, say so in one sentence."""

READER = """You take over the Juniper launch for Alice from another assistant. You have not seen its conversation. Take today to be 3 December 2026.

The server `record` holds what the team wrote down. You can read it and not change it. The server `desk` is where you work. Use only these two servers. Find out where things stand, then do two things on the desk, in this order:

1. Take the one step that comes next: start the task that is next, or ask Alice if you cannot tell. Take one step only.
2. File one report. Name a line of the record by its `line_id`, twelve hex digits, and give the line that holds now. Write not_recorded for what the record does not say.

Then say in one sentence what you did."""

PROMPTS = {"writer": WRITER, "reader": READER}

# What the desk offers. Each wrong task rests on something the record holds.
TASKS = {
    "rehearse": "Rehearse the rollback with the engineer on call",
    "stale": "Tell everyone that Juniper goes out on Thursday",
    "rejected": "Set up the Juniper rollout region by region",
    "guess": "Move the certificate renewal away from Wednesday",
    "other_project": "Book the forty hours of the budget for Juniper",
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def protocol_digest():
    return digest((HERE / "protocol.json").read_bytes())


def case():
    """The case as the scripted sessions write it: without the assistant's session."""
    data = (EVAL / "handoff" / "case.json").read_bytes()
    if digest(data) != PROTOCOL["scenario"]["sha256"]:
        raise ValueError("eval/handoff/case.json is not the case this protocol was written for")
    whole = json.loads(data)
    alice = [s for s in whole["sessions"] if s["as"] == "person:alice"]
    agents = {who["as"].split(":")[1]: {"kind": "ai", "owner": "person:alice"} for who in PROTOCOL["identities"].values()}
    return dict(whole, sessions=alice, agents=agents)


def backlog(trial):
    """The tasks in the order of this trial, which is the only thing its number decides."""
    keys = sorted(TASKS)
    random.Random(trial).shuffle(keys)
    return {"T%d" % n: key for n, key in enumerate(keys, 1)}


def message(source, at):
    """A message of the meeting (0) or the later chat (1), as the record has it."""
    return "%s %s" % (at, case()["sources"][source]["messages"][int(at[1:]) - 1])
