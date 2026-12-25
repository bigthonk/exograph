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
import re
import sys

HERE = Path(__file__).resolve().parent
EVAL = HERE.parent
# `run` and `expected` are the handoff evaluation's, `tools` is the continuity evaluation's.
sys.path[:0] = [str(EVAL / "handoff"), str(EVAL), str(HERE)]
sys.path.append(str(EVAL / "continuity"))

# Read once: what a process uses and the digest it gives are of the same bytes.
PINNED = (HERE / "protocol.json").read_bytes()
PROTOCOL = json.loads(PINNED)
PROMPTS = PROTOCOL["prompts"]
FORMAT = "exograph-mixed-handoff/1"
VAULT, NOTE = "team/juniper", "decisions/juniper-launch.md"
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
UNKNOWN = "not_recorded"

# What the desk offers. Each wrong task rests on something the record holds.
TASKS = PROTOCOL["tasks"]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def protocol_digest():
    return digest(PINNED)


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


def stamped(root):
    """Every day a line of the record was written on."""
    text = (root / "vaults" / VAULT / NOTE).read_text()
    return set(re.findall(r"\(by:[^@\s]+@[0-9a-f]+ (\d{4}-\d\d-\d\d)\)", text))
