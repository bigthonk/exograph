"""Find and rank decision candidates safely in a reader-visible project."""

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
MAX_CALLS = 24
MAX_BYTES = 1024 * 1024
MAX_CHAIN = 8
MAX_SUCCESSORS = 8
MAX_INSPECT_NOTES = 6
MAX_FRONTMATTER_LINES = 100
FRONTMATTER_CHUNK = 20
ALIAS = re.compile(r'Alias: "([^"]{1,80})" = "([^"]{1,80})"', re.I)
# Contract 4.2. Metadata can appear in noncanonical order or without provenance.
METADATA = re.compile(
    r"(?<!\S)(?:#(?:stated|inferred|hunch)(?!\S)|\(by:[^)]*\)"
    r"|\(unsourced - owner fiat, [^)]*\)|@effective(?::[\d-]+|\[[\d-]+,[\d-]*\))"
    r"|src:\[\[[^]]+\]\](?: (?:@m\d+|@[\d-]+|p\.\d+))?"
    r"|\(\d{4}(?:-\d\d){0,2}\)$)"
    r"|\[\[[^]]+#\^[0-9a-f]{12}\]\]"
)

AUTHORITATIVE_CATEGORIES = frozenset({
    "decision", "rule", "supersedes", "policy", "requirement",
    "constraint", "convention", "standard", "spec",
})
INFORMAL_CATEGORIES = frozenset({
    "note", "comment", "context", "background", "discussion",
    "meeting", "history", "retrospective", "example",
})
TENTATIVE_CATEGORIES = frozenset({
    "proposal", "draft", "hypothesis", "hunch", "idea", "option",
    "alternative", "question", "open", "todo", "speculation", "rumor",
})
RETIRED_OR_REVIEW_CATEGORIES = frozenset({
    "deprecated", "rejected", "abandoned", "withdrawn", "retired",
    "obsolete", "archived", "superseded", "contradiction", "endorsed",
})
NON_CURRENT_PATH_TOKENS = frozenset({
    "archive", "archived", "deprecated", "draft", "drafts", "legacy",
    "obsolete", "old", "retired", "superseded", "scratch", "trash",
})
NON_CURRENT_FRONTMATTER = frozenset({
    "archived", "deprecated", "draft", "obsolete", "rejected",
    "retired", "superseded", "withdrawn", "abandoned",
})
GENERIC_PATH_TOKENS = frozenset({
    "archive", "archived", "decision", "decisions", "doc", "docs", "draft",
    "drafts", "glossary", "index", "language", "legacy", "log", "logs",
    "meeting", "meetings", "note", "notes", "old", "org", "overview",
    "person", "policies", "policy", "project", "projects", "readme", "rule",
    "rules", "sources", "summary", "team", "vault", "vaults", "vocab",
    "vocabulary",
})
POSITIVE_NOTE_RELATIONS = frozenset({
    "applies_to", "backed_by", "belongs_to", "confirms", "depends_on",
    "documents", "extends", "governs", "implements", "part_of",
    "refines", "specifies", "supported_by", "supports", "validates",
})
# A plain top-level key starting with one of these is a flow collection, a tag,
# an anchor, an alias or a sequence entry in YAML, and `<<` merges another mapping.
# Each can carry a `status` this line reader would not see.
YAML_KEY_INDICATORS = frozenset("-?:,[]{}#&*!|>%@`")
NOTE_SUPERSEDES_OUT = frozenset({"supersedes", "replaces", "deprecates"})
NOTE_SUPERSEDED_OUT = frozenset({"superseded_by", "replaced_by", "deprecated_by"})
RANK_DIMENSIONS = (
    "direct_match_over_context",
    "current_status",
    "project_fit",
    "project_fit",
    "supporting_relations",
    "match_evidence",
    "supporting_relations",
    "supporting_relations",
    "current_status",
    "supporting_relations",
    "supporting_relations",
    "match_evidence",
    "match_evidence",
    "match_evidence",
)


class Incomplete(Exception):
    """Never rank a prefix of a project, changed state, or a broken chain."""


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


def _parse_yaml_scalar(raw):
    raw = raw.strip()
    if not raw:
        return ""
    if raw[0] == '"':
        i = 1
        while i < len(raw):
            if raw[i] == "\\":
                i += 2
                continue
            if raw[i] == '"':
                rest = raw[i + 1:].strip()
                if rest and not rest.startswith("#"):
                    raise Incomplete("unsupported YAML double-quoted frontmatter scalar")
                try:
                    return json.loads(raw[:i + 1])
                except ValueError as exc:
                    raise Incomplete("unsupported YAML escape in frontmatter scalar") from exc
            i += 1
        raise Incomplete("unterminated double-quoted frontmatter scalar")
    if raw[0] == "'":
        chars = []
        i = 1
        while i < len(raw):
            if raw[i] == "'":
                if i + 1 < len(raw) and raw[i + 1] == "'":
                    chars.append("'")
                    i += 2
                    continue
                rest = raw[i + 1:].strip()
                if rest and not rest.startswith("#"):
                    raise Incomplete("unsupported YAML single-quoted frontmatter scalar")
                return "".join(chars)
            chars.append(raw[i])
            i += 1
        raise Incomplete("unterminated single-quoted frontmatter scalar")
    if raw[0] in ("|", ">", "[", "{", "&", "*", "!", "%"):
        raise Incomplete("unsupported YAML syntax in frontmatter")
    if raw[0] == "#":
        return ""
    return re.sub(r"\s+#.*$", "", raw).strip()


def _split_yaml_mapping(line):
    """Split a top-level YAML key: value line, supporting plain and quoted keys."""
    if line[0] == "?" and (len(line) == 1 or line[1].isspace()):
        raise Incomplete("unsupported explicit YAML mapping in frontmatter")
    if line[0] == '"':
        i = 1
        while i < len(line):
            if line[i] == "\\":
                i += 2
                continue
            if line[i] == '"':
                rest = line[i + 1:].lstrip()
                if not rest.startswith(":"):
                    raise Incomplete("unsupported YAML mapping key")
                return _parse_yaml_scalar(line[:i + 1]), rest[1:]
            i += 1
        raise Incomplete("unterminated quoted YAML mapping key")
    if line[0] == "'":
        i = 1
        while i < len(line):
            if line[i] == "'":
                if i + 1 < len(line) and line[i + 1] == "'":
                    i += 2
                    continue
                rest = line[i + 1:].lstrip()
                if not rest.startswith(":"):
                    raise Incomplete("unsupported YAML mapping key")
                return _parse_yaml_scalar(line[:i + 1]), rest[1:]
            i += 1
        raise Incomplete("unterminated quoted YAML mapping key")
    if ":" not in line:
        raise Incomplete("unsupported YAML frontmatter structure")
    key, value = line.split(":", 1)
    key = key.strip()
    if not key:
        raise Incomplete("unsupported empty YAML mapping key")
    if key[0] in YAML_KEY_INDICATORS or key == "<<":
        raise Incomplete("unsupported YAML syntax in frontmatter mapping key")
    return key, value


