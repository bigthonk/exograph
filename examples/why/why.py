"""Inspect a decision or compare two positions through Exograph's read and links tools."""

import argparse
from contextlib import contextmanager
from dataclasses import dataclass, field
from difflib import SequenceMatcher
import hashlib
from io import StringIO
import json
from pathlib import Path
import re
import sys
from urllib.parse import quote as percent_encode, unquote

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "eval"))
import mcp  # noqa: E402

MAX_PAGES = 20  # per tool
READ_LINES = 100
LINK_LIMIT = 50
MAX_ITEMS = 20
MAX_DIFF_LINES = 20


@contextmanager
def connect(binary, root, caller):
    server = mcp.Server(binary, root, caller)
    try:
        server.handshake(client="exograph-why")
        yield server
    finally:
        server.close()
        server.proc.stdout.close()


class CannotInspect(Exception):
    """No unique, complete report can be made."""


def was_cut(value):
    # Contract §3.2 allows a cut on a nested object, too.
    if isinstance(value, dict):
        return value.get("cut") is True or any(map(was_cut, value.values()))
    if isinstance(value, list):
        return any(map(was_cut, value))
    return False


def page(server, tool, args):
    ok, body, _ = server.call(tool, args)
    if not ok:
        if tool == "read" and "lines" not in args:
            raise CannotInspect("Unavailable. Cannot read this note.")
        raise CannotInspect(f"Incomplete. {tool} failed. Retry the inspection.")
    if was_cut(body):
        raise CannotInspect(f"Incomplete. The server cut the {tool} response.")
    flag, token = ("truncated", "next") if tool == "read" else ("more", "cursor")
    if body[flag] != (token in body):
        raise CannotInspect(f"Incomplete. Inconsistent {tool} pagination.")
    return body


def observation(server, target, line_id):
    """Scan to the end even after a match. Identical lines share an ID (§4.4)."""
    args = {**target, "verbosity": "detailed", "max_lines": READ_LINES}
    match = None
    checksum = None
    for _ in range(MAX_PAGES):
        body = page(server, "read", args)
        loc = body["loc"]
        if any(loc[k] != v for k, v in target.items()):
            raise CannotInspect("Unavailable. The returned path differs from the request.")
        if checksum is not None and checksum != loc["checksum"]:
            raise CannotInspect("Incomplete. The note changed between reads.")
        checksum = loc["checksum"]
        text = body["text"].removesuffix("\n").split("\n")
        first, last = loc.get("lines", [1, len(text)])
        start, end = args.get("lines", [1, None])
        if (first != start or last != first + len(text) - 1
                or (end is not None and not body["truncated"] and last != end)):
            raise CannotInspect("Incomplete. The returned span skips or repeats lines.")
        if "lines" not in body:
            raise CannotInspect("Incomplete. Detailed observation data unavailable.")
        for obs in body["lines"]:
            at = obs["loc"]
            if at["line_id"] != line_id:
                continue
            if match is not None:
                raise CannotInspect("Duplicate ID. Several lines match. No write selected.")
            number = at["lines"][0]
            if (at != {**target, "checksum": checksum, "lines": [number, number],
                       "line_id": line_id} or not 0 <= number - first < len(text)):
                raise CannotInspect("Incomplete. Observation and note locations disagree.")
            quote = text[number - first].removesuffix("\r")
            raw = quote.lstrip().removeprefix("- ").rstrip()
            if hashlib.sha256(raw.encode()).hexdigest()[:12] != line_id:
                raise CannotInspect("Incomplete. Observation and note text disagree.")
            match = obs, quote
        if not body["truncated"]:
            if match is None:
                raise CannotInspect("Unavailable. No observation has this ID in this note.")
            return match
        remaining = body.get("next")
        if (not remaining or remaining[0] != last + 1 or remaining[1] <= last
                or (end is not None and remaining[1] != end)):
            raise CannotInspect("Incomplete. Missing or inconsistent next span.")
        args["lines"] = remaining
    raise CannotInspect("Incomplete. Reached the read page limit.")


