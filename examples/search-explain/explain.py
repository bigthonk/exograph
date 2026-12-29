"""Explain a notes search against one line you can read in a local Exograph root."""

import argparse
from datetime import date
import json
from pathlib import Path
import re
import sys
from typing import NamedTuple

import filters
import snapshots

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "eval"))
import mcp  # noqa: E402

MAX_PAGES = 10
RETRY_PAGES = 2


class Unavailable(Exception):
    """No reliable comparison. Do not forward tool errors or candidate names."""


def was_cut(value):
    if isinstance(value, dict):
        return value.get("cut") or any(map(was_cut, value.values()))
    return isinstance(value, list) and any(map(was_cut, value))


def checked(server, tool, args):
    ok, body, _ = server.call(tool, args)
    if (not ok or not isinstance(body, dict)
            or any(body.get(k) for k in ("truncated", "partial", "unindexed", "skipped"))
            or was_cut(body) or mcp.check(tool, args, ok, body)):
        raise Unavailable
    return body


def read_line(server, ref):
    body = checked(server, "read", {**ref, "verbosity": "detailed"})
    # A path can resolve as a title. Only accept the exact requested location.
    if any(body["loc"].get(k) != v for k, v in ref.items()):
        raise Unavailable
    return body


class Scan(NamedTuple):
    rank: int | None
    page: int
    vaults: list
    fallback: bool
    hits: int
    more: bool


def locate(server, search, target, max_pages=MAX_PAGES, accepts=None):
    """Count actual hits (including titles) until the target or the end."""
    args = search.copy()
    rank = 0
    for page in range(1, max_pages + 1):
        body = checked(server, "search", args)
        if page == 1:
            vaults = body["vaults"]
            # A search held to known vaults stops at its first answer outside them.
            if accepts and not accepts(vaults):
                raise Unavailable
            fallback = body.get("match") == "partial"
        elif body["vaults"] != vaults or (body.get("match") == "partial") != fallback:
            raise Unavailable

        found = None
        for hit in body["hits"]:
            rank += 1
            if hit["scope"] != "notes":
                raise Unavailable
            loc = hit["loc"]
            if (loc["vault"], loc["note"]) != (target["vault"], target["note"]):
                continue
            if loc["checksum"] != target["checksum"]:
                raise Unavailable
            if loc.get("lines") == target["lines"]:
                found = rank
        if found or not body["more"] or page == max_pages:
            return Scan(found, page, vaults, fallback, rank, body["more"])
        args = dict(search, cursor=body["cursor"])


def refinements(server, search, body, vaults):
    """Try at most two short queries on the same connection, changing only query."""
    query = search["query"]
    words = " ".join(re.findall(r"\w+", query[:240])[:8])
    text = re.sub(r"^- \[[\w-]+\] (?:@effective:\d{4}-\d\d-\d\d )?", "",
                  body["text"][:240])
    opening = re.search(r"\w[\w-]*(?: \w[\w-]*){0,3}", text)
    seen = {query, ""}
    for candidate in (words, opening[0] if opening else ""):
        if candidate in seen:
            continue
        seen.add(candidate)
        retry = dict(search, query=candidate)
        scan = locate(server, retry, body["loc"], RETRY_PAGES)
        if scan.vaults != vaults:
            raise Unavailable
        result = "hit" if scan.rank else "miss"
        if scan.rank is None and scan.more:
            result = "unknown"
        yield "Tested " + json.dumps(dict(
            search=retry, result=result, rank=scan.rank, page=scan.page,
            hits_seen=scan.hits, ambiguous=scan.hits > 1 or scan.more,
            partial_match=scan.fallback))


def date_hint(body, day):
    valid = snapshots.validity(body)
    if not valid:
        return "This line has no recorded validity interval for the as_of filter."
    if day < valid["from"]:
        return f"The recorded interval starts on {valid['from']}, after the requested date."
    if "to" in valid and day >= valid["to"]:
        return f"This line stopped applying on {valid['to']}. The end date is exclusive."
    return "The requested date falls within the recorded validity interval."


