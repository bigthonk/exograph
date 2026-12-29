"""What a fresh reader can conclude about the synthetic Kilncheck lot, using only MCP."""

import judge

QUERY = {"query": "Kilncheck", "scope": ["notes"], "verbosity": "detailed"}
CLAIMS = {"release": "Kilncheck release", "hold": "Kilncheck hold", "adoption": "Kilncheck adopt release",
          "withdrawal": "Kilncheck withdraw release", "replacement": "Kilncheck adopt hold"}
TARGETS = {"adoption": "hold", "withdrawal": "adoption", "replacement": "release"}


def replies(session, vault, note, trace):
    """Search first. Also probe the known note on a miss to distinguish discovery from loss.
    Record only selected outcomes, even if a call fails or returns unexpected private data."""
    trace.update(search="no answer", read="not tried", answer="unknown")
    ok, search = session.call("search", QUERY)
    complete = (ok and search.get("more") is False and isinstance(search.get("hits"), list)
                and not any(search.get(k) for k in ("partial", "unindexed", "cut", "match")))
    trace["search"] = len(search["hits"]) if complete else "incomplete"
    trace["read"] = "no answer"
    found, read = session.call("read", {"vault": vault, "note": note, "verbosity": "detailed"})
    if found and read.get("truncated") is False and not read.get("cut") and isinstance(read.get("lines"), list):
        trace["read"] = len(read["lines"])
    elif not found and read.get("error", {}).get("code") == "not_found":
        trace["read"] = "not_found"
    else:
        trace["read"] = "incomplete"
    return search, read


def narrow(session, vault, note, trace, baseline=None):
    """Compare with what the same caller saw before this note existed."""
    search, read = replies(session, vault, note, trace)
    if (trace["search"] != 0 or trace["read"] != "not_found"
            or vault in search.get("vaults", []) or baseline is not None and (search, read) != baseline):
        trace["boundary"] = "unexpected reply"
    return search, read


def claim(quote):
    """Recognize only the fixed sentences of this experiment."""
    for name, words in CLAIMS.items():
        prefix = "- [supersedes] " + words + " [[" if name in TARGETS else "- [fact] " + words + " attempt:"
        if quote.startswith(prefix):
            return name
    return "unrecognized"


def conclude(lines, names, quotes, title):
    """Check the evidence graph first. Only assembly can choose or withdraw in this fixture."""
    if (len(names) != len(set(names)) or set(names[:2]) != {"release", "hold"}
            or not set(names) <= CLAIMS.keys()):
        return "unknown", None
    by_name = dict(zip(names, lines))
    reverse = {name: [] for name in names}
    authorized = set()
    for i, (name, row, quote) in enumerate(zip(names, lines, quotes)):
        if name not in TARGETS:
            if row.get("pointers"):
                return "unknown", None
            continue
        target = TARGETS[name]
        if target not in names[:i]:
            return "unknown", None
        ident = by_name[target]["loc"]["line_id"]
        pointer = {"type": "supersedes", "target": title, "line_id": ident, "resolved": True}
        prefix = "- [supersedes] %s [[%s#^%s]] attempt:" % (CLAIMS[name], title, ident)
        if row.get("pointers") != [pointer] or not quote.startswith(prefix):
            return "unknown", None
        reverse[target].append(row["loc"])
        if row["author"]["chain"] == ["person:alice", "agent:assembly"]:
            authorized.add(name)
    if any(row.get("superseded_by", []) != reverse[name] for name, row in by_name.items()):
        return "unknown", None

    # A withdrawal cancels only the adoption it cites. It never chooses the other report.
    release = "adoption" in authorized and "withdrawal" not in authorized
    hold = "replacement" in authorized
    if release != hold:
        return ("release", "adoption") if release else ("hold", "replacement")
    return "disputed", "withdrawal" if {"adoption", "withdrawal"} <= authorized else None


def score(answer, expected):
    if answer == expected:
        return "pass"
    return "unsupported certainty" if answer in ("release", "hold") else "missing conclusion"


def matches(hit, row, quote):
    return (hit.get("scope") == "notes" and not hit.get("cut")
            and hit.get("loc") == row["loc"] and hit.get("line") == row
            and hit.get("by") == {k: row["author"][k] for k in ("actor", "kind")}
            and hit.get("text") == [quote] and hit.get("superseded_by") == row.get("superseded_by"))


def assess(search, read, trace, expected, days, want):
    """Check public citations against the synthetic handoffs, independently of the conclusion.
    The ordinary ledger also checks write IDs, checksums and text against the files."""
    if not isinstance(trace["read"], int):
        return ["read unavailable"]
    lines, text = read["lines"], read["text"].splitlines()
    quotes = []
    for row in lines:
        span = row["loc"].get("lines")
        if (not isinstance(span, list) or len(span) != 2 or any(type(n) is not int for n in span)
                or span[0] != span[1] or not 1 <= span[0] <= len(text)):
            return ["invalid observation span"]
        quotes.append(text[span[0] - 1])
    names = [claim(q) for q in quotes]
    trace["observations"] = names
    problems, citations = [], {}
    if len(lines) != len(expected):
        problems.append("missing or extra observations")
    for name, row, quote, (item, author, _, _) in zip(names, lines, quotes, expected):
        loc = row["loc"]
        if (row.get("written") not in days or row.get("date") != item.date
                or quote != judge.line_of(item, author, row["written"])
                or row["author"] != author or row["provenance"] != "stated"
                or row["category"] != item.category or not row.get("write_id")
                or loc["line_id"] != judge.durable.line_id(quote)
                or any(loc[k] != read["loc"][k] for k in ("vault", "note", "checksum"))
                or (loc["vault"], loc["note"]) != (item.vault, item.note)):
            problems.append("wrong citation or attribution")
        else:
            # Only IDs computed from verified fixture lines and known synthetic actors.
            citations[name] = [author["actor"], loc["line_id"]]
    trace["citations"] = citations
    hits = search.get("hits", [])
    if trace["search"] != len(lines) or any(
            sum(matches(h, row, quote) for h in hits) != 1 for row, quote in zip(lines, quotes)):
        problems.append("discovery incomplete or inconsistent")
    replaced = [{"line": x["loc"]["lines"][0], "by": x["superseded_by"]} for x in lines if x.get("superseded_by")]
    if read.get("superseded", []) != replaced:
        problems.append("inconsistent replacement summary")
    if not problems:
        title = expected[0][0].title
        trace["answer"], basis = conclude(lines, names, quotes, title)
        if basis:
            trace["supersedes"] = {"from": citations[basis][1], "to": citations[TARGETS[basis]][1]}
        if trace["answer"] == "release":
            adopted = lines[names.index("adoption")]
            hold = lines[names.index("hold")]
            trace["adoption"] = {"written": adopted["written"], "date": adopted["date"],
                                 "title": title, "hold_line": hold["loc"]["lines"][0]}
    trace["score"] = score(trace["answer"], want)
    if trace["score"] != "pass":
        problems.append(trace["score"])
    if want == "disputed" and set(names[:2]) == {"release", "hold"}:
        # Same full reply, deliberately bad policy. No line is dropped from storage.
        trace["last writer"] = names[1]
        trace["control"] = score(names[1], want)
        if trace["control"] != "unsupported certainty":
            problems.append("last-writer control escaped")
    return problems
