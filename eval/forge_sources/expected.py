"""What the second engineer should answer, worked out without asking the server anything.

Python standard library only. `check_case` says whether the case is fit to be scored, from
its texts and the exports alone. `answers` reads the vault's files and builds, for each
question, the exact citation a right answer gives after a stage.

Nothing here uses `render.py`, `link.py`, a search result or an id that `note_append`
returned. A line's bytes are predicted from the case and the contract's canonical order
(docs/CONTRACT.md 4.2), its id is the hash 4.4 gives, and its author's id the hash 7.5
gives. The file a line cites is looked for in the vault by what the export says of the
item: the directory of its number or id, a name that starts with the time of its last
edit and ends with a hash of the file, and a content that is, byte for byte, the file
this module writes out for the item from the export. Nothing of the file is taken as
found.
"""

import hashlib
import json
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


# The items a person wrote in a thread: a description, a comment, a review, a review comment.
WRITTEN = re.compile(r"/(description|comment-[0-9]+|review-[0-9]+|review-comment-[0-9]+)$")


def threads_of(export, ref):
    """(the thread a reference is in, its kind, its URL), or None when the export lacks it."""
    kind, _, number = ref.partition("/")[0].partition("-")
    found = [t for t in export[{"issue": "issues", "pull": "pulls"}[kind]] if t["number"] == int(number)]
    part = {"issue": "issues", "pull": "pull"}[kind]
    url = "https://%s/%s/%s/%s" % (export["forge"], export["repository"], part, number)
    return (found[0], kind, url) if found else None


def plain_or_quoted(value):
    """A front matter value: as it is when it is letters, digits and `_ . / -` and starts
    with a letter or digit, else as one JSON string."""
    return value if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./-]*", value) else json.dumps(value, ensure_ascii=False)


def when(who, did, written, last):
    return "%s %s on %s%s." % (who, did, written, " and last edited it on %s" % last if last else "")


