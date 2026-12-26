"""List a page of decisions whose code anchors need a human review."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

import moves

BINARY = Path(__file__).resolve().parents[2] / "rattle/rust/target/debug/exograph"
GROUP = {"changed": "changed", "gone": "missing", "unresolved": "unresolved"}
MAX_ANCHORS = 50
MAX_LINES = 40


def call(args, tool, **params):
    result = subprocess.run(
        [args.binary, "call", "--root", args.root, "--as", args.identity,
         tool, json.dumps(params)], capture_output=True, encoding="utf-8")
    if not result.stdout:
        raise RuntimeError(result.stderr.strip() or f"{tool} returned no answer")
    answer = json.loads(result.stdout)
    if result.returncode and "error" not in answer:
        raise RuntimeError(result.stderr.strip() or f"{tool} failed")
    return answer


def was_cut(value):
    # The response cap can cut a nested list (even the anchors on one line).
    if isinstance(value, dict):
        return value.get("cut") is True or any(was_cut(v) for v in value.values())
    if isinstance(value, list):
        return any(was_cut(v) for v in value)
    return False


def review(args):
    query = dict(query="code://", mode="literal", scope=["notes"], kind=["decision"],
                 verbosity="detailed", limit=args.limit)
    if args.vault:
        query["vault"] = [args.vault]
    if args.path:
        query["path"] = args.path
    if args.cursor:
        query["cursor"] = args.cursor
    page = call(args, "search", **query)
    if "error" in page:
        raise RuntimeError(page["error"]["message"])

    reasons = set()
    if args.cursor:
        reasons.add("earlier pages omitted")
    if page["more"]:
        reasons.add("more decisions to scan")
    for key in ("partial", "skipped", "unindexed"):
        if page.get(key):
            reasons.add(f"search {key}")
    # A search cursor skips the entire page, including any omitted anchors.
    cursor = page.get("cursor")
    if was_cut(page):
        reasons.add("search cut, narrow the scope or reduce --limit")
        cursor = None

    def code(anchor, unresolved):
        result = call(args, "read", anchor=anchor, max_lines=MAX_LINES)
        if "error" in result:
            error = result["error"]["code"]
            if not unresolved or error not in ("not_found", "not_indexed"):
                reasons.add(f"code unavailable ({error})")
            return {"anchor": anchor, "error": error}
        if result.get("cut") or result["truncated"]:
            reasons.add("code excerpt shortened")
        return {"anchor": anchor, **result}

    groups = {name: [] for name in GROUP.values()}
    inspect = []
    count = 0
    for hit in page["hits"]:
        line = hit.get("line")
        if not line or line["category"] != "decision":
            reasons.add("missing decision detail")
            inspect.append(hit["loc"])
            cursor = None
            continue
        # A cut can leave only unchanged anchors, with no row to cite the note.
        omitted = was_cut(hit)
        for pin in line["anchors"]:
            state = pin["drift"]
            if state == "none":
                continue
            if count >= MAX_ANCHORS:
                reasons.add("anchor limit reached, narrow the scope or reduce --limit")
                omitted = True
                cursor = None
                break
            count += 1
            pinned = code(pin["anchor"], state == "unresolved")
            current = None
            if state != "gone" and pin.get("head"):
                # Preserve encoded paths, the exact fragment and any earlier '@'.
                at_head = pin["anchor"].rsplit("@", 1)[0] + "@" + pin["head"]
                current = code(at_head, state == "unresolved")
            groups[GROUP[state]].append({
                "decision": line["loc"], "text": hit["text"][0], "author": line["author"],
                "valid": line.get("valid"), "superseded_by": line.get("superseded_by", []),
                "pin": pin, "pinned": pinned, "current": current,
            })
        if omitted:
            inspect.append(hit["loc"])
    if cursor is None and page.get("cursor") and args.limit == 1:
        if args.allow_skip:
            cursor = page["cursor"]
            reasons.add("continuing skips omitted details of this decision")
        else:
            reasons.add("inspect the note, then retry with --allow-skip to skip omitted details")
    return {"incomplete": bool(reasons), "reasons": sorted(reasons),
            "more": page["more"], "cursor": cursor, "inspect": inspect, "groups": groups}


def location(loc):
    if "note" in loc:
        return f'{loc["vault"]}/{loc["note"]}:{loc["lines"][0]} #^{loc["line_id"]}'
    if "lines" in loc:
        first, last = loc["lines"]
        return f"lines {first}–{last}"
    return "whole file" if "path" in loc else "commit diff"


def display(value):
    # Distinguish literal escape sequences from escaped terminal controls.
    value = value.replace("\\", "\\\\")
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in value)


def show_code(label, result):
    if "error" in result:
        print(f'  {label}  unavailable ({result["error"]})')
        return
    print(f'  {label}  {location(result["loc"])}')
    start = result["loc"].get("lines", [1])[0]
    lines = result["text"].removesuffix("\n").split("\n") if result["text"] else []
    for number, line in enumerate(lines, start):
        print(f"    {number:4} | " + display(line))
    if result["truncated"] or result.get("cut"):
        print("    … excerpt shortened")
    elif result["text"] and not result["text"].endswith("\n"):
        print(r"    \ No newline at end of excerpt")


def show_moves(row):
    result = row["moves"]
    print(f'  {result["status"]} — {result["reason"]}')
    for candidate in result["candidates"]:
        old, new = row["pinned"]["loc"], candidate["loc"]
        print("    " + display(f'{old["path"]}@{old["commit"]} → '
                               f'{new["path"]}@{new["commit"]} ({location(new)})'))
        print("    " + candidate["reason"])
        for line in candidate["diff"]:
            print("    " + (line if line == moves.NO_NEWLINE else display(line)))
        if candidate["shortened"]:
            print("    … diff shortened")


def show(report):
    if report["incomplete"]:
        print("INCOMPLETE — " + ", ".join(report["reasons"]))
    for loc in report["inspect"]:
        print("Inspect " + display(location(loc)) + " directly")
    print("Review prompts only. Drift alone cannot invalidate a decision.")
    for name, rows in report["groups"].items():
        print(f"\n{name.upper()} ({len(rows)})")
        for row in rows:
            pin = row["pin"]
            print(display(f'{location(row["decision"])} by {row["author"]["actor"]}'))
            print("  " + display(row["text"]))
            print(f'  {pin["drift"]} ({pin["basis"]})  ' + display(pin["anchor"]))
            show_code("pinned", row["pinned"])
            if row["current"]:
                print("  " + display(row["current"]["anchor"]))
                show_code("current", row["current"])
            elif pin["drift"] == "gone":
                print(f'  missing at {pin["head"]}, possible rename or removal')
            else:
                print("  head unavailable for comparison")
            if "moves" in row:
                show_moves(row)
            for loc in row["superseded_by"]:
                print("  superseded by " + display(location(loc)))
    if report["cursor"]:
        print("\nKeep the same scope, omit --allow-skip and use --cursor "
              + display(report["cursor"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default=BINARY)
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="identity", required=True)
    parser.add_argument("--vault", help="restrict the notes to this vault")
    parser.add_argument("--path", help="note path or glob within each vault")
    parser.add_argument("--limit", type=int, help="decision hits per page (1–50, default 20)")
    parser.add_argument("--cursor", help="resume a previous search")
    parser.add_argument("--allow-skip", action="store_true",
                        help="with --limit 1, allow advancing past an incomplete decision")
    parser.add_argument("--json", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--find-moves", action="store_true",
                      help="look for possible locations in indexed changes, without repinning")
    mode.add_argument("--recheck", metavar="FILE",
                      help="recheck one saved moves.proposal JSON object")
    args = parser.parse_args()
    for flag in ("vault", "path", "cursor", "root", "binary", "as", "recheck"):
        if getattr(args, "identity" if flag == "as" else flag) == "":
            parser.error(f"--{flag} cannot be empty")
    if args.recheck and (args.vault or args.path or args.cursor or args.allow_skip
                         or args.limit is not None):
        parser.error("--recheck takes its scope from the proposal")
    if args.limit is None:
        args.limit = 20
    if not 1 <= args.limit <= 50:
        parser.error("--limit must be between 1 and 50")
    if args.allow_skip and args.limit != 1:
        parser.error("--allow-skip requires --limit 1")
    try:
        args.binary = Path(args.binary).resolve()

        def invoke(tool, **params):
            return call(args, tool, **params)

        if args.recheck:
            proposal = json.loads(Path(args.recheck).read_text(encoding="utf-8"))
            result = moves.recheck(invoke, proposal)
            if args.json:
                print(json.dumps(result, indent=2))
            else:
                print(f'{result["status"]} — {result["reason"]}')
                if result["status"] == "confirmed":
                    loc = result["candidate"]
                    print(display(f'{loc["repo"]}/{loc["path"]}@{loc["commit"]} ({location(loc)})'))
            return
        report = review(args)
        if args.find_moves:
            find = moves.finder(invoke, propose=args.json)
            for group in report["groups"].values():
                for row in group:
                    row["moves"] = find(row)
    except (OSError, RuntimeError, ValueError) as error:
        parser.error(display(str(error)))
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        show(report)


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")
    main()
