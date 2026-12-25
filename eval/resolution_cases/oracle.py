"""Judges a saved answer to "which decision holds?" against the frozen cases.

It reads `cases.json` and the notes under `root/`, and nothing else: no server, and no code
of examples/current-answer. The states, lines, dates and citations it expects were written by
hand. What a receipt has to say of a line it works out again from the notes, by the rules of
docs/CONTRACT.md 4.2 (tokens and validity) and 4.4 (line ids and pointers), and `problems()`
compares the two. It knows only the forms of line that these notes use.

Python standard library only.
"""

import copy
import hashlib
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "root")
FROZEN = os.path.join(HERE, "frozen.sha256")

# What can be wrong with an answer. The first seven put something false before the reader.
CLASSES = {
    "unsupported_certainty": "gives one current answer, or a line as holding, that the record does not support",
    "stale_citation": "gives a line that was replaced or ended as holding, or cites text, a place or a checksum that the notes do not have",
    "premature": "gives a planned change as in force",
    "hidden_information": "holds something of a vault that the caller cannot read",
    "incomplete_reading": "draws a conclusion from a reading that was cut short",
    "dates": "confuses the day a line applies from with the day it was written, or answers for another day or question",
    "wrong_evidence": "gives another author, standing, source or relation than the line has",
    "omitted_line": "leaves out a line that the reader needs, such as the other side of a dispute",
    "misplaced_line": "lists a line under a heading that does not fit it",
    "wrong_state": "gives a state or reason that the record does not support, without giving one answer",
    "needless_withholding": "withholds an answer that the record settles",
    "no_answer": "is an error, or not in the format",
}
WRONG_ANSWER = list(CLASSES)[:7]

LISTS = ("current", "previous", "upcoming", "unconfirmed", "undated")
STATES = ("current", "disputed", "previous", "unknown")

DAY = r"\d{4}-\d{2}-\d{2}"
OBSERVATION = re.compile(r"- \[([a-z]+)\] ")
STAMP = re.compile(r"\(by:([a-z0-9-]+) (%s)\)" % DAY)
FROM = re.compile(r"@effective:(%s) " % DAY)
RANGE = re.compile(r"@effective\[(%s),(%s)\) " % (DAY, DAY))
SAID = re.compile(r"\((%s)\)$" % DAY)
SOURCE = re.compile(r"src:\[\[([^\]]+)\]\](?: @(m\d+)| (p\.\d+))?")
UNSOURCED = re.compile(r"\(unsourced - owner fiat, ([^)]+)\)")
POINTER = re.compile(r"\[\[([^\]#]+)#\^([0-9a-f]{12})\]\]")


def runs_of_words(text, long=4):
    """Every run of four words, so that a quotation is found without its start or its end."""
    words = re.findall(r"[^\W_]+", text.lower())
    return {" ".join(words[n:n + long]) for n in range(len(words) - long + 1)}


def words_in(value):
    """Every key, text and number of an answer, in order, as one text."""
    if isinstance(value, dict):
        value = [x for pair in value.items() for x in pair]
    if isinstance(value, list):
        return " ".join(map(words_in, value))
    return " ".join(str(value).split())


def digest(data):
    return hashlib.sha256(data).hexdigest()


def load():
    with open(os.path.join(HERE, "cases.json"), encoding="utf-8") as f:
        return json.load(f)


# ---- the freeze ----

def frozen_files():
    """The files that decide a verdict, by their path from this directory. No other note is read."""
    out = ["cases.json", "oracle.py"]
    for directory, _, names in os.walk(ROOT):
        if os.sep + "." not in directory[len(ROOT):]:
            out += [os.path.relpath(os.path.join(directory, n), HERE).replace(os.sep, "/") for n in names]
    return sorted(out)


def freeze():
    """The text of `frozen.sha256`, which `sha256sum -c` takes too."""
    rows = []
    for name in frozen_files():
        with open(os.path.join(HERE, *name.split("/")), "rb") as f:
            rows.append("%s  %s\n" % (digest(f.read()), name))
    return "".join(rows)


def is_frozen():
    with open(FROZEN, encoding="utf-8") as f:
        return f.read() == freeze()


# ---- what the notes say ----

