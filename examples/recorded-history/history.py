#!/usr/bin/env python3
"""Compare recorded decisions or trace the first day that supports a line."""
import argparse
from datetime import date, timedelta
from functools import partial
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "current-answer"), str(HERE.parents[1] / "eval")]
import current_answer as resolver  # noqa: E402
import handoffs  # noqa: E402
from comparison import Choices, Steps, explain, uncertain  # noqa: E402
from snapshot import (Incomplete, ServerUnavailable, Unavailable, config, offline,  # noqa: E402
                      serving, snapshot)

GROUPS = ("current", "previous", "unconfirmed", "upcoming", "undated")


def day(text):
    if date.fromisoformat(text).isoformat() != text:
        raise ValueError("expected YYYY-MM-DD")
    return text


def stamp(obs):
    try:
        return day(obs.get("written", ""))
    except ValueError:
        return None


def unknown(reason):
    return {"state": "unknown", "reason": reason, "warnings": [], **{key: [] for key in GROUPS}}


def log_gap(files):
    """Missing logged text might be an edit, a deletion or an abandoned write."""
    present = {}
    for name, text in files.items():
        if not name.startswith(".exograph/writes/"):
            continue
        for row in text.split("\n"):
            if not row:
                continue
            entry = json.loads(row)
            if "write" in entry and "note" not in entry:  # a read-set continuation
                continue
            note = entry["note"]
            if not entry["lines"] or note not in files:
                return True
            if note not in present:
                present[note] = set(files[note].split("\n"))
            if any(line not in present[note] for line in entry["lines"]):
                return True
    return False


def broken(obs):
    return (obs["category"] in ("supersedes", "contradiction", "endorsed")
            and (not obs["pointers"] or not all(p["resolved"] for p in obs["pointers"])))


def project(reader, args, files):
    """Blank excluded rows, keeping physical line numbers. Take no derived dates or links."""
    projected = dict(files)
    unstamped = set()
    undated_targets = set()
    steps = Steps(missing_reviews=undated_targets)
    gap = False
    for name, text in files.items():
        if name.startswith(("sources/", ".exograph/")):
            continue
        loc = {"vault": args.vault, "note": name,
               "checksum": "sha256:" + hashlib.sha256(text.encode()).hexdigest()}
        whole = reader.whole(loc)
        if whole is None:
            raise Incomplete
        rows = text.split("\n")
        for number, obs in whole[1].items():
            written = stamp(obs)
            if written is None:
                unstamped.add(obs["loc"]["line_id"])
                undated_targets.update(p["line_id"] for p in obs["pointers"])
                if obs["category"] == "next":
                    steps.unstamped.update(at for _, at, cites, _ in
                                           resolver.links_of(rows[number - 1]) if at and not cites)
            if written is None or written > args.recorded_through:
                rows[number - 1] = ""
            elif obs["category"] == "next":
                steps.linked.add(resolver.key_of(obs["loc"]))
            # A dangling correction can be the only sign of a since-edited decision,
            # even when the new wording no longer matches. Never return its details.
            gap |= broken(obs)
        projected[name] = "\n".join(rows)
    return projected, unstamped, undated_targets, gap, steps


def decision_lines(answer, lines):
    if isinstance(answer, Choices):
        return [line for line in lines if line.key not in answer.step_keys]
    return lines


def resolve(client, args, *, historical=False, policy=resolver.Answer):
    # The same resolver as current-answer, for an exact path in a static, private copy.
    reader = resolver.Reader(client)
    loc = {"vault": args.vault, "note": args.note}
    where = {"vault": [args.vault], "path": resolver.within(loc)}
    answer = policy(reader, args.query, where, args.effective, resolver.note_of(loc))
    while True:
        calls = len(reader.asked)
        result = answer.result()
        if historical and getattr(args, "trace_line", None):
            # Choices omits approvals and pure withdrawals from the answers.
            # Cite them from this projection before the server goes away.
            shown = {row["id"] for group in GROUPS for row in result[group]}
            reviews = decision_lines(answer, reader.lines.values())
            result["reviews"] = [answer.receipt(line) for line in sorted(reviews, key=lambda x: x.key)
                                 if line.key not in shown]
            if reader.full:
                raise Incomplete
        if len(reader.asked) == calls:
            break
    result.pop("leads")  # can include whole-note locations and unrelated partial matches
    result.pop("on")  # labelled effective in the report
    lines = [line.obs for line in decision_lines(answer, reader.lines.values())]
    days = [written for obs in lines if (written := stamp(obs))]
    warnings = []
    if len(days) != len(set(days)):
        warnings.append("same_day_order_unknown")
    if any(broken(obs) for obs in lines):
        warnings.append("missing_or_edited_target")
    if any(obs["anchors"] for obs in lines):
        warnings.append("code_not_checked")
    if any(not obs.get("provenance") or not (obs["sources"] or obs["anchors"])
           or any(not s["resolved"] for s in obs["sources"]) for obs in lines):
        warnings.append("incomplete_evidence")
    result["warnings"] = warnings
    for group in (*GROUPS, "reviews"):
        for line in result.get(group, []):
            trim(line, historical)
    return result, answer


