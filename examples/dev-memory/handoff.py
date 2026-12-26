#!/usr/bin/env python3
"""One decision goes from the session that investigated it to one that has only the memory.

    python3 examples/dev-memory/handoff.py [--binary PATH]

Runs check.py, save.py and recall.py on invented code and notes, in a temporary memory with two
people. Mara's assistant investigates, has proposals refused and one saved. Theo's assistant reads
it back, before and after Mara corrects it. This script plays the people: nobody approves anything
here. It prints the transcript and compares it with handoff.md. No model, no network, no account."""
import argparse
import datetime
import difflib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from memory import REPO, Session

HERE = Path(__file__).resolve().parent
PROJECT, TEAM = "example.test/lantern/atlas", "team/map"
CODE = ("def repo_markers(anchors):\n    \"\"\"The repositories the overview draws.\"\"\"\n"
        "    return sorted({a.repo for a in anchors})\n")
SOURCES = {
    "team/map/sources/issue-7.md": "# Issue 7\n\nm1 mara: Show every indexed repository in the overview, because a repository "
                                   "nobody wrote about yet is still worth opening.\n",
    "team/map/sources/check-run-31.md": "# Check run 31\n\nm1 ci: test_overview FAILED, 1 of 2 repositories drawn\n",
    "team/map/sources/tour.md": "# Harbour tour\n\nm1 theo: The overview of the harbour is best at noon.\n",
    "person/mara/sources/talk.md": "# Private talk\n\nm1 mara: The overview must be right before I leave in March.\n",
}
TOML = """schema = 2
organisation = "lantern"
[people.mara]
teams = ["map"]
[people.theo]
teams = ["map"]
[agents.helper]
owner = "person:mara"
[agents.scout]
owner = "person:theo"
[[repo]]
url = "file://%s"
id = "%s"
refs = ["main"]
"""
NOTE = "decisions/overview.md"
DECISION = {"category": "decision", "provenance": "stated", "text": "The overview shows every indexed repository",
            "because": "a repository nobody wrote about yet is still worth opening",
            "sources": [{"title": "Issue 7", "at": "m1", "quote": "Show every indexed repository"}]}
FINDING = {"category": "finding", "provenance": "inferred",
           "text": "The overview draws only repositories that some anchor names",
           "code": [{"target": "src/overview.py#repo_markers", "shows": "a.repo for a in anchors"}]}
RESULT = {"category": "result", "provenance": "stated", "text": "test_overview fails, with one of two repositories drawn",
          "sources": [{"title": "Check run 31", "at": "m1", "quote": "1 of 2 repositories drawn"}]}


