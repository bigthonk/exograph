#!/usr/bin/env python3
"""Takes the atlas's acceptance screenshots with headless Chrome.

    demo/viz/shots.py --out DIR [--root demo/.root] [--lens person:amara] [--set larkspur|brain]
                      [--only L01,L03] [--size 1600x1000] [--url http://127.0.0.1:PORT]
                      [--session-as agent:x --session-for person:y | --replay SESSION]
                      [--exograph <bin>] [--chrome <path>]

It copies the root to a temporary folder, starts server.py on the copy (the page only
reads, but the server keeps its event files beside the root), opens each state of the
table below as a URL and writes DIR/<name>.png. It then prints the title of ?check=1,
which holds the page's own counts: nodes, territories, notes outside their territory,
label boxes that meet, territories with no name. With --url it uses a server that is
already running and copies nothing.

--set larkspur is the invented demo root (its shots may be published). --set brain is for
a personal root: its states are picked by rule (note=auto, line=auto), so no private name
is typed into this file, and its pictures must stay out of the repository: give --out a
folder outside it (the temporary copy of the root is made there too, and removed). $line:<key> in a URL is looked up in <root>/seeded.json.

Every URL carries still=1 or a state such as note=, focus=, q= or at=, so the page draws
once and holds no event stream open: Chrome's virtual clock then runs out and the shot is
taken. A beat (beat=N&at=T) makes its real, read-only calls through the server first and
gives each flow its scripted start, so the moment is exact.

$replay in a URL is a recorded session. With --session-as (and --session-for) this script
records one first: a real search and a read of its first hit, made through tap.py on the
copy of the root as that identity. With --url, pass --replay with the id of a session
already in that server's event folder. Without either, the shot is skipped.
Python standard library only; Chrome is an external program.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True
from check import find_chrome, ON_CI  # noqa: E402

# name, query, what must be visible (the spec's acceptance table, the rows built so far)
LARKSPUR = [
    ("L01-home", "still=1", "nine islands, four sealed; every note titled; two reefs; six harbours; seven titled sources"),
    ("L01d-home", "still=1&theme=dusk", "the same in the dusk theme"),
    ("L02-vault", "focus=org", "the org island fills the free rectangle, others stepped back; the panel lists its notes"),
    ("L03-note", "note=org|projects/heron.md", "note plate: every line called out in two columns; the ledger in the panel"),
    ("L04-superseded", "note=org|projects/heron.md&line=$line:heron-launch-3",
     "the AI's inferred line ringed, arcs through the two lines it replaced, layers in the panel, threads to the Record"),
    ("L05-anchored", "note=team/platform|decisions/heron-cli.md&line=$line:cli-risk",
     "bracket corners; a dashed tie to command.go, changed since written; the chain, commit and head in the panel"),
    ("L06-search", "q=heron", "night; answers gold in four islands, the count of matching lines in gold words by each name, badges 1 to 9 that match the "
     "list; sealed islands unlit; the headline sentence and Where the answers live; gold cells on the Record"),
    ("L07-answer", "q=heron&hit=1", "the plate on answer 1's note with its line selected, the other answers still gold; "
     "Lines that match first in the panel; a breadcrumb four deep"),
    ("L08-beat1", "beat=1&at=7.4", "two panes, a lens chip in each; left, the line served to Amara's assistant still lit "
     "with its rank; right, the tie to the person it claimed to act for broken in red with the server's words"),
    ("L09-beat2", "beat=2&at=11.5", "the launch line marked in both panes; Dario's has a thread into team/platform, "
     "Elif's has that island sealed and no thread to it"),
    ("L10-beat3", "beat=3&at=11.6", "the risk line growing again with threads from what its writer had read, captioned "
     "as a replay; Amara's pane has a thread to her private estimate, Dario's has that island sealed"),
    ("L11-beat4", "beat=4&at=6.5", "one pane; the anchor tie orange and dashed to the cobra reef, changed since written; "
     "commits stacked at the file"),
    ("L12-compare", "lens=person:amara&lens2=person:elif", "the same islands in the same places in two panes; tags in words "
     "(only person:amara reads this, sealed to both); the sentence states both counts and how many vaults differ"),
    ("L12q-compare", "lens=person:amara&lens2=person:elif&q=heron", "one question answered for two readers, each pane "
     "lit with its own answers"),
    ("L13-stress", "stress=40&still=1", "the graph forty times over: 360 islands as a calm field, a name only where an "
     "island has clear sea beside it, no badges, no leaders"),
    ("L13b-stress400", "stress=400&still=1", "the graph four hundred times over: 3,600 islands drawn as an even texture, "
     "nothing named until the map is drawn in"),
    ("L13c-stress-in", "stress=40&focus=org~17", "one island of the forty-fold map drawn in: its folders named and counted, "
     "its notes titled, as on the plain map"),
]
# timed in real time after the shots (a virtual clock stops performance.now)
BENCH = {"larkspur": ["bench=1", "stress=40&bench=1"], "brain": ["bench=1"]}
BRAIN = [
    ("B01-home", "still=1", "every folder named with its counts, note titles, the Record with month ticks"),
    ("B01d-home", "still=1&theme=dusk", "the same in the dusk theme"),
    ("B02-folder", "focus=projects", "the folder outlined, others veiled; the folder card"),
    ("B03-note", "note=auto", "plate of the most important note, two columns of callouts, a page footer"),
    ("B04-line", "note=auto&line=auto", "line card with quotation and fields; threads to its sources on the Record"),
    ("B05-search", "q=plan", "gold glows across seven or more folders, the count of matching lines under each name, nine badges, the headline with "
     "its counts, bars that sum to the line count"),
    ("B06-answer", "q=plan&hit=1", "the plate on answer 1's note, its line selected; Lines that match first in the panel"),
    ("B07-record", "rail=open&still=1", "the Record at 240 px, one labelled row per folder of sources"),
    ("B08-flow", "replay=$replay&at=1.6", "arcs from the calling agent's harbour to its hits, the ask box mirroring the "
     "query, the ticker naming the tool and the counts"),
    ("B09-author", "still=1&color=author", "glyphs coloured per identity; the legend lists the identities"),
]
# the session --session-as records for $replay: a search inside one folder, then a read of its first hit
SESSION_CALLS = [{"tool": "search", "args": {"query": "plan", "limit": 14, "path": "projects"}},
                 {"tool": "read", "args": {"vault": {"$from": [0, "hits.0.loc.vault"]}, "note": {"$from": [0, "hits.0.loc.note"]}}}]


def real_title(chrome_args, url, prefix, seconds=40):
    """Open url in real time and return its title once it starts with prefix. A bench cannot
    run on Chrome's virtual clock, so this speaks just enough of the DevTools protocol over a
    websocket (standard library only) to read document.title."""
    import base64, socket, struct, urllib.request
    port = 9400 + os.getpid() % 400
    proc = subprocess.Popen(chrome_args + ["--remote-debugging-port=%d" % port, "--remote-allow-origins=*", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        ws_url = None
        for _ in range(100):
            try:
                tabs = json.load(urllib.request.urlopen("http://127.0.0.1:%d/json/list" % port, timeout=2))
                ws_url = next(t["webSocketDebuggerUrl"] for t in tabs if t.get("type") == "page")
                break
            except Exception:
                time.sleep(0.1)
        if not ws_url:
            return "(no DevTools page)"
        hostport, path = ws_url[5:].split("/", 1)
        s = socket.create_connection((hostport.split(":")[0], int(hostport.split(":")[1])), timeout=seconds)
        s.sendall(("GET /%s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                   "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n"
                   % (path, hostport, base64.b64encode(os.urandom(16)).decode())).encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += s.recv(4096)
        buf = buf.split(b"\r\n\r\n", 1)[1]

        def need(n):
            nonlocal buf
            while len(buf) < n:
                c = s.recv(1 << 16)
                if not c:
                    raise EOFError
                buf += c
            out, buf = buf[:n], buf[n:]
            return out

        def call(i, method, params):
            d = json.dumps({"id": i, "method": method, "params": params}).encode()
            mask = os.urandom(4)
            head = bytes([0x81, 0x80 | len(d)]) if len(d) < 126 else bytes([0x81, 0x80 | 126]) + struct.pack(">H", len(d))
            s.sendall(head + mask + bytes(b ^ mask[j % 4] for j, b in enumerate(d)))
            while True:
                data = b""
                while True:
                    b0, b1 = need(2)
                    ln = b1 & 0x7f
                    ln = struct.unpack(">H", need(2))[0] if ln == 126 else struct.unpack(">Q", need(8))[0] if ln == 127 else ln
                    data += need(ln)
                    if b0 & 0x80:
                        break
                m = json.loads(data.decode("utf-8", "replace"))
                if m.get("id") == i:
                    return m.get("result", {})

        call(1, "Page.navigate", {"url": url})
        t0, i, title = time.time(), 1, ""
        while time.time() - t0 < seconds:
            time.sleep(0.25)
            i += 1
            title = call(i, "Runtime.evaluate", {"expression": "document.title", "returnByValue": True}).get("result", {}).get("value", "")
            if title.startswith(prefix) or title.startswith("viz:error"):
                break
        return title or "(no title)"
    except Exception as e:           # a bench is a measurement, never a reason to fail the shots
        return "(bench failed: %s)" % e
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--root", default=os.path.join(REPO, "demo", ".root"))
    ap.add_argument("--set", choices=("larkspur", "brain"), default="larkspur")
    ap.add_argument("--lens")
    ap.add_argument("--only", help="comma-separated shot names or prefixes, e.g. L01,L03")
    ap.add_argument("--size", default="1600x1000")
    ap.add_argument("--suffix", default="", help="appended to each file name, e.g. -1280")
    ap.add_argument("--url", help="use this running server instead of starting one")
    ap.add_argument("--replay", help="for $replay: the id of a session recorded in the server's event folder")
    ap.add_argument("--session-as", help="for $replay: record a session as this identity first (not with --url)")
    ap.add_argument("--session-for", action="append", default=[], help="the identities --session-as acts for")
    ap.add_argument("--exograph", "--binary", dest="exograph", default=os.environ.get("EXOGRAPH_BINARY") or
                    os.path.join(REPO, "rattle", "rust", "target", "release", "exograph"))
    ap.add_argument("--chrome")
    ap.add_argument("--budget", type=int, default=6000, help="virtual milliseconds Chrome gives each page")
    a = ap.parse_args()
    out = os.path.abspath(a.out)
    src = os.path.abspath(a.root)
    if a.set == "brain" and (out + os.sep).startswith(REPO + os.sep):
        sys.exit("shots: pictures of a personal root must stay out of the repository; pass an --out outside %s" % REPO)
    chrome = find_chrome(a.chrome)
    if not chrome:
        sys.exit("shots: no Chrome found; pass --chrome")
    if not re.fullmatch(r"\d+x\d+", a.size):
        sys.exit("shots: --size is WIDTHxHEIGHT")
    os.makedirs(out, exist_ok=True)
    seeded = {}
    try:
        with open(os.path.join(src, "seeded.json"), encoding="utf-8") as f:
            seeded = json.load(f).get("lines", {})
    except (OSError, ValueError):
        pass
    shots = LARKSPUR if a.set == "larkspur" else BRAIN
    if a.only:
        want = [w.strip() for w in a.only.split(",") if w.strip()]
        shots = [s for s in shots if any(s[0] == w or s[0].startswith(w + "-") for w in want)]
    # the copy of a personal root stays beside its pictures, not in the system's temp folder
    tmp = tempfile.mkdtemp(prefix="exograph-viz-shots-", dir=out if a.set == "brain" else None)
    proc = None
    failed = 0
    try:
        if a.url:
            base = a.url.rstrip("/")
        else:
            if not os.path.isfile(os.path.join(src, "exograph.toml")):
                sys.exit("shots: %s is not a root; run demo/setup first" % src)
            root = os.path.join(tmp, "root")
            shutil.copytree(src, root, symlinks=True, ignore=shutil.ignore_patterns("viz"))
            port_file = os.path.join(tmp, "port")
            cmd = [sys.executable, os.path.join(HERE, "server.py"), "--root", root, "--exograph", a.exograph,
                   "--port", "0", "--port-file", port_file, "--events", os.path.join(tmp, "events")]
            if a.lens:
                cmd += ["--lens", a.lens]
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            t0 = time.time()
            while not (os.path.exists(port_file) and open(port_file).read().strip()):
                if proc.poll() is not None:
                    sys.exit("shots: the server stopped: %s" % proc.stderr.read()[-400:])
                if time.time() - t0 > 120:
                    sys.exit("shots: the server did not start within 120 s")
                time.sleep(0.05)
            base = "http://127.0.0.1:%d" % int(open(port_file).read())
            if a.session_as and not a.replay and any("$replay" in s[1] for s in shots):
                ev_dir = os.path.join(tmp, "events")
                had = set(os.listdir(ev_dir)) if os.path.isdir(ev_dir) else set()
                cmd = [sys.executable, os.path.join(HERE, "act.py"), "--root", root, "--exograph", a.exograph, "--events", ev_dir,
                       "--as", a.session_as, "--calls", json.dumps(SESSION_CALLS)]
                for f in a.session_for:
                    cmd += ["--for", f]
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
                new = sorted(set(os.listdir(ev_dir)) - had) if os.path.isdir(ev_dir) else []
                if r.returncode == 0 and new:
                    a.replay = new[0][:-len(".jsonl")]
                else:
                    print("shots: could not record a session as %s (exit %d)" % (a.session_as, r.returncode))
        w, h = a.size.split("x")
        common = [chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
                  "--window-size=%s,%s" % (w, h), "--virtual-time-budget=%d" % a.budget] + (["--no-sandbox"] if ON_CI else [])

        def url_of(query):
            def line(m):
                e = seeded.get(m.group(1))
                if not e:
                    raise KeyError(m.group(1))
                return e["line_id"]
            q = re.sub(r"\$line:([\w-]+)", line, query)
            if "$replay" in q:
                if not a.replay:
                    raise KeyError("session to replay (pass --session-as or --replay)")
                q = q.replace("$replay", a.replay)
            if a.lens and a.url:
                q += "&lens=" + urllib.parse.quote(a.lens, safe=":>/")
            return base + "/?" + q

        n = 0
        for name, query, must in shots:
            try:
                url = url_of(query)
            except KeyError as e:
                print("SKIP %s: no %s" % (name, e.args[0] if "replay" in str(e.args[0]) else "line %s in seeded.json" % e))
                continue
            png = os.path.join(out, name + a.suffix + ".png")
            if os.path.exists(png):
                os.remove(png)
            n += 1
            prof = os.path.join(tmp, "chrome-%d" % n)
            r = subprocess.run(common + ["--user-data-dir=" + prof, "--screenshot=" + png, url],
                               capture_output=True, text=True, timeout=180)
            shutil.rmtree(prof, ignore_errors=True)
            if os.path.isfile(png):
                print("%s  %s\n      %s" % (name + a.suffix, png, must))
            else:
                failed += 1
                print("FAIL %s: Chrome wrote no screenshot (exit %d)" % (name, r.returncode))
        prof = os.path.join(tmp, "chrome-check")
        r = subprocess.run(common + ["--user-data-dir=" + prof, "--dump-dom", url_of("check=1")],
                           capture_output=True, text=True, timeout=180)
        m = re.search(r"<title>([^<]*)</title>", r.stdout)
        title = m.group(1) if m else "(no title)"
        print("check: %s" % title)
        if not re.match(r"viz:ok .*outside=0 overlaps=0 unlabeled=0", title):
            failed += 1
        if not a.only:
            for q in BENCH[a.set]:
                prof = os.path.join(tmp, "chrome-bench")
                # (the window is 87 px taller than the page headless Chrome gives it)
                t = real_title([c for c in common if not c.startswith(("--virtual-time-budget", "--window-size"))]
                               + ["--window-size=%s,%d" % (w, int(h) + 87), "--user-data-dir=" + prof], url_of(q), "viz:bench")
                shutil.rmtree(prof, ignore_errors=True)
                print("bench ?%s: %s" % (q, t))
    finally:
        if proc:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
