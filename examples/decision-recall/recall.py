"""Find up to five decision candidates in a small, reader-visible project."""

import argparse
from collections import defaultdict
from contextlib import contextmanager
from datetime import date
import json
from pathlib import Path, PurePosixPath
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "eval"))
import mcp  # noqa: E402

PAGE = 50
MAX_CALLS = 12
MAX_BYTES = 1024 * 1024
MAX_CHAIN = 8
MAX_SUCCESSORS = 8
ALIAS = re.compile(r'Alias: "([^"]{1,80})" = "([^"]{1,80})"', re.I)
# Contract 4.2. Metadata can appear in noncanonical order or without provenance.
METADATA = re.compile(
    r"(?<!\S)(?:#(?:stated|inferred|hunch)(?!\S)|\(by:[^)]*\)"
    r"|\(unsourced - owner fiat, [^)]*\)|@effective(?::[\d-]+|\[[\d-]+,[\d-]*\))"
    r"|src:\[\[[^]]+\]\](?: (?:@m\d+|@[\d-]+|p\.\d+))?"
    r"|\(\d{4}(?:-\d\d){0,2}\)$)"
    r"|\[\[[^]]+#\^[0-9a-f]{12}\]\]"
)


class Incomplete(Exception):
    """Never rank a prefix of a project or a broken replacement chain."""


@contextmanager
def session(binary, root, flags):
    server = mcp.Server(binary, root, flags)
    try:
        server.handshake("decision-recall", "1")
        yield server
    finally:
        server.close()
        server.proc.stdout.close()


def cut(value):
    if isinstance(value, dict):
        return value.get("cut") or any(map(cut, value.values()))
    return isinstance(value, list) and any(map(cut, value))


class Search:
    """One bounded search, over a single MCP session. Count text payloads once."""

    def __init__(self, server, project=None):
        if project is not None and (not re.fullmatch(r"[\w.-]+(?:/[\w.-]+)*", project)
                                    or set(project.split("/")) & {".", ".."}):
            raise ValueError("expected a project directory")
        self.server = server
        self.project = project
        self.calls = self.size = 0

    def hits(self, query, mode):
        args = dict(scope=["notes"], query=query, mode=mode, limit=PAGE)
        if mode == "regex":
            args["verbosity"] = "detailed"
        if self.project:
            args["path"] = self.project
        hits = []
        vaults = None
        checksums = {}
        while self.calls < MAX_CALLS:
            self.calls += 1
            frame = self.server.request("tools/call", {"name": "search", "arguments": args})
            result = frame["result"]
            body = result["structuredContent"]
            text, = result["content"]
            self.size += len(text["text"].encode())
            if (self.size > MAX_BYTES or result.get("isError") or json.loads(text["text"]) != body
                    or any(body.get(k) for k in ("partial", "unindexed", "skipped"))
                    or cut(body) or mcp.check("search", args, True, body)):
                raise Incomplete
            if vaults is not None and vaults != body["vaults"]:
                raise Incomplete
            vaults = body["vaults"]
            if body.get("match") == "partial":
                if mode != "words":
                    raise Incomplete
                return []  # Strict words baseline withholds the entire fallback.
            if len(body["hits"]) > PAGE:
                raise Incomplete
            for hit in body["hits"]:
                loc = hit["loc"]
                key = loc["vault"], loc["note"]
                if (hit["scope"] != "notes" or loc["vault"] not in vaults
                        or (self.project and not loc["note"].startswith(self.project + "/"))
                        or checksums.setdefault(key, loc["checksum"]) != loc["checksum"]):
                    raise Incomplete
                hits.append(hit)
            if not body["more"]:
                return hits
            args["cursor"] = body["cursor"]
        raise Incomplete


def tokens(text):
    return re.findall(r"\w+", text.casefold())


def contains(words, phrase):
    n = len(phrase)
    return any(words[i:i+n] == phrase for i in range(len(words) - n + 1))


def claim(hit):
    text = hit["text"][0].strip()
    if len(text) > 4096:
        raise Incomplete
    if "line" in hit:
        text = re.sub(r"^-\s+\[[^]]+\]\s*", "", text)
        text = " ".join(METADATA.sub(" ", text).split())
    return text


def project(loc):
    return loc["vault"], PurePosixPath(loc["note"]).parent


def location(loc):
    return (loc["vault"], loc["note"], tuple(loc["lines"]),
            loc.get("line_id"), loc["checksum"])


def match(query, text, words, aliases, capitals):
    terms = set(words)
    if contains(words, query):
        return 0, {"kind": "phrase"}
    if set(query) <= terms:
        return 1, {"kind": "all words"}

    # One substitution only. Every other word still has to occur on this line.
    for source, target, loc in aliases:
        for i in range(len(query) - len(source) + 1):
            if query[i:i+len(source)] == source and contains(words, target):
                if set(query[:i] + query[i+len(source):]) <= terms:
                    return 4, {"kind": "recorded alias", "source": loc,
                               "from": " ".join(source), "to": " ".join(target)}

    initials = "".join(word[0] for word in words)
    for i, short in enumerate(query):
        if short not in capitals and (len(query) == 1 or len(short) < 3):
            continue
        if not (2 <= len(short) <= 6 and short.isalpha()):
            continue
        if not set(query[:i] + query[i+1:]) <= terms:
            continue
        start = initials.find(short)
        if start >= 0:
            return 5, {"kind": "initials", "from": short,
                       "to": " ".join(words[start:start+len(short)])}

    # The question can also spell out an acronym used in the note.
    for short in re.findall(r"\b[A-Z]{2,6}\b", text):
        for i in range(len(query) - len(short) + 1):
            phrase = query[i:i+len(short)]
            if ("".join(word[0] for word in phrase) == short.lower()
                    and set(query[:i] + query[i+len(short):]) <= terms):
                return 5, {"kind": "initials", "from": " ".join(phrase), "to": short}
    return None