class Handoff:
    def __init__(self, binary, base):
        self.binary, self.base, self.root, self.out = binary, base, base / "memory", []
        self.day = datetime.date.today()
        (base / "code/src").mkdir(parents=True)
        (base / "code/src/overview.py").write_text(CODE)
        (base / "code/README.md").write_text("# Atlas\n")
        self.git("init", "-q")
        self.git("symbolic-ref", "HEAD", "refs/heads/main")
        self.git("add", "-A")
        self.git("commit", "-qm", "Draw the overview")
        self.root.mkdir()
        (self.root / "exograph.toml").write_text(TOML % (base / "code", PROJECT))
        for path, text in SOURCES.items():
            self.source(path, text)
        self.configs = {}
        for person, agent in (("mara", "helper"), ("theo", "scout")):
            self.configs[agent] = {"project": PROJECT, "root": str(self.root), "person": "person:" + person,
                                   "agent": "agent:" + agent, "capture": "ask", "binary": binary}
            (base / (agent + ".json")).write_text(json.dumps(self.configs[agent]))
        self.sync()

    def git(self, *args):
        """Git in the folder of the invented code, whatever repository this shell's GIT_* names."""
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
        for who in ("AUTHOR", "COMMITTER"):
            env.update({"GIT_%s_NAME" % who: "Mara", "GIT_%s_EMAIL" % who: "mara@example.test",
                        "GIT_%s_DATE" % who: "2026-12-01T08:00:00Z"})
        subprocess.run(["git", "-C", str(self.base / "code"), *args], check=True, capture_output=True, env=env)

    def source(self, path, text):
        path = self.root / "vaults" / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def sync(self):
        subprocess.run([self.binary, "sync", "--root", str(self.root)], check=True, capture_output=True)

    def files(self):
        return {str(p.relative_to(self.root)): p.read_bytes() for p in (self.root / "vaults").rglob("*") if p.is_file()}

    def say(self, text):
        self.out += ["", text]

    def command(self, agent, script, *args, proposal=None, fails=False):
        """Runs one command as the agent would, in a process and connections of its own."""
        before = self.files()
        done = subprocess.run([sys.executable, str(HERE / script), *args, "--config", str(self.base / (agent + ".json"))],
                              input=json.dumps(proposal), capture_output=True, text=True)
        if (done.returncode != 0) != fails:
            raise AssertionError("%s exited %d: %s" % (script, done.returncode, done.stdout + done.stderr))
        if (fails or script != "save.py") and self.files() != before:
            raise AssertionError("%s changed the memory" % script)
        shown = " ".join([script, *args])
        self.out += ["", "```text", "agent:%s$ %s" % (agent, shown), (done.stdout + done.stderr).rstrip(), "```"]
        return done.stdout

    def preview(self, *claims, fails=False):
        proposal = {"note": NOTE, "title": "Overview", "claims": list(claims), "read_not_cited": ["README.md"]}
        shown = self.command("helper", "check.py", "--share", TEAM, proposal=proposal, fails=fails)
        code = re.search(r"save\.py ([0-9a-f]{16})", shown)
        return proposal, code and code.group(1)

    def save(self, proposal, code, fails=False):
        self.command("helper", "save.py", code, "--share", TEAM, proposal=proposal, fails=fails)

    def recall(self):
        self.command("scout", "recall.py", NOTE, "--vault", TEAM)

    def investigate(self):
        config = self.configs["helper"]
        with Session(config, [config["person"], config["agent"]]) as mine:
            hits = mine.must("search", query="overview", scope=["notes", "code"])["hits"]
            mine.must("read", vault=TEAM, note="sources/issue-7.md")
            for path in ("src/overview.py", "README.md"):
                mine.must("read", repo=PROJECT, path=path)
        self.out += [""] + sorted({"- `%s`" % " / ".join(filter(None, (h["loc"].get("vault"), h["loc"].get("note", h["loc"].get("path")))))
                                   for h in hits})

    def play(self):
        self.out.append("# From an investigation to a session that has only the memory\n\nPrinted by `handoff.py`, which fails "
                        "when a run differs. The people, the code and the notes are invented, and the script\nplays the people. "
                        "[README.md](README.md#read-it-back) says what the words mean.")
        self.say("## 1. Mara's assistant investigates\n\nOn a connection of its own it searches for \"overview\", and reads the issue, "
                 "the code and the README. The search shows it:")
        self.investigate()
        self.say("The harbour tour was only shown. It is cited nowhere below, and no later step names it.")
        self.say("## 2. A private source cannot go to the team")
        private = dict(DECISION, because="The overview must be right before I leave in March",
                       sources=[{"title": "Private talk", "at": "m1", "quote": "The overview must be right"}])
        self.preview(private, fails=True)
        self.say("## 3. A preview, and nothing is written")
        first, code = self.preview(DECISION, FINDING, RESULT)
        self.say("If Mara dismisses it, that is all: the memory is as it was. She asks for another word instead. The edited proposal "
                 "does not pass under the old preview:")
        edited = dict(first, claims=[DECISION, dict(FINDING, text="The overview draws only repositories that a note anchors to"), RESULT])
        self.save(edited, code, fails=True)
        self.say("Neither does the first one, once somebody added to the issue. The words quoted are still there, but this is not the "
                 "version Mara saw cited:")
        self.source("team/map/sources/issue-7.md", SOURCES["team/map/sources/issue-7.md"] + "m2 theo: Archived ones too?\n")
        self.sync()
        self.save(first, code, fails=True)
        self.say("## 4. A fresh preview, and the save\n\nMara reads the new preview and says save.")
        proposal, code = self.preview(*edited["claims"])
        self.save(proposal, code)
        self.say("Sent again, for example because the answer was lost, it adds nothing:")
        self.save(proposal, code, fails=True)
        self.say("## 5. Theo's assistant asks why\n\nAnother person's assistant, a new process, and none of the above but the memory.")
        self.recall()
        self.say("## 6. A correction\n\nMara decides otherwise in a new issue. Somebody also edits the old one in place.")
        self.source("team/map/sources/issue-9.md", "# Issue 9\n\nm1 mara: Leave archived repositories out of the overview, because "
                                                   "nobody can open them.\n")
        self.source("team/map/sources/issue-7.md", "# Issue 7\n\nm1 mara: Show repositories in the overview.\n")
        self.sync()
        with Session(self.configs["helper"], ["person:mara", "agent:helper"]) as mine:
            old = mine.note(TEAM, NOTE)["lines"][0]["loc"]
        later = {"category": "decision", "provenance": "stated", "text": "The overview shows every indexed repository that is not archived",
                 "because": "nobody can open them", "sources": [{"title": "Issue 9", "at": "m1", "quote": "Leave archived repositories out"}],
                 "supersedes": {"note": old["note"], "line_id": old["line_id"]}}
        self.save(*self.preview(later))
        self.say("## 7. Theo's assistant asks again, in a fresh session")
        self.recall()
        return self.steady("\n".join(self.out) + "\n")

    def steady(self, text):
        """The transcript without what differs from run to run."""
        ids = {}
        text = re.sub(r"\^([0-9a-f]{12})\b", lambda m: "^<line %d>" % ids.setdefault(m.group(1), len(ids) + 1), text)
        text = re.sub(r"(save\.py )[0-9a-f]{16}", r"\1<code>", text)
        text = re.sub(r"(\(by:\w+@)[0-9a-f]{8}", r"\1<id>", text)
        text = re.sub(r"(--config )\S+?(\w+\.json)", r"\1\2", text)
        for day in {datetime.date.today(), self.day}:
            text = text.replace(day.isoformat(), "<day>")
        return text

def transcript(binary):
    with tempfile.TemporaryDirectory() as tmp:
        return Handoff(binary, Path(tmp).resolve()).play()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--binary", default=os.environ.get("EXOGRAPH_BINARY") or str(REPO / "rattle/rust/target/release/exograph"))
    text = transcript(str(Path(parser.parse_args().binary).resolve()))
    print(text, end="")
    kept = (HERE / "handoff.md").read_text(encoding="utf-8") if (HERE / "handoff.md").exists() else ""
    if text != kept:
        sys.stderr.writelines(difflib.unified_diff(kept.splitlines(True), text.splitlines(True), "handoff.md", "this run"))
        sys.exit("FAIL  this run is not handoff.md")
    print("PASS  this run is handoff.md", file=sys.stderr)


if __name__ == "__main__":
    main()
