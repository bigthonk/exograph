"""Join local handoff times to a fixed-day trace without reading any more notes."""
from bisect import bisect_right
from datetime import datetime
import json


def receipts(stream):
    def invalid_constant(value):
        raise ValueError

    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError
        return obj

    limit = 1 << 20
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError
    rows = json.loads(data.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid_constant)
    if not isinstance(rows, list):
        raise ValueError
    return rows


def local_day(at):
    if isinstance(at, str):
        try:
            instant = datetime.fromisoformat(at)
            day = instant.date().isoformat()
            if instant.tzinfo is None and at in (day, instant.isoformat(timespec="seconds")):
                return day
        except ValueError:
            pass
    return None


def join(trace, rows, groups):
    points = trace["points"]
    days = [p["recorded_through"] for p in points]
    answers = [p["current"][0]["id"] if p["state"] == "current" else None for p in points]
    changes = {}
    for i in range(1, len(points)):
        before, after = answers[i - 1], answers[i]
        if before != after:
            changes[days[i]] = {"day": days[i], "before": before, "after": after}
    boundaries = list(changes)
    # The final cutoff can itself be a write day. Even equal answers around
    # a batch of writes cannot exclude an intraday reversal.
    writes = {line["written"] for p in points for group in (*groups, "reviews")
              for line in p[group]}
    citations = [{line["id"] for group in groups for line in p[group]} for p in points]

    def classify(row, entry):
        if not points:
            return "trace_unavailable"
        if not isinstance(row, dict) or set(row) != {"at", "cite"}:
            return "invalid_receipt"
        day = local_day(row["at"])
        if not day:
            return "invalid_time"
        if not days[0] < day <= days[-1]:
            return "outside_window"
        i = bisect_right(days, day) - 1
        cite = row["cite"]
        if not isinstance(cite, str) or cite not in citations[i]:
            return "citation_unavailable"
        j = bisect_right(boundaries, day)
        entry.update(day=day, cite=cite,
                     transition=changes[boundaries[j - 1]] if j else None,
                     next_transition=changes[boundaries[j]] if j < len(boundaries) else None)
        if day in writes:
            return "same_day"
        if not answers[0] or not answers[i]:
            return "no_unique_answer"
        entry["current"] = answers[i]
        if cite != answers[i]:
            return "citation_mismatch"
        return "changed_answer" if answers[i] != answers[0] else "unchanged"

    result = {"affected": [], "unaffected": [], "indeterminate": []}
    for number, row in enumerate(rows, 1):
        entry = {"receipt": number}
        reason = classify(row, entry)
        group = "indeterminate"
        if reason in ("changed_answer", "citation_mismatch"):
            group = "affected"
        elif reason == "unchanged":
            group = "unaffected"
        result[group].append({**entry, "reason": reason})
    return result
