"""Find up to five decision candidates in a small, reader-visible project.

`find` gives the candidates of one scan. `decide` also reads what the notes of those
candidates say about their own standing, names the one to read first and says what
speaks against it.
"""

import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import date
import json
from pathlib import Path, PurePosixPath
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "eval"))
import mcp  # noqa: E402

PAGE = 50
MAX_CALLS = 12
MAX_LOOKS = 16  # `links` and `read` calls of one question, after its scan
MAX_BYTES = 1024 * 1024
MAX_ALIASES = 32  # Each declaration supplies two directions.
MAX_CHAIN = 8
MAX_SUCCESSORS = 8
MAX_FRONTMATTER_LINES = 100
FRONTMATTER_CHUNK = 20
ALIAS = re.compile(r'Alias: "([^"]{1,80})" = "([^"]{1,80})"', re.I)
# Contract 4.2. Metadata can appear in noncanonical order or without provenance.
METADATA = re.compile(
    r"(?<!\S)(?:#(?:stated|inferred|hunch)(?!\S)|\(by:[^)]*\)"
    r"|\(unsourced - owner fiat, [^)]*\)|@effective(?::[\d-]+|\[[\d-]+,[\d-]*\))"
    r"|src:\[\[[^]]+\]\](?: (?:@m\d+|@[\d-]+|p\.\d+))?"
    r"|\(\d{4}(?:-\d\d){0,2}\)$)"
    r"|\[\[[^]]+#\^[0-9a-f]{12}\]\]"
)


# What a note says of itself in its frontmatter when its lines are not in force.
OUT_OF_FORCE = frozenset({"abandoned", "archived", "deprecated", "draft", "obsolete",
                          "rejected", "retired", "superseded", "withdrawn"})
OUT_OF_FORCE_TYPES = frozenset({"archive", "draft"})
# Relations between two notes that say one took the place of the other.
REPLACES = frozenset({"supersedes", "replaces", "deprecates"})
REPLACED_BY = frozenset({"superseded_by", "replaced_by", "deprecated_by"})
# Weak signs. They are shown as doubt and rule nothing out.
TENTATIVE = frozenset({"alternative", "draft", "hunch", "hypothesis", "idea", "open", "option",
                       "proposal", "question", "rumor", "speculation", "todo"})
OLD_PATH = frozenset({"archive", "archived", "deprecated", "draft", "drafts", "legacy",
                      "obsolete", "old", "retired", "scratch", "superseded", "trash"})
# A top-level key that starts with one of these is a flow collection, a tag, an anchor,
# an alias or a sequence entry in YAML, and `<<` merges another mapping. Each can carry
# a `status` that a reader of plain `key: value` lines would not see.
YAML_KEY_INDICATORS = frozenset("-?:,[]{}#&*!|>%@`")


class Incomplete(Exception):
    """Never rank a prefix of a project, a broken replacement chain or a note half read."""


class Unsettled(Incomplete):
    """Every answer was sound, and the standing of this one note still cannot be told."""


@contextmanager
def session(binary, root, flags):
    server = mcp.Server(binary, root, flags)
    try:
        server.handshake("decision-recall", "1")
        yield server
    finally:
        server.close()
        server.proc.stdout.close()


def cut(value):
    if isinstance(value, dict):
        return value.get("cut") or any(map(cut, value.values()))
    return isinstance(value, list) and any(map(cut, value))


def yaml_scalar(raw):
    """A plain or quoted value on one line. Anything else may say more than is read here."""
    raw = raw.strip()
    if not raw or raw[0] == "#":
        return ""
    if raw[0] in "\"'":
        quote, i, chars = raw[0], 1, []
        while i < len(raw):
            if quote == '"' and raw[i] == "\\":
                i += 2
                continue
            if raw[i] == quote:
                if quote == "'" and raw[i + 1:i + 2] == "'":
                    chars.append("'")
                    i += 2
                    continue
                rest = raw[i + 1:].strip()
                if rest and not rest.startswith("#"):
                    raise Incomplete("frontmatter: text after a quoted value")
                if quote == "'":
                    return "".join(chars)
                try:
                    return json.loads(raw[:i + 1])
                except ValueError:
                    raise Incomplete("frontmatter: an escape that is not read here") from None
            chars.append(raw[i])
            i += 1
        raise Incomplete("frontmatter: a quoted value that does not end on its line")
    if raw[0] in "|>[{&*!%@`":
        raise Incomplete("frontmatter: a value that is not a plain or quoted scalar")
    return re.sub(r"\s+#.*$", "", raw).strip()


def yaml_key(line):
    """Split one top-level `key: value` line with a plain or quoted key."""
    if line[0] in "\"'":
        quote, i = line[0], 1
        while i < len(line):
            if quote == '"' and line[i] == "\\":
                i += 2
                continue
            if line[i] == quote:
                if quote == "'" and line[i + 1:i + 2] == "'":
                    i += 2
                    continue
                rest = line[i + 1:].lstrip()
                if not rest.startswith(":"):
                    break
                return yaml_scalar(line[:i + 1]), rest[1:]
            i += 1
        raise Incomplete("frontmatter: a quoted key that is not read here")
    key, colon, value = line.partition(":")
    key = key.strip()
    if (not colon or not key or key[0] in YAML_KEY_INDICATORS or key == "<<"
            or value and not value[0].isspace()):
        raise Incomplete("frontmatter: a line that is not a plain mapping key")
    return key, value


