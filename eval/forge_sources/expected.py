"""What the second engineer should answer, worked out without asking the server anything.

Python standard library only. `check_case` says whether the case is fit to be scored, from
its texts and the exports alone. `answers` reads the vault's files and builds, for each
question, the exact citation a right answer gives after a stage.

Nothing here uses `render.py`, `link.py`, a search result or an id that `note_append`
returned. A line's bytes are predicted from the case and the contract's canonical order
(docs/CONTRACT.md 4.2), its id is the hash 4.4 gives, and its author's id the hash 7.5
gives. The file a line cites is looked for in the vault by what the export says of the
item: the directory of its number or id, a name that starts with the time of its last
edit, front matter that says who wrote it, when, where and on which commit, and a text
that ends with the item's own words and holds none that only another reading had.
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


def threads_of(export, ref):
    """(the thread a reference is in, its kind, its URL), or None when the export lacks it."""
    kind, _, number = ref.partition("/")[0].partition("-")
    found = [t for t in export[{"issue": "issues", "pull": "pulls"}[kind]] if t["number"] == int(number)]
    part = {"issue": "issues", "pull": "pull"}[kind]
    url = "https://%s/%s/%s/%s" % (export["forge"], export["repository"], part, number)
    return (found[0], kind, url) if found else None


def item_of(export, ref):
    """What an export says of one item, restated here and not taken from the renderer:
    `time`, when it got its wording; `front`, every front matter value its file must have
    apart from title, type and revision; `end`, the text its file must end with; `texts`,
    the forge's own words in it. None when the export lacks the item."""
    thread, _, item = ref.partition("/")
    front = {"forge": export["forge"], "repository": export["repository"]}
    if thread == "commits":
        found = [c for c in export["commits"] if c["sha"] == item]
        if not found:
            return None
        c = found[0]
        front.update(kind="commit", id=item, by=c["author"], written=c["committed_at"], commit=item,
                     url="https://%s/%s/commit/%s" % (export["forge"], export["repository"], item))
        return {"time": c["committed_at"], "front": front, "end": "\n\n" + c["message"], "texts": [c["message"]]}
    there = threads_of(export, ref)
    if there is None:
        return None
    t, kind, url = there
    if item == "description":
        front.update(kind="description", id=str(t["number"]), by=t["user"], written=t["created_at"], url=url)
        x, end, texts = t, "\n\nTitle: %s\n\n%s\n" % (t["title"], t["body"]), [t["title"], t["body"]]
    else:
        name, _, ident = item.rpartition("-")
        found = [x for x in t.get(LISTS[name], []) if x["id"] == int(ident)]
        if not found:
            return None
        x = found[0]
        front.update(kind=name.replace("-", "_"), id=ident, by=x.get("user") or x["actor"],
                     written=x.get("created_at") or x["submitted_at"])
        if name == "event":
            front.update(event=x["event"], url="%s#event-%s" % (url, ident))
            front.update({("commit" if k == "commit_id" else k): x[k] for k in ("commit_id", "before", "after") if k in x})
            return {"time": x["created_at"], "front": front, "end": "\n", "texts": []}
        end, texts = "\n\n%s\n" % x["body"], [x["body"]]
        if name == "comment":
            front["url"] = "%s#issuecomment-%s" % (url, ident)
        elif name == "review":
            front.update(state=x["state"], commit=x["commit_id"], url="%s#pullrequestreview-%s" % (url, ident))
        else:
            front.update(review=str(x["review_id"]), commit=x["original_commit_id"], path=x["path"],
                         line=str(x["original_line"]), url="%s#discussion_r%s" % (url, ident))
            end, texts = "\n```diff\n%s\n```\n\n%s\n" % (x["diff_hunk"], x["body"]), [x["body"], x["diff_hunk"]]
    if x["edited_at"]:
        front["edited"] = x["edited_at"]
    return {"time": x["edited_at"] or front["written"], "front": front, "end": end, "texts": texts}


def stamp(time):
    return re.sub(r"[-:]", "", time)


