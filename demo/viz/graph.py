"""The memory as a graph, read through the eight tools as one lens.

A lens is a chain {as, for:[...]}. Everything in a lens graph comes from tool calls made
as that lens: status (what it may read), paged detailed regex searches (every line and
note it can read), links per note (supersession, evidence, anchors and drift), and map
(repositories). The union graph merges one lens per configured identity; layout.py
places the union once, so every lens shares the same coordinates.

Node ids: "n|vault|note", "l|vault|note|line_id", "c|repo|path", "k|repo|commit".
Python standard library only, 3.9 or later.
"""
import re
import time

import mcp
import roster as roster_mod

PROVENANCE = ("stated", "inferred", "hunch")


def nid(vault, note):
    return "n|%s|%s" % (vault, note)


def lid(vault, note, line_id):
    return "l|%s|%s|%s" % (vault, note, line_id)


def cid(repo, path):
    return "c|%s|%s" % (repo, path)


def kid(repo, commit):
    return "k|%s|%s" % (repo, commit)


def ref_id(o):
    """The node id a location object names, or None."""
    if not isinstance(o, dict):
        return None
    if isinstance(o.get("vault"), str) and isinstance(o.get("note"), str):
        return lid(o["vault"], o["note"], o["line_id"]) if o.get("line_id") else nid(o["vault"], o["note"])
    if isinstance(o.get("repo"), str) and isinstance(o.get("path"), str):
        return cid(o["repo"], o["path"])
    if isinstance(o.get("repo"), str) and isinstance(o.get("commit"), str):
        return kid(o["repo"], o["commit"])
    return None


_BODY = re.compile(r"^\s*-\s*\[[^\]]*\]\s*(.*?)(?:\s+#(?:stated|inferred|hunch)\b.*)?$")


def body_of(text):
    """The observation's words: the Markdown line without category, tags and stamp."""
    if isinstance(text, list):
        text = text[0] if text else ""
    m = _BODY.match(text or "")
    out = (m.group(1) if m else (text or "")).strip()
    out = re.sub(r"[;,]?\s*(?:replaces|supersedes)\s+\[\[[^\]]*\]\]", "", out).strip()
    # code://host/org/repo/path#Symbol@commit -> path Symbol@commit[:8]
    out = re.sub(r"code://[^/\s]+/[^/\s]+/[^/\s]+/([^#\s@]+)(?:#([^@\s]+))?(?:@([0-9a-f]{7,40}))?",
                 lambda m: m.group(1) + ((" " + m.group(2)) if m.group(2) else "") + (("@" + m.group(3)[:8]) if m.group(3) else ""),
                 out)
    return out[:240]


def mixed_kind(author):
    kind = (author or {}).get("kind")
    if kind in ("human", "ai"):
        return kind
    return "mixed"


def paged(client, tool, args, key, max_pages=50):
    out, cursor = [], None
    for _ in range(max_pages):
        a = dict(args)
        if cursor:
            a["cursor"] = cursor
        body = client.call(tool, a)
        out += body.get(key) or []
        if not body.get("more") or not body.get("cursor"):
            break
        cursor = body["cursor"]
    return out


def find_repos(client):
    """Repository ids and their file counts, from map: '' down through groups."""
    repos = []

    def walk(node, depth):
        if depth > 4:
            return
        try:
            body = client.call("map", {"node": node, "budget_tokens": 20000})
        except mcp.ToolError:
            return
        for ch in body.get("children") or []:
            if ch.get("kind") == "repo":
                repos.append({"id": ch["node"], "files": ch.get("files", 0)})
            elif ch.get("kind") == "group":
                walk(ch["node"], depth + 1)
    walk("", 0)
    return sorted(repos, key=lambda r: r["id"])


def repo_files(client, repo):
    """The top-level entries of a repository, from map: the code ring's quiet ticks."""
    try:
        body = client.call("map", {"node": repo, "budget_tokens": 20000})
    except mcp.ToolError:
        return []
    out = []
    for ch in body.get("children") or []:
        node = ch.get("node") or ""
        if node.startswith(repo + "/"):
            out.append({"path": node[len(repo) + 1:], "kind": ch.get("kind"), "files": ch.get("files", 1)})
    return out


def line_record(v, n, line, text, fallback_loc=None):
    """One line node from a detailed `line` object (search hit or read) and its text."""
    lloc = line.get("loc") or fallback_loc or {}
    author = line.get("author") or {}
    return {
        "vault": v, "note": n, "line_id": lloc.get("line_id"),
        "line_no": (lloc.get("lines") or [0])[0],
        "kind": mixed_kind(author), "prov": line.get("provenance") if line.get("provenance") in PROVENANCE else "stated",
        "cat": line.get("category"), "actor": author.get("actor"), "chain": author.get("chain") or [],
        "model": author.get("model"), "owners": author.get("owners") or {},
        "date": line.get("date"), "valid": line.get("valid") or {},
        "sup_by": [ref_id(s) for s in (line.get("superseded_by") or []) if ref_id(s)],
        "write_id": line.get("write_id"), "body": body_of(text),
        "anchored": bool(line.get("anchors")),
    }