def parse_frontmatter(text, more=False):
    """`status` and `type` of leading YAML frontmatter, or None while its end is unread.

    This reads plain `key: value` lines and no more of YAML. Whatever could hide or change
    one of the two values raises `Incomplete`, and so does frontmatter that never ends.
    """
    lines = text.splitlines()
    if not lines or lines[0].rstrip() != "---":
        return {}
    meta, key, block = {}, None, False
    for line in lines[1:]:
        if not line.strip():
            continue
        if not line[0].isspace():
            if line.rstrip() == "---":
                return meta
            block = False
            if line.startswith("#"):
                continue
            key, value = yaml_key(line)
            key = key.casefold()
            if key in ("status", "type"):
                if key in meta:
                    raise Incomplete(f"frontmatter: {key} is given twice")
                meta[key] = yaml_scalar(value).casefold()
            else:
                block = value.strip()[:1] in ("|", ">")
        elif not block and not line.strip().startswith("#"):
            if key is None or key in ("status", "type"):
                raise Incomplete("frontmatter: a value that goes on over several lines")
    if more:
        return None
    raise Incomplete("frontmatter that does not end")


class Search:
    """One bounded question, over a single MCP session. Count text payloads once.

    Make a new one for each question: calls, bytes and looks are counted over its life,
    and when one of the limits is reached the reading is unfinished.
    """

    def __init__(self, server, project=None):
        if project is not None and (not re.fullmatch(r"[\w.-]+(?:/[\w.-]+)*", project)
                                    or set(project.split("/")) & {".", ".."}):
            raise ValueError("expected a project directory")
        self.server = server
        self.project = project
        self.calls = self.size = self.looks = 0
        # What the last scan saw. `links` and `read` are held to it.
        self.vaults = None
        self.checksums = {}
        self.extent = {}  # The last line the scan returned of each note.

    def call(self, tool, args):
        """One counted call. A cut, refused, misshapen or oversized answer is no answer."""
        self.calls += 1
        frame = self.server.request("tools/call", {"name": tool, "arguments": args})
        result = frame["result"]
        body = result["structuredContent"]
        text, = result["content"]
        self.size += len(text["text"].encode())
        if (self.size > MAX_BYTES or result.get("isError") or json.loads(text["text"]) != body
                or cut(body) or mcp.check(tool, args, True, body)):
            raise Incomplete(f"the answer of {tool} was cut, refused or over the size limit")
        return body

    def hits(self, query, mode):
        args = dict(scope=["notes"], query=query, mode=mode, limit=PAGE)
        if mode == "regex":
            args["verbosity"] = "detailed"
        if self.project:
            args["path"] = self.project
        hits = []
        self.vaults = None
        self.checksums = {}
        self.extent = {}
        while self.calls < MAX_CALLS:
            body = self.call("search", args)
            if any(body.get(k) for k in ("partial", "unindexed", "skipped")):
                raise Incomplete("the search left notes out")
            if self.vaults is not None and self.vaults != body["vaults"]:
                raise Incomplete("the visible vaults changed during the scan")
            self.vaults = body["vaults"]
            if body.get("match") == "partial":
                if mode != "words":
                    raise Incomplete("the search fell back to partial matches")
                return []  # Strict words baseline withholds the entire fallback.
            if len(body["hits"]) > PAGE:
                raise Incomplete("a page held more hits than were asked for")
            for hit in body["hits"]:
                loc = hit["loc"]
                key = loc["vault"], loc["note"]
                if (hit["scope"] != "notes" or loc["vault"] not in self.vaults
                        or (self.project and not loc["note"].startswith(self.project + "/"))
                        or self.checksums.setdefault(key, loc["checksum"]) != loc["checksum"]):
                    raise Incomplete("a hit from outside the scan, or a note that changed")
                self.extent[key] = max(self.extent.get(key, 0), loc.get("lines", [1])[-1])
                if any("lines" not in later for later in (
                        *hit.get("superseded_by", ()), *hit.get("line", {}).get("superseded_by", ()))):
                    raise Incomplete("a replacement that does not name its line")
                hits.append(hit)
            if not body["more"]:
                return hits
            args["cursor"] = body["cursor"]
        raise Incomplete("the scan needs more calls than one question may make")

    def look(self, tool, args, vaults=None):
        """A call after the scan. Its answer must show the vaults and notes the scan saw."""
        if self.looks >= MAX_LOOKS:
            raise Incomplete("more notes to check than one question may read")
        self.looks += 1
        body = self.call(tool, args)
        if body["vaults"] != (self.vaults if vaults is None else vaults):
            raise Incomplete("the visible vaults changed during the question")
        # The shape check above holds every location to `vaults`. This holds it to the scan.
        for loc in mcp.note_locs(body):
            if self.checksums.setdefault(note_of(loc), loc["checksum"]) != loc["checksum"]:
                raise Incomplete("a note changed during the question")
        return body

    def links(self, vault, note):
        """Every relation at this note that the reader may see, in either direction."""
        args = dict(vault=vault, note=note, direction="both", kind=["relation"],
                    verbosity="concise", limit=PAGE)
        edges = []
        while True:
            body = self.look("links", args)
            if len(body["edges"]) > PAGE:
                raise Incomplete("a page held more links than were asked for")
            edges += body["edges"]
            if not body["more"]:
                return edges
            args["cursor"] = body["cursor"]

    def frontmatter(self, vault, note):
        """`status` and `type` of the note's frontmatter, read in pieces until it ends."""
        text, first = "", 1
        known = self.extent.get((vault, note), 0)
        while first <= MAX_FRONTMATTER_LINES:
            last = min(first + FRONTMATTER_CHUNK - 1, MAX_FRONTMATTER_LINES)
            args = dict(vault=vault, note=note, lines=[first, last], verbosity="concise")
            body = self.look("read", args, vaults=[vault])
            loc = body["loc"]
            if note_of(loc) != (vault, note):
                raise Incomplete("read answered for another note")
            piece = body.get("text", "")
            span = loc.get("lines")
            if span is None:
                if piece or body.get("truncated"):
                    raise Incomplete("read gave text without its lines")
                end = first - 1
            elif (len(span) != 2 or span[0] != first or not first <= span[1] <= last
                  or len(piece.splitlines()) != span[1] - first + 1):
                raise Incomplete("read gave other lines than were asked for")
            else:
                end = span[1]
            if body.get("truncated"):
                if (body.get("next") or [None])[0] != end + 1 or end < first:
                    raise Incomplete("read was cut without saying where to go on")
            elif end < min(last, known):
                # The scan returned a line of this note that this read says is not there.
                raise Incomplete("read ended before a line that the scan returned")
            text += piece if piece.endswith("\n") or not piece else piece + "\n"
            more = bool(body.get("truncated")) or end == last
            try:
                meta = parse_frontmatter(text, more)
            except Incomplete as unreadable:
                raise Unsettled(str(unreadable)) from None
            if meta is not None:
                return meta
            first = end + 1
        raise Incomplete("frontmatter longer than the lines one question may read")