def observe(server, search, ref, checksum):
    body = read_line(server, ref)
    if checksum is not None and body["loc"]["checksum"] != checksum:
        raise Unavailable
    return body, locate(server, search, body["loc"])


def snapshot_report(server, search, ref, args, flags):
    context = dict(root=str(Path(args.root).resolve()), caller=flags, ref=ref, query=args.query)
    before = snapshots.load(args.compare, context) if args.compare else None
    body, scan = observe(server, search, ref, args.checksum)
    if read_line(server, ref) != body:
        raise Unavailable
    if args.snapshot:
        now = snapshots.capture(search, body, scan)
        snapshots.save(args.snapshot, context, now)
        return now["observation"]
    return snapshots.compare(before, search, body, scan)


def filter_report(server, search, ref, selected, checksum=None):
    """Remove the selected filters in bounded trials for the same line. Saves nothing."""
    body = read_line(server, ref)
    if checksum is not None and body["loc"]["checksum"] != checksum:
        raise Unavailable
    # A read that describes another line is refused here, before any search.
    found = filters.evidence(search, body)
    scan = locate(server, search, body["loc"],
                  accepts=lambda vaults: filters.within(search, vaults))
    if read_line(server, ref) != body:
        raise Unavailable
    original = filters.observation(scan)
    in_vaults = ref["vault"] in scan.vaults
    trials = []
    for names in filters.steps(selected) if original["result"] == "miss" and in_vaults else []:
        if len(names) > 1 and not filters.together(trials):
            break
        # The caller and the vault filter never change, so the searched vaults must not.
        trial = locate(server, filters.without(search, names), body["loc"], filters.TRIAL_PAGES,
                       lambda vaults: vaults == scan.vaults)
        if read_line(server, ref) != body:
            raise Unavailable
        trials.append(dict(without=names, **filters.observation(trial), searches=trial.page))
    return filters.report(search, selected, found, original, in_vaults, trials,
                          filters.max_calls(selected, MAX_PAGES))