def edges(server, obs, incoming=False):
    """Budget incoming pointers separately from the original outgoing links."""
    loc = obs["loc"]
    by = {key: obs["author"][key] for key in ("actor", "kind")}
    args = {key: loc[key] for key in ("vault", "note", "line_id")}
    args.update(direction="in" if incoming else "out", depth=1,
                kind=["relation"] if incoming else ["relation", "evidence"], limit=LINK_LIMIT)
    cursors = set()
    for _ in range(MAX_PAGES):
        body = page(server, "links", args)
        for edge in body["edges"]:
            if (edge["to" if incoming else "from"] != loc or edge["depth"] != 1
                    or edge["kind"] not in args["kind"] or (not incoming and edge.get("by") != by)):
                raise CannotInspect("Incomplete. Links do not match the complete observation.")
            yield edge
        if not body["more"]:
            return
        if not body.get("cursor") or body["cursor"] in cursors:
            raise CannotInspect("Incomplete. Missing or repeated links cursor.")
        cursors.add(body["cursor"])
        args["cursor"] = body["cursor"]
    raise CannotInspect("Incomplete. Reached the links page limit.")


def links(server, obs):
    """Keep historical checksums separate from current citation targets."""
    sources, served, mentions = [], [], []
    for edge in edges(server, obs):
        if edge["kind"] == "evidence":
            served.append(edge["to"])
        elif edge["name"] == "src":
            sources.append(edge["to"])
        elif edge["name"] == "mentions" and "line_id" in edge["to"]:
            mentions.append((edge["to"], False))
    return sources, served, mentions


def encode(part, symbol=False):
    """Contract §4.3 and exo_vault/anchor.rs use UTF-8 percent escapes."""
    out = []
    for char in part:
        if char.isspace() or char == "%" or (char == "#" and not symbol):
            out.append(percent_encode(char))
        else:
            out.append(char)
    # Disambiguate symbols named like line spans before the parser sees them.
    if symbol and re.fullmatch(r"L[0-9]+(-L[0-9]+)?", part):
        out[0] = "%4C"
    return "".join(out)


def printable_anchor(anchor):
    # Preserve existing escapes. A copied anchor must decode to the same path.
    return "".join(c if c.isprintable() else percent_encode(c) for c in anchor)


def note_path(vault, note):
    # Quote literal escapes as well as controls so distinct paths stay distinct.
    if not note.isprintable() or "\\" in note or '"' in note:
        note = json.dumps(note, ensure_ascii=True)
    return f"{vault}:{note}"


def marker(at):
    if not at:
        return ""
    return (" " if at.startswith("p.") else " @") + at


def code_target(loc):
    place = "code://" + encode(loc["repo"])
    if "path" in loc:
        place += "/" + encode(loc["path"])
    if loc.get("symbol"):
        place += "#" + encode(loc["symbol"], symbol=True)
    elif "lines" in loc:
        first, last = loc["lines"]
        place += f"#L{first}" if first == last else f"#L{first}-L{last}"
    return printable_anchor(place)


def location(loc):
    if "note" in loc:
        path = note_path(loc["vault"], loc["note"])
        if "line_id" in loc:
            path += f"#^{loc['line_id']} (line {loc['lines'][0]})"
        return f"{path}  {loc['checksum']}"
    if "commit" not in loc:
        return "Repository  " + loc["repo"]
    return code_target(loc) + "@" + loc["commit"]


def observation_rows(obs, quote):
    author = obs["author"]
    return [
        location(obs["loc"]), quote,
        f"Author  {author['actor']} ({author['kind']}, {author['origin']}, "
        f"{author['identity_trust']} identity, id {author['id']})",
        "Acting chain  " + (" > ".join(author["chain"]) or "unknown"),
        "Observation date  " + obs.get("date", "unknown"),
        "Written  " + obs.get("written", "unknown"),
        "Provenance  " + (obs["provenance"] or "unknown"),
    ]


