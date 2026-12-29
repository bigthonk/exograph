#!/usr/bin/env python3
"""The live atlas of an Exograph root: a local web page that draws the memory as one
picture and shows every tool call as light flowing through it.

    python3 demo/viz/server.py --root demo/.root [--exograph <bin>] [--port 0]
                               [--lens person:dario] [--events DIR] [--record DIR]

It serves http://127.0.0.1:<port>/ and nothing else: there is no authentication, and
the page shows whatever the chosen lens may read, so it must never face a network.
Everything the page shows comes from the eight tools, called as the viewing lens; the
roster comes from exograph.toml and live traffic from the tap's event files
(demo/viz/tap.py). Python standard library only, 3.9 or later.
"""
import argparse
import collections
import copy
import hashlib
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import atlas as atlas_mod  # noqa: E402
import events as events_mod  # noqa: E402
import graph as graph_mod  # noqa: E402
import layout as layout_mod  # noqa: E402
import mcp  # noqa: E402
import roster as roster_mod  # noqa: E402

REPO = os.path.dirname(os.path.dirname(HERE))
STATIC = os.path.join(HERE, "static")
STATIC_FILES = {
    "index.html": "text/html; charset=utf-8",
    "viz.css": "text/css; charset=utf-8",
    "viz.js": "text/javascript; charset=utf-8",
    "model.js": "text/javascript; charset=utf-8",
    "terrain.js": "text/javascript; charset=utf-8",
    "render.js": "text/javascript; charset=utf-8",
    "strip.js": "text/javascript; charset=utf-8",
    "search.js": "text/javascript; charset=utf-8",
    "flow.js": "text/javascript; charset=utf-8",
    "panel.js": "text/javascript; charset=utf-8",
}
READ_TOOLS = {"search", "read", "links", "symbol", "history", "map", "status"}
MAX_BODY = 16 * 1024
MAX_FRAME = 16 * 1024 * 1024
POOL_MAX = 6
GRAPHS_MAX = 6
SUBS_MAX = 32           # open event streams; one more is refused with 503
SUB_QUEUE_MAX = 2000    # messages waiting for one stream; a stream that falls this far behind is closed
DEMO_ROOT = os.path.join(REPO, "demo", ".root")
CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self'; script-src 'self'; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")


def log(msg):
    sys.stderr.write("viz: %s\n" % msg)
    sys.stderr.flush()


def find_exograph(given):
    portable = os.path.join(REPO, "rattle", "rust", "target", "release", "exograph")
    for cand in [given, os.environ.get("EXOGRAPH_BINARY"), portable, shutil.which("exograph")]:
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return os.path.abspath(cand)
    return None


class HttpError(Exception):
    def __init__(self, status, code, message=""):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


# ---------------------------------------------------------------------------- pool

class Pool:
    """One `exograph serve` child per lens chain, least recently used first out."""

    def __init__(self, exograph, root, size=POOL_MAX):
        self.exograph, self.root, self.size = exograph, root, size
        self.children = collections.OrderedDict()
        self.lock = threading.Lock()

    def argv(self, lens):
        return [self.exograph, "serve", "--root", self.root] + roster_mod.lens_argv(lens)

    def get(self, lens):
        key = roster_mod.lens_key(lens)
        with self.lock:
            c = self.children.get(key)
            if c is not None and c.alive():
                self.children.move_to_end(key)
                return c
            if c is not None:
                self.children.pop(key, None)
        c = mcp.Client(self.argv(lens), timeout=10.0)       # may raise ChildError
        with self.lock:
            old = self.children.pop(key, None)
            self.children[key] = c
            while len(self.children) > self.size:
                _, gone = self.children.popitem(last=False)
                threading.Thread(target=gone.close, daemon=True).start()
        if old is not None:
            threading.Thread(target=old.close, daemon=True).start()
        return c

    def call_raw(self, lens, tool, args):
        """A tools/call result as the lens; a dead child is restarted once."""
        for attempt in (0, 1):
            c = self.get(lens)
            try:
                return c.call_raw(tool, args)
            except mcp.ChildError as e:
                if attempt or e.code == "timeout":
                    raise
                c.kill()

    def run(self, lens, fn):
        for attempt in (0, 1):
            c = self.get(lens)
            try:
                return fn(c)
            except mcp.ChildError as e:
                if attempt or e.code == "timeout":
                    raise
                c.kill()

    def close(self):
        with self.lock:
            cs = list(self.children.values())
            self.children.clear()
        for c in cs:
            c.close()


# ---------------------------------------------------------------------------- state

