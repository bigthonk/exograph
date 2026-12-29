#!/usr/bin/env python3
"""Self-test of the viz against a seeded root. Python standard library only.

    python3 demo/viz/check.py [--root demo/.root] [--exograph <bin>] [--no-chrome | --require-chrome] [--keep]

It copies the root to a temporary folder first, so the root itself is never written:
the live write of step 3c and the event files land in the copy. It starts server.py on
a free port, checks the graph against the tools and the disk, the beats' edges
(supersession, evidence, anchors and drift), the access difference between lenses, the
naming rules of atlas.py, the layout, the tap, a flow and a write over SSE, the
hardening, the palette's contrast and, when Chrome is installed, a headless render. Expected numbers come from
demo/scenario/beats.json and <root>/seeded.json. Prints PASS/FAIL per check; exit 1 on
any failure.
"""
import argparse
import copy
import fcntl
import http.client
import json
import math
import os
import queue
import re
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
import atlas as atlas_mod  # noqa: E402
import graph as graph_mod  # noqa: E402
import layout as layout_mod  # noqa: E402
import mcp  # noqa: E402
import roster as roster_mod  # noqa: E402

# On CI (GitHub sets CI=true) the runners are slower and shared: the timed checks get
# three times the room, and Chrome runs without its sandbox, which Ubuntu 24.04's
# AppArmor rules can refuse to an unprivileged user. The page it loads is this
# server's own, on 127.0.0.1.
ON_CI = bool(os.environ.get("CI"))
SLACK = 3.0 if ON_CI else 1.0


def load_tour():
    """demo/tour as a module, for its parser of docs/CONTRACT.md and its schema check."""
    import importlib.machinery
    import importlib.util
    path = os.path.join(REPO, "demo", "tour")
    loader = importlib.machinery.SourceFileLoader("demo_tour", path)
    spec = importlib.util.spec_from_loader("demo_tour", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod

CHROME_CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome",
]

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print("%s %s%s" % ("PASS" if ok else "FAIL", name, ("  (" + detail + ")") if detail else ""), flush=True)
    return ok


# ------------------------------------------------------------------------- helpers

class Viz:
    def __init__(self, root, exograph, tmp):
        self.port_file = os.path.join(tmp, "port")
        self.log = open(os.path.join(tmp, "server.log"), "w")
        # every tools/call the server makes is logged here (mcp.py), for the argument check
        self.arglog = os.path.join(tmp, "args.jsonl")
        env = dict(os.environ, EXOGRAPH_VIZ_ARGLOG=self.arglog)
        self.proc = subprocess.Popen([sys.executable, os.path.join(HERE, "server.py"), "--root", root, "--exograph",
                                      exograph, "--port", "0", "--port-file", self.port_file],
                                     stdout=self.log, stderr=subprocess.STDOUT, env=env)
        t = time.time()
        while time.time() - t < 60:
            if os.path.exists(self.port_file) and open(self.port_file).read().strip():
                break
            if self.proc.poll() is not None:
                raise SystemExit("server.py exited: see %s" % self.log.name)
            time.sleep(0.05)
        self.port = int(open(self.port_file).read())
        self.host = "127.0.0.1:%d" % self.port

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        h = {"Host": self.host}
        h.update(headers or {})
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
            h.setdefault("Content-Type", "application/json")
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, dict(r.getheaders()), data

    def json(self, path):
        st, _, data = self.req("GET", path)
        if st != 200:
            raise RuntimeError("%s -> %d %s" % (path, st, data[:200]))
        return json.loads(data)

    def graph(self, lens):
        return self.json("/api/graph?lens=" + urllib.parse.quote(lens))

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()


class SSE:
    """Reads /api/events on a thread; messages land in a queue as (event, data)."""

    def __init__(self, viz, lens):
        self.q = queue.Queue()
        self.conn = http.client.HTTPConnection("127.0.0.1", viz.port, timeout=60)
        self.conn.request("GET", "/api/events?lens=" + urllib.parse.quote(lens), headers={"Host": viz.host})
        self.resp = self.conn.getresponse()
        self.status = self.resp.status
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        ev, data = None, []
        try:
            while True:
                line = self.resp.fp.readline()
                if not line:
                    break
                line = line.decode().rstrip("\n")
                if line.startswith("event: "):
                    ev = line[7:]
                elif line.startswith("data: "):
                    data.append(line[6:])
                elif line == "":
                    if ev and data:
                        try:
                            self.q.put((ev, json.loads("\n".join(data))))
                        except ValueError:
                            pass
                    ev, data = None, []
        except Exception:
            pass

    def wait(self, pred, timeout):
        end = time.time() + timeout
        while time.time() < end:
            try:
                ev, d = self.q.get(timeout=max(0.01, end - time.time()))
            except queue.Empty:
                break
            if pred(ev, d):
                return ev, d, time.time()
        return None

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass


def act(root, exograph, *args):
    r = subprocess.run([sys.executable, os.path.join(HERE, "act.py"), "--root", root, "--exograph", exograph] + list(args),
                       capture_output=True, text=True, timeout=60)
    try:
        return json.loads(r.stdout)
    except ValueError:
        return {"error": r.stderr[-500:]}


def call(exograph, root, lens, tool, args):
    argv = [exograph, "call", "--root", root] + roster_mod.lens_argv(lens) + [tool, json.dumps(args)]
    r = subprocess.run(argv, capture_output=True, text=True)
    return json.loads(r.stdout) if r.stdout.strip() else {}


def disk_counts(root):
    notes = lines = 0
    for base, dirs, files in os.walk(os.path.join(root, "vaults")):
        dirs[:] = [d for d in dirs if d not in (".git", ".exograph")]
        for f in files:
            if f.endswith(".md"):
                notes += 1
                with open(os.path.join(base, f), encoding="utf-8") as fh:
                    lines += sum(1 for ln in fh if re.match(r"^- \[", ln))
    return notes, lines


def expect_count(beats, step, call_i=0):
    for s in beats["steps"]:
        if s["id"] == step:
            for e in s["with"]["calls"][call_i].get("expect") or []:
                if e.get("path") == "edges" and "count" in e:
                    return e["count"]
    return None


def has_path(obj, path):
    """True when the dotted path (with [] for lists) names a value somewhere in obj."""
    parts = path.split(".")

    def go(o, i):
        if i == len(parts):
            return True
        p = parts[i]
        lst = p.endswith("[]")
        name = p[:-2] if lst else p
        if name:
            if not isinstance(o, dict) or name not in o:
                return False
            o = o[name]
        if lst:
            return isinstance(o, list) and any(go(x, i + 1) for x in o) if i + 1 < len(parts) else isinstance(o, list) and len(o) > 0
        return go(o, i + 1)
    return go(obj, 0)


