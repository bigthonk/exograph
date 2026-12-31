"""A minimal MCP client over stdio, and a checker of the contract's response shapes.

Python standard library only. The client starts `exograph serve` the way an MCP client
does and speaks newline-delimited JSON-RPC to it.

`tools_problems` compares the answer of `tools/list` with the contract's tool file
(docs/contract/tools-v2.json), served as section 3.1 says.

The checker is a hand transcription of contract version 2: the `ts` block of
docs/CONTRACT.md section 3.2, the changes section 7.6 makes to it (`vault` on a note
location, the version 2 `Author`, `by` on a note hit, `vaults`, the caller in `status`),
the error table of 3.3 and the rows of 7.8 that add a field. The contract is the
authority, not the binary: nothing here was added because the server returns it.

It is strict in both directions. It refuses a field the contract does not list, a
missing field the contract requires, a field on the wrong kind of item (`refs` on a
note hit, `drift` on a package edge), a detailed field in a concise answer, ids that
are not full hex, times that are not RFC 3339 in UTC, a cursor without `more`, a note
location in an answer that does not list the vaults it searched, and lists that are
out of the order the contract gives.

Every answer that read notes lists the vaults it searched; an answer of a tool that
reads no note lists none.
"""

import json
import os
import re
import subprocess
import time

TOOLS_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "docs", "contract", "tools-v2.json")
TOOLS = ["search", "read", "symbol", "map", "history", "links", "note_append", "status"]
ERROR_CODES = {
    "invalid_argument", "not_found", "not_indexed", "ambiguous", "cursor_expired",
    "stale_checksum", "refused", "invalid_line", "internal",
}


class Server:
    """One `exograph serve` process.

    `caller` is the identity flags of `exograph serve` as a list, for example
    `["--as", "agent:claude-code", "--for", "person:alex"]`. With `check_shapes` set,
    every answer of `call` is also checked against the contract's shapes and what fails
    is kept in `violations`.
    """

    def __init__(self, binary, root, caller=None, check_shapes=False):
        argv = [binary, "serve", "--root", root]
        if caller:
            argv += list(caller)
        self.proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
        self.next_id = 1
        self.calls = 0
        self.check_shapes = check_shapes
        self.violations = []

    def request(self, method, params=None):
        ident = self.next_id
        self.next_id += 1
        message = {"jsonrpc": "2.0", "id": ident, "method": method}
        if params is not None:
            message["params"] = params
        self.proc.stdin.write((json.dumps(message) + "\n").encode())
        self.proc.stdin.flush()
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("the server closed its output")
            frame = json.loads(line)
            if frame.get("jsonrpc") != "2.0":
                raise RuntimeError("not a JSON-RPC frame: %r" % line[:200])
            if frame.get("id") == ident:
                return frame

    def notify(self, method):
        self.proc.stdin.write((json.dumps({"jsonrpc": "2.0", "method": method}) + "\n").encode())
        self.proc.stdin.flush()

    def handshake(self, client="exograph-eval", version="0.1"):
        answer = self.request("initialize", {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": client, "version": version},
        })
        self.notify("notifications/initialized")
        return answer["result"]

    def tools(self):
        return self.request("tools/list")["result"]["tools"]

    def call(self, tool, args):
        """Returns (ok, body, seconds). The body is `structuredContent`; it must be
        repeated as the JSON of the one text block."""
        start = time.perf_counter()
        frame = self.request("tools/call", {"name": tool, "arguments": args})
        took = time.perf_counter() - start
        self.calls += 1
        if "result" not in frame:
            raise RuntimeError("protocol error for %s %s: %s" % (tool, args, frame.get("error")))
        result = frame["result"]
        body = result.get("structuredContent")
        content = result.get("content") or []
        if len(content) != 1 or content[0].get("type") != "text":
            raise RuntimeError("%s: expected one text block, got %r" % (tool, content)[:300])
        if json.loads(content[0]["text"]) != body:
            raise RuntimeError("%s: the text block is not the structured content" % tool)
        ok = not result.get("isError", False)
        if self.check_shapes:
            for e in check(tool, args, ok, body):
                self.violations.append("%s %s: %s" % (tool, json.dumps(args, sort_keys=True)[:200], e))
        return ok, body, took

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=30)
        except Exception:
            self.proc.kill()
        return self.proc.returncode


def paged(server, tool, args, key, max_pages=10000):
    """Every item of a paged list, following cursors to exhaustion."""
    items = []
    args = dict(args)
    for _ in range(max_pages):
        ok, body, _ = server.call(tool, args)
        if not ok:
            raise RuntimeError("%s %s failed: %s" % (tool, args, body))
        items.extend(body.get(key) or [])
        if not body.get("more"):
            return items, body
        args["cursor"] = body["cursor"]
    raise RuntimeError("%s %s: more than %d pages" % (tool, args, max_pages))


# ---- tools/list against the contract's tool file ----

# 3.1: `tools/list` serves each schema with `$defs` inlined and without the keywords
# that only validate.
VALIDATING_ONLY = {"additionalProperties": False, "minLength": 1, "minItems": 1, "minProperties": 1}


