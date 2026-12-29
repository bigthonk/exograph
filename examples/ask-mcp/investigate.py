"""Work out what the record says about one question, by fixed rules and without a model.

The current-answer example finds the lines and sorts them by date. This adds what they rest
on: it follows citations from line to line, and checks whether anything on the way was
replaced, disputed or changed. README.md lists the rules.
"""

import threading
import time

import setup_path  # noqa: F401
from current_answer import (REASONS, Answer, DamagedText, Moved, Reader, ToolError, current_answer, cut, key_of, links_of,
                            locations, note_of, said, within)
from question_words import words_of
from tool_client import Session

SECONDS = 120        # for all calls to Exograph of one question
TRIES = 3            # when a note changes meanwhile
MAX_TRACED = 12      # lines whose citations are followed
MAX_RECORDS = 60     # recorded lines read on the way
MAX_STANDINGS = 12   # of these, checked for corrections
MAX_PAGES = 4        # of the links of one line
MAX_NEAREST = 5
LISTS = ("current", "unconfirmed", "undated", "previous", "upcoming")

# Words that a question adds and a recorded line need not hold.
QUESTION = frozenset("""a an the is are was were be been do does did has have had will would can could
should shall may might must what when where who whom whose which why how of for to in on at by from
with about as and or if than then our we us i me my you your it its this that these those there their
they any many much not no now still today currently please tell know say says said""".split())

STATUS = {
    "current": "One recorded line holds, and nothing it was found to rest on is in doubt.",
    "review": "One recorded line holds, but something it rests on was replaced, ended, disputed or changed, is "
              "not settled itself or could not be checked.",
    "disputed": "More than one line holds, and the record does not say which goes.",
    "ended": "The record says that what held before has ended. That is recorded, not missing.",
    "unsettled": "There are records, but they do not settle this.",
    "nothing_found": "Every note that could be searched was, and no line holds all of these words. That is missing "
                     "data. It does not mean that the answer is no.",
    "not_checked": "The question could not be checked to the end. Nothing follows, not even that a record is missing.",
}
WHY = {   # the resolver's reasons, without the names of its options
    **REASONS,
    "same_name": "several notes have this name; ask again with the vault and project of one of the choices",
    "no_vault": "this reader can read no such vault",
    "leads_only": "some lines hold some of the words, and none holds all; see nearest",
    "endorsement_only": "a line holds these words, but it is an endorsement, and no line that it endorses was found; see nearest",
}
LIMITS = (
    "The rules compare words, dates and recorded links. They do not understand the text or judge what is true.",
    "What this reader may not read is left out without a word. It can hold more, or something else.",
    "Two origins are two files. Whether they are independent is not recorded.",
)
NOT_CHECKED = {"incomplete", "damaged_text", "no_vault", "no_such_project"}


# Gaps of the reading, not of the record: what is behind them could be a correction.
TOO_LONG = "a cited note is too long to read whole"
TOO_MANY = "there are too many recorded lines to follow"
TOO_MANY_LINKS = "not all links could be read"
NO_STANDING = "its corrections could not be checked"
UNREAD = {TOO_LONG, TOO_MANY, TOO_MANY_LINKS, NO_STANDING}


class Cancelled(Exception):
    """The caller withdrew the question."""


class Reading(Session):
    """A read-only session with an end: `stop` ends it at the next call, and time at any point."""

    def __init__(self, launch, stop, seconds=SECONDS):
        self.stop, self.timer, self.seconds = stop, None, seconds
        self.calls, self.checksums, self.told, self.moved = 0, {}, {}, False
        super().__init__(*launch)

    def _send(self, message):
        if self.timer is None:
            self.timer = threading.Timer(self.seconds, self.proc.kill)
            self.timer.daemon = True
            self.timer.start()
        super()._send(message)

    def close(self):
        super().close()
        if self.timer:
            self.timer.cancel()

    def call(self, tool, args):
        if self.stop.is_set():
            raise Cancelled
        self.calls += 1
        ok, body = super().call(tool, args)
        for loc in locations(body):
            self.moved |= self.checksums.setdefault(note_of(loc), loc["checksum"]) != loc["checksum"]
        # A correction in another note changes what the server says of a line, and not the checksum of its note.
        for obs in [] if cut(body) else (body.get("lines") or []) + [hit["line"] for hit in body.get("hits") or [] if "line" in hit]:
            self.moved |= self.told.setdefault(key_of(obs["loc"]), said(obs)) != said(obs)
        return ok, body

    def coverage(self, vault):
        """Which vaults were searched, and how much of what this reader may read is not indexed."""
        body = self._request("tools/call", {"name": "status", "arguments": {}})["structuredContent"]
        skipped = body["vault"]["skipped"]
        return {"vaults": [v for v in body["server"]["vaults"] if vault in (None, v)],
                "skipped": skipped["oversize"] + skipped["unreadable"]}


