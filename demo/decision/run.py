#!/usr/bin/env python3
"""Follow one decision while the function it is pinned to is edited, renamed, moved and
removed. Real binary, temporary root, no network. README.md tells the story."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
REPO = "example.test/juniper/webhooks"
EXPECTED = json.loads((HERE / "expected.json").read_text())
CORRECTION = json.loads((HERE / "correction.json").read_text())
REVISIONS = {row["commit"]: row for row in EXPECTED["revisions"]}


def check(label, got, want):
    if got != want:
        raise AssertionError(f"{label}: got {got!r}, expected {want!r}")


def git(directory, *args, **kwargs):
    return subprocess.run(["git", "-C", directory, *args], check=True, text=True,
                          stdout=subprocess.PIPE, **kwargs).stdout.strip()


class Root:
    """A copy of the committed root, with a mirror that already holds the whole history."""

    def __init__(self, binary, path):
        self.binary, self.path = binary, path
        shutil.copytree(HERE / "root", path)
        self.mirror = path / "mirrors" / (REPO + ".git")
        self.mirror.mkdir(parents=True)
        git(self.mirror, "init", "-q", "--bare", "-b", "main", "--object-format=sha1")
        with open(HERE / "history.fi", "rb") as history:
            git(self.mirror, "fast-import", "--quiet", "--done", stdin=history)

    def move_to(self, row):
        """Put the mirror's branch where a fetch would leave it, and index that."""
        check(f"tag {row['name']}", git(self.mirror, "rev-parse", row["name"]), row["commit"])
        git(self.mirror, "update-ref", "refs/heads/main", row["commit"])
        self.index(row)

    def index(self, row):
        """The indexer's work, which a running server does by itself."""
        done = subprocess.run([self.binary, "sync", "--root", self.path, "--no-fetch"],
                              check=True, stdout=subprocess.PIPE, text=True)
        repo, = json.loads(done.stdout)["repos"]
        check("indexed offline", (repo["cloned"], repo["fetched"], repo["missing_refs"],
                                  repo["refs"][0]["new_head"]), (False, False, [], row["commit"]))

    def call(self, person, tool, **args):
        """One tool call in a process of its own, so nothing is remembered between calls."""
        done = subprocess.run([self.binary, "call", "--root", self.path, "--as",
                               "person:" + person, tool, json.dumps(args)],
                              capture_output=True, text=True)
        check(f"{tool} {args}: {done.stderr.strip()}", done.returncode, 0)
        body = json.loads(done.stdout)
        check(f"{tool} is whole", (body.get("more", False), body.get("truncated", False)),
              (False, False))
        return body


def place(loc):
    path = loc.get("note") or f"{loc['path']}#{loc['symbol']}"
    first, last = loc["lines"]
    return f"{path}:{first}" if first == last else f"{path}:{first}-{last}"


class Engineer:
    """Ines, who was not there. She starts from a search and uses only tool answers."""

    def __init__(self, root):
        self.ask = lambda tool, **args: root.call("ines", tool, **args)

    def note_line(self, loc):
        read = self.ask("read", vault=loc["vault"], note=loc["note"], lines=loc["lines"],
                        verbosity="detailed")
        line, = read["lines"]
        check("cited line", line["loc"], loc)
        return line, read["text"]

    def rationale(self, loc):
        """Who said it, on what evidence, and the code as it was at the pin."""
        line, text = self.note_line(loc)
        links = self.ask("links", vault=loc["vault"], note=loc["note"], line_id=loc["line_id"],
                         direction="out", verbosity="detailed")["edges"]
        pin, = line["anchors"]
        code = self.ask("read", anchor=pin["anchor"])
        evidence = [e["to"] for e in links if e.get("name") == "src"]
        return {
            "at": place(loc), "line_id": loc["line_id"], "text": text,
            "category": line["category"], "author": line["author"]["actor"],
            "valid": line["valid"], "replaced_by": line.get("superseded_by", []),
            "pointers": line["pointers"],
            "evidence": [loc["note"] for loc in evidence],
            "evidence_text": [self.ask("read", vault=loc["vault"], note=loc["note"])["text"]
                              for loc in evidence],
            "mentions": [e["to"] for e in links if e.get("name") == "mentions"],
            "pin": pin, "pinned_at": code["loc"], "pinned_text": code["text"],
        }

    def touches(self, path, symbol):
        """The commits that touched a symbol, oldest first: (commit, letter, commit's symbols)."""
        log = self.ask("history", op="log", repo=[REPO], path=path, symbol=symbol,
                       verbosity="detailed")["commits"]
        return [(commit, touch["touch"]) for commit in reversed(log) for touch in commit["symbols"]
                if (touch["path"], touch["symbol"]) == (path, symbol)]

    def edits(self, pinned):
        """The commits that changed the pinned symbol after its pin."""
        commits = self.touches(pinned["path"], pinned["symbol"])
        pin = [c["loc"]["commit"] for c, _ in commits].index(pinned["commit"])
        return [commit for commit, touch in commits[pin + 1:] if touch == "M"]

    def find(self, path, symbol):
        """Where the symbol is at the head, or the commit that lost it and its leads.

        Exograph records a delete and an add, and never says that one became the other. So
        whatever the same commit added is a lead for a person to check, not a finding."""
        commit, touch = self.touches(path, symbol)[-1]
        if touch != "D":
            found = self.ask("symbol", op="definitions", name=symbol, repo=[REPO])["symbols"]
            loc, = [s["loc"] for s in found if s["loc"]["path"] == path]
            return loc
        added = [(s["path"], s["symbol"]) for s in commit["symbols"] if s["touch"] == "A"]
        # A file that moves adds every symbol in it: the same name is then the better lead.
        added = [a for a in added if a[1] == symbol] or added
        return {"lost": f"{path}#{symbol}", "in": commit, "leads": [self.find(*a) for a in added]}

    def trace(self):
        hit, = self.ask("search", query="failed webhook", scope=["notes"],
                        kind=["decision"])["hits"]
        decision = self.rationale(hit["loc"])
        mention, = decision["mentions"]
        alternative, words = self.note_line(mention)
        other_pin, = alternative["anchors"]
        other_code = self.ask("read", anchor=other_pin["anchor"])["text"]
        replacements = [self.rationale(loc) for loc in decision["replaced_by"]]
        pinned = decision["pinned_at"]
        # What a reader sees without asking for detail: the prompt to review.
        note = self.ask("read", vault="org", note="retries.md")
        log = self.ask("history", op="log", repo=[REPO], verbosity="detailed")["commits"]
        return {"latest": log[0], "decision": decision,
                "alternative": dict(alternative, text=words, pin=other_pin, pinned_text=other_code),
                "replacements": replacements,
                "edits": self.edits(pinned), "code": self.find(pinned["path"], pinned["symbol"]),
                "flagged": note.get("drift", []), "superseded": note.get("superseded", [])}