def contract_tools():
    """What `tools/list` must serve: the tools of docs/contract/tools-v2.json, as 3.1
    says they are served. name -> tool."""
    with open(TOOLS_FILE) as f:
        document = json.load(f)
    defs = document["$defs"]

    def served(x):
        if isinstance(x, list):
            return [served(i) for i in x]
        if not isinstance(x, dict):
            return x
        out = {}
        if "$ref" in x:
            out.update(served(defs[x["$ref"].rsplit("/", 1)[-1]]))
        for key, value in x.items():
            if key == "$ref" or key == "uniqueItems":
                continue
            if key in VALIDATING_ONLY and value == VALIDATING_ONLY[key]:
                continue
            out[key] = served(value)
        return out

    return {name: served(tool) for name, tool in document["tools"].items()}


def tools_problems(listed):
    """How the answer of `tools/list` differs from the contract's tool file."""
    want = contract_tools()
    got = {t.get("name"): {k: v for k, v in t.items() if k != "name"} for t in listed}
    problems = []
    if sorted(got, key=str) != sorted(want):
        problems.append("tools/list names %r" % sorted(got, key=str))
    for name in sorted(want):
        if name not in got:
            continue
        for key in sorted(set(want[name]) | set(got[name])):
            if want[name].get(key) != got[name].get(key):
                problems.append("tools/list: %s.%s is not what tools-v2.json gives: %s" % (
                    name, key, json.dumps(got[name].get(key), sort_keys=True)[:300]))
    return problems


# ---- the shape checker ----

OID = re.compile(r"^[0-9a-f]{40}$|^[0-9a-f]{64}$")
TIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
DATE = re.compile(r"^\d{4}(-\d{2}(-\d{2})?)?$")
CHECKSUM = re.compile(r"^sha256:[0-9a-f]{64}$")
LINE_ID = re.compile(r"^[0-9a-f]{12}$")
AUTHOR_ID = re.compile(r"^[0-9a-f]{8}$")
ANCHOR = re.compile(r"^code://\S+$")
WRITE_ID = re.compile(r"^[0-9a-f]{12}\.\d+$")
# 7.2: a vault id is its path under vaults/. The pattern is `Vault` of tools-v2.json.
VAULT = re.compile(r"^(org|(team|person|agent)/[a-z0-9][a-z0-9-]*)$")
# 7.1: `<kind>:<name>`, with `name` as in 4.2 (a later letter may be of either case, 7.8 row 65).
CHAIN_IDENTITY = re.compile(r"^(person|agent):[a-z0-9][A-Za-z0-9-]*$")
OWNER_IDENTITY = re.compile(r"^(person|team):[a-z0-9][A-Za-z0-9-]*$")
AGENT_IDENTITY = re.compile(r"^agent:[a-z0-9][A-Za-z0-9-]*$")

SCOPES = ("code", "notes", "commits", "diffs")
KINDS = ("human", "ai", "mixed", "unknown")
# Tools whose answers can read notes, and so can list `vaults` (7.6).
READS_NOTES = ("search", "read", "map", "links")


def is_note_loc(v):
    return isinstance(v, dict) and "note" in v


def note_locs(v, found=None):
    """Every note location anywhere in an answer: an object with `note` and `checksum`."""
    found = [] if found is None else found
    if isinstance(v, dict):
        if "note" in v and "checksum" in v:
            found.append(v)
        for x in v.values():
            note_locs(x, found)
    elif isinstance(v, list):
        for x in v:
            note_locs(x, found)
    return found


