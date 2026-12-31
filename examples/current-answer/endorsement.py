"""The text check shared by readers of Review's [endorsed] lines."""

from collections import defaultdict
import hashlib
import re


# Like lineBody in ui/src/provenance, skip metadata before the first words.
# Keep ordinary wiki pointers: Endorse can consist of the pointer alone.
DATE = r"\d{4}(?:-\d{2}(?:-\d{2})?)?"
METADATA = re.compile(
    rf"@effective(?::{DATE}\b|\[{DATE},[ \t]*(?:{DATE})?\))"
    rf"|\(by:[\w-]+(?:@[0-9a-f]{{8}})? {DATE}\)"
    r"|\(unsourced - owner fiat, [^)]*\)"
    r"|#(?:stated|inferred|hunch)(?![\w-])"
    rf"|src:\[\[[^\[\]]+\]\](?: (?:@m\d+|@{DATE}|p\.\d+)\b)?"
)


def is_endorsement(raw, line_id):
    """Could this exact line confirm its target? The caller checks author and validity.

    Since 0.2.0 Review writes the same category and pointer for Dismiss as
    for Endorse. The prepared dismissal confirms nothing. Other text starting
    with Dismissed could be either action, so it cannot confirm anything either.
    """
    if not isinstance(raw, str) or "\ufffd" in raw or "\n" in raw:
        return False
    text = raw.strip().removeprefix("- ")
    if not text.startswith("[endorsed] ") or hashlib.sha256(text.encode()).hexdigest()[:12] != line_id:
        return False
    # Neither a code path nor a wiki title can close the surrounding unsourced marker.
    text = re.sub(r"(?<![^\W_])code://\S+@[0-9a-f]{7,64}(?![0-9a-f])", "anchor", text)
    text = re.sub(rf"\({DATE}\)$", "", text)
    text = re.sub(r"\[\[[^\[\]]+\]\]", "[[link]]", text)
    start = len("[endorsed] ")
    while start < len(text):
        if text[start].isspace():
            start += 1
        elif token := METADATA.match(text, start):
            start = token.end()
        else:
            return not text.startswith("Dismissed", start)
    return False


def review_history(reviews, replacements):
    """A correction only of review history is itself review history.

    Keep corrections that also replace a substantive claim in the decision pool.
    """
    history = set(reviews)
    todo = list(history)
    newer = defaultdict(list)
    remaining = {}
    for key, targets in replacements.items():
        targets = set(targets)
        remaining[key] = len(targets)
        for target in targets:
            newer[target].append(key)
    while todo:
        for key in newer[todo.pop()]:
            remaining[key] -= 1
            if not remaining[key] and key not in history:
                history.add(key)
                todo.append(key)
    return history


def endorsement_in(note, line):
    """Check a review against its location in a whole detailed read."""
    loc = line.get("loc") or {}
    span, text = loc.get("lines"), note.get("text")
    if (not isinstance(text, str) or not isinstance(span, list) or len(span) != 2
            or type(span[0]) is not int or span[0] != span[1]
            or note.get("truncated") or note.get("cut") or line.get("cut") or loc.get("cut")):
        return False
    rows = text.split("\n")
    return 1 <= span[0] <= len(rows) and is_endorsement(rows[span[0] - 1], loc.get("line_id"))
