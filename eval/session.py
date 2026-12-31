#!/usr/bin/env python3
"""A real MCP session against the release binary, the way an assistant would use it.

    python3 eval/session.py <root> --out answers.json      # ask, write, record
    python3 eval/session.py <root> --replay answers.json   # ask the read calls again, compare

Python standard library only. The session initialises, compares `tools/list` with the
contract's tool file, and asks the calls below across all eight tools; every answer is
checked against the response shapes of docs/CONTRACT.md (eval/mcp.py). It writes through
`note_append`, checks that `read`, `search` and `links` then serve the new lines, that
the author id and the write-log entry are what the contract says, and that a write with
a stale checksum is refused.

The root is the one eval/setup_root.py builds, of config schema 2. The caller is
`person:alex > agent:claude-code`, the notes are in the vault `team/tooling`, and the
session also asks what version 2 of the contract adds: the `vault` arguments, a vault
outside the caller's reach, a write to the caller's own vault, and a title held by two
vaults.

The run fails (exit 1) on any problem. An answer that differs from the contract in a
way already written down in `KNOWN` is printed and counted and does not fail the run;
an entry of `KNOWN` that no longer happens does, so the list cannot go stale.

`--replay` is the standing test on real data: after rebuilding `index/rattle-v1/`, every
answer except those of `status` and `note_append` must come back identical, cursors
included. Because the session's own writes change the vault, the answers compared are
the ones given when every read call was asked again at the end of the session.
"""

import argparse
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mcp  # noqa: E402
import setup_root  # noqa: E402

BINARY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "target", "release", "exograph")

MEMCHR = "github.com/BurntSushi/memchr"
AHO = "github.com/BurntSushi/aho-corasick"
CLICK = "github.com/pallets/click"
PFLAG = "github.com/spf13/pflag"
COBRA = "github.com/spf13/cobra"
KY = "github.com/sindresorhus/ky"
GSON = "github.com/google/gson"
CJSON = "github.com/DaveGamble/cJSON"
SESSION_NOTE = "projects/eval-session.md"
PRIVATE_NOTE = "projects/eval-private.md"
SESSION_TITLE = "Eval Session"
MODEL = "anthropic/claude-fable-5-2"
CHAIN = ["person:alex", "agent:claude-code"]
OWNERS = {"agent:claude-code": "person:alex"}

# Where an answer differs from the contract and the difference is known and written
# down (docs/EVAL.md, "Found and not fixed"): (tool, the checker's message, what it is).
KNOWN = [
    ("note_append", "note_append: unknown field 'vault'",
     "note_append answers with a `vault` field that AppendResult (contract 3.2 and 7.6) does not list"),
]


def author_id(author, salt=None):
    """Contract 7.5: the first 8 hex digits of the SHA-256 of the nine lines."""
    chain = author.get("chain") or []
    owners = author.get("owners") or {}
    lines = [
        "exograph-author/2",
        "kind=%s" % author.get("kind", ""),
        "chain=%s" % " > ".join(chain),
        "owners=%s" % "; ".join("%s=%s" % (a, owners[a]) for a in chain if a in owners),
        "identity_trust=%s" % author.get("identity_trust", ""),
        "model=%s" % author.get("model", ""),
        "model_trust=%s" % author.get("model_trust", ""),
        "harness=%s" % author.get("harness", ""),
        "harness_trust=%s" % author.get("harness_trust", ""),
    ]
    if salt:
        lines.append("salt=%s" % salt)
    return hashlib.sha256("".join(l + "\n" for l in lines).encode()).hexdigest()[:8]