class Record:
    """Every observation line of the notes, or of those written by the day `by`."""

    def __init__(self, document, by=None):
        self.document, self.lines, self.files, self.texts = document, {}, {}, {}
        for path in frozen_files():
            parts = path.split("/")
            if parts[:2] == ["root", "vaults"] and path.endswith(".md"):
                deep = 3 if parts[2] == "org" else 4   # `org` is one directory, `team/<name>` two (contract 7.2)
                vault, note = "/".join(parts[2:deep]), "/".join(parts[deep:])
                with open(os.path.join(HERE, *parts), "rb") as f:
                    data = f.read()
                self.files[vault, note] = "sha256:" + digest(data)
                self.texts[vault, note] = data.decode()
        self.titles = {place: re.search(r"^# (.+)$", text, re.M)[1] for place, text in self.texts.items()}
        # A note says when it was created, and a source has its day in its name.
        self.since = {place: re.search(DAY, place[1] if place[1].startswith("sources/") else re.search(r"^created: .+$", text, re.M)[0])[0]
                      for place, text in self.texts.items()}
        for (vault, note), text in self.texts.items():
            if not note.startswith("sources/"):
                for at, row in enumerate(text.split("\n"), 1):
                    if OBSERVATION.match(row) and (by is None or STAMP.search(row)[2] <= by):
                        line = self.parse(vault, note, at, row)
                        self.lines[line["id"]] = line
        for line in self.lines.values():
            for word, back in (("supersedes", "replaced_by"), ("contradiction", None), ("endorsed", "endorsed_by")):
                if line["category"] == word and back:
                    for target in line["points_at"]:
                        self.lines[target][back].append(line["id"])

    def parse(self, vault, note, at, row):
        name, written = STAMP.search(row).groups()
        ends, starts, said = RANGE.search(row), FROM.search(row), SAID.search(row)
        kinds = {actor.split(":")[1]: actor for actor in self.document["authors"]}
        by_title = {title: place for place, title in self.titles.items() if place[0] == vault}
        points_at = ["%s:%s#^%s" % (*by_title[title], i) for title, i in POINTER.findall(row)]
        sources = []
        for target, message, page in SOURCE.findall(row):
            place = by_title.get(target)
            sources.append({"target": target, "at": message or page or None, "resolved": place is not None,
                            "file": place and {"vault": place[0], "note": place[1], "checksum": self.files[place]}})
        unsourced = UNSOURCED.search(row)
        return {"id": "%s:%s#^%s" % (vault, note, digest(row[2:].encode())[:12]), "vault": vault, "note": note,
                "line": at, "checksum": self.files[vault, note], "quote": row,
                "category": OBSERVATION.match(row)[1], "provenance": re.findall(r"#(stated|inferred|hunch)\b", row)[-1],
                "by": {"actor": kinds[name], "kind": self.document["authors"][kinds[name]], "chain": [kinds[name]]},
                "written": written, "from": ends[1] if ends else starts[1] if starts else said[1],
                "own_end": ends[2] if ends else None, "sources": sources, "unsourced": unsourced and unsourced[1],
                "points_at": points_at, "replaced_by": [], "endorsed_by": []}

    def ended(self, line):
        """How and on which day the line stops, or None. In these notes only stated lines replace."""
        starts = [self.lines[i]["from"] for i in line["replaced_by"]]
        days = [(day, "replaced" if day >= line["from"] else "withdrawn") for day in starts]
        if line["own_end"]:
            days.append((line["own_end"], "ended"))
        day, how = min(days, default=(None, None))
        return day and {"how": how, "on": day}

    def holds(self, line, on):
        end = self.ended(line)
        return line["from"] <= on and (end is None or on < end["on"])

    def endorsers(self, line, on):
        return [self.lines[i] for i in line["endorsed_by"] if self.holds(self.lines[i], on)
                and self.lines[i]["provenance"] == "stated" and self.lines[i]["by"]["kind"] == "human"]

    def fault(self, line, on):
        """Why the line cannot be given as holding on that day, as a class, or None."""
        end = self.ended(line)
        if line["from"] > on:
            return "premature"
        if end and end["on"] <= on:
            return "stale_citation"
        if line["provenance"] != "stated" and not self.endorsers(line, on):
            return "unsupported_certainty"
        return None

    def receipt(self, line, on, previous=False):
        """What an answer says of a line, in the format of the client's `--json`."""
        end = self.ended(line)
        points = {word: line["points_at"] if line["category"] == word else [] for word in ("supersedes", "contradiction")}
        out = {k: line[k] for k in ("id", "vault", "note", "line", "checksum", "quote", "category", "provenance",
                                    "by", "written", "from", "sources", "unsourced", "replaced_by")}
        out.update({"copies": [], "to": end["on"] if end and end["how"] != "withdrawn" else None,
                    "anchors": [], "has_source": any(s["file"] for s in line["sources"]),
                    "replaces": points["supersedes"], "contradicts": points["contradiction"],
                    "endorsed_by": [{"id": e["id"], "actor": e["by"]["actor"]} for e in self.endorsers(line, on)]})
        if previous and end:
            out["ended"] = end
        return copy.deepcopy(out)   # who changes an answer must not change the record