def credit(commit):
    row = REVISIONS[commit["loc"]["commit"]]
    check(f"subject of {row['name']}", commit["subject"], row["subject"])
    return f"{row['name']} by {commit['author']['name']}"


def cite(commit):
    return f"{commit['loc']['commit'][:7]} {commit['author']['name']}, \"{commit['subject']}\""


def check_rationale(label, got, want, commit, valid):
    """The words, author, evidence and pinned code stay the same at every revision."""
    for key in ("at", "author", "evidence", "pinned_text"):
        check(f"{label} {key}", got[key], want[key])
    check(f"{label} anchor", got["pin"]["anchor"], want["anchor"])
    check(f"{label} evidence text", got["evidence_text"],
          [(HERE / "root/vaults/org" / note).read_text() for note in want["evidence"]])
    check(f"{label} pin", (place(got["pinned_at"]), got["pinned_at"]["commit"]),
          (want["pinned_at"], commit))
    check(f"{label} dates", got["valid"], valid)


def check_trace(row, got, correction):
    want, decision = EXPECTED["decision"], got["decision"]
    committed = (HERE / "root/vaults/org/retries.md").read_text().splitlines(keepends=True)
    check("decision text", decision["text"], committed[12])
    check("decision", (decision["category"], decision["line_id"]), ("decision", want["line_id"]))
    # Only the correction ends the decision. Drift leaves it open.
    ends = {"to": EXPECTED["correction"]["from"]} if correction else {}
    check_rationale("decision", decision, want, EXPECTED["revisions"][0]["commit"],
                    {"from": want["from"], **ends})
    other = got["alternative"]
    check("alternative", (other["category"], other["text"], other["author"]["actor"]),
          ("alternative", committed[11], want["author"]))
    check("alternative pin", {"at": place(other["loc"]), "anchor": other["pin"]["anchor"],
                              "pinned_text": other["pinned_text"]}, want["alternative"])

    check("replacements", [r["line_id"] for r in got["replacements"]],
          [correction["line_id"]] if correction else [])
    for reply in got["replacements"]:
        check("correction", (reply["category"], reply["replaced_by"]),
              (EXPECTED["correction"]["category"], []))
        check("correction text", CORRECTION["observations"][0]["text"] in reply["text"], True)
        check("correction pointer", [(p["type"], p["line_id"], p["resolved"])
                                     for p in reply["pointers"]],
              [("supersedes", want["line_id"], True)])
        check_rationale("correction", reply, EXPECTED["correction"],
                        EXPECTED["revisions"][3]["commit"],
                        {"from": EXPECTED["correction"]["from"]})
    check("superseded", [(s["line"], [loc["line_id"] for loc in s["by"]])
                         for s in got["superseded"]],
          [(13, [correction["line_id"]])] if correction else [])

    pins = {"decision": decision["pin"], "alternative": other["pin"]}
    for reply in got["replacements"]:
        pins["correction"] = reply["pin"]
    drift = {k: v for k, v in row["drift"].items() if k != "correction" or correction}
    check("drift", {k: pin["drift"] for k, pin in pins.items()}, drift)
    for key, pin in pins.items():
        check(f"{key} head", (pin["head"], pin["basis"]),
              (row["commit"], "lines" if key == "alternative" else "symbol"))
    # A plain read asks for review of every pin that is not `none`, and of no other.
    check("flagged", got["flagged"], sorted((p for p in pins.values() if p["drift"] != "none"),
                                            key=lambda pin: pin["line"]))

    check("latest commit", credit(got["latest"]), f"{row['name']} by {row['author']}")
    check("edits", [credit(c) for c in got["edits"]], row["edits"])
    check("code", plain(got["code"], row["commit"]), row["code"])