def item_of(export, ref):
    """What an export says of one item, or None when it lacks the item:

    - `time`: when the item got its wording, its last edit or else its writing;
    - `texts`: the forge's own words in it, where a phrase is looked for;
    - `file`: a function from a revision to the whole text of the item's file.

    The file is restated here from the form README.md describes. It shares no code with
    `render.py`, so the two have to agree byte for byte for a citation to be right."""
    forge, repository = export["forge"], export["repository"]
    thread, _, item = ref.partition("/")
    if thread == "commits":
        found = [c for c in export["commits"] if c["sha"] == item]
        if not found:
            return None
        c = found[0]
        front = [("id", item), ("url", "https://%s/%s/commit/%s" % (forge, repository, item)), ("by", c["author"]),
                 ("written", c["committed_at"]), ("commit", item)]
        head = "Commit %s of %s" % (item, repository)
        lead = "Author: %s, %s\nCommitter: %s, %s\nParents: %s\nFiles: %s" % (
            c["author"], c["authored_at"], c["committer"], c["committed_at"], ", ".join(c["parents"]) or "none",
            ", ".join(json.dumps(f, ensure_ascii=False) for f in c["files"]) or "none")
        kind, time, body, texts = "commit", c["committed_at"], c["message"], [c["message"]]
    else:
        there = threads_of(export, ref)
        if there is None:
            return None
        t, of, url = there
        label = "%s %d of %s" % (of, t["number"], repository)
        if item == "description":
            kind, x, body, texts = "description", t, t["body"], [t["title"], t["body"] or ""]
            front = [("id", str(t["number"])), ("url", url), ("by", t["user"]), ("written", t["created_at"]),
                     ("edited", t["edited_at"])]
            head = "Description of " + label
            lead = when(t["user"], "opened this", t["created_at"], t["edited_at"]) + "\n\nTitle: " + t["title"]
            time = t["edited_at"] or t["created_at"]
        else:
            name, _, ident = item.rpartition("-")
            found = [x for x in t.get(LISTS[name], []) if x["id"] == int(ident)]
            if not found:
                return None
            x, kind = found[0], name.replace("-", "_")
            if name == "event":
                commits = [(k, x[k]) for k in ("commit_id", "before", "after") if k in x]
                front = [("id", ident), ("url", "%s#event-%s" % (url, ident)), ("by", x["actor"]),
                         ("written", x["created_at"]), ("event", x["event"])] + [
                             ("commit" if k == "commit_id" else k, v) for k, v in commits]
                head = "Event %s on %s: %s" % (ident, label, x["event"])
                lead = "\n".join(["%s, %s." % (x["actor"], x["created_at"])] + ["%s: %s" % kv for kv in commits])
                time, body, texts = x["created_at"], "", []
            else:
                written = x["submitted_at"] if name == "review" else x["created_at"]
                time, body, texts = x["edited_at"] or written, x["body"], [x["body"] or ""]
                front = [("id", ident), ("url", None), ("by", x["user"]), ("written", written), ("edited", x["edited_at"])]
                if name == "comment":
                    front[1] = ("url", "%s#issuecomment-%s" % (url, ident))
                    head, lead = "Comment %s on %s" % (ident, label), when(x["user"], "wrote this", written, x["edited_at"])
                elif name == "review":
                    front[1] = ("url", "%s#pullrequestreview-%s" % (url, ident))
                    front += [("state", x["state"]), ("commit", x["commit_id"])]
                    head = "Review %s of %s" % (ident, label)
                    lead = "%s\n\nState: %s, on commit %s." % (
                        when(x["user"], "submitted this", written, x["edited_at"]), x["state"], x["commit_id"])
                else:
                    front[1] = ("url", "%s#discussion_r%s" % (url, ident))
                    front += [("review", str(x["review_id"])), ("commit", x["original_commit_id"]), ("path", x["path"]),
                              ("line", str(x["original_line"]))]
                    head = "Review comment %s on %s" % (ident, label)
                    # A fence one backtick longer than the longest run in the hunk, and at least three.
                    marks = "`" * (max([len(run) for run in re.findall(r"`+", x["diff_hunk"])] + [2]) + 1)
                    lead = "%s\n\nIt is on line %d of %s at commit %s, the last line of:\n\n%sdiff\n%s\n%s" % (
                        when(x["user"], "wrote this", written, x["edited_at"]), x["original_line"],
                        json.dumps(x["path"], ensure_ascii=False), x["original_commit_id"], marks, x["diff_hunk"], marks)
                    texts.append(x["diff_hunk"])
    body = body or ""       # a forge gives null for an empty text

    def file(revision):
        title = "%s %s (%s)" % (repository, ref.replace("/", " ").replace("-", " "), revision)
        rows = [("title", title), ("type", "source"), ("forge", forge), ("repository", repository), ("kind", kind),
                ("revision", revision)] + [(k, v) for k, v in front if v is not None]
        return "---\n%s\n---\n# %s\n\n%s\n\n%s%s" % (
            "\n".join("%s: %s" % (k, plain_or_quoted(v)) for k, v in rows), head, lead, body,
            "" if not body or body.endswith("\n") else "\n")

    return {"time": time, "texts": texts, "file": file}


def stamp(time):
    return re.sub(r"[-:]", "", time)


def checksum_of(content):
    return "sha256:" + hashlib.sha256(content).hexdigest()


def first_difference(got, want):
    """Where two texts part, for a message a person can act on."""
    rows = list(zip(got.split("\n"), want.split("\n")))
    for number, (a, b) in enumerate(rows, 1):
        if a != b:
            return "line %d is %r, the export says %r" % (number, a[:80], b[:80])
    return "it has %d lines, the export says %d" % (got.count("\n"), want.count("\n"))


def revision_of(item):
    """The name of an item's file: the time of its wording, and the first 12 hex digits of
    the SHA-256 of the file as it is with no revision in it."""
    return "%s-%s" % (stamp(item["time"]), hashlib.sha256(item["file"]("").encode()).hexdigest()[:12])


