"""What the second engineer should answer, worked out without asking the server anything.

Python standard library only. `check_case` says whether the case is fit to be scored, from
its texts and the exports alone. `answers` reads the vault's files and builds, for each
question, the exact citation a right answer gives after a stage.

Nothing here uses `render.py`, `link.py`, a search result or an id that `note_append`
returned. A line's bytes are predicted from the case and the contract's canonical order
(docs/CONTRACT.md 4.2), its id is the hash 4.4 gives, and its author's id the hash 7.5
gives. The file a line cites is looked for in the vault by what the export says of the
item: the directory of its number or id, a name that starts with the time of its last
edit, and inside it the item's own words and none that only another reading had.
"""

import hashlib
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import session  # noqa: E402
from engineer import handoff  # noqa: E402

ANCHOR = re.compile(r"code://\S*@[0-9a-f]{40}")
LISTS = {"comment": "comments", "review": "reviews", "review-comment": "review_comments", "event": "events"}


def lines_of(case, upto):
    """Every planned line of the stages up to `upto`, in the order written."""
    return [l for stage in case["stages"][:upto + 1] for l in stage["lines"]]


def current(keys, case, upto):
    """`keys` with every replaced line followed to the line that holds now."""
    by = {l["replaces"]: l["key"] for l in lines_of(case, upto) if "replaces" in l}
    out = set()
    for k in keys:
        while k in by:
            k = by[k]
        out.add(k)
    return out


def verbatim(l):
    """A planned line without what the reader leaves out: links, the stamp and what follows."""
    return "[%s] %s #%s" % (l["category"], l["text"].replace("{replaces}", ""), l["provenance"])


def holding(case, upto, question):
    """The keys of the planned lines that hold every word of the question, by the reader's
    own rule."""
    return [l["key"] for l in lines_of(case, upto) if handoff.holds(verbatim(l), question)]


def item_of(export, ref):
    """What an export says of one item: when it got its wording, the words a file of it
    must hold, and the front matter lines it must have. None when the export lacks it."""
    thread, _, item = ref.partition("/")
    if thread == "commits":
        found = [c for c in export["commits"] if c["sha"] == item]
        return {"time": found[0]["committed_at"], "words": [found[0]["message"]],
                "front": ["id: " + item, "commit: " + item]} if found else None
    kind, _, number = thread.partition("-")
    threads = [t for t in export[{"issue": "issues", "pull": "pulls"}[kind]] if t["number"] == int(number)]
    if not threads:
        return None
    if item == "description":
        t = threads[0]
        return {"time": t["edited_at"] or t["created_at"], "words": ["Title: " + t["title"], t["body"]],
                "front": ["id: " + number]}
    name, _, ident = item.rpartition("-")
    found = [x for x in threads[0].get(LISTS[name], []) if x["id"] == int(ident)]
    if not found:
        return None
    x = found[0]
    if name == "event":
        commits = [x[k] for k in ("commit_id", "before", "after") if k in x]
        return {"time": x["created_at"], "words": commits,
                "front": ["id: " + ident, "event: " + x["event"]]
                + (["commit: " + x["commit_id"]] if "commit_id" in x else [])}
    commit = x.get("original_commit_id") or x.get("commit_id")
    front = ["id: " + ident] + (["commit: " + commit] if commit else [])
    if "state" in x:
        front.append("state: " + x["state"])
    if "path" in x:
        front += ["path: " + x["path"], "line: %d" % x["original_line"]]
    return {"time": x["edited_at"] or x.get("created_at") or x["submitted_at"],
            "words": [x["body"]] + ([x["diff_hunk"]] if "diff_hunk" in x else []), "front": front}


def stamp(time):
    return re.sub(r"[-:]", "", time)


def checksum_of(content):
    return "sha256:" + hashlib.sha256(content).hexdigest()


def source_file(root, case, exports, upto, ref):
    """The citation of the file in the vault that holds an item as the export of stage
    `upto` had it, with the later wordings of the item that are beside it now. Raises
    when there is not exactly one such file, or it says other than the export."""
    export = exports[case["stages"][upto]["export"]]
    want = item_of(export, ref)
    if want is None:
        raise RuntimeError("%s is not in %s" % (ref, case["stages"][upto]["export"]))
    place = "sources/%s/%s/%s/%s" % (case["collection"], export["forge"], export["repository"], ref)
    directory = os.path.join(root, "vaults", *case["vault"].split("/"), *place.split("/"))
    names = [n for n in sorted(os.listdir(directory)) if n.startswith(stamp(want["time"]) + "-")]
    if len(names) != 1:
        raise RuntimeError("%s: %d files for the wording of %s, expected one" % (place, len(names), want["time"]))
    path = "%s/%s" % (place, names[0])
    with open(os.path.join(directory, names[0]), "rb") as f:
        content = f.read()
    text = content.decode()
    front = text.split("\n---\n")[0].split("\n")
    lacking = [w for w in want["words"] if w not in text] + [f for f in want["front"] if f not in front]
    if lacking:
        raise RuntimeError("%s does not say %r" % (path, lacking))
    for name, other in exports.items():
        # Words of another reading that are not part of this one's must not be here too.
        for w in (item_of(other, ref) or {"words": []})["words"]:
            if w in text and not any(w in mine for mine in want["words"]):
                raise RuntimeError("%s holds the wording of %s as well" % (path, name))
    later = ["%s/%s" % (place, n) for n in sorted(os.listdir(directory)) if n > names[0]]
    return {"target": path, "resolved": True, "text": text, "later": later,
            "place": {"vault": case["vault"], "note": path, "checksum": checksum_of(content)}}