def trim(line, historical=True):
    # Offline servers cannot verify anchors, so has_source can be misleading.
    line.pop("has_source")
    for anchor in line["anchors"]:
        anchor.pop("drift")
    if historical:
        # Omit the synthetic checksum and today's source file metadata.
        line.pop("checksum")
        for source in line["sources"]:
            source.pop("file")
            source.pop("resolved")
    return line


def recorded_at(args, scratch, settings, files, reader, today, before=None):
    current, answer = today
    missing = any(stamp(line.obs) is None for line in decision_lines(answer, answer.seeds))
    projected, unstamped, targets, gap, steps = project(reader, args, files)
    policy = resolver.Answer
    if isinstance(answer, Choices):
        policy = partial(Choices, step_keys=answer.step_keys)
    with serving(args, scratch, settings, projected) as client:
        recorded, past = resolve(client, args, historical=True, policy=policy)
        for line in decision_lines(past, past.reader.lines.values()):
            written = stamp(line.obs)
            if written is None or written > args.recorded_through:
                raise Incomplete
            # An unstamped objection, replacement or endorsement need not match the query.
            missing |= line.obs["loc"]["line_id"] in targets
            # Conversely the match can point at a target blanked for lack of a stamp.
            missing |= any(not p["resolved"] and p["line_id"] in unstamped
                           for p in line.obs["pointers"])
        if missing:
            recorded = unknown("missing_write_day")
        elif gap or log_gap(files) or "missing_or_edited_target" in recorded["warnings"]:
            recorded = unknown("missing_or_edited_history")
        elif current["reason"] == "incomplete":
            recorded = unknown("incomplete")
        # Only now read follow-ups. Gaps in a step's history affect its review
        # status independently of the reconstructed decision.
        change = explain(before, recorded, past, steps, trim) if before else None
    return recorded, change


def trace(args, at):
    """At a fixed effective date only an additional write can change the answer."""
    target = resolver.key_of({"vault": args.vault, "note": args.note, "line_id": args.trace_line})
    start, end = args.recorded_from, args.recorded_through
    # Discover event days from the closing projection. A link written
    # tomorrow could otherwise pull an unrelated write into this window.
    closing = at(end)
    if "reviews" not in closing:
        return trace_unknown(closing["reason"])
    days = {start, end}
    target_day = None
    for group in (*GROUPS, "reviews"):
        for row in closing[group]:
            if row["id"] == target and group != "reviews":
                target_day = row["written"]
            if row["written"] > start:
                days.add(row["written"])
    if not target_day:
        return trace_unknown("no_evidence")

    points = []
    for cutoff in sorted(days):
        view = closing if cutoff == end else at(cutoff)
        reason = view["reason"]
        if "reviews" not in view:
            return trace_unknown(reason)
        if "incomplete_evidence" in view["warnings"]:
            return trace_unknown("incomplete_evidence")
        if view["undated"] or any(not row["from"] for row in view["reviews"]):
            return trace_unknown("undated")
        # A query may find nothing before the target was written. Once
        # stamped it must be accounted for, even if no longer supported.
        if cutoff < target_day:
            supported = False
        elif not any(row["id"] == target for group in GROUPS for row in view[group]):
            return trace_unknown("no_evidence")
        elif view["state"] == "current":
            supported = view["current"][0]["id"] == target
        elif view["state"] == "previous" or reason in ("unconfirmed", "not_yet"):
            supported = False
        else:
            supported = None
        points.append({"recorded_through": cutoff, "supported": supported, **view})

    # A later withdrawal cannot erase an earlier supported cutoff. Nor
    # can a later resolution establish a first day across a dispute.
    for point in points:
        if point["supported"] is None:
            return {**trace_unknown(point["reason"]), "points": points}
        if point["supported"]:
            cutoff = point["recorded_through"]
            previous = None
            if cutoff > start:
                previous = (date.fromisoformat(cutoff) - timedelta(days=1)).isoformat()
            return {"state": "first_supported" if previous else "by_start", "reason": None,
                    "first": {"after": previous, "through": cutoff}, "points": points}
    return {"state": "not_supported", "reason": None, "first": None, "points": points}


def trace_unknown(reason):
    return {"state": "unknown", "reason": reason, "first": None, "points": []}