def subject(question):
    """The words of a question to search for, and those that were set aside."""
    used, aside = [], []
    for word in words_of(question):
        kept = aside if word.casefold() in QUESTION else used
        if word not in kept:
            kept.append(word)
    return used, aside


# ---- what a line rests on ----

class Record:
    """One recorded line on the way to an origin, and what it cites."""

    def __init__(self, obs, quote):
        self.obs, self.quote, self.key = obs, quote, key_of(obs["loc"])
        self.rests_on = []   # keys of recorded lines
        self.origins = []    # files
        self.gaps = []
        self.cited = 0       # places it cites itself


def origin_of(loc):
    if "note" in loc:
        return "%s:%s" % (loc["vault"], loc["note"])
    return "code://%s/%s" % (loc["repo"], loc["path"]) if "path" in loc else "code://%s@%s" % (loc["repo"], loc["commit"])


class Tracer:
    """Follows citations. Each recorded line is read once, however many lead to it."""

    def __init__(self, client):
        self.client, self.records = client, {}

    def read(self, loc):
        """The line at `loc`, or the only one of a note that is cited as a whole. Else a reason."""
        args = {"vault": loc["vault"], "note": loc["note"], "verbosity": "detailed", "max_lines": 2000}
        if "line_id" in loc:
            args["lines"] = loc["lines"]
        ok, body = self.client.call("read", args)
        if not ok:
            raise ToolError("read", body)
        if cut(body) or body["truncated"]:
            return None, TOO_LONG
        found = {obs["loc"]["line_id"]: obs for obs in body["lines"]}
        if "line_id" in loc:
            found = {k: obs for k, obs in found.items() if k == loc["line_id"]}
        if len(found) != 1:   # which was meant is not recorded
            return None, "a note is cited as a whole and has %s recorded lines, %d of them with a replacement" % (
                len(found) or "no", sum(bool(obs.get("superseded_by")) for obs in found.values()))
        obs, = found.values()
        first = (body["loc"].get("lines") or [1])[0]
        return Record(obs, body["text"].split("\n")[obs["loc"]["lines"][0] - first].removesuffix("\r")), None

    def edges(self, loc):
        args = {k: loc[k] for k in ("vault", "note", "line_id")}
        args.update(direction="out", depth=1, kind=["relation", "anchor"], limit=50)
        out = []
        for _ in range(MAX_PAGES):
            ok, body = self.client.call("links", args)
            if not ok:
                raise ToolError("links", body)
            if cut(body):
                return out, False
            out += body["edges"]
            if not body["more"]:
                return out, True
            args["cursor"] = body["cursor"]
        return out, False

    def visit(self, loc):
        """The key of the record at `loc`, once it and all it rests on were read, or a reason."""
        todo, first = [(loc, None)], None
        while todo:
            at, parent = todo.pop()
            record = self.records.get(key_of(at)) if "line_id" in at else None
            if record is None:
                if len(self.records) >= MAX_RECORDS:
                    record, why = None, TOO_MANY
                else:
                    record, why = self.read(at)
                if record is None:
                    if parent is None:
                        return None, why
                    parent.gaps.append(why)
                    continue
                if record.key in self.records:
                    record = self.records[record.key]
                else:
                    self.records[record.key] = record
                    todo += [(child, record) for child in self.expand(record)]
            if parent is None:
                first = record.key
            elif record.key not in parent.rests_on:
                parent.rests_on.append(record.key)
        return first, None

    def expand(self, record):
        """Notes the origins and gaps of a record, and gives the recorded lines to go on to."""
        edges, whole = self.edges(record.obs["loc"])
        if not whole:
            record.gaps.append(TOO_MANY_LINKS)
        anchors = {a["anchor"]: a["drift"] for a in record.obs["anchors"]}
        ends = {}
        # What a line corrects or objects to is not what it rests on, even if it cites that too.
        against = {key_of(e["to"]) for e in edges if e.get("name") in ("supersedes", "contradicts") and "line_id" in e["to"]}
        for edge in edges:
            to = edge["to"]
            if "line_id" in to and key_of(to) in against:
                continue
            if edge["kind"] == "anchor":
                anchors.pop(edge["drift"]["anchor"], None)
                if "commit" in to and edge["drift"]["drift"] != "unresolved":
                    ends[origin_of(to), None] = to
                else:
                    record.gaps.append("cited code is not available")
            # A line that names another by its id says so on purpose. It is no citation, but
            # a correction of that other line bears on it. A bare [[Title]] says too little.
            elif edge["name"] in ("src", "endorses") or edge["name"] == "mentions" and "line_id" in to:
                ends[note_of(to), to.get("line_id")] = to
        if whole and anchors:
            record.gaps.append("cited code is not available")
        # The links leave out what leads nowhere, without a word. So count what the line itself writes.
        pointers = {(p["target"], p["line_id"]) for p in record.obs["pointers"]}
        written = {(src, name, at) for name, at, src, _ in links_of(record.quote) if src or at and (name, at) not in pointers}
        for kind, src, exact in (("src", True, True), ("src", True, False), ("mentions", False, True)):
            linked = {(e["to"]["note"], e["to"].get("line_id")) for e in edges if e.get("name") == kind and ("line_id" in e["to"]) == exact}
            if sum(1 for s, _, at in written if s == src and (at is not None) == exact) > len(linked):
                record.gaps.append("a citation leads nowhere this reader can see, or two lead to one place")
        if any(p["type"] == "endorses" and not p["resolved"] for p in record.obs["pointers"]):
            record.gaps.append("it endorses a line that is not there")
        go_on = []
        for to in ends.values():
            if "note" in to and not to["note"].startswith("sources/"):
                go_on.append(to)
            else:
                record.origins.append(origin_of(to))
        record.origins = sorted(set(record.origins))
        record.cited = len(ends)
        if not ends and not record.gaps:
            record.gaps.append("no origin is recorded" if record.obs.get("unsourced") is None else "its writer noted that it has no source")
        return go_on

    def reach(self, key, without=None):
        """Every record that `key` rests on, itself first, by the shortest way, and not by way of `without`."""
        ways, todo = {key: [key]}, [key]
        while todo:
            at = todo.pop(0)
            for other in self.records[at].rests_on:
                if other not in ways and other != without:
                    ways[other] = ways[at] + [other]
                    todo.append(other)
        return ways

    def circular(self, key):
        return any(key in self.reach(other) for other in self.records[key].rests_on)