def tokens(text):
    return re.findall(r"\w+", text.casefold())


def contains(words, phrase):
    n = len(phrase)
    return any(words[i:i+n] == phrase for i in range(len(words) - n + 1))


def claim(hit):
    text = hit["text"][0].strip()
    if len(text) > 4096:
        raise Incomplete
    if "line" in hit:
        text = re.sub(r"^-\s+\[[^]]+\]\s*", "", text)
        text = " ".join(METADATA.sub(" ", text).split())
    return text


def project(loc):
    return loc["vault"], PurePosixPath(loc["note"]).parent


def note_of(loc):
    return loc["vault"], loc["note"]


def location(loc):
    return (loc["vault"], loc["note"], tuple(loc["lines"]),
            loc.get("line_id"), loc["checksum"])


def match(query, text, words, aliases, capitals):
    terms = set(words)
    if contains(words, query):
        return 0, {"kind": "phrase"}
    if set(query) <= terms:
        return 1, {"kind": "all words"}

    # One substitution only. Every other word still has to occur on this line.
    for source, target, loc in aliases:
        for i in range(len(query) - len(source) + 1):
            if query[i:i+len(source)] == source and contains(words, target):
                if set(query[:i] + query[i+len(source):]) <= terms:
                    return 4, {"kind": "recorded alias", "source": loc,
                               "from": " ".join(source), "to": " ".join(target)}

    initials = "".join(word[0] for word in words)
    for i, short in enumerate(query):
        if short not in capitals and (len(query) == 1 or len(short) < 3):
            continue
        if not (2 <= len(short) <= 6 and short.isalpha()):
            continue
        if not set(query[:i] + query[i+1:]) <= terms:
            continue
        start = initials.find(short)
        if start >= 0:
            return 5, {"kind": "initials", "from": short,
                       "to": " ".join(words[start:start+len(short)])}

    # The question can also spell out an acronym used in the note.
    for short in re.findall(r"\b[A-Z]{2,6}\b", text):
        for i in range(len(query) - len(short) + 1):
            phrase = query[i:i+len(short)]
            if ("".join(word[0] for word in phrase) == short.lower()
                    and set(query[:i] + query[i+len(short):]) <= terms):
                return 5, {"kind": "initials", "from": " ".join(phrase), "to": short}
    return None


def start(hit):
    line = hit.get("line", {})
    return line.get("valid", {}).get("from") or line.get("written", "")


def expired(hit, today):
    end = hit.get("line", {}).get("valid", {}).get("to")
    return end and end <= today


def started_hits(hits, today):
    """Remove only visibly future links, before separating aliases and claims."""
    future = {location(hit["loc"]) for hit in hits
              if "lines" in hit["loc"] and start(hit) > today}
    for hit in hits:
        if "lines" not in hit["loc"] or start(hit) > today:
            continue
        links = hit.get("superseded_by", [])
        # Leave oversized forks unresolved without examining their targets.
        if future and 0 < len(links) <= MAX_SUCCESSORS:
            hit = dict(hit, superseded_by=[loc for loc in links if location(loc) not in future])
        yield hit


def follow(hit, lines):
    """Only the server's visible forward edges can join two claims (contract 4.4)."""
    chain = []
    while replacements := hit.get("superseded_by"):
        if len(replacements) != 1:
            raise Incomplete
        successor = lines.get(location(replacements[0]))
        if (not successor or project(successor["loc"]) != project(hit["loc"])
                or not start(successor)):
            raise Incomplete
        if len(chain) == MAX_CHAIN or hit["loc"] in chain:
            raise Incomplete
        chain.append(hit["loc"])
        hit = successor
    return hit, chain


def words_of(question):
    if len(question.encode()) > 256:
        raise ValueError("query too long")
    query = tokens(question)
    capitals = {w.lower() for w in re.findall(r"\b[A-Z]{2,6}\b", question)}
    if not query or len(query) > 16:
        raise ValueError("use 1 to 16 words")
    return query, capitals