class Session:
    def __init__(self, server, root):
        self.server = server
        self.root = root
        self.records = []     # {label, tool, args, ok, body}
        self.problems = []    # strings
        self.known = [0] * len(KNOWN)
        self.reach = None     # the vaults `status` says the caller reads

    def vault_dir(self, vault):
        """Where a vault is on disk: contract 7.2."""
        return os.path.join(self.root, "vaults", *vault.split("/"))

    def shape(self, label, tool, args, ok, body):
        for e in mcp.check(tool, args, ok, body):
            for i, (known_tool, message, _) in enumerate(KNOWN):
                if tool == known_tool and e == message:
                    self.known[i] += 1
                    break
            else:
                self.problems.append("%s: contract shape: %s" % (label, e))
        # 7.3: an answer never names a vault outside the caller's reach.
        if ok and self.reach is not None:
            named = set(body.get("vaults") or []) | {l.get("vault") for l in mcp.note_locs(body)}
            for vault in sorted(named - set(self.reach), key=str):
                self.problems.append("%s: names vault %r, which is outside the reach %r" % (
                    label, vault, self.reach))

    def ask(self, label, tool, args, expect_ok=True):
        ok, body, took = self.server.call(tool, args)
        self.records.append({"label": label, "tool": tool, "args": args, "ok": ok, "body": body})
        self.shape(label, tool, args, ok, body)
        if ok != expect_ok:
            self.problems.append("%s: expected %s, got %s" % (
                label, "success" if expect_ok else "an error", json.dumps(body)[:300]))
        print("  %-58s %-11s %s %7.1f ms %8d bytes" % (
            label[:58], tool, "ok " if ok else "ERR", took * 1000, len(json.dumps(body))))
        return body

    def expect(self, label, condition, detail=""):
        if not condition:
            self.problems.append("%s: %s" % (label, detail or "expectation failed"))