class State:
    def __init__(self, args):
        self.root = os.path.abspath(args.root)
        self.exograph = args.exograph
        self.roster = roster_mod.load(self.root)
        self.events_dir = os.path.abspath(args.events or os.path.join(self.root, "viz", "events"))
        os.makedirs(self.events_dir, mode=0o700, exist_ok=True)
        self.pool = Pool(self.exograph, self.root)
        self.lock = threading.RLock()
        self.graphs = collections.OrderedDict()   # lens key -> lens graph, least recently used first
        self.graph_lock = collections.defaultdict(threading.Lock)
        self.union = None
        self.layout = None
        self.subs = set()           # Subscriber
        self.subs_lock = threading.Lock()
        self.ring = collections.deque(maxlen=2000)     # (id, event)
        self.next_id = 1
        self.page_writers = {}
        self.default_lens = args.lens
        self.record_dir = args.record
        self.frames = 0
        self.done = threading.Event()
        self.started = time.time()
        self.indexer = None         # whether any child reported role "indexer" at the last poll
        self.operator = bool(getattr(args, "operator", False))
        self.seen_writes = set()
        self.last_write = 0.0       # the poll leaves a write seen through the tap to its own refresh
        self.refresh_locks = {}
        self.demo_root = os.path.realpath(self.root) == os.path.realpath(DEMO_ROOT)
        self.seed = {}

    # -- union and layout, once
    def build(self):
        t = time.time()
        self.seed = {}      # the union's own lens graphs: the default lens need not be read twice
        self.union = graph_mod.build_union(self.exograph, self.root, self.roster, log, keep=self.seed)
        self.layout = layout_mod.place(self.roster, self.union)
        log("union: %d notes, %d lines, %d edges in %d ms; layout in %d ms: %d territories, %d districts" % (
            len(self.union["notes"]), len(self.union["lines"]), len(self.union["edges"]),
            self.union["ms"], (time.time() - t) * 1000 - self.union["ms"],
            len(self.layout["territories"]), len(self.layout["districts"])))

    # -- lens graphs
    def lens_graph(self, lens, refresh=False):
        key = roster_mod.lens_key(lens)
        with self.graph_lock[key]:
            with self.lock:
                g = None if refresh else self.graphs.get(key)
                if g is not None:
                    self.graphs.move_to_end(key)
            if g is None:
                g = None if refresh else self.seed.pop(key, None)
                if g is None:
                    g = self.pool.run(lens, lambda c: graph_mod.build_lens(c, lens, with_code=False))
                self.finish(g)
                with self.lock:
                    self.graphs[key] = g
                    self.trim_graphs()
            return g

    def finish(self, g):
        # The reefs are the same for all, and so are the files the repository map lists.
        # A file the map does not list is in the union only because some lens's line is
        # anchored to it: that goes to the lenses that read the line (it is in their own
        # graph already) and to no other, or a lens would learn of anchors in sealed vaults.
        g["repos"] = self.union["repos"]
        for k, c in self.union["code"].items():
            if c.get("map"):
                g["code"].setdefault(k, {"id": c["id"], "repo": c["repo"], "path": c["path"], "ambient": True,
                                         "dir": bool(c.get("dir")), "files": c.get("files")})
        self.place_new(g)
        with self.lock:
            # titles, dates, territories and the record, as this lens reads them
            g["atlas"] = atlas_mod.describe(self.layout["tree"], g)

    def subscribed(self):
        with self.subs_lock:
            return {s.key for s in self.subs}

    def trim_graphs(self):
        """At most GRAPHS_MAX lens graphs are kept; a lens with an open event stream stays."""
        keep = self.subscribed()
        for k in list(self.graphs):
            if len(self.graphs) <= GRAPHS_MAX:
                break
            if k not in keep:
                self.graphs.pop(k, None)

    def place_new(self, g):
        """Places nodes the union layout has not seen (notes and lines written since).
        Sources are never placed: the page lays them along the record."""
        with self.lock:
            L = self.layout
            for n in sorted(g["notes"].values(), key=lambda n: n["id"]):
                if n["id"] not in L["pos"] and not atlas_mod.is_source(n["note"], len(n["lines"])):
                    _terr, dist = atlas_mod.home(L["tree"], n["vault"], n["note"])
                    layout_mod.add_note(L, n["vault"], n["id"], dist, len(n["lines"]))
            for n in sorted(g["notes"].values(), key=lambda n: n["id"]):
                if n["id"] not in L["pos"]:
                    continue
                for j, i in enumerate(n["lines"]):
                    if i not in L["pos"]:
                        known = sum(1 for x in n["lines"] if x in L["pos"])
                        layout_mod.add_line(L, n["id"], i, known)
            for k, c in g["code"].items():
                if k not in L["pos"]:
                    p = layout_mod.code_pos(L, c["repo"], c["path"])
                    if p:
                        L["pos"][k] = p

    def view(self, g):
        """The JSON a page gets for one lens (version 2). Unreadable vaults are sealed
        outlines: name and slot only; no note, source, territory, district or count of
        theirs is in g, so none can be sent. The layout is read under the lock: a write
        seen by another thread grows its dicts."""
        with self.lock:
            return self._view(g)

    def _view(self, g):
        L = self.layout
        A = g.get("atlas") or atlas_mod.describe(L["tree"], g)
        readable = set(g["vaults"])
        slots = []
        for v in layout_mod.roster_vaults(self.roster) + [v for v in L["slots"] if v not in
                                                          layout_mod.roster_vaults(self.roster)]:
            s = L["slots"].get(v)
            if not s:
                continue
            item = {"v": v, "kind": s["kind"], "x": s["x"], "y": s["y"], "r": s["r"], "sealed": v not in readable,
                    "token": s["token"], "tx": s["tx"], "ty": s["ty"]}
            if v in readable:
                if "pad" in s:
                    item["pad"] = s["pad"]
                item["lines"] = sum(1 for ln in g["lines"].values() if ln["vault"] == v)
                item["notes"] = sum(1 for n in g["notes"].values() if n["vault"] == v)
            slots.append(item)
        pos = L["pos"]
        notes = []
        for n in sorted(g["notes"].values(), key=lambda n: n["id"]):
            a = A["notes"].get(n["id"])
            if a is None or (not a["src"] and n["id"] not in pos):
                continue
            d = {"id": n["id"], "vault": n["vault"], "note": n["note"], "n": len(n["lines"]), "title": a["title"],
                 "date": a["date"], "folder": a["folder"], "src": a["src"]}
            if a["src"]:        # a source has a place in the record, none on the map
                d.update(rail=a["rail"], cites=a["cites"], refs=a["refs"], tint=a["tint"])
            else:
                d.update(x=pos[n["id"]][0], y=pos[n["id"]][1], h=L["half"].get(n["id"], 7), r=L["foot"].get(n["id"], 7),
                         terr=a["terr"], dist=a["dist"], imp=a["imp"])
                if n["id"] in L["tags"]:
                    d["tag"] = L["tags"][n["id"]]
            notes.append(d)
        superseded = set()
        for ln in g["lines"].values():
            if ln["sup_by"]:
                superseded.add(ln["id"])
        for e in g["edges"]:
            if e["k"] == "sup":
                superseded.add(e["to"])
        lines = []
        for ln in sorted(g["lines"].values(), key=lambda x: x["id"]):
            if ln["id"] not in pos:
                continue
            d = {k: ln[k] for k in ("id", "vault", "note", "line_id", "kind", "prov", "cat", "actor", "chain", "model",
                                    "owners", "date", "valid", "body", "write_id", "anchored")}
            d["no"] = ln["line_no"]
            d["sup_by"] = [s for s in ln["sup_by"] if s in g["lines"]]
            d["superseded"] = ln["id"] in superseded
            d["x"], d["y"] = pos[ln["id"]]
            lines.append(d)
        ids = set(g["lines"]) | set(g["notes"]) | set(g["code"])
        edges = [e for e in g["edges"] if e["from"] in ids and e["to"] in ids]
        code = [{"id": c["id"], "repo": c["repo"], "path": c["path"], "x": pos[c["id"]][0], "y": pos[c["id"]][1],
                 "ambient": bool(c.get("ambient")), "dir": bool(c.get("dir"))}
                for c in sorted(g["code"].values(), key=lambda c: c["id"]) if c["id"] in pos]
        avatars = [dict(id=i, **a) for i, a in sorted(L["avatars"].items())]
        territories = [dict(t, **L["territories"][t["id"]]) for t in A["territories"] if t["id"] in L["territories"]]
        districts = [dict(d, **L["districts"][d["id"]]) for d in A["districts"] if d["id"] in L["districts"]]
        for rec in territories + districts:         # the clear ground kept for a folder's name
            if rec["id"] in L["plates"]:
                rec["plate"] = L["plates"][rec["id"]]
        out = {
            "v": 2,
            "lens": {"as": g["lens"]["as"], "for": g["lens"].get("for") or [], "key": g["key"], "chain": g["chain"],
                     "vaults": g["vaults"], "write_vaults": g["write_vaults"], "role": g["role"]},
            "organisation": self.roster.organisation, "bounds": L["bounds"], "extent": self.extent(readable),
            "line_r": L["params"]["line_r"], "min_gap": L["params"]["min_gap"], "coast_pad": L["params"]["coast_pad"],
            "repos": [{"id": r, **v} for r, v in sorted(L["reefs"].items())],
            "slots": slots, "avatars": avatars, "notes": notes, "lines": lines, "edges": edges, "code": code,
            "territories": territories, "districts": districts,
            "totals": g["totals"], "etag": self.etag(g),
        }
        return out

    def extent(self, readable):
        """The box round what this lens's page draws: the land of the islands it reads
        (their district discs and the coast round them), a plain disc for each sealed or
        empty island, and the reefs. `bounds` is the box round every slot, the same for
        all lenses; this one is tighter, and says nothing a lens is not sent anyway."""
        with self.lock:
            L = self.layout
            land = {}
            for did, d in L["districts"].items():
                land.setdefault(L["tree"]["districts"][did]["vault"], []).append(d)
            discs = [(r["x"], r["y"], r["r"]) for r in L["reefs"].values()]
            for v, s in L["slots"].items():
                if v in readable and land.get(v):
                    pad = s.get("pad", L["params"]["coast_pad"])
                    discs += [(d["x"], d["y"], d["r"] + pad) for d in land[v]]
                    discs += [(c[0], c[1], c[2] + pad) for tid, t in L["territories"].items()
                              if L["tree"]["territories"][tid]["vault"] == v for c in t.get("caps", ())]
                else:
                    discs.append((s["tx"], s["ty"], s["token"] + 0.5 * L["params"]["min_gap"]))
        if not discs:
            return L["bounds"]
        return [round(min(x - r for x, y, r in discs), 1), round(min(y - r for x, y, r in discs), 1),
                round(max(x + r for x, y, r in discs), 1), round(max(y + r for x, y, r in discs), 1)]

    def etag(self, g):
        # Only what this lens may read goes in: a count over the whole layout would let
        # a lens work out how much sits in vaults sealed to it.
        t = g["totals"]
        raw = "%s|%s|%s|%d|%d|%d|%d" % (g["key"], t.get("lines"), t.get("notes"), len(g["lines"]), len(g["notes"]),
                                         len(g["code"]), len(g["edges"]))
        return '"%s"' % hashlib.sha1(raw.encode()).hexdigest()[:16]

    # -- events
    def page_writer(self, lens):
        key = roster_mod.lens_key(lens)
        with self.lock:
            w = self.page_writers.get(key)
            if w is None:
                sess = "page-" + hashlib.sha1(key.encode()).hexdigest()[:10]
                chain = list(lens.get("for") or []) + [lens["as"]]
                w = events_mod.Writer(self.events_dir, sess, chain, "page")
                # continue the sequence of an earlier run of this page session
                try:
                    with open(os.path.join(self.events_dir, sess + ".jsonl"), "rb") as f:
                        w.seq = sum(1 for _ in f)
                except OSError:
                    pass
                self.page_writers[key] = w
            return w

    def publish(self, ev):
        with self.lock:
            eid = self.next_id
            self.next_id += 1
            self.ring.append((eid, ev))
        with self.subs_lock:
            subs = list(self.subs)
        for s in subs:
            s.offer(("event", eid, ev))
        if ev.get("type") == "call" and ev.get("write") and ev.get("ok"):
            w = ev["write"]
            key = (w.get("write_id"), w.get("vault"), w.get("note"))
            if key not in self.seen_writes:
                self.seen_writes.add(key)
                self.last_write = time.time()
                threading.Thread(target=self.refresh_after_write, args=(w,), daemon=True).start()
        return eid

    def refresh_after_write(self, w):
        """Each cached lens that may read the vault re-reads the one note written, in
        parallel, then pushes the difference to its pages."""
        new_ids = set(w.get("line_ids") or [])
        with self.lock:
            lenses = [g["lens"] for g in self.graphs.values() if w.get("vault") in g["vaults"]]
        threads = [threading.Thread(target=self.refresh_lens, args=(lens, w.get("vault"), w.get("note"), new_ids),
                                    daemon=True) for lens in lenses]
        for t in threads:
            t.start()

    def refresh_lens(self, lens, vault=None, note=None, new_ids=None, wait=True):
        """One refresh at a time per lens; the 5 s poll skips a lens that is busy."""
        key = roster_mod.lens_key(lens)
        with self.lock:
            lk = self.refresh_locks.setdefault(key, threading.Lock())
        if not lk.acquire(blocking=wait):
            return
        try:
            if vault and note:
                self._refresh_note(lens, key, vault, note, new_ids or set())
            else:
                self._rebuild(lens, key)
        except Exception as e:             # whatever went wrong, the next poll tries again
            log("refresh %s: %s: %s" % (key, type(e).__name__, e))
        finally:
            lk.release()

    def _rebuild(self, lens, key):
        with self.lock:
            old = self.graphs.get(key)
        g = self.lens_graph(lens, refresh=True)
        if old is not None:
            self.push_delta(key, old, g, None, None, ())

    def _refresh_note(self, lens, key, vault, note, new_ids):
        """Incremental: `read` shows a new line at once; `links` answers not_found for it
        until the index has it (about 2.4 s, measured), so wait for that, up to 5 s.
        Then re-read only this note: its lines (read) and its edges (links)."""
        with self.lock:
            old = self.graphs.get(key)
        if old is None:
            return
        t0 = time.time()
        for lid in sorted(new_ids):
            ok_at = None
            while time.time() - t0 < 5.0:
                try:
                    e = self.pool.run(lens, lambda c: c.call("links", {"vault": vault, "note": note, "line_id": lid,
                                                                         "direction": "out", "limit": 200}))
                except mcp.ToolError:      # not_found: links has not indexed the line yet
                    time.sleep(0.1)
                    continue
                ok_at = ok_at or time.time()
                # indexed; its evidence lands with it, but allow a moment if none showed
                if any(x.get("kind") == "evidence" for x in e.get("edges") or []) or time.time() - ok_at > 0.6:
                    break
                time.sleep(0.1)
        g = copy.deepcopy(old)
        self.pool.run(lens, lambda c: graph_mod.refresh_note(c, g, vault, note))
        self.finish(g)
        with self.lock:
            if self.graphs.get(key) is old:
                self.graphs[key] = g
        self.push_delta(key, old, g, vault, note, new_ids)

    def push_delta(self, key, old, g, vault, note, new_ids):
        delta = self.diff(old, g)
        if any(delta[k] for k in ("add_nodes", "add_edges", "update_nodes", "update_notes", "territories", "districts",
                                  "del_nodes", "del_edges")):
            delta["lens"] = key
            delta["write_lines"] = sorted(graph_mod.lid(vault, note, i) for i in (new_ids or ()) if vault and note)
            with self.subs_lock:
                subs = list(self.subs)
            for s in subs:
                if s.key == key:
                    s.offer(("delta", None, delta))

    def diff(self, old, new):
        v_old, v_new = self.view(old), self.view(new)
        before = {x["id"]: x for x in v_old["notes"] + v_old["lines"] + v_old["code"]}
        add, upd, notes = [], [], []
        for kind in ("notes", "lines", "code"):
            for x in v_new[kind]:
                if x["id"] not in before:
                    add.append(dict(x, t=kind[:-1] if kind != "code" else "code"))
                elif kind == "lines" and (x["superseded"] != before[x["id"]].get("superseded") or
                                          x["sup_by"] != before[x["id"]].get("sup_by")):
                    upd.append(dict(x, t="line"))
                elif kind == "notes" and x != before[x["id"]]:
                    notes.append(x)         # a line more, a source cited again, a place in the record moved
        ek = lambda e: (e["k"], e["from"], e["to"], e.get("commit"), e.get("name"))
        old_e = {ek(e) for e in v_old["edges"]}
        add_e = [e for e in v_new["edges"] if ek(e) not in old_e]
        after = {x["id"] for kind in ("notes", "lines", "code") for x in v_new[kind]}
        new_e = {ek(e) for e in v_new["edges"]}
        out = {"add_nodes": add, "add_edges": add_e, "update_nodes": upd, "update_notes": notes,
               "del_nodes": sorted(i for i in before if i not in after),
               "del_edges": sum(1 for e in old_e if e not in new_e),
               "totals": v_new["totals"], "slots": v_new["slots"], "extent": v_new["extent"]}
        for kind in ("territories", "districts"):       # a count changed, a disc grew, a folder is new
            was = {x["id"]: x for x in v_old[kind]}
            out[kind] = [x for x in v_new[kind] if was.get(x["id"]) != x]
        return out

    def filter_event(self, ev, g):
        """An event as one lens may see it. A lens that shares an identity with the
        caller's chain sees the call: its arguments and what it touched, less anything
        the lens may not read, which leaves no trace and no count (docs/CONTRACT.md row
        89). Any other session is anonymous: that a call happened, its tool and its time,
        and no caller, arguments or places; no tool would tell the lens more. A write the
        lens may read keeps its caller, because the new line, with its author, is
        readable through search anyway. --operator shows every caller and place (still
        filtered by access) for a person running the demo, who sees every terminal."""
        out = {k: ev.get(k) for k in ("session", "seq", "t", "source", "type", "tool", "ok", "error", "ms", "exit")}
        lens_ids = set(g["chain"]) | {g["lens"]["as"]} | set(g["lens"].get("for") or [])
        ev_chain = list(ev.get("chain") or [])
        shared = bool(lens_ids & set(ev_chain))
        readable = set(g["vaults"])
        w = ev.get("write")
        write_out = None
        if w and w.get("vault") in readable:
            write_out = {"vault": w["vault"], "note": w.get("note"), "write_id": w.get("write_id"),
                         "line_ids": w.get("line_ids") or [], "note_id": graph_mod.nid(w["vault"], w.get("note") or "")}
        if not shared and not self.operator:
            out.update({"chain": ev_chain if write_out else None, "args": None, "touched": [], "write": write_out,
                        "client": None, "anonymous": True})
            return out
        out["chain"] = ev_chain
        out["client"] = ev.get("client")
        if ev.get("type") == "start_failed":
            out["message"] = (ev.get("message") or "")[:300]
        out["args"] = ev.get("args") if shared else None
        L = self.layout
        args = ev.get("args") if isinstance(ev.get("args"), dict) else {}
        touched = []
        # history: the file asked about, then its commits stacked outward from its tick,
        # oldest nearest, so the answer reads as time moving away from the code
        hist_file = None
        if ev.get("tool") == "history" and isinstance(args.get("path"), str):
            repos = args.get("repo") if isinstance(args.get("repo"), list) else [args.get("repo")]
            repo = next((r for r in repos if isinstance(r, str) and r in L["reefs"]), None)
            if repo:
                hist_file = (repo, args["path"])
                i = graph_mod.cid(repo, args["path"])
                p = L["pos"].get(i) or layout_mod.code_pos(L, repo, args["path"])
                touched.append({"id": i, "x": p[0], "y": p[1], "label": args["path"][-60:], "rank": 0})
        commits = [t for t in ev.get("touched") or [] if t.get("k") == "commit"]
        for t in ev.get("touched") or []:
            k = t.get("k")
            entry = None
            if k in ("line", "note"):
                if t.get("vault") not in readable:
                    continue
                i = graph_mod.lid(t["vault"], t["note"], t["line_id"]) if k == "line" else \
                    graph_mod.nid(t["vault"], t["note"])
                if i in g["lines"] or i in g["notes"]:
                    entry = {"id": i}
                elif k == "line" and w and t.get("line_id") in (w.get("line_ids") or []):
                    entry = {"id": i, "new": True, "note_id": graph_mod.nid(t["vault"], t["note"])}
                elif graph_mod.nid(t["vault"], t["note"]) in g["notes"]:
                    entry = {"id": graph_mod.nid(t["vault"], t["note"])}
            elif k in ("code", "commit"):
                if t.get("repo") not in L["reefs"]:
                    continue
                if k == "code":
                    i = graph_mod.cid(t["repo"], t["path"])
                    p = L["pos"].get(i) or layout_mod.code_pos(L, t["repo"], t["path"])
                    entry = {"id": i, "x": p[0], "y": p[1], "label": t["path"][-60:]}
                    if t.get("symbol"):
                        entry["symbol"] = t["symbol"][:80]
                else:
                    i = graph_mod.kid(t["repo"], t["commit"])
                    if hist_file and t["repo"] == hist_file[0]:
                        n = len(commits) - 1 - commits.index(t)
                        p = layout_mod.code_pos(L, t["repo"], t["commit"], stack=(hist_file[1], n))
                        entry = {"id": i, "x": p[0], "y": p[1], "label": t["commit"][:8], "stack": n}
                    else:
                        p = layout_mod.code_pos(L, t["repo"], t["commit"], commit=True)
                        entry = {"id": i, "x": p[0], "y": p[1], "label": t["commit"][:8]}
            if entry is None:
                continue
            if "rank" in t:
                entry["rank"] = t["rank"]
            touched.append(entry)
        seen, uniq = set(), []
        for e in touched:
            if e["id"] not in seen:
                seen.add(e["id"])
                uniq.append(e)
        out["touched"] = uniq
        out["write"] = write_out
        # where an unanswered question bounced: only when the lens may see the args
        if out["args"] and ev.get("type") == "call" and (not ev.get("ok") or not uniq):
            v = args.get("vault")
            if isinstance(v, list):
                v = v[0] if v else None
            if isinstance(v, str) and v in L["slots"]:
                out["target_vault"] = v
        return out

    def tail(self, stop):
        """Polls the event directory every 100 ms; publishes each complete new line."""
        offsets = {}
        partial = {}
        for name in os.listdir(self.events_dir):       # start at the end of what exists
            if name.endswith(".jsonl"):
                try:
                    offsets[name] = os.path.getsize(os.path.join(self.events_dir, name))
                except OSError:
                    pass
        while not stop.is_set():
            try:
                names = sorted(n for n in os.listdir(self.events_dir) if n.endswith(".jsonl"))
            except OSError:
                names = []
            for name in names:
                path = os.path.join(self.events_dir, name)
                try:
                    size = os.path.getsize(path)
                except OSError:
                    continue
                off = offsets.get(name, 0)
                if size <= off:
                    continue
                try:
                    with open(path, "rb") as f:
                        f.seek(off)
                        data = f.read(min(size - off, 4 << 20))
                except OSError:
                    continue
                offsets[name] = off + len(data)
                buf = partial.pop(name, b"") + data
                lines = buf.split(b"\n")
                if lines[-1]:
                    partial[name] = lines[-1]
                for line in lines[:-1]:
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(ev, dict) and ev.get("v") == 1:
                        self.publish(ev)
            stop.wait(0.1)

    def poll_totals(self, stop):
        """Every 5 s, for each lens a page is watching: a lens whose status totals
        changed is rebuilt (writes made outside the tap: `exograph call`, a hand edit).
        Lenses nobody watches are not polled, so their children are not restarted."""
        while not stop.wait(5.0):
            if time.time() - self.last_write < 12:
                continue
            keys = self.subscribed()
            with self.lock:
                lenses = [(g["lens"], dict(g["totals"])) for k, g in self.graphs.items() if k in keys]
            roles = []
            for lens, totals in lenses:
                try:
                    st = self.pool.run(lens, lambda c: c.call("status", {}))
                except Exception:
                    continue
                v = st.get("vault") or {}
                roles.append((st.get("server") or {}).get("role"))
                if v.get("lines") != totals.get("lines") or v.get("notes") != totals.get("notes"):
                    self.refresh_lens(lens, wait=False)
            if roles:
                ind = "indexer" in roles
                if ind != self.indexer:
                    self.indexer = ind
                    self.broadcast_status()

    def status_obj(self):
        # demo_root: the page names demo/as-amara and demo/as-elif only when they point here
        return {"indexer": self.indexer, "demo_root": self.demo_root}

    def broadcast_status(self):
        with self.subs_lock:
            subs = list(self.subs)
        for s in subs:
            s.offer(("status", None, self.status_obj()))