def source_file(root, case, exports, upto, ref):
    """The citation of the file in the vault that holds an item as the export of stage
    `upto` had it, with the other wordings of the item that are beside it now. Raises
    unless the file of that name is, byte for byte, the file of the item as the export
    has it."""
    export = exports[case["stages"][upto]["export"]]
    want = item_of(export, ref)
    if want is None:
        raise RuntimeError("%s is not in %s" % (ref, case["stages"][upto]["export"]))
    place = "sources/%s/%s/%s/%s" % (case["collection"], export["forge"], export["repository"], ref)
    directory = os.path.join(root, "vaults", *case["vault"].split("/"), *place.split("/"))
    names = sorted(os.listdir(directory))
    time = lambda name: name.split("-", 1)[0]       # noqa: E731
    name = revision_of(want) + ".md"
    said = "%s: the wording of %s as %s has it is %s, " % (place, want["time"], case["stages"][upto]["export"], name)
    if name not in names:
        raise RuntimeError(said + "which is not there. There are %r." % names)
    with open(os.path.join(directory, name), "rb") as f:
        content = f.read()
    if content != want["file"](name[:-3]).encode():
        raise RuntimeError(said + "which says other than the export: %s." % first_difference(
            content.decode(), want["file"](name[:-3])))
    return {"target": "%s/%s" % (place, name), "resolved": True, "text": content.decode(),
            "later": ["%s/%s" % (place, n) for n in names if time(n) > time(name)],
            "same_time": ["%s/%s" % (place, n) for n in names if time(n) == time(name) and n != name],
            "place": {"vault": case["vault"], "note": "%s/%s" % (place, name), "checksum": checksum_of(content)}}


def items_of(export):
    """Every item of an export, by its reference."""
    refs = ["commits/" + c["sha"] for c in export["commits"]]
    for kind, threads in (("issue", export["issues"]), ("pull", export["pulls"])):
        for t in threads:
            name = "%s-%d" % (kind, t["number"])
            refs.append(name + "/description")
            refs += ["%s/%s-%d" % (name, item, x["id"]) for item, key in LISTS.items() for x in t.get(key, [])]
    return refs


def identities(case, exports, dispatch, person):
    """An independent key for the two readers, including every visible revision."""
    visible, threads = {}, set()

    def inventory(vault, export):
        places = {}
        for ref in items_of(export):
            item = item_of(export, ref)
            revision = revision_of(item)
            note = "sources/%s/%s/%s/%s/%s.md" % (
                case["collection"], export["forge"], export["repository"], ref, revision)
            place = {"vault": vault, "note": note, "checksum": checksum_of(item["file"](revision).encode())}
            visible[vault, note] = places[ref] = place
            if ref.endswith("/description"):
                threads.add(threads_of(export, ref)[2])
        return places

    local = inventory(case["identity"]["vault"], dispatch)
    answers = {"unqualified": {"status": "ambiguous"}, "shorthand": {"status": "ambiguous"},
               "missing": {"status": "unavailable"}}
    quote = {"place": local["pull-14/review-comment-3101"], "seconds": 45}
    if person == "sam":
        first = inventory(case["vault"], exports["first.json"])
        second = inventory(case["vault"], exports["second.json"])
        # The dispatch review quoted Mara before her correction. Both issue statements
        # were made on dispatch, including the one moved to a new number on webhooks.
        for key, origin, target in (
                ("copy", first["pull-14/review-comment-3001"], "pull/14"),
                ("link", local["issue-12/comment-2101"], "issues/12"),
                ("transfer", local["issue-16/description"], "issues/18")):
            answers[key] = {"status": "attributed", "origin": origin,
                            "affects": "https://%s/%s" % (case["repository"], target)}
        original = {"place": first["pull-14/review-comment-3001"], "seconds": 45}
        correction = {"place": second["pull-14/review-comment-3001"], "seconds": 30}
        override = {"status": "adopted", "place": local["pull-14/comment-2103"], "seconds": 60}
        history = {"status": "traced", "quote": quote, "original": original, "local": {"status": "unrecorded"}}
        answers["quoted"] = dict(history, upstream=original)
        answers["corrected"] = dict(history, upstream=correction)
        answers["overridden"] = dict(history, upstream=correction, local=override)
    else:
        answers.update({key: {"status": "unavailable"} for key in ("copy", "link", "transfer")})
        for key in ("quoted", "corrected", "overridden"):
            answers[key] = {"status": "unavailable", "quote": quote}
    return {"visible": [visible[k] for k in sorted(visible)], "threads": sorted(threads), "answers": answers}