def checksum_of(content):
    return "sha256:" + hashlib.sha256(content).hexdigest()


def front_matter(text):
    """The front matter of a file as key -> value. A value is plain, or one JSON string."""
    if not text.startswith("---\n") or "\n---\n" not in text:
        return {}
    out = {}
    for row in text[4:text.index("\n---\n")].split("\n"):
        key, _, value = row.partition(": ")
        out[key] = json.loads(value) if value.startswith('"') else value
    return out


def unlike(text, name, want, others):
    """Why a file is not the item as an export has it; nothing when it is. `others` are
    words that only another reading of the item had."""
    front = front_matter(text)
    said = {k: v for k, v in front.items() if k not in ("title", "type", "revision")}
    problems = ["front matter %s is %r, the export says %r" % (k, said.get(k), want["front"].get(k))
                for k in sorted(set(said) | set(want["front"])) if said.get(k) != want["front"].get(k)]
    if front.get("type") != "source" or front.get("revision") != name[:-3]:
        problems.append("it is not a source named by its revision")
    if not text.endswith(want["end"]):
        problems.append("it does not end with the item's own words")
    problems += ["it holds %r, which only another reading had" % w[:60] for w in others if w in text]
    return problems


def source_file(root, case, exports, upto, ref):
    """The citation of the file in the vault that holds an item as the export of stage
    `upto` had it, with the other wordings of the item that are beside it now. Raises
    unless exactly one file with the time of that wording says what the export says, all
    of it and nothing another reading had instead."""
    export = exports[case["stages"][upto]["export"]]
    want = item_of(export, ref)
    if want is None:
        raise RuntimeError("%s is not in %s" % (ref, case["stages"][upto]["export"]))
    others = [w for other in exports.values() for w in (item_of(other, ref) or {"texts": []})["texts"]
              if not any(w in mine for mine in want["texts"])]
    place = "sources/%s/%s/%s/%s" % (case["collection"], export["forge"], export["repository"], ref)
    directory = os.path.join(root, "vaults", *case["vault"].split("/"), *place.split("/"))
    names = sorted(os.listdir(directory))
    time = lambda name: name.split("-", 1)[0]       # noqa: E731
    found, why = [], []
    for name in names:
        if time(name) != stamp(want["time"]):
            continue
        with open(os.path.join(directory, name), "rb") as f:
            content = f.read()
        problems = unlike(content.decode(), name, want, others)
        if problems:
            why.append("%s: %s" % (name, "; ".join(problems)))
        else:
            found.append((name, content))
    if len(found) != 1:
        raise RuntimeError("%s: %d files are the wording of %s as %s has it, expected one. %s" % (
            place, len(found), want["time"], case["stages"][upto]["export"], " ".join(why)))
    name, content = found[0]
    return {"target": "%s/%s" % (place, name), "resolved": True, "text": content.decode(),
            "later": ["%s/%s" % (place, n) for n in names if time(n) > time(name)],
            "same_time": ["%s/%s" % (place, n) for n in names if time(n) == time(name) and n != name],
            "place": {"vault": case["vault"], "note": "%s/%s" % (place, name), "checksum": checksum_of(content)}}


def wordings(case, exports, upto):
    """Every wording the readings up to `upto` had: (item, the first reading that had it, its texts)."""
    out = []
    for at, stage in enumerate(case["stages"][:upto + 1]):
        export = exports[stage["export"]]
        refs = ["commits/" + c["sha"] for c in export["commits"]]
        for kind, threads in (("issue", export["issues"]), ("pull", export["pulls"])):
            for t in threads:
                name = "%s-%d" % (kind, t["number"])
                refs.append(name + "/description")
                refs += ["%s/%s-%d" % (name, item, x["id"]) for item, key in LISTS.items() for x in t.get(key, [])]
        for ref in refs:
            texts = item_of(export, ref)["texts"]
            if not any(r == ref and t == texts for r, _, t in out):
                out.append((ref, at, texts))
    return out