class Check:
    def __init__(self, detailed, args=None):
        self.detailed = detailed
        self.args = args or {}
        self.errors = []

    def err(self, path, message):
        self.errors.append("%s: %s" % (path, message))

    # scalars
    def string(self, v, p):
        if not isinstance(v, str):
            self.err(p, "not a string: %r" % (v,))

    def boolean(self, v, p):
        if not isinstance(v, bool):
            self.err(p, "not a boolean: %r" % (v,))

    def integer(self, v, p):
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            self.err(p, "not a non-negative integer: %r" % (v,))

    def number(self, v, p):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            self.err(p, "not a number: %r" % (v,))

    def true(self, v, p):
        if v is not True:
            self.err(p, "not true: %r" % (v,))

    def pattern(self, regex, what):
        def check(v, p):
            if not isinstance(v, str) or not regex.match(v):
                self.err(p, "not %s: %r" % (what, v))
        return check

    def enum(self, *values):
        def check(v, p):
            if isinstance(v, bool) or v not in values:
                self.err(p, "%r is not one of %r" % (v, values))
        return check

    def lines(self, v, p):
        ok = (isinstance(v, list) and len(v) == 2
              and all(isinstance(n, int) and not isinstance(n, bool) for n in v)
              and 1 <= v[0] <= v[1])
        if not ok:
            self.err(p, "not [first, last]: %r" % (v,))

    def list_of(self, item):
        def check(v, p):
            if not isinstance(v, list):
                self.err(p, "not a list")
                return
            for i, x in enumerate(v):
                item(x, "%s[%d]" % (p, i))
        return check

    def obj(self, v, p, spec):
        """spec: name -> (checker, flag). flag '' required, '?' optional, 'd' only at
        detailed (and optional there). Any object of an answer may carry `cut: true`
        (3.2, "Cuts")."""
        if not isinstance(v, dict):
            self.err(p, "not an object: %r" % (v,))
            return False
        for key in v:
            if key == "cut" and "cut" not in spec:
                self.true(v[key], p + ".cut")
            elif key not in spec:
                self.err(p, "unknown field %r" % key)
        for key, (checker, flag) in spec.items():
            if key not in v:
                if flag == "":
                    self.err(p, "missing field %r" % key)
                continue
            if flag == "d" and not self.detailed:
                self.err(p, "detailed field %r in a concise answer" % key)
            checker(v[key], "%s.%s" % (p, key))
        return True

    def only(self, v, p, what, fields):
        """`fields` belong to another kind of item than this one."""
        for key in fields:
            if key in v:
                self.err(p, "%r on %s" % (key, what))

    # shared shapes
    def oid(self, v, p):
        self.pattern(OID, "a full object id")(v, p)

    def time(self, v, p):
        self.pattern(TIME, "an RFC 3339 UTC time")(v, p)

    def vault(self, v, p):
        self.pattern(VAULT, "a vault id")(v, p)

    def vaults(self, v, p):
        """The vaults a call looked in: ordered by id text (7.8 row 38), each once."""
        self.list_of(self.vault)(v, p)
        if isinstance(v, list) and all(isinstance(x, str) for x in v):
            if v != sorted(set(v)):
                self.err(p, "vaults are not in order of their ids, each once: %r" % (v,))

    def loc(self, v, p):
        if not isinstance(v, dict):
            self.err(p, "not a location")
        elif "note" in v:
            self.obj(v, p, {
                "note": (self.string, ""), "checksum": (self.pattern(CHECKSUM, "a checksum"), ""),
                "vault": (self.vault, ""),
                "lines": (self.lines, "?"), "line_id": (self.pattern(LINE_ID, "a line id"), "?"),
            })
        elif "path" in v:
            self.obj(v, p, {
                "repo": (self.string, ""), "path": (self.string, ""), "commit": (self.oid, ""),
                "lines": (self.lines, "?"), "symbol": (self.string, "?"),
            })
        else:
            self.obj(v, p, {"repo": (self.string, ""), "commit": (self.oid, "")})

    def code_loc(self, v, p):
        if not isinstance(v, dict) or "path" not in v or "note" in v:
            self.err(p, "not a code location: %r" % (v,))
        else:
            self.loc(v, p)

    def note_loc(self, v, p):
        if not isinstance(v, dict) or "note" not in v:
            self.err(p, "not a note location: %r" % (v,))
        else:
            self.loc(v, p)

    def commit_loc(self, v, p):
        if not isinstance(v, dict) or set(v) != {"repo", "commit"}:
            self.err(p, "not a commit location: %r" % (v,))
        else:
            self.loc(v, p)

    def loc_or_repo(self, v, p):
        if isinstance(v, dict) and set(v) == {"repo"}:
            self.string(v["repo"], p + ".repo")
        else:
            self.loc(v, p)

    def resolved(self, v, p):
        self.list_of(lambda x, q: self.obj(x, q, {
            "input": (self.string, ""), "as": (self.enum("commit", "ref", "date"), ""),
            "repo": (self.string, ""), "ref": (self.string, ""), "commit": (self.oid, ""),
            "commit_time": (self.time, ""),
        }))(v, p)

    def label(self, v, p):
        self.obj(v, p, self.label_fields())

    def label_fields(self):
        return {
            "provenance": (self.enum("extracted"), ""), "resolver": (self.string, ""),
            "tier": (self.enum(1, 2, 3, 4), ""),
        }

    def author(self, v, p):
        """7.6: the version 2 Author. `principal` and `agent` of version 1 are gone."""
        trust = self.enum("configured", "client-reported")
        identity = self.pattern(CHAIN_IDENTITY, "a person or agent identity")
        if not self.obj(v, p, {
            "id": (self.pattern(AUTHOR_ID, "an author id (8 hex digits)"), ""),
            "kind": (self.enum(*KINDS), ""),
            "actor": (identity, ""), "chain": (self.list_of(identity), ""),
            "owners": (self.owners, ""),
            "identity_trust": (self.enum("credential", "local"), ""),
            "model": (self.string, "?"), "model_trust": (trust, "?"),
            "harness": (self.string, "?"), "harness_trust": (trust, "?"),
            "origin": (self.enum("record", "implicit"), ""),
        }):
            return
        chain = v.get("chain")
        if isinstance(chain, list) and all(isinstance(x, str) for x in chain):
            if not chain:
                self.err(p, "an empty chain")
            elif v.get("actor") != chain[-1]:
                self.err(p, "actor %r is not the last identity of the chain %r" % (v.get("actor"), chain))
            if len(set(chain)) != len(chain):
                self.err(p, "the chain names an identity twice: %r" % (chain,))
            for agent in v.get("owners") or {}:
                if agent not in chain:
                    self.err(p, "owners names %r, which is not in the chain %r" % (agent, chain))

    def owners(self, v, p):
        """7.5: the owner of each agent in the chain; a person has none."""
        if not isinstance(v, dict):
            self.err(p, "not an object: %r" % (v,))
            return
        for agent, owner in v.items():
            self.pattern(AGENT_IDENTITY, "an agent identity")(agent, p + " key")
            self.pattern(OWNER_IDENTITY, "a person or team identity")(owner, "%s.%s" % (p, agent))

    def by(self, v, p):
        self.obj(v, p, {"actor": (self.pattern(CHAIN_IDENTITY, "a person or agent identity"), ""),
                        "kind": (self.enum(*KINDS), "")})

    def drift(self, v, p):
        self.obj(v, p, {
            "anchor": (self.pattern(ANCHOR, "an anchor"), ""),
            "line": (self.integer, ""),
            "drift": (self.enum("none", "changed", "gone", "unresolved"), ""),
            "basis": (self.enum("symbol", "lines", "blob"), ""), "head": (self.oid, "?"),
        })

    def commit(self, v, p):
        self.obj(v, p, {
            "loc": (self.commit_loc, ""), "time": (self.time, ""), "subject": (self.string, ""),
            "author": (lambda x, q: self.obj(x, q, {"name": (self.string, ""), "email": (self.string, "")}), "d"),
            "parents": (self.list_of(self.oid), "d"), "body": (self.string, "d"),
            "files": (self.list_of(lambda x, q: self.obj(x, q, {
                "path": (self.string, ""), "status": (self.enum("A", "M", "D", "T"), ""),
                "added": (self.integer, "?"), "deleted": (self.integer, "?")})), "d"),
            "symbols": (self.list_of(lambda x, q: self.obj(x, q, {
                "path": (self.string, ""), "symbol": (self.string, ""),
                "touch": (self.enum("A", "M", "D"), "")})), "d"),
            "contrib": (self.list_of(lambda x, q: self.obj(x, q, {
                "kind": (self.enum(*KINDS), ""),
                "name": (self.string, "?"), "tool": (self.string, "?"), "model": (self.string, "?"),
                "signal": (self.string, ""), "tier": (self.enum(1, 2, 3), "")})), "d"),
        })
        if isinstance(v, dict):
            for key in ("files", "symbols"):
                if isinstance(v.get(key), list) and len(v[key]) > 500:
                    self.err(p, "%d %s: more than the 500 a commit keeps" % (len(v[key]), key))

    def obs_line(self, v, p):
        date = self.pattern(DATE, "a date")
        self.obj(v, p, {
            "loc": (self.note_loc, ""), "category": (self.string, ""),
            "provenance": (self.enum("stated", "inferred", "hunch", None), ""),
            "author": (self.author, ""), "written": (date, "?"), "date": (date, "?"),
            "valid": (lambda x, q: self.obj(x, q, {"from": (date, ""), "to": (date, "?")}), "?"),
            "sources": (self.list_of(lambda x, q: self.obj(x, q, {
                "target": (self.string, ""), "at": (self.string, "?"),
                "resolved": (self.boolean, "")})), ""),
            "unsourced": (self.string, "?"),
            "pointers": (self.list_of(lambda x, q: self.obj(x, q, {
                "type": (self.enum("endorses", "supersedes", "contradicts"), ""),
                "target": (self.string, ""), "line_id": (self.pattern(LINE_ID, "a line id"), ""),
                "resolved": (self.boolean, "")})), ""),
            "anchors": (self.list_of(self.drift), ""),
            "write_id": (self.pattern(WRITE_ID, "a write id"), "?"),
            "superseded_by": (self.list_of(self.note_loc), "?"),
        })
        if isinstance(v, dict) and isinstance(v.get("category"), str) and v["category"] == "superseded":
            self.err(p, "category 'superseded': answers give 'supersedes' (4.4)")

    def symbol_info(self, v, p):
        self.obj(v, p, {
            "loc": (self.code_loc, ""), "kind": (self.string, ""), "name": (self.string, ""),
            "signature": (self.string, "d"), "parent": (self.string, "d"), "refs": (self.integer, "d"),
        })

    def group(self, v, p):
        self.obj(v, p, {"key": (self.string, ""), "count": (self.integer, "")})

    def page(self, v, p):
        if isinstance(v, dict):
            if v.get("more") is True and "cursor" not in v:
                self.err(p, "more is true and there is no cursor")
            if v.get("more") is False and "cursor" in v:
                self.err(p, "a cursor although more is false")

    def ordered(self, items, key, p, what):
        try:
            keys = [key(x) for x in items]
        except (AttributeError, KeyError, IndexError, TypeError):
            return    # a malformed item: already reported by its own check
        for i in range(1, len(keys)):
            if keys[i - 1] > keys[i]:
                self.err(p, "%s out of order at %d: %r then %r" % (what, i, keys[i - 1], keys[i]))
                return

    def groups_ordered(self, v, p, count="count"):
        if isinstance(v, list):
            self.ordered(v, lambda g: (-g.get(count, 0), g.get("key", "")), p + ".groups", "groups")

    def one_list(self, v, p, wanted, others):
        """The answer holds the list its call asked for, and not another."""
        if not isinstance(v, dict):
            return
        if wanted not in v:
            self.err(p, "missing field %r" % wanted)
        self.only(v, p, "an answer that lists %s" % wanted, others)

    def searched_vaults(self, v, p, tool, reads_notes):
        """7.3, 7.6: every response that searched notes lists the vaults it searched,
        and names no note of another vault. A tool that reads no note lists none."""
        if not isinstance(v, dict):
            return
        locs = note_locs(v)
        if tool not in READS_NOTES:
            if "vaults" in v:
                self.err(p, "a vaults list from a tool that reads no note")
            return
        if "vaults" not in v:
            if reads_notes or locs:
                self.err(p, "the answer %s and lists no vaults" % (
                    "names a note" if locs else "searched notes"))
            return
        listed = v["vaults"] if isinstance(v["vaults"], list) else []
        for loc in locs:
            if loc.get("vault") not in listed:
                self.err(p, "a note of vault %r, which vaults %r does not list" % (loc.get("vault"), listed))

    # ---- the eight results ----

    def search(self, v, p="search"):
        self.page(v, p)
        partial = isinstance(v, dict) and "match" in v
        self.obj(v, p, {
            "resolved": (self.resolved, "?"), "more": (self.boolean, ""), "cursor": (self.string, "?"),
            "hits": (self.list_of(lambda x, q: self.hit(x, q, partial)), "?"),
            "groups": (self.list_of(self.group), "?"),
            "skipped": (self.list_of(lambda x, q: self.obj(x, q, {
                "scope": (self.enum(*SCOPES), ""), "filter": (self.string, "")})), "?"),
            "unindexed": (lambda x, q: self.obj(x, q, {
                "repos": (self.list_of(self.string), "?"), "notes": (self.true, "?")}), "?"),
            "partial": (self.list_of(lambda x, q: self.obj(x, q, {
                "repo": (self.string, ""), "stopped_at": (self.oid, "?")})), "?"),
            "match": (self.enum("partial"), "?"), "words": (self.integer, "?"),
            "vaults": (self.vaults, "?"),
        })
        if not isinstance(v, dict):
            return
        if "group_by" in self.args:
            self.one_list(v, p, "groups", ["hits"])
        else:
            self.one_list(v, p, "hits", ["groups"])
        if ("match" in v) != ("words" in v):
            self.err(p, "match and words come together")
        # Notes were searched unless the scope leaves them out or a filter that no note
        # has (section 3) skipped them.
        scope = self.args.get("scope") or ["code", "notes"]
        skipped = [x.get("scope") for x in v.get("skipped") or [] if isinstance(x, dict)]
        self.searched_vaults(v, p, "search", "notes" in scope and "notes" not in skipped)
        self.groups_ordered(v.get("groups"), p)
        hits = v.get("hits")
        if isinstance(hits, list):
            self.ordered(hits, lambda h: -h.get("score", 0), p + ".hits", "scores")
            code = [h for h in hits if isinstance(h, dict) and h.get("scope") == "code"]
            self.ordered(code, lambda h: (-h.get("score", 0), h["loc"].get("repo", ""),
                                          h["loc"].get("path", ""),
                                          (h["loc"].get("lines") or [0])[0]),
                         p + ".hits", "code hits")
            # 7.8 row 38: equal scores order by repository, vault, path, line.
            notes = [h for h in hits if isinstance(h, dict) and h.get("scope") == "notes"]
            self.ordered(notes, lambda h: (-h.get("score", 0), h["loc"].get("vault", ""),
                                           h["loc"].get("note", ""),
                                           (h["loc"].get("lines") or [0])[0]),
                         p + ".hits", "note hits")

    def hit(self, v, p, partial=False):
        if not self.obj(v, p, {
            "loc": (self.loc, ""), "scope": (self.enum(*SCOPES), ""),
            "score": (self.number, ""), "refs": (self.integer, "?"), "tier": (self.enum(1, 2, 3, 4), "?"),
            "matched": (self.integer, "?"), "superseded_by": (self.list_of(self.note_loc), "?"),
            "by": (self.by, "?"),
            "text": (self.list_of(self.string), "d"), "signature": (self.string, "d"),
            "line": (self.obs_line, "d"), "commit": (self.commit, "d"),
        }):
            return
        loc, scope = v.get("loc"), v.get("scope")
        if scope == "code":
            self.code_loc(loc, p + ".loc")
            self.only(v, p, "a code hit", ["matched", "superseded_by", "by", "line", "commit"])
        elif scope == "notes":
            self.note_loc(loc, p + ".loc")
            self.only(v, p, "a note hit", ["refs", "tier", "signature", "commit"])
            # 7.6 and 7.8 row 43: `by` is on every observation-line hit, at both levels.
            if is_note_loc(loc) and "line_id" in loc and "by" not in v:
                self.err(p, "a hit on an observation line without 'by'")
            line = v.get("line")
            if isinstance(line, dict):
                if line.get("loc") != loc:
                    self.err(p, "line.loc is not the hit's loc")
                author = line.get("author")
                if isinstance(author, dict) and isinstance(v.get("by"), dict) and \
                        v["by"] != {"actor": author.get("actor"), "kind": author.get("kind")}:
                    self.err(p, "by %r is not the author of the line" % (v["by"],))
        elif scope in ("commits", "diffs"):
            if is_note_loc(loc):
                self.err(p + ".loc", "a note location on a %s hit" % scope)
            self.only(v, p, "a %s hit" % scope,
                      ["refs", "tier", "matched", "superseded_by", "by", "signature", "line"])
        if partial and scope == "notes" and "matched" not in v:
            self.err(p, "no 'matched' on a hit of a partial match")
        if not partial and "matched" in v:
            self.err(p, "'matched' without match: partial")

    def read(self, v, p="read"):
        self.obj(v, p, {
            "resolved": (self.resolved, "?"), "loc": (self.loc, ""), "text": (self.string, ""),
            "truncated": (self.boolean, ""), "next": (self.lines, "?"),
            "drift": (self.list_of(self.drift), "?"),
            "superseded": (self.list_of(lambda x, q: self.obj(x, q, {
                "line": (self.integer, ""), "by": (self.list_of(self.note_loc), "")})), "?"),
            "vaults": (self.vaults, "?"),
            "outline": (self.list_of(self.symbol_info), "d"),
            "cited_by": (self.list_of(self.note_loc), "d"),
            "lines": (self.list_of(self.obs_line), "d"), "commit": (self.commit, "d"),
        })
        if not isinstance(v, dict):
            return
        if v.get("truncated") is False and "next" in v:
            self.err(p, "next although truncated is false")
        # A span of a file or a note that max_lines cut short says where it goes on;
        # only a text cut at the byte cap has no span for the rest.
        loc = v.get("loc")
        if v.get("truncated") is True and isinstance(loc, dict) and "lines" in loc \
                and "next" not in v and "cut" not in v:
            self.err(p, "a truncated span without next")
        for d in v.get("drift") or []:
            if isinstance(d, dict) and d.get("drift") == "none":
                self.err(p, "drift lists an anchor that has not drifted")
        if is_note_loc(v.get("loc")):
            self.only(v, p, "a note", ["outline", "cited_by", "commit"])
        else:
            self.only(v, p, "code or a diff", ["drift", "superseded", "lines"])
        self.searched_vaults(v, p, "read", "note" in self.args)

    def symbol(self, v, p="symbol"):
        self.page(v, p)
        edge = dict(self.label_fields())
        edge.update({
            "from": (self.code_loc, ""), "to": (self.code_loc, ""),
            "kind": (self.enum("call", "import", "type"), ""), "depth": (self.integer, ""),
            "text": (self.string, "d"),
        })
        self.obj(v, p, {
            "resolved": (self.resolved, "?"), "more": (self.boolean, ""), "cursor": (self.string, "?"),
            "symbols": (self.list_of(self.symbol_info), "?"),
            "edges": (self.list_of(lambda x, q: self.obj(x, q, edge)), "?"),
            "exhaustive": (self.boolean, ""),
        })
        if not isinstance(v, dict):
            return
        op = self.args.get("op")
        if op in ("definitions", "outline"):
            self.one_list(v, p, "symbols", ["edges"])
        elif op in ("references", "callers", "callees"):
            self.one_list(v, p, "edges", ["symbols"])
        if isinstance(v.get("edges"), list):
            self.ordered(v["edges"], lambda e: e.get("depth", 0), p + ".edges", "depths")
            if v.get("exhaustive") is True and any(
                    isinstance(e, dict) and e.get("tier") != 1 for e in v["edges"]):
                self.err(p, "exhaustive although an edge is not tier 1")
        self.searched_vaults(v, p, "symbol", False)

    def map(self, v, p="map"):
        self.obj(v, p, {
            "resolved": (self.resolved, "?"), "node": (self.string, ""),
            "kind": (self.enum("root", "group", "repo", "dir"), ""),
            "children": (self.list_of(lambda x, q: self.obj(x, q, {
                "node": (self.string, ""), "kind": (self.enum("group", "repo", "dir", "file"), ""),
                "files": (self.integer, ""), "bytes": (self.integer, "")})), ""),
            "notes": (self.list_of(self.note_loc), ""), "truncated": (self.boolean, ""),
            "vaults": (self.vaults, "?"),
            "languages": (self.list_of(lambda x, q: self.obj(x, q, {
                "lang": (self.string, ""), "bytes": (self.integer, "")})), "d"),
            "manifests": (self.list_of(self.code_loc), "d"),
            "entry_points": (self.list_of(self.code_loc), "d"),
            "routes": (self.list_of(lambda x, q: self.obj(x, q, {
                "name": (self.string, ""), "method": (self.string, "?"),
                "loc": (self.code_loc, "")})), "d"),
            "top_modules": (self.list_of(lambda x, q: self.obj(x, q, {
                "path": (self.string, ""), "in_degree": (self.integer, "")})), "d"),
            "churn": (lambda x, q: self.obj(x, q, {
                "days": (self.enum(90), ""), "commits": (self.integer, ""),
                "authors": (self.integer, "")}), "d"),
            "owners": (self.list_of(lambda x, q: self.obj(x, q, {
                "pattern": (self.string, ""), "owners": (self.list_of(self.string), "")})), "d"),
        })
        if isinstance(v, dict) and isinstance(v.get("children"), list):
            self.ordered(v["children"], lambda c: c.get("node", ""), p + ".children", "children")
        # `notes` is a required list, so a map always looks in the vaults.
        self.searched_vaults(v, p, "map", True)

    def history(self, v, p="history"):
        self.page(v, p)
        self.obj(v, p, {
            "resolved": (self.resolved, "?"), "more": (self.boolean, ""), "cursor": (self.string, "?"),
            "commits": (self.list_of(self.commit), "?"),
            "blame": (self.list_of(lambda x, q: self.obj(x, q, {
                "lines": (self.lines, ""), "commit": (self.commit, "")})), "?"),
            "groups": (self.list_of(lambda x, q: self.obj(x, q, {
                "key": (self.string, ""), "commits": (self.integer, ""), "added": (self.integer, ""),
                "deleted": (self.integer, ""), "authors": (self.integer, "")})), "?"),
            "signals": (lambda x, q: self.obj(x, q, {
                "commits": (self.integer, ""), "with_signal": (self.integer, "")}), "?"),
        })
        if not isinstance(v, dict):
            return
        op = self.args.get("op")
        if op in ("log", "pickaxe"):
            self.one_list(v, p, "commits", ["blame", "groups"])
        elif op == "blame":
            self.one_list(v, p, "blame", ["commits", "groups"])
        elif op == "activity":
            self.one_list(v, p, "groups", ["commits", "blame"])
        self.groups_ordered(v.get("groups"), p, "commits")
        if isinstance(v.get("blame"), list):
            self.ordered(v["blame"], lambda b: b["lines"][0], p + ".blame", "blame spans")
        self.searched_vaults(v, p, "history", False)

    def link(self, v, p):
        if not self.obj(v, p, {
            "kind": (self.enum("package", "schema", "route", "anchor", "relation", "evidence"), ""),
            "from": (self.loc_or_repo, ""), "to": (self.loc_or_repo, ""), "depth": (self.integer, ""),
            "name": (self.string, "?"), "label": (self.label, "?"), "drift": (self.drift, "?"),
            "by": (self.by, "?"),
            "text": (self.string, "d"),
        }):
            return
        kind, source = v.get("kind"), v.get("from")
        if kind in ("package", "schema", "route"):
            # Rule 6 of section 0: every derived edge is labelled.
            if "label" not in v:
                self.err(p, "a %s edge without a label" % kind)
            self.only(v, p, "a %s edge" % kind, ["drift", "by"])
        else:
            self.only(v, p, "a%s %s edge" % ("n" if kind in ("anchor", "evidence") else "", kind), ["label"])
            if kind == "anchor" and "drift" not in v:
                self.err(p, "an anchor edge without drift")
            if kind != "anchor":
                self.only(v, p, "a %s edge" % kind, ["drift"])
        # 7.8 row 63: a link from an observation line says who wrote that line, at both
        # levels; a link from any other line, or between repositories, has no `by`.
        from_line = is_note_loc(source) and "line_id" in source
        if from_line and "by" not in v:
            self.err(p, "a link from an observation line without 'by'")
        if "by" in v and not from_line:
            self.err(p, "'by' on a link that is not from an observation line")

    def links(self, v, p="links"):
        self.page(v, p)
        self.obj(v, p, {
            "resolved": (self.resolved, "?"), "more": (self.boolean, ""), "cursor": (self.string, "?"),
            "edges": (self.list_of(self.link), "?"),
            "groups": (self.list_of(self.group), "?"),
            "vaults": (self.vaults, "?"),
        })
        if not isinstance(v, dict):
            return
        if "group_by" in self.args:
            self.one_list(v, p, "groups", ["edges"])
        else:
            self.one_list(v, p, "edges", ["groups"])
        self.groups_ordered(v.get("groups"), p)
        if isinstance(v.get("edges"), list):
            self.ordered(v["edges"], lambda e: e.get("depth", 0), p + ".edges", "depths")
        kinds = self.args.get("kind") or ["anchor", "relation", "evidence"]
        self.searched_vaults(v, p, "links", "note" in self.args
                             or any(k in ("anchor", "relation", "evidence") for k in kinds))

    def read_set(self, v, p):
        """5.2 and 7.8 rows 47 and 60: what the session was served before the write."""
        anchors = self.list_of(self.pattern(ANCHOR, "an anchor"))
        self.obj(v, p, {
            "code": (anchors, ""), "commits": (anchors, ""),
            "notes": (self.list_of(lambda y, r: self.obj(y, r, {
                "vault": (self.vault, ""), "path": (self.string, ""),
                "checksum": (self.pattern(CHECKSUM, "a checksum"), "")})), ""),
            "tools": (self.tool_counts, ""),
        })

    def tool_counts(self, v, p):
        if not isinstance(v, dict):
            self.err(p, "not an object: %r" % (v,))
            return
        for tool, n in v.items():
            if tool not in TOOLS:
                self.err(p, "%r is not one of the eight tools" % tool)
            self.integer(n, "%s.%s" % (p, tool))

    def note_append(self, v, p="note_append"):
        self.obj(v, p, {
            "note": (self.string, ""), "checksum": (self.pattern(CHECKSUM, "a checksum"), ""),
            "write_id": (self.pattern(WRITE_ID, "a write id"), ""),
            "author": (self.author, ""),
            "written": (self.list_of(lambda x, q: self.obj(x, q, {
                "line": (self.integer, ""), "line_id": (self.pattern(LINE_ID, "a line id"), "")})), ""),
            "unresolved": (self.list_of(lambda x, q: self.obj(x, q, {
                "line": (self.integer, ""),
                "type": (self.enum("endorses", "supersedes", "contradicts"), ""),
                "target": (self.string, "?"), "line_id": (self.pattern(LINE_ID, "a line id"), "?"),
                "elsewhere": (self.list_of(lambda y, r: self.obj(y, r, {
                    "vault": (self.vault, ""), "note": (self.string, "")})), "?")})), "?"),
            "text": (self.list_of(self.string), "d"),
            "served": (self.read_set, "d"),
        })

    def status(self, v, p="status"):
        nullable_int = lambda x, q: None if x is None else self.integer(x, q)
        self.obj(v, p, {
            "server": (self.status_server, ""),
            "totals": (lambda x, q: self.obj(x, q, {
                "repos": (self.integer, ""), "behind": (self.integer, ""),
                "max_lag_seconds": (self.integer, "")}), ""),
            "repos": (self.list_of(lambda x, q: self.obj(x, q, {
                "repo": (self.string, ""), "ref": (self.string, ""), "indexed": (self.oid, "?"),
                "lag_seconds": (nullable_int, ""),
                "sync_error": (lambda y, r: self.obj(y, r, {
                    "message": (self.string, ""), "since": (self.time, "")}), "?"),
                "indexed_at": (self.time, "d"), "remote": (self.oid, "d"), "checked_at": (self.time, "d"),
                "blobs": (self.integer, "d"), "text_bytes": (self.integer, "d"),
                "symbols": (self.integer, "d"), "commits": (self.integer, "d"),
                "skipped": (lambda y, r: self.obj(y, r, {
                    "binary": (self.integer, ""), "oversize": (self.integer, ""),
                    "not_utf8": (self.integer, ""), "commits": (self.integer, "?")}), "d")})), ""),
            "vault": (lambda x, q: self.obj(x, q, {
                "notes": (self.integer, ""), "lines": (self.integer, ""),
                "defects": (self.integer, ""), "drifted": (self.integer, ""),
                "rejected_authors": (self.integer, ""),
                "skipped": (lambda y, r: self.obj(y, r, {
                    "oversize": (self.integer, ""), "unreadable": (self.integer, "")}), ""),
                "failed_commits": (self.integer, "?")}), ""),
            "author": (self.author, "d"),
        })

    def status_server(self, v, p):
        """3.2 and 7.6: `server` gains the caller's chain, its trust and the vaults in
        reach, and keeps `principal` and `agent`. A session without a caller (7.8 row
        35) has no chain."""
        identity = self.pattern(CHAIN_IDENTITY, "a person or agent identity")
        if not self.obj(v, p, {
            "version": (self.string, ""), "schema": (self.integer, ""),
            "role": (self.enum("indexer", "reader"), ""), "principal": (self.string, ""),
            "agent": (self.string, "?"),
            "chain": (self.list_of(identity), "?"),
            "identity_trust": (self.enum("credential", "local"), "?"),
            "vaults": (self.vaults, ""), "write_vaults": (self.list_of(self.vault), ""),
        }):
            return
        if ("chain" in v) != ("identity_trust" in v):
            self.err(p, "chain and identity_trust come together")
        chain = v.get("chain")
        if isinstance(chain, list) and chain and isinstance(chain[-1], str) and "agent" in v:
            if v["agent"] != chain[-1].split(":", 1)[-1]:
                self.err(p, "agent %r is not the actor's name in %r" % (v["agent"], chain))
        if isinstance(v.get("vaults"), list) and isinstance(v.get("write_vaults"), list):
            for vault in v["write_vaults"]:
                if vault not in v["vaults"]:
                    self.err(p, "write_vaults names %r, which vaults does not" % (vault,))
            if len(set(v["write_vaults"])) != len(v["write_vaults"]):
                self.err(p, "write_vaults names a vault twice")
            if "chain" not in v and (v["vaults"] or v["write_vaults"]):
                self.err(p, "vaults in reach without a caller")

    def error(self, v, p="error"):
        if not isinstance(v, dict) or set(v) != {"error"} or not isinstance(v["error"], dict):
            self.err(p, "not an error body: %r" % (v,))
            return
        e = v["error"]
        if e.get("code") not in ERROR_CODES:
            self.err(p, "code %r is not in contract 3.3" % e.get("code"))
        if not isinstance(e.get("message"), str):
            self.err(p, "no message")
        extra = {"invalid_argument": {"field"}, "ambiguous": {"candidates"},
                 "stale_checksum": {"checksum"}, "invalid_line": {"index", "reason"}}
        wanted = extra.get(e.get("code"), set())
        for key in e:
            if key not in {"code", "message"} | wanted:
                self.err(p, "unknown error field %r" % key)
        for key in sorted(wanted):
            if key not in e:
                self.err(p, "%s without %r" % (e.get("code"), key))
        if "field" in e:
            self.string(e["field"], p + ".field")
        if "checksum" in e:
            self.pattern(CHECKSUM, "a checksum")(e["checksum"], p + ".checksum")
        if "index" in e:
            self.integer(e["index"], p + ".index")
        if "reason" in e:
            self.string(e["reason"], p + ".reason")
        if "candidates" in e:
            self.list_of(self.loc)(e["candidates"], p + ".candidates")


def check(tool, args, ok, body):
    """The contract violations of one answer, as a list of strings."""
    args = args or {}
    c = Check(args.get("verbosity") == "detailed", args)
    if not ok:
        c.error(body)
    elif tool not in TOOLS:
        c.err(tool, "not one of the eight tools")
    else:
        getattr(c, tool)(body)
    return c.errors
