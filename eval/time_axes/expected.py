"""The answers of `case.json`, worked out again from the dates on the lines alone.

Python standard library only, and no server: `time_axes_test.py` compares the two. The
rules are those of docs/CONTRACT.md 3 (the filter table), 4.2 (validity) and 4.4 (line ids
and pointers), for whole days and lines with no `@effective` end. The contract does not say
that a stamp stands in for a missing date, in `since` and `until` or as the start of a
superseding line: those two rules are the server's, and contract-wording.md proposes them.
"""

import hashlib
import re

DAY = r"\d{4}-\d{2}-\d{2}"
STAMP = re.compile(r"\(by:[a-z0-9-]+(?:@[0-9a-f]{8})? (%s)\)" % DAY)
EFFECTIVE = re.compile(r"@effective:(%s)" % DAY)
SAID = re.compile(r"\((%s)\)$" % DAY)
REPLACES = re.compile(r"\[\[[^\]]*#\^([0-9a-f]{12})\]\]")


def line_id(line):
    """4.4: of a line as the file has it, without its `- ` marker."""
    return hashlib.sha256(line[2:].encode()).hexdigest()[:12]


def observations(text):
    return [l for l in text.split("\n") if l.startswith("- [")]


def first(regex, line):
    found = regex.search(line)
    return found.group(1) if found else None


def roles(lines):
    """line id -> its text and dates, given that these are all the lines there are."""
    out = {}
    for l in lines:
        said = first(SAID, l)
        out[line_id(l)] = {"text": l, "date": said, "written": first(STAMP, l),
                           "from": first(EFFECTIVE, l) or said, "to": None, "superseded_by": []}
    for by, l in ((line_id(l), l) for l in lines if l.startswith("- [supersedes]")):
        old = out[first(REPLACES, l)]
        old["superseded_by"].append(by)
        starts = out[by]["from"] or out[by]["written"]
        if starts:
            old["to"] = min(old["to"] or starts, starts)
    return out


def valid_on(lines, day):
    return [i for i, r in roles(lines).items() if r["from"] and r["from"] <= day and (not r["to"] or day < r["to"])]


def search(lines, call):
    """The line ids that `search` with these arguments should give."""
    known = roles(lines)
    out = valid_on(lines, call["as_of"]) if "as_of" in call else list(known)
    own = {i: known[i]["date"] or known[i]["written"] for i in out}
    if "since" in call:
        out = [i for i in out if own[i] and call["since"] <= own[i]]
    if "until" in call:
        out = [i for i in out if own[i] and own[i] <= call["until"]]
    return [i for i in out if call["query"] in known[i]["text"]]


def written(lines, question):
    """The answer to a question about write time, which no tool takes. A line without a
    stamp has no known write time, so a question that meets one has no answer here."""
    about = [l for l in lines if question["query"] in l]
    if not all(first(STAMP, l) for l in about):
        raise ValueError("%s: a line has no known write time" % question["id"])
    if "since" in question:
        return [line_id(l) for l in about if first(STAMP, l) >= question["since"]]
    return valid_on([l for l in about if first(STAMP, l) <= question["on"]], question["on"])