def sections(obs, quote, sources, served):
    yield "Observation", observation_rows(obs, quote)
    citations = []
    for source in obs["sources"]:
        at = marker(source.get("at", ""))
        state = "" if source["resolved"] else " (unresolved)"
        citations.append(f"src  {source['target']}{at}{state}")
    for anchor in obs["anchors"]:
        citations.append(f"{printable_anchor(anchor['anchor'])} "
                         f"(drift {anchor['drift']}, basis {anchor['basis']})")
    if "unsourced" in obs:
        citations.append("Marked unsourced  " + obs["unsourced"])
    resolved = {s["target"] for s in obs["sources"] if s["resolved"]}
    current = {(s["vault"], s["note"]): s["checksum"] for s in sources}
    if len(current) > len(resolved) or (resolved and not current):
        raise CannotInspect("Incomplete. Source resolution changed between read and links.")
    if len(current) < len(resolved):
        citations.append("Fewer targets than resolved titles. Titles may share a target "
                         "or a target may have become unavailable.")
    citations.extend("Current target  " + location(s) for s in sources)
    yield "Explicit citations", citations or ["None recorded."]
    yield "Superseded by", [location(s) for s in obs.get("superseded_by", [])] or ["None returned."]

    items = []
    for item in served:
        row = location(item)
        if "note" in item:
            now = current.get((item["vault"], item["note"]))
            if now is not None and now != item["checksum"]:
                row += " (source changed since this version)"
        items.append(row)
    yield "Served to the writer’s session", [
        "These locations do not establish what the writer used.",
        *(items or ["Unknown. No locations returned."]),
    ]


def rationale(server, obs, mentions):
    """Only an incoming reason explains this line in the decision-record convention."""
    stated = False
    incomplete = False
    try:
        mentions = mentions + [(edge["from"], True) for edge in edges(server, obs, incoming=True)
                               if edge["name"] == "mentions" and "line_id" in edge["from"]]
    except CannotInspect:
        incomplete = True
    if len(mentions) > MAX_ITEMS:
        yield "Further linked lines not inspected. Rationale may be incomplete."
    if obs["category"] == "rejected":
        yield "Explicit rejection on the selected line."
    for loc, incoming in mentions[:MAX_ITEMS]:
        try:
            other, quote = observation(server, {"vault": loc["vault"], "note": loc["note"]},
                                       loc["line_id"])
        except CannotInspect:
            incomplete = True
            continue
        if other["loc"] != loc:
            incomplete = True
            continue
        if other["category"] == "rejected":
            label = "Explicit rejection"
        elif incoming and other["category"] == "reason":
            provenance = other["provenance"]
            if provenance == "stated":
                label = "Stated reason (unverified)"
                stated = True
            else:
                label = f"Guess ({provenance or 'unknown'})"
        else:
            continue
        yield f"{label}  {location(loc)}"
        yield quote
        for replacement in other.get("superseded_by", []):
            yield "Replaced by  " + location(replacement)
    if incomplete:
        yield "Some linked lines unavailable. Rationale may be incomplete."
    if not stated:
        yield "No stated reason returned via direct pointers. Check the original wording."


def version(server, **target):
    """A missing side is never an empty file. Never echo errors or partial text."""
    ok, body, _ = server.call("read", dict(target, max_lines=2000))
    if not ok:
        return None
    # A whole commit needs only its location. Its first-parent patch can be cut.
    if "anchor" in target and set(body["loc"]) == {"repo", "commit"}:
        return {"loc": body["loc"]}
    if was_cut(body) or body["truncated"] or "next" in body:
        return None
    return body


def note_version(server, vault, note):
    body = version(server, vault=vault, note=note)
    if body:
        checksum = "sha256:" + hashlib.sha256(body["text"].encode()).hexdigest()
        if body["loc"] == dict(vault=vault, note=note, checksum=checksum):
            return body
    return None