def parse_frontmatter(text, truncated=False):
    """Parse leading YAML frontmatter. Returns (meta, complete).

    Fails closed (raises Incomplete) on unterminated frontmatter in a complete read
    or unsupported YAML structure/scalar syntax.
    """
    lines = text.splitlines()
    if not lines or not lines[0] or lines[0][0].isspace() or lines[0].strip() != "---":
        return {}, True
    meta = {}
    current_key = None
    in_ignored_block = False
    tracked = {"title", "type", "status", "project"}
    for line in lines[1:]:
        if not line:
            continue
        if not line[0].isspace() and line.strip() == "---":
            return meta, True
        if line[0].isspace():
            if in_ignored_block:
                continue
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if current_key is None:
                raise Incomplete("indented top-level YAML frontmatter")
            if current_key in tracked:
                if current_key in ("status", "type"):
                    raise Incomplete(f"multiline YAML value for frontmatter {current_key}")
                part = _parse_yaml_scalar(stripped)
                if part:
                    meta[current_key] = f"{meta[current_key]} {part}".strip()
            continue
        in_ignored_block = False
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        key, value = _split_yaml_mapping(line)
        key = key.casefold()
        current_key = key
        val_stripped = value.strip()
        if key in tracked:
            meta[key] = _parse_yaml_scalar(value)
        elif val_stripped and val_stripped[0] in ("|", ">"):
            in_ignored_block = True
    if truncated:
        return {}, False
    raise Incomplete("unterminated frontmatter")


def normalize_superseded_by(hit):
    """Normalize top-level and nested line.superseded_by; reject conflicting copies."""
    top = hit.get("superseded_by")
    line = hit.get("line")
    nested = line.get("superseded_by") if isinstance(line, dict) else None
    if top is not None and nested is not None and top != nested:
        raise Incomplete("conflicting superseded_by metadata")
    effective = top if top is not None else (nested if nested is not None else [])
    if effective != (top if top is not None else []):
        return dict(hit, superseded_by=effective)
    return hit


def is_line_hit(hit):
    """True for any observation or source line hit (as distinct from a title-only hit)."""
    loc = hit["loc"]
    return "lines" in loc or "line_id" in loc or "by" in hit or "line" in hit or "text" in hit


class Search:
    """Bounded read-only calls over one MCP session. Count text payloads once."""

    def __init__(self, server, project=None):
        if project is not None and (not re.fullmatch(r"[\w.-]+(?:/[\w.-]+)*", project)
                                    or set(project.split("/")) & {".", ".."}):
            raise ValueError("expected a project directory")
        self.server = server
        self.project = project
        self.calls = self.size = 0
        self.vaults = None
        self.checksums = {}
        self.extent = {}  # Last line each note is known to have, from the scan.
        self.meta_cache = {}
        self.links_cache = {}

    def _call(self, tool, args, expected_vaults=None):
        if self.calls >= MAX_CALLS:
            raise Incomplete("call limit exceeded")
        self.calls += 1
        frame = self.server.request("tools/call", {"name": tool, "arguments": args})
        result = frame["result"]
        body = result["structuredContent"]
        text, = result["content"]
        self.size += len(text["text"].encode())
        if (self.size > MAX_BYTES or result.get("isError") or json.loads(text["text"]) != body
                or cut(body) or mcp.check(tool, args, True, body)):
            raise Incomplete(f"{tool} response rejected or budget exceeded")
        if expected_vaults is not None:
            if body["vaults"] != expected_vaults or not set(expected_vaults) <= set(self.vaults or ()):
                raise Incomplete("visible vault list changed")
        else:
            if self.vaults is not None and self.vaults != body["vaults"]:
                raise Incomplete("visible vault list changed")
            self.vaults = body["vaults"]
        self._check_nested_note_locs(body)
        return body

    def _check_note_loc(self, loc, require_project=False):
        if loc["vault"] not in self.vaults:
            raise Incomplete("location outside visible vaults")
        if require_project and self.project and not loc["note"].startswith(self.project + "/"):
            raise Incomplete("location outside requested project")
        key = loc["vault"], loc["note"]
        if self.checksums.setdefault(key, loc["checksum"]) != loc["checksum"]:
            raise Incomplete("note checksum changed during query")

    def _check_nested_note_locs(self, value):
        for loc in mcp.note_locs(value):
            self._check_note_loc(loc, require_project=False)

    def hits(self, query, mode):
        args = dict(scope=["notes"], query=query, mode=mode, limit=PAGE)
        if mode == "regex":
            args["verbosity"] = "detailed"
        if self.project:
            args["path"] = self.project
        hits = []
        while True:
            body = self._call("search", args)
            if any(body.get(k) for k in ("partial", "unindexed", "skipped")):
                raise Incomplete("search reported partial, unindexed, or skipped results")
            if body.get("match") == "partial":
                if mode != "words":
                    raise Incomplete("unexpected partial match outside words mode")
                return []  # Strict words baseline withholds the entire fallback.
            if len(body["hits"]) > PAGE:
                raise Incomplete("search page exceeded requested limit")
            for hit in body["hits"]:
                if hit["scope"] != "notes":
                    raise Incomplete("unexpected non-note hit")
                self._check_note_loc(hit["loc"], require_project=True)
                note_key = hit["loc"]["vault"], hit["loc"]["note"]
                last = hit["loc"]["lines"][-1] if hit["loc"].get("lines") else 1
                self.extent[note_key] = max(self.extent.get(note_key, 1), last)
                if is_line_hit(hit):
                    if "lines" not in hit["loc"]:
                        raise Incomplete("line hit missing line range")
                    obs_like = ("line_id" in hit["loc"] or "by" in hit
                                or (hit.get("text") and bool(re.match(r"^\s*-\s+\[[^]]+\]", hit["text"][0]))))
                    if (mode == "regex" and not hit["loc"]["note"].startswith("sources/")
                            and obs_like and "line" not in hit):
                        raise Incomplete("detailed observation hit missing line metadata")
                hits.append(normalize_superseded_by(hit))
            if not body["more"]:
                return hits
            args["cursor"] = body["cursor"]

    def links(self, vault, note):
        args = dict(vault=vault, note=note, direction="both",
                    kind=["relation", "anchor", "evidence"],
                    verbosity="concise", limit=PAGE)
        edges = []
        while True:
            body = self._call("links", args)
            if len(body["edges"]) > PAGE:
                raise Incomplete("links page exceeded requested limit")
            edges.extend(body["edges"])
            if not body["more"]:
                return edges
            args["cursor"] = body["cursor"]

    def frontmatter(self, vault, note):
        chunks = []
        line_start = 1
        known = self.extent.get((vault, note), 0)
        while line_start <= MAX_FRONTMATTER_LINES:
            line_end = min(line_start + FRONTMATTER_CHUNK - 1, MAX_FRONTMATTER_LINES)
            args = dict(vault=vault, note=note, lines=[line_start, line_end], verbosity="concise")
            body = self._call("read", args, expected_vaults=[vault])
            loc = body["loc"]
            if loc.get("vault") != vault or loc.get("note") != note:
                raise Incomplete("read returned unexpected note")
            returned = loc.get("lines")
            chunk_text = body.get("text", "")
            chunk_lines = chunk_text.splitlines()
            truncated = bool(body.get("truncated"))
            if returned is not None:
                if (len(returned) != 2 or returned[0] != line_start
                        or not (line_start <= returned[1] <= line_end)):
                    raise Incomplete("read returned inconsistent line span")
                expected_count = returned[1] - returned[0] + 1
                if len(chunk_lines) != expected_count:
                    raise Incomplete("read line count disagreed with span")
                ret_end = returned[1]
            else:
                if chunk_text or truncated:
                    raise Incomplete("read span response missing lines")
                ret_end = line_start - 1
            if not truncated and ret_end < min(line_end, known):
                # The scan returned a line of this note that this read says does not exist.
                raise Incomplete("read ended before a line the scan returned")
            chunks.append(chunk_text)
            combined = "\n".join(chunks)
            if truncated:
                nxt = body.get("next")
                if not nxt or nxt[0] != ret_end + 1 or not chunk_lines:
                    raise Incomplete("non-contiguous frontmatter pagination")
                more_possible = True
            else:
                more_possible = ret_end == line_end and bool(chunk_lines)
            meta, complete = parse_frontmatter(combined, truncated=more_possible)
            if complete:
                return meta
            next_start = ret_end + 1
            if next_start <= line_start or next_start > MAX_FRONTMATTER_LINES:
                raise Incomplete("frontmatter exceeded read limit")
            line_start = next_start
        raise Incomplete("frontmatter exceeded read limit")


