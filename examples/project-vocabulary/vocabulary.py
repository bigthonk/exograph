"""Find decision candidates with the words a project recorded for them. Opt-in, read-only.

One scan by examples/decision-recall serves the question as asked and every rewrite of it.
"""

import argparse
from datetime import date
from itertools import combinations, zip_longest
import json
from pathlib import Path, PurePosixPath
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "decision-recall"))
from recall import Incomplete, Search, claim, find as recall_find, session  # noqa: E402

MAX_REWRITES = 8
MAX_SWAPS = 3  # terms replaced in one rewrite
MAX_ASSISTED = 5
MAX_TERMS = 12  # listed in an answer
MAX_BYTES = 32 * 1024
FOUND = 5  # find() gives no more, and does not say when there were
TERM = re.compile(r'Term: "([^"]{1,80})" (?:can mean "([^"]{1,80})"|is retired)')


def find(search, question):
    """Use the same matches for the baseline, the original question and each rewrite."""
    # A line from the same note may share only the qualifier and lack the term itself.
    return recall_find(search, question, include_context=False)


def spans(text):
    return [(m[0].casefold(), m.start(), m.end()) for m in re.finditer(r"\w+", text)]


def words(text):
    return tuple(word for word, _, _ in spans(text))


def meaning(text):
    """Two texts that decision-recall cannot tell apart. It reads BTA as initials, bta not."""
    return tuple(w if re.fullmatch("[A-Z]{2,6}", w) else w.casefold()
                 for w in re.findall(r"\w+", text))


def place(loc):
    return loc["vault"], loc["note"], tuple(loc["lines"])


def project(loc):
    """A term holds in one vault and one exact directory, as an alias of decision-recall."""
    return loc["vault"], str(PurePosixPath(loc["note"]).parent)


class View:
    """The lines of one finished scan that a search may see."""

    def __init__(self, search, answers=None, seen=None):
        self.search = search
        self.answers = {} if answers is None else answers
        self.seen = seen

    def hits(self, query, mode):
        if (query, mode) not in self.answers:
            self.answers[query, mode] = self.search.hits(query, mode)
        return [hit for hit in self.answers[query, mode] if self.seen is None
                or "lines" in hit["loc"] and place(hit["loc"]) in self.seen]

    def only(self, seen):
        return View(self.search, self.answers, seen)


def reach(lines, start):
    """Lines and all that replaced them, so that no replacement chain breaks."""
    seen, todo = set(), list(start)
    while todo:
        key = todo.pop()
        if key in lines and key not in seen:
            seen.add(key)
            todo += [place(loc) for loc in lines[key].get("superseded_by", ())]
    return seen


def ended(line, today):
    """Why a line does not hold today, or None. ISO dates of any length compare as text."""
    valid = line.get("valid") or {}
    if "to" in valid and today >= valid["to"] or line.get("superseded_by") and "to" not in valid:
        return "ended"
    return "not yet in force" if valid.get("from", "") > today else None


def read_terms(lines, today):
    """Every recorded term with its status, and the places of all vocabulary lines."""
    terms, places, retired = [], set(), {}
    for key, hit in lines.items():
        line = hit.get("line")
        if not line:  # Plain text and sources declare nothing.
            continue
        match = TERM.fullmatch(claim(hit))
        if not match:
            continue
        places.add(key)
        said, means = match.groups()
        if means is None:
            # A retirement that names no line would otherwise retire nothing unseen.
            if not ended(line, today) and not any(
                    p["type"] == "supersedes" and p["resolved"] for p in line["pointers"]):
                retired.setdefault((project(hit["loc"]), words(said)), hit["loc"])
            continue
        terms.append({
            "said": said, "means": means, "status": ended(line, today), "loc": hit["loc"],
            "origin": {"sources": line["sources"], "by": line["author"]["chain"],
                       "date": line.get("date")},
            "provenance": line["provenance"], "replaced_by": line.get("superseded_by", [])})
    for term in terms:
        loc = term["loc"]
        if term["status"]:
            continue
        against = retired.get((project(loc), words(term["said"])))
        if against:
            term.update(status="disputed", disputed_by=against)
        elif term["provenance"] != "stated":
            term["status"] = "not stated"
        elif not any(source["resolved"] for source in term["origin"]["sources"]):
            term["status"] = "no cited origin"
        else:
            term["status"] = "usable"
    return terms, places


def dispute(search, terms, today):
    """Mark the terms that a line contradicts, wherever in the vault that line is.

    `links` says which line a pointer means, and leaves out what this reader may not see.
    """
    against = {}
    for term in terms:
        loc = term["loc"]
        args = {"vault": loc["vault"], "note": loc["note"], "line_id": loc["line_id"],
                "direction": "in", "kind": ["relation"], "limit": 100}
        result = search.server.request("tools/call", {"name": "links", "arguments": args})["result"]
        search.calls += 1
        search.size += len(result["content"][0]["text"].encode())
        body = result["structuredContent"]
        if result.get("isError") or body["more"] or body.get("cut"):
            raise Incomplete  # The note changed since the scan, or too many lines point here.
        against[place(loc)] = [edge["from"] for edge in body["edges"]
                               if edge.get("name") == "contradicts"]
    ids = sorted({term["loc"]["line_id"] for term in terms if against[place(term["loc"])]})
    if not ids:
        return
    # A contradiction may itself be withdrawn, or start later.
    second = Search(search.server)
    lines = {place(hit["loc"]): hit for hit in second.hits(rf"\^({'|'.join(ids)})", "regex")
             if "line" in hit}
    search.calls += second.calls
    search.size += second.size
    for term in terms:
        for loc in against[place(term["loc"])]:
            if place(loc) not in lines:
                raise Incomplete
            if not ended(lines[place(loc)]["line"], today):
                term.update(status="disputed", disputed_by=loc)
                break