def wordings(case, exports, upto):
    """Every file the readings up to `upto` make: (item, the first reading that had it so,
    its texts, the whole file but for its revision). Two readings give one file when the
    forge says the same of the item in both, and two when anything in the file differs:
    its text, or who wrote it, or a review's state."""
    out = []
    for at, stage in enumerate(case["stages"][:upto + 1]):
        export = exports[stage["export"]]
        for ref in items_of(export):
            item = item_of(export, ref)
            whole = item["file"]("")
            if not any(r == ref and w == whole for r, _, _, w in out):
                out.append((ref, at, item["texts"], whole))
    return out


def probed(case):
    """Every phrase the engineer is asked to look for: those of the facts, and those the
    stages list with the wordings that hold them."""
    return sorted({f["phrase"] for f in case["facts"]} | {p for s in case["stages"] for p in s["source_hits"]})


def source_hits(root, case, exports, upto):
    """phrase -> the source files that hold it after stage `upto`, for every probed phrase:
    the files of the wordings whose own words have it. `check_case` holds the lists a stage
    gives to the same."""
    made = wordings(case, exports, upto)
    return {phrase: sorted(source_file(root, case, exports, at, ref)["target"] for ref, at, texts, _ in made
                           if any(phrase.lower() in t.lower() for t in texts))
            for phrase in probed(case)}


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
                "replaces": replaces, "sources": cited, "anchors": [pin(case, a) for a in l.get("anchors", [])]}
    return out