def run(s):
    d = "detailed"

    # -- getting oriented, and who the server says is calling (contract 7.6)
    first = s.ask("status", "status", {})
    server = first.get("server", {})
    s.reach = server.get("vaults")
    s.expect("status", server.get("chain") == CHAIN and server.get("identity_trust") == "local"
             and server.get("agent") == "claude-code",
             "the caller is %s over stdio: %r" % (" > ".join(CHAIN), server))
    # 7.3: alex reaches org, the team's vault, alex's own, and, to read only, the vault
    # of the agent alex owns. The default vault of a write comes first.
    s.expect("status", server.get("principal") == "example"
             and server.get("vaults") == ["agent/claude-code", "org", "person/alex", "team/tooling"],
             "the reach of person:alex: %r" % server)
    write_vaults = server.get("write_vaults") or []
    s.expect("status", write_vaults[:1] == ["person/alex"]
             and sorted(write_vaults) == ["org", "person/alex", "team/tooling"],
             "writes reach org, person/alex and team/tooling, person/alex first: %r" % write_vaults)
    st = s.ask("status, detailed", "status", {"verbosity": d})
    s.expect("status, detailed", len(st.get("repos", [])) == 8, "eight repositories")
    heads = {r["repo"]: r["indexed"] for r in st.get("repos", [])}
    root = s.ask("map of the root", "map", {})
    s.expect("map of the root", root.get("kind") == "root")
    s.ask("map of an organisation", "map", {"node": "github.com/spf13"})
    s.ask("map of a repository, detailed", "map", {"node": COBRA, "verbosity": d})
    s.ask("map of a directory", "map", {"node": CLICK + "/src/click", "verbosity": d})

    # -- where is X defined and who calls it
    defs = s.ask("definitions of Execute in cobra", "symbol",
                 {"op": "definitions", "name": "Execute", "repo": [COBRA]})
    s.expect("definitions of Execute in cobra",
             any(x["loc"].get("symbol") == "Command.Execute" for x in defs.get("symbols", [])),
             "Command.Execute is among them")
    body = s.ask("read Command.Execute", "read",
                 {"repo": COBRA, "path": "command.go", "symbol": "Command.Execute", "verbosity": d})
    s.expect("read Command.Execute", "func (c *Command) Execute() error" in body.get("text", ""))
    callers = s.ask("callers of ExecuteC, two hops", "symbol",
                    {"op": "callers", "name": "Command.ExecuteC", "depth": 2, "verbosity": d})
    s.expect("callers of ExecuteC, two hops", len(callers.get("edges", [])) > 0, "some caller")
    s.ask("callees of Command.ExecuteC", "symbol",
          {"op": "callees", "name": "Command.ExecuteC", "repo": [COBRA], "limit": 10})
    refs = s.ask("references to cJSON_Parse", "symbol",
                 {"op": "references", "name": "cJSON_Parse", "limit": 5})
    if refs.get("more"):
        s.ask("references to cJSON_Parse, page 2", "symbol",
              {"op": "references", "name": "cJSON_Parse", "limit": 5, "cursor": refs["cursor"]})
    s.ask("outline of pflag's flag.go", "symbol", {"op": "outline", "repo": [PFLAG], "path": "flag.go"})
    s.ask("definitions of toJson, methods only", "symbol",
          {"op": "definitions", "name": "toJson", "kind": ["method"], "verbosity": d, "limit": 5})
    s.ask("definitions named Ky in TypeScript", "symbol", {"op": "definitions", "name": "Ky", "repo": [KY]})

    # -- searching
    hits = s.ask("literal find_iter in aho-corasick", "search",
                 {"query": "find_iter", "mode": "literal", "scope": ["code"], "repo": [AHO], "limit": 10})
    s.expect("literal find_iter in aho-corasick", len(hits.get("hits", [])) == 10 and hits.get("more"))
    s.ask("literal find_iter, page 2", "search",
          {"query": "find_iter", "mode": "literal", "scope": ["code"], "repo": [AHO], "limit": 10,
           "cursor": hits.get("cursor", "x")})
    s.ask("words: prefilter memchr", "search", {"query": "prefilter memchr", "verbosity": d, "limit": 5})
    s.ask("regex over Rust", "search",
          {"query": r"fn \w+_iter\(", "mode": "regex", "scope": ["code"], "lang": ["rust"], "limit": 5})
    s.ask("TODO counted per repository", "search",
          {"query": "TODO", "mode": "literal", "case_sensitive": True, "scope": ["code"], "group_by": "repo"})
    s.ask("functions matching parse, in C", "search",
          {"query": "parse", "scope": ["code"], "kind": ["function"], "lang": ["c"], "limit": 5})
    s.ask("notes about the legacy cache", "search", {"query": "legacy cache", "scope": ["notes"], "verbosity": d})
    s.ask("commit messages about a panic", "search",
          {"query": "panic", "scope": ["commits"], "repo": [MEMCHR, AHO], "limit": 5})
    s.ask("diffs that mention ExecuteContext", "search",
          {"query": "ExecuteContext", "mode": "literal", "scope": ["diffs"], "repo": [COBRA], "limit": 3})
    s.ask("code as of 2022-12-31", "search",
          {"query": "memrchr", "mode": "literal", "scope": ["code"], "repo": [MEMCHR],
           "as_of": "2022-12-31", "limit": 5})
    s.ask("a filter no scope has", "search",
          {"query": "retry", "scope": ["code", "notes"], "lang": ["go"], "limit": 3})

    # -- what changed under this path last quarter
    log = s.ask("memchr src last quarter", "history",
                {"op": "log", "repo": [MEMCHR], "path": "src", "since": "2026-07-01", "until": "2026-09-30"})
    s.expect("memchr src last quarter", len(log.get("resolved", [])) == 2, "since and until are resolved")
    s.ask("every repository last quarter", "history",
          {"op": "log", "since": "2026-07-01", "until": "2026-09-30", "limit": 10})
    s.ask("click activity by month", "history",
          {"op": "activity", "repo": [CLICK], "path": "src/click", "group_by": "month", "since": "2026-01-01"})
    s.ask("gson activity by author", "history",
          {"op": "activity", "repo": [GSON], "group_by": "author", "since": "2026-01-01", "limit": 5})
    blame = s.ask("blame of cJSON_Parse", "history",
                  {"op": "blame", "repo": [CJSON], "path": "cJSON.c", "lines": [1227, 1230]})
    s.expect("blame of cJSON_Parse", blame.get("blame", [{}])[0].get("lines", [0])[0] == 1227)
    s.ask("pickaxe for cJSON_ParseWithLength", "history",
          {"op": "pickaxe", "repo": [CJSON], "query": "cJSON_ParseWithLength(", "limit": 5})
    sym_log = s.ask("log of Command.Execute", "history",
                    {"op": "log", "repo": [COBRA], "path": "command.go", "symbol": "Command.Execute"})
    s.ask("two commits in detail", "history",
          {"op": "log", "repo": [PFLAG], "limit": 2, "verbosity": d})
    s.ask("all reachable commits of ky", "history",
          {"op": "log", "repo": [KY], "first_parent": False, "limit": 5})
    if sym_log.get("commits"):
        commit = sym_log["commits"][0]["loc"]["commit"]
        s.ask("the diff of that commit", "read",
              {"repo": COBRA, "commit": commit, "path": "command.go", "max_lines": 60, "verbosity": d})

    # -- which repositories depend on package P
    dependents = s.ask("who depends on memchr", "links", {"repo": MEMCHR, "direction": "in", "kind": ["package"]})
    s.expect("who depends on memchr",
             any(e["from"].get("repo") == AHO for e in dependents.get("edges", [])),
             "aho-corasick requires memchr")
    out = s.ask("what cobra depends on", "links", {"repo": COBRA, "direction": "out", "verbosity": d})
    s.expect("what cobra depends on",
             any(e["to"].get("repo") == PFLAG for e in out.get("edges", [])), "cobra requires pflag")
    s.ask("pflag's dependents, counted", "links", {"repo": PFLAG, "direction": "in", "group_by": "repo"})

    # -- what notes cite this file, and have they drifted
    span = s.ask("read a cited span", "read",
                 {"repo": AHO, "path": "src/ahocorasick.rs", "symbol": "AhoCorasick.find_iter", "verbosity": d})
    s.expect("read a cited span",
             any(n["note"] == "projects/search-stack.md" for n in span.get("cited_by", [])),
             "the Search Stack note cites it")
    notes = s.ask("notes anchored in aho-corasick", "map", {"node": AHO})
    s.expect("notes anchored in aho-corasick", len(notes.get("notes", [])) >= 3)
    cites = s.ask("lines that cite pflag's flag.go", "links",
                  {"repo": PFLAG, "path": "flag.go", "direction": "in", "kind": ["anchor"]})
    drifts = sorted(e["drift"]["drift"] for e in cites.get("edges", []))
    s.expect("lines that cite pflag's flag.go", drifts == ["changed", "none"], "one current, one drifted: %r" % drifts)
    note = s.ask("read CLI Tooling", "read", {"note": "CLI Tooling", "verbosity": d})
    s.expect("read CLI Tooling", len(note.get("drift", [])) == 1, "one drifted anchor")
    s.ask("Search Stack's anchors by drift", "links",
          {"note": "Search Stack", "kind": ["anchor"], "group_by": "drift"})
    old = s.ask("read the drifted anchor", "read",
                {"anchor": note["drift"][0]["anchor"] if note.get("drift") else "code://x", "max_lines": 20})
    s.expect("read the drifted anchor", old.get("loc", {}).get("commit") != heads.get(PFLAG), "served at its pin")
    s.ask("notes that mention pflag", "search", {"query": "pflag", "scope": ["notes"]})
    s.ask("Search Stack, two hops", "links", {"note": "projects/search-stack.md", "depth": 2, "limit": 50})

    # -- errors an assistant runs into
    s.ask("a path that does not exist", "read", {"repo": COBRA, "path": "no/such/file.go"}, expect_ok=False)
    s.ask("an op that does not exist", "symbol", {"op": "implementers", "name": "x"}, expect_ok=False)
    s.ask("another call's cursor", "search",
          {"query": "find_iter", "mode": "literal", "scope": ["code"], "cursor": hits.get("cursor", "x")},
          expect_ok=False)
    s.ask("a repository that is not configured", "history", {"op": "log", "repo": ["github.com/acme/none"]},
          expect_ok=False)
    return heads