def source_hits(root, case, exports, upto):
    """phrase -> the source files that hold it after stage `upto`, as the case lists them."""
    return {phrase: sorted(source_file(root, case, exports, at, ref)["target"] for ref, at in listed)
            for phrase, listed in case["stages"][upto]["source_hits"].items()}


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
                "replaces": replaces, "sources": cited, "anchors": l.get("anchors", [])}       # as the case pins them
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
            if sorted(a["anchor"] for a in l.get("anchors", [])) != sorted(ANCHOR.findall(l["text"])):
                problems.append("%s: its anchors are not the ones in its text" % l["key"])
            for a in l.get("anchors", []):
                commit = a["anchor"].rsplit("@", 1)[1]
                names = [n for n, c in case["commits"].items() if c == commit]
                # A commit that is not in the mirror when the line is written never comes later here.
                if not names or (a["drift"] == "unresolved") != (names[0] not in stage["in_the_mirror"]) \
                        or (a["pinned"] is None) != (a["drift"] == "unresolved"):
                    problems.append("%s: %s is pinned to a commit the case does not name, or its drift "
                                    "or code does not fit what the mirror has" % (l["key"], a["anchor"]))
            problems += ["%s: %s" % (l["key"], p) for p in unsupported(case, exports[stage["export"]], l, every)]
        if not set(stage["in_the_mirror"]) <= set(stages[-1]["in_the_mirror"]) <= set(case["commits"]):
            problems.append("stage %d: the mirror has commits that the case does not name, or loses one later" % (at + 1))
        held = {(ref, first) for ref, first, _ in wordings(case, exports, at)}
        for phrase, listed in stage["source_hits"].items():
            want = sorted([ref, first] for ref, first, texts in wordings(case, exports, at)
                          if any(phrase.lower() in t.lower() for t in texts))
            if sorted(listed) != want or not {tuple(x) for x in listed} <= held:
                problems.append("stage %d: %r is in the wordings %r, the case lists %r" % (at + 1, phrase, want, listed))
        earlier |= {l["key"] for l in stage["lines"]}
    # Every file the vault keeps after the forge dropped it must be looked for by a phrase.
    final = exports[stages[-1]["export"]]
    dropped = sorted([ref, first] for ref, first, texts in wordings(case, exports, len(stages) - 1)
                     if (item_of(final, ref) or {"texts": None})["texts"] != texts)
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
        if (set(f["git"]["messages"]) | set(f["git"]["diffs"])) - set(stages[-1]["in_the_mirror"]):
            problems.append("fact %s: expects a commit the mirror does not have" % f["id"])
    # The comparison must be able to fail both ways and in both places Git keeps words.
    for where in ("messages", "diffs"):
        if not any(f["git"][where] for f in case["facts"]):
            problems.append("no fact is expected in the %s of a commit, so that search is not put to the test" % where)
    if all(f["git"]["messages"] or f["git"]["diffs"] for f in case["facts"]):
        problems.append("every fact is expected in Git, so the comparison shows nothing")
    return problems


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
    if root["category"] == "decision":
        pins = {a["anchor"].rsplit("@", 1)[1] for a in l.get("anchors", [])}
        approved = [t for t, x in cited.get("review", []) if x["state"] == "APPROVED" and x["commit_id"] == t["head"]["sha"]]
        merged = [t for t, x in cited.get("event", []) if x["event"] == "merged" and t["merged"]
                  and x.get("commit_id") == t["merge_commit_sha"] and x["commit_id"] in pins]
        return ([] if approved else ["a decision that cites no approving review of the pull request's head"]) + (
            [] if merged else ["a decision that cites no merge, or is not pinned to the merged commit"])
    if root["category"] == "rejected":
        refused = [x for t, x in cited.get("review-comment", [])
                   if any(r["id"] == x["review_id"] and r["state"] == "CHANGES_REQUESTED" for r in t["reviews"])]
        return [] if refused else ["a rejection that cites no comment of a review that requested changes"]
    return []