def read_scan(hits, today):
    """The lines that can be ranked and the vocabulary of each project."""
    # A complete, scoped scan supplies both the vocabulary and the only lines
    # eligible for ranking. Nothing learned here survives this invocation.
    lines = {}
    aliases = defaultdict(list)
    for hit in started_hits(hits, today):
        loc = hit["loc"]
        text = claim(hit)
        declaration = ALIAS.fullmatch(text)
        if declaration:
            if not hit.get("superseded_by") and not expired(hit, today):
                left, right = map(tokens, declaration.groups())
                pairs = aliases[project(loc)]
                if len(pairs) >= 2 * MAX_ALIASES:
                    raise Incomplete("more aliases in one project than are read")
                if left and right:
                    pairs.extend([(left, right, loc), (right, left, loc)])
            continue
        lines[location(loc)] = hit
    return lines, aliases


def rank(query, capitals, lines, aliases, today, include_context):
    """Every matching line, best first, with its rank and hit. Whether a path broke."""
    ranked = {}
    wanted = set(query)
    direct = {}
    fragments = []
    incomplete = False
    for hit in lines.values():
        source = hit["loc"]
        text = claim(hit)
        words = tokens(text)
        evidence = match(query, text, words, aliases.get(project(source), ()), capitals)
        if not evidence:
            shared = wanted.intersection(words)
            if not shared:
                continue
            if not hit.get("superseded_by"):
                if include_context and not expired(hit, today) and 2 * len(shared) >= len(wanted):
                    fragments.append((hit, text, sorted(shared)))
                continue
        try:
            hit, chain = follow(hit, lines)
        except Incomplete:
            # The scan was complete. Only this path lacks usable evidence.
            incomplete = True
            continue
        if expired(hit, today):
            continue
        loc = hit["loc"]
        key = location(loc)
        if evidence:
            rank, reason = evidence
            reason.setdefault("source", source)
            if rank <= 1:
                if chain:
                    rank += 2
                else:
                    direct.setdefault(key[:2], loc)
        else:
            # A former name and a new qualifier can live on different lines.
            # Require every missing word on this path's destination.
            if not chain or not (wanted - shared).issubset(tokens(claim(hit))):
                continue
            rank, reason = 6, {"kind": "replacement", "source": source,
                               "from": sorted(shared), "to": sorted(wanted - shared)}
        if key not in ranked or (rank, len(chain)) < ranked[key][:2]:
            candidate = {"loc": loc, "text": claim(hit), "reason": reason}
            if chain:
                candidate["replaces"] = chain
            ranked[key] = rank, len(chain), candidate, hit

    # Words search can also return other lines of a note holding the full
    # query. Keep that context below all matches, without inferring a rename.
    for hit, text, shared in fragments:
        loc = hit["loc"]
        key = location(loc)
        if key[:2] in direct and key not in ranked:
            reason = {"kind": "same note", "source": direct[key[:2]], "terms": shared}
            ranked[key] = 7, 0, {"loc": loc, "text": text, "reason": reason}, hit
    ordered = sorted(ranked, key=lambda key: (ranked[key][0], key))
    return [(ranked[key][0], ranked[key][2], ranked[key][3]) for key in ordered], incomplete


def find(search, question, *, include_context=True):
    """The candidates of one scan, in the order of their match. No other call is made."""
    query, capitals = words_of(question)
    today = date.today().isoformat()
    lines, aliases = read_scan(search.hits(".", "regex"), today)
    ordered, incomplete = rank(query, capitals, lines, aliases, today, include_context)
    answer = {"current_answer": None, "ambiguous": len(ordered) > 1,
              "candidates": [candidate for _, candidate, _ in ordered[:5]]}
    if incomplete:
        if not ordered:
            raise Incomplete("a replacement chain could not be followed")
        answer["incomplete"] = True
    return answer


def folder(loc):
    """The project directory of a line, or None for a source or a note outside any."""
    parent = PurePosixPath(loc["note"]).parent
    return parent if parent.name and parent.parts[0] != "sources" else None


def named_project(query, ordered):
    """The one directory among the candidates whose name the question holds, or None."""
    found = set()
    for _, candidate, _ in ordered:
        here = folder(candidate["loc"])
        if here and tokens(here.name) and contains(query, tokens(here.name)):
            found.add(here)
    return found.pop() if len(found) == 1 else None


def elsewhere(loc, named):
    """Whether a line lies in a project directory other than the one the question names."""
    here = folder(loc)
    return bool(named and here and named not in (here, *here.parents))