# --- PNG decode for the screenshot check (zlib + unfilter) ----------------------------
def png_pixels(path):
    data = open(path, "rb").read()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat, w = 8, b"", 0
    while pos < len(data):
        n, typ = struct.unpack(">I4s", data[pos:pos + 8])
        chunk = data[pos + 8:pos + 8 + n]
        if typ == b"IHDR":
            w, h, depth, ctype = struct.unpack(">IIBB", chunk[:10])
        elif typ == b"IDAT":
            idat += chunk
        pos += 12 + n
    bpp = {2: 3, 6: 4}[ctype]
    raw = zlib.decompress(idat)
    stride = w * bpp
    rows, prev, i = [], bytearray(stride), 0
    for _ in range(h):
        f = raw[i]
        line = bytearray(raw[i + 1:i + 1 + stride])
        i += 1 + stride
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b = prev[x]
            c = prev[x - bpp] if x >= bpp else 0
            if f == 1:
                line[x] = (line[x] + a) & 255
            elif f == 2:
                line[x] = (line[x] + b) & 255
            elif f == 3:
                line[x] = (line[x] + (a + b) // 2) & 255
            elif f == 4:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append(bytes(line))
        prev = line
    return w, h, bpp, rows


def find_chrome(given):
    for c in [given] + CHROME_CANDIDATES:
        if not c:
            continue
        p = c if os.path.isabs(c) else shutil.which(c)
        if p and os.path.exists(p):
            return p
    return None


def contrast(a, b):
    def lum(hexs):
        h = hexs.lstrip("#")
        rgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    la, lb = lum(a), lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def palettes(css):
    """The page's three palettes from viz.css, merged as render.js merges them: paper is :root,
    dusk is paper overlaid with the dusk block, night is dusk overlaid with :root.night."""
    sets = {"paper": {}, "dusk": {}, "night": {}}
    for sel, body in re.findall(r"(:root[^{}]*)\{([^{}]*)\}", css):
        sel = sel.strip()
        into = "paper" if sel == ":root" else "dusk" if "data-theme" in sel else "night" if sel == ":root.night" else None
        if not into:
            continue
        for k, v in re.findall(r"--([\w-]+):\s*([^;]+);", body):
            v = v.strip()
            if re.fullmatch(r"#[0-9a-fA-F]{6}", v):
                sets[into][k] = v
            elif re.fullmatch(r"[0-9.]+", v):
                sets[into][k] = float(v)
    dusk = dict(sets["paper"], **sets["dusk"])
    return {"paper": sets["paper"], "dusk": dusk, "night": dict(dusk, **sets["night"])}


def over(c, ground, a_):
    """A colour drawn at opacity a_ over a ground, as it shows."""
    return "#" + "".join("%02x" % round(int(c[i:i + 2], 16) * a_ + int(ground[i:i + 2], 16) * (1 - a_)) for i in (1, 3, 5))


def contrast_pairs(P):
    """(name, colour, ground, minimum) for everything the map draws in one palette. A territory's
    fill is its wash at --a-wash over the land and its footprints the wash at --a-foot over
    --foot (render.js fillOf and footOf); glyphs are drawn on footprints, names on fills,
    threads and labels on the sea."""
    out = []
    regions = [("folder %d" % h, P["hue-%d" % h], P["wash-%d" % h]) for h in range(12)]
    regions += [("%s vault" % k, P[k], P["wash-" + k]) for k in ("org", "team", "person", "agent")]
    fills = [(n, over(w, P["land"], P["a-wash"])) for n, _, w in regions]
    foots = [(n, over(w, P["foot"], P["a-foot"])) for n, _, w in regions]
    sea = [("the sea", P["bg"]), ("the shelf", P["shelf"])]
    for name, ground in sea + [("the panel", P["panel"]), ("the land", P["land"])] + fills + foots:
        out.append(("text on %s" % name, P["text"], ground, 4.5))
    for name, ground in sea + [("the panel", P["panel"]), ("the land", P["land"])]:
        out.append(("muted text on %s" % name, P["muted"], ground, 4.5))
    for (name, ink, _), (_, fill), (_, foot) in zip(regions, fills, foots):
        out.append(("the ink of a %s on its own fill" % name, ink, fill, 4.5))
        # a name that crosses a footprint has a halo of the fill; a folder's name may be written
        # on the sea beside it, a vault kind's ink on the sea is only the ring of a harbour badge
        out.append(("the ink of a %s on its own footprint" % name, ink, foot, 3.0))
        out.append(("the ink of a %s on the sea" % name, ink, P["bg"], 4.5 if name.startswith("folder") else 3.0))
    marks = ["human", "ai", "mixed", "anchor", "changed", "hunch", "gold", "evidence"]
    marks += ["author-h%d" % i for i in range(5)] + ["author-a%d" % i for i in range(5)]
    for name, foot in foots:
        for k in marks:
            out.append(("%s on a footprint of a %s" % (k, name), P[k], foot, 3.0))
        out.append(("superseded on a footprint of a %s" % name, over(P["superseded"], foot, P["a-superseded"]), foot, 3.0))
    for name, ground in sea + fills:
        out.append(("evidence thread on %s" % name, P["evidence"], ground, 3.0))
    for name, ground in sea:
        for k in ("coast", "signal", "gold", "anchor", "sealed"):
            out.append(("%s on %s" % (k, name), P[k], ground, 3.0))
        out.append(("anchor tie at rest on %s" % name, over(P["anchor"], ground, P["a-anchor"]), ground, 3.0))
        for k in ("code", "changed", "error", "accent"):
            out.append(("%s text on %s" % (k, name), P[k], ground, 4.5))
        # --a-unlit is the dimmed state and --a-thread is context: neither is held to 3:1
    for k in ("changed", "error", "accent", "human", "ai", "mixed"):
        out.append(("%s text on the panel" % k, P[k], P["panel"], 4.5))
    out.append(("a sealed island's name", over(P["muted"], P["sealed-fill"], P["a-sealed-label"]), P["sealed-fill"], 4.5))
    return out


def close_pairs(points, gap):
    """Pairs of (id, [x, y]) nearer than gap, found on a grid: [(distance, id, id)]."""
    grid, out = {}, []
    for k, p in points:
        grid.setdefault((int(p[0] // gap), int(p[1] // gap)), []).append((k, p))
    for k, p in points:
        gx, gy = int(p[0] // gap), int(p[1] // gap)
        for i in (gx - 1, gx, gx + 1):
            for j in (gy - 1, gy, gy + 1):
                for k2, q in grid.get((i, j), ()):
                    if k2 > k and math.hypot(p[0] - q[0], p[1] - q[1]) < gap:
                        out.append((round(math.hypot(p[0] - q[0], p[1] - q[1]), 2), k[-12:], k2[-12:]))
    return sorted(out)


def made_up_union():
    """A vault that meets every folder rule of atlas.tree, and a small one beside it."""
    notes = {}

    def add(vault, path, n=1):
        i = graph_mod.nid(vault, path)
        notes[i] = {"id": i, "vault": vault, "note": path, "lines": [graph_mod.lid(vault, path, "%012d" % k) for k in range(n)]}
    v = "person/x"
    for k in range(6):
        add(v, "projects/p%d.md" % k)
    for k in range(5):
        add(v, "projects/alpha/a%d.md" % k)         # a sub-folder of four or more notes: a district
    for k in range(3):
        add(v, "projects/beta/b%d.md" % k)          # fewer: its notes stay in the folder's core
    for k in range(5):
        add(v, "deep/only/d%d.md" % k)              # one chain of sub-folders: named "deep / only"
    for k in range(90):
        add(v, "journal/%04d-%02d-%02d.md" % (2025 + k // 45, 1 + (k % 45) // 4, 1 + k % 28))
    for k in range(85):
        add(v, "people/%s%02d.md" % ("abcdefghijklmnopq"[k // 5], k))
    add(v, "tiny/one.md")
    add(v, "small/a.md")
    add(v, "small/b.md")
    add(v, "few-notes/z.md", 25)                    # one note of 25 lines is not small
    add(v, "loose.md", 30)
    for k in range(4):
        add(v, "sources/chats/2026-01-%02d-call.md" % (k + 1), 0)
    add("person/y", "a/one.md")
    add("person/y", "two.md")
    return {"notes": notes, "lines": {}, "edges": [], "code": {}, "repos": [], "vaults": ["person/x", "person/y"]}


def made_up_lens():
    """A lens graph of one vault with three folders, sources and links, for atlas.describe."""
    v, notes, lines, edges = "person/x", {}, {}, []

    def note(path, bodies=(), date="2026-03-01", cat="fact"):
        i = graph_mod.nid(v, path)
        notes[i] = {"id": i, "vault": v, "note": path, "lines": []}
        for k, body in enumerate(bodies):
            li = graph_mod.lid(v, path, "%012d" % k)
            lines[li] = {"id": li, "vault": v, "note": path, "line_no": k + 1, "body": body, "cat": cat, "prov": "stated",
                         "kind": "human", "actor": "person:x", "date": date, "sup_by": []}
            notes[i]["lines"].append(li)
        return i
    for k in range(5):
        note("ships/hull-%d.md" % k, ["The harbour master checks each keel", "Two anchors hold in the harbour",
                                      "An anchor and a keel for the harbour boat"])
        note("garden/bed-%d.md" % k, ["Compost feeds the soil", "Seeds go into warm soil", "A seed needs compost"], cat="idea")
    for k in range(4):
        note("log/2026-%02d-01.md" % (7 + k), ["Walked the harbour, then the garden"], date="2026-%02d-01" % (7 + k))
    call, later, memo, lost = [note("sources/chats/" + n) for n in ("2026-01-02-call.md", "later.md", "memo.md", "lost.md")]
    ships = [graph_mod.nid(v, "ships/hull-%d.md" % k) for k in range(5)]
    beds = [graph_mod.nid(v, "garden/bed-%d.md" % k) for k in range(5)]
    for k in range(3):
        edges.append({"k": "rel", "name": "src", "from": notes[ships[k]]["lines"][0], "to": call})
    edges.append({"k": "ev", "from": notes[beds[0]]["lines"][0], "to": call})
    edges.append({"k": "ev", "from": notes[graph_mod.nid(v, "log/2026-09-01.md")]["lines"][0], "to": later})
    edges.append({"k": "rel", "name": "source", "from": beds[1], "to": memo})        # a note points at it; no line rests on it
    edges += [{"k": "rel", "name": "mentions", "from": ships[0], "to": beds[0]},
              {"k": "rel", "name": "mentions", "from": notes[beds[2]]["lines"][1], "to": ships[0]}]
    return {"notes": notes, "lines": lines, "edges": edges, "vaults": [v]}, (call, later, memo, lost)


def atlas_checks(u):
    """The naming rules, on fixed inputs and on the union u of the root."""
    want = {
        "sources/meetings/2026-04-06-heron-kickoff.md": ("Heron Kickoff", "2026-04-06"),
        "sources/calendar/2026-11-release-calendar.md": ("Release Calendar", "2026-11"),
        "runs/2026-11-30.md": ("30 Nov 2026", "2026-11-30"),
        "journal/2026-11.md": ("Nov 2026", "2026-11"),
        "20261130_stand-up.txt": ("Stand Up", "2026-11-30"),
        "decisions/heron-cli.md": ("Heron CLI", None),
        "api-design-for-the-cli.markdown": ("API Design for the CLI", None),
        "my-iPhone-notes.md": ("my iPhone notes", None),
        "2026-13-01-not-a-date.md": ("2026 13 01 Not a Date", None),
        "2025-10x-plan.md": ("2025 10x Plan", None),
    }
    got = {k: atlas_mod.title_date(k) for k in want}
    bad = ["%s -> %s" % (k, got[k]) for k in want if got[k] != want[k]]
    check("atlas: a note's title and date come from its file name alone", not bad, "; ".join(bad) or "%d names" % len(want))
    src = [n for n in u["notes"].values() if atlas_mod.is_source(n["note"], len(n["lines"]))]
    under = [n for n in u["notes"].values() if "sources" in n["note"].split("/")[:-1]]
    check("atlas: a source is a note with no lines under a folder named sources",
          src and len(src) == len([n for n in under if not n["lines"]]) and not atlas_mod.is_source("sources/x.md", 1)
          and not atlas_mod.is_source("notes/sources.md", 0) and atlas_mod.is_source("a/sources/b/x.md", 0),
          "%d of %d notes" % (len(src), len(u["notes"])))
    T = atlas_mod.tree(made_up_union())
    names = {t["id"]: (t["name"], t["kind"]) for t in T["territories"].values()}
    dists = {d["id"]: len(d["notes"]) for d in T["districts"].values()}
    want_t = {"t|person/x|projects": ("projects", "folder"), "t|person/x|deep": ("deep / only", "folder"),
              "t|person/x|journal": ("journal", "folder"), "t|person/x|people": ("people", "folder"),
              "t|person/x|few-notes": ("few notes", "folder"), "t|person/x|~other": ("small · tiny", "other"),
              "t|person/x|~root": ("unfiled", "root"), "t|person/y|": ("person / y", "vault")}
    want_d = {"d|person/x|projects": 9, "d|person/x|projects/alpha": 5, "d|person/x|deep/only": 5,
              "d|person/x|journal~2025": 45, "d|person/x|journal~2026": 45,
              "d|person/x|people~A – H": 40, "d|person/x|people~I – P": 40, "d|person/x|people~Q": 5,
              "d|person/x|few-notes": 1, "d|person/x|~other": 3, "d|person/x|~root": 1,
              "d|person/y|": 1, "d|person/y|a": 1}
    check("atlas: folders become territories and districts by the rules (small vault, small folders, chains, "
          "sub-folders, splits by year and by letter)", names == want_t and dists == want_d and
          not any("sources" in k for k in T["terr"]),
          "; ".join(["%s: %s" % (k, names.get(k)) for k in want_t if names.get(k) != want_t[k]] +
                    ["%s: %s" % (k, dists.get(k)) for k in want_d if dists.get(k) != want_d[k]] +
                    ["unexpected %s" % k for k in list(names) + list(dists) if k not in want_t and k not in want_d])
          or "%d territories, %d districts" % (len(names), len(dists)))
    homes = {("person/x", "projects/alpha/new.md"): ("t|person/x|projects", "d|person/x|projects/alpha"),
             ("person/x", "projects/new.md"): ("t|person/x|projects", "d|person/x|projects"),
             ("person/x", "journal/2027-01-01.md"): ("t|person/x|journal", "d|person/x|journal~2026"),
             ("person/x", "tiny/two.md"): ("t|person/x|~other", "d|person/x|~other"),
             ("person/x", "fresh/idea.md"): ("t|person/x|fresh", "d|person/x|fresh"),
             ("person/y", "b/c.md"): ("t|person/y|", "d|person/y|b"),
             ("person/z", "first.md"): ("t|person/z|", "d|person/z|")}
    got = {k: atlas_mod.home(T, k[0], k[1]) for k in homes}
    check("atlas: a note written later goes to its folder's territory and district, or founds one",
          got == homes, "; ".join("%s -> %s" % (k[1], got[k]) for k in homes if got[k] != homes[k]) or "%d notes" % len(homes))
    g, (call, later, memo, lost) = made_up_lens()
    A = atlas_mod.describe(atlas_mod.tree(g), g)
    t = {x["id"].split("|")[-1]: x for x in A["territories"]}
    n = A["notes"]
    hull0 = graph_mod.nid("person/x", "ships/hull-0.md")
    said = [("ships keywords", sorted(set(t["ships"]["keywords"]) & {"anchor", "anchors", "harbour", "keel", "ships", "each"}),
             ["anchor", "harbour", "keel"]),          # the plural folded; not its own name, not a stop word
            ("garden keywords", sorted(set(t["garden"]["keywords"]) & {"compost", "seed", "seeds", "soil", "into"}),
             ["compost", "seed", "soil"]),
            ("log keywords", "walked" in t["log"]["keywords"] and "then" not in t["log"]["keywords"], True),
            ("log about", t["log"]["about"], "4 dated entries · Jul – Oct 2026"),
            ("ships about", t["ships"]["about"], "Hull 0 · Hull 1 · Hull 2"),
            ("ships chief", t["ships"]["chief"][0], hull0),
            ("ships links", t["ships"]["links"], [["t|person/x|garden", 2]]),
            ("garden counts", (t["garden"]["notes"], t["garden"]["lines"], t["garden"]["cats"], t["garden"]["kinds"]["human"]),
             (5, 15, [["idea", 15]], 15)),
            ("a cited source", (n[call]["cites"], n[call]["refs"], n[call]["tint"], n[call]["date"]),
             (4, 4, "t|person/x|ships", "2026-01-02")),
            ("a source dated by the line that cites it", (n[later]["date"], n[later]["cites"], n[later]["tint"]),
             ("2026-09-01", 1, "t|person/x|log")),
            ("a source a note points at", (n[memo]["cites"], n[memo]["refs"], n[memo]["tint"]), (0, 1, "t|person/x|garden")),
            ("an unused source", (n[lost]["cites"], n[lost]["refs"], n[lost]["tint"], n[lost]["date"]), (0, 0, None, None)),
            ("the record's order", [n[k]["rail"] for k in (lost, memo, call, later)], [0, 1, 2, 3]),
            ("importance", n[hull0]["imp"], 3 + 1.5 * 1 + 0.5 * 2)]      # 3 lines; a bed links in; it links to a bed and a source
    bad = ["%s: %s" % (name, got) for name, got, want in said if got != want]
    check("atlas: a territory says what it holds (about, chief notes, keywords, links), a source who cites it and "
          "where it sits in the record", not bad, "; ".join(bad) or "%d facts on a made-up lens" % len(said))
    imp = atlas_mod.importance(u["notes"], u["lines"], u["edges"])
    heron = graph_mod.nid("org", "projects/heron.md")
    into = {atlas_mod.note_of(e["from"], u["lines"]) for e in u["edges"] if atlas_mod.note_of(e["to"], u["lines"]) == heron}
    out = {atlas_mod.note_of(e["to"], u["lines"]) for e in u["edges"] if atlas_mod.note_of(e["from"], u["lines"]) == heron}
    into = {k for k in into if k and k != heron and k.startswith("n|org|")}
    out = {k for k in out if k and k != heron and k.startswith("n|org|")}
    check("atlas: importance is lines + 1.5 x notes of the vault linking in + 0.5 x notes it links to",
          imp[heron] == len(u["notes"][heron]["lines"]) + 1.5 * len(into) + 0.5 * len(out) and
          all(imp[k] >= len(n["lines"]) for k, n in u["notes"].items()),
          "heron %.1f = %d lines, %d in, %d out" % (imp[heron], len(u["notes"][heron]["lines"]), len(into), len(out)))


def layout_checks(r, u, l1, l2, viz, gd, ge, ga):
    """The layout of the union u (l1, l2: two builds, as JSON) and what two lenses get of it."""
    check("layout: two builds give identical bytes", l1 == l2, "%d bytes" % len(l1))
    lay, lay2 = json.loads(l1), json.loads(l2)
    T, pos, mg = lay["tree"], lay["pos"], lay["params"]["min_gap"]

    def inks(x):
        return sorted((k, t["name"], t["kind"], x["territories"][k]["hue"]) for k, t in x["tree"]["territories"].items())
    check("layout: territory ids, names and hues are identical across two builds",
          inks(lay) == inks(lay2) and len(inks(lay)) > 0, "%d territories" % len(inks(lay)))

    def places(g):
        out = {x["id"]: (x["x"], x["y"]) for x in g["lines"]}
        out.update({x["id"]: (x["x"], x["y"], x["r"]) for x in g["notes"] if not x["src"]})
        out.update({x["id"]: (x["x"], x["y"], x["r"]) for x in g["territories"] + g["districts"]})
        return out
    pd, pe = places(gd), places(ge)
    shared = set(pd) & set(pe)
    check("layout: a line, written note, territory or district shared by two lenses has the same place in both",
          len(shared) > 10 and all(pd[k] == pe[k] for k in shared), "%d shared" % len(shared))

    def said(g):       # everything said about a vault but `links`, which is per lens by design
        out = {t["id"]: {k: v for k, v in t.items() if k != "links"} for t in g["territories"]}
        out.update({d["id"]: d for d in g["districts"]})
        out.update({n["id"]: {k: n.get(k) for k in ("title", "date", "folder", "src", "terr", "dist", "imp", "r", "n")}
                    for n in g["notes"] if not n["src"]})
        return out
    sd, se, sa = said(gd), said(ge), said(ga)
    both = [(a, b) for a, b in ((sd, se), (sd, sa), (se, sa))]
    differ = [k for a, b in both for k in set(a) & set(b) if a[k] != b[k]]
    check("atlas: a vault two lenses read is described alike to both (names, counts, about, chief notes, importance)",
          not differ and all(len(set(a) & set(b)) > 5 for a, b in both), ", ".join(sorted(differ)[:4]) or
          "%d and %d things shared" % (len(set(sd) & set(se)), len(set(sd) & set(sa))))
    out_slot, homeless, placed_src, loose = [], [], [], []
    for k, n in u["notes"].items():
        if atlas_mod.is_source(n["note"], len(n["lines"])):
            if k in pos:
                placed_src.append(k)
            continue
        d = lay["districts"].get(T["dist"].get(k, ""))
        if k not in pos or T["terr"].get(k) not in lay["territories"] or d is None:
            homeless.append(k)
            continue
        sl = lay["slots"][n["vault"]]
        if math.hypot(pos[k][0] - sl["x"], pos[k][1] - sl["y"]) + lay["foot"][k] > sl["r"]:
            out_slot.append(k)
        if math.hypot(pos[k][0] - d["x"], pos[k][1] - d["y"]) + lay["foot"][k] > d["r"] + 0.2:
            loose.append(k)
        for p in [pos[i] for i in n["lines"]] + lay["spare"].get(k, []):
            if math.hypot(p[0] - pos[k][0], p[1] - pos[k][1]) > lay["foot"][k] - 0.5 * mg + 0.2:
                loose.append(k)
            if math.hypot(p[0] - sl["x"], p[1] - sl["y"]) > sl["r"]:
                out_slot.append(k)
    check("layout: every written note and line lies inside its vault's slot", not out_slot, ", ".join(out_slot[:3]))
    check("layout: every written note has a territory and a district that holds it, and its lines lie inside its footprint",
          not homeless and not loose and len(T["terr"]) > 5, ", ".join((homeless + loose)[:3]) or "%d notes" % len(T["terr"]))
    in_graph = [n["id"] for g in (gd, ge, ga) for n in g["notes"]
                if n["src"] and any(k in n for k in ("x", "y", "terr", "dist", "r"))]
    terrs = {t["id"] for t in gd["territories"]}
    unhomed = [n["id"] for n in gd["notes"] if not n["src"] and not (n["terr"] in terrs and "x" in n and "imp" in n)]
    check("layout: no source has a position, in the layout or in a lens's graph",
          not placed_src and not in_graph and not unhomed and any(n["src"] for n in gd["notes"]),
          ", ".join((placed_src + in_graph + unhomed)[:3]) or "%d sources as Dario" % sum(1 for n in gd["notes"] if n["src"]))
    lines_only = [(k, p) for k, p in pos.items() if k.startswith("l|")]
    close = close_pairs(lines_only, mg - 0.5)
    check("layout: no two lines closer than %.0f units" % mg, not close and len(lines_only) == len(u["lines"]), str(close[:3]))
    discs = [(k, pos[k], lay["foot"][k]) for k in T["terr"]]
    touch = [(a[-16:], b[-16:]) for i, (a, pa, ra) in enumerate(discs) for b, pb, rb in discs[i + 1:]
             if math.hypot(pa[0] - pb[0], pa[1] - pb[1]) < ra + rb + 0.7 * mg - 0.3]
    check("layout: no two notes' footprints come within 0.7 of the line spacing", not touch, str(touch[:3]))

    # appending: a footprint holds its reserve, and nothing that was placed moves
    before = copy.deepcopy(lay)
    grew, wrong = [], []
    for k in sorted(T["terr"]):
        n_was = len(u["notes"][k]["lines"])
        spare = len(lay["spare"].get(k, []))
        if n_was and spare != layout_mod.cap(n_was) - n_was:
            wrong.append("%s reserves %d" % (k[-20:], spare))
        for j in range(spare):
            p = layout_mod.add_line(lay, k, k.replace("n|", "l|", 1) + "|reserve%05d" % j, n_was + j)
            if math.hypot(p[0] - pos[k][0], p[1] - pos[k][1]) > lay["foot"][k] - 0.5 * mg + 0.2:
                wrong.append("%s line %d outside" % (k[-20:], n_was + j))
        if lay["foot"][k] != before["foot"][k]:
            grew.append(k)
    full = [(k, p) for k, p in pos.items() if k.startswith("l|")]
    close = close_pairs(full, mg - 0.5)
    pure = [n for n in list(range(1, 41)) + [64, 121, 200]
            if layout_mod.cap(n) < n + 4 or any(math.hypot(x, y) > layout_mod.foot(n, mg) - 0.5 * mg + 0.01 for x, y in
                                               layout_mod._settle(layout_mod.cap(n), layout_mod.note_half(n), mg,
                                                                  lay["params"]["line_r"]))]
    check("layout: a footprint holds its reserve: lines appended up to cap(n) stay inside it, min_gap apart, and it keeps its size",
          not wrong and not grew and not close and not pure and len(full) > len(lines_only),
          "; ".join(wrong[:3] + ["grew " + k for k in grew[:2]] + [str(c) for c in close[:2]] + ["n=%d" % n for n in pure[:3]])
          or "%d lines appended to %d notes" % (len(full) - len(lines_only), len(T["terr"])))
    heron = graph_mod.nid("org", "projects/heron.md")
    past = [layout_mod.add_line(lay, heron, heron.replace("n|", "l|", 1) + "|past%07d" % j, 0) for j in range(3)]
    new = []
    for vault, path, n in (("org", "projects/kestrel.md", 3), ("org", "projects/merlin.md", 0), ("org", "fresh/idea.md", 2),
                           ("agent/amara-assistant", "runs/first.md", 1)):
        k = graph_mod.nid(vault, path)
        _t, did = atlas_mod.home(T, vault, path)
        layout_mod.add_note(lay, vault, k, did, n)
        for j in range(n):
            layout_mod.add_line(lay, k, graph_mod.lid(vault, path, "new%09d" % j), j)
        new.append(k)
    moved = [k for k, v in before["pos"].items() if pos.get(k) != v]
    moved += [k for kind in ("territories", "slots") for k, v in before[kind].items()
              if (lay[kind][k]["x"], lay[kind][k]["y"]) != (v["x"], v["y"]) or lay[kind][k]["r"] < v["r"]
              or lay[kind][k].get("hue") != v.get("hue")]
    # (a folder's disc may shift toward a note it takes in, but it gives up no ground it had)
    moved += [k for k, v in before["districts"].items()
              if math.hypot(lay["districts"][k]["x"] - v["x"], lay["districts"][k]["y"] - v["y"]) + v["r"] > lay["districts"][k]["r"] + 0.2]
    bad = []
    for k in new:
        sl = lay["slots"][k.split("|")[1]]
        d = lay["districts"].get(T["dist"].get(k, ""))
        if k not in pos or d is None or T["terr"][k] not in lay["territories"]:
            bad.append("%s unplaced" % k)
            continue
        if math.hypot(pos[k][0] - sl["x"], pos[k][1] - sl["y"]) + lay["foot"][k] > sl["r"]:
            bad.append("%s outside its slot" % k)
        if math.hypot(pos[k][0] - d["x"], pos[k][1] - d["y"]) + lay["foot"][k] > d["r"] + 0.2:
            bad.append("%s outside its district" % k)
        for o in T["terr"]:
            if o != k and o.split("|")[1] == k.split("|")[1] and \
                    math.hypot(pos[k][0] - pos[o][0], pos[k][1] - pos[o][1]) < lay["foot"][k] + lay["foot"][o] + 0.7 * mg - 0.3:
                bad.append("%s on %s" % (k, o))
    reach = max(math.hypot(p[0] - pos[heron][0], p[1] - pos[heron][1]) for p in past) + 0.5 * mg
    close = close_pairs([(k, p) for k, p in pos.items() if k.startswith("l|")], mg - 0.5)
    check("layout: an incremental add (a line, a line past the reserve, a note, a note in a new folder, the first "
          "note of a vault) moves no existing node", not moved and not bad and not close and
          lay["foot"][heron] >= reach - 0.11 and len(pos) > len(before["pos"]) + 8,
          "; ".join(["moved " + k for k in moved[:3]] + bad[:3] + [str(c) for c in close[:2]]) or
          "%d nodes added, %d as before" % (len(pos) - len(before["pos"]), len(before["pos"])))

    # notes written into one folder since the layout: the folder's disc grows, and no note
    # (new or old) ends on ground the page would give to another folder. The page divides
    # a vault among its territories by all their discs, and a territory among its districts
    # by theirs (terrain.js), so the folders of a small vault are judged too.
    def astray_notes(L2, vault, reach):
        """Notes of `vault` with the centre (reach 0) or any of the footprint (reach 1) on
        another folder's ground."""
        D2, tree2, out = L2["districts"], L2["tree"], []
        for k, own in tree2["dist"].items():
            if k not in L2["pos"] or own not in D2 or tree2["districts"][own]["vault"] != vault:
                continue
            tid, f = tree2["districts"][own]["terr"], reach * L2["foot"][k]
            for a in range(16 if reach else 1):
                qx, qy = L2["pos"][k][0] + f * math.cos(a * math.pi / 8), L2["pos"][k][1] + f * math.sin(a * math.pi / 8)
                pd = lambda c: (qx - c[0]) ** 2 + (qy - c[1]) ** 2 - c[2] ** 2
                best = min((min(pd(c) for c in [(D2[d]["x"], D2[d]["y"], D2[d]["r"]) for d in t["districts"] if d in D2] +
                                [tuple(c) for c in (L2["territories"].get(oid) or {}).get("caps", ())]), oid)
                           for oid, t in tree2["territories"].items()
                           if t["vault"] == vault and any(d in D2 for d in t["districts"]))[1]
                mine = min((d for d in tree2["territories"][tid]["districts"] if d in D2),
                           key=lambda d: pd((D2[d]["x"], D2[d]["y"], D2[d]["r"])))
                if best != tid or mine != own:
                    out.append("%s on %s" % (k[-24:], mine if best == tid else best))
                    break
        return out

    lay2 = layout_mod.place(r, u)
    was = copy.deepcopy(lay2["pos"])
    early = None
    for j in range(50):
        path = "projects/extra-%02d.md" % j
        k = graph_mod.nid("org", path)
        _t, did = atlas_mod.home(lay2["tree"], "org", path)
        layout_mod.add_note(lay2, "org", k, did, 1 + j % 5)
        if j == 5:
            early = astray_notes(lay2, "org", 1)
    astray = astray_notes(lay2, "org", 0)
    tree2 = lay2["tree"]
    org_d = [did for did, d in tree2["districts"].items() if did in lay2["districts"] and d["vault"] == "org"]
    moved2 = [k for k, v in was.items() if lay2["pos"].get(k) != v]
    check("layout: six notes added to one folder leave every footprint of the vault on its own folder's ground; of fifty "
          "none is off it unless the vault is marked crowded, and nothing moves",
          early == [] and (not astray or "org" in lay2.get("crowded", ())) and not moved2 and len(org_d) >= 3 and
          sum(1 for k in lay2["pos"] if k.startswith("n|org|projects/extra-") and k in tree2["dist"]) == 50,
          "; ".join((early or [])[:3] + ["moved " + k for k in moved2[:2]]) or
          "%d notes placed%s" % (50, "; %d off their ground and the vault marked crowded for the next start" % len(astray)
                                 if astray else ""))

    # a second folder in a vault that had one (its one territory is then divided in two),
    # and a second note in that new folder
    lay3 = layout_mod.place(r, u)
    was3 = copy.deepcopy(lay3["pos"])
    for path in ("notes/second.md", "drafts/outline.md", "drafts/more.md"):
        _t, did = atlas_mod.home(lay3["tree"], "person/amara", path)
        layout_mod.add_note(lay3, "person/amara", graph_mod.nid("person/amara", path), did, 1)
    off = astray_notes(lay3, "person/amara", 1)
    folders = sorted(did for did, d in lay3["tree"]["districts"].items() if did in lay3["districts"] and d["vault"] == "person/amara")
    check("layout: a second folder written into a vault of one folder stands on ground of its own, and so do its notes",
          not off and len(folders) == 2 and "person/amara" not in lay3.get("crowded", ()) and
          not [k for k, v in was3.items() if lay3["pos"].get(k) != v], "; ".join(off[:3]) or ", ".join(folders))

    # a made-up vault of a thousand written notes, for the time it takes
    t0 = time.time()
    big = layout_mod.place(r, big_union(1000))
    dt = time.time() - t0
    check("layout: a made-up vault of 1,000 written notes is placed within %g s" % SLACK, dt < SLACK,
          "%.2f s for %d lines, %d territories, %d districts" % (
              dt, sum(1 for k in big["pos"] if k.startswith("l|")), len(big["territories"]), len(big["districts"])))


def big_union(n_notes):
    """n_notes written notes in person/amara's vault, in 14 folders, each of 1 to 4 lines
    and one in 97 of 26 or more."""
    notes, lines = {}, {}
    v = "person/amara"
    for k in range(n_notes):
        path = "folder-%02d/%snote-%04d.md" % (k % 14, "sub/" if k % 5 == 0 else "", k)
        i = graph_mod.nid(v, path)
        notes[i] = {"id": i, "vault": v, "note": path, "lines": []}
        for j in range(1 + (k * 7) % 4 + (25 if k % 97 == 0 else 0)):
            li = graph_mod.lid(v, path, "%012d" % j)
            lines[li] = {"id": li, "vault": v, "note": path, "line_no": j + 1, "sup_by": []}
            notes[i]["lines"].append(li)
    ids = sorted(notes)
    edges = [{"k": "rel", "from": ids[k], "to": ids[(k * 37 + 11) % n_notes], "name": "mentions"} for k in range(n_notes)]
    return {"notes": notes, "lines": lines, "edges": edges, "code": {}, "repos": [], "vaults": [v]}


def setup_checks(tmp, binary):
    """Exercise --fresh only on a disposable demo, with each server's lease."""
    setup = shutil.copy(os.path.join(REPO, "demo", "setup"), tmp)
    in_use = runpy.run_path(setup)["in_use"]
    root = os.path.join(tmp, ".root")
    for lease in ("index/lease.lock", "index/rattle-v1/sync.lock"):
        path = os.path.join(root, lease)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            run = subprocess.run([sys.executable, setup, "--binary", binary, "--fresh"],
                                 capture_output=True, text=True)
            check("setup: --fresh respects " + lease,
                  run.returncode == 2 and lease in run.stderr and os.path.isfile(path), run.stderr.strip())
        check("setup: a released " + lease + " allows reseeding", in_use(root) is None)


# ------------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.path.join(REPO, "demo", ".root"))
    ap.add_argument("--exograph", "--binary", dest="exograph", default=os.environ.get("EXOGRAPH_BINARY") or
                    os.path.join(REPO, "rattle", "rust", "target", "release", "exograph"))
    ap.add_argument("--chrome")
    ap.add_argument("--no-chrome", action="store_true")
    ap.add_argument("--require-chrome", action="store_true", help="fail, rather than skip, when no Chrome is found (CI)")
    ap.add_argument("--keep", action="store_true", help="keep the temporary copy")
    a = ap.parse_args()
    src = os.path.abspath(a.root)
    X = os.path.abspath(a.exograph)
    if not os.path.isfile(os.path.join(src, "exograph.toml")):
        sys.exit("check: %s is not a root; run demo/setup first" % src)
    tmp = tempfile.mkdtemp(prefix="exograph-viz-check-")
    root = os.path.join(tmp, "root")
    t0 = time.time()
    shutil.copytree(src, root, symlinks=True, ignore=shutil.ignore_patterns("viz"))
    print("check: copied %s to %s" % (src, root), flush=True)
    beats = json.load(open(os.path.join(REPO, "demo", "scenario", "beats.json")))
    seeded = json.load(open(os.path.join(root, "seeded.json")))["lines"]

    def L(key):
        s = seeded[key]
        return graph_mod.lid(s["vault"], s["note"], s["line_id"])

    # 1. roster
    r = roster_mod.load(root)
    toml = open(os.path.join(root, "exograph.toml")).read()
    check("roster: people, agents and teams as in exograph.toml",
          sorted(r.people) == sorted(re.findall(r"^\[people\.([\w-]+)\]", toml, re.M)) and
          sorted(r.agents) == sorted(re.findall(r"^\[agents\.([\w-]+)\]", toml, re.M)) and len(r.teams) >= 1,
          "%d people, %d agents, %d teams" % (len(r.people), len(r.agents), len(r.teams)))
    try:
        roster_mod.parse("schema = 2\nx = 1.5\n")
        check("roster: unsupported TOML raises with its line number", False)
    except ValueError as e:
        check("roster: unsupported TOML raises with its line number", "line 2" in str(e), str(e))

    setup_checks(tmp, X)
    tap_checks(root, X, beats, tmp)
    viz = Viz(root, X, tmp)
    try:
        run_checks(viz, root, X, r, beats, seeded, L, a, tmp)
        viz.stop()
        sealed_checks(root, X, tmp)
    finally:
        viz.stop()
        if not a.keep:
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            print("check: kept %s" % tmp)
    bad = [n for n, ok in results if not ok]
    print("%s %d of %d checks in %.1f s" % ("FAIL" if bad else "PASS", len(results) - len(bad), len(results), time.time() - t0))
    sys.exit(1 if bad else 0)


PLACE_KEYS = ("x", "y", "r", "tx", "ty", "ang", "tag", "plate", "caps", "pad", "token", "extent", "bounds")


def unplaced(o):
    """A graph with every position and size taken out: what it says, not where it is drawn."""
    if isinstance(o, dict):
        return {k: unplaced(v) for k, v in o.items() if k not in PLACE_KEYS}
    if isinstance(o, list):
        return [unplaced(v) for v in o]
    return o


def sealed_checks(root, X, tmp):
    """What a lens is served says nothing of a vault it cannot read. A line written into
    Amara's private vault leaves the bytes and the ETag of Elif's graph as they were while the
    server runs. After a restart the map is laid out afresh from the whole root (it is a
    function of the root and of nothing else), so places may shift by a hair; nothing else in
    Elif's graph may differ. The README states that limit."""
    amara, q = {"as": "person:amara", "for": []}, "/api/graph?lens=person:elif"

    def mine(v):
        return sum(1 for x in v.graph("person:amara")["lines"] if x["id"].split("|")[1] == "person/amara")
    os.makedirs(os.path.join(tmp, "sealed1"))
    v = Viz(root, X, os.path.join(tmp, "sealed1"))
    try:
        st1, h1, body1 = v.req("GET", q)
        n1 = mine(v)
        rd = call(X, root, amara, "read", {"vault": "person/amara", "note": "notes/heron-estimates.md"})
        out = act(root, X, "--as", "person:amara", "--calls", json.dumps([{"tool": "note_append", "args": {
            "vault": "person/amara", "note": "notes/heron-estimates.md", "expected_checksum": (rd.get("loc") or {}).get("checksum"),
            "observations": [{"category": "fact", "provenance": "stated", "date": "2026-12-06",
                              "text": "A private aside that no other reader may learn exists", "unsourced": "Amara's own aside"}]}}]))
        t = time.time()
        n2 = mine(v)
        while n2 == n1 and time.time() - t < 10 * SLACK:
            time.sleep(0.1)
            n2 = mine(v)
        st2, h2, body2 = v.req("GET", q)
        st3, _, _ = v.req("GET", q, headers={"If-None-Match": h1.get("ETag", "")})
    finally:
        v.stop()
    same = st1 == 200 and st2 == 200 and body1 == body2 and h1.get("ETag") and h1.get("ETag") == h2.get("ETag") and st3 == 304
    check("access: a line written into a vault a lens cannot read changes neither the bytes nor the ETag of that lens's "
          "graph while the server runs", same and n2 == n1 + 1,
          "%d bytes, ETag %s, 304 on revalidation; Amara's own graph went from %d to %d lines there" % (len(body1), h1.get("ETag"), n1, n2)
          if same else "write %s; Amara's lines %d -> %d; %d and %d bytes; ETag %s and %s; revalidation %d" % (
              json.dumps(out)[:120], n1, n2, len(body1), len(body2), h1.get("ETag"), h2.get("ETag"), st3))
    os.makedirs(os.path.join(tmp, "sealed2"))
    v = Viz(root, X, os.path.join(tmp, "sealed2"))
    try:
        st4, h4, body4 = v.req("GET", q)
    finally:
        v.stop()
    a, b = unplaced(json.loads(body1)), unplaced(json.loads(body4))
    for g in (a, b):
        g.pop("etag", None)
    diff = [k for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)]
    moved = body1 != body4
    check("access: after a restart that lens's graph differs in nothing but where things are drawn, and a graph that "
          "moved has a new ETag", st4 == 200 and not diff and (h4.get("ETag") != h1.get("ETag")) == moved,
          "differs in: %s" % ", ".join(diff) if diff else
          "%s; ETag %s then %s" % ("places shifted, nothing else" if moved else "byte for byte the same", h1.get("ETag"), h4.get("ETag")))


def tap_checks(root, X, beats, tmp):
    # Run before the viz server starts: a live indexer's background sync re-indexes
    # code while it runs, and a search over code can then differ between two sessions.
    serve = [X, "serve", "--root", root, "--as", "person:dario"]
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                                                        "clientInfo": {"name": "viz-check", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "search", "arguments": {"query": "Heron launches", "scope": ["notes"]}}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "read", "arguments": {"vault": "org", "note": "projects/heron.md"}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "links", "arguments": {"vault": "org", "note": "projects/heron.md", "direction": "out"}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "read", "arguments": {"vault": "person/amara", "note": "notes/heron-estimates.md"}}},
        {"jsonrpc": "2.0", "id": 6, "method": "tools/list", "params": {}},
    ]
    stdin = b"".join(json.dumps(x).encode() + b"\n" for x in reqs)
    ev_dir = os.path.join(tmp, "tap-events")
    direct = subprocess.run(serve, input=stdin, capture_output=True, timeout=60)
    tapped = subprocess.run([sys.executable, os.path.join(HERE, "tap.py"), "--events", ev_dir, "--"] + serve,
                            input=stdin, capture_output=True, timeout=60)
    # The server may answer pipelined requests in any order, so each response is
    # compared byte for byte, in id order.
    da, ta = sorted(direct.stdout.split(b"\n")), sorted(tapped.stdout.split(b"\n"))
    check("tap: each response of a read-only session is byte-identical with and without the tap",
          da == ta and direct.returncode == tapped.returncode == 0 and len(direct.stdout) > 1000,
          "%d bytes, exit %d/%d" % (len(direct.stdout), direct.returncode, tapped.returncode))
    files = os.listdir(ev_dir) if os.path.isdir(ev_dir) else []
    evs = [json.loads(x) for f in files for x in open(os.path.join(ev_dir, f))]
    calls = [e for e in evs if e["type"] == "call"]
    nf = [e for e in calls if e.get("error") == "not_found"]
    mode = oct(os.stat(os.path.join(ev_dir, files[0])).st_mode & 0o777) if files else None
    dmode = oct(os.stat(ev_dir).st_mode & 0o777) if files else None
    check("tap: one event per call, the not_found read logged, no line text, files 0600 in 0700",
          len(calls) == 4 and len(nf) == 1 and [e["type"] for e in evs][:2] == ["start", "hello"] and evs[-1]["type"] == "end"
          and "Heron launches on" not in json.dumps(evs) and mode == "0o600" and dmode == "0o700",
          "%d calls, types %s, %s/%s" % (len(calls), [e["type"] for e in evs], mode, dmode))
    srch = next(e for e in calls if e["tool"] == "search")
    hit_ranks = [t.get("rank") for t in srch["touched"] if t.get("k") == "line"]
    check("tap: search hits carry their rank", hit_ranks[:3] == [0, 1, 2], str(hit_ranks[:5]))
    ref = beats["steps"]
    refused = next(c for s in ref if s["id"] == "1b" for c in s["with"]["calls"])
    rargv = [X, "serve", "--root", root, "--as", refused["as"]] + sum([["--for", f] for f in refused["for"]], [])
    ev_dir2 = os.path.join(tmp, "tap-events-refused")
    rr = subprocess.run([sys.executable, os.path.join(HERE, "tap.py"), "--events", ev_dir2, "--"] + rargv,
                        input=stdin, capture_output=True, timeout=60)
    evs2 = [json.loads(x) for f in os.listdir(ev_dir2) for x in open(os.path.join(ev_dir2, f))]
    sf = [e for e in evs2 if e["type"] == "start_failed"]
    check("tap: a refused chain gives start_failed with the message, exit 1, and the message on stderr",
          rr.returncode == 1 and sf and "may not act" in sf[0]["message"] and b"may not act" in rr.stderr,
          (sf[0]["message"][:90] if sf else "no start_failed"))



def run_checks(viz, root, X, r, beats, seeded, L, a, tmp):
    amara_lens = "person:amara"
    elif_lens = "person:elif"
    dario_lens = "person:dario"

    # 2. graph = tools = disk
    ok_all, detail = True, []
    for lens in r.default_lenses():
        key = roster_mod.lens_key(lens)
        g = viz.graph(key)
        st = call(X, root, lens, "status", {})
        v = st.get("vault") or {}
        good = len(g["lines"]) == v.get("lines") and len(g["notes"]) == v.get("notes")
        ok_all &= good
        if not good or key in (dario_lens, elif_lens):
            detail.append("%s %d/%d vs status %s/%s" % (key, len(g["lines"]), len(g["notes"]), v.get("lines"), v.get("notes")))
    check("graph: every default lens's line and note counts equal its status.vault", ok_all, "; ".join(detail))
    u = graph_mod.build_union(X, root, r)
    dn, dl = disk_counts(root)
    check("graph: the union equals the disk", len(u["notes"]) == dn and len(u["lines"]) == dl,
          "union %d notes / %d lines, disk %d / %d" % (len(u["notes"]), len(u["lines"]), dn, dl))

    gd, ge, ga = viz.graph(dario_lens), viz.graph(elif_lens), viz.graph(amara_lens)
    # Viz writes its port outside the root. Only a real server lease can stop setup here.
    reason = runpy.run_path(os.path.join(REPO, "demo", "setup"))["in_use"](root)
    check("setup: a running visualization server holds an indexer lease",
          reason and "lock" in reason, reason or "no lease")
    lines_d = {x["id"]: x for x in gd["lines"]}
    c1, c2, c3 = L("heron-launch-1"), L("heron-launch-2"), L("heron-launch-3")
    check("beat 2: the supersession chain heron-launch-1 > 2 > 3 is in Dario's graph",
          lines_d.get(c1, {}).get("sup_by") == [c2] and lines_d.get(c2, {}).get("sup_by") == [c3] and
          lines_d[c1]["superseded"] and lines_d[c2]["superseded"] and not lines_d[c3]["superseded"],
          "%s -> %s -> %s" % (c1[-12:], c2[-12:], c3[-12:]))
    check("beat 2: the latest launch line is the AI's, inferred",
          lines_d[c3]["kind"] == "ai" and lines_d[c3]["prov"] == "inferred" and lines_d[c3]["actor"] == "agent:triage-bot")

    def ev_count(g, line):
        return len({e["to"] for e in g["edges"] if e["k"] == "ev" and e["from"] == line})
    want_d, want_e = expect_count(beats, "2b"), expect_count(beats, "2c")
    check("beat 2: evidence on the launch line, Dario %s and Elif %s (beats.json)" % (want_d, want_e),
          ev_count(gd, c3) == want_d and ev_count(ge, c3) == want_e,
          "Dario %d, Elif %d, Amara %d" % (ev_count(gd, c3), ev_count(ge, c3), ev_count(ga, c3)))
    risk = L("cli-risk")
    want_a, want_dr = expect_count(beats, "3b", 0), expect_count(beats, "3b", 1)

    def ev_all(g, line):   # code evidence at two commits of one file counts twice, as links does
        return len([e for e in g["edges"] if e["k"] == "ev" and e["from"] == line])
    check("beat 3: evidence on the risk line, Amara %s and Dario %s (beats.json)" % (want_a, want_dr),
          ev_all(ga, risk) == want_a and ev_all(gd, risk) == want_dr,
          "Amara %d, Dario %d" % (ev_all(ga, risk), ev_all(gd, risk)))
    anc = [e for e in ga["edges"] if e["k"] == "anc" and e["from"] == risk]
    check("beat 4: the risk line's anchor to cobra command.go has drift changed",
          len(anc) == 1 and anc[0]["drift"] == "changed" and anc[0]["to"] == "c|github.com/spf13/cobra|command.go"
          and anc[0].get("symbol") == "Command.ExecuteC", json.dumps(anc)[:160])
    rl = {x["id"]: x for x in ga["lines"]}
    check("beat 3: said or guessed: the risk is AI #inferred, the hunch AI #hunch, the decision human #stated",
          rl[risk]["kind"] == "ai" and rl[risk]["prov"] == "inferred" and rl[L("cli-hunch")]["prov"] == "hunch"
          and rl[L("cli-cobra")]["kind"] == "human" and rl[L("cli-cobra")]["prov"] == "stated")

    # 4. no leak
    ev_vaults = set(ge["lens"]["vaults"])
    outside = [x["id"] for x in ge["notes"] + ge["lines"] if x["vault"] not in ev_vaults]
    sealed = [s for s in ge["slots"] if s["sealed"]]
    check("access: Elif's graph holds nothing outside her status.vaults", not outside and len(ge["lines"]) > 0,
          "%d lines, vaults %s" % (len(ge["lines"]), ",".join(sorted(ev_vaults))))
    check("access: sealed vaults carry no counts", sealed and all("lines" not in s and "notes" not in s for s in sealed),
          "%d sealed for Elif" % len(sealed))
    # nor their size: every cell of a kind has one radius, whoever may read it
    radii = {}
    for sl in ge["slots"]:
        radii.setdefault(sl["kind"], set()).add(sl["r"])
    check("access: cells of one kind share one size, so a sealed cell's size says nothing",
          all(len(v) == 1 for v in radii.values()), ", ".join("%s %s" % (k, sorted(v)) for k, v in sorted(radii.items())))
    raw_e = json.dumps(ge)
    theirs = [t["id"] for t in ge["territories"] if t["vault"] not in ev_vaults] + \
             [d["id"] for d in ge["districts"] if d["terr"] not in {t["id"] for t in ge["territories"]}] + \
             [n["id"] for n in ge["notes"] if n["src"] and (n["vault"] not in ev_vaults or
                                                            (n["tint"] and n["tint"].split("|")[1] not in ev_vaults))] + \
             [sl["v"] for sl in sealed if "|%s|" % sl["v"] in raw_e]
    lay_u = layout_mod.place(r, u)
    hidden = sorted(t["vault"] for t in lay_u["tree"]["territories"].values() if t["vault"] not in ev_vaults)
    ranks = sorted(n["rail"] for n in ge["notes"] if n["src"])
    check("access: a sealed vault adds no territory, district, source or id to Elif's graph, and her sources are "
          "ranked 0 to n-1", not theirs and hidden and ranks == list(range(len(ranks))) and len(ranks) > 2 and
          len(ge["territories"]) >= 2, ", ".join(theirs[:3]) or "%d territories and %d sources hers; %s hold territories "
          "she is not sent" % (len(ge["territories"]), len(ranks), ", ".join(hidden)))
    am = L("amara-estimate")
    check("access: Amara's estimate is in Amara's graph and not in Elif's",
          am in {x["id"] for x in ga["lines"]} and am not in {x["id"] for x in ge["lines"]})
    s = seeded["osprey-internal"]
    st, _, _ = viz.req("GET", "/api/node?" + urllib.parse.urlencode({"lens": elif_lens, "vault": s["vault"], "note": s["note"],
                                                                      "line_id": s["line_id"]}))
    st2, _, body = viz.req("GET", "/api/node?" + urllib.parse.urlencode({"lens": dario_lens, "vault": s["vault"], "note": s["note"],
                                                                         "line_id": s["line_id"]}))
    check("access: /api/node for a team/platform line is 404 as Elif and 200 as Dario", st == 404 and st2 == 200,
          "%d / %d" % (st, st2))

    # 3. atlas and layout
    atlas_checks(u)
    l1 = json.dumps(layout_mod.place(r, u), sort_keys=True)
    u2 = graph_mod.build_union(X, root, r)
    l2 = json.dumps(layout_mod.place(r, u2), sort_keys=True)
    layout_checks(r, u, l1, l2, viz, gd, ge, ga)

    # 6. flow over SSE
    sse = SSE(viz, dario_lens)
    sse.wait(lambda e, d: e == "graph", 10)
    t_act = time.time()
    act(root, X, "--as", "person:dario", "--calls", json.dumps([{"tool": "search", "args": {"query": "Heron launches on"}}]))
    got = sse.wait(lambda e, d: e == "flow" and d.get("tool") == "search", 5 * SLACK)
    ids = {t["id"] for t in got[1]["touched"]} if got else set()
    # the limit allows 1 s for act.py and its exograph child to start
    check("flow: a search through the tap reaches the page over SSE within %g s, naming the hit lines" % (2 * SLACK),
          got and got[2] - t_act < 2.0 * SLACK + 1.0 and {c1, c2, c3} <= ids,
          "%.2f s after act.py started, %d touched" % ((got[2] - t_act) if got else -1, len(ids)))
    sse.close()

    # 4b. no leak in a flow
    sse = SSE(viz, elif_lens)
    sse.wait(lambda e, d: e == "graph", 10)
    act(root, X, "--as", "person:dario", "--calls",
        json.dumps([{"tool": "search", "args": {"query": "internal target is", "mode": "literal", "vault": ["team/platform"]}}]))
    got = sse.wait(lambda e, d: e == "flow" and d.get("tool") == "search", 5 * SLACK)
    check("access: Elif's page sees Dario's team/platform search as an anonymous flow: no caller, args or places",
          got and got[1]["touched"] == [] and got[1]["args"] is None and got[1]["chain"] is None,
          json.dumps(got[1])[:200] if got else "no flow")
    sse.close()

    # 7. write
    sse = SSE(viz, dario_lens)
    sse.wait(lambda e, d: e == "graph", 10)
    t_w = time.time()
    out = act(root, X, "--step", "3c")
    app = next((c for c in out.get("calls") or [] if c["tool"] == "note_append"), None)
    new_line = app["result"]["written"][0]["line_id"] if app and app["ok"] else None
    flow = sse.wait(lambda e, d: e == "flow" and d.get("tool") == "note_append", 5 * SLACK)
    delta = sse.wait(lambda e, d: e == "delta" and any(n.get("line_id") == new_line for n in d["add_nodes"]), 9 * SLACK)
    if delta:
        d = delta[1]
        node = next(n for n in d["add_nodes"] if n.get("line_id") == new_line)
        evt = {e["to"] for e in d["add_edges"] if e["k"] == "ev" and e["from"] == node["id"]}
        readable = set(gd["lens"]["vaults"])
        served = app["result"].get("served") or {}
        want = {graph_mod.nid(n["vault"], n["path"]) for n in served.get("notes") or [] if n["vault"] in readable}
        for c in served.get("code") or []:
            m = re.match(r"code://(github\.com/[^/]+/[^/]+)/(.+?)#", c)
            if m:
                want.add(graph_mod.cid(m.group(1), m.group(2)))
        check("write: a delta brings the new line, AI and #inferred, within %g s" % (8 * SLACK),
              node["kind"] == "ai" and node["prov"] == "inferred" and delta[2] - t_w < 8 * SLACK,
              "%.1f s after the write" % (delta[2] - t_w))
        check("write: its evidence edges equal what the server says it served, as Dario may see",
              evt == want and len(want) >= 2, "edges %s; served %s" % (sorted(x[-28:] for x in evt), sorted(x[-28:] for x in want)))
    else:
        check("write: a delta brings the new line, AI and #inferred, within %g s" % (8 * SLACK), False,
              "flow %s" % bool(flow))
    sse.close()
    written = next((o["text"] for c in (beats["steps"]) if c["id"] == "3c" for x in c["with"]["calls"]
                    if x["tool"] == "note_append" for o in x["args"]["observations"]), "")
    ev_dir = os.path.join(root, "viz", "events")
    blob = "".join(open(os.path.join(ev_dir, f)).read() for f in os.listdir(ev_dir)) if os.path.isdir(ev_dir) else ""
    check("write: the event files hold the note_append's length, not its line text",
          written and written[:40] not in blob and '"chars"' in blob, "%d bytes of events" % len(blob))
    gi = viz.graph(dario_lens)          # refreshed incrementally: one note re-read
    c = mcp.Client([X, "serve", "--root", root, "--as", "person:dario"], timeout=20)
    try:
        gf = graph_mod.build_lens(c, {"as": "person:dario", "for": []}, with_code=False)
    finally:
        c.close()
    li = sorted(x["id"] for x in gi["lines"])
    ei = sorted((e["k"], e["from"], e["to"]) for e in gi["edges"])
    ef = sorted((e["k"], e["from"], e["to"]) for e in gf["edges"])
    check("write: the incrementally refreshed graph equals a full rebuild (lines and edges)",
          li == sorted(gf["lines"]) and ei == ef and gi["totals"]["lines"] == gf["totals"]["lines"],
          "%d/%d lines, %d/%d edges" % (len(li), len(gf["lines"]), len(ei), len(ef)))

    # 8. hardening
    st, _, _ = viz.req("GET", "/api/roster", headers={"Host": "evil.example:%d" % viz.port})
    check("hardening: a foreign Host is 403", st == 403, str(st))
    st, _, _ = viz.req("POST", "/api/query", {"lens": dario_lens, "tool": "status", "args": {}},
                       headers={"Origin": "http://evil.example"})
    st2, _, _ = viz.req("GET", "/api/events?lens=person:dario", headers={"Origin": "http://evil.example"})
    check("hardening: a cross-site Origin on POST and on /api/events is 403", st == 403 and st2 == 403, "%d / %d" % (st, st2))
    st, _, _ = viz.req("GET", "/api/graph?lens=person:dario", headers={"Sec-Fetch-Site": "cross-site"})
    st2, _, _ = viz.req("GET", "/api/node?lens=person:dario&vault=org&note=x", headers={"Sec-Fetch-Site": "same-site"})
    check("hardening: a cross-site or same-site GET of any /api/ path is 403", st == 403 and st2 == 403, "%d / %d" % (st, st2))
    st, _, _ = viz.req("POST", "/api/query", b"{}", headers={"Content-Type": "application/json", "Content-Length": "-1"})
    check("hardening: a negative Content-Length is 400", st == 400, str(st))
    st, _, _ = viz.req("POST", "/api/query", b"tool=status", headers={"Content-Type": "application/x-www-form-urlencoded"})
    st2, _, _ = viz.req("POST", "/api/query", b'{"x":"' + b"a" * 17 * 1024 + b'"}', headers={"Content-Type": "application/json"})
    check("hardening: a non-JSON POST is 415 and a 17 KB body 413", st == 415 and st2 == 413, "%d / %d" % (st, st2))
    st, _, _ = viz.req("POST", "/api/query", {"lens": dario_lens, "tool": "note_append", "args": {}})
    check("hardening: /api/query refuses note_append (403)", st == 403, str(st))
    st, _, _ = viz.req("GET", "/static/../server.py")
    st2, _, _ = viz.req("GET", "/static/server.py")
    check("hardening: /static/../server.py and /static/server.py are 404", st == 404 and st2 == 404, "%d / %d" % (st, st2))
    st, h, page = viz.req("GET", "/")
    csp = h.get("Content-Security-Policy", "")
    check("hardening: CSP, nosniff and no-referrer headers; no inline script or style in the page",
          "default-src 'self'" in csp and "frame-ancestors 'none'" in csp and h.get("X-Content-Type-Options") == "nosniff"
          and h.get("Referrer-Policy") == "no-referrer" and b"<script>" not in page and b" style=" not in page
          and b"onclick" not in page)
    sinks = []
    for name in sorted(os.listdir(os.path.join(HERE, "static"))):
        with open(os.path.join(HERE, "static", name), encoding="utf-8") as f:
            text = f.read()
        sinks += ["%s: %s" % (name, w) for w in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "srcdoc")
                  if w in text]
    check("hardening: no innerHTML, outerHTML, insertAdjacentHTML or document.write in static/", not sinks,
          ", ".join(sinks) or "%d files" % len(os.listdir(os.path.join(HERE, "static"))))
    st, _, body = viz.req("POST", "/api/query", {"lens": dario_lens, "tool": "search", "args": {"query": "Heron"}})
    check("query: a page search runs as the lens and returns its flow", st == 200 and json.loads(body)["flow"]["touched"], str(st))

    # 9. field shapes
    fj = json.load(open(os.path.join(HERE, "fields.json")))
    fields = fj["fields"]
    gaps_declared = {(t, p) for t, ps in fj.get("contract_gaps", {}).items() if t != "about" for p in ps}
    tour = load_tour()
    contract = tour.Contract(os.path.join(REPO, "docs", "CONTRACT.md"))
    resp = {
        "status": call(X, root, {"as": "person:amara", "for": []}, "status", {}),
        "search": call(X, root, {"as": "person:dario", "for": []}, "search",
                       {"query": ".", "mode": "regex", "scope": ["notes"], "limit": 40, "verbosity": "detailed"}),
        "links": call(X, root, {"as": "person:amara", "for": []}, "links",
                      {"vault": "team/platform", "note": "decisions/heron-cli.md", "direction": "out", "limit": 200}),
        "read": call(X, root, {"as": "person:amara", "for": []}, "read",
                     {"vault": "team/platform", "note": "decisions/heron-cli.md", "verbosity": "detailed"}),
        "map": call(X, root, {"as": "person:amara", "for": []}, "map", {"node": "github.com/spf13"}),
        "note_append": app["result"] if app else {},
    }
    read_org = call(X, root, {"as": "person:amara", "for": []}, "read", {"vault": "org", "note": "projects/heron.md"})
    missing, gaps = [], set()
    for tool, paths in fields.items():
        for p in paths:
            obj = resp[tool]
            ok = has_path(obj, p) or (tool == "read" and has_path(read_org, p))
            why = contract.has(tool, p)
            if why:
                gaps.add((tool, p))
            if not ok or (why and (tool, p) not in gaps_declared):
                missing.append("%s %s%s%s" % (tool, p, "" if ok else " (not in response)",
                                              " (contract: %s)" % why if why else ""))
    stale = sorted(gaps_declared - gaps)
    check("fields: every field the viz reads is in a real response and in the contract's response types",
          not missing and not stale, "; ".join(missing[:6] + ["%s %s is now in the contract; drop it from contract_gaps" % x
                                                              for x in stale]) or
          "%d fields; known gaps, in fields.json: %s" % (sum(len(v) for v in fields.values()),
                                                       ", ".join("%s.%s" % x for x in sorted(gaps)) or "none"))
    # and every argument it sent during this run is valid against the tool's input schema
    # in docs/contract/tools-v2.json (mcp.py logged each call the server made)
    doc = json.load(open(os.path.join(REPO, "docs", "contract", "tools-v2.json")))
    calls = []
    if os.path.isfile(viz.arglog):
        with open(viz.arglog) as f:
            calls = [json.loads(x) for x in f if x.strip()]
    bad, seen = [], set()
    for c in calls:
        sig = json.dumps([c["tool"], sorted(c["args"])])
        if sig in seen:
            continue
        seen.add(sig)
        bad += tour.schema_problems(doc, c["tool"], c["args"])
    tools_sent = {c["tool"] for c in calls}
    need = {"status", "search", "links", "read", "map"}
    check("fields: every argument the viz sent is valid against docs/contract/tools-v2.json",
          not bad and need <= tools_sent, "; ".join(bad[:6]) or "%d calls, %d shapes, tools %s%s" % (
              len(calls), len(seen), ",".join(sorted(tools_sent)),
              "" if need <= tools_sent else "; never sent: " + ",".join(sorted(need - tools_sent))))

    # 11. contrast, in the three palettes the page draws with
    css = open(os.path.join(HERE, "static", "viz.css")).read()
    themes = palettes(css)
    pal = themes["paper"]
    bg = pal["bg"]
    low, worst, pairs = [], None, 0
    for theme in ("paper", "dusk", "night"):
        for name, fg, ground, need in contrast_pairs(themes[theme]):
            cr = contrast(fg, ground)
            pairs += 1
            worst = min(worst or (99, ""), (cr, "%s: %s" % (theme, name)))
            if cr < need:
                low.append("%s: %s %.2f < %s" % (theme, name, cr, need))
    check("contrast: in paper, dusk and night, text reaches 4.5:1 and marks 3:1 against the sea and against every "
          "territory fill and footprint they are drawn on, and each folder's ink against its own fill",
          not low, ", ".join(low[:8]) + (" and %d more" % (len(low) - 8) if len(low) > 8 else "") if low else
          "%d pairs; lowest %.2f (%s)" % (pairs, worst[0], worst[1]))

    # 10. headless page
    chrome = None if a.no_chrome else find_chrome(a.chrome)
    if not chrome:
        if a.require_chrome and not a.no_chrome:
            check("page: a Chrome to run the headless checks with (--require-chrome)", False,
                  "tried %s" % ", ".join(CHROME_CANDIDATES))
            return
        print("SKIP headless page: %s" % ("--no-chrome" if a.no_chrome else "no Chrome found"))
        return
    url = "http://127.0.0.1:%d/?check=1&lens=person:dario" % viz.port
    prof = os.path.join(tmp, "chrome")
    base = [chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run", "--user-data-dir=" + prof,
            "--window-size=1600,900", "--virtual-time-budget=5000"] + (["--no-sandbox"] if ON_CI else [])
    try:
        dom = subprocess.run(base + ["--dump-dom", url], capture_output=True, text=True, timeout=60).stdout
        m = re.search(r"<title>(viz:ok nodes=(\d+) territories=(\d+) outside=(\d+) overlaps=(\d+) unlabeled=(\d+)[^<]*)", dom)
        gnow = viz.graph(dario_lens)
        n = len(gnow["notes"]) + len(gnow["lines"])
        check("page: headless check mode draws and counts the same nodes and territories as /api/graph",
              m and int(m.group(2)) == n and int(m.group(3)) == len(gnow["territories"]),
              "title %s; graph %d nodes, %d territories" % (m.group(1) if m else dom[:80], n, len(gnow["territories"])))
        # the page's own counts: notes outside their territory's outline, label boxes that meet,
        # territories with no name; again in the other theme, in a small window, through another lens
        small = [x for x in base if not x.startswith("--window-size")] + ["--window-size=1280,800"]
        dom2 = subprocess.run(small + ["--dump-dom", "http://127.0.0.1:%d/?check=1&theme=dusk&lens=person:amara" % viz.port],
                              capture_output=True, text=True, timeout=60).stdout
        m2 = re.search(r"<title>(viz:ok nodes=(\d+) territories=(\d+) outside=(\d+) overlaps=(\d+) unlabeled=(\d+)[^<]*)", dom2)
        clean = lambda t: bool(t) and [int(t.group(i)) for i in (4, 5, 6)] == [0, 0, 0]
        check("page: every note lies inside its territory's outline, no two labels overlap and every territory is named, "
              "in a 1600x900 window in paper and a 1280x800 window in dusk",
              clean(m) and clean(m2), "%s | %s" % (m.group(1) if m else dom[:80], m2.group(1) if m2 else dom2[:80]))
        # a vault's name belongs to its own island: every island has one, and none rests on another's land
        own = lambda t: bool(t) and re.search(r"unnamed=0 astray=0 ", t.group(1)) is not None
        check("page: every island carries its name and no vault's name rests on another island, at both window sizes",
              own(m) and own(m2), "%s | %s" % (m.group(1) if m else dom[:80], m2.group(1) if m2 else dom2[:80]))
        # a folder is never a field of nameless discs: one of eight notes or more titles three of them at home
        full = lambda t: bool(t) and " thin=0 " in t.group(1)
        check("page: every folder of eight notes or more has three of them titled at home, at both window sizes",
              full(m) and full(m2), "%s | %s" % (m.group(1) if m else dom[:80], m2.group(1) if m2 else dom2[:80]))
        shot = os.path.join(tmp, "shot.png")
        r = subprocess.run(base + ["--screenshot=" + shot, url], capture_output=True, text=True, timeout=60)
        if not os.path.isfile(shot):
            check("page: the screenshot is drawn (more than 3% of pixels differ from the background)", False,
                  "Chrome wrote no screenshot (exit %d): %s" % (r.returncode, r.stderr.strip()[-300:]))
            return
        w, h, bpp, rows = png_pixels(shot)
        bgc = bytes(int(bg[i:i + 2], 16) for i in (1, 3, 5))
        diff = total = 0
        for row in rows[::3]:
            for x in range(0, w * bpp, bpp * 3):
                total += 1
                px = row[x:x + 3]
                if max(abs(px[0] - bgc[0]), abs(px[1] - bgc[1]), abs(px[2] - bgc[2])) > 10:
                    diff += 1
        check("page: the screenshot is drawn (more than 3% of pixels differ from the background)",
              diff / total > 0.03, "%.1f%% of %dx%d" % (100.0 * diff / total, w, h))

        # search, a beat and a replay, each a frozen URL state (no stream is held open)
        ev_dir = os.path.join(root, "viz", "events")

        def recorded():
            out = []
            for f in sorted(os.listdir(ev_dir)) if os.path.isdir(ev_dir) else []:
                for line in open(os.path.join(ev_dir, f)):
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
            return out

        def title(query, pat):
            d = subprocess.run(base + ["--dump-dom", "http://127.0.0.1:%d/?check=1&%s" % (viz.port, query)],
                               capture_output=True, text=True, timeout=60).stdout
            t = re.search(r"<title>([^<]*)", d)
            return (t.group(1) if t else d[:80]), re.search(pat, t.group(1) if t else "")

        before = len(recorded())
        t3, m3 = title("q=heron&lens=person:amara", r"overlaps=(\d+) unlabeled=(\d+).* hits=(\d+) folders=(\d+).* badges=(\d+)")
        check("page: ?q=heron lights its answers in three or more folders with nine badges and no two labels meeting, "
              "and asks the server nothing",
              m3 and [int(m3.group(i)) for i in (1, 2)] == [0, 0] and int(m3.group(3)) >= 9 and int(m3.group(4)) >= 3
              and int(m3.group(5)) == 9 and len(recorded()) == before, "%s; %d events before, %d after" % (t3, before, len(recorded())))
        t4, m4 = title("beat=1&at=7.4", r"calls=(\d+) refused=(\d+) lit=(\d+) panes=(\d+) nav=(\d+) key=(\d+)")
        made = [e for e in recorded()[before:] if e.get("source") == "page"]
        check("page: ?beat=1&at=7.4 makes the beat's four calls through the server as its two lenses, one of them the "
              "refused chain, and lights what was served in a split view",
              m4 and [int(m4.group(i)) for i in (1, 2, 4)] == [4, 1, 2] and int(m4.group(3)) >= 1 and len(made) == 4
              and sum(1 for e in made if e.get("type") == "start_failed") == 1, "%s; %d page events" % (t4, len(made)))
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "tour.json"), encoding="utf-8") as fh:
            nbeats = len(json.load(fh)["beats"])
        check("page: a beat carries its own way round the tour (back, a dot per beat, next, exit) and a key to its marks",
              m4 and int(m4.group(5)) >= 3 + nbeats and int(m4.group(6)) >= 3, t4)
        sess = next((e["session"] for e in recorded() if e.get("tool") == "note_append" and e.get("source") != "page"), None)
        t5, m5 = title("replay=%s&at=1.6&lens=person:amara" % sess, r"calls=(\d+) refused=(\d+) lit=(\d+) panes=(\d+)")
        n5 = sum(1 for e in recorded() if e.get("session") == sess and e.get("type") == "call")
        check("page: ?replay=<the recorded write session>&at=1.6 plays its calls back as flows and lights what the first was served",
              bool(sess) and m5 and int(m5.group(1)) == n5 >= 4 and int(m5.group(3)) >= 1, "%s; %d calls recorded" % (t5, n5))
        # Compare: two lenses on one camera, every difference in words
        ga, gb = viz.graph("person:amara"), viz.graph("person:elif")
        sa, sb = ({x["v"]: x["sealed"] for x in g["slots"]} for g in (ga, gb))
        differ = sum(1 for k in sa if sa[k] != sb.get(k))
        t6, m6 = title("lens=person:amara&lens2=person:elif", r"overlaps=(\d+) .*panes=(\d+) tags=(\d+) differ=(\d+) cut=(\d+)")
        check("page: ?lens=person:amara&lens2=person:elif draws two panes, tags every vault one of them cannot read, counts the "
              "vaults that differ as the two graphs do, and neither overlaps nor cuts a label",
              m6 and [int(m6.group(i)) for i in (1, 2, 5)] == [0, 2, 0] and int(m6.group(4)) == differ >= 1
              and int(m6.group(3)) >= sum(1 for k in sa if sa[k] or sb.get(k)), "%s; %d slots differ" % (t6, differ))
        # the same in both panes at 800 px each, and again in a 1280x800 window, with and without a search
        panes = []
        for args, q in ((base, "lens=person:amara&lens2=person:elif"), (small, "lens=person:amara&lens2=person:elif"),
                        (small, "lens=person:amara&lens2=person:elif&q=heron")):
            d = subprocess.run(args + ["--dump-dom", "http://127.0.0.1:%d/?check=1&%s" % (viz.port, q)],
                               capture_output=True, text=True, timeout=60).stdout
            t = re.search(r"<title>([^<]*)", d)
            panes.append(t.group(1) if t else d[:80])
        check("page: in Compare every island of both panes carries its name, none rests on another island, and no label "
              "overlaps or is cut, at 1600x900 and at 1280x800, with and without a search",
              all(re.search(r"overlaps=0 .*unnamed=0 astray=0 .*panes=2 .*cut=0", t) for t in panes), " | ".join(panes))
        before = len(recorded())
        t7, m7 = title("tour=1&lens=person:amara", r"beats=(\d+)")
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "tour.json"), encoding="utf-8") as fh:
            nb = len(json.load(fh)["beats"])
        check("page: ?tour=1 offers every beat of tour.json and makes no call until one is picked",
              m7 and int(m7.group(1)) == nb and len(recorded()) == before, "%s; %d beats; %d events before, %d after" % (t7, nb, before, len(recorded())))
        t8, m8 = title("stress=4&lens=person:amara", r"nodes=(\d+) territories=(\d+) outside=(\d+)")
        check("page: ?stress=4 tiles the graph four times with every note still inside its territory",
              m8 and [int(m8.group(i)) for i in (1, 2, 3)] == [4 * (len(ga["notes"]) + len(ga["lines"])), 4 * len(ga["territories"]), 0], t8)
    except subprocess.TimeoutExpired:
        check("page: headless Chrome finished within 60 s", False)


if __name__ == "__main__":
    main()