def pin(case, a):
    """A pin as an answer cites it: with the code there, and the place it was read from, the
    case's repository and the file the pin names in it. Neither when it is unresolved."""
    start = "code://%s/" % case["repository"]
    if not a["anchor"].startswith(start):
        raise RuntimeError("%s is not in %s" % (a["anchor"], case["repository"]))
    place = None if a["lines"] is None else {
        "repo": case["repository"], "path": a["anchor"][len(start):].partition("#")[0], "lines": a["lines"]}
    return {"anchor": a["anchor"], "drift": a["drift"], "pinned": a["pinned"], "place": place}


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
            "strays": {kind: [] for kind in case["kinds"]["of"]},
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
            # A line must say what its own source says: phrases of the line that are in the
            # forge's own words of an item it cites. What somebody proposed is in what they
            # wrote in the thread, not in a commit or an event. A decision rests on an
            # approval and a merge instead, which `unsupported` checks.
            cited = [(ref, item_of(exports[stage["export"]], ref)) for ref in l["sources"]]
            said = [t for ref, item in cited if item is not None for t in item["texts"]
                    if l["category"] != "proposal" or WRITTEN.search(ref)]
            if not isinstance(l.get("rests_on", []), list):
                return ["%s: rests_on is a list of phrases" % l["key"]]
            for phrase in l.get("rests_on", []):
                if phrase.lower() not in l["text"].lower() or not any(phrase.lower() in t.lower() for t in said):
                    problems.append("%s: %r is not both in the line and in a source it cites" % (l["key"], phrase))
            if not l.get("rests_on") and l["category"] != "decision":
                problems.append("%s: no phrase says what it rests on in its source" % l["key"])
            # Nothing is recorded on the strength of what was written later.
            late = sorted(ref for ref, item in cited if item is not None and item["time"][:10] > l["date"])
            if late:
                problems.append("%s is dated %s, before %r that it cites" % (l["key"], l["date"], late))
            if sorted(a["anchor"] for a in l.get("anchors", [])) != sorted(ANCHOR.findall(l["text"])):
                problems.append("%s: its anchors are not the ones in its text" % l["key"])
            for a in l.get("anchors", []):
                commit = a["anchor"].rsplit("@", 1)[1]
                names = [n for n, c in case["commits"].items() if c == commit]
                # A commit that is not in the mirror when the line is written never comes later here.
                if not names or (a["drift"] == "unresolved") != (names[0] not in stage["in_the_mirror"]) \
                        or (a["pinned"] is None) != (a["drift"] == "unresolved") \
                        or (a["lines"] is None) != (a["drift"] == "unresolved"):
                    problems.append("%s: %s is pinned to a commit the case does not name, or its drift "
                                    "or code does not fit what the mirror has" % (l["key"], a["anchor"]))
            problems += ["%s: %s" % (l["key"], p) for p in unsupported(case, exports[stage["export"]], l, every)]
        if not set(stage["in_the_mirror"]) <= set(stages[-1]["in_the_mirror"]) <= set(case["commits"]):
            problems.append("stage %d: the mirror has commits that the case does not name, or loses one later" % (at + 1))
        for phrase, listed in stage["source_hits"].items():
            want = sorted([ref, first] for ref, first, texts, _ in wordings(case, exports, at)
                          if any(phrase.lower() in t.lower() for t in texts))
            if sorted(listed) != want:
                problems.append("stage %d: %r is in the wordings %r, the case lists %r" % (at + 1, phrase, want, listed))
        earlier |= {l["key"] for l in stage["lines"]}
    # Every file the vault keeps after the forge dropped it must be looked for by a phrase.
    final = exports[stages[-1]["export"]]
    dropped = sorted([ref, first] for ref, first, _, whole in wordings(case, exports, len(stages) - 1)
                     if ref not in items_of(final) or item_of(final, ref)["file"]("") != whole)
    if sorted(ref for ref, _ in dropped) != sorted(case["kept_after_the_forge_dropped_it"]):
        problems.append("the forge dropped %r, the case lists %r" % (
            [ref for ref, _ in dropped], case["kept_after_the_forge_dropped_it"]))
    sought = [x for listed in stages[-1]["source_hits"].values() for x in listed]
    problems += ["no phrase looks for %s as reading %d had it, which only the vault still has" % (ref, first + 1)
                 for ref, first in dropped if [ref, first] not in sought]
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
                          and item_of(exports[stage["export"]], ref)["texts"]
                          != item_of(exports[stages[old_at]["export"]], ref)["texts"]]
    if not edits:
        problems.append("no line is replaced by one that cites an edited wording of the same item")
    # A correction must say the corrected thing: something the line that holds now and its
    # source say that what it replaced did not, and something only what it replaced says.
    for kind, fits in (("in the line that holds now and its source, and not in what it replaced",
                        lambda f: {"line", "source"} <= set(f["in"]) and not {"replaced", "replaced_source"} & set(f["in"])),
                       ("only in what was replaced", lambda f: set(f["in"]) == {"replaced", "replaced_source"})):
        if not any(fits(f) for f in case["facts"]):
            problems.append("no fact is %s, so a correction that repeats the old wording would pass" % kind)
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
            continue
        # Where the answer has the phrase is worked out from the lines and the exports.
        there = sorted(where for where, texts in said_where(case, exports, q["expect"][-1]).items()
                       if any(f["phrase"].lower() in t.lower() for t in texts))
        if there != sorted(f["in"]):
            problems.append("fact %s: %r is in %r of the answer, the case says %r" % (f["id"], f["phrase"], there, f["in"]))
        if (set(f["git"]["messages"]) | set(f["git"]["diffs"])) - set(stages[-1]["in_the_mirror"]):
            problems.append("fact %s: expects a commit the mirror does not have" % f["id"])
    # The comparison must be able to fail both ways and in both places Git keeps words.
    for where in ("messages", "diffs"):
        if not any(f["git"][where] for f in case["facts"]):
            problems.append("no fact is expected in the %s of a commit, so that search is not put to the test" % where)
    if all(f["git"]["messages"] or f["git"]["diffs"] for f in case["facts"]):
        problems.append("every fact is expected in Git, so the comparison shows nothing")
    return problems