class Alone(Answer):
    """What the resolver says of one line, as if a search had found that line and no other."""

    def __init__(self, client, loc, day):
        self.reader, self.on, self.known, self.leads = Reader(client), day, {}, []
        self.reader.vaults = [loc["vault"]]
        self.seeds = self.reader.read_all([loc])
        self._sort()


def standing(client, record, day):
    """How a line that others rest on stands on the day, and all lines that its links tie to it.
    The rules are those of current-answer."""
    try:
        alone, asked = Alone(client, record.obs["loc"], day), -1
        while asked != len(alone.reader.asked):   # working it out can read more, and that can change it
            asked, found = len(alone.reader.asked), alone.result()
    except DamagedText:
        return "unread", []
    lines = {r["id"]: (name, r) for name in LISTS for r in found[name]}
    receipts = sorted((r for _, r in lines.values()), key=lambda r: r["id"] != record.key)   # itself first
    if alone.seeds and alone.seeds[0].obs["category"] == "endorsed" and found["reason"] != "incomplete":   # no answer by itself
        seed = alone.seeds[0]
        # It confirms as much as it does for the line it endorses: only if a human stated it, and it holds.
        human = seed.obs["provenance"] == "stated" and seed.obs["author"]["kind"] == "human"
        return ("holds" if human else "unconfirmed") if alone.holds(seed) else "unsettled", [alone.receipt(seed)] + receipts
    if record.key not in lines:
        return "unread", []
    name, receipt = lines[record.key]
    if name == "previous":
        state = {"ended": "ended", "unconfirmed replacement": "unsettled"}.get(receipt["ended"]["how"], "replaced")
    elif name == "current":
        state = {"current": "holds", "disputed": "disputed"}.get(found["state"], "unsettled")
    else:
        state = "unconfirmed" if name == "unconfirmed" else "unsettled"
    return state, receipts