def code_version(server, anchor):
    target, _, commit = anchor.removeprefix("code://").rpartition("@")
    if not target or not re.fullmatch(r"[a-f0-9]{7,64}", commit):
        return None
    body = version(server, anchor=anchor)
    if not body:
        return None
    loc = body["loc"]
    path, _, fragment = target.partition("#")
    if (not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", loc.get("commit", ""))
            or not loc["commit"].startswith(commit)):
        return None
    if "path" not in loc:
        return body if unquote(target) == loc["repo"] else None
    if unquote(path) != loc["repo"] + "/" + loc["path"]:
        return None
    span = re.fullmatch(r"L([0-9]+)(?:-L([0-9]+))?", fragment)
    if span:
        first, last = int(span[1]), int(span[2] or span[1])
        if loc.get("lines") != [first, last] or "symbol" in loc:
            return None
    elif fragment:
        if loc.get("symbol") != unquote(fragment) or "lines" not in loc:
            return None
    elif "lines" in loc or "symbol" in loc:
        return None
    if "lines" in loc:
        first, last = loc["lines"]
        if first < 1 or last - first + 1 != len(lines(body)):
            return None
    return body


def lines(body):
    # Match read's LF line numbering, retaining CR and final newline differences.
    return StringIO(body["text"]).readlines()


def excerpt(prefix, body, index, line):
    number = body["loc"].get("lines", [1])[0] + index
    suffix = "" if line.endswith("\n") else " [no final newline]"
    text = line.removesuffix("\n")
    if len(text) > 240:
        text = text[:240] + " [shortened]"
    return f"{prefix} L{number} {text}{suffix}"


def changes(before, after):
    """Show only changed lines, with physical numbers even when a symbol moved."""
    if before["text"] == after["text"]:
        yield "Unchanged text."
        return
    old, new = lines(before), lines(after)
    count = 0
    for op, i, j, k, end in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        for sign, body, text, start, stop in (("-", before, old, i, j), ("+", after, new, k, end)):
            for index in range(start, stop):
                if count == MAX_DIFF_LINES:
                    yield "Diff shortened."
                    return
                yield excerpt(sign, body, index, text[index])
                count += 1


def compare_code(server, pin):
    anchor = pin["anchor"]
    before = code_version(server, anchor)
    if not before:
        yield "Then (cited)  " + printable_anchor(anchor)
        yield "Pinned text unavailable. No comparison."
        return
    yield "Then (cited)  " + location(before["loc"])
    head = pin.get("head")
    if "path" not in before["loc"]:
        # read of a commit gives its first-parent diff, not the tree compared by drift.
        yield "Whole commit. Tree drift " + pin["drift"] + " at " + (head or "unknown head")
        yield "No file span to compare."
        return
    if not head or pin["drift"] in ("gone", "unresolved"):
        yield "Current target unavailable. No successor assumed."
        if head:
            yield "Indexed head  " + head
        text = lines(before)
        for index, line in enumerate(text[:MAX_DIFF_LINES]):
            yield excerpt("Then", before, index, line)
        if len(text) > MAX_DIFF_LINES:
            yield "Excerpt shortened."
        return
    current = anchor.rsplit("@", 1)[0] + "@" + head
    after = code_version(server, current)
    if not after or any(before["loc"][k] != after["loc"].get(k) for k in ("repo", "path")):
        yield "Current target unavailable. No comparison."
        return
    yield "Now  " + location(after["loc"])
    yield from changes(before, after)