class Standing:
    """What the notes of the candidates say of themselves, read once for one question."""

    def __init__(self, search, hits, today):
        self.search = search
        self.today = today
        # Every line of the scan that has started, also one that reads as an alias.
        self.seen = {location(hit["loc"]): hit for hit in started_hits(hits, today)}
        self.scanned = {note_of(hit["loc"]) for hit in hits}
        self.unstarted = {location(hit["loc"]) for hit in hits
                          if "lines" in hit["loc"] and start(hit) > today}
        # A line without a date is in neither set: nothing shows that it has started.
        self.started = {location(hit["loc"]) for hit in hits
                        if "lines" in hit["loc"] and "" < start(hit) <= today}
        # Identical lines share an id, whether or not they have started.
        self.ids = Counter((hit["loc"]["vault"], hit["loc"].get("line_id")) for hit in hits)
        self.meta, self.edges, self.verdicts, self.unclear = {}, {}, {}, {}
        self.replacers = defaultdict(set)

    def says(self, note):
        """The word in a note's own frontmatter that puts its lines out of force, or None."""
        if note[1].startswith("sources/"):
            return None  # Immutable text. It has no status of its own.
        if note not in self.meta:
            try:
                self.meta[note] = self.search.frontmatter(*note)
            except Unsettled as unreadable:
                self.meta[note] = unreadable  # Read once, like any other note.
        meta = self.meta[note]
        if isinstance(meta, Unsettled):
            raise meta
        if meta.get("status") in OUT_OF_FORCE:
            return f"status: {meta['status']}"
        if meta.get("type") in OUT_OF_FORCE_TYPES:
            return f"type: {meta['type']}"
        return None

    def known_out(self, note):
        """Only what has already been read, including a status seen on a replacement."""
        if note in self.meta and not isinstance(self.meta[note], Unsettled):
            said = self.says(note)
            if said:
                return {"by": "status", "note": note[1], "says": said}
        # We may have seen the relation from the other end, without ever reading
        # this note. An unread or out-of-scope replacer proves nothing.
        for other in sorted(self.replacers.get(note, ())):
            if (other in self.scanned and other in self.meta
                    and not isinstance(self.meta[other], Unsettled) and not self.says(other)):
                return self.replacement(note, other)
        return self.verdicts.get(note)

    @staticmethod
    def replacement(note, other):
        return {"by": "replacement", "note": note[1],
                "replaced_by": {"vault": other[0], "note": other[1]}}

    def links(self, note):
        if note not in self.edges:
            self.edges[note] = self.search.links(*note)
            self.record_replacements(self.edges[note])
        return self.edges[note]

    def record_replacements(self, edges):
        """Remember whole-note replacements whichever end we read first."""
        for edge in edges:
            source, target = edge["from"], edge["to"]
            # A relation between two notes runs from a line under Relations, which has no
            # id, to a note as a whole. One that names a line or a span replaces no note.
            if (edge["kind"] != "relation" or "lines" not in source or "line_id" in source
                    or "lines" in target or "line_id" in target
                    or note_of(source) == note_of(target)):
                continue
            name = edge.get("name", "").casefold()
            if name in REPLACES:
                self.replacers[note_of(target)].add(note_of(source))
            elif name in REPLACED_BY:
                self.replacers[note_of(source)].add(note_of(target))

    def verdict(self, note):
        """Why no line of this note stands: its own status, or a note in force replaced it."""
        if note not in self.verdicts:
            said = self.says(note)
            verdict = {"by": "status", "note": note[1], "says": said} if said else None
            unclear = []
            if not verdict:
                self.links(note)
            for other in () if verdict else sorted(self.replacers[note]):
                if other not in self.scanned:
                    raise Unsettled(f"{other[1]} is named as replacing {note[1]} and lies "
                                    "outside this scan")
                said = self.says(other)
                if said:
                    unclear.append({"note": other[1], "says": said})
                else:
                    verdict = self.replacement(note, other)
                    break
            self.verdicts[note], self.unclear[note] = verdict, unclear
        return self.verdicts[note]

    def disputes(self, loc):
        """Lines in force that contradict this one: those `links` gives and those the scan
        resolved. A dispute goes only when its line or its note is seen to be out of force."""
        mark = loc.get("line_id")
        if not mark:
            return []
        # The lines of the scan with a resolved pointer at this id, and how many each has.
        pointing = {}
        for hit in self.seen.values():
            aimed = sum(p.get("type") == "contradicts" and bool(p.get("resolved"))
                        and p.get("line_id") == mark
                        for p in hit.get("line", {}).get("pointers", ()))
            # A line that has ended or was replaced disputes nothing, wherever it points.
            if (aimed and hit["loc"]["vault"] == loc["vault"] and not expired(hit, self.today)
                    and not any(location(x) in self.started for x in hit.get("superseded_by", ()))):
                pointing[note_of(hit["loc"]), tuple(hit["loc"]["lines"])] = hit["loc"], aimed
        self.links(note_of(loc))
        # Identical lines share an id, and a scan of one directory may not hold the twin.
        # Then the relations of the pointing note say which line its pointer means.
        twins = self.search.project is not None or self.ids[loc["vault"], mark] > 1
        if twins:
            for note, _ in pointing:
                if not self.known_out(note):
                    self.links(note)
        found, unsure = {}, {}
        aimed_elsewhere = Counter()  # Pointers that `links` shows at a twin in another note.
        placed = set()
        # Every relation read for this question counts, also one read for another candidate.
        for edge in (edge for edges in self.edges.values() for edge in edges):
            source, target = edge["from"], edge["to"]
            if (edge["kind"] != "relation" or edge.get("name") != "contradicts"
                    or target.get("line_id") != mark):
                continue
            key = note_of(source), tuple(source.get("lines", ()))
            if (key, note_of(target)) in placed:
                continue  # The same relation, read from its other end.
            placed.add((key, note_of(target)))
            if note_of(target) == note_of(loc):
                found[key] = source
            else:
                aimed_elsewhere[key] += 1
        for key, (source, aimed) in pointing.items():
            if key not in found and aimed > aimed_elsewhere[key]:
                found[key] = source
                if twins:
                    unsure[key] = "another line may share this id, and `links` did not say"
        standing = []
        for key, source in found.items():
            known = self.seen.get(location(source)) if "lines" in source else None
            entry = {"loc": source}
            if known:
                later = [location(x) for x in known.get("superseded_by", ())]
                if expired(known, self.today) or any(x in self.started for x in later):
                    continue
                if later:
                    # What is left names no line of the scan that has started. A line that
                    # has not started was taken out of the list before.
                    unsure[key] = "whether a line that replaces it has started is not shown"
                entry["text"] = claim(known)
            elif "lines" in source and location(source) in self.unstarted:
                continue
            else:
                unsure[key] = "the line lies outside this scan"
            try:
                if self.known_out(note_of(source)) or self.verdict(note_of(source)):
                    continue
            except Unsettled as unread:
                # The note of the dispute cannot be judged. A reading that broke, ran out
                # of calls or saw a note change is not caught here and ends the question.
                unsure[key] = str(unread)
            if key in unsure:
                entry["unchecked"] = unsure[key]
            standing.append(entry)
        return sorted(standing, key=lambda e: (note_of(e["loc"]), e["loc"].get("lines", [])))