def start(hit):
    line = hit.get("line", {})
    return line.get("valid", {}).get("from") or line.get("written", "")


def expired(hit, today):
    end = hit.get("line", {}).get("valid", {}).get("to")
    return end and end <= today


def started_hits(hits, today):
    """Remove only visibly future links, before separating aliases and claims."""
    future = {location(hit["loc"]) for hit in hits
              if "lines" in hit["loc"] and start(hit) > today}
    for hit in hits:
        if "lines" not in hit["loc"] or start(hit) > today:
            continue
        links = hit.get("superseded_by", [])
        # Leave oversized forks unresolved without examining their targets.
        if future and 0 < len(links) <= MAX_SUCCESSORS:
            hit = dict(hit, superseded_by=[loc for loc in links if location(loc) not in future])
        yield hit


def follow(hit, lines):
    """Only the server's visible forward edges can join two claims (contract 4.4)."""
    chain = []
    while replacements := hit.get("superseded_by"):
        if len(replacements) != 1:
            raise Incomplete
        successor = lines.get(location(replacements[0]))
        if (not successor or project(successor["loc"]) != project(hit["loc"])
                or not start(successor)):
            raise Incomplete
        if len(chain) == MAX_CHAIN or hit["loc"] in chain:
            raise Incomplete
        chain.append(hit["loc"])
        hit = successor
    return hit, chain


def find(search, question, *, include_context=True):
    if len(question.encode()) > 256:
        raise ValueError("query too long")
    query = tokens(question)
    capitals = {w.lower() for w in re.findall(r"\b[A-Z]{2,6}\b", question)}
    if not query or len(query) > 16:
        raise ValueError("use 1 to 16 words")

    # A complete, scoped scan supplies both the vocabulary and the only lines
    # eligible for ranking. Nothing learned here survives this invocation.
    lines = {}
    aliases = defaultdict(list)
    today = date.today().isoformat()
    for hit in started_hits(search.hits(".", "regex"), today):
        loc = hit["loc"]
        text = claim(hit)
        declaration = ALIAS.fullmatch(text)
        if declaration:
            if not hit.get("superseded_by") and not expired(hit, today):
                left, right = map(tokens, declaration.groups())
                pairs = aliases[project(loc)]
                if len(pairs) >= 64:
                    raise Incomplete
                if left and right:
                    pairs.extend([(left, right, loc), (right, left, loc)])
            continue
        lines[location(loc)] = hit

    ranked = {}
    wanted = set(query)
    direct = {}
    fragments = []
    incomplete = False
    for hit in lines.values():
        source = hit["loc"]
        text = claim(hit)
        words = tokens(text)
        evidence = match(query, text, words, aliases[project(source)], capitals)
        if not evidence:
            shared = wanted.intersection(words)
            if not shared:
                continue
            if not hit.get("superseded_by"):
                if include_context and not expired(hit, today) and 2 * len(shared) >= len(wanted):
                    fragments.append((source, text, sorted(shared)))
                continue
        try:
            hit, chain = follow(hit, lines)
        except Incomplete:
            # The scan was complete. Only this path lacks usable evidence.
            incomplete = True
            continue
        if expired(hit, today):
            continue
        loc = hit["loc"]
        key = location(loc)
        if evidence:
            rank, reason = evidence
            reason.setdefault("source", source)
            if rank <= 1:
                if chain:
                    rank += 2
                else:
                    direct.setdefault(key[:2], loc)
        else:
            # A former name and a new qualifier can live on different lines.
            # Require every missing word on this path's destination.
            if not chain or not (wanted - shared).issubset(tokens(claim(hit))):
                continue
            rank, reason = 6, {"kind": "replacement", "source": source,
                               "from": sorted(shared), "to": sorted(wanted - shared)}
        if key not in ranked or (rank, len(chain)) < ranked[key][:2]:
            candidate = {"loc": loc, "text": claim(hit), "reason": reason}
            if chain:
                candidate["replaces"] = chain
            ranked[key] = rank, len(chain), candidate

    # Words search can also return other lines of a note holding the full
    # query. Keep that context below all matches, without inferring a rename.
    for loc, text, shared in fragments:
        key = location(loc)
        if key[:2] in direct and key not in ranked:
            reason = {"kind": "same note", "source": direct[key[:2]], "terms": shared}
            ranked[key] = 7, 0, {"loc": loc, "text": text, "reason": reason}
    ordered = sorted(ranked, key=lambda key: (ranked[key][0], key))
    answer = {"current_answer": None, "ambiguous": len(ordered) > 1,
              "candidates": [ranked[key][2] for key in ordered[:5]]}
    if incomplete:
        if not ordered:
            raise Incomplete
        answer["incomplete"] = True
    return answer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="caller", required=True)
    parser.add_argument("--for", dest="principal", action="append", default=[])
    parser.add_argument("--project", help="narrow to this vault-relative directory")
    parser.add_argument("query")
    args = parser.parse_args()
    flags = ["--as", args.caller] + [x for who in args.principal for x in ("--for", who)]
    try:
        with session(args.binary, args.root, flags) as server:
            answer = find(Search(server, args.project), args.query)
    except (Incomplete, OSError, RuntimeError, KeyError, ValueError):
        parser.error("incomplete search or invalid query, narrow the project or query and retry")
    print(json.dumps(answer, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