def tokens(text):
    return re.findall(r"\w+", text.casefold())


def contains(words, phrase):
    n = len(phrase)
    return any(words[i:i+n] == phrase for i in range(len(words) - n + 1))


def claim(hit):
    text = hit["text"][0].strip()
    if len(text) > 4096:
        raise Incomplete("line length limit exceeded")
    if "line" in hit:
        text = re.sub(r"^-\s+\[[^]]+\]\s*", "", text)
        text = " ".join(METADATA.sub(" ", text).split())
    return text


def project(loc):
    return loc["vault"], PurePosixPath(loc["note"]).parent


def location(loc):
    if "lines" not in loc:
        raise Incomplete("note location missing line range")
    return (loc["vault"], loc["note"], tuple(loc["lines"]),
            loc.get("line_id"), loc["checksum"])


def phrase_run(query, words):
    """Length of the longest run of consecutive query words that a line holds as a phrase.

    A phrase match is the run of the whole query. Between two lines that both hold
    every word, the longer run is the same evidence, one step short of it.
    """
    for n in range(len(query), 1, -1):
        if any(contains(words, query[i:i+n]) for i in range(len(query) - n + 1)):
            return n
    return 1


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
        start_idx = initials.find(short)
        if start_idx >= 0:
            return 5, {"kind": "initials", "from": short,
                       "to": " ".join(words[start_idx:start_idx+len(short)])}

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
    return bool(end and end <= today)


def _resolve_replacement_loc(loc, by_note_lid):
    """Resolve a replacement target loc (which may omit `lines`) against scanned hits."""
    if not isinstance(loc, dict):
        raise Incomplete("malformed replacement location")
    if "lines" in loc:
        return loc
    lid = loc.get("line_id")
    if not lid:
        return loc  # Leave unresolvable; follow() will fail closed as Incomplete.
    matches = by_note_lid.get((loc["vault"], loc["note"], lid), [])
    if len(matches) == 1 and matches[0]["checksum"] == loc["checksum"]:
        return matches[0]
    return loc


def started_hits(hits, today, scheduled=None):
    """Remove only visibly future links, before separating aliases and claims."""
    normalized = [normalize_superseded_by(hit) for hit in hits]
    by_note_lid = defaultdict(list)
    for hit in normalized:
        if is_line_hit(hit) and "lines" not in hit["loc"]:
            raise Incomplete("line hit missing line range")
        loc = hit["loc"]
        if "lines" in loc and loc.get("line_id"):
            by_note_lid[(loc["vault"], loc["note"], loc["line_id"])].append(loc)
    future = {location(hit["loc"]): start(hit) for hit in normalized
              if "lines" in hit["loc"] and start(hit) > today}
    for hit in normalized:
        if "lines" not in hit["loc"] or start(hit) > today:
            continue
        links = hit.get("superseded_by", [])
        if links and len(links) <= MAX_SUCCESSORS:
            resolved = [_resolve_replacement_loc(loc, by_note_lid) for loc in links]
            upcoming = [{"loc": loc, "effective_from": future[location(loc)]}
                        for loc in resolved if "lines" in loc and location(loc) in future]
            if upcoming and scheduled is not None:
                scheduled[location(hit["loc"])] = upcoming
            remaining = [loc for loc in resolved
                         if not ("lines" in loc and location(loc) in future)]
            if remaining != links:
                hit = dict(hit, superseded_by=remaining)
        yield hit


def follow(hit, lines):
    """Only the server's visible forward edges can join two claims (contract 4.4)."""
    chain = []
    while replacements := hit.get("superseded_by"):
        if len(replacements) != 1:
            raise Incomplete("replacement fork")
        target_loc = replacements[0]
        if "lines" not in target_loc:
            raise Incomplete("unresolvable replacement target missing line range")
        successor = lines.get(location(target_loc))
        if (not successor or project(successor["loc"]) != project(hit["loc"])
                or not start(successor)):
            raise Incomplete("missing, undated, or out-of-project replacement")
        if len(chain) == MAX_CHAIN or hit["loc"] in chain:
            raise Incomplete("replacement cycle or depth limit")
        chain.append(hit["loc"])
        hit = successor
    return hit, chain


def raw_note_project_tokens(note, meta=None):
    """Non-generic project/topic tokens visible in a non-source note's path and frontmatter."""
    if note.startswith("sources/"):
        return set()
    path = PurePosixPath(note)
    parts = [p for p in path.parent.parts if p not in ("", ".")] + [path.stem]
    toks = {
        tok for part in parts for tok in tokens(part)
        if len(tok) >= 2 and not tok.isdigit() and tok not in GENERIC_PATH_TOKENS
    }
    if meta:
        for field in ("title", "project"):
            for tok in tokens(meta.get(field, "")):
                if len(tok) >= 2 and not tok.isdigit() and tok not in GENERIC_PATH_TOKENS:
                    toks.add(tok)
    return toks


def differential_project_tokens(candidate_note_keys, note_meta):
    """Tokens that distinguish each competing candidate note from its competitors.

    Any token shared by all competing candidate notes (for example, a common parent
    directory) is excluded so it neither breaks ties nor depends on unrelated notes
    elsewhere in the vault.
    """
    per_note = {
        nk: raw_note_project_tokens(nk[1], note_meta.get(nk))
        for nk in candidate_note_keys
    }
    non_source = [toks for nk, toks in per_note.items() if not nk[1].startswith("sources/")]
    shared = set.intersection(*non_source) if len(non_source) > 1 else set()
    return {nk: toks - shared for nk, toks in per_note.items()}


def is_non_current_path(note):
    path = PurePosixPath(note)
    parts = [p for p in path.parent.parts if p not in ("", ".")] + [path.stem]
    return any(tok in NON_CURRENT_PATH_TOKENS for part in parts for tok in tokens(part))


def is_explicit_non_current_meta(meta):
    fm_status = meta.get("status", "").casefold()
    fm_type = meta.get("type", "").casefold()
    return fm_status in NON_CURRENT_FRONTMATTER or fm_type in ("archive", "draft")


def author_kind(hit):
    if "by" in hit and isinstance(hit["by"], dict):
        return hit["by"].get("kind")
    return hit.get("line", {}).get("author", {}).get("kind")