def compare(args, scratch, later):
    original = config(args.root)
    settings = offline(args.binary, scratch, original)
    # Check today's chain and ceiling before entering the selected vault.
    with serving(args, scratch / "access", settings, {}):
        pass
    files = snapshot(args.root, args.vault)
    if args.note not in files or args.note.startswith(("sources/", ".exograph/")):
        raise Unavailable
    with serving(args, scratch / "all", settings, files) as full:
        tracing = getattr(args, "trace_line", None)
        reader = resolver.Reader(full)
        today = resolve(full, args, policy=Choices if later or tracing else resolver.Answer)
        if tracing:
            def at(cutoff):
                point = argparse.Namespace(**vars(args))
                point.recorded_through = cutoff
                with tempfile.TemporaryDirectory(dir=scratch) as tmp:
                    return recorded_at(point, Path(tmp) / "then", settings, files, reader, today)[0]

            recorded = trace(args, at)
            after = change = None
        else:
            recorded, change = recorded_at(args, scratch / "then", settings, files, reader, today)
            after = today[0]
            if later:
                updated = resolve(full, later, policy=Choices)
                after, change = recorded_at(later, scratch / "later", settings, files, reader,
                                            updated, recorded)
    if snapshot(args.root, args.vault) != files or config(args.root) != original:
        raise Incomplete
    return recorded, after, change


def report(args):
    later = None
    change = uncertain()
    failure = trace_unknown if getattr(args, "trace_line", None) else unknown
    if getattr(args, "compare_effective", None):
        later = argparse.Namespace(**vars(args))
        later.effective = args.compare_effective
        later.recorded_through = getattr(args, "compare_recorded_through", None) or args.recorded_through
    try:
        # Avoid even tempfile's directory probes in a TMPDIR inside the source.
        scratch = Path("/tmp").resolve()
        if scratch.is_relative_to(args.root.resolve()):
            raise Incomplete
        with tempfile.TemporaryDirectory(dir=scratch) as tmp:
            recorded, other, change = compare(args, Path(tmp), later)
    except Unavailable:
        other = recorded = failure("not_found")
    except ServerUnavailable:
        other = recorded = failure("server_unavailable")
    except (Incomplete, OSError, ValueError, KeyError, TypeError, RuntimeError,
            resolver.DamagedText, resolver.Moved, resolver.ToolError):
        other = recorded = failure("incomplete")
    first = {"effective": args.effective, "recorded_through": args.recorded_through, **recorded}
    if getattr(args, "trace_line", None):
        views = {**first, "recorded_from": args.recorded_from, "trace_line": args.trace_line}
    elif later:
        second = {"effective": later.effective, "recorded_through": later.recorded_through, **other}
        views = {"before": first, "after": second, "change": change}
    else:
        views = {"current_evidence": {"effective": args.effective, **other}, "recorded": first}
    return {
        **views,
        "limits": [
            "Surviving stamped observations only. This cannot prove what anyone knew.",
            "Edits and deletions may be undetectable. No historical snapshot is available.",
            "The cutoff includes the whole local day. Stamps cannot order writes within a day.",
            "Permissions, note titles and source files are checked as they stand today.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--as", required=True, dest="actor")
    parser.add_argument("--for", action="append", dest="chain", default=[])
    parser.add_argument("--vault", required=True)
    parser.add_argument("--note", required=True, help="exact derived note path in this vault")
    parser.add_argument("--effective", required=True, type=day)
    parser.add_argument("--recorded-through", required=True, type=day)
    parser.add_argument("--recorded-from", type=day, help="opening write cutoff for --trace-line")
    parser.add_argument("--trace-line", help="trace support for this 12-hex-digit line id in --note")
    parser.add_argument("--handoffs", action="store_true",
                        help="join a JSON array of handoff receipts on stdin to --trace-line")
    parser.add_argument("--compare-effective", type=day, help="compare with this later effective day")
    parser.add_argument("--compare-recorded-through", type=day,
                        help="second write cutoff (default: the first cutoff)")
    parser.add_argument("query", help="words from a decision in the note")
    args = parser.parse_args()
    if args.trace_line is not None or args.recorded_from:
        if not args.recorded_from or not re.fullmatch("[0-9a-f]{12}", args.trace_line or ""):
            parser.error("give --recorded-from and --trace-line with 12 lowercase hex digits")
        if args.compare_effective or args.compare_recorded_through:
            parser.error("--trace-line keeps --effective fixed")
        if args.recorded_from > args.recorded_through:
            parser.error("--recorded-from must be on or before --recorded-through")
    if args.compare_recorded_through and not args.compare_effective:
        parser.error("--compare-recorded-through requires --compare-effective")
    if args.compare_effective and args.compare_effective <= args.effective:
        parser.error("--compare-effective must be later than --effective")
    if not shutil.which(args.binary):
        parser.error("cannot find an executable for --binary")
    try:
        size = len(args.query.encode())
    except UnicodeEncodeError:
        parser.error("give a UTF-8 query")
    if not resolver.words_of(args.query) or size > resolver.MAX_QUERY:
        parser.error("give decision words up to 4096 bytes")
    if args.handoffs:
        if not args.trace_line:
            parser.error("--handoffs requires --trace-line")
        try:
            rows = handoffs.receipts(sys.stdin.buffer)
        except (OSError, ValueError, RecursionError):
            parser.error("give a UTF-8 JSON array up to 1 MiB with unique keys on stdin")
    result = report(args)
    if args.handoffs:
        if not result["points"]:
            result.pop("trace_line")
        result["handoffs"] = handoffs.join(result, rows, GROUPS)
        result["limits"].append("A handoff is a receipt for review. It cannot prove execution.")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