class Subscriber:
    def __init__(self, key):
        self.key = key
        self.q = queue.Queue(maxsize=SUB_QUEUE_MAX)
        self.overflow = False

    def offer(self, item):
        """Queues a message; a stream too far behind is marked and closed by its thread."""
        try:
            self.q.put_nowait(item)
        except queue.Full:
            self.overflow = True


# ---------------------------------------------------------------------------- beats

def load_beats(state):
    """tour.json's choreography with the calls taken from demo/scenario/beats.json by
    step id, and $line:<key> resolved through <root>/seeded.json. Nothing is copied."""
    tour_path = os.path.join(HERE, "tour.json")
    beats_path = os.path.join(REPO, "demo", "scenario", "beats.json")
    seeded_path = os.path.join(state.root, "seeded.json")
    if not (os.path.isfile(tour_path) and os.path.isfile(beats_path) and os.path.isfile(seeded_path)):
        return None
    tour = json.load(open(tour_path))
    beats = json.load(open(beats_path))
    seeded = json.load(open(seeded_path)).get("lines") or {}
    steps = {s["id"]: s for s in beats.get("steps") or []}

    def resolve(x):
        if isinstance(x, str) and x.startswith("$line:"):
            k = x[6:]
            return (seeded.get(k) or {}).get("line_id", x)
        if isinstance(x, list):
            return [resolve(v) for v in x]
        if isinstance(x, dict):
            return {k: resolve(v) for k, v in x.items()}
        return x
    out = []
    for b in tour.get("beats") or []:
        bb = {k: resolve(v) for k, v in b.items() if k != "calls"}
        calls = []
        for c in b.get("calls") or []:
            st = steps.get(c["step"])
            if not st:
                continue
            w = st.get("with") or {}
            src = (w.get("calls") or [])
            if c.get("call", 0) >= len(src):
                continue
            call = src[c.get("call", 0)]
            sess = w.get("session") or {}
            who = {"as": call.get("as") or sess.get("as"), "for": call.get("for") or sess.get("for") or []}
            if call.get("tool") not in READ_TOOLS:
                continue
            calls.append({"step": c["step"], "pane": c.get("pane", 0), "at": c.get("at", 0), "as": who["as"],
                          "for": who["for"], "tool": call["tool"], "args": resolve(call.get("args") or {}),
                          "title": st.get("title"), "beat": st.get("beat"), "caption": st.get("caption")})
        bb["calls"] = calls
        out.append(bb)
    return {"beats": out}


