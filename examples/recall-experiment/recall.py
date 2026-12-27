#!/usr/bin/env python3
"""Search notes, and search again in the words a glossary gives for the ones asked.

    python3 examples/recall-experiment/recall.py --binary <exograph> --root <root> \\
        --as <identity> [--for <identity>] [--vault <vault>] [--glossary glossary.json] \\
        "weekly rotation"

A prototype of a client. The server, its `search` tool and its ranking are unchanged:
without --glossary this makes the one call it would have made and prints that answer.
README.md says how the answers are merged. Python 3.9 or later, standard library only.
"""
import argparse
import itertools
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "eval"))
import mcp  # noqa: E402

LIMIT = 5             # hits of an answer, unless the caller asks for another number
MAX_EXPANSIONS = 8    # searches made for one question besides the first
MAX_TRIED = 64        # replacements considered to find them
MAX_READINGS = 4      # other wordings of one term
MAX_QUERY = 4096      # bytes: the server searches for no longer a query
MAX_TERMS = 200
MAX_WORDS = 8         # in one term
MAX_BYTES = 64 * 1024

# What is in quotes or backticks is meant as written.
QUOTED = re.compile(r"""  "[^"]*" | `[^`]*` | “[^”]*” | «[^»]*»
                         | ‘.*?’(?!\w) | (?<!\w)'.*?'(?!\w)  """, re.VERBOSE | re.DOTALL)
# A word of a sentence, without the punctuation of the sentence. `.env` and `f()` keep
# theirs: a dot in front, or a bracket left open, belongs to a name.
BARE = re.compile(r"[(\[]?(.*?)[.,;:!?)\]]*", re.DOTALL)
# A word that looks like the name of a thing: queue_url, kestrel-api, v2, a/b, parseUrl.
NAME = re.compile(r"\w[-_/\\.:#@]+\w|\w\(|_|\d|[a-z][A-Z]|^[./$@#]\w")
PLAIN = {"query", "scope", "vault", "path", "kind", "author", "since", "until", "as_of",
         "limit", "verbosity"}


class GlossaryError(ValueError):
    pass


def bare(word):
    return BARE.fullmatch(word).group(1)


def normal(term):
    """How a term is compared: `DR` only as written, everything else in any case."""
    words = [bare(w) for w in term.split()]
    return tuple(words if term.isupper() else (w.casefold() for w in words))


def load_glossary(path):
    """{normal(term): (term, [other wordings])} of a JSON object, term to wording(s)."""
    with open(path, "rb") as f:
        raw = f.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise GlossaryError("the glossary is over %d bytes" % MAX_BYTES)
    try:
        pairs = json.loads(raw.decode("utf-8"), object_pairs_hook=lambda p: p)
    except ValueError as e:
        raise GlossaryError("the glossary is not JSON: %s" % e)
    if not raw.lstrip().startswith(b"{"):
        raise GlossaryError("the glossary is not a JSON object")
    if len(pairs) > MAX_TERMS:
        raise GlossaryError("the glossary has over %d terms" % MAX_TERMS)
    glossary = {}
    for term, readings in pairs:
        readings = [readings] if isinstance(readings, str) else readings
        if (not all(normal(term) or [""]) or not isinstance(readings, list)
                or not 1 <= len(readings) <= MAX_READINGS
                or not all(isinstance(r, str) and any(map(bare, r.split())) for r in readings)):
            raise GlossaryError("%r needs one to %d other wordings" % (term, MAX_READINGS))
        if len(normal(term)) > MAX_WORDS:
            raise GlossaryError("a term of over %d words: %.60r" % (MAX_WORDS, term))
        # Search ignores case, so these would only ask the same again.
        same = {tuple(bare(w).casefold() for w in text.split()) for text in [term] + readings}
        if len(same) <= len(readings):
            raise GlossaryError("a wording of %r is the term itself, or there twice" % term)
        if normal(term) in glossary:
            raise GlossaryError("%r is in the glossary twice" % term)
        glossary[normal(term)] = (term, readings)
    return glossary


def find_terms(query, glossary):
    """The glossary's terms in a query, as {term: [(start, end)]}, the longest first.

    A term matches whole words between spaces. `kestrel-api`, `src/kestrel.rs` and
    `KESTREL_URL` are names of their own, and so is anything in quotes or backticks.
    """
    quoted = [m.span() for m in QUOTED.finditer(query)]
    words = list(re.finditer(r"\S+", query))
    plain = ["" if any(a < m.end() and m.start() < b for a, b in quoted)
             else bare(m.group()) for m in words]
    longest = max(map(len, glossary), default=0)
    found, at = {}, 0
    while at < len(words):
        for size in range(min(longest, len(words) - at), 0, -1):
            run = tuple(plain[at:at + size])
            key = run if run in glossary else tuple(w.casefold() for w in run)
            if key in glossary:
                span = words[at].start(), words[at + size - 1].end()
                found.setdefault(glossary[key][0], []).append(span)
                at += size - 1
                break
        at += 1
    return found