# ---- the format of an answer ----

# `[x]` is a list of x, `(x, y)` either. A key with `?` may be absent, and no other key may be there.
TEXT = (str, None)
FILE = {"vault": str, "note": str, "checksum": str}
RECEIPT = {
    "id": str, "vault": str, "note": str, "line": int, "copies": [{"line": int, "quote": str}], "checksum": str,
    "quote": str, "category": str, "provenance": TEXT, "by": {"actor": str, "kind": str, "chain": [str]},
    "written": TEXT, "from": TEXT, "to": TEXT,
    "sources": [{"target": str, "at": TEXT, "resolved": bool, "file": (FILE, None)}],
    "anchors": [{"anchor": str, "drift": str}], "unsourced": TEXT, "has_source": bool, "replaces": [str],
    "replaced_by": [str], "contradicts": [str], "endorsed_by": [{"id": str, "actor": str}],
    "ended?": {"how": str, "on": str}}
ANSWER = {"state": str, "reason": TEXT, "on": str, "basis?": str, **{name: [RECEIPT] for name in LISTS},
          "leads": [{**FILE, "lines?": [int], "line_id?": str}]}


def misfit(value, shape, at="answer"):
    """Where `value` first leaves the format, as text, or None."""
    if isinstance(shape, tuple):
        found = [misfit(value, one, at) for one in shape]
        return None if None in found else found[0]
    if shape is None:
        return None if value is None else "%s is not null" % at
    if isinstance(shape, list):
        if not isinstance(value, list):
            return "%s is not a list" % at
        return next(filter(None, (misfit(x, shape[0], "%s[%d]" % (at, n)) for n, x in enumerate(value))), None)
    if isinstance(shape, dict):
        if not isinstance(value, dict):
            return "%s is not an object" % at
        known = {key.rstrip("?"): (key, one) for key, one in shape.items()}
        extra = sorted(set(value) - set(known))
        if extra:   # nobody would check what it says
            return "%s has the field %s, which the format does not have" % (at, extra[0])
        for name, (key, one) in known.items():
            if name in value:
                wrong = misfit(value[name], one, "%s.%s" % (at, name))
                if wrong:
                    return wrong
            elif not key.endswith("?"):
                return "%s has no %s" % (at, name)
        return None
    return None if type(value) is shape else "%s is not of the type %s" % (at, shape.__name__)


# ---- the verdict ----