def comparison(server, obs, sources, served, revisions):
    yield "A src citation does not pin a revision. Served versions do not prove use."
    copies = {}
    for note in revisions[:MAX_ITEMS]:
        copy = note_version(server, obs["loc"]["vault"], note)
        if copy:
            copies[copy["loc"]["checksum"]] = copy
    for source in sources[:MAX_ITEMS]:
        vault, note = source["vault"], source["note"]
        versions = [s for s in served if (s.get("vault"), s.get("note")) == (vault, note)]
        yield "Now  " + location(source)
        if not versions:
            yield "No served version returned for this target. History unknown."
            continue
        after = note_version(server, vault, note)
        if not after or after["loc"] != source:
            yield "Current text unavailable or changed during inspection. No comparison."
            continue
        for version in versions[:MAX_ITEMS]:
            yield "Then (served)  " + location(version)
            if version["checksum"] == source["checksum"]:
                yield "Unchanged text."
            elif version["checksum"] in copies:
                before = copies[version["checksum"]]
                yield "Copy  " + location(before["loc"])
                yield from changes(before, after)
            else:
                yield "Historical text unavailable. Checksums differ."
        if len(versions) > MAX_ITEMS:
            yield "Further served versions not compared."
    if any(not s["resolved"] for s in obs["sources"]):
        yield "Unresolved citation. Current target unavailable."
    for pin in obs["anchors"][:MAX_ITEMS]:
        yield from compare_code(server, pin)
    if max(len(sources), len(obs["anchors"])) > MAX_ITEMS:
        yield "Further citations not compared."
    if not obs["sources"] and not obs["anchors"]:
        yield "No source or code citation recorded. History unknown."


@dataclass
class Position:
    rows: list = field(default_factory=list)
    quote: str = ""
    reasons: set = field(default_factory=set)
    # A code target maps commits to reads. A note target maps each role
    # (position or reason) to the distinct checksum sets seen per write.
    premises: dict = field(default_factory=dict)
    missing_versions: set = field(default_factory=set)
    incomplete: bool = False
    remaining: int = MAX_ITEMS

    def gap(self, message):
        self.rows.append(message)
        self.incomplete = True


def collect_premises(server, position, obs, role):
    """Keep each write's served versions with its own citations, including on reasons."""
    pins = obs["anchors"][:position.remaining]
    position.remaining -= len(pins)
    citations = obs["sources"][:position.remaining]
    position.remaining -= len(citations)
    if len(pins) < len(obs["anchors"]) or len(citations) < len(obs["sources"]):
        position.gap("Further citations unknown. Inspection limit reached.")
    for pin in pins:
        body = code_version(server, pin["anchor"])
        if not body:
            position.gap("Pinned revision unknown  " + printable_anchor(pin["anchor"]))
            continue
        loc = body["loc"]
        key = ("code", code_target(loc))
        position.premises.setdefault(key, {})[loc["commit"]] = body
        position.rows.append("Cited  " + location(loc))
    if not citations:
        return
    try:
        sources, served, _ = links(server, obs)
    except CannotInspect:
        position.gap("Source links unknown.")
        return
    vault = obs["loc"]["vault"]
    # src edges carry no title and need not follow citation order. Resolve each
    # title independently and insist on the same target from both tools.
    for source in citations:
        body = version(server, vault=vault, note=source["target"]) if source["resolved"] else None
        if not body or body["loc"] not in sources or body["loc"]["vault"] != vault:
            position.gap("Source target unknown  " + source["target"])
            continue
        note = body["loc"]["note"]
        key = ("note", vault, note, source.get("at", ""))
        histories = position.premises.setdefault(key, {})
        seen = sorted({s["checksum"] for s in served
                       if (s.get("vault"), s.get("note")) == (vault, note)})
        position.rows.append("Cited  " + premise_name(key))
        if not seen:
            position.rows.append("Served revision unknown.")
            position.missing_versions.add(key)
        else:
            histories.setdefault(role, set()).add(tuple(seen[:MAX_ITEMS]))
        for checksum in seen[:MAX_ITEMS]:
            position.rows.append("Served  " + checksum)
        if len(seen) > MAX_ITEMS:
            position.gap("Further served revisions unknown. Inspection limit reached.")