def collect_line_relations(lines, today, scoped=False):
    """Collect active endorsements and contradictions visible in the scanned lines.

    When duplicate line IDs exist in a vault or the scan is restricted by --project,
    defer resolution to authoritative server `links` edges rather than guessing by path.
    """
    by_vault_id = defaultdict(list)
    for key, hit in lines.items():
        lid = hit["loc"].get("line_id")
        if lid:
            by_vault_id[(hit["loc"]["vault"], lid)].append(key)

    endorsements = defaultdict(dict)   # target_key -> {source_key: (loc, is_human)}
    contradictions = defaultdict(dict)  # target_key -> {source_key: loc}
    ambiguous_targets = set()
    broken_contradiction_sources = set()
    broken_contradiction_targets = set()

    for key, hit in lines.items():
        line = hit.get("line")
        if not line or expired(hit, today):
            continue
        pointers = [p for p in line.get("pointers", [])
                    if p.get("resolved") and p.get("type") in ("endorses", "contradicts")]
        if not pointers:
            continue
        if hit.get("superseded_by"):
            # Superseded endorsements stop counting. For a contradiction, verify its
            # replacement resolves cleanly so a broken chain cannot silently clear a dispute.
            if any(p["type"] == "contradicts" for p in pointers):
                try:
                    follow(hit, lines)
                except Incomplete:
                    broken_contradiction_sources.add(key)
                    for p in pointers:
                        if p["type"] == "contradicts":
                            broken_contradiction_targets.add((hit["loc"]["vault"], p["line_id"]))
            continue
        is_human = author_kind(hit) == "human"
        for ptr in pointers:
            vid = (hit["loc"]["vault"], ptr["line_id"])
            matches = by_vault_id.get(vid, [])
            if not matches:
                continue
            if len(matches) > 1 or scoped:
                ambiguous_targets.add(vid)
                continue
            tkey = matches[0]
            if ptr["type"] == "endorses":
                endorsements[tkey][key] = (hit["loc"], is_human)
            else:
                contradictions[tkey][key] = hit["loc"]
    return (endorsements, contradictions, ambiguous_targets,
            broken_contradiction_sources, broken_contradiction_targets)


def match_tier_of(rank):
    if rank <= 1:
        return 0
    if rank <= 3:
        return 1
    if rank == 4:
        return 2
    if rank == 5:
        return 3
    if rank == 6:
        return 4
    return 5


def category_tier(category):
    if not category:
        return 1
    cat = category.casefold()
    if cat in AUTHORITATIVE_CATEGORIES:
        return 0
    if cat in RETIRED_OR_REVIEW_CATEGORIES:
        return 4
    if cat in TENTATIVE_CATEGORIES:
        return 3
    if cat in INFORMAL_CATEGORIES:
        return 2
    return 1


def evaluate_candidate(entry, query_set, note_tokens, endorsements, contradictions,
                       scheduled, note_meta, note_relations, write_evidence,
                       cited_source_notes):
    hit = entry["hit"]
    loc = hit["loc"]
    key = location(loc)
    note_key = (loc["vault"], loc["note"])
    line = hit.get("line")
    is_source_layer = loc["note"].startswith("sources/")
    missing_obs_meta = not is_source_layer and ("line_id" in loc or "by" in hit) and line is None
    is_context = int(entry["rank"] == 7)

    # 1. Visible project fit.
    direct_terms = sorted(query_set & note_tokens.get(note_key, set()))
    rel_info = note_relations.get(note_key, {})
    relation_terms = sorted((query_set & rel_info.get("project_terms", set())) - set(direct_terms))

    # 2. Active endorsements & contradictions on this specific line.
    line_endorsements = endorsements.get(key, {})
    human_endorse_locs = [eloc for eloc, is_human in line_endorsements.values() if is_human]
    all_endorse_locs = [eloc for eloc, _ in line_endorsements.values()]
    disputed_by = list(contradictions.get(key, {}).values())
    disputed = bool(disputed_by)

    # 3. Current status: layer, note status, category, provenance.
    fm = note_meta.get(note_key, {})
    note_superseded = bool(rel_info.get("superseded_by_note"))
    explicit_non_current_note = is_explicit_non_current_meta(fm) or note_superseded
    heuristic_non_current_path = not is_source_layer and is_non_current_path(loc["note"])
    note_non_current = explicit_non_current_note or heuristic_non_current_path
    cited_by_candidate = is_source_layer and note_key in cited_source_notes

    if line is not None:
        cat = line.get("category")
        cat_tier = category_tier(cat)
        if "provenance" not in line:
            prov = None
            prov_tier = 0
        else:
            prov = line.get("provenance")
            if prov == "stated" or (prov == "inferred" and human_endorse_locs):
                prov_tier = 0
            elif prov == "inferred":
                prov_tier = 1
            elif prov is None:
                prov_tier = 2
            elif prov == "hunch":
                prov_tier = 3
            else:
                prov_tier = 2
        has_evidence_fields = "sources" in line or "anchors" in line or "unsourced" in line
        resolved_sources = sum(1 for s in line.get("sources", []) if s.get("resolved"))
        unresolved_sources = sum(1 for s in line.get("sources", []) if not s.get("resolved"))
        intact_anchors = sum(1 for a in line.get("anchors", []) if a.get("drift") == "none")
        drifted_anchors = sum(1 for a in line.get("anchors", [])
                              if a.get("drift") in ("changed", "gone"))
        unresolved_anchors = sum(1 for a in line.get("anchors", [])
                                 if a.get("drift") == "unresolved")
        owner_fiat = bool(line.get("unsourced"))
        w_evidence = write_evidence.get(key, 0)
        has_intact_external = resolved_sources > 0 or intact_anchors > 0 or w_evidence > 0
        has_any_good = has_intact_external or owner_fiat
        has_broken = drifted_anchors > 0 or unresolved_anchors > 0 or unresolved_sources > 0
        if not has_evidence_fields:
            evidence_tier = 1
            evidence_defect = 0
        elif has_intact_external and not has_broken:
            evidence_tier = 2
            evidence_defect = 0
        elif owner_fiat and not has_broken:
            evidence_tier = 1
            evidence_defect = 0
        elif has_any_good and has_broken:
            evidence_tier = 0
            evidence_defect = 1
        else:
            evidence_tier = -1
            evidence_defect = 1
    else:
        cat = None
        cat_tier = 1
        prov = None
        prov_tier = 0
        resolved_sources = unresolved_sources = intact_anchors = drifted_anchors = 0
        unresolved_anchors = 0
        owner_fiat = False
        w_evidence = 0
        evidence_tier = 1
        evidence_defect = 0

    if line is not None and cat_tier == 4:
        authority_bucket = 4
    elif (disputed or explicit_non_current_note or cited_by_candidate or missing_obs_meta
          or (line is not None and (cat_tier == 3 or prov_tier >= 3))):
        authority_bucket = 3
    elif is_source_layer:
        authority_bucket = 2
    elif heuristic_non_current_path or (line is not None and (cat_tier == 2 or prov_tier in (1, 2))):
        authority_bucket = 1
    else:
        authority_bucket = 0

    supporting_note_rels = rel_info.get("supporting", [])
    has_supporting_note_rel = bool(supporting_note_rels)

    rank_key = (
        is_context,
        authority_bucket,
        -len(direct_terms),
        -len(relation_terms),
        evidence_defect,
        match_tier_of(entry["rank"]),
        -int(bool(human_endorse_locs)),
        -int(bool(all_endorse_locs)),
        cat_tier,
        -evidence_tier,
        -int(has_supporting_note_rel),
        entry["rank"],
        -entry["run"],
        entry["chain_len"],
    )

    layer = "source" if is_source_layer else ("derived" if line is not None else "plain")
    status_signals = {
        "layer": layer,
        "current": authority_bucket <= 2 and not disputed and not note_non_current and not missing_obs_meta,
        "disputed": disputed,
    }
    if cat is not None:
        status_signals["category"] = cat
    if prov is not None:
        status_signals["provenance"] = prov
    if missing_obs_meta:
        status_signals["missing_line_metadata"] = True
    if note_non_current:
        status_signals["non_current_note"] = True
    if note_superseded:
        status_signals["superseded_by_notes"] = rel_info["superseded_by_note"]
    if disputed_by:
        status_signals["disputed_by"] = disputed_by
    if key in scheduled:
        status_signals["scheduled_replacements"] = scheduled[key]

    relation_signals = {
        "human_endorsements": len(human_endorse_locs),
        "endorsements": len(all_endorse_locs),
        "resolved_sources": resolved_sources,
        "unresolved_sources": unresolved_sources,
        "intact_anchors": intact_anchors,
        "drifted_anchors": drifted_anchors,
        "unresolved_anchors": unresolved_anchors,
        "owner_fiat": owner_fiat,
        "write_evidence": w_evidence,
        "supporting_note_relations": len(supporting_note_rels),
    }
    if cited_by_candidate:
        relation_signals["cited_by_candidate"] = True

    signals = {
        "match": entry["reason"]["kind"],
        **({"match_run": entry["run"]} if entry["reason"]["kind"] == "all words" else {}),
        "project_fit": {
            "direct_terms": direct_terms,
            "relation_terms": relation_terms,
        },
        "status": status_signals,
        "relations": relation_signals,
    }
    return rank_key, signals, disputed, authority_bucket, disputed_by