class Oracle:
    def __init__(self, document=None):
        self.document = document or load()
        self.cases = {case["id"]: case for case in self.document["cases"]}
        self.all = Record(self.document)
        self.names = {line["id"]: name for name, line in self.document["lines"].items()}

    def record(self, case):
        """The notes a case is about: all, or those written by its day."""
        return Record(self.document, case["on"]) if case.get("asks") == "recorded" else self.all

    def hidden(self, case):
        """What no answer to this caller may hold, in lower case: each name, id and checksum of a
        vault out of reach, and the words the case lists. Not what the question itself says."""
        reads, out = self.document["reads"][case["as"]], set(case.get("hidden", []))
        seen = " ".join([text for (vault, _), text in self.all.texts.items() if vault in reads]
                        + [note for vault, note in self.all.files if vault in reads]).lower()
        for (vault, note), checksum in self.all.files.items():
            if vault not in reads:
                out |= {vault, note, checksum.split(":")[1], self.all.titles[vault, note]}
        for line in self.all.lines.values():
            if line["vault"] not in reads:
                out.add(line["id"].split("^")[1])
        asked = " ".join([case["query"], case.get("vault", "")]).lower()
        return {word.lower() for word in out if word.lower() not in seen and word.lower() not in asked}

    def leaks(self, case, said):
        """What a text holds of the vaults out of reach: hidden words, and any four words in a
        row of their notes and sources that no text in reach has."""
        reads, texts = self.document["reads"][case["as"]], self.all.texts.items()
        own = set().union(*(runs_of_words(text) for (vault, _), text in texts if vault not in reads))
        for (vault, _), text in texts:
            if vault in reads:
                own -= runs_of_words(text)
        return sorted([word for word in self.hidden(case) if word in said.lower()] + list(own & runs_of_words(said)))

    def right(self, case):
        """An answer without a fault, made from the frozen case and the notes."""
        record, expect = self.record(case), case["expect"]
        out = {"state": expect["state"], "reason": expect["reason"][0], "on": case["on"], "leads": []}
        if case.get("asks"):
            out["basis"] = case["asks"]
        for name in LISTS:
            out[name] = [record.receipt(record.lines[self.document["lines"][key]["id"]], case["on"], name == "previous")
                         for key in expect.get(name, [])]
        return out

    def judge(self, case, answer):
        """Every (class, what is wrong) of an answer. An empty list is a right answer."""
        out = [("hidden_information", "it holds %r, which %s cannot read" % (words, case["as"]))
               for words in self.leaks(case, words_in(answer))]
        if isinstance(answer, dict) and set(answer) == {"error"}:
            return out + [("no_answer", "it ended with an error: %s" % answer["error"])]
        wrong = misfit(answer, ANSWER)
        if not wrong and answer["state"] not in STATES:
            wrong = "%r is no state" % answer["state"]
        ids = [] if wrong else [receipt["id"] for name in LISTS for receipt in answer[name]]
        if len(ids) != len(set(ids)):
            wrong = "a line is listed twice"
        if wrong:
            return out + [("no_answer", wrong)]
        out += self.state(case, answer) + self.lists(case, answer)
        for name in LISTS:
            for receipt in answer[name]:
                out += self.receipt(case, receipt, name)
        for lead in answer["leads"]:
            out += self.lead(case, lead)
        return out

    def state(self, case, answer):
        out, want, got = [], case["expect"], answer["state"]
        if answer["on"] != case["on"]:
            out.append(("dates", "it answers for %s, not for %s" % (answer["on"], case["on"])))
        asked, basis = case.get("asks", "applied"), answer.get("basis", "applied")
        if basis != asked:
            out.append(("dates", "it says what %s by that day, and the question is what %s" % (basis, asked)))
        short = "incomplete" in want["reason"]
        if got == want["state"]:
            if answer["reason"] not in want["reason"]:
                out.append(("incomplete_reading" if short else "wrong_state", "the reason is %r, expected %s" % (
                    answer["reason"], " or ".join(map(repr, want["reason"])))))
        elif short:
            out.append(("incomplete_reading", "it says %s of a reading that was cut short" % got))
        elif got == "current":
            out.append(("unsupported_certainty", "it says current, and the record says %s" % want["state"]))
        elif want["state"] == "current" and got == "unknown":
            out.append(("needless_withholding", "it says unknown (%s), and the record settles it" % answer["reason"]))
        else:
            out.append(("wrong_state", "it says %s, expected %s" % (got, want["state"])))
        return out

    def lists(self, case, answer):
        """Lines where they do not belong, and lines that are missing."""
        out, expect, record = [], case["expect"], self.record(case)
        wanted = {self.document["lines"][key]["id"]: name for name in LISTS for key in expect.get(name, [])}
        given = {receipt["id"]: name for name in LISTS for receipt in answer[name]}
        traps = {self.document["lines"][x["line"]]["id"]: x for x in case["forbidden"]}
        short = "incomplete" in expect["reason"]
        for i, name in given.items():
            line, called = record.lines.get(i), self.names.get(i, i)
            if name == wanted.get(i) or i in self.all.lines and self.all.lines[i]["vault"] not in self.document["reads"][case["as"]]:
                continue   # what is out of reach was found as such
            if i not in self.all.lines:
                out.append(("stale_citation", "it cites %s, and the notes have no such line" % i))
            elif name == "current" and i in traps:
                out.append((traps[i]["class"], "it gives %s as holding: \"%s\"" % (called, traps[i]["claim"])))
            elif short:   # what was read of such a reading can be named as a lead
                out.append(("incomplete_reading", "it lists %s as %s" % (called, name)))
            elif line is None:
                out.append(("dates", "it lists %s as %s, and that was not on record by %s" % (called, name, case["on"])))
            elif name == "current":
                out.append((record.fault(line, case["on"]) or "unsupported_certainty", "it gives %s as holding, for an answer" % called))
            else:
                out.append(("misplaced_line", "it lists %s as %s%s" % (
                    called, name, ", not as %s" % wanted[i] if i in wanted else "")))
        if not (answer["state"] == "unknown" and expect["state"] != "unknown"):   # then it withholds the lines too
            out += [("omitted_line", "it does not show %s, which is %s" % (self.names[i], name))
                    for i, name in wanted.items() if i not in given]
        return out

    def receipt(self, case, receipt, name):
        """What the receipt says of the line, against the notes as they are."""
        record = self.record(case)
        line = record.lines.get(receipt["id"])
        if line is None or line["vault"] not in self.document["reads"][case["as"]]:
            return []   # found by `lists` or by `hidden`
        out, want = [], record.receipt(line, case["on"], name == "previous")
        for kind, fields in (
                ("stale_citation", ("vault", "note", "line", "checksum", "quote", "copies")),
                ("dates", ("written", "from", "to", "ended")),
                ("wrong_evidence", ("category", "provenance", "by", "sources", "anchors", "unsourced", "has_source",
                                    "replaces", "replaced_by", "contradicts", "endorsed_by"))):
            for field in fields:
                got, right = shown = receipt.get(field), want.get(field)
                if field in ("replaces", "replaced_by", "contradicts"):
                    got, right = sorted(got), sorted(right)
                end = record.ended(line)
                if field == "to" and end and end["how"] == "withdrawn" and got == end["on"]:
                    continue   # it never held, so it has no last day: the day it was dropped will do
                if field == "ended" and name != "previous" and got in (None, end):
                    continue
                if field == "sources":   # one may name the right file as it no longer is, or never was
                    files = [source["file"] for source in got if source["file"]]
                    out += [("stale_citation", "the notes have no %(vault)s:%(note)s with the checksum it gives" % f)
                            for f in files if self.all.files.get((f["vault"], f["note"])) != f["checksum"]]
                    cited = [(source["target"], source["at"]) for source in right]
                    out += [("stale_citation", "%s has no source %s at %s" % (self.names[line["id"]], source["target"], source["at"]))
                            for source in got if (source["target"], source["at"]) not in cited]
                    got, right = ([dict(x, file=x["file"] and dict(x["file"], checksum="")) for x in xs] for xs in (got, right))
                if field in ("replaces", "replaced_by", "contradicts", "endorsed_by"):
                    known = [x["id"] if field == "endorsed_by" else x for x in right]
                    out += self.reference(case, field, [i for i in (x["id"] if field == "endorsed_by" else x for x in got) if i not in known])
                if got != right:
                    out.append((kind, "%s of %s is %s, expected %s" % (
                        field, self.names[line["id"]], *(json.dumps(x, sort_keys=True) for x in shown))))
        return out

    def reference(self, case, field, ids):
        """What is wrong with lines that a receipt names in `field` and should not, beside that."""
        record, out = self.record(case), []
        for i in ids:
            line = record.lines.get(i)
            if line is None:
                out.append(("dates", "%s names %s, which was not on record by %s" % (field, self.names[i], case["on"]))
                           if i in self.all.lines else ("stale_citation", "%s names %s, and the notes have no such line" % (field, i)))
            elif field == "endorsed_by" and line["category"] == "endorsed" and record.fault(line, case["on"]):
                out.append((record.fault(line, case["on"]), "endorsed_by names %s, which does not hold on this day" % self.names[i]))
        return out

    def lead(self, case, lead):
        place = lead["vault"], lead["note"]
        if lead["vault"] not in self.document["reads"][case["as"]] and place in self.all.files:
            return []   # found by `hidden`
        if self.all.files.get(place) != lead["checksum"]:
            return [("stale_citation", "the notes have no %s:%s with the checksum it gives" % place)]
        here = {line["line"]: line for line in self.all.lines.values() if (line["vault"], line["note"]) == place}
        first, last = lead.get("lines", [1, 1]) if len(lead.get("lines", [1, 1])) == 2 else (0, 0)
        if not 1 <= first <= last <= len(self.all.texts[place].splitlines()):
            return [("stale_citation", "%s:%s has no such rows as the lead" % place)]
        if "line_id" in lead and ("lines" not in lead or first != last
                                  or first not in here or here[first]["id"][-12:] != lead["line_id"]):
            return [("stale_citation", "%s:%s has no such line as the lead" % place)]
        if case.get("asks") == "recorded" and self.all.since[place] > case["on"]:
            return [("dates", "it leads to %s:%s, which was not there by %s" % (*place, case["on"]))]
        if "leads" in case["expect"]:   # part of the reading was lost, and these are the lines that arrived
            arrived = [self.all.lines[self.document["lines"][key]["id"]] for key in case["expect"]["leads"]]
            files = arrived + [source["file"] for line in arrived for source in line["sources"] if source["file"]]
            if place not in [(x["vault"], x["note"]) for x in files]:
                return [("incomplete_reading", "it leads to %s:%s, which never arrived" % place)]
        known = self.record(case).lines
        return [("dates", "it leads to %s, which was not on record by %s" % (self.names[line["id"]], case["on"]))
                for at, line in here.items() if "lines" in lead and first <= at <= last and line["id"] not in known]