def write(s, heads):
    """The write, and what the read tools then serve. Returns nothing; adds to s."""
    d = "detailed"
    vault = setup_root.NOTES_VAULT
    before = s.ask("the session note before the write", "read", {"note": SESSION_NOTE},
                   expect_ok=os.path.exists(os.path.join(s.vault_dir(vault), SESSION_NOTE)))
    anchor = "code://%s/command.go#Command.Execute@%s" % (COBRA, heads[COBRA])
    args = {
        "note": SESSION_NOTE,
        "observations": [
            {"category": "fact", "provenance": "inferred", "date": "2026-11-30",
             "text": "The acceptance session traced zebrafinch startup to %s" % anchor},
            {"category": "fact", "provenance": "stated",
             "text": "Flag parsing was confirmed in the tooling review",
             "sources": [{"title": "Tooling review 2026-11-18", "at": "m2"}]},
        ],
        "relations": [{"type": "relates_to", "target": "CLI Tooling"}],
        "model": MODEL,
        "verbosity": d,
        # 7.3: without `vault` a write goes to the caller's own vault. The notes this
        # one cites are the team's, so it names the team's vault.
        "vault": vault,
    }
    if "error" in before:
        args["title"] = SESSION_TITLE
        args["type"] = "project"
    else:
        args["expected_checksum"] = before["loc"]["checksum"]
    first = s.ask("note_append with an anchor", "note_append", args)
    s.expect("note_append with an anchor", len(first.get("written", [])) == 3, "three lines written")
    check_author(s, "note_append with an anchor", first.get("author", {}), vault)
    check_log(s, "note_append with an anchor", first, vault)
    tools = first.get("served", {}).get("tools", {})
    s.expect("note_append with an anchor", tools.get("search", 0) >= 10 and tools.get("read", 0) >= 5,
             "the read-set counts this session's calls: %r" % tools)
    s.expect("note_append with an anchor",
             any("command.go#Command.Execute" in a for a in first.get("served", {}).get("code", [])),
             "the read-set holds the symbol that was read")

    note = s.ask("read the note that was written", "read", {"note": SESSION_NOTE, "verbosity": d})
    s.expect("read the note that was written", note.get("loc", {}).get("checksum") == first.get("checksum"))
    s.expect("read the note that was written", note.get("loc", {}).get("vault") == vault,
             "the note is in %s" % vault)
    ids = {l["loc"].get("line_id") for l in note.get("lines", [])}
    s.expect("read the note that was written",
             all(w["line_id"] in ids for w in first.get("written", [])[:2]), "the written lines are served")
    s.expect("read the note that was written",
             any(l.get("write_id") == first.get("write_id") for l in note.get("lines", [])),
             "a line names its write")
    found = s.ask("search finds the new line", "search", {"query": "zebrafinch", "scope": ["notes"], "verbosity": d})
    s.expect("search finds the new line",
             any(h["loc"].get("note") == SESSION_NOTE for h in found.get("hits", [])))
    out = s.ask("links of the new note", "links",
                {"note": SESSION_NOTE, "kind": ["anchor", "relation"], "verbosity": d, "limit": 200})
    names = {(e["kind"], e.get("name")) for e in out.get("edges", [])}
    s.expect("links of the new note",
             {("anchor", None), ("relation", "src"), ("relation", "relates_to")} <= names, "edges: %r" % sorted(
                 names, key=str))
    served = s.ask("what its author was served", "links",
                   {"note": SESSION_NOTE, "line_id": first.get("written", [{}])[0].get("line_id", "0" * 12),
                    "kind": ["evidence"], "direction": "out", "limit": 200})
    s.expect("what its author was served",
             any(e["to"].get("symbol") == "Command.Execute" for e in served.get("edges", [])),
             "the evidence of the line holds the symbol that was read")
    cited = s.ask("command.go is now cited by it", "links",
                  {"repo": COBRA, "path": "command.go", "direction": "in", "kind": ["anchor"]})
    s.expect("command.go is now cited by it",
             any(e["from"].get("note") == SESSION_NOTE for e in cited.get("edges", [])))

    in_vault = {"vault": vault}
    second = s.ask("a second append, with the new checksum", "note_append", dict({
        "note": SESSION_NOTE, "expected_checksum": first.get("checksum", "sha256:" + "0" * 64),
        "observations": [{"category": "rule", "provenance": "stated",
                          "text": "Acceptance sessions write to this note only",
                          "unsourced": "acceptance run 2026-11-30"}],
        "model": MODEL}, **in_vault))
    s.expect("a second append, with the new checksum",
             second.get("author", {}).get("id") == first.get("author", {}).get("id"),
             "one author for one session and model")
    stale = s.ask("a third append, with the stale checksum", "note_append", dict({
        "note": SESSION_NOTE, "expected_checksum": first.get("checksum", "sha256:" + "0" * 64),
        "observations": [{"category": "fact", "provenance": "hunch", "text": "This line must not land",
                          "unsourced": "acceptance run"}]}, **in_vault), expect_ok=False)
    err = stale.get("error", {})
    s.expect("a third append, with the stale checksum",
             err.get("code") == "stale_checksum" and err.get("checksum") == second.get("checksum"),
             "stale_checksum with the current checksum: %r" % err)
    under = s.ask("a write under sources/", "note_append", dict({
        "note": "sources/meetings/tooling-review-2026-11-18.md",
        "observations": [{"category": "fact", "provenance": "stated", "text": "x", "unsourced": "y"}]},
        **in_vault), expect_ok=False)
    s.expect("a write under sources/", under.get("error", {}).get("code") == "refused", "refused")
    bare = s.ask("a line without evidence", "note_append", dict({
        "note": SESSION_NOTE, "expected_checksum": second.get("checksum", "sha256:" + "0" * 64),
        "observations": [{"category": "fact", "provenance": "stated", "text": "No evidence at all"}]},
        **in_vault), expect_ok=False)
    s.expect("a line without evidence", bare.get("error", {}).get("code") == "invalid_line", "invalid_line")
    after = s.ask("read it again", "read", {"note": SESSION_NOTE, "verbosity": d})
    s.expect("read it again", "must not land" not in after.get("text", "")
             and "No evidence at all" not in after.get("text", ""), "refused lines did not land")
    s.expect("read it again", after.get("loc", {}).get("checksum") == second.get("checksum"))
    st = s.ask("status at the end", "status", {"verbosity": d})
    s.expect("status at the end", st.get("author", {}).get("actor") == "agent:claude-code"
             and st.get("author", {}).get("chain") == CHAIN, "the session's author")