def said_where(case, exports, keys):
    """The texts of an answer made of the lines `keys`, by where they are in it: the `line`
    as recorded, the `source` files it cites, the `code` at its pins, the line it
    `replaced`, and that line's sources, `replaced_source`."""
    stages = case["stages"]
    at = {l["key"]: (i, l) for i, stage in enumerate(stages) for l in stage["lines"]}

    def files(key):
        i, l = at[key]
        items = [item_of(exports[stages[i]["export"]], ref) for ref in l["sources"]]
        return [item["file"]("") for item in items if item is not None]

    out = {"line": [], "source": [], "code": [], "replaced": [], "replaced_source": []}
    for key in keys:
        l = at[key][1]
        out["line"].append(l["text"])
        out["source"] += files(key)
        out["code"] += [a["pinned"] or "" for a in l.get("anchors", [])]
        if "replaces" in l:
            out["replaced"].append(at[l["replaces"]][1]["text"])
            out["replaced_source"] += files(l["replaces"])
    return out


def unsupported(case, export, l, every):
    """Why the forge, as this export has it, does not bear out a line's category. A
    decision needs an approving review of the pull request's head, its merge, and a pin to
    the merged commit. A rejection, or the correction of one, needs a review comment of a
    review that requested changes."""
    by_key = {x["key"]: x for x in every}
    root = l
    while "replaces" in root:
        root = by_key[root["replaces"]]
    cited = {}
    for ref in l["sources"]:
        there = threads_of(export, ref) if not ref.startswith("commits/") else None
        name, _, ident = ref.partition("/")[2].rpartition("-")
        found = [x for x in (there[0].get(LISTS.get(name), []) if there else []) if x["id"] == int(ident)]
        if found:
            cited.setdefault(name, []).append((there[0], found[0]))
    pins = {a["anchor"] for a in l.get("anchors", [])}
    if root["category"] == "decision":
        approved = {t["number"] for t, x in cited.get("review", [])
                    if x["state"] == "APPROVED" and x["commit_id"] == t["head"]["sha"]}
        merged = {t["number"] for t, x in cited.get("event", []) if x["event"] == "merged" and t["merged"]
                  and x.get("commit_id") == t["merge_commit_sha"]
                  and any(p.endswith("@" + x["commit_id"]) for p in pins)}
        if approved & merged:
            return []
        return ([] if approved else ["a decision that cites no approving review of the pull request's head"]) + (
            [] if merged else ["a decision that cites no merge, or is not pinned to the merged commit"]) + (
            ["a decision whose approval and merge are of different pull requests"] if approved and merged else [])
    if root["category"] == "rejected":
        refused = [x for t, x in cited.get("review-comment", [])
                   if any(r["id"] == x["review_id"] and r["state"] == "CHANGES_REQUESTED" for r in t["reviews"])]
        if not refused:
            return ["a rejection that cites no comment of a review that requested changes"]
        # The pin must be the place the comment is on: its commit, file and line.
        places = {"code://%s/%s/%s#L%d@%s" % (export["forge"], export["repository"], x["path"], x["original_line"],
                                              x["original_commit_id"]) for x in refused}
        return [] if pins & places else ["a rejection that is not pinned to the line its review comment is on"]
    return []
