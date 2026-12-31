"""The text check shared by readers of Review's [endorsed] lines."""

import calendar
from collections import defaultdict
import hashlib
import re


# As in ui/src/provenance/model.ts, a token can occur in the middle of a word.
# Mask anchors and links first, then remove all metadata in the original coordinates.
DATE = r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?"
ANCHOR = re.compile(r"(?<![^\W_])code://(\S+)@[0-9a-f]{7,64}(?![0-9a-f])")
LINK = re.compile(r"\[\[([^\[\]]+)\]\]")
LOCATOR = re.compile(rf" (?:@m[0-9]+\b|@({DATE})\b|p\.[0-9]+\b)", re.ASCII)
TOKENS = (
    re.compile(rf"@effective(?::({DATE})\b|\[({DATE}),[ \t]*({DATE})?\))", re.ASCII),
    re.compile(rf"\(by:[a-z0-9][a-zA-Z0-9-]*(?:@[0-9a-f]{{8}})? ({DATE})\)"),
    re.compile(r"(?<!\S)#(?:stated|inferred|hunch)(?![\w-])"),
    re.compile(r"\(unsourced - owner fiat, (?=[^)]*[^\s)])[^)]*\)"),
)


def real_dates(match):
    for date in filter(None, match.groups()):
        year, month, day = (list(map(int, date.split("-"))) + [1, 1])[:3]
        if not 1 <= month <= 12 or not 1 <= day <= calendar.monthrange(year, month)[1]:
            return False
    return True


def review_body(text):
    # JavaScript treats a byte order mark as space. Keep the original bytes for
    # the digest and the pointer, even when it is next to a provenance tag.
    scan = text.replace("\ufeff", " ")
    masked = list(scan)
    remove = []
    links = []
    for anchor in ANCHOR.finditer(scan):
        if all(anchor[1].split("#")[0].split("/")):
            masked[anchor.start():anchor.end()] = " " * len(anchor[0])
    for link in LINK.finditer(scan):
        start, end = link.span()
        if masked[start:end] != list(link[0]) or not link[1].split("|")[0].strip():
            continue
        if text.endswith("src:", 0, start) and (start == 4 or not re.match(r"\w", text[start - 5])):
            start -= 4
            locator = LOCATOR.match(scan, end)
            if locator and real_dates(locator):
                end = locator.end()
            remove.append((start, end))
        else:
            links.append((start, end))
        # A tag adjacent to the locator sees the same blank as one after the link.
        masked[start:end] = " " * (end - start)
    masked = "".join(masked)
    for token in TOKENS:
        remove.extend(m.span() for m in token.finditer(masked) if real_dates(m))
    date = re.search(rf"\(({DATE})\)$", masked.rstrip())
    if date and real_dates(date):
        remove.append(date.span())
    words = list(scan)
    for start, end in remove:
        words[start:end] = [""] * (end - start)
    # Only original links outside removed metadata can corroborate a pointer.
    targets = set()
    for start, end in links:
        if "" not in words[start:end]:
            target = text[start + 2:end - 2].split("|")[0].strip()
            title, marker, line_id = target.rpartition("#^")
            if marker and title.strip() and re.fullmatch("[0-9a-f]{12}", line_id):
                targets.add((title.strip(), line_id))
    return "".join(words).strip(), targets


def is_endorsement(raw, line_id, pointers=None):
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
    body, targets = review_body(text[len("[endorsed] "):])
    if not targets or body.startswith("Dismissed"):
        return False
    if pointers is None:
        return True
    expected = {(p.get("target"), p.get("line_id")) for p in pointers if p.get("type") == "endorses"}
    return bool(expected) and expected <= targets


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
    return 1 <= span[0] <= len(rows) and is_endorsement(
        rows[span[0] - 1], loc.get("line_id"), line.get("pointers", []))