# ---------------------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "exograph-viz/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    @property
    def state(self):
        return self.server.state

    def origin(self):
        return "http://127.0.0.1:%d" % self.server.server_address[1]

    def allowed_hosts(self):
        p = self.server.server_address[1]
        return {"127.0.0.1:%d" % p, "localhost:%d" % p}

    def check_host(self):
        if self.headers.get("Host") not in self.allowed_hosts():
            raise HttpError(403, "bad_host", "Host not allowed")

    def check_origin(self):
        o = self.headers.get("Origin")
        p = self.server.server_address[1]
        if o is not None and o not in ("http://127.0.0.1:%d" % p, "http://localhost:%d" % p):
            raise HttpError(403, "bad_origin", "cross-site request refused")
        if self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
            raise HttpError(403, "bad_origin", "cross-site request refused")

    def headers_common(self, ctype, length=None, extra=None):
        self.send_header("Content-Type", ctype)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)

    def send_json(self, status, obj, extra=None):
        data = json.dumps(obj, separators=(",", ":")).encode()
        self.send_response(status)
        self.headers_common("application/json", len(data), extra)
        self.end_headers()
        self.wfile.write(data)

    def send_err(self, e):
        if e.status >= 500 or self.state.record_dir:
            print("viz: %s %s -> %d %s" % (self.command, self.path.split("?")[0], e.status, e.code), file=sys.stderr, flush=True)
        self.send_json(e.status, {"error": {"code": e.code, "message": e.message}})

    def length(self, limit):
        """Content-Length as a whole number from 0 to limit; anything else is refused
        (a negative length would make rfile.read(-1) read to the end of the stream)."""
        v = (self.headers.get("Content-Length") or "0").strip()
        if not v.isdigit():
            raise HttpError(400, "bad_length", "bad Content-Length")
        n = int(v)
        if n > limit:
            raise HttpError(413, "too_large", "body too large")
        return n

    def body_json(self):
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            raise HttpError(415, "bad_type", "Content-Type must be application/json")
        n = self.length(MAX_BODY)
        raw = self.rfile.read(n) if n else b""
        try:
            obj = json.loads(raw or b"{}")
        except ValueError:
            raise HttpError(400, "bad_json", "body is not JSON")
        if not isinstance(obj, dict):
            raise HttpError(400, "bad_json", "body must be an object")
        return obj

    def lens_param(self, q):
        key = (q.get("lens") or [self.state.default_lens])[0]
        try:
            return roster_mod.lens_from_key(key)
        except ValueError as e:
            raise HttpError(400, "bad_lens", str(e))

    def graph_for(self, lens):
        try:
            return self.state.lens_graph(lens)
        except mcp.ChildError as e:
            raise HttpError(403, "refused", e.message)
        except mcp.ToolError as e:
            raise HttpError(403, e.code or "refused", e.message or "")

    def do_GET(self):
        try:
            self.check_host()
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path in ("/", "/index.html"):
                return self.static("index.html")
            if u.path.startswith("/static/"):
                name = u.path[len("/static/"):]
                if name not in STATIC_FILES:
                    raise HttpError(404, "not_found", "")
                return self.static(name)
            if u.path == "/favicon.ico":
                self.send_response(204)
                self.headers_common("text/plain", 0)
                self.end_headers()
                return
            if u.path.startswith("/api/"):
                self.check_origin()
            if u.path == "/api/roster":
                r = self.state.roster.to_json()
                r["default_lens"] = self.state.default_lens
                r["record"] = bool(self.state.record_dir)
                r["operator"] = self.state.operator
                return self.send_json(200, r)
            if u.path == "/api/graph":
                g = self.graph_for(self.lens_param(q))
                # The tag is of the bytes this lens is served, places included: a map laid out
                # afresh after a restart is never answered with "not modified".
                data = json.dumps(self.state.view(g), separators=(",", ":")).encode()
                tag = '"%s"' % hashlib.sha1(data).hexdigest()[:16]
                if self.headers.get("If-None-Match") == tag:
                    self.send_response(304)
                    self.headers_common("application/json", 0, {"ETag": tag})
                    self.end_headers()
                    return
                self.send_response(200)
                self.headers_common("application/json", len(data), {"ETag": tag})
                self.end_headers()
                self.wfile.write(data)
                return
            if u.path == "/api/node":
                return self.node(q)
            if u.path == "/api/beats":
                b = load_beats(self.state)
                # a root that was not seeded by the demo has no tour: an empty list, not an error
                return self.send_json(200, b if b is not None else {"beats": [], "none": True})
            if u.path == "/api/replay":
                return self.replay(q)
            if u.path == "/api/events":
                return self.sse(q)
            raise HttpError(404, "not_found", "")
        except HttpError as e:
            self.send_err(e)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):
        try:
            self.check_host()
            self.check_origin()
            u = urlparse(self.path)
            if u.path == "/api/frame" and self.state.record_dir:
                return self.frame()
            body = self.body_json()
            if u.path == "/api/query":
                return self.query(body)
            if u.path == "/api/done" and self.state.record_dir:
                self.state.done.set()
                with open(os.path.join(self.state.record_dir, "done.json"), "w") as f:
                    json.dump({"frames": self.state.frames}, f)
                return self.send_json(200, {"frames": self.state.frames})
            if u.path == "/api/trigger" and self.state.record_dir:
                return self.trigger(body)
            raise HttpError(404, "not_found", "")
        except HttpError as e:
            self.send_err(e)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_PUT(self):
        self.send_err(HttpError(405, "method", "not allowed"))

    do_DELETE = do_PATCH = do_PUT

    def static(self, name):
        with open(os.path.join(STATIC, name), "rb") as f:
            data = f.read()
        self.send_response(200)
        self.headers_common(STATIC_FILES[name], len(data))
        self.end_headers()
        self.wfile.write(data)

    def node(self, q):
        lens = self.lens_param(q)
        vault, note, line_id = [(q.get(k) or [""])[0] for k in ("vault", "note", "line_id")]
        if not (vault and note):
            raise HttpError(400, "bad_args", "vault and note are needed")
        g = self.graph_for(lens)
        if vault not in g["vaults"]:
            raise HttpError(404, "not_found", "")
        try:
            body = self.state.pool.run(lens, lambda c: c.call("read", {"vault": vault, "note": note,
                                                                       "verbosity": "detailed"}))
        except mcp.ToolError as e:
            raise HttpError(404, e.code or "not_found", "")
        except mcp.ChildError as e:
            raise HttpError(502, e.code, e.message)
        out = {"vault": vault, "note": note, "loc": body.get("loc"), "drift": body.get("drift") or []}
        text = body.get("text") or ""
        rows = text.split("\n")
        if line_id:
            line = next((ln for ln in body.get("lines") or [] if (ln.get("loc") or {}).get("line_id") == line_id), None)
            if line is None:
                raise HttpError(404, "not_found", "")
            n = ((line.get("loc") or {}).get("lines") or [0])[0]
            out["line"] = line
            out["text"] = rows[n - 1] if 0 < n <= len(rows) else ""
            out["superseded_by"] = [b for s in body.get("superseded") or [] if s.get("line") == n for b in s.get("by") or []]
            try:
                links = self.state.pool.run(lens, lambda c: c.call("links", {"vault": vault, "note": note,
                                                                              "line_id": line_id, "direction": "out",
                                                                              "limit": 200}))
                out["edges"] = links.get("edges") or []
            except mcp.ToolError:
                out["edges"] = []
        else:
            out["title"] = next((r[2:] for r in rows if r.startswith("# ")), note)
            out["lines"] = [{"line_id": (ln.get("loc") or {}).get("line_id"), "category": ln.get("category")}
                            for ln in body.get("lines") or []]
        self.send_json(200, out)

    def replay(self, q):
        """A recorded session's events, filtered for the lens, for the page to play."""
        sess = (q.get("session") or [""])[0]
        if not re.fullmatch(r"[0-9a-f]{12}|page-[0-9a-f]{10}", sess):
            raise HttpError(400, "bad_session", "session is 12 hex characters or page-<10 hex>")
        g = self.graph_for(self.lens_param(q))
        path = os.path.join(self.state.events_dir, sess + ".jsonl")
        if not os.path.isfile(path):
            raise HttpError(404, "not_found", "")
        out = []
        with open(path, "rb") as f:
            for line in f.read(8 << 20).split(b"\n"):
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if isinstance(ev, dict) and ev.get("v") == 1:
                    out.append(self.state.filter_event(ev, g))
        self.send_json(200, {"events": out})

    def query(self, body):
        tool = body.get("tool")
        if tool not in READ_TOOLS:
            raise HttpError(403, "tool_not_allowed", "the page runs read-only tools only")
        args = body.get("args") or {}
        if not isinstance(args, dict):
            raise HttpError(400, "bad_args", "args must be an object")
        try:
            lens = roster_mod.lens_from_key(body.get("lens") or self.state.default_lens)
            asker = roster_mod.lens_from_key(body["chain"]) if body.get("chain") else lens
        except ValueError as e:
            raise HttpError(400, "bad_lens", str(e))
        w = self.state.page_writer(asker)
        t0 = time.time()
        try:
            raw = self.state.pool.call_raw(asker, tool, args)
        except mcp.ChildError as e:
            ev = w.emit({"type": "start_failed", "exit": 1, "message": e.message[:500]})
            self.state.publish(ev)
            g = self.graph_for(lens)
            return self.send_json(200, {"ok": False, "error": {"code": "refused", "message": e.message},
                                        "flow": self.state.filter_event(ev, g)})
        ev = w.emit(events_mod.call_event(tool, args, raw, (time.time() - t0) * 1000))
        self.state.publish(ev)
        g = self.graph_for(lens)
        res = raw.get("structuredContent")
        out = {"ok": ev["ok"], "flow": self.state.filter_event(ev, g)}
        if roster_mod.lens_key(asker) == roster_mod.lens_key(lens):
            out["result"] = res
        self.send_json(200, out)

    def frame(self):
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "image/png":
            raise HttpError(415, "bad_type", "frames are image/png")
        n = self.length(MAX_FRAME)
        data = self.rfile.read(n) if n else b""
        st = self.state
        with st.lock:
            i = st.frames
            st.frames += 1
        with open(os.path.join(st.record_dir, "frame-%05d.png" % i), "wb") as f:
            f.write(data)
        self.send_json(200, {"frame": i})

    def trigger(self, body):
        """Record mode only: runs a scripted act.py session (a real write through the tap)."""
        name = body.get("name")
        script = os.path.join(HERE, "act.py")
        if name != "beat3-write" or not os.path.isfile(script):
            raise HttpError(404, "not_found", "")
        cmd = [sys.executable, script, "--root", self.state.root, "--exograph", self.state.exograph,
               "--events", self.state.events_dir, "--beat3"]
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.send_json(200, {"started": name})

    def sse(self, q):
        lens = self.lens_param(q)
        key = roster_mod.lens_key(lens)
        try:
            g = self.state.lens_graph(lens)
        except (mcp.ChildError, mcp.ToolError) as e:
            raise HttpError(403, "refused", getattr(e, "message", str(e)))
        sub = Subscriber(key)
        last = self.headers.get("Last-Event-ID")
        with self.state.subs_lock:
            if len(self.state.subs) >= SUBS_MAX:
                raise HttpError(503, "busy", "too many open event streams (%d)" % SUBS_MAX)
            self.state.subs.add(sub)
        self.send_response(200)
        self.headers_common("text/event-stream")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        self.close_connection = True

        def send(kind, obj, eid=None):
            msg = ""
            if eid is not None:
                msg += "id: %d\n" % eid
            msg += "event: %s\ndata: %s\n\n" % (kind, json.dumps(obj, separators=(",", ":")))
            self.wfile.write(msg.encode())
            self.wfile.flush()
        try:
            # Always a full graph first: after a server restart the ids start again, and
            # deltas are not kept for replay, so a reconnect must not keep a stale graph.
            send("graph", self.state.view(g))
            if last and last.isdigit() and int(last) < self.state.next_id:
                with self.state.lock:
                    back = [(i, e) for i, e in self.state.ring if i > int(last)]
                for i, e in back:
                    sub.offer(("event", i, e))
            send("status", self.state.status_obj())
            while not sub.overflow:
                try:
                    kind, eid, obj = sub.q.get(timeout=15)
                except queue.Empty:
                    self.wfile.write(b": heartbeat\n\n")
                    self.wfile.flush()
                    continue
                if kind == "event":
                    with self.state.lock:
                        g = self.state.graphs.get(key) or g
                    f = self.state.filter_event(obj, g)
                    t = obj.get("type")
                    send("flow" if t == "call" else "session", f, eid)
                elif kind == "delta":
                    send("delta", obj)
                elif kind == "status":
                    send("status", obj)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with self.state.subs_lock:
                self.state.subs.discard(sub)


