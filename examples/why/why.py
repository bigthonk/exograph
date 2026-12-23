"""Inspect one observation through Exograph's read and links tools."""

import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import sys
from urllib.parse import quote as percent_encode

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "eval"))
import mcp  # noqa: E402

MAX_PAGES = 20  # per tool
READ_LINES = 100
LINK_LIMIT = 50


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


def links(server, obs):
    """Keep historical checksums separate from current citation targets."""
    loc = obs["loc"]
    by = {key: obs["author"][key] for key in ("actor", "kind")}
    args = {key: loc[key] for key in ("vault", "note", "line_id")}
    args.update(direction="out", depth=1, kind=["relation", "evidence"], limit=LINK_LIMIT)
    sources = []
    served = []
    cursors = set()
    for _ in range(MAX_PAGES):
        body = page(server, "links", args)
        for edge in body["edges"]:
            if (edge["from"] != loc or edge.get("by") != by or edge["depth"] != 1
                    or edge["kind"] not in args["kind"]):
                raise CannotInspect("Incomplete. Links do not match the complete observation.")
            if edge["kind"] == "evidence":
                served.append(edge["to"])
            elif edge["name"] == "src":
                sources.append(edge["to"])
        if not body["more"]:
            return sources, served
        if not body.get("cursor") or body["cursor"] in cursors:
            raise CannotInspect("Incomplete. Missing or repeated links cursor.")
        cursors.add(body["cursor"])
        args["cursor"] = body["cursor"]
    raise CannotInspect("Incomplete. Reached the links page limit.")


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


def location(loc):
    if "note" in loc:
        note = loc["note"]
        # Quote literal escapes as well as controls so distinct paths stay distinct.
        if not note.isprintable() or "\\" in note or '"' in note:
            note = json.dumps(note, ensure_ascii=True)
        path = f"{loc['vault']}:{note}"
        if "line_id" in loc:
            path += f"#^{loc['line_id']} (line {loc['lines'][0]})"
        return f"{path}  {loc['checksum']}"
    if "commit" not in loc:
        return "Repository  " + loc["repo"]
    place = "code://" + encode(loc["repo"])
    if "path" in loc:
        place += "/" + encode(loc["path"])
    if loc.get("symbol"):
        place += "#" + encode(loc["symbol"], symbol=True)
    elif "lines" in loc:
        first, last = loc["lines"]
        place += f"#L{first}" if first == last else f"#L{first}-L{last}"
    return printable_anchor(place + "@" + loc["commit"])


def sections(obs, quote, sources, served):
    author = obs["author"]
    yield "Observation", [
        location(obs["loc"]), quote,
        f"Author  {author['actor']} ({author['kind']}, {author['origin']}, "
        f"{author['identity_trust']} identity, id {author['id']})",
        "Acting chain  " + (" > ".join(author["chain"]) or "unknown"),
        "Observation date  " + obs.get("date", "unknown"),
        "Written  " + obs.get("written", "unknown"),
        "Provenance  " + (obs["provenance"] or "unknown"),
    ]

    citations = []
    for source in obs["sources"]:
        at = source.get("at", "")
        if at:
            at = (" " if at.startswith("p.") else " @") + at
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


def printable(row):
    # Keep note content on one line, including terminal controls and bidi overrides.
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in row)


def inspect(server, vault, note, line_id, markdown=False):
    obs, quote = observation(server, {"vault": vault, "note": note}, line_id)
    sources, served = links(server, obs)
    report = []
    for title, rows in sections(obs, quote, sources, served):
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
    args = parser.parse_args()
    caller = ["--as", args.actor] + [x for p in args.parents for x in ("--for", p)]
    try:
        with connect(args.binary, args.root, caller) as server:
            print(inspect(server, args.vault, args.note, args.line_id, args.markdown))
        return 0
    except CannotInspect as error:
        print(error, file=sys.stderr)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, IndexError):
        print("Unavailable. Check the server, root, caller and tool version.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