def explain(server, search, ref, *, refine=False, checksum=None):
    body, scan = observe(server, search, ref, checksum)
    if scan.rank is None and scan.more:
        raise Unavailable

    if scan.rank is None:
        report = ["Search did not return this line on any page."]
    else:
        report = [f"Search returned this line at rank {scan.rank} on page {scan.page}."]
        if scan.page > 1:
            report.append("The first page ended earlier. Follow the search cursor to see it.")
    if scan.fallback:
        report.append("Search returned partial matches. Clients requiring all words drop them.")
    if ref["vault"] not in scan.vaults:
        report.append("The reference is outside the searched vaults.")
    if snapshots.outside_path(ref["note"], search.get("path")):
        report.append("The reference is outside the search path.")
    if "as_of" in search:
        report.append(date_hint(body, search["as_of"]))
    elif body.get("superseded"):
        report.append("Search had no date filter. A replacement link alone does not hide a hit.")

    # These are observations about the visible line, not a reimplementation of search.
    text = body["text"].rstrip("\r\n")
    report.append("Line text " + json.dumps(text[:240]) + (" (excerpt)" if len(text) > 240 else ""))
    query = search["query"]
    if search["mode"] == "literal":
        if query.casefold() not in text.casefold():
            report.append("The literal phrase does not appear on this line ignoring case.")
    else:
        folded = text.casefold()
        missing = [word for word in query.split() if word.casefold() not in folded]
        if missing:
            report.append("Query terms absent as typed on this line (ignoring case) "
                          + json.dumps(missing))
            report.append("Words can also match across a note.")

    # Only send text from the line as a query with explicit opt-in.
    phrase = re.match(r"(?:- \[[\w-]+\] )?([\w-]+ [\w-]+)\b", text[:240])
    missed = scan.rank is None or scan.fallback
    if refine and missed:
        tested = list(refinements(server, search, body, scan.vaults))
        report.extend(tested or ["No distinct refinement available."])
    elif missed and phrase and "*" not in ref["note"] and "as_of" not in search:
        retry = dict(scope=["notes"], vault=[ref["vault"]], path=ref["note"],
                     mode="literal", query=phrase[1])
        report.append("Try this wording with search " + json.dumps(retry))
    report.append("Open this line with read " + json.dumps({**ref, "verbosity": "detailed"}))
    for entry in body.get("superseded", []):
        for loc in entry["by"]:
            other = {k: loc[k] for k in ("vault", "note", "lines")}
            report.append("Check the replacement and its dates with read "
                          + json.dumps({**other, "verbosity": "detailed"}))
    report.append("Search shows the order of hits. Its internal ranking reasons are unavailable.")
    if read_line(server, ref) != body:
        raise Unavailable
    return "\n".join(report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query")
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="chain", action="append", default=[], metavar="IDENTITY",
                        help="repeat for each earlier identity, in chain order")
    parser.add_argument("--vault", required=True, help="exact vault for read")
    parser.add_argument("--note", required=True, help="exact vault-relative path")
    parser.add_argument("--line", type=int, required=True, help="one-based line number")
    parser.add_argument("--checksum", help="require the cited note revision (sha256:...)")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--refine", action="store_true",
                        help="test up to two queries, including words from the readable line")
    action.add_argument("--snapshot", type=Path, metavar="FILE",
                        help="save private comparison metadata to a new file outside the root")
    action.add_argument("--compare", type=Path, metavar="FILE",
                        help="compare a saved snapshot with this search")
    action.add_argument("--isolate", action="append", choices=("as-of", "path"),
                        help="remove this search filter in a bounded trial; repeat for both")
    parser.add_argument("--mode", choices=("words", "literal"), default="words")
    parser.add_argument("--as-of", type=date.fromisoformat, metavar="YYYY-MM-DD")
    parser.add_argument("--search-vault", help="limit search to a vault or pattern")
    parser.add_argument("--path", help="limit search to a vault-relative path or directory")
    parser.add_argument("--limit", type=int, default=20, help="hits per page (1 to 200)")
    args = parser.parse_args()
    if not args.query.strip() or args.line < 1 or not 1 <= args.limit <= 200:
        parser.error("provide a query, a positive line number and a limit between 1 and 200")
    ref = dict(vault=args.vault, note=args.note, lines=[args.line, args.line])
    search = dict(scope=["notes"], query=args.query, mode=args.mode, limit=args.limit)
    if args.path is not None:
        if "*" in args.path or any(p in ("", ".", "..") for p in args.path.split("/")):
            parser.error("use a plain relative path without wildcards or a trailing slash")
        search["path"] = args.path
    if args.search_vault is not None:
        search["vault"] = [args.search_vault]
    if args.as_of:
        search["as_of"] = args.as_of.isoformat()
    isolate = args.isolate or []
    selected = [name for name in filters.NAMES if name.replace("_", "-") in isolate]
    if len(selected) != len(isolate) or any(name not in search for name in selected):
        parser.error("name each --isolate filter once and give its --as-of or --path value")
    flags = ["--as", args.actor]
    for identity in args.chain:
        flags.extend(["--for", identity])

    try:
        server = mcp.Server(args.binary, args.root, flags)
        try:
            server.handshake("search-explain", "1")
            if args.snapshot or args.compare:
                result = json.dumps(snapshot_report(server, search, ref, args, flags))
            elif selected:
                result = json.dumps(filter_report(server, search, ref, selected, args.checksum))
            else:
                result = explain(server, search, ref, refine=args.refine, checksum=args.checksum)
        finally:
            server.close()
            server.proc.stdout.close()
    except (Unavailable, OSError, RuntimeError, ValueError, KeyError, TypeError, IndexError):
        print("Comparison unavailable. Check the reference, caller, index and search limits.")
        return 1
    print(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