def doubts(first, others, named, standing, raw, today):
    """What a reader can see that speaks against the first candidate. None of it moves it."""
    rank, candidate, hit = first
    loc = candidate["loc"]
    found = []
    level = [c["loc"] for r, c, _ in others
             if r == rank and elsewhere(c["loc"], named) == elsewhere(loc, named)]
    if level:
        places = sorted({str(folder(x)) for x in [loc, *level] if folder(x)})
        found.append({"kind": "tied", "with": level, "why": (
            f"{len(level)} more line(s) match the question in the same way "
            f"({candidate['reason']['kind']}), and only vault, path and line order them"
            + (f"; they lie in {', '.join(places)}, and the question does not name one "
               "of these alone" if len(places) > 1 and (not named or elsewhere(loc, named))
               else ""))})
    against = standing.disputes(loc)
    if against:
        found.append({"kind": "disputed", "disputed_by": [e["loc"] for e in against],
                      "dispute_evidence": against,
                      "why": f"{len(against)} line(s) contradict it"})
    line = hit.get("line", {})
    weak = [f"[{line['category']}]"] if str(line.get("category", "")).casefold() in TENTATIVE else []
    weak += ["#hunch"] if line.get("provenance") == "hunch" else []
    if weak:
        found.append({"kind": "tentative", "marks": weak,
                      "why": f"the line is marked {' '.join(weak)}, which is no settled decision"})
    path = PurePosixPath(loc["note"])
    old = sorted({word for part in (*path.parent.parts, path.stem) for word in tokens(part)}
                 & OLD_PATH)
    if old and not loc["note"].startswith("sources/"):
        found.append({"kind": "path", "words": old, "why": (
            f"the path of the note reads as not current ({', '.join(old)}), "
            "and its frontmatter does not say so")})
    for unclear in standing.unclear.get(note_of(loc), ()):
        found.append({"kind": "replacement_unclear", **unclear, "why": (
            f"{unclear['note']} is named as replacing this note and is itself marked "
            f"{unclear['says']}")})
    later = [x for x in raw[location(loc)].get("superseded_by", ()) if "lines" in x]
    ahead = sorted({start(raw[key]) for key in map(location, later)
                    if key in raw and start(raw[key]) > today}
                   ) if len(later) <= MAX_SUCCESSORS else []
    if ahead:
        found.append({"kind": "replacement_scheduled", "from": ahead,
                      "why": f"a replacement of this line starts on {', '.join(ahead)}"})
    return found


def inside(loc, named):
    """Whether a line lies in the project directory that the question names."""
    here = folder(loc)
    return bool(named and here and named in (here, *here.parents))


def open_aliases(hits, today, started):
    """Alias declarations with a replacement that the scan does not show as started.

    `find` takes such a declaration as replaced. Whether it is, is not known."""
    for hit in started_hits(hits, today):
        declaration = ALIAS.fullmatch(claim(hit))
        later = hit.get("superseded_by")
        if (declaration and later and not expired(hit, today)
                and not any(location(x) in started for x in later)):
            left, right = map(tokens, declaration.groups())
            if left and right:
                yield left, right, hit["loc"]


def alternatives(query, unsettled):
    """Try the largest vocabulary for each possible project preference.

    One substitution suffices for a match. For a fixed project order, adding aliases
    can only add or improve matches. Two directory names together, however, cancel
    the preference that either would have alone. Try each name with all the unnamed
    directories, and the unnamed directories alone, as well as everything together.
    """
    by_name = defaultdict(dict)
    for key, pairs in unsettled.items():
        here = folder(pairs[0][2])
        name = here if here and tokens(here.name) and contains(query, tokens(here.name)) else None
        by_name[name][key] = pairs
    yield unsettled
    if len(by_name) > 1:
        unnamed = by_name.pop(None, {})
        if unnamed:
            yield unnamed
        if len(by_name) > 1:
            for group in by_name.values():
                yield {**unnamed, **group}


def unread(plain, missing, standing=None, excluded=()):
    """No first answer, because a reading did not finish. This is not a negative result.

    What a note was seen to rule out before the reading stopped stays ruled out."""
    listed, ruled_out = [], list(excluded)
    for rank_, candidate, _ in plain:
        verdict = standing and standing.known_out(note_of(candidate["loc"]))
        if not verdict:
            listed.append(candidate)
        elif rank_ < 7:
            ruled_out.append(dict(candidate, ruled_out=verdict))
    listed = listed[:5]
    return {"current_answer": None, "outcome": "incomplete", "incomplete": True,
            "ambiguous": len(listed) > 1, "first": None,
            "first_choice": {"reason": "incomplete", "missing": missing, "explanation": (
                f"The reading was incomplete: {missing}. No first answer is given. The "
                "candidates were found by the scan and are not checked.")},
            "competing": listed, "ruled_out": ruled_out[:5], "candidates": listed}