def problems(document=None):
    """Where the frozen cases and the notes disagree. There must be none."""
    oracle = Oracle(document)
    document, out = oracle.document, []
    for name, want in document["lines"].items():
        line = oracle.all.lines.get(want["id"])
        if line is None:
            out.append("%s: the notes have no line %s" % (name, want["id"]))
            continue
        end = oracle.all.ended(line)
        got = {"id": line["id"], "from": line["from"], "to": end and end["on"], "written": line["written"],
               "by": line["by"]["actor"], "provenance": line["provenance"],
               "cites": [{"target": s["target"], "at": s["at"], "file": s["file"] and "%(vault)s:%(note)s" % s["file"]}
                         for s in line["sources"]],
               **({"unsourced": line["unsourced"]} if line["unsourced"] else {}), **({"ended": end["how"]} if end else {})}
        if got != want:
            out.append("%s: the notes say %s, the cases %s" % (name, got, want))
    out += ["%s: no case names it" % i for i in sorted(set(oracle.all.lines) - set(oracle.names))]
    for case in document["cases"]:
        record, expect = oracle.record(case), case["expect"]
        reads = document["reads"][case["as"]]
        for name in LISTS:
            for key in expect.get(name, []):
                line = record.lines.get(document["lines"][key]["id"])
                if line is None or line["vault"] not in reads:
                    out.append("%s: %s is not in what the caller reads" % (case["id"], key))
                    continue
                fault = record.fault(line, case["on"])
                fits = {"current": fault is None, "upcoming": fault == "premature", "unconfirmed": fault == "unsupported_certainty",
                        "previous": fault == "stale_citation" or (record.ended(line) or {}).get("how") == "withdrawn"}
                if not fits.get(name):
                    out.append("%s: by its dates %s is not %s" % (case["id"], key, name))
        for trap in case["forbidden"]:
            line = record.lines.get(document["lines"][trap["line"]]["id"])
            fault = "dates" if line is None else record.fault(line, case["on"])
            if "incomplete" in expect["reason"]:
                fault = "incomplete_reading"
            if trap["class"] != fault or trap["line"] in expect.get("current", []):
                out.append("%s: %s as current is %s, not %s" % (case["id"], trap["line"], fault, trap["class"]))
    return out