def position_at(server, ref):
    vault, note, line_id = ref
    position = Position()
    try:
        obs, quote = observation(server, dict(vault=vault, note=note), line_id)
    except CannotInspect:
        position.gap("Position unknown. No complete, unique observation available.")
        return position
    position.quote = quote
    position.rows.extend(observation_rows(obs, quote))
    position.rows.extend("Replaced by  " + location(s) for s in obs.get("superseded_by", []))
    collect_premises(server, position, obs, "position")
    try:
        incoming = [edge["from"] for edge in edges(server, obs, incoming=True)
                    if edge["name"] == "mentions" and "line_id" in edge["from"]]
    except CannotInspect:
        position.gap("Linked reasons unknown.")
        return position
    if len(incoming) > MAX_ITEMS:
        position.gap("Further linked lines unknown. Inspection limit reached.")
    for loc in sorted(incoming, key=location)[:MAX_ITEMS]:
        try:
            if loc["vault"] != vault:
                raise CannotInspect("Pointer outside this vault.")
            target = dict(vault=loc["vault"], note=loc["note"])
            reason, quote = observation(server, target, loc["line_id"])
            if reason["loc"] != loc:
                raise CannotInspect("Changed pointer.")
        except CannotInspect:
            position.gap("Linked line unknown.")
            continue
        if reason["category"] != "reason":
            continue
        provenance = reason["provenance"]
        label = "Stated reason (unverified)" if provenance == "stated" else (
            f"Guess ({provenance or 'unknown'})")
        position.rows.extend([label + "  " + location(loc), "By  " + reason["author"]["actor"],
                              quote])
        position.rows.extend("Replaced by  " + location(s) for s in reason.get("superseded_by", []))
        if provenance == "stated":
            position.reasons.add(quote)
            collect_premises(server, position, reason, "reason")
    if not position.reasons:
        position.rows.append("No direct stated reason returned. Motive unknown.")
    return position


def premise_name(key):
    if key[0] == "code":
        return key[1]
    _, vault, note, at = key
    return note_path(vault, note) + marker(at)


def compare_served(rows, name, left, right, incomplete):
    """Match like roles first. Never add a reason's history to a position's."""
    pairs = [(role, role) for role in sorted(left.keys() & right.keys())]
    if not pairs and left and right:
        # Only two roles, so disjoint nonempty sides have exactly one each.
        pairs = [(next(iter(left)), next(iter(right)))]
    different = False
    for a, b in pairs:
        common = set().union(*left[a]) & set().union(*right[b])
        for revision in sorted(common):
            rows.append(f"Shared served revision  {name}  {revision} (A {a}, B {b})")
        if left[a] == right[b]:
            continue
        if incomplete:
            rows.append("Revision comparison unknown  " + name)
            continue
        different = True
        rows.append("Different served revisions  " + name)
        for side, role, histories in (("A", a, left[a]), ("B", b, right[b])):
            for history in sorted(histories):
                rows.append(f"{side} {role}  " + ", ".join(history))
    return different