def author_of(who, case):
    """The whole author record of a caller (contract 7.5)."""
    chain = who["for"] + [who["as"]]
    name = who["as"].split(":", 1)[1]
    agent = who["as"].startswith("agent:")
    by = {"kind": case["agents"][name]["kind"] if agent else "human", "actor": who["as"], "chain": chain,
          "owners": {x: case["agents"][x.split(":", 1)[1]]["owner"] for x in chain if x.startswith("agent:")},
          "identity_trust": "local", "harness": "%s %s" % (who["client"]["name"], who["client"]["version"]),
          "harness_trust": "client-reported", "origin": "record"}
    return dict(by, id=session.author_id(by))


def line_id(line):
    """4.4: of a line as the file has it, without its `- ` marker."""
    return hashlib.sha256(line[2:].encode()).hexdigest()[:12]


def note_file(root, case):
    with open(os.path.join(root, "vaults", *case["vault"].split("/"), *case["note"]["path"].split("/")), "rb") as f:
        return f.read()


def planted(root, case, exports, upto, days):
    """key -> the citation of that line, from the files under `root` after stage `upto`.
    `days` are the dates a line can have been stamped on."""
    vault, note = case["vault"], case["note"]
    by = author_of(case["writer"], case)
    content = note_file(root, case)
    text, checksum = content.decode().split("\n"), checksum_of(content)
    superseded = {l["replaces"]: l for l in lines_of(case, upto) if "replaces" in l}
    out = {}
    for at, stage in enumerate(case["stages"][:upto + 1]):
        for l in stage["lines"]:
            words, replaces = l["text"], []
            cited = [source_file(root, case, exports, at, ref) for ref in l["sources"]]
            if "replaces" in l:
                old = out[l["replaces"]]
                words = words.replace("{replaces}", "[[%s#^%s]]" % (note["title"], old["line_id"]))
                replaces = [{"line_id": old["line_id"], "place": old["place"], "sources": old["sources"],
                             "valid": {"from": old["date"], "to": l["date"]}}]
            prefix = "- [%s] %s #%s (by:%s@%s " % (
                l["category"], words, l["provenance"], case["writer"]["as"].split(":", 1)[1], by["id"])
            suffix = ")%s (%s)" % ("".join(" src:[[%s]]" % c["target"] for c in cited), l["date"])
            found = [(i + 1, x) for i, x in enumerate(text) if x in [prefix + day + suffix for day in days]]
            if len(found) != 1:
                raise RuntimeError("%s: %d lines of the note are %r, a day, %r" % (l["key"], len(found), prefix, suffix))
            number, line = found[0]
            valid = {"from": l["date"]}
            if l["key"] in superseded:
                valid["to"] = superseded[l["key"]]["date"]
            out[l["key"]] = {
                "line_id": line_id(line), "category": l["category"], "provenance": l["provenance"], "by": by,
                "written": line[len(prefix):len(prefix) + 10], "date": l["date"], "valid": valid,
                "place": {"vault": vault, "note": note["path"], "lines": [number, number], "text": line,
                          "checksum": checksum},
                "replaces": replaces, "sources": cited, "anchors": l.get("anchors", [])}
    return out


def answers(root, case, exports, upto, days):
    """question id -> the citations a right answer gives after stage `upto`."""
    lines = planted(root, case, exports, upto, days)
    return {q["id"]: [lines[k] for k in q["expect"][upto]] for q in case["questions"]}


def hits(root, case, exports, upto, days):
    """question id -> the ids of the lines that hold all its words: `search` promises them."""
    lines = planted(root, case, exports, upto, days)
    return {q["id"]: sorted(lines[k]["line_id"] for k in holding(case, upto, q["text"])) for q in case["questions"]}


def kinds(root, case, exports, upto, days):
    """category -> the ids of the planned lines of that category that hold the words asked
    for, and the count of each category among them."""
    lines = planted(root, case, exports, upto, days)
    query = case["kinds"]["query"]
    held = [l for l in lines_of(case, upto) if handoff.holds(verbatim(l), query)]
    by = {}
    for l in held:
        by.setdefault(l["category"], []).append(lines[l["key"]]["line_id"])
    return {"lines": {kind: sorted(by.get(kind, [])) for kind in case["kinds"]["of"]},
            "counts": {kind: len(ids) for kind, ids in by.items()}}