def diff_dimensions(winner_key, competing_keys):
    dims = []
    for other in competing_keys:
        for idx, (left, right) in enumerate(zip(winner_key, other, strict=True)):
            if left != right:
                dim = RANK_DIMENSIONS[idx]
                if dim not in dims:
                    dims.append(dim)
                break
    return dims


def build_selection_explanation(entry, signals, beat_dims, competing_count):
    parts = [f"Matched via {signals['match']}"]
    fit_terms = signals["project_fit"]["direct_terms"] + signals["project_fit"]["relation_terms"]
    if fit_terms:
        parts.append(f"project fit ({', '.join(fit_terms)})")
    status = signals["status"]
    if status["layer"] == "derived":
        label = status.get("category", "observation")
        if status.get("provenance"):
            label = f"{status['provenance']} {label}"
        parts.append(label)
    elif status["layer"] == "source":
        parts.append("source line")
    rels = signals["relations"]
    rel_notes = []
    if rels["human_endorsements"]:
        rel_notes.append("human-endorsed")
    elif rels["endorsements"]:
        rel_notes.append("endorsed")
    if rels["resolved_sources"]:
        rel_notes.append("cited source")
    if rels["intact_anchors"]:
        rel_notes.append("intact code anchor")
    if rels["write_evidence"]:
        rel_notes.append("recorded read-set evidence")
    if rels["supporting_note_relations"]:
        rel_notes.append("supporting note relations")
    if rel_notes:
        parts.append(", ".join(rel_notes))
    if status.get("scheduled_replacements"):
        dates = ", ".join(r["effective_from"] for r in status["scheduled_replacements"])
        parts.append(f"scheduled replacement effective {dates} does not apply yet")
    sentence = "; ".join(parts) + "."
    if competing_count and beat_dims:
        sentence += (f" Outranked {competing_count} competing candidate(s) on "
                     + ", ".join(beat_dims) + ".")
    return sentence


def _resolve_end_keys(end, allowed_set, by_note_line_id, by_note_lines):
    """Resolve a link NoteLoc (by exact loc, physical lines, or line_id) against indexed keys."""
    has_lines = "lines" in end
    has_lid = "line_id" in end
    if has_lines and has_lid:
        key = location(end)
        return [key] if key in allowed_set else []
    if has_lines:
        return [
            k for k in by_note_lines.get((end["vault"], end["note"], tuple(end["lines"]), end["checksum"]), ())
            if k in allowed_set
        ]
    if has_lid:
        return [
            k for k in by_note_line_id.get((end["vault"], end["note"], end["line_id"]), ())
            if k in allowed_set
        ]
    return []