def align(a, b):
    """Compare sets, never pairing revisions according to link order or recency."""
    rows = ["Only visible citations are compared. Shared evidence does not imply agreement.",
            "A src citation pins no revision. Served locations do not prove use."]
    first = None
    incomplete = a.incomplete or b.incomplete
    missing = a.missing_versions | b.missing_versions
    for key in sorted(a.premises.keys() | b.premises.keys()):
        name = premise_name(key)
        left, right = a.premises.get(key), b.premises.get(key)
        if left is None or right is None:
            side = "A" if left is not None else "B"
            if incomplete:
                rows.append(f"Visible in {side}, uniqueness unknown  {name}")
            else:
                rows.append(f"Unique to {side}  {name}")
                first = first or name
            continue
        if key[0] == "note":
            if key in missing:
                rows.append("Shared citation, served revision unknown  " + name)
            if compare_served(rows, name, left, right, incomplete):
                first = first or name
            continue
        for revision in sorted(left.keys() & right.keys()):
            rows.append("Shared revision  " + name + "@" + revision)
        if incomplete and left.keys() != right.keys():
            rows.append("Revision comparison unknown  " + name)
        elif left.keys() != right.keys():
            first = first or name
            rows.append("Changed revisions  " + name)
            for side, versions in (("A", left), ("B", right)):
                rows.append(side + "  " + ", ".join(sorted(versions)))
            if len(left) == len(right) == 1:
                before, after = next(iter(left.values())), next(iter(right.values()))
                if "path" in before["loc"]:
                    rows.append("Pinned lines (- A, + B)")
                    rows.extend(changes(before, after))
    if incomplete or missing:
        rows.append("Incomplete comparison. Other premises or revisions remain unknown.")
    elif not first:
        if bool(a.reasons) != bool(b.reasons):
            first = "Stated reason returned only for " + ("A." if a.reasons else "B.")
        elif a.reasons != b.reasons:
            first = "The stated reason records differ."
        elif a.quote != b.quote:
            first = "The position lines differ."
        else:
            first = "None found in the visible records."
    rows.append("First visible divergence  " + (first or "Unknown."))
    return rows


def compare(server, first, second, markdown=False):
    if first == second:
        raise CannotInspect("Choose two distinct observations.")
    a, b = [position_at(server, ref) for ref in sorted([first, second])]
    return render([("Position A", a.rows), ("Position B", b.rows),
                   ("Recorded premises", align(a, b))], markdown)


def printable(row):
    # Keep note content on one line, including terminal controls and bidi overrides.
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in row)


def inspect(server, vault, note, line_id, markdown=False, then_and_now=False, revisions=()):
    obs, quote = observation(server, {"vault": vault, "note": note}, line_id)
    sources, served, mentions = links(server, obs)
    parts = list(sections(obs, quote, sources, served))
    if then_and_now:
        parts.append(("Linked reasons and rejections", rationale(server, obs, mentions)))
        parts.append(("Then and now", comparison(server, obs, sources, served, revisions)))
    return render(parts, markdown)


def render(parts, markdown):
    report = []
    for title, rows in parts:
        # Indented code blocks keep Markdown and HTML in note text inert.
        heading = "## " + title + "\n" if markdown else title
        indent = "    " if markdown else "  "
        report.append("\n".join([heading] + [indent + printable(row) for row in rows]))
    return "\n\n".join(report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="parents", action="append", default=[])
    parser.add_argument("--vault", required=True)
    parser.add_argument("--note", required=True, help="exact vault-relative path with .md")
    parser.add_argument("--line-id", required=True)
    parser.add_argument("--markdown", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--then-and-now", action="store_true",
                      help="compare served source versions and cited code with current targets")
    mode.add_argument("--compare", nargs=3, metavar=("VAULT", "NOTE", "LINE_ID"),
                      help="compare with a second observation at recorded revisions")
    parser.add_argument("--revision", action="append", default=[], metavar="NOTE",
                        help="exact path of a saved source copy in this vault (repeatable)")
    args = parser.parse_args()
    if args.revision and (not args.then_and_now or len(args.revision) > MAX_ITEMS):
        parser.error(f"use up to {MAX_ITEMS} --revision paths with --then-and-now")
    caller = ["--as", args.actor] + [x for p in args.parents for x in ("--for", p)]
    try:
        with connect(args.binary, args.root, caller) as server:
            if args.compare:
                print(compare(server, (args.vault, args.note, args.line_id), tuple(args.compare),
                              args.markdown))
            else:
                print(inspect(server, args.vault, args.note, args.line_id, args.markdown,
                              args.then_and_now, args.revision))
        return 0
    except CannotInspect as error:
        print(error, file=sys.stderr)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, IndexError):
        print("Unavailable. Check the server, root, caller and tool version.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