def rewrites(question, terms):
    """Rewritten questions, most terms replaced first, or None if there are too many terms."""
    asked = spans(question)
    uses = {}
    for term in terms:
        said, means = words(term["said"]), meaning(term["means"])
        for i in range(len(asked) - len(said) + 1):
            here = asked[i:i+len(said)]
            # Putting in what already stands there helps nothing and must take no credit.
            if (said and means and tuple(word for word, _, _ in here) == said
                    and meaning(question[here[0][1]:here[-1][2]]) != means):
                uses.setdefault((i, i + len(said), means), term)
    if len(uses) > MAX_REWRITES:
        return None
    found = {}
    for size in range(min(MAX_SWAPS, len(uses)), 0, -1):
        for chosen in combinations(sorted(uses), size):
            if any(a[1] > b[0] for a, b in zip(chosen, chosen[1:])):
                continue
            text = question
            for use in reversed(chosen):
                text = (text[:asked[use[0]][1]] + uses[use]["means"]
                        + text[asked[use[1] - 1][2]:])
            found.setdefault(meaning(text), (text, [uses[use] for use in chosen]))
    return list(found.values())


def assist(view, lines, visible, question, usable):
    """Candidates for each rewrite, taken in turn. Why there are none. Whether more may exist."""
    plans = []
    for name in sorted({project(term["loc"]) for term in usable}):
        found = rewrites(question, [t for t in usable if project(t["loc"]) == name])
        if found is None or len(plans) + len(found) > MAX_REWRITES:
            return [], f"more than {MAX_REWRITES} rewrites, narrow the project or question", False
        plans += [(name, text, terms) for text, terms in found]
    answers, more = [], False
    for name, text, terms in plans:
        seen = reach(lines, [key for key in visible if project(lines[key]["loc"]) == name])
        try:
            found = find(view.only(seen), text)["candidates"]
        except Incomplete:
            return [], "a rewrite met an incomplete replacement chain", more
        except ValueError:
            return [], "a rewrite is too long to search for", more
        more = more or len(found) >= FOUND
        cited = [{key: term[key] for key in ("said", "means", "loc")} for term in terms]
        answers.append([dict(c, searched=text, terms=cited) for c in found])
    return [c for turn in zip_longest(*answers) for c in turn if c], None, more


def lookup(search, question, today=None):
    today = today or date.today().isoformat()
    view = View(search)
    lines = {place(hit["loc"]): hit for hit in view.hits(".", "regex") if "lines" in hit["loc"]}
    terms, places = read_terms(lines, today)
    # Vocabulary answers no question, except where such a line replaced an ordinary one.
    visible = reach(lines, lines.keys() - places)
    answer = find(view.only(visible), question)

    asked = " ".join(words(question))
    terms = [t for t in terms if words(t["said"])
             and f" {' '.join(words(t['said']))} " in f" {asked} "]
    usable, withheld = [t for t in terms if t["status"] == "usable"], None
    if len(usable) > MAX_TERMS:
        withheld = f"more than {MAX_TERMS} terms, narrow the project or question"
    else:
        try:
            dispute(search, usable, today)
        except Incomplete:
            withheld = "the terms could not be checked for contradictions"
    if withheld:
        for term in usable:
            term["status"] = "not checked"
    terms.sort(key=lambda t: (t["status"] != "usable", place(t["loc"])))
    usable = [t for t in terms if t["status"] == "usable"]
    for term in usable:
        term["ambiguous"] = len({meaning(t["means"]) for t in usable
                                 if project(t["loc"]) == project(term["loc"])
                                 and words(t["said"]) == words(term["said"])}) > 1
    found, more = [], False
    if not withheld:
        found, withheld, more = assist(view, lines, visible, question, usable)
    known = {place(c["loc"]) for c in answer["candidates"]}
    assisted = []
    for candidate in found:
        if place(candidate["loc"]) not in known:
            known.add(place(candidate["loc"]))
            assisted.append(candidate)

    answer["ambiguous"] = len(known) > 1 or any(t["ambiguous"] for t in usable)
    answer.update(assisted=assisted[:MAX_ASSISTED], terms=terms[:MAX_TERMS], withheld=withheld,
                  more_possible=more or len(answer["candidates"]) >= FOUND,
                  omitted={"assisted": len(assisted[MAX_ASSISTED:]),
                           "terms": len(terms[MAX_TERMS:]), "candidates": 0})
    # Whatever does not fit is counted. The question's own candidates go last.
    while size(answer) > MAX_BYTES:
        name = next(name for name in ("assisted", "terms", "candidates") if answer[name])
        answer[name].pop()
        answer["omitted"][name] += 1
    return answer


def printed(answer):
    return json.dumps(answer, indent=1, ensure_ascii=False)


def size(answer):
    return len(printed(answer).encode()) + 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="caller", required=True)
    parser.add_argument("--for", dest="principal", action="append", default=[])
    parser.add_argument("--project", help="narrow to this vault-relative directory")
    parser.add_argument("question")
    args = parser.parse_args()
    flags = ["--as", args.caller] + [x for who in args.principal for x in ("--for", who)]
    try:
        with session(args.binary, args.root, flags) as server:
            answer = lookup(Search(server, args.project), args.question)
    except (Incomplete, OSError, RuntimeError, KeyError, ValueError):
        parser.error("incomplete search or invalid question, narrow the project and retry")
    print(printed(answer))


if __name__ == "__main__":
    main()