def enrich_candidates(search, ranked, raw_hits, lines, future_locs, inactive_locs,
                      endorsements, contradictions, ambiguous_targets,
                      broken_contradiction_sources, broken_contradiction_targets, today):
    """Inspect links and frontmatter for candidate notes within call and byte budgets."""
    if not isinstance(search, Search):
        candidate_vids = {
            (entry["hit"]["loc"]["vault"], entry["hit"]["loc"].get("line_id"))
            for entry in ranked.values() if entry["hit"]["loc"].get("line_id")
        }
        inc = bool(ambiguous_targets) or bool(broken_contradiction_targets & candidate_vids)
        return {}, {}, {}, set(), set(), inc

    non_context = [entry for entry in ranked.values() if entry["rank"] < 7]
    if not non_context:
        return {}, {}, {}, set(), set(), False

    contending_notes = []
    seen_notes = set()
    for entry in sorted(non_context, key=lambda e: (e["rank"], location(e["hit"]["loc"]))):
        nk = (entry["hit"]["loc"]["vault"], entry["hit"]["loc"]["note"])
        if nk not in seen_notes:
            seen_notes.add(nk)
            contending_notes.append(nk)

    incomplete = False
    if len(contending_notes) > MAX_INSPECT_NOTES:
        incomplete = True
        contending_notes = contending_notes[:MAX_INSPECT_NOTES]

    inspected_set = set(contending_notes)
    candidate_locs = {location(e["hit"]["loc"]) for e in ranked.values()}
    # `links` decides the line relations of inspected candidates. The disputes the
    # scan resolved are kept aside: one that `links` does not account for means
    # the two views of the same state disagree, and that is never a clean result.
    scan_disputes = {}
    dismissed_disputes = set()
    for ckey in candidate_locs:
        if (ckey[0], ckey[1]) in inspected_set:
            endorsements.pop(ckey, None)
            scan_disputes[ckey] = contradictions.pop(ckey, {})

    all_scanned_line_keys = set(lines) | future_locs | inactive_locs
    by_note_line_id = defaultdict(list)
    by_note_lines = defaultdict(list)
    for k in all_scanned_line_keys:
        if k[3]:
            by_note_line_id[(k[0], k[1], k[3])].append(k)
        by_note_lines[(k[0], k[1], k[2], k[4])].append(k)

    candidate_source_notes = {
        (e["hit"]["loc"]["vault"], e["hit"]["loc"]["note"])
        for e in ranked.values() if e["hit"]["loc"]["note"].startswith("sources/")
    }
    scanned_notes = {(hit["loc"]["vault"], hit["loc"]["note"]) for hit in raw_hits}
    notes_with_any_obs = {
        (hit["loc"]["vault"], hit["loc"]["note"])
        for hit in raw_hits
        if "lines" in hit["loc"] and not hit["loc"]["note"].startswith("sources/")
    }
    active_non_source_notes = {
        (hit["loc"]["vault"], hit["loc"]["note"])
        for hit in lines.values()
        if not hit["loc"]["note"].startswith("sources/")
        and not expired(hit, today)
        and not hit.get("superseded_by")
    }
    active_alias_notes = {
        (hit["loc"]["vault"], hit["loc"]["note"])
        for hit in started_hits(raw_hits, today)
        if not hit["loc"]["note"].startswith("sources/")
        and ALIAS.fullmatch(claim(hit))
        and not hit.get("superseded_by") and not expired(hit, today)
    }
    # A non-source scanned note is active if it holds an active observation/alias,
    # or if it is a relation-only note with no observations at all.
    active_relation_notes = (
        active_non_source_notes
        | active_alias_notes
        | {nk for nk in scanned_notes if not nk[1].startswith("sources/") and nk not in notes_with_any_obs}
    )

    note_meta = {}
    # Kept on the search, so that ranking again after a retired alias costs no call twice.
    meta_cache = search.meta_cache
    links_cache = search.links_cache
    note_relations = defaultdict(
        lambda: {"project_terms": set(), "supporting": [], "superseded_by_note": []}
    )
    write_evidence = defaultdict(int)
    seen_evidence = set()
    cited_source_notes = set()
    retired_alias_notes = set()

    def get_meta(nk):
        if nk in meta_cache:
            return meta_cache[nk]
        meta = search.frontmatter(nk[0], nk[1])
        meta_cache[nk] = meta
        return meta

    def get_links(nk):
        if nk in links_cache:
            return links_cache[nk]
        edges = search.links(nk[0], nk[1])
        links_cache[nk] = edges
        return edges

    def note_supersession(nk):
        """1-hop note-level supersession of a supporting, review or alias note.

        "superseded" when a scanned, active, explicitly current note replaces it,
        "unverified" when a replacement exists that this scan cannot judge, else "none".
        """
        state = "none"
        for edge in get_links(nk):
            if edge["kind"] != "relation":
                continue
            src = edge["from"]
            dst = edge["to"]
            if not (isinstance(src, dict) and isinstance(dst, dict)
                    and "note" in src and "note" in dst and "line_id" not in src):
                continue
            src_note = (src["vault"], src["note"])
            dst_note = (dst["vault"], dst["note"])
            if src_note == dst_note:
                continue
            lname = edge.get("name", "").casefold()
            replacer = None
            if lname in NOTE_SUPERSEDES_OUT and dst_note == nk:
                replacer = src_note
            elif lname in NOTE_SUPERSEDED_OUT and src_note == nk:
                replacer = dst_note
            if replacer is None:
                continue
            if replacer not in scanned_notes or replacer not in active_relation_notes:
                state = "unverified"
                continue
            if not is_explicit_non_current_meta(get_meta(replacer)):
                return "superseded"
        return state

    def supporting_note_is_current(nk):
        """For positive endorsement or relation credit: non-archived, non-superseded.

        A replacement that cannot be verified withholds the credit.
        """
        if nk[1].startswith("sources/") or is_non_current_path(nk[1]):
            return False
        if is_explicit_non_current_meta(get_meta(nk)):
            return False
        return note_supersession(nk) == "none"

    def alias_note_state(nk):
        """Dropping vocabulary hides a decision, so "retired" needs a verified reason."""
        if nk[1].startswith("sources/") or is_non_current_path(nk[1]):
            return "retired"
        if is_explicit_non_current_meta(get_meta(nk)):
            return "retired"
        return {"none": "current", "superseded": "retired",
                "unverified": "unverified"}[note_supersession(nk)]

    def dispute_note_state(nk):
        """Dismissing a dispute lets a line be selected, so only explicit status counts.

        A path that merely looks old does not retire a contradiction.
        """
        if is_explicit_non_current_meta(get_meta(nk)):
            return "retired"
        return {"none": "current", "superseded": "retired",
                "unverified": "unverified"}[note_supersession(nk)]

    def replacer_note_is_explicitly_current(nk):
        """For explicit note-level supersession: check explicit frontmatter, not path heuristics."""
        if nk[1].startswith("sources/"):
            return False
        return not is_explicit_non_current_meta(get_meta(nk))

    # Verify alias source notes used by any candidate; retired alias vocabulary cannot
    # select. The caller ranks again without it, so nothing below is kept in that case.
    for entry in ranked.values():
        if entry["reason"].get("kind") == "recorded alias":
            alias_loc = entry["reason"].get("source")
            if isinstance(alias_loc, dict) and "note" in alias_loc:
                alias_nk = (alias_loc["vault"], alias_loc["note"])
                state = alias_note_state(alias_nk)
                if state == "retired":
                    retired_alias_notes.add(alias_nk)
                elif state == "unverified":
                    # A replacement outside the scan may or may not stand. That is
                    # missing data, not a negative result.
                    incomplete = True
    if retired_alias_notes:
        return {}, {}, {}, set(), retired_alias_notes, incomplete

    for vault, note in contending_notes:
        nk = (vault, note)
        edges = get_links(nk)
        if not note.startswith("sources/"):
            note_meta[nk] = get_meta(nk)
        seen_supporting = set()
        seen_superseded_by = set()
        for edge in edges:
            kind = edge["kind"]
            src = edge["from"]
            dst = edge["to"]
            if kind == "evidence" and isinstance(src, dict) and "note" in src:
                dst_sig = json.dumps(dst, sort_keys=True)
                for skey in _resolve_end_keys(src, candidate_locs, by_note_line_id, by_note_lines):
                    ev_key = (skey, dst_sig)
                    if ev_key not in seen_evidence:
                        seen_evidence.add(ev_key)
                        write_evidence[skey] += 1
                continue
            if kind != "relation":
                continue
            name = edge.get("name", "")
            if (name in ("endorses", "contradicts") and isinstance(src, dict)
                    and isinstance(dst, dict) and "note" in src and "note" in dst):
                if ("line_id" not in src and "lines" not in src) or (
                        "line_id" not in dst and "lines" not in dst):
                    if name == "contradicts" and (dst["vault"], dst["note"]) == nk:
                        incomplete = True
                    continue
                dkeys = _resolve_end_keys(dst, candidate_locs, by_note_line_id, by_note_lines)
                if not dkeys:
                    if (name == "contradicts" and (dst["vault"], dst["note"]) == nk
                            and not _resolve_end_keys(dst, all_scanned_line_keys,
                                                      by_note_line_id, by_note_lines)):
                        incomplete = True
                    continue
                skeys = _resolve_end_keys(src, all_scanned_line_keys, by_note_line_id, by_note_lines)
                if not skeys:
                    if name == "contradicts":
                        incomplete = True
                    continue
                if any(sk in broken_contradiction_sources for sk in skeys):
                    if name == "contradicts":
                        incomplete = True
                    continue
                # Verify any superseded contradiction source has a clean replacement chain,
                # even when its search `pointers` field was empty.
                if name == "contradicts":
                    broken_sup = False
                    for sk in skeys:
                        if sk in lines and not expired(lines[sk], today) and lines[sk].get("superseded_by"):
                            try:
                                follow(lines[sk], lines)
                            except Incomplete:
                                broken_sup = True
                                break
                    if broken_sup:
                        incomplete = True
                        continue
                active_skeys = [
                    sk for sk in skeys
                    if sk not in future_locs and sk not in inactive_locs
                    and sk in lines and not expired(lines[sk], today)
                    and not lines[sk].get("superseded_by")
                ]
                if not active_skeys:
                    continue
                if len(active_skeys) > 1:
                    if name == "contradicts":
                        incomplete = True
                    continue
                skey = active_skeys[0]
                src_hit = lines[skey]
                src_loc = src_hit["loc"]
                if name == "endorses":
                    edge_kind = edge.get("by", {}).get("kind")
                    hit_kind = author_kind(src_hit)
                    if edge_kind is not None and hit_kind is not None and edge_kind != hit_kind:
                        raise Incomplete("conflicting author metadata on endorsement")
                    if not supporting_note_is_current((src_loc["vault"], src_loc["note"])):
                        continue
                    is_human = (hit_kind == "human") if hit_kind is not None else (edge_kind == "human")
                    for dkey in dkeys:
                        endorsements[dkey][skey] = (src_loc, is_human)
                else:
                    state = dispute_note_state((src_loc["vault"], src_loc["note"]))
                    if state == "retired":
                        dismissed_disputes.update((dkey, skey) for dkey in dkeys)
                        continue
                    if state == "unverified":
                        incomplete = True
                        continue
                    for dkey in dkeys:
                        contradictions[dkey][skey] = src_loc
            elif name == "src" and isinstance(src, dict) and isinstance(dst, dict) and "note" in src and "note" in dst:
                if _resolve_end_keys(src, candidate_locs, by_note_line_id, by_note_lines):
                    dst_note = (dst["vault"], dst["note"])
                    if dst_note in candidate_source_notes:
                        cited_source_notes.add(dst_note)
            elif (isinstance(src, dict) and isinstance(dst, dict)
                  and "note" in src and "note" in dst and "line_id" not in src):
                # Note-level ## Relations line (no line_id on source).
                src_note = (src["vault"], src["note"])
                dst_note = (dst["vault"], dst["note"])
                if src_note == dst_note:
                    continue
                lname = name.casefold()
                if lname in NOTE_SUPERSEDES_OUT and dst_note == nk:
                    if src_note not in scanned_notes or src_note not in active_relation_notes:
                        incomplete = True
                    elif replacer_note_is_explicitly_current(src_note):
                        if src_note not in seen_superseded_by:
                            seen_superseded_by.add(src_note)
                            note_relations[nk]["superseded_by_note"].append(
                                {"vault": src_note[0], "note": src_note[1]}
                            )
                    continue
                if lname in NOTE_SUPERSEDED_OUT and src_note == nk:
                    if dst_note not in scanned_notes or dst_note not in active_relation_notes:
                        incomplete = True
                    elif replacer_note_is_explicitly_current(dst_note):
                        if dst_note not in seen_superseded_by:
                            seen_superseded_by.add(dst_note)
                            note_relations[nk]["superseded_by_note"].append(
                                {"vault": dst_note[0], "note": dst_note[1]}
                            )
                    continue
                if lname not in POSITIVE_NOTE_RELATIONS:
                    continue
                other = dst_note if src_note == nk else src_note
                if other not in active_non_source_notes or not supporting_note_is_current(other):
                    continue
                rel_key = (name, other)
                if rel_key not in seen_supporting:
                    seen_supporting.add(rel_key)
                    note_relations[nk]["supporting"].append(
                        {"name": name, "note": other[1], "vault": other[0]}
                    )
                    note_relations[nk]["project_terms"].update(
                        raw_note_project_tokens(other[1], get_meta(other))
                    )

    for ckey, sources in scan_disputes.items():
        for skey in sources:
            if skey not in contradictions.get(ckey, {}) and (ckey, skey) not in dismissed_disputes:
                incomplete = True

    return (note_meta, note_relations, write_evidence,
            cited_source_notes, retired_alias_notes, incomplete)