def settled_line(query, plain, kept, found, raw, standing):
    """Can one stated rule or decision settle a two-line contest in the same note?

    Use only the scan and relations already read for the original first answer.
    Do not promote a third match, a context fragment or a word substitution.
    """
    # Count standing matches, as the alternative vocabulary check does.
    # A third one would precede any context and be inside the five.
    matches = [item for item in kept if item[0] != 7]
    if len(matches) != 2 or matches != plain[:2]:
        return None
    (rank1, first, hit), (rank2, second, _) = matches
    weak = hit.get("line", {}).get("category")
    if (rank1 > 1 or rank2 > 3 or weak not in ("proposal", "question")
            or weak in query or len(set(query)) < 2
            or any(d["kind"] not in ("tentative", "tied") for d in found)):
        return None

    # Require the topic together on the matching claim, even if the words
    # change order. A rule mentioning them in passing can be about something else.
    path = [*second.get("replaces", ()), second["loc"]]
    words = tokens(claim(raw[location(path[0])]))
    topic = sorted(query)
    n = len(query)
    if not any(sorted(words[i:i+n]) == topic for i in range(len(words) - n + 1)):
        return None
    if raw[location(second["loc"])].get("superseded_by"):
        return None  # Even a scheduled replacement leaves doubt.
    evidence = []
    for loc in path:
        row = raw[location(loc)]
        line = row.get("line", {})
        category = line.get("category")
        expected = ("supersedes",) if evidence else ("rule", "decision")
        if (note_of(loc) != note_of(first["loc"]) or not loc.get("line_id")
                or location(loc) not in standing.started or line.get("provenance") != "stated"
                or category not in expected):
            return None
        evidence.append({"loc": loc, "category": category, "text": claim(row)})

    # A possible dispute suffices to veto a move. Resolving a pointer at a
    # twin or checking whether its note still stands could cost extra calls.
    marks = {loc["line_id"] for loc in path}
    vault = first["loc"]["vault"]
    if any(p.get("type") == "contradicts" and p.get("line_id") in marks
           for row in raw.values() if row["loc"]["vault"] == vault
           for p in row.get("line", {}).get("pointers", ())):
        return None
    for edges in standing.edges.values():
        for edge in edges:
            target = edge["to"]
            if edge.get("name") != "contradicts" or target["vault"] != vault:
                continue
            if target.get("line_id") in marks:
                return None
            if note_of(target) == note_of(first["loc"]) and "lines" in target:
                lo, hi = target["lines"]
                if any(lo <= loc["lines"][0] <= hi for loc in path):
                    return None
    return {"loc": first["loc"], "by": "settled", "category": weak, "evidence": evidence}


