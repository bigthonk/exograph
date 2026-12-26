"""Find up to five decision candidates in a small, reader-visible project."""

import argparse
from collections import defaultdict
from contextlib import contextmanager
import json
from pathlib import Path, PurePosixPath
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "eval"))
import mcp  # noqa: E402

PAGE = 50
MAX_CALLS = 12
MAX_CHAIN = 8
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
            if (result.get("isError") or json.loads(text["text"]) != body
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


def match(query, text, aliases, capitals):
    words = tokens(text)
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
                    return 2, {"kind": "recorded alias", "source": loc,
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
            return 3, {"kind": "initials", "from": short,
                       "to": " ".join(words[start:start+len(short)])}

    # The question can also spell out an acronym used in the note.
    for short in re.findall(r"\b[A-Z]{2,6}\b", text):
        for i in range(len(query) - len(short) + 1):
            phrase = query[i:i+len(short)]
            if ("".join(word[0] for word in phrase) == short.lower()
                    and set(query[:i] + query[i+len(short):]) <= terms):
                return 3, {"kind": "initials", "from": " ".join(phrase), "to": short}
    return None


def find(search, question):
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
    for hit in search.hits(".", "regex"):
        loc = hit["loc"]
        if "lines" not in loc:  # Title.
            continue
        text = claim(hit)
        declaration = ALIAS.fullmatch(text)
        if declaration:
            if not hit.get("superseded_by"):
                left, right = map(tokens, declaration.groups())
                pairs = aliases[project(loc)]
                if len(pairs) >= 64:
                    raise Incomplete
                if left and right:
                    pairs.extend([(left, right, loc), (right, left, loc)])
            continue
        lines[location(loc)] = hit

    ranked = {}
    for hit in lines.values():
        evidence = match(query, claim(hit), aliases[project(hit["loc"])], capitals)
        if not evidence:
            continue
        rank, reason = evidence
        reason.setdefault("source", hit["loc"])
        chain = []
        while replacements := hit.get("superseded_by"):
            if len(replacements) != 1 or len(chain) == MAX_CHAIN:
                raise Incomplete
            chain.append(hit["loc"])
            hit = lines.get(location(replacements[0]))
            if hit is None:
                raise Incomplete
        key = location(hit["loc"])
        # For the same destination and match quality, prefer direct evidence.
        if key not in ranked or (rank, len(chain)) < ranked[key][:2]:
            candidate = {"loc": hit["loc"], "text": claim(hit), "reason": reason}
            if chain:
                candidate["replaces"] = chain
            ranked[key] = rank, len(chain), candidate
    ordered = sorted(ranked, key=lambda key: (ranked[key][0], key))
    return {"current_answer": None, "ambiguous": len(ordered) > 1,
            "candidates": [ranked[key][2] for key in ordered[:5]]}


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