def rank_matches(query, capitals, lines, aliases, today, include_context=True):
    """Rank the scanned lines for one query with the given alias vocabulary."""
    ranked = {}
    wanted = set(query)
    direct = {}
    fragments = []
    incomplete = False
    for hit in lines.values():
        source = hit["loc"]
        text = claim(hit)
        words = tokens(text)
        evidence = match(query, text, words, aliases.get(project(source), ()), capitals)
        if not evidence:
            shared = wanted.intersection(words)
            if not shared:
                continue
            if not hit.get("superseded_by"):
                if include_context and not expired(hit, today) and 2 * len(shared) >= len(wanted):
                    fragments.append((hit, text, sorted(shared)))
                continue
        try:
            dest, chain = follow(hit, lines)
        except Incomplete:
            # The scan was complete. Only this path lacks usable evidence.
            incomplete = True
            continue
        if expired(dest, today):
            continue
        loc = dest["loc"]
        key = location(loc)
        if evidence:
            rank, reason = evidence
            reason = dict(reason)
            reason.setdefault("source", source)
            if rank <= 1:
                if chain:
                    rank += 2
                else:
                    direct.setdefault(key[:2], loc)
        else:
            # A former name and a new qualifier can live on different lines.
            # Require every missing word on this path's destination.
            missing = wanted - shared
            if not chain or not missing.issubset(tokens(claim(dest))):
                continue
            rank = 6
            reason = {"kind": "replacement", "source": source,
                      "from": sorted(shared), "to": sorted(missing)}
        entry = {
            "rank": rank,
            "run": phrase_run(query, words) if reason["kind"] == "all words" else 0,
            "chain_len": len(chain),
            "hit": dest,
            "text": claim(dest),
            "reason": reason,
            "chain": chain,
        }
        if key not in ranked or (rank, -entry["run"], len(chain)) < (
                ranked[key]["rank"], -ranked[key]["run"], ranked[key]["chain_len"]):
            ranked[key] = entry

    # Words search can also return other lines of a note holding the full
    # query. Keep that context below all matches, without inferring a rename.
    for frag_hit, text, shared in fragments:
        loc = frag_hit["loc"]
        key = location(loc)
        if key[:2] in direct and key not in ranked:
            reason = {"kind": "same note", "source": direct[key[:2]], "terms": shared}
            ranked[key] = {
                "rank": 7,
                "run": 0,
                "chain_len": 0,
                "hit": frag_hit,
                "text": text,
                "reason": reason,
                "chain": [],
            }
    return ranked, incomplete