def check_author(s, label, author, vault):
    """The author of a write is the caller's chain with its owners (contract 7.5), its
    id is the hash the contract gives, and its record is in the vault written."""
    s.expect(label, author.get("chain") == CHAIN and author.get("actor") == CHAIN[-1]
             and author.get("owners") == OWNERS and author.get("identity_trust") == "local"
             and author.get("kind") == "ai" and author.get("origin") == "record",
             "the author is the chain and its owners: %r" % author)
    s.expect(label, author.get("model") == MODEL and author.get("model_trust") == "client-reported"
             and author.get("harness") == "exograph-eval 0.1"
             and author.get("harness_trust") == "client-reported",
             "model and harness as the client reported them: %r" % author)
    record = os.path.join(s.vault_dir(vault), ".exograph", "authors", "%s.md" % author.get("id"))
    salt = None
    if os.path.exists(record):
        with open(record) as f:
            for line in f:
                if line.startswith("salt:"):
                    salt = line.split(":", 1)[1].strip()
    else:
        s.problems.append("%s: no author record at %s/.exograph/authors/%s.md" % (label, vault, author.get("id")))
    s.expect(label, author.get("id") == author_id(author, salt),
             "the author id %r is not the hash of its fields, %r" % (author.get("id"), author_id(author, salt)))


