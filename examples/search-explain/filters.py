"""Judge which date or path filter hid a readable line. No I/O and nothing saved."""

import snapshots

NAMES = ("as_of", "path")  # The vault filter is never removed.
TRIAL_PAGES = 3
EXCLUDES = {"as_of": ("no_validity", "before_start", "ended"), "path": ("outside",)}
NAMED = {("as_of",): "date_filter", ("path",): "path_filter", ("as_of", "path"): "both_filters"}
ASSESSMENTS = (*NAMED.values(), "not_hidden", "incomplete", "outside_searched_vaults",
               "not_restored", "unexplained")


def without(search, names):
    return {key: value for key, value in search.items() if key not in names}


def steps(selected):
    """Each selected filter alone, then all of them for `together` to allow."""
    return [[name] for name in selected] + ([list(selected)] if len(selected) > 1 else [])


def together(trials):
    # Only complete misses leave the question that removing both filters answers.
    return all(trial["result"] == "miss" for trial in trials)


def max_calls(selected, original_pages):
    """Two reads around the original pages, then the pages and one read of each trial."""
    return 2 + original_pages + len(steps(selected)) * (TRIAL_PAGES + 1)


def segment_matches(pattern, name):
    """`*` stands for any run of characters. Each piece takes its first place: no retries."""
    first, *later = pattern.split("*")
    if not later:
        return pattern == name
    last = later.pop()
    at = len(first) if name.startswith(first) else -1
    for piece in later:
        found = name.find(piece, at) if at >= 0 else -1
        at = found + len(piece) if found >= 0 else -1
    return 0 <= at <= len(name) - len(last) and name.endswith(last)


def selects(pattern, vault):
    """The contract's vault pattern: `*` matches inside one path segment."""
    parts = [part for part in pattern.split("/") if part not in ("", ".")]
    names = vault.split("/")
    return len(parts) == len(names) and all(map(segment_matches, parts, names))


def within(search, vaults):
    """False for an answer that lists a vault which the search's vault filter leaves out."""
    return "vault" not in search or all(
        any(selects(pattern, vault) for pattern in search["vault"]) for vault in vaults)


def observation(scan):
    result = "hit" if scan.rank else "miss"
    if scan.rank is None and scan.more:
        result = "unknown"
    return dict(result=result, rank=scan.rank, page=scan.page, hits_seen=scan.hits,
                more=scan.more, partial_match=scan.fallback)


def own_validity(body):
    """The interval of the read line itself. Another line's interval is no evidence."""
    rows = body.get("lines", [])
    if len(rows) > 1 or any(row["loc"][key] != body["loc"][key] for row in rows
                            for key in ("vault", "note", "checksum", "lines")):
        raise ValueError
    return rows[0].get("valid") if rows else None


def evidence(search, body):
    """What the readable line says about each date or path filter of the search."""
    found = {}
    valid = own_validity(body)
    if "as_of" in search:
        day = search["as_of"]
        if not valid:
            found["as_of"] = "no_validity"
        elif day < valid["from"]:
            found["as_of"] = "before_start"
        elif "to" in valid and day >= valid["to"]:
            found["as_of"] = "ended"
        else:
            found["as_of"] = "within"
    if "path" in search:
        outside = snapshots.outside_path(body["loc"]["note"], search["path"])
        found["path"] = "outside" if outside else "inside"
    return found


def assess(original, in_vaults, trials, found):
    """Name a filter only when one removal restored the line and the read agrees."""
    if original["result"] == "hit":
        return "not_hidden", []
    if original["result"] == "unknown":
        return "incomplete", []
    if not in_vaults:
        return "outside_searched_vaults", []
    if any(trial["result"] == "unknown" for trial in trials):
        return "incomplete", []
    restored = [trial["without"] for trial in trials if trial["result"] == "hit"]
    if not restored:
        return "not_restored", []
    excluding = [name for name in NAMES if found.get(name) in EXCLUDES[name]]
    if len(restored) > 1 or restored[0] != excluding:
        return "unexplained", []
    return NAMED[tuple(excluding)], excluding


def report(search, selected, found, original, in_vaults, trials, ceiling):
    assessment, responsible = assess(original, in_vaults, trials, found)
    searches = original["page"] + sum(trial["searches"] for trial in trials)
    reads = 2 + len(trials)
    kept = [name for name in ("vault", *NAMES) if name in search and name not in selected]
    return dict(selected=list(selected), kept=kept, original=original, trials=trials,
                evidence=found, assessment=assessment, responsible=responsible,
                cost=dict(searches=searches, reads=reads, calls=searches + reads,
                          max_calls=ceiling))