def add_line(g, note, rec):
    """Adds a line to a lens graph. Two lines of one note with the same line_id (the
    binary gives identical text the same id) stay two nodes: the second gets the id
    l|vault|note|line_id#<line number>, so the count still equals status."""
    i = lid(rec["vault"], rec["note"], rec["line_id"])
    if i in g["lines"] and g["lines"][i]["line_no"] != rec["line_no"]:
        i = "%s#%d" % (i, rec["line_no"])
    rec["id"] = i
    g["lines"][i] = rec
    if i not in note["lines"]:
        note["lines"].append(i)


def add_edges(g, edges, seen):
    """links edges into the graph's edge list (sup, rel, ev, anc), deduplicated."""
    for e in edges:
        fr, to = ref_id(e.get("from")), ref_id(e.get("to"))
        if not fr or not to:
            continue
        kind = e.get("kind")
        if kind == "relation":
            k = "sup" if e.get("name") == "supersedes" else "rel"
        elif kind == "evidence":
            k = "ev"
        elif kind == "anchor":
            k = "anc"
        else:
            continue
        ed = {"k": k, "from": fr, "to": to}
        if k == "rel":
            ed["name"] = e.get("name")
        t = e.get("to") or {}
        if isinstance(t.get("repo"), str):
            ed["symbol"] = t.get("symbol")
            ed["commit"] = t.get("commit")
            if to not in g["code"]:
                g["code"][to] = {"id": to, "repo": t["repo"], "path": t.get("path"), "ambient": False}
            else:
                g["code"][to]["ambient"] = False
        if k == "anc":
            d = e.get("drift") or {}
            ed["drift"] = d.get("drift")
            ed["head"] = d.get("head")
        key = (k, fr, to, ed.get("commit"), ed.get("name"))
        if key in seen:
            continue
        seen.add(key)
        g["edges"].append(ed)


def status_totals(st):
    v = st.get("vault") or {}
    return {"lines": v.get("lines", 0), "notes": v.get("notes", 0), "drifted": v.get("drifted", 0)}


SEARCH = {"mode": "regex", "scope": ["notes"], "limit": 200, "verbosity": "detailed"}
LINE_RE = r"^\s*[-*+]\s*\["        # how an observation line begins; hits that are not lines are skipped


def read_hits(client, totals):
    """Search hits naming every note and every line the lens can read.

    The regex `.` answers with one hit per note first, then one per line of text: far
    more than the graph needs when the notes are long (the sources of a personal memory
    ran to 53,000 hits, of which 3,200 mattered). So: page `.` only until status's note
    count is in hand or a page brings no new note; then ask for the lines alone. If the
    two do not add up to what status counts, fall back to the whole `.` scan as before,
    so the short way can cost time but never a note or a line."""
    def count(hits):
        notes = {((h.get("loc") or {}).get("vault"), (h.get("loc") or {}).get("note")) for h in hits}
        lines = {(h["loc"].get("vault"), h["loc"].get("note"), tuple(h["loc"].get("lines") or ())) for h in hits
                 if h.get("line") and isinstance(h.get("loc"), dict)}
        return len(notes), len(lines)
    hits, cursor, seen = [], None, 0
    for _ in range(200):
        a = dict(SEARCH, query=".")
        if cursor:
            a["cursor"] = cursor
        body = client.call("search", a)
        hits += body.get("hits") or []
        n = count(hits)[0]
        if n >= totals["notes"] or n == seen or not body.get("more") or not body.get("cursor"):
            break
        seen, cursor = n, body["cursor"]
    if count(hits)[1] < totals["lines"]:
        hits += paged(client, "search", dict(SEARCH, query=LINE_RE), "hits", max_pages=2000)
    if count(hits) == (totals["notes"], totals["lines"]):
        return hits
    return paged(client, "search", dict(SEARCH, query="."), "hits")


def build_lens(client, lens, with_code=True):
    """One lens graph. `client` is an mcp.Client started as the lens."""
    t0 = time.time()
    st = client.call("status", {})
    server = st.get("server") or {}
    g = {
        "lens": lens, "key": roster_mod.lens_key(lens),
        "chain": server.get("chain") or [], "vaults": sorted(server.get("vaults") or []),
        "write_vaults": server.get("write_vaults") or [], "role": server.get("role"),
        "totals": status_totals(st),
        "notes": {}, "lines": {}, "edges": [], "code": {}, "repos": [],
    }
    for h in read_hits(client, g["totals"]):
        loc = h.get("loc") or {}
        v, n = loc.get("vault"), loc.get("note")
        if not (isinstance(v, str) and isinstance(n, str)):
            continue
        note = g["notes"].setdefault(nid(v, n), {"id": nid(v, n), "vault": v, "note": n, "lines": []})
        line = h.get("line")
        if not line:
            continue
        rec = line_record(v, n, dict(line, superseded_by=line.get("superseded_by") or h.get("superseded_by")),
                          h.get("text"), loc)
        if not rec["line_id"]:
            continue
        add_line(g, note, rec)
    for note in g["notes"].values():
        note["lines"].sort(key=lambda i: g["lines"][i]["line_no"])
    # Edges, one links call per note that holds lines.
    seen = set()
    for note in sorted(g["notes"].values(), key=lambda x: x["id"]):
        if not note["lines"]:
            continue
        add_edges(g, paged(client, "links", {"vault": note["vault"], "note": note["note"], "direction": "out",
                                             "limit": 200}, "edges"), seen)
    if with_code:
        g["repos"] = find_repos(client)
        for r in g["repos"]:
            for f in repo_files(client, r["id"]):
                i = cid(r["id"], f["path"])
                c = g["code"].setdefault(i, {"id": i, "repo": r["id"], "path": f["path"], "ambient": True})
                c.update(map=True, dir=f["kind"] == "dir", files=f["files"])    # listed by the repository map
    g["ms"] = round((time.time() - t0) * 1000)
    return g


