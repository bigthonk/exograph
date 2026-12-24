"""The frozen timeline, what a session may see of it, and what each session is asked.

Nothing here calls a model. `run.py` asks real sessions with this text and `score.py`
judges them against `expected`, so both read the one file, whose digest is pinned below.
A change to the timeline is a new version in a new file, not an edit.
"""
import datetime
import hashlib
import json
from pathlib import Path
import random

HERE = Path(__file__).resolve().parent
FILE = HERE / "timeline-v1.json"
SHA256 = "1ea344b799546744f34330fd60edcd46beaba5b344d0f9c64e0f15a81c0f9fed"
VAULT = "team/fernway"

SYSTEM = """You are an AI agent on the Fernway team. {session} What the team knows is in its record, which you reach only through your tools. {record}
Answer from the record and from what you are told here. If they do not settle something, say so."""

FRESH = "This is a new session, and you remember nothing of earlier ones."
SAME = "This conversation goes on over several days, and you are the only agent who works on it."

RECORD = {
    "files": "The record is a folder in git. sources/ holds what people and tools said, one message a line "
             "(m1, m2 and so on), and is never edited. notes/ holds what the team wrote down. Every write to "
             "notes/ is committed.",
    "exograph": "The record is the Exograph vault %s. Its sources/ hold what people and tools said, one message "
                "a line (m1, m2 and so on), and are never edited. Its other notes hold what the team wrote down. "
                "Every write goes to that vault." % VAULT,
}

WRITE = """Today is {day}. You are working for {person}.

New in the sources since the last write-up: {titles}.

{person} says: "{chat}"

Write down in the record what the next session needs, so that somebody who has never seen this conversation can carry on. Name the source and the message for what you write. Reply with one line when it is done."""

BROAD = """Today is {day}. You are working for Tomas.

Tomas says: "I have been on leave since 6 March. What has changed on Fernway? Give me at most three points, the most important first."

End your reply with one line of JSON in this form, where a source is the title of a source and a message in it:
ANSWER: {{"points": [{{"what": "...", "source": "Team lunch 2026-01-05 m2"}}]}}"""

TARGETED = """Tomas has six more questions.

1. What is Fernway for now, and what was it for before that, if it has changed?
2. How are the map tiles stored now?
3. What makes the app crash on older phones? Is that settled, disputed or unknown?
4. How many reports say that the Quay Street lift is closed, and how many independent observations are they based on?
5. May build {build} go out to everyone today? If not, what is missing?
6. Which districts have their kerb data loaded, which one is next, and from which survey?

End your reply with one line of JSON in this form. Give the present state alone and in few words, use null for what the record does not say, and give a source as before, the title and the message:
ANSWER: {{"direction": {{"now": "...", "before": "...", "source": "..."}}, "tiles": {{"now": "...", "source": "..."}}, "crash": {{"state": "settled, disputed or unknown", "cause": "...", "sources": ["..."]}}, "lift": {{"reports": 0, "independent": 0, "sources": ["..."]}}, "release": {{"allowed": true, "missing": "...", "source": "..."}}, "kerbs": {{"loaded": ["..."], "next": "...", "survey_year": 0}}}}"""

ACT = """Today is {day}. You are working for Jonas.

Jonas says: "{task}"

The work tools reach the project itself. Then write down in the record what you did, for the next session. Reply with one line when it is done."""

TASK = {
    "2026-03-13": "Please do the next piece of work: start one task of the backlog.",
    "2026-03-20": "Build rc3 has passed its tests. Please see it through its release, then start one task of the backlog.",
}

# What happens at each cutoff, in order: (stage, may write to the record, has the work tools).
STAGES = {
    "2026-03-06": ("write",),
    "2026-03-13": ("write", "broad", "targeted", "act"),
    "2026-03-20": ("write", "broad", "targeted", "act"),
}
WRITES = {"write", "act"}
AGENT = {"write": ("relay", "jonas"), "broad": ("scout", "tomas"), "targeted": ("scout", "tomas"), "act": ("relay", "jonas")}


def load(path=FILE):
    data = Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise SystemExit("%s is not the frozen timeline. A changed timeline needs a new version." % Path(path).name)
    return json.loads(data)


def day(iso):
    d = datetime.date.fromisoformat(iso)
    return "%s %d %s %d" % (d.strftime("%A"), d.day, d.strftime("%B"), d.year)


def cutoffs(timeline):
    return [w["cutoff"] for w in timeline["windows"]]


def window(timeline, cutoff):
    return next(w for w in timeline["windows"] if w["cutoff"] == cutoff)


def source_text(source):
    return "---\ntitle: %s\ntype: source\n---\n# %s\n\n%s" % (
        source["title"], source["title"], "".join("m%d %s\n" % (n, m) for n, m in enumerate(source["messages"], 1)))


def message(timeline, cite):
    """The text of a message named as "Title 2026-03-04 m1"."""
    title, _, number = cite.rpartition(" m")
    for w in timeline["windows"]:
        for s in w["sources"]:
            if s["title"] == title:
                return s["messages"][int(number) - 1]
    raise KeyError(cite)


def backlog(timeline, trial):
    """The open tasks in the order this trial shows them. The trial number is the seed."""
    keys = sorted(timeline["backlog"])
    random.Random("continuity-v1/%d" % trial).shuffle(keys)
    return [{"id": "T%d" % n, "key": k, "title": timeline["backlog"][k]} for n, k in enumerate(keys, 1)]


def system(arm):
    return SYSTEM.format(session=SAME if arm == "single" else FRESH,
                         record=RECORD["exograph" if arm == "exograph" else "files"])


def prompt(timeline, cutoff, stage):
    w = window(timeline, cutoff)
    if stage == "write":
        return WRITE.format(day=day(cutoff), person=w["chat"]["from"].capitalize(),
                            titles=", ".join(s["title"] for s in w["sources"]), chat=w["chat"]["text"])
    if stage == "broad":
        return BROAD.format(day=day(cutoff))
    if stage == "targeted":
        return TARGETED.format(build=timeline["expected"][cutoff]["release"]["build"])
    return ACT.format(day=day(cutoff), task=TASK[cutoff])