def watch_root(root, stop, httpd):
    """Stops the server when its root is deleted or replaced (demo/setup --fresh, rm -rf).

    Its children would go on serving the old index, and could recreate the indexer lease
    inside a new root and block the seed that is writing it."""
    toml = os.path.join(root, "exograph.toml")

    def ident():
        try:
            st = os.stat(toml)
            return (st.st_dev, st.st_ino)
        except OSError:
            return None
    first = ident()
    while not stop.wait(1.0):
        if ident() != first:
            log("%s was deleted or replaced (demo/setup --fresh?); stopping. Start demo/viz/run again "
                "once the new root is seeded." % root)
            stop.set()
            threading.Thread(target=httpd.shutdown, daemon=True).start()
            return


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        """A page that closed its tab or its event stream mid-answer is not an error worth
        a traceback; anything else still prints one."""
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return
        super().handle_error(request, client_address)


def main():
    ap = argparse.ArgumentParser(description="The live atlas of an Exograph root (loopback only).")
    ap.add_argument("--root", required=True)
    ap.add_argument("--exograph", "--binary", dest="exograph")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--lens", default=None, help="default lens, e.g. person:dario")
    ap.add_argument("--events", help="event directory; default <root>/viz/events")
    ap.add_argument("--record", help="record mode: frames are written to this directory")
    ap.add_argument("--port-file", help="write the port here once listening")
    ap.add_argument("--operator", action="store_true",
                    help="show every session's caller and places to every lens (still filtered by access); "
                         "by default a lens sees only sessions that share an identity with it")
    a = ap.parse_args()
    a.exograph = find_exograph(a.exograph)
    if not a.exograph:
        sys.exit("viz: no exograph binary (pass --exograph, set EXOGRAPH_BINARY, or build rattle/rust/target/release/exograph)")
    if not os.path.isfile(os.path.join(a.root, "exograph.toml")):
        sys.exit("viz: %s has no exograph.toml; run demo/setup first" % a.root)
    try:
        r = roster_mod.load(a.root)
    except ValueError as e:
        sys.exit("viz: %s" % e)
    if r.hosted:
        sys.exit("viz: %s has a [hosted] section. The viz has no authentication and shows the memory to "
                 "anyone who can reach it; it runs on local demo roots only." % a.root)
    if not a.lens:
        lenses = r.default_lenses()
        if not lenses:
            sys.exit("viz: the root's exograph.toml names no people or agents")
        a.lens = roster_mod.lens_key(lenses[0])
    if a.record:
        os.makedirs(a.record, exist_ok=True)
    state = State(a)
    state.build()
    try:
        state.lens_graph(roster_mod.lens_from_key(a.lens))
    except Exception as e:
        log("default lens %s: %s" % (a.lens, e))
    state.seed.clear()      # a seed is fresh only now: any later lens reads the memory itself
    httpd = Server(("127.0.0.1", a.port), Handler)

    def on_term(*_):      # SIGTERM as Ctrl-C: close the children and the port file
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, on_term)
    httpd.state = state
    port = httpd.server_address[1]
    stop = threading.Event()
    threading.Thread(target=state.tail, args=(stop,), daemon=True).start()
    threading.Thread(target=state.poll_totals, args=(stop,), daemon=True).start()
    threading.Thread(target=watch_root, args=(state.root, stop, httpd), daemon=True).start()
    if a.port_file:
        with open(a.port_file, "w") as f:
            f.write(str(port))
    print("viz: http://127.0.0.1:%d/  (root %s, lens %s, events %s)" % (port, state.root, a.lens,
                                                                          state.events_dir), flush=True)
    try:
        httpd.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        replaced = stop.is_set()
        stop.set()
        state.pool.close()
        if a.port_file and not replaced:
            try:
                os.remove(a.port_file)
            except OSError:
                pass
    if replaced:
        sys.exit(3)


if __name__ == "__main__":
    main()