def find(search, question, *, include_context=True):
    if len(question.encode()) > 256:
        raise ValueError("query too long")
    query = tokens(question)
    capitals = {w.lower() for w in re.findall(r"\b[A-Z]{2,6}\b", question)}
    if not query or len(query) > 16:
        raise ValueError("use 1 to 16 words")

    # A complete, scoped scan supplies both the vocabulary and the only lines
    # eligible for ranking. Nothing learned here survives this invocation.
    raw_hits = [normalize_superseded_by(hit) for hit in search.hits(".", "regex")]
    for hit in raw_hits:
        if is_line_hit(hit) and "lines" not in hit["loc"]:
            raise Incomplete("line hit missing line range")
    today = date.today().isoformat()
    future_locs = {location(hit["loc"]) for hit in raw_hits
                   if "lines" in hit["loc"] and start(hit) > today}
    explicit_project = search.project if isinstance(getattr(search, "project", None), str) else None
    scheduled = {}
    lines = {}
    inactive_locs = set()
    aliases = defaultdict(list)
    for hit in started_hits(raw_hits, today, scheduled):
        loc = hit["loc"]
        text = claim(hit)
        declaration = ALIAS.fullmatch(text)
        if declaration:
            if not hit.get("superseded_by") and not expired(hit, today):
                left, right = map(tokens, declaration.groups())
                pairs = aliases[project(loc)]
                if len(pairs) >= 64:
                    raise Incomplete("alias budget exceeded")
                if left and right:
                    pairs.extend([(left, right, loc), (right, left, loc)])
            else:
                inactive_locs.add(location(loc))
            continue
        key = location(loc)
        lines[key] = hit
        if expired(hit, today) or hit.get("superseded_by"):
            inactive_locs.add(key)

    (scan_endorsements, scan_contradictions, ambiguous_targets,
     broken_contradiction_sources, broken_contradiction_targets) = collect_line_relations(
        lines, today, scoped=explicit_project is not None
    )

    wanted = set(query)
    # Vocabulary from a retired note is no evidence. Rank again without it, so a
    # declaration that still stands (or another kind of match) is not hidden by it,
    # and so nothing a dropped candidate cited or disputed reaches the ranking.
    retired_alias_notes = set()
    while True:
        usable = {
            proj: [pair for pair in pairs
                   if (pair[2]["vault"], pair[2]["note"]) not in retired_alias_notes]
            for proj, pairs in aliases.items()
        }
        ranked, incomplete = rank_matches(query, capitals, lines, usable, today, include_context)
        candidate_vault_ids = {
            (entry["hit"]["loc"]["vault"], entry["hit"]["loc"].get("line_id"))
            for entry in ranked.values() if entry["hit"]["loc"].get("line_id")
        }
        relevant_ambiguous = ambiguous_targets & candidate_vault_ids
        endorsements = defaultdict(dict, {k: dict(v) for k, v in scan_endorsements.items()})
        contradictions = defaultdict(dict, {k: dict(v) for k, v in scan_contradictions.items()})
        (note_meta, note_relations, write_evidence, cited_sources,
         newly_retired, enrich_incomplete) = enrich_candidates(
            search, ranked, raw_hits, lines, future_locs, inactive_locs,
            endorsements, contradictions, relevant_ambiguous,
            broken_contradiction_sources, broken_contradiction_targets, today
        )
        if not newly_retired:
            break
        retired_alias_notes |= newly_retired
    incomplete = incomplete or enrich_incomplete

    candidate_note_keys = {(e["hit"]["loc"]["vault"], e["hit"]["loc"]["note"])
                           for e in ranked.values()}
    note_tokens = differential_project_tokens(candidate_note_keys, note_meta)

    evaluated = {}
    for key, entry in ranked.items():
        rkey, signals, disputed, bucket, disputed_by = evaluate_candidate(
            entry, wanted, note_tokens, endorsements, contradictions, scheduled,
            note_meta, note_relations, write_evidence, cited_sources
        )
        candidate = {
            "loc": entry["hit"]["loc"],
            "text": entry["text"],
            "reason": entry["reason"],
            "signals": signals,
        }
        if entry["chain"]:
            candidate["replaces"] = entry["chain"]
        evaluated[key] = (rkey, candidate, signals, disputed, bucket, disputed_by)

    ordered_keys = sorted(evaluated, key=lambda key: (evaluated[key][0], key))
    top_keys = ordered_keys[:5]
    top_candidates = [evaluated[key][1] for key in top_keys]

    if not ordered_keys:
        if incomplete:
            raise Incomplete("incomplete coverage with no surviving candidates")
        return {
            "current_answer": None,
            "decision": "abstain",
            "outcome": "no_match",
            "missing_data": False,
            "ambiguous": False,
            "first": None,
            "first_choice": {
                "decision": "abstain",
                "reason": "no_match",
                "explanation": "Complete visible scan found no active matching decision.",
            },
            "competing": [],
            "candidates": [],
        }

    top_key = ordered_keys[0]
    top_rkey, top_cand, top_signals, top_disputed, top_bucket, top_disputed_by = evaluated[top_key]
    tied_keys = [key for key in ordered_keys if evaluated[key][0] == top_rkey]

    if incomplete:
        return {
            "current_answer": None,
            "decision": "abstain",
            "outcome": "incomplete",
            "missing_data": True,
            "incomplete": True,
            "ambiguous": len(ordered_keys) > 1,
            "first": None,
            "first_choice": {
                "decision": "abstain",
                "reason": "incomplete_coverage",
                "explanation": (
                    "Coverage is incomplete due to a broken replacement path or unverified "
                    "relation; abstaining from a first choice while returning independently "
                    "supported candidates separately."
                ),
            },
            "competing": top_candidates,
            "candidates": top_candidates,
        }

    if top_disputed or top_bucket >= 3 or top_rkey[0] == 1:
        competing = list(top_candidates)
        if top_disputed:
            # The other side of the dispute is evidence about the leader. A line that
            # did not match the query is not a candidate, so it is shown here only.
            evidence = [
                {"loc": cloc, "text": claim(lines[location(cloc)]),
                 "reason": {"kind": "contradiction", "source": cloc}}
                for cloc in top_disputed_by[:5] if location(cloc) in lines
            ]
            fc = {
                "decision": "abstain",
                "reason": "disputed",
                "disputed_by": top_disputed_by,
                "dispute_evidence": evidence,
                "explanation": (
                    "Top candidate is actively contradicted by another visible observation; "
                    "abstaining from a first choice and returning competing evidence separately."
                ),
            }
        else:
            fc = {
                "decision": "abstain",
                "reason": "non_current_status",
                "explanation": (
                    "No candidate has settled current decision status (only tentative, "
                    "archived, hunch, review, or retired lines matched); abstaining from "
                    "a first choice and returning competing candidates separately."
                ),
            }
        return {
            "current_answer": None,
            "decision": "abstain",
            "outcome": "abstained",
            "missing_data": False,
            "ambiguous": len(competing) > 1,
            "first": None,
            "first_choice": fc,
            "competing": competing,
            "candidates": list(competing),
        }

    if len(tied_keys) > 1:
        return {
            "current_answer": None,
            "decision": "abstain",
            "outcome": "abstained",
            "missing_data": False,
            "ambiguous": True,
            "first": None,
            "first_choice": {
                "decision": "abstain",
                "reason": "tied_evidence",
                "tied_count": len(tied_keys),
                "explanation": (
                    f"{len(tied_keys)} competing candidates tied on visible project fit, "
                    "current status, match evidence, and supporting relations; narrow with "
                    "--project or inspect competing candidates."
                ),
            },
            "competing": top_candidates,
            "candidates": top_candidates,
        }

    competing = top_candidates[1:]
    competing_rkeys = [evaluated[key][0] for key in top_keys[1:]]
    beat_dims = diff_dimensions(top_rkey, competing_rkeys) if competing_rkeys else []
    explanation = build_selection_explanation(
        ranked[top_key], top_signals, beat_dims, len(competing)
    )
    first_choice = {
        "decision": "select",
        "reason": "ranked_first",
        "explanation": explanation,
        "signals": top_signals,
    }
    if beat_dims:
        first_choice["beat_competing_on"] = beat_dims

    return {
        "current_answer": None,
        "decision": "select",
        "outcome": "selected",
        "missing_data": False,
        "ambiguous": len(ordered_keys) > 1,
        "first": top_cand,
        "first_choice": first_choice,
        "competing": competing,
        "candidates": top_candidates,
    }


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
    except Incomplete as exc:
        parser.error(f"missing or incomplete data (not a negative result): {exc}")
    except (OSError, RuntimeError, KeyError, ValueError) as exc:
        parser.error(f"invalid query or server error: {exc}")
    print(json.dumps(answer, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