def expansions(query, glossary):
    """The other queries to ask, [(query, {term: wording})], fewest changes first, and
    whether the limits may have left some out."""
    found = find_terms(query, glossary)
    readings = {term: readings for term, readings in glossary.values()}

    every = (dict(zip(terms, chosen))
             for size in range(1, len(found) + 1)
             for terms in itertools.combinations(found, size)
             for chosen in itertools.product(*(readings[t] for t in terms)))
    out, seen, too_long = [], {query.casefold()}, False
    for via in itertools.islice(every, MAX_TRIED):
        spans = sorted((span, word) for term, word in via.items() for span in found[term])
        longer = sum(len(w.encode()) - len(query[a:b].encode()) for (a, b), w in spans)
        if len(query.encode()) + longer > MAX_QUERY:
            too_long = True
            continue
        parts, at = [], 0
        for (start, end), word in spans:
            parts += [query[at:start], word]
            at = end
        text = "".join(parts) + query[at:]
        if text.casefold() not in seen:
            if len(out) == MAX_EXPANSIONS:
                return out, True
            seen.add(text.casefold())
            out.append((text, via))
    return out, too_long or next(every, None) is not None


def place(hit):
    loc = hit["loc"]
    return loc["vault"], loc["note"], tuple(loc.get("lines") or ())


def in_turn(lists):
    """The first of each list, then the second of each: no reading crowds out another."""
    for row in itertools.zip_longest(*lists):
        yield from (x for x in row if x is not None)


def merge(answers, limit, named=False):
    """The hits of [(body, via)], the question as asked first: its full matches, the full
    matches of the other wordings, then every partial match by the share of words held.

    With a name in the question, or a quotation, all of its own hits come first: a line that holds the name
    must not give way to one that holds more of the other words.
    """
    own, full, partial = [], [], []
    for body, via in answers:
        hits = [dict(hit, via=via) if via else hit for hit in body["hits"]]
        if not via and (named or body.get("match") != "partial"):
            own = hits
        elif body.get("match") == "partial":
            partial.append([(h["matched"] / body["words"], h) for h in hits])
        else:
            full.append(hits)
    ordered = own + list(in_turn(full))
    ordered += [h for _, h in sorted(in_turn(partial), key=lambda x: x[0], reverse=True)]
    first = {}
    for hit in ordered:
        first.setdefault(place(hit), hit)
    return list(first.values())[:limit]


def valid_alternate(text):
    return isinstance(text, str) and bool(text.strip()) and len(text.encode()) <= MAX_QUERY


def recall(search, args, glossary=None, *, alternate=None):
    """(ok, answer) for the arguments of a `search` call. `search(args)` makes one call.

    Without a glossary or alternate, that call and its answer. Otherwise, `hits` merged from the
    searches listed in `searches`; a hit found in other words says which in `via`.
    """
    if glossary is None and alternate is None:
        return search(args)
    if set(args) - PLAIN or args.get("scope") != ["notes"]:
        raise ValueError("rewording is for a plain `words` search of notes")
    if alternate is not None:
        if (glossary is not None or not valid_alternate(alternate)
                or alternate.casefold().split() == args["query"].casefold().split()):
            raise ValueError("expected one distinct alternate query without a glossary")
    limit = args.get("limit", LIMIT)
    args = dict(args, limit=limit)
    ok, body = search(args)
    if not ok:
        return ok, body
    if alternate is None:
        others, cut = expansions(args["query"], glossary)
    else:
        others, cut = [(alternate, {"alternate": alternate})], False
    answers = [(body, None)]
    searches = [describe(args["query"], None, body)]
    # The server names no vaults when a filter kept it from searching notes at all.
    vaults = body.get("vaults")
    answer = {"hits": [], "searches": searches}
    if vaults is not None:
        answer["vaults"] = vaults
    if alternate is None and body.get("match") != "partial" and len(body["hits"]) >= limit:
        # The words asked for fill the answer. Say what was not looked for.
        if others:
            answer["not_searched"] = [query for query, _ in others]
        others = []
    for query, via in others:
        # Only the query differs, so an expansion looks nowhere the question did not.
        ok, body = search(dict(args, query=query))
        if not ok:
            return ok, body
        if body.get("vaults") != vaults:
            raise RuntimeError("the vaults this caller may read changed: ask again")
        answers.append((body, via))
        searches.append(describe(query, via, body))
    named = bool(QUOTED.search(args["query"])
                 or any(NAME.search(word) for word in args["query"].split()))
    answer["hits"] = merge(answers, limit, named)
    if cut:
        answer["more_expansions"] = True
    return True, answer


def describe(query, via, body):
    """One search as the answer reports it: all the server said besides the hits."""
    out = {"query": query, "found": len(body["hits"])}
    if via:
        out["via"] = via
    out.update((k, v) for k, v in body.items() if k not in ("hits", "vaults", "cursor"))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="caller", required=True, metavar="IDENTITY")
    parser.add_argument("--for", dest="acting_for", action="append", default=[], metavar="IDENTITY")
    parser.add_argument("--vault", action="append", help="look only here; may be repeated")
    parser.add_argument("--limit", type=int, default=LIMIT)
    parser.add_argument("--glossary", help="a JSON object: a term to its other wording, or a list")
    parser.add_argument("query")
    given = parser.parse_args()
    try:
        glossary = load_glossary(given.glossary) if given.glossary else None
    except (OSError, GlossaryError) as e:
        parser.error(str(e))
    args = {"query": given.query, "scope": ["notes"], "limit": given.limit}
    if given.vault:
        args["vault"] = given.vault
    flags = ["--as", given.caller] + [x for who in given.acting_for for x in ("--for", who)]
    server = None
    try:
        server = mcp.Server(given.binary, given.root, flags)
        server.handshake("recall-experiment", "0")
        ok, answer = recall(lambda a: server.call("search", a)[:2], args, glossary)
    except (OSError, RuntimeError) as e:
        print("recall.py: %s (does `%s serve` start on this root, as this identity?)"
              % (e, given.binary), file=sys.stderr)
        return 1
    finally:
        if server:
            server.close()
    print(json.dumps(answer, indent=2, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