def check_log(s, label, answer, vault):
    """The write-log entry of a write (contract 5.2 and 7.5): one line in the session's
    file of the vault written, with `vault` after `author` and before `note`, and no
    `credential` over stdio."""
    write_id = answer.get("write_id", "")
    session = write_id.split(".")[0]
    writes = os.path.join(s.vault_dir(vault), ".exograph", "writes")
    entries = []
    for base, _, names in os.walk(writes):
        if session + ".jsonl" in names:
            with open(os.path.join(base, session + ".jsonl")) as f:
                entries += [json.loads(line) for line in f if line.strip()]
    entry = next((e for e in entries if e.get("id") == write_id), None)
    if entry is None:
        s.problems.append("%s: no write-log entry %s in %s" % (label, write_id, vault))
        return
    keys = list(entry)
    want = ["v", "id", "order", "time", "session", "author", "vault", "note", "before", "after", "lines",
            "served"]
    s.expect(label, keys == want, "the write-log entry has the keys %r, not %r" % (keys, want))
    s.expect(label, entry.get("v") == 1 and entry.get("session") == session
             and entry.get("author") == answer.get("author", {}).get("id")
             and isinstance(entry.get("order"), int) and entry.get("order") >= 1
             and entry.get("vault") == vault and entry.get("note") == answer.get("note")
             and entry.get("after") == answer.get("checksum")
             and mcp.TIME.match(str(entry.get("time"))) is not None,
             "the write-log entry names the write: %r" % {k: entry.get(k) for k in want[:10]})
    s.expect(label, entry.get("lines") == answer.get("text"), "the log holds the lines as written")
    served = entry.get("served") or {}
    shown = answer.get("served") or {}
    s.expect(label, served.get("code") == shown.get("code") and served.get("commits") == shown.get("commits")
             and served.get("tools") == shown.get("tools"),
             "the log's read-set is the one the answer shows")


