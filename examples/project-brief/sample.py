#!/usr/bin/env python3
"""Lantern, an invented museum that builds an audio guide, as a disposable Exograph root.

    python3 examples/project-brief/sample.py <new folder> --binary <exograph> [--commits 300]

Ines decides, Omar works, and the agent Relay writes for Omar. The reader was last there on
8 March 2026 and comes back on the 16th.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

SINCE, ON = "2026-03-09", "2026-03-16"
VAULT, REPO = "team/guide", "example.test/lantern/guide"
CALLER = ["--as", "agent:relay", "--for", "person:omar"]

CONFIG = """schema = 2
organisation = "lantern"
[people.ines]
teams = ["guide", "board"]
[people.omar]
teams = ["guide"]
[agents.relay]
owner = "person:omar"
"""

SOURCES = {
    "Kickoff 2026-02-16": [
        "Ines: The guide leads each visitor along the shortest tour. That is what it is for.",
        "Ines: No build goes to visitors until I have said yes to that exact build.",
        "Omar: I would put the audio of a floor into one bundle.",
        "Ines: Fine. And everything in one language for now."],
    "Weekly call 2026-03-10": [
        "Omar: Builds take 40 seconds now, and there were 31 commits since Friday.",
        "Ines: Nine of thirty visitors turned back at the stairs. Nobody asked for a shorter tour.",
        "Ines: So the guide now leads along tours without stairs. The shortest tour is no longer the aim.",
        "Ines: From 1 April it speaks two languages. Not before.",
        "Omar: The stand-up moves to half past nine."],
    "Audio thread 2026-03-12": [
        "Omar: A bundle has to be loaded again whenever one room changes. I want one file for each room.",
        "Ines: Agreed.",
        "ci: build 140 passes with one file for each room"],
    "Desk note 2026-03-14": ["Ines: The museum has closed at five since the 1st. I forgot to tell you."],
    "Crash thread 2026-03-13": [
        "Relay: The guide crashed on seven old phones, all with the audio bundle. I infer the bundle causes it.",
        "Omar: Mine crashed without the bundle. I do not think that is it."],
    "Build log 2026-03-13": ["rc3: 431 of 431 tests pass"],
}
MACHINE = {"Build log 2026-03-13"}


def line_id(text):
    return hashlib.sha256(text.encode()).hexdigest()[:12]


class Notes(dict):
    """Lines by note title. `add` gives a pointer to the line it wrote."""

    def add(self, title, category, says, by, written, cite=None, tag="stated", effective=None, end=None):
        when = "" if not effective else " @effective[%s,%s)" % (effective, end) if end else " @effective:" + effective
        text = "[%s]%s %s #%s" % (category, when, says, tag)
        text += " (by:%s %s)" % (by, written) if written else ""
        text += " src:[[%s]] @%s" % cite if cite else ""
        text += " (%s)" % written if written and not effective else ""
        self.setdefault(title, []).append(text)
        return "[[%s#^%s]]" % (title, line_id(text))


def story():
    """The notes, and pointers to the lines that the tests and the comparison name."""
    n, at = Notes(), {}
    kickoff, call = "Kickoff 2026-02-16", "Weekly call 2026-03-10"
    at["aim"] = n.add("Direction", "goal", "The guide leads along the shortest tour", "ines", "2026-02-16", (kickoff, "m1"))
    at["new aim"] = n.add("Direction", "supersedes", "The guide leads along tours without stairs " + at["aim"],
                          "relay", "2026-03-10", (call, "m3"))
    at["gate"] = n.add("Release", "rule", "No build goes to visitors until Ines says yes to that exact build",
                       "relay", "2026-02-16", (kickoff, "m2"))
    at["may rc3"] = n.add("Release", "question", "May build rc3 go to visitors? It needs a yes from Ines " + at["gate"],
                          "omar", "2026-03-12")
    n.add("Release", "check", "Build rc3 passes 431 of 431 tests", "relay", "2026-03-13", ("Build log 2026-03-13", "m1"))
    at["tests pass"] = n.add("Release", "supersedes", "Build rc3 is ready, every test passes " + at["may rc3"], "relay",
                             "2026-03-13", ("Build log 2026-03-13", "m1"))
    at["bundle"] = n.add("Audio", "decision", "The audio of a floor is one bundle", "relay", "2026-02-16", (kickoff, "m4"))
    at["files"] = n.add("Audio", "supersedes", "The audio of each room is a file of its own " + at["bundle"], "relay",
                        "2026-03-12", ("Audio thread 2026-03-12", "m2"))
    at["one language"] = n.add("Words", "decision", "The guide speaks one language", "relay", "2026-02-16", (kickoff, "m4"))
    at["two languages"] = n.add("Words", "supersedes", "The guide speaks two languages " + at["one language"], "relay",
                                "2026-03-10", (call, "m4"), effective="2026-04-01")
    at["closing"] = n.add("Hours", "decision", "The museum closes at five", "relay", "2026-03-14",
                          ("Desk note 2026-03-14", "m1"), effective="2026-03-01")
    at["cause"] = n.add("Crash", "fact", "The audio bundle causes the crash on old phones", "relay", "2026-03-13",
                        ("Crash thread 2026-03-13", "m1"), tag="inferred")
    at["not the cause"] = n.add("Crash", "contradiction", "Omar's phone crashed without the bundle " + at["cause"],
                                "relay", "2026-03-13", ("Crash thread 2026-03-13", "m2"))
    at["next"] = n.add("Plan", "next", "Record the tour of the east stairs " + at["aim"], "omar", "2026-03-05")
    n.add("Plan", "status", "The west wing is recorded", "omar", "2026-03-06")
    return n, at


# What the caller may not read, or did not ask about. Each would win the lead if it were ranked.
ELSEWHERE = {
    "team/board": ("The guide is sold and the project ends", "ines"),
    "person/ines": ("Stop the guide next week", "ines"),
    "person/omar": ("Omar moves to another project", "omar"),
}


def decoy(says, by, title="Direction"):
    """A newer change of a goal, with a next step that rests on the old one."""
    n = Notes()
    old = n.add(title, "goal", "Before that, " + says, by, "2026-02-16")
    n.add(title, "supersedes", says + " " + old, by, "2026-03-16")
    n.add(title, "next", "Prepare for it " + old, by, "2026-03-05")
    return n


def git(folder, *args, day=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    if day:
        env.update(GIT_AUTHOR_DATE=day, GIT_COMMITTER_DATE=day)
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.test", "-c",
                    "commit.gpgsign=false", *args], cwd=folder, env=env, check=True, stdout=subprocess.DEVNULL)


def write_repo(folder, commits):
    """Routine commits, spread over the period."""
    folder.mkdir(parents=True)
    git(folder, "init", "-q", "-b", "main")
    for n in range(commits):
        day = "2026-03-%02dT%02d:%02d:00Z" % (9 + 7 * n // commits, 8 + n % 10, n % 60)
        git(folder, "commit", "-q", "--allow-empty", "-m", "player: tidy up part %d" % (n + 1), day=day)


def source_text(title, messages, machine):
    return "---\ntitle: %s\ntype: source\n%s---\n# %s\n\n%s" % (
        title, "origin: automation\n" if machine else "", title,
        "".join("m%d %s\n" % x for x in enumerate(messages, 1)))


def write_notes(root, vault, notes, sources=()):
    for title, lines in notes.items():
        path = root / "vaults" / vault / ("project/%s.md" % title.lower().replace(" ", "-"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("---\ntitle: %s\n---\n# %s\n\n## Observations\n\n%s" % (
            title, title, "".join("- %s\n" % x for x in lines)), encoding="utf-8")
    for title in sources:
        path = root / "vaults" / vault / ("sources/%s.md" % title.lower().replace(" ", "-"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source_text(title, SOURCES[title], title in MACHINE), encoding="utf-8")


def write_root(root, binary, notes=None, commits=0, elsewhere=True):
    root = Path(root)
    root.mkdir(parents=True)
    config = CONFIG
    if commits:
        write_repo(root / "work", commits)
        config += '[[repo]]\nid = "%s"\nurl = %s\nrefs = ["main"]\n' % (REPO, json.dumps(str((root / "work").resolve())))
    (root / "exograph.toml").write_text(config, encoding="utf-8")
    write_notes(root, VAULT, story()[0] if notes is None else notes, SOURCES)
    if elsewhere:
        for vault, (says, by) in ELSEWHERE.items():
            write_notes(root, vault, decoy(says, by))
    subprocess.run([binary, "sync", "--root", str(root)], check=True, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL)
    return root


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder")
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--commits", type=int, default=300)
    given = parser.parse_args()
    write_root(given.folder, given.binary, commits=given.commits)