def plain(code, head):
    """`Engineer.find` as the answer key writes it."""
    if "lost" in code:
        return {"lost": code["lost"], "in": credit(code["in"]),
                "leads": [plain(lead, head) for lead in code["leads"]]}
    check("found at the head", code["commit"], head)
    return place(code)


def tell_code(code, label="code now", indent=""):
    if "lost" not in code:
        print(f"  {label:9} {indent}{place(code)}")
        return
    print(f"  {label:9} {indent}{code['lost']} is gone: {cite(code['in'])}")
    for lead in code["leads"]:
        tell_code(lead, "lead", indent + "  ")
    if not code["leads"]:
        print(f"  {'':9} {indent}  no lead: that commit added no symbol")


def tell(row, got):
    """The revision in words. Every fact comes from the trace, not from the answer key."""
    decision = got["decision"]
    drift = decision["pin"]["drift"]
    print(f"\n{row['name']}  {cite(got['latest'])}")
    print(f"  drift     {drift}" + ("" if drift == "none" else ", so review it"))
    for commit in got["edits"]:
        print(f"  edited    {cite(commit)}")
    tell_code(got["code"])
    for reply in got["replacements"]:
        print(f"  replaced  {reply['at']} by {reply['author']}, evidence "
              f"{reply['evidence'][0]}, its own drift {reply['pin']['drift']}")
    if not got["replacements"]:
        print(f"  replaced  no, {decision['author']}'s decision stands")


def check_unresolved(root, row):
    """Pins that cannot be compared are neither changed nor gone."""
    note = root.call("ines", "read", vault="org", note="open-questions.md", verbosity="detailed")
    pins = [pin for line in note["lines"] for pin in line["anchors"]]
    check("unresolved pins", len(pins), len(EXPECTED["unresolved"]))
    for pin, want in zip(pins, EXPECTED["unresolved"]):
        check("unresolved", (pin["anchor"], pin["drift"], pin["basis"], pin.get("head")),
              (want["anchor"], "unresolved", "symbol", row["commit"] if want["has_head"] else None))
    return pins


def walk(binary, path, correct):
    """Move the code through every revision; Theo's correction, if any, follows `doubled`."""
    root = Root(binary, path)
    ines, correction = Engineer(root), None
    for row in EXPECTED["revisions"]:
        root.move_to(row)
        got = ines.trace()
        check_trace(row, got, correction)
        if row["name"] == "pinned" and correct:
            decision = got["decision"]
            print(f"{decision['at']} by {decision['author']}\n  {decision['text'].strip()}")
            print("  pinned    " + decision["pinned_text"].rstrip().replace("\n", "\n            "))
            print(f"  evidence  {decision['evidence'][0]}")
            print(f"  instead of {place(got['alternative']['loc'])}")
        if correct:
            tell(row, got)
        if correct and row["name"] == "doubled":
            correction, = root.call("theo", "note_append", **CORRECTION)["written"]
            root.index(row)
            got = ines.trace()
            check_trace(row, got, correction)
            print(f"\n{row['name']}  after Theo's correction")
            print(f"  replaced  {got['replacements'][0]['text'].strip()}")
        pins = check_unresolved(root, row)
    return pins


def main(binary, work):
    pins = walk(binary, work / "corrected", correct=True)
    print("\nunresolved at every revision")
    for pin in pins:
        why = "the mirror lacks the pinned commit" if "head" in pin else "no such repository here"
        print(f"  {pin['anchor']}\n            {why}: no comparison, no verdict")
    walk(binary, work / "uncorrected", correct=False)
    print("\nPASS  The code alone never replaced the decision: without Theo's correction it "
          "stands at all seven revisions.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=HERE.parents[1] / "rattle/rust/target/release/exograph")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        # The reader's own git settings must not reach the mirror.
        for name in [n for n in os.environ if n.startswith("GIT_")]:
            del os.environ[name]
        os.environ.update(HOME=tmp, XDG_CONFIG_HOME=tmp, GIT_CONFIG_NOSYSTEM="1")
        main(args.binary.resolve(), Path(tmp).resolve())