def access(s, heads):
    """What version 2 of the contract adds: the `vault` arguments, a vault outside the
    caller's reach, a write to the caller's own vault, a title in two vaults."""
    d = "detailed"
    team, other = setup_root.NOTES_VAULT, setup_root.OTHER_VAULT

    def code(body):
        return body.get("error", {}).get("code")

    def message(body, vault):
        return body.get("error", {}).get("message", "").replace(vault, "<vault>")

    # -- the `vault` filter of search (7.6, 7.8 rows 41 and 42)
    one = s.ask("search in the team vaults only", "search",
                {"query": "pflag", "scope": ["notes"], "vault": ["team/*"]})
    s.expect("search in the team vaults only", one.get("vaults") == [team] and one.get("hits")
             and all(h["loc"].get("vault") == team for h in one.get("hits", [])),
             "only %s is in reach under team/*: %r" % (team, one.get("vaults")))
    s.ask("read a note by vault and path", "read", {"note": "projects/cli-tooling.md", "vault": team})

    # -- a vault outside the reach answers as one that does not exist (7.3, row 20)
    hidden = s.ask("a word only another team's vault holds", "search",
                   {"query": setup_root.OTHER_WORD, "scope": ["notes"], "verbosity": d})
    s.expect("a word only another team's vault holds",
             hidden.get("hits") == [] and other not in (hidden.get("vaults") or [other])
             and "match" not in hidden,
             "no hit and no mention of %s: %r" % (other, hidden))
    named = s.ask("the same word, naming that vault", "search",
                  {"query": setup_root.OTHER_WORD, "scope": ["notes"], "vault": [other]})
    s.expect("the same word, naming that vault", named.get("hits") == [] and named.get("vaults") == [],
             "a pattern matching no readable vault matches nothing: %r" % named)
    out = s.ask("read a note of a vault out of reach", "read",
                {"note": setup_root.OTHER_NOTE, "vault": other}, expect_ok=False)
    none = s.ask("read a note of a vault that does not exist", "read",
                 {"note": setup_root.OTHER_NOTE, "vault": "team/nowhere"}, expect_ok=False)
    s.expect("read a note of a vault out of reach",
             code(out) == "not_found" and code(none) == "not_found"
             and message(out, other) == message(none, "team/nowhere"),
             "not_found, worded as for a vault that does not exist: %r / %r" % (out, none))
    lost = s.ask("the same note without a vault", "read", {"note": setup_root.OTHER_NOTE}, expect_ok=False)
    s.expect("the same note without a vault", code(lost) == "not_found", "not_found")
    edges = s.ask("links of a note out of reach", "links",
                  {"note": setup_root.OTHER_NOTE, "vault": other}, expect_ok=False)
    s.expect("links of a note out of reach", code(edges) == "not_found", "not_found")

    # -- a write outside the write reach is refused, with one wording (rows 36 and 37)
    line = {"category": "fact", "provenance": "hunch", "text": "This line must not land",
            "unsourced": "acceptance run"}
    refusals = {}
    for label, vault in (("a write to a vault out of reach", other),
                         ("a write to a vault that does not exist", "team/nowhere"),
                         ("a write to the vault of the caller's agent", "agent/claude-code")):
        body = s.ask(label, "note_append", {"vault": vault, "note": "projects/refused.md", "title": "Refused",
                                            "observations": [line]}, expect_ok=False)
        s.expect(label, code(body) == "refused", "refused: %r" % body)
        refusals[vault] = message(body, vault)
        s.expect(label, not os.path.exists(os.path.join(s.vault_dir(vault), "projects", "refused.md")),
                 "nothing was written")
    s.expect("a write to a vault out of reach", len(set(refusals.values())) == 1,
             "one wording whether or not the vault exists: %r" % refusals)

    # -- a write without `vault` goes to the caller's own vault (7.3, row 21), which the
    #    server creates with `git init` (7.2, row 46)
    own = "person/alex"
    before = s.ask("the private note before the write", "read", {"note": PRIVATE_NOTE, "vault": own},
                   expect_ok=os.path.exists(os.path.join(s.vault_dir(own), PRIVATE_NOTE)))
    args = {"note": PRIVATE_NOTE, "model": MODEL, "verbosity": d, "observations": [{
        "category": "fact", "provenance": "inferred",
        "text": "A private reading of code://%s/command.go#Command.ExecuteC@%s" % (COBRA, heads[COBRA])}]}
    if "error" in before:
        args["title"] = SESSION_TITLE     # the title of the team's note, on purpose
    else:
        args["expected_checksum"] = before["loc"]["checksum"]
    private = s.ask("a write without a vault", "note_append", args)
    check_author(s, "a write without a vault", private.get("author", {}), own)
    check_log(s, "a write without a vault", private, own)
    s.expect("a write without a vault", os.path.isdir(os.path.join(s.vault_dir(own), ".git")),
             "the server ran git init in %s" % own)
    landed = s.ask("read it in the caller's own vault", "read",
                   {"note": PRIVATE_NOTE, "vault": own, "verbosity": d})
    s.expect("read it in the caller's own vault",
             landed.get("loc", {}).get("vault") == own
             and landed.get("loc", {}).get("checksum") == private.get("checksum")
             and not os.path.exists(os.path.join(s.vault_dir(team), PRIVATE_NOTE)),
             "the note is in %s and not in %s" % (own, team))

    # -- a name found in several vaults is ambiguous, and each candidate names its vault
    #    (7.6, row 44)
    both = s.ask("a title held by two vaults", "read", {"note": SESSION_TITLE}, expect_ok=False)
    candidates = both.get("error", {}).get("candidates") or []
    s.expect("a title held by two vaults",
             code(both) == "ambiguous" and sorted(c.get("vault", "") for c in candidates) == [own, team],
             "ambiguous between %s and %s: %r" % (own, team, both))
    told = s.ask("the same title, with its vault", "read", {"note": SESSION_TITLE, "vault": own})
    s.expect("the same title, with its vault", told.get("loc", {}).get("note") == PRIVATE_NOTE)
    counted = s.ask("notes counted per vault and path", "search",
                    {"query": "acceptance", "scope": ["notes"], "group_by": "path"})
    s.expect("notes counted per vault and path",
             any(g["key"] == "%s:%s" % (team, SESSION_NOTE) for g in counted.get("groups", [])),
             "groups are keyed <vault>:<path> (row 49): %r" % counted.get("groups"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root")
    parser.add_argument("--binary", default=BINARY)
    parser.add_argument("--out")
    parser.add_argument("--replay")
    args = parser.parse_args()
    root = os.path.abspath(args.root)

    server = mcp.Server(args.binary, root, caller=setup_root.CALLER)
    info = server.handshake()
    problems = []
    if info.get("serverInfo", {}).get("name") != "exograph":
        problems.append("server name: %r" % info.get("serverInfo"))
    # The eight tools, with the input schemas of the contract's tool file.
    problems += mcp.tools_problems(server.tools())

    if args.replay:
        recorded = json.load(open(args.replay))["final"]
        compared = same = 0
        for r in recorded:
            ok, body, _ = server.call(r["tool"], r["args"])
            compared += 1
            if ok == r["ok"] and body == r["body"]:
                same += 1
            else:
                problems.append("%s: answer differs after the rebuild\n    was %s\n    now %s" % (
                    r["label"], json.dumps(r["body"], sort_keys=True)[:400],
                    json.dumps(body, sort_keys=True)[:400]))
        print("replayed %d answers, %d identical" % (compared, same))
    else:
        s = Session(server, root)
        print("caller %s" % " ".join(setup_root.CALLER))
        heads = run(s)
        write(s, heads)
        access(s, heads)
        problems += s.problems
        by_tool = {}
        for r in s.records:
            by_tool[r["tool"]] = by_tool.get(r["tool"], 0) + 1
        print("%d calls: %s; %d succeeded" % (
            len(s.records), ", ".join("%s %d" % kv for kv in sorted(by_tool.items())),
            sum(1 for r in s.records if r["ok"])))
        # The writes changed the vault, which is truth, so answers given before them are
        # not what a rebuilt index should return. Every read call is asked once more now
        # that the vault is final, and those answers are the ones a replay compares.
        final = []
        for r in s.records:
            if r["tool"] in ("status", "note_append"):
                continue
            ok, body, _ = server.call(r["tool"], r["args"])
            before = len(s.problems)
            s.shape(r["label"] + " (asked again)", r["tool"], r["args"], ok, body)
            problems += s.problems[before:]
            final.append({"label": r["label"], "tool": r["tool"], "args": r["args"], "ok": ok, "body": body})
        print("%d read calls asked again after the writes, for a replay to compare" % len(final))
        for (tool, message, what), seen in zip(KNOWN, s.known):
            if seen:
                print("KNOWN %s (%d answers): %s" % (message, seen, what))
            else:
                problems.append("a known difference no longer occurs; remove it from KNOWN: %s" % message)
        if args.out:
            with open(args.out, "w") as f:
                json.dump({"session": s.records, "final": final}, f, indent=1, sort_keys=True)
    code = server.close()
    if code != 0:
        problems.append("the server exited with status %r" % code)
    for p in problems:
        print("PROBLEM " + p)
    print("%d problems" % len(problems))
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