# ---- the answer ----

class Evidence:
    """The lines of one answer, each with a short id to cite it by."""

    def __init__(self):
        self.items = {}

    def add(self, receipt, role):
        if receipt["id"] not in self.items:
            self.items[receipt["id"]] = {**receipt, "key": receipt["id"], "id": "E%d" % (len(self.items) + 1), "role": role}
        elif role == "basis" and self.items[receipt["id"]]["role"] == "basis_correction":
            self.items[receipt["id"]]["role"] = role
        return self.id(receipt["id"])

    def id(self, key):
        """The short id, or the full one of a line that is not shown."""
        return self.items[key]["id"] if key in self.items else key

    def shown(self):
        out = []
        for item in self.items.values():
            item = dict(item)
            for name in ("replaces", "replaced_by", "contradicts"):
                item[name] = [self.id(key) for key in item[name]]
            out.append(item)
        return out


def names(ids):
    return ", ".join(ids) or "none"


class Matches:
    """The lines that hold every word of a question, with their note's title, as current-answer finds
    them. When it says that none of them is an answer, each is an endorsement: a review of a line."""

    def __init__(self, client, query, day, project, vault):
        self.reader, self.words = Reader(client), words_of(query)
        where, note = {"vault": [vault]} if vault else {}, None
        if project:
            loc = self.reader.call("read", {"note": project, "max_lines": 1, **({"vault": vault} if vault else {})})["loc"]
            where, note = {"vault": [loc["vault"]], "path": within(loc)}, note_of(loc)
        hits, _ = self.reader.find(query, where, day, note)
        self.whole = [h["loc"] for h in hits if self.reader.matches(h, self.words)]
        if self.reader.full:   # the answer before this read the same and found everything, so something changed
            raise Moved("the matches")

    def nearest(self, client, leads):
        """Lines that hold all or some of the words, those with all first. They answer nothing, and say
        what to ask for instead."""
        out, places, whole = [], {}, {(note_of(x), x["lines"][0]) for x in self.whole}
        for loc in self.whole + leads:
            if "lines" in loc:
                places.setdefault((note_of(loc), loc["lines"][0]), loc)
        for place, loc in list(places.items())[:MAX_NEAREST]:
            ok, body = client.call("read", {"vault": loc["vault"], "note": loc["note"], "lines": loc["lines"]})
            if not ok:
                raise ToolError("read", body)
            if not cut(body):
                text = body["text"].rstrip("\n")
                out.append({"at": "%s line %d" % (note_of(loc), loc["lines"][0]), "quote": text,
                            "without": [] if place in whole else [w for w in self.words if w.casefold() not in text.casefold()]})
        return out


def empty(question, day, status, reason):
    """An answer without evidence."""
    return {"question": question, "day": day, "status": status, "reason": reason,
            "says": STATUS[status] + (" Reason: %s." % WHY[reason] if reason in WHY else ""),
            "follows": [], "cites": [], "evidence": [], "contrary": [], "basis": [], "origins": [],
            "gaps": [], "nearest": [], "choices": [], "steps": [], "coverage": None, "limits": list(LIMITS)}