def check_case(case, exports):
    """Problems that make the case unfit, from its texts and the exports alone. With none, a
    wrong answer should be the server's doing."""
    problems = []
    stages = case["stages"]
    every = lines_of(case, len(stages) - 1)
    keys = [l["key"] for l in every]
    if len(set(keys)) != len(keys):
        return ["a key is used twice"]
    if len(stages) < 2:
        return ["one reading of the forge is no refresh"]
    earlier = set()
    for at, stage in enumerate(stages):
        if stage["export"] not in exports:
            return ["no export %s" % stage["export"]]
        for l in stage["lines"]:
            if ("replaces" in l) != ("{replaces}" in l["text"]) or "replaces" in l and (
                    l["category"] != "supersedes" or l["replaces"] not in earlier):
                return ["%s: a line that replaces another must be a [supersedes] line with {replaces} "
                        "in its text and name a line of an earlier stage" % l["key"]]
            for ref in l["sources"]:
                if item_of(exports[stage["export"]], ref) is None:
                    problems.append("%s cites %s, which %s does not have" % (l["key"], ref, stage["export"]))
            if not l["sources"]:
                problems.append("%s cites nothing" % l["key"])
            if sorted(a["anchor"] for a in l.get("anchors", [])) != sorted(ANCHOR.findall(l["text"])):
                problems.append("%s: its anchors are not the ones in its text" % l["key"])
            for a in l.get("anchors", []):
                commit = a["anchor"].rsplit("@", 1)[1]
                names = [n for n, c in case["commits"].items() if c == commit]
                if not names or (a["drift"] == "unresolved") != (names[0] not in case["in_the_mirror"]):
                    problems.append("%s: %s is pinned to a commit the case does not name, or its drift "
                                    "does not fit what the mirror has" % (l["key"], a["anchor"]))
        earlier |= {l["key"] for l in stage["lines"]}
    replaced = [l["replaces"] for l in every if "replaces" in l]
    if len(set(replaced)) != len(replaced):
        problems.append("a line is replaced twice, so what holds now is not one line")
    by_key = {l["key"]: l for l in every}
    for category in ("proposal", "rejected", "decision", "supersedes"):
        if not any(l["category"] == category for l in every):
            problems.append("no line of category %r" % category)
    # The edit must be in the answers: some replaced line cites another wording of an item
    # than the line that replaces it.
    edits = []
    for at, stage in enumerate(stages):
        for l in stage["lines"]:
            if "replaces" in l:
                old_at = next(i for i, s in enumerate(stages) if by_key[l["replaces"]] in s["lines"])
                edits += [ref for ref in l["sources"] if ref in by_key[l["replaces"]]["sources"]
                          and item_of(exports[stage["export"]], ref)["words"]
                          != item_of(exports[stages[old_at]["export"]], ref)["words"]]
    if not edits:
        problems.append("no line is replaced by one that cites an edited wording of the same item")
    if len({q["id"] for q in case["questions"]}) != len(case["questions"]):
        problems.append("a question id is used twice")
    if not any(not q["expect"][-1] for q in case["questions"]):
        problems.append("no question whose answer is unknown")
    for q in case["questions"]:
        if len(q["expect"]) != len(stages):
            problems.append("%s: an expectation for each stage is needed" % q["id"])
            continue
        asked = set(handoff.words(q["text"]))
        for upto in range(len(stages)):
            got = current(holding(case, upto, q["text"]), case, upto)
            if got != set(q["expect"][upto]):
                problems.append("%s after stage %d: the texts answer %r, the case expects %r" % (
                    q["id"], upto + 1, sorted(got), sorted(q["expect"][upto])))
            shared = [len(asked & set(handoff.words(verbatim(l)))) for l in lines_of(case, upto)]
            if not q["expect"][upto] and 2 * max(shared) < len(asked):
                problems.append("%s after stage %d: no line holds half of its words, so nothing tempts "
                                "a wrong answer" % (q["id"], upto + 1))
    # A decision must not be there before the forge says so, or the control shows nothing.
    if any(l["category"] == "decision" for l in stages[0]["lines"]):
        problems.append("a decision is recorded at the first stage, before anything was accepted")
    questions = {q["id"]: q for q in case["questions"]}
    for f in case["facts"]:
        q = questions.get(f["question"])
        if q is None or not q["expect"][-1]:
            problems.append("fact %s: no answered question %r" % (f["id"], f["question"]))
        if set(f["git"]) - set(case["in_the_mirror"]):
            problems.append("fact %s: expects a commit the mirror does not have" % f["id"])
    return problems