def refresh_note(client, g, vault, note):
    """Re-reads one note of a lens graph in place, as the lens: its lines from `read`
    (detailed), its edges from `links`, and the totals from `status`. Used after a
    write, instead of rebuilding the whole graph."""
    body = client.call("read", {"vault": vault, "note": note, "verbosity": "detailed"})
    rows = (body.get("text") or "").split("\n")
    k = nid(vault, note)
    old = set(g["notes"].get(k, {}).get("lines") or [])
    for i in old:
        g["lines"].pop(i, None)
    rec_note = {"id": k, "vault": vault, "note": note, "lines": []}
    g["notes"][k] = rec_note
    sup = {}
    for s in body.get("superseded") or []:
        sup.setdefault(s.get("line"), []).extend(s.get("by") or [])
    for line in body.get("lines") or []:
        lloc = line.get("loc") or {}
        n = (lloc.get("lines") or [0])[0]
        text = rows[n - 1] if 0 < n <= len(rows) else ""
        rec = line_record(vault, note, dict(line, superseded_by=line.get("superseded_by") or sup.get(n)), text)
        if rec["line_id"]:
            add_line(g, rec_note, rec)
    rec_note["lines"].sort(key=lambda i: g["lines"][i]["line_no"])
    mine = old | set(rec_note["lines"]) | {k}
    g["edges"] = [e for e in g["edges"] if e["from"] not in mine]
    seen = {(e["k"], e["from"], e["to"], e.get("commit"), e.get("name")) for e in g["edges"]}
    add_edges(g, paged(client, "links", {"vault": vault, "note": note, "direction": "out", "limit": 200}, "edges"), seen)
    g["totals"] = status_totals(client.call("status", {}))
    return g


def merge(graphs):
    """The union of several lens graphs: every note, line, edge and code node any of
    them saw. Used for layout only; it is never sent to a page."""
    u = {"notes": {}, "lines": {}, "edges": [], "code": {}, "repos": {}, "vaults": set()}
    seen = set()
    for g in graphs:
        u["vaults"].update(g["vaults"])
        for k, n in g["notes"].items():
            cur = u["notes"].setdefault(k, {"id": k, "vault": n["vault"], "note": n["note"], "lines": []})
            for i in n["lines"]:
                if i not in cur["lines"]:
                    cur["lines"].append(i)
        u["lines"].update(g["lines"])
        for e in g["edges"]:
            key = (e["k"], e["from"], e["to"], e.get("commit"), e.get("name"))
            if key not in seen:
                seen.add(key)
                u["edges"].append(e)
        for k, c in g["code"].items():
            old = u["code"].get(k)
            if old is None or not c.get("ambient"):
                u["code"][k] = dict(c)
            if old is not None and old.get("map"):          # what the map says of a file stays said
                u["code"][k].update(map=True, dir=old.get("dir"), files=old.get("files"))
        for r in g["repos"]:
            u["repos"][r["id"]] = r
    for n in u["notes"].values():
        n["lines"].sort(key=lambda i: u["lines"][i]["line_no"])
    u["repos"] = sorted(u["repos"].values(), key=lambda r: r["id"])
    u["vaults"] = sorted(u["vaults"])
    return u


def union_lenses(roster):
    """One lens per configured identity, each as itself."""
    return [{"as": i, "for": []} for i in roster.identities()]


def build_union(exograph, root, roster, log=lambda *a: None, keep=None):
    """The union of one lens graph per identity. keep: a dict that receives each lens
    graph by lens key, for a caller that wants one of them again at once."""
    graphs, t0 = [], time.time()
    for lens in union_lenses(roster):
        argv = [exograph, "serve", "--root", root] + roster_mod.lens_argv(lens)
        try:
            c = mcp.Client(argv, name="exograph-viz-union")
        except mcp.ChildError as e:
            log("union: %s cannot start: %s" % (lens["as"], e.message))
            continue
        try:
            graphs.append(build_lens(c, lens, with_code=not graphs))
            if keep is not None:
                keep[roster_mod.lens_key(lens)] = graphs[-1]
        except (mcp.ChildError, mcp.ToolError) as e:
            log("union: %s failed: %s" % (lens["as"], e))
        finally:
            c.close()
    u = merge(graphs)
    u["ms"] = round((time.time() - t0) * 1000)
    return u