def once(client, args, day):
    question, vault = args["question"], args.get("vault")
    if "about" in args:
        words, aside = words_of(args["about"]), []
    else:
        words, aside = subject(question)
    found = current_answer(client, " ".join(words), day, args.get("project"), vault, waits=(), settle=0)
    reason, evidence, steps = found["reason"], Evidence(), []
    # Lines that hold only some of the words are missing data. A line that holds all of them and
    # answers nothing is a record that does not settle the question.
    matches = Matches(client, " ".join(words), day, args.get("project"), vault) if reason == "leads_only" else None
    if matches and matches.whole:
        reason = "endorsement_only"

    def step(rule, result, cites=()):
        steps.append({"rule": rule, "result": result, "cites": list(cites)})

    step("words", "Searched for: %s. Set aside: %s." % (names(words), names(aside)))
    for name in LISTS:
        for receipt in found[name]:
            evidence.add(receipt, name)
    lines = {name: [r["id"] for r in found[name]] for name in LISTS}
    step("dates", "On %s: %s." % (day, "; ".join("%s %s" % (name, names(map(evidence.id, lines[name]))) for name in LISTS if lines[name]) or "nothing found"),
         [evidence.id(k) for k in evidence.items])

    # What each line rests on.
    tracer, gaps, starts = Tracer(client), [], []
    receipts = [r for name in LISTS for r in found[name]]
    for receipt in receipts[:MAX_TRACED]:
        loc = {"vault": receipt["vault"], "note": receipt["note"], "lines": [receipt["line"]] * 2,
               "line_id": receipt["id"].rsplit("#^", 1)[1]}
        key, why = tracer.visit(loc)
        if key is None:
            gaps.append({"line": evidence.id(receipt["id"]), "at": evidence.id(receipt["id"]), "why": why})
        else:
            starts.append(key)
    for receipt in receipts[MAX_TRACED:]:
        gaps.append({"line": evidence.id(receipt["id"]), "at": evidence.id(receipt["id"]), "why": TOO_MANY})

    ways = {key: tracer.reach(key) for key in starts}
    states = {}
    for key in list(dict.fromkeys(k for key in starts for k in ways[key] if k != key))[:MAX_STANDINGS]:
        states[key], about = standing(client, tracer.records[key], day)
        for receipt in about:
            evidence.add(receipt, "basis" if receipt["id"] == key else "basis_correction")
    origins, basis = {}, []
    for start in starts:
        for key, way in ways[start].items():
            record, path = tracer.records[key], [evidence.id(k) for k in way]
            gaps += [{"line": path[0], "at": path[-1], "why": why} for why in sorted(set(record.gaps))]
            if tracer.circular(key):
                gaps.append({"line": path[0], "at": path[-1], "why": "its citations lead back to itself"})
            for origin in record.origins:
                origins.setdefault(origin, {}).setdefault(start, path)
            for anchor in record.obs["anchors"]:
                if anchor["drift"] in ("changed", "gone"):
                    basis.append({"line": path[0], "path": path, "standing": "code_" + anchor["drift"], "code": anchor["anchor"]})
            if key != start:
                state = states.get(key, "unread")
                if state == "unread":
                    gaps.append({"line": path[0], "at": path[-1], "why": NO_STANDING})
                basis.append({"line": path[0], "path": path, "standing": state})

    def through(key, origin):
        """How many places that a line cites itself lead to one origin, without coming back to it."""
        record = tracer.records[key]
        return (origin in record.origins) + sum(
            any(origin in tracer.records[k].origins for k in tracer.reach(child, key)) for child in record.rests_on if child != key)

    shown_origins = [{"id": "O%d" % n, "at": origin, "lines": [
        {"line": evidence.id(start), "path": path, "citations": through(start, origin)} for start, path in reached.items()],
        "cited_by": sorted({evidence.id(k) for start in reached for k in ways[start] if origin in tracer.records[k].origins}),
        "shared": len(reached) > 1 or any(through(k, origin) > 1 for start in reached for k in ways[start])}
        for n, (origin, reached) in enumerate(sorted(origins.items()), 1)]
    step("origins", "; ".join("%s: places cited %d, origins reached %d" % (
        evidence.id(key), tracer.records[key].cited, sum(key in reached for reached in origins.values())) for key in starts) or "Nothing to trace.",
        [evidence.id(k) for k in starts])

    weak = [b for b in basis if b["standing"] not in ("holds", "unread")]
    step("basis", "; ".join("%s rests on %s: %s" % (b["line"], b.get("code") or b["path"][-1], b["standing"]) for b in basis)
         or "No line rests on another recorded line or on changed code.", dict.fromkeys(i for b in basis for i in b["path"]))

    shown = evidence.shown()
    contrary = [{"line": item["id"], "against": other} for item in shown for other in item["contradicts"]]
    step("contrary", "; ".join("%(line)s contradicts %(against)s" % c for c in contrary) or "No recorded contradiction was found.",
         dict.fromkeys(i for c in contrary for i in (c["line"], c["against"])))

    # The verdict.
    state, holding = found["state"], [evidence.id(k) for k in lines["current"]]
    if reason in NOT_CHECKED:
        status = "not_checked"
    elif reason in ("no_evidence", "leads_only"):   # no line with all the words
        status = "nothing_found"
    elif state == "current":
        unread = any(g["line"] in holding and g["why"] in UNREAD for g in gaps)
        status = "review" if unread or any(b["line"] in holding for b in weak) else "current"
    else:
        status = {"disputed": "disputed", "previous": "ended"}.get(state, "unsettled")
    answer = empty(question, day, status, reason)
    follows, cites, ended = [], holding, [i for i in shown if i["role"] == "previous"]
    if status in ("current", "review"):
        follows.append("%s holds on %s." % (holding[0], day))
    elif status == "disputed":
        follows.append("%s hold on %s. The record names no winner, and neither does this answer." % (names(holding), day))
        follows += ["%s share origin %s, so they are not separate support." % (names(both), o["id"]) for o in shown_origins
                    for both in [[x["line"] for x in o["lines"] if x["line"] in holding]] if len(both) > 1]
    elif status == "ended":
        cites = [i["id"] for i in ended]
        follows.append("Nothing found holds on %s." % day)
    elif status == "unsettled":
        cites = [i["id"] for i in shown if i["role"] in LISTS]
        follows.append("Do not answer from this alone. See reason and nearest." if reason == "endorsement_only" else
                       "Do not answer from this alone. See reason, choices and the role of each line.")
    if status in ("current", "review", "disputed", "ended"):
        follows += ["%s does not hold: %s on %s." % (i["id"], i["ended"]["how"], i["ended"]["on"]) for i in ended]
    for key in starts:
        reached = sum(key in x for x in origins.values())
        if evidence.id(key) in holding and tracer.records[key].cited > reached > 0:
            follows.append("%s cites %d places, which lead to %d recorded origin%s." % (
                evidence.id(key), tracer.records[key].cited, reached, "" if reached == 1 else "s"))
    for b in basis:
        if b["line"] in holding and b in weak:
            follows.append("%s rests on %s, which is %s. That does not end %s. Check whether it still stands." % (
                b["line"], b.get("code") or b["path"][-1], b["standing"].replace("code_", ""), b["line"]))
            cites = list(dict.fromkeys(cites + b["path"]))
    if any(g["line"] in holding for g in gaps):
        follows.append("Not everything that these lines rest on is recorded or could be checked. See gaps.")
    if status in ("nothing_found", "not_checked"):
        follows, cites = [], []
    step("verdict", "%s%s" % (status, " (%s)" % reason if reason else ""), cites)
    answer.update(follows=follows, cites=cites, evidence=shown, contrary=contrary, basis=basis, origins=shown_origins,
                  gaps=gaps, steps=steps, coverage=client.coverage(vault),
                  choices=[{"vault": p["vault"], "project": p["note"]} for p in found.get("projects", [])],
                  nearest=matches.nearest(client, found["leads"]) if matches else [])
    if answer["coverage"]["skipped"]:
        answer["limits"].append("The server skipped %d entries of the vaults this reader may read, so they were "
                                "not searched." % answer["coverage"]["skipped"])
    if client.moved:
        raise Moved("a note")
    return answer


def investigate(launch, args, day, stop):
    """The answer to one question. Raises Cancelled, and nothing else: whatever goes wrong
    gives `not_checked`, without the diagnostic, which can hold paths or note text."""
    end = time.monotonic() + SECONDS
    for attempt in range(TRIES):
        try:
            with Reading(launch, stop, max(0.1, end - time.monotonic())) as client:   # a fresh child: nothing is kept
                return once(client, args, day)
        except Cancelled:
            raise
        except (Moved, ToolError) as error:   # a note may have changed between two calls
            why = "changing" if isinstance(error, Moved) else "failed"
            time.sleep(0.3 * (attempt + 1))
        except Exception:
            return empty(args["question"], day, "not_checked", "failed")
    return empty(args["question"], day, "not_checked", why)