def decide(search, question, *, include_context=True):
    """The candidates of `find`, the one to read first and what speaks against it.

    The first candidate of `find` stays first unless what the reader can see rules it out:
    the status of its note, a note in force that replaced it, or a project that the
    question names and that it does not lie in. A stated decision or rule can also
    outrank a proposal or question on the same topic. Anything weaker is doubt.
    """
    query, capitals = words_of(question)
    today = date.today().isoformat()
    hits = search.hits(".", "regex")
    raw = {location(hit["loc"]): hit for hit in hits if "lines" in hit["loc"]}
    lines, aliases = read_scan(hits, today)
    plain, broken = rank(query, capitals, lines, aliases, today, include_context)
    # A detailed hit says twice which lines replace it. `find` reads the outer list. If
    # the two differ, which of them holds is not known.
    mixed = any(hit["line"].get("superseded_by", []) != hit.get("superseded_by", [])
                for hit in hits if "line" in hit)
    if broken or mixed:
        missing = ("a replacement chain in this scan could not be followed" if broken else
                   "a line of this scan gives two different lists of what replaces it")
        if not plain:
            raise Incomplete(missing)
        return unread(plain, missing)
    standing = Standing(search, hits, today)

    def walk(ordered, named):
        """Collect up to five standing matches, stopping if a required alias falls away."""
        kept, ruled_out = [], []
        # A line outside the named project goes behind the others and stays a candidate.
        # Context stays last, as in `find`.
        for item in sorted(ordered, key=lambda item: (
                item[0] == 7, elsewhere(item[1]["loc"], named))):
            rank_, candidate, _ = item
            reason = candidate["reason"]
            if reason["kind"] == "recorded alias" and standing.verdict(note_of(reason["source"])):
                break
            verdict = standing.verdict(note_of(candidate["loc"]))
            if not verdict:
                kept.append(item)
                if len(kept) == 5:
                    break
            elif rank_ < 7:  # Context of a line that is ruled out is not listed.
                ruled_out.append(dict(candidate, ruled_out=verdict))
        return kept, ruled_out

    def usable_aliases(vocabulary):
        return {name: [pair for pair in pairs if not standing.known_out(note_of(pair[2]))]
                for name, pairs in vocabulary.items()}

    def settle(vocabulary):
        """The ranking under this vocabulary, once no alias note is left to retire."""
        while True:
            usable = usable_aliases(vocabulary)
            ordered, broken = rank(query, capitals, lines, usable, today, include_context)
            if broken:
                raise Incomplete("a replacement chain in this scan could not be followed")
            named = named_project(query, ordered)
            # The named project moves lines only if a line of its own stands. If none
            # does, nothing is better placed than the first of the scan, and it stays.
            for named in (named, None) if named else (None,):
                kept, ruled_out = walk(ordered, named)
                # Even an alias below the cutoff can change which project is named.
                if usable_aliases(usable) != usable:
                    break
                if not named or any(inside(c["loc"], named) for _, c, _ in kept):
                    return ordered, kept, ruled_out, named

    def lost_alias(candidate):
        """Why the words that `find` matched this line through no longer count, or None."""
        reason = candidate["reason"]
        verdict = reason["kind"] == "recorded alias" and standing.known_out(note_of(reason["source"]))
        return verdict and {**verdict, "by": "alias " + verdict["by"]}

    def unfinished(vocabulary, missing):
        # A later read may have retired a vocabulary note, even through the status of
        # a replacement. Rebuild from cached evidence only, keeping independent matches.
        usable = usable_aliases(vocabulary)
        remaining, _ = rank(query, capitals, lines, usable, today, include_context)
        still = {location(c["loc"]) for _, c, _ in remaining}
        excluded = [dict(c, ruled_out=lost_alias(c)) for _, c, _ in plain
                    if lost_alias(c) and location(c["loc"]) not in still]
        return unread(remaining, missing, standing, excluded)

    try:
        ordered, kept, ruled_out, named = settle(aliases)
        unsettled = defaultdict(list)
        for left, right, loc in open_aliases(hits, today, standing.started):
            key = project(loc)
            if len(aliases.get(key, ())) + len(unsettled[key]) >= 2 * MAX_ALIASES:
                raise Incomplete("more aliases in one project than are read")
            unsettled[key].extend([(left, right, loc), (right, left, loc)])
        if unsettled:
            for extra in alternatives(query, unsettled):
                vocabulary = {**aliases, **{key: aliases.get(key, []) + pairs
                                            for key, pairs in extra.items()}}
                if_held = settle(vocabulary)
                if ([(location(c["loc"]), c["reason"]["kind"]) for _, c, _ in if_held[1]]
                        != [(location(c["loc"]), c["reason"]["kind"]) for _, c, _ in kept]):
                    return unfinished(vocabulary, "an alias that this question may match through has "
                                      "a replacement that this scan does not show as started")
        found = doubts(kept[0], kept[1:], named, standing, raw, today) if kept else []
    except Incomplete as missing:
        return unfinished(aliases, str(missing) or "a note of a candidate could not be read")

    move = settled_line(query, plain, kept, found, raw, standing)
    if move:
        kept[0], kept[1] = kept[1], kept[0]
        found = []  # The category settled the tie. The tentative line is now second.
    elif kept and not found:
        rivals = [c["loc"] for rank_, c, _ in kept[1:] if rank_ != 7
                  and note_of(c["loc"]) == note_of(kept[0][1]["loc"])]
        if rivals:
            found.append({"kind": "same_note", "with": rivals,
                          "why": "another line in the same note also matches the question"})

    # A line found only through vocabulary that no longer counts is shown as ruled out.
    still = {location(candidate["loc"]) for _, candidate, _ in ordered}
    ruled_out += [dict(candidate, ruled_out=lost_alias(candidate)) for _, candidate, _ in plain
                  if lost_alias(candidate) and location(candidate["loc"]) not in still]
    answer = {"current_answer": None, "outcome": "found" if kept else "nothing_found",
              "ambiguous": len(kept) > 1, "first": None, "first_choice": None,
              "competing": [candidate for _, candidate, _ in kept[1:]],
              "ruled_out": ruled_out[:5],
              "candidates": [candidate for _, candidate, _ in kept]}
    if not kept:
        answer["first_choice"] = {"reason": "nothing_found", "explanation": (
            f"Every one of the {len(ruled_out)} matching line(s) is ruled out by the status "
            "of its note or by a replacement." if ruled_out else
            "A complete scan of what this reader may see found no matching line.")}
        return answer
    first = kept[0][1]
    # The lines that `find` puts ahead of this one, each with what ruled it out of that
    # place. One that still matches without its retired alias stays a candidate behind.
    if move:
        passed = [move]
        origin = move["evidence"][0]
        subject = "The current replacement of a" if first.get("replaces") else "A"
        words = [f"{subject} stated [{origin['category']}] on line {origin['loc']['lines'][0]} "
                 f"takes priority over the [{move['category']}] on line {move['loc']['lines'][0]}."]
    else:
        why = {location(c["loc"]): c["ruled_out"] for c in ruled_out}
        passed = []
        for _, candidate, _ in plain:
            if candidate["loc"] == first["loc"]:
                break
            cause = why.get(location(candidate["loc"])) or lost_alias(candidate) or {"by": "project"}
            passed.append({"loc": candidate["loc"], "by": cause["by"]})
        words = ["It is the first candidate of the scan." if not passed else
                 f"It stands first because {len(passed)} line(s) ahead of it are ruled out of that "
                 f"place ({', '.join(sorted({x['by'] for x in passed}))})."]
    words += ["Nothing visible speaks against it." if not found else
              "Doubt: " + "; ".join(doubt["why"] for doubt in found) + "."]
    answer["first"] = first
    answer["first_choice"] = {"reason": "moved_up" if passed else "kept",
                              "doubtful": bool(found), "doubts": found,
                              "passed_over": passed[:5], "explanation": " ".join(words)}
    if named:
        answer["first_choice"]["named_project"] = str(named)
    return answer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="caller", required=True)
    parser.add_argument("--for", dest="principal", action="append", default=[])
    parser.add_argument("--project", help="narrow to this vault-relative directory")
    parser.add_argument("--decide", action="store_true",
                        help="check the candidates' notes and explain the first choice or abstention")
    parser.add_argument("query")
    args = parser.parse_args()
    flags = ["--as", args.caller] + [x for who in args.principal for x in ("--for", who)]
    try:
        with session(args.binary, args.root, flags) as server:
            method = decide if args.decide else find
            answer = method(Search(server, args.project), args.query)
    except Incomplete as missing:
        parser.error(f"incomplete search, which is not a negative result ({missing}): "
                     "narrow the project or query and retry")
    except (OSError, RuntimeError, KeyError, ValueError):
        parser.error("incomplete search or invalid query, narrow the project or query and retry")
    print(json.dumps(answer, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
