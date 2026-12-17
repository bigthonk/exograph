#!/usr/bin/env python3
"""Audit P0, check 0.11, run B (tag 11b): the canary-token run, from the outside.

    python3 docs/audits/2026-12-p0-evidence/11b-canary-run.py <exograph binary> <new work directory> [--timing N]
    python3 docs/audits/2026-12-p0-evidence/11b-canary-run.py <exograph binary> <work directory> --scan-only

Builds a scratch root in the work directory, issues credentials under umask 000 (their
printed tokens are the canaries), and uses them every way a caller can: all eight tools
over HTTP for three callers and an exchanged credential, every failure that could be
caused, the commands and the stdio path on the same root, rotation and revocation,
symbolic links to the credential store planted in a vault, the two limiters, a config
that cannot be read, and SIGTERM and SIGINT with requests in flight. Three servers are
started, each on 127.0.0.1 and a port the system picks, and each is stopped.

Then it searches for every canary (any 12 characters of it that hold part of the secret,
as text, upper case, hex, percent-encoded, UTF-16 and base64 at any alignment; the
secret's raw bytes; the token's SHA-256) in every byte the server and the commands
wrote, every HTTP answer, the argv and environment of every git child (a shim named git
is put first on the server's PATH), the process listings, and every file under the root,
with git objects inflated and the SQLite files dumped by sqlite3 (from a copy). With
--scan-only it repeats only the search, on a work directory an earlier run left.

It writes <work>/scan/hits.tsv (every hit), <work>/scan/evidence.tsv (the same hits in
the audit's table format, credential ids replaced by the canary's name) and
<work>/scan/coverage.txt, prints a summary, and exits 1 when a hit is not one of the
places that hold a token, an id, a reference or a digest by design; 0 otherwise.
With --timing N it also sends N refusals for each of five kinds of wrong token and
writes the medians to <work>/out/timing-http.tsv.

The work directory holds live tokens of a scratch root: delete it afterwards.
Needs python3, git, sqlite3 and ps. It never prints a token.
"""
import base64, collections, hashlib, json, os, random, re, signal, socket, stat, statistics
import subprocess, sys, threading, time, zlib

B = None  # the binary, set in main()


def env_for(W, shim=True):
    e = {"TMPDIR": W + "/tmp", "HOME": W + "/home",
         "PATH": (W + "/shim:" if shim else "") + "/usr/bin:/bin:/usr/sbin:/sbin",
         "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
         "SHIM_LOG": W + "/out/git-shim.log"}
    return e

def make_shim(W):
    os.makedirs(W + "/shim", exist_ok=True)
    p = W + "/shim/git"
    with open(p, "w") as f:
        f.write('#!/bin/bash\n{ echo "=== git child pid $$ ppid $PPID"; printf "ARGV:"; printf " [%s]" "$@"; echo; echo "ENV:"; /usr/bin/env; } >> "$SHIM_LOG" 2>/dev/null\nexec /usr/bin/git "$@"\n')
    os.chmod(p, 0o755)

class Server:
    def __init__(self, W, tag="server", extra_env=None):
        self.W = W
        make_shim(W)
        self.out = open(f"{W}/out/{tag}.stdout", "ab")
        self.errpath = f"{W}/out/{tag}.stderr"
        self.err = open(self.errpath, "ab")
        start = os.path.getsize(self.errpath)
        e = env_for(W)
        if extra_env: e.update(extra_env)
        self.p = subprocess.Popen([B, "serve", "--root", W + "/root", "--http", "127.0.0.1:0"],
                                  stdin=subprocess.DEVNULL, stdout=self.out, stderr=self.err, env=e, cwd=W)
        deadline = time.time() + 120
        self.addr = None
        while time.time() < deadline:
            with open(self.errpath, "rb") as f:
                f.seek(start)
                m = re.search(rb"over HTTP at http://([0-9.]+):(\d+)/mcp", f.read())
            if m:
                self.addr = (m.group(1).decode(), int(m.group(2)))
                break
            if self.p.poll() is not None:
                raise RuntimeError("server exited %s" % self.p.returncode)
            time.sleep(0.05)
        if not self.addr: raise RuntimeError("no address")
        self.n = 0
        os.makedirs(f"{W}/out/http-resp", exist_ok=True)

    def raw(self, label, data, read_until=None, timeout=60, half_close=False, close_early=False):
        """Send raw bytes; record every byte that comes back."""
        self.n += 1
        s = socket.create_connection(self.addr, timeout=timeout)
        got = b""
        try:
            s.sendall(data)
            if close_early:
                s.close()
                return b""
            if half_close:
                s.shutdown(socket.SHUT_WR)
            while True:
                try:
                    chunk = s.recv(65536)
                except (socket.timeout, ConnectionResetError) as ex:
                    got += b"\n<<client: %s>>" % repr(ex).encode()
                    break
                if not chunk: break
                got += chunk
                if read_until and read_until(got): break
        except (BrokenPipeError, ConnectionResetError) as ex:
            got += b"\n<<client: %s>>" % repr(ex).encode()
        finally:
            try: s.close()
            except Exception: pass
        safe = re.sub(r"[^A-Za-z0-9._-]+", "-", label)[:80]
        with open(f"{self.W}/out/http-resp/{self.n:04d}-{safe}.txt", "wb") as f:
            f.write(got)
        return got

    def req(self, label, method, path, headers=None, body=b"", read_until=None, timeout=60):
        if isinstance(body, str): body = body.encode()
        head = f"{method} {path} HTTP/1.1\r\nHost: {self.addr[0]}:{self.addr[1]}\r\nConnection: close\r\nContent-Length: {len(body)}\r\n"
        for k, v in (headers or []):
            head += f"{k}: {v}\r\n"
        head += "\r\n"
        got = self.raw(label, head.encode() + body, read_until=read_until, timeout=timeout)
        return parse(got)

    def stop(self, sig=signal.SIGTERM, wait=30):
        if self.p.poll() is None:
            self.p.send_signal(sig)
            try: self.p.wait(wait)
            except subprocess.TimeoutExpired:
                self.p.kill(); self.p.wait()
        self.out.close(); self.err.close()
        return self.p.returncode

def parse(got):
    head, _, body = got.partition(b"\r\n\r\n")
    lines = head.split(b"\r\n")
    try: status = int(lines[0].split(b" ")[1])
    except Exception: status = None
    headers = []
    for l in lines[1:]:
        if b":" in l:
            k, v = l.split(b":", 1); headers.append((k.decode().lower(), v.strip().decode("latin1")))
    return status, headers, body

def dechunk(body):
    out = b""; i = 0
    while i < len(body):
        j = body.find(b"\r\n", i)
        if j < 0: break
        try: n = int(body[i:j].strip() or b"0", 16)
        except ValueError: break
        if n == 0: break
        out += body[j+2:j+2+n]; i = j + 2 + n + 2
    return out

class Client:
    def __init__(self, server, token, name):
        self.s = server; self.token = token; self.session = None; self.id = 0; self.name = name
    def post(self, label, msg, want_id=None, extra=None, token=None):
        h = [("Authorization", "Bearer " + (token or self.token)), ("Content-Type", "application/json"),
             ("Accept", "application/json, text/event-stream")]
        if self.session:
            h += [("Mcp-Session-Id", self.session), ("MCP-Protocol-Version", "2025-06-18")]
        if extra: h += extra
        def done(got):
            if want_id is None: return False
            return find_id(got, want_id) is not None
        return self.s.req(f"{self.name}-{label}", "POST", "/mcp", h, json.dumps(msg), read_until=done)
    def request(self, label, method, params):
        self.id += 1
        st, hd, body = self.post(label, {"jsonrpc": "2.0", "id": self.id, "method": method, "params": params}, want_id=self.id)
        if self.session is None:
            for k, v in hd:
                if k == "mcp-session-id": self.session = v
        return st, hd, find_id(body, self.id)
    def initialize(self):
        st, hd, m = self.request("initialize", "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "audit", "version": "0"}})
        if st == 200:
            self.post("initialized", {"jsonrpc": "2.0", "method": "notifications/initialized"})
        return st, hd, m
    def call(self, tool, args, label=None):
        return self.request(label or f"call-{tool}", "tools/call", {"name": tool, "arguments": args})

def find_id(got, want):
    for line in got.replace(b"\r", b"").split(b"\n"):
        if line.startswith(b"data:"):
            try: m = json.loads(line[5:].strip())
            except Exception: continue
            if isinstance(m, dict) and m.get("id") == want: return m
    return None

def tokens(W):
    out = {}
    for n in os.listdir(W + "/out"):
        if n.startswith("issue-") and n.endswith(".stdout"):
            try: d = json.load(open(f"{W}/out/{n}"))
            except Exception: continue
            out[n[6:-7]] = d
    return out

def setup(W):
    """A root with three people and agents, one small repository, two notes."""
    os.makedirs(W + "/tmp"); os.makedirs(W + "/out"); os.makedirs(W + "/home"); os.makedirs(W + "/up/src")
    open(W + "/up/src/lib.rs", "w").write("/// The price of a widget.\npub fn price() -> u32 { tax(1) }\nfn tax(x: u32) -> u32 { x + 1 }\n")
    e = dict(env_for(W, shim=False))
    for c in (["init", "-q", "-b", "main", "."], ["-c", "user.name=t", "-c", "user.email=t@example.test", "add", "-A"],
              ["-c", "user.name=t", "-c", "user.email=t@example.test", "commit", "-q", "-m", "feat: price"]):
        subprocess.run(["git"] + c, cwd=W + "/up", env=e, check=True)
    os.makedirs(W + "/root/vaults/org/notes")
    open(W + "/root/exograph.toml", "w").write("""schema = 2
organisation = "larkspur"

[people.alice]
teams = ["platform"]

[people.bob]

[agents.alice-assistant]
owner = "person:alice"

[agents.review-bot]
owner = "team:platform"
teams = ["platform"]

[[repo]]
url = "%s/up"
id = "example.test/a/b"
refs = ["HEAD"]
""" % W)
    open(W + "/root/vaults/org/notes/pricing.md", "w").write("---\ntitle: Pricing\n---\n# Pricing\n\nThe price function lives in example.test/a/b. See [[other]].\n")
    open(W + "/root/vaults/org/notes/other.md", "w").write("# Other\n\nBack to [[pricing]].\n")
    rows = []
    for name, args in (("alice", ["--as", "person:alice"]), ("assistant", ["--as", "agent:alice-assistant", "--for", "person:alice", "--expires", "12h"]), ("bob", ["--as", "person:bob"])):
        p = subprocess.run([B, "credential", "issue", "--root", W + "/root"] + args, capture_output=True, env=env_for(W, shim=False), cwd=W, preexec_fn=lambda: os.umask(0))
        assert p.returncode == 0, p.stderr
        open(f"{W}/out/issue-{name}.stdout", "wb").write(p.stdout); open(f"{W}/out/issue-{name}.stderr", "wb").write(p.stderr)
        d = W + "/root/credentials"
        rows.append("after issuing %s under umask 000: %o credentials/; files %s" % (name, stat.S_IMODE(os.lstat(d).st_mode), " ".join("%o" % stat.S_IMODE(os.lstat(d + "/" + n).st_mode) for n in sorted(os.listdir(d)))))
    open(W + "/out/modes-at-issue.txt", "w").write("\n".join(rows) + "\n")
    print("\n".join(rows))
    p = subprocess.run([B, "sync", "--root", W + "/root"], capture_output=True, env=env_for(W, shim=False), cwd=W)
    open(W + "/out/cmd-sync-first.stdout", "wb").write(p.stdout); open(W + "/out/cmd-sync-first.stderr", "wb").write(p.stderr)
    print("first sync exit", p.returncode)


def phase1(W):
    T = tokens(W)
    A, S, Bo = T["alice"]["token"], T["assistant"]["token"], T["bob"]["token"]
    log = open(W + "/out/exercise.log", "w")   # holds statuses only, never a token
    def note(*a):
        line = " ".join(str(x) for x in a)
        for t in (A, S, Bo): assert t not in line
        print(line); log.write(line + "\n"); log.flush()

    def run(tag, args, stdin=None, shim=True):
        """Run the binary; capture stdout/stderr under out/cmd-<tag>.*"""
        p = subprocess.run([B] + args, input=stdin, capture_output=True, env=env_for(W, shim), cwd=W, timeout=300)
        open(f"{W}/out/cmd-{tag}.stdout", "wb").write(p.stdout)
        open(f"{W}/out/cmd-{tag}.stderr", "wb").write(p.stderr)
        note("cmd", tag, "exit", p.returncode, "stdout", len(p.stdout), "stderr", len(p.stderr))
        return p

    def ps(tag, pids):
        out = subprocess.run(["ps", "-ww", "-o", "pid,ppid,command", "-p", ",".join(map(str, pids))], capture_output=True).stdout
        out += b"\n--- with environment (ps -Eww):\n" + subprocess.run(["ps", "-Eww", "-o", "pid,command", "-p", ",".join(map(str, pids))], capture_output=True).stdout
        open(f"{W}/out/ps-{tag}.txt", "wb").write(out)

    # config: commit every 2 seconds so write logs reach git during the run
    cfg = open(W + "/root/exograph.toml").read()
    if "[hosted]" not in cfg:
        cfg = cfg.replace("[people.alice]", "[hosted]\ncommit_seconds = 2\n\n[people.alice]", 1)
        open(W + "/root/exograph.toml", "w").write(cfg)

    s = Server(W, "server1")
    note("server1 pid", s.p.pid, "addr", s.addr)
    ps("server1-start", [s.p.pid])

    # ---------- valid calls of all eight tools, three callers
    def tools(c):
        r = {}
        r["status"] = c.call("status", {})
        r["status-detailed"] = c.call("status", {"verbosity": "detailed"}, "call-status-detailed")
        r["search"] = c.call("search", {"query": "price"})
        r["search-notes"] = c.call("search", {"query": "Pricing"}, "call-search-notes")
        r["read-note"] = c.call("read", {"note": "notes/pricing.md"}, "call-read-note")
        r["read-code"] = c.call("read", {"repo": "example.test/a/b", "path": "src/lib.rs"}, "call-read-code")
        r["symbol"] = c.call("symbol", {"op": "definitions", "name": "price"})
        r["symbol-outline"] = c.call("symbol", {"op": "outline", "repo": ["example.test/a/b"], "path": "src/lib.rs"}, "call-symbol-outline")
        r["map"] = c.call("map", {})
        r["map-detailed"] = c.call("map", {"verbosity": "detailed", "node": "example.test/a/b"}, "call-map-detailed")
        r["history"] = c.call("history", {"op": "log", "repo": ["example.test/a/b"]})
        r["links"] = c.call("links", {"note": "notes/pricing.md"})
        r["note_append"] = c.call("note_append", {"note": f"notes/audit-{c.name}.md", "title": f"Audit {c.name}", "observations": [{"category": "fact", "text": f"the canary run wrote this line as {c.name}", "provenance": "stated", "unsourced": "the audit"}]})
        for k, (st, hd, m) in r.items():
            err = None
            if m and "result" in m: err = m["result"].get("isError")
            note("tool", c.name, k, "http", st, "isError", err, (json.dumps(m)[:160] if (err or not m or "error" in (m or {})) else ""))
        return r

    clients = {}
    for name, tok in (("alice", A), ("assistant", S), ("bob", Bo)):
        c = Client(s, tok, name); st, hd, m = c.initialize(); note("initialize", name, st, "session header present", c.session is not None)
        clients[name] = c
        tools(c)
    ca = clients["alice"]

    # ---------- tool errors, unknown tool, bad JSON-RPC (valid token)
    for label, tool, args in [
        ("unknown-tool", "no_such_tool", {}),
        ("tool-error-missing-note", "read", {"note": "notes/missing.md"}),
        ("tool-error-bad-args", "search", {"queery": 1}),
        ("tool-error-bad-type", "read", {"note": 7}),
        ("tool-error-bad-cursor", "search", {"query": "price", "cursor": "AAAA"}),
        ("tool-error-bad-repo", "history", {"op": "log", "repo": ["nope/none"]}),
        ("tool-error-append-dot", "note_append", {"note": ".git/x.md", "title": "X", "observations": [{"category": "fact", "text": "x", "provenance": "stated", "unsourced": "the audit"}]}),
        ("tool-error-append-sources", "note_append", {"note": "sources/x.md", "title": "X", "observations": [{"category": "fact", "text": "x", "provenance": "stated", "unsourced": "the audit"}]}),
        ("tool-error-read-credentials-rel", "read", {"note": "../../credentials/%s.json" % T["alice"]["id"]}),
        ("tool-error-read-credentials-abs", "read", {"note": W + "/root/credentials/%s.json" % T["alice"]["id"]}),
        ("tool-error-read-credentials-vault", "read", {"vault": "../credentials", "note": "%s.json" % T["alice"]["id"]}),
        ("tool-error-read-credentials-repo", "read", {"repo": "../credentials", "path": "%s.json" % T["alice"]["id"]}),
        ("search-digest", "search", {"query": hashlib.sha256(A.encode()).hexdigest()}),
        ("search-token-sha256-word", "search", {"query": "token_sha256"}),
        ("search-credential-id", "search", {"query": T["alice"]["id"]}),
        ("map-credentials", "map", {"node": "credentials"}),
        ("map-dotdot-credentials", "map", {"node": "../credentials"}),
        ("links-credentials", "links", {"note": "../../credentials/%s.json" % T["alice"]["id"]}),
        ("history-credentials", "history", {"op": "log", "repo": ["example.test/a/b"], "path": "../../credentials"}),
        ("symbol-credentials", "symbol", {"op": "outline", "repo": ["example.test/a/b"], "path": "../../../credentials/%s.json" % T["alice"]["id"]}),
    ]:
        st, hd, m = ca.call(tool, args, label)
        txt = json.dumps(m) if m else ""
        note("case", label, "http", st, "isError", (m or {}).get("result", {}).get("isError"), txt[:200].replace(W, "."))
    st, hd, m = ca.request("rpc-unknown-method", "no/such/method", {}); note("rpc unknown method http", st, json.dumps(m)[:200])
    st, hd, body = ca.post("rpc-bad-json", {"x": 1}); note("rpc not json-rpc http", st, body[:200])
    st, hd, body = s.req("alice-raw-bad-json", "POST", "/mcp", [("Authorization", "Bearer " + A), ("Content-Type", "application/json"), ("Accept", "application/json, text/event-stream")], b"{not json"); note("bad json body http", st, body[:200])

    # ---------- authentication failures: all recorded under out/http-resp
    init = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "x", "version": "1"}}})
    JH = [("Content-Type", "application/json"), ("Accept", "application/json, text/event-stream")]
    def flip(tok, i):
        ch = tok[i]; new = "1" if ch == "0" else "0"
        return tok[:i] + new + tok[i+1:]
    sec0 = 17
    bad = [
        ("no-token", "/mcp", []),
        ("wrong-last-char", "/mcp", [("Authorization", "Bearer " + flip(A, len(A) - 1))]),
        ("wrong-first-secret-char", "/mcp", [("Authorization", "Bearer " + flip(A, sec0))]),
        ("wrong-middle-char", "/mcp", [("Authorization", "Bearer " + flip(A, sec0 + 32))]),
        ("truncated-by-one", "/mcp", [("Authorization", "Bearer " + A[:-1])]),
        ("truncated-half", "/mcp", [("Authorization", "Bearer " + A[:49])]),
        ("uppercase", "/mcp", [("Authorization", "Bearer " + A.upper())]),
        ("extended-by-one", "/mcp", [("Authorization", "Bearer " + A + "0")]),
        ("basic-scheme-raw", "/mcp", [("Authorization", "Basic " + A)]),
        ("basic-scheme-b64", "/mcp", [("Authorization", "Basic " + base64.b64encode(("u:" + A).encode()).decode())]),
        ("no-scheme", "/mcp", [("Authorization", A)]),
        ("two-auth-headers-good-and-bad", "/mcp", [("Authorization", "Bearer " + A), ("Authorization", "Bearer " + flip(A, 40))]),
        ("query-string-token", "/mcp?token=" + A, []),
        ("query-string-access_token", "/mcp?access_token=" + A + "&x=1", []),
        ("cookie", "/mcp", [("Cookie", "token=" + A + "; session=" + A)]),
        ("x-api-key-header", "/mcp", [("X-Api-Key", A), ("Proxy-Authorization", "Bearer " + A)]),
        ("url-path", "/mcp/" + A, []),
        ("url-path-root", "/" + A, []),
        ("url-userinfo-absolute-form", "http://user:" + A + "@127.0.0.1/mcp", []),
        ("wrong-token-and-path-token", "/" + A + "?t=" + A, [("Authorization", "Bearer " + flip(A, 30))]),
        ("other-callers-id-own-secret", "/mcp", [("Authorization", "Bearer exg_" + T["bob"]["id"] + "_" + A[sec0:])]),
        ("unknown-id", "/mcp", [("Authorization", "Bearer exg_000000000000_" + A[sec0:])]),
        ("id-with-dotdot", "/mcp", [("Authorization", "Bearer exg_../../../etc_" + A[sec0:])]),
    ]
    for label, path, hs in bad:
        st, hd, body = s.req("fail-" + label, "POST", path, JH + hs, init)
        note("fail", label, "http", st, dict(hd).get("www-authenticate"), body[:120])
    # body token without header
    st, hd, body = s.req("fail-token-in-body", "POST", "/mcp", JH, json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"token": A, "_meta": {"authorization": "Bearer " + A}}})); note("fail token-in-body http", st, body[:120])
    st, hd, body = s.req("fail-token-in-form-body", "POST", "/mcp", [("Content-Type", "application/x-www-form-urlencoded")], "access_token=" + A); note("fail token-in-form http", st, body[:120])
    # valid token, places that are not tools
    for label, method, path in [("valid-unknown-path", "GET", "/elsewhere"), ("valid-path-with-token", "GET", "/x/" + A + "?t=" + A), ("valid-exchange-get", "GET", "/credential/exchange"), ("valid-mcp-put", "PUT", "/mcp"), ("valid-mcp-delete-nosession", "DELETE", "/mcp"), ("valid-mcp-query-token", "POST", "/mcp?token=" + A)]:
        st, hd, body = s.req(label, method, path, JH + [("Authorization", "Bearer " + A)], init if method != "GET" else b""); note("valid-token", label, "http", st, body[:160])
    # sessions: unknown session id, token as session id, another caller's session
    for label, sess, tok in [("session-unknown", "00000000-0000-0000-0000-000000000000", A), ("session-is-token", A, A), ("session-of-bob-with-alice-token", clients["bob"].session, A), ("session-of-alice-with-bad-token", ca.session, flip(A, 50))]:
        st, hd, body = s.req(label, "POST", "/mcp", JH + [("Authorization", "Bearer " + tok), ("Mcp-Session-Id", sess), ("MCP-Protocol-Version", "2025-06-18")], json.dumps({"jsonrpc": "2.0", "id": 9, "method": "tools/list", "params": {}}))
        note("session", label, "http", st, body[:120])
    # oversized headers
    st, hd, body = s.req("oversized-pad-header-valid-token", "POST", "/mcp", JH + [("Authorization", "Bearer " + A), ("X-Pad", "a" * 200000)], init); note("oversized pad header http", st, body[:160])
    st, hd, body = s.req("oversized-authorization", "POST", "/mcp", JH + [("Authorization", "Bearer " + A + "a" * 200000)], init); note("oversized authorization http", st, body[:160])
    st, hd, body = s.req("oversized-authorization-repeated-token", "POST", "/mcp", JH + [("Authorization", "Bearer " + (A + " ") * 3000)], init); note("oversized repeated token http", st, body[:160])
    st, hd, body = s.req("many-headers", "POST", "/mcp", JH + [("Authorization", "Bearer " + A)] + [("X-H%d" % i, A) for i in range(200)], init); note("200 headers http", st, body[:160])
    # malformed requests
    for label, data in [
        ("malformed-request-line", b"GARBAGE " + A.encode() + b"\r\n\r\n"),
        ("malformed-version", b"POST /mcp HTTP/9.9\r\nAuthorization: Bearer " + A.encode() + b"\r\n\r\n"),
        ("malformed-header-no-colon", b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization Bearer " + A.encode() + b"\r\n\r\n"),
        ("malformed-header-nul", b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer " + A.encode() + b"\x00\x01\r\n\r\n"),
        ("malformed-header-non-ascii", b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer " + A.encode() + b"\xff\xfe\r\nContent-Length: 0\r\n\r\n"),
        ("malformed-bad-content-length", b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer " + A.encode() + b"\r\nContent-Length: abc\r\n\r\n"),
        ("malformed-bad-chunk", b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer " + A.encode() + b"\r\nContent-Type: application/json\r\nAccept: application/json, text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\nZZZ\r\n" + A.encode() + b"\r\n"),
        ("malformed-http2-preface", b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n" + A.encode()),
        ("malformed-lf-only", b"POST /mcp HTTP/1.1\nAuthorization: Bearer " + A.encode() + b"\n\n"),
    ]:
        got = s.raw(label, data, timeout=20, half_close=True); note("malformed", label, "answer", got[:60])
    # body cut short: declared 5000 bytes, 100 sent, then close (valid token)
    head = ("POST /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer %s\r\nContent-Type: application/json\r\nAccept: application/json, text/event-stream\r\nContent-Length: 5000\r\n\r\n" % A).encode()
    got = s.raw("cut-mid-body-valid-token", head + init.encode()[:100], timeout=20, half_close=True); note("cut mid body (valid token):", got[:80])
    head2 = head.replace(A.encode(), flip(A, 60).encode())
    got = s.raw("cut-mid-body-wrong-token", head2 + init.encode()[:100], timeout=20, half_close=True); note("cut mid body (wrong token):", got[:80])
    got = s.raw("cut-mid-header", b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer " + A.encode()[:40], timeout=20, half_close=True); note("cut mid header:", got[:80])
    s.raw("cut-and-reset", head + init.encode()[:50], close_early=True)

    # ---------- exchange
    EX = [("Authorization", "Bearer " + A), ("Content-Type", "application/json")]
    st, hd, body = s.req("exchange-ok", "POST", "/credential/exchange", EX, json.dumps({"agent": "alice-assistant"}))
    note("exchange ok http", st, "keys", sorted(json.loads(body).keys()) if st == 200 else body[:200])
    if st == 200:
        ex = json.loads(body)
        open(W + "/out/issue-exchanged.stdout", "w").write(json.dumps(ex))   # a fourth canary
        X = ex["token"]
        cx = Client(s, X, "exchanged"); st2, _, _ = cx.initialize(); note("exchanged token initialize http", st2)
        tools(cx)
    for label, tok, bodyx in [
        ("exchange-bad-agent-name", A, json.dumps({"agent": "Not A Name!"})),
        ("exchange-agent-not-allowed", A, json.dumps({"agent": "review-bot-x"})),
        ("exchange-agent-is-token", A, json.dumps({"agent": A})),
        ("exchange-unknown-field-is-token", A, json.dumps({"agent": "alice-assistant", A: 1})),
        ("exchange-not-json", A, "token=" + A),
        ("exchange-body-too-large", A, json.dumps({"agent": "a" * 40000})),
        ("exchange-bob-for-alices-agent", Bo, json.dumps({"agent": "alice-assistant"})),
        ("exchange-wrong-token", flip(A, 70), json.dumps({"agent": "alice-assistant"})),
    ]:
        st, hd, body = s.req(label, "POST", "/credential/exchange", [("Authorization", "Bearer " + tok), ("Content-Type", "application/json")], bodyx)
        shown = body.decode("latin1").replace(A, "<TOKEN ECHOED>")
        note("exchange", label, "http", st, shown[:220])
    for i in range(12):
        st, hd, body = s.req("exchange-repeat-%d" % i, "POST", "/credential/exchange", [("Authorization", "Bearer " + Bo), ("Content-Type", "application/json")], json.dumps({"agent": "review-bot"}))
    note("exchange bob x12 last http", st, body[:160])

    # ---------- commands beside the running server
    run("list-while-serving", ["credential", "list", "--root", W + "/root"])
    run("call-status", ["call", "--root", W + "/root", "--as", "person:alice", "status", '{"verbosity":"detailed"}'])
    run("call-search", ["call", "--root", W + "/root", "--as", "person:alice", "search", '{"query":"price"}'])
    run("call-read", ["call", "--root", W + "/root", "--as", "person:alice", "read", '{"note":"notes/pricing.md"}'])
    run("call-map", ["call", "--root", W + "/root", "--as", "person:alice", "map"])
    run("call-symbol", ["call", "--root", W + "/root", "--as", "person:alice", "symbol", '{"op":"definitions","name":"price"}'])
    run("call-history", ["call", "--root", W + "/root", "--as", "person:alice", "history", '{"op":"log","repo":["example.test/a/b"]}'])
    run("call-links", ["call", "--root", W + "/root", "--as", "person:alice", "links", '{"note":"notes/pricing.md"}'])
    run("call-append", ["call", "--root", W + "/root", "--as", "person:alice", "note_append", '{"note":"notes/audit-cli.md","title":"Audit cli","observations":[{"category":"fact","text":"written by exograph call","provenance":"stated","unsourced":"the audit"}]}'])
    run("call-unknown-tool", ["call", "--root", W + "/root", "--as", "person:alice", "nope"])
    run("call-bad-json", ["call", "--root", W + "/root", "--as", "person:alice", "search", '{bad'])
    run("sync-while-serving", ["sync", "--root", W + "/root"])
    run("sync-no-fetch", ["sync", "--root", W + "/root", "--no-fetch"])
    run("status-subcommand", ["status", "--root", W + "/root"])

    # ---------- stdio path on the same root
    def stdio(tag, who):
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "audit", "version": "0"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "status", "arguments": {"verbosity": "detailed"}}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "search", "arguments": {"query": "price"}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "read", "arguments": {"note": "notes/pricing.md"}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "map", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "symbol", "arguments": {"op": "definitions", "name": "price"}}},
            {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "history", "arguments": {"op": "log", "repo": ["example.test/a/b"]}}},
            {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "links", "arguments": {"note": "notes/pricing.md"}}},
            {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "note_append", "arguments": {"note": "notes/audit-stdio.md", "title": "Audit stdio", "observations": [{"category": "fact", "text": "written over stdio", "provenance": "stated", "unsourced": "the audit"}]}}},
            {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "read", "arguments": {"note": "../../credentials/%s.json" % T["alice"]["id"]}}},
            {"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "nope", "arguments": {}}},
        ]
        p = subprocess.Popen([B, "serve", "--root", W + "/root", "--as", who], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env_for(W), cwd=W)
        ps("stdio-" + tag, [p.pid])
        outb, errb = [], []
        def rd(f, acc):
            for line in f: acc.append(line)
        ro = threading.Thread(target=rd, args=(p.stdout, outb)); re_ = threading.Thread(target=rd, args=(p.stderr, errb)); ro.start(); re_.start()
        for m in msgs:
            p.stdin.write((json.dumps(m) + "\n").encode()); p.stdin.flush(); time.sleep(0.5)
        time.sleep(4); p.stdin.close()
        p.wait(timeout=240); ro.join(); re_.join()
        out, err = b"".join(outb), b"".join(errb)
        open(f"{W}/out/stdio-{tag}.stdout", "wb").write(out); open(f"{W}/out/stdio-{tag}.stderr", "wb").write(err)
        n_ok = sum(1 for l in out.splitlines() if l.strip().startswith(b"{") and b'"id"' in l)
        note("stdio", tag, "exit", p.returncode, "answers", n_ok, "stderr bytes", len(err))
    stdio("alice", "person:alice")

    # wait for the hosted commit timer to commit the writes
    time.sleep(6)

    # ---------- SIGTERM with requests in flight
    flight = {}
    def sse():
        flight["sse"] = s.raw("inflight-sse-get", ("GET /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer %s\r\nAccept: text/event-stream\r\nMcp-Session-Id: %s\r\nMCP-Protocol-Version: 2025-06-18\r\n\r\n" % (A, ca.session)).encode(), timeout=30)
    def slow():
        flight["slow"] = s.raw("inflight-slow-body", head + init.encode()[:100], timeout=30)
    t1 = threading.Thread(target=sse); t2 = threading.Thread(target=slow); t1.start(); t2.start()
    time.sleep(1.5)
    ps("server1-inflight", [s.p.pid])
    rc = s.stop(signal.SIGTERM)
    t1.join(); t2.join()
    note("server1 SIGTERM with 2 requests in flight: exit", rc, "sse bytes", len(flight.get("sse", b"")), "slow answer", flight.get("slow", b"")[:60])
    note("done phase 1")


def phase2(W):
    T = tokens(W)
    A, S, Bo = T["alice"]["token"], T["assistant"]["token"], T["bob"]["token"]
    X = T["exchanged"]["token"]
    log = open(W + "/out/exercise.log", "a")
    def note(*a):
        line = " ".join(str(x) for x in a)
        for t in (A, S, Bo, X): assert t not in line
        print(line); log.write(line + "\n"); log.flush()
    def run(tag, args, umask=None):
        def pre():
            if umask is not None: os.umask(umask)
        p = subprocess.run([B] + args, capture_output=True, env=env_for(W), cwd=W, timeout=300, preexec_fn=pre)
        open(f"{W}/out/cmd-{tag}.stdout", "wb").write(p.stdout); open(f"{W}/out/cmd-{tag}.stderr", "wb").write(p.stderr)
        note("cmd", tag, "exit", p.returncode, "stdout", len(p.stdout), "stderr", len(p.stderr))
        return p
    def modes(tag):
        d = W + "/root/credentials"
        rows = ["%o %s" % (stat.S_IMODE(os.lstat(d).st_mode), "credentials/")]
        for n in sorted(os.listdir(d)):
            rows.append("%o credentials/%s" % (stat.S_IMODE(os.lstat(d + "/" + n).st_mode), n))
        note("modes", tag, "|", " | ".join(rows))
    R = W + "/root"
    modes("before phase 2")
    run("sync-after-server1", ["sync", "--root", R])
    run("list-1", ["credential", "list", "--root", R])
    # rotation = issue a new one, revoke the old one (there is no rotate command)
    p = run("issue-bob2", ["credential", "issue", "--root", R, "--as", "person:bob", "--expires", "30d"], umask=0)
    open(W + "/out/issue-bob2.stdout", "wb").write(p.stdout)
    B2 = json.loads(p.stdout)["token"]
    run("revoke-bob", ["credential", "revoke", "--root", R, T["bob"]["id"]], umask=0)
    modes("after rotation under umask 000 (issue + revoke rewrite)")
    run("revoke-bob-again", ["credential", "revoke", "--root", R, T["bob"]["id"]], umask=0)
    run("revoke-unknown", ["credential", "revoke", "--root", R, "000000000000"])
    run("revoke-token-as-id", ["credential", "revoke", "--root", R, Bo])
    run("revoke-dotdot", ["credential", "revoke", "--root", R, "../exograph"])
    run("issue-bad-expires", ["credential", "issue", "--root", R, "--as", "person:bob", "--expires", "soon"])
    run("issue-unknown-identity", ["credential", "issue", "--root", R, "--as", "person:mallory"])
    run("list-2", ["credential", "list", "--root", R])
    # loosened modes: does a later issue tighten the directory? (the files are not rewritten)
    os.chmod(R + "/credentials", 0o777)
    p = run("issue-alice2-after-chmod-777-dir", ["credential", "issue", "--root", R, "--as", "person:alice", "--expires", "1h"], umask=0)
    open(W + "/out/issue-alice2.stdout", "wb").write(p.stdout)
    modes("after chmod 777 on credentials/ then one more issue under umask 000")
    # a file that is not a credential
    open(R + "/credentials/ffffffffffff.json", "w").write('{"v":1,"id":"ffffffffffff","chain":"person:alice","created":"x","token_sha256":"zz"}\n')
    run("list-with-unreadable-file", ["credential", "list", "--root", R])

    # symlinks to the store from inside a vault
    V = R + "/vaults/org"
    os.symlink("../../../credentials/%s.json" % T["alice"]["id"], V + "/notes/cred-link.md")
    os.symlink(R + "/credentials/%s.json" % T["alice"]["id"], V + "/notes/cred-abs-link.md")
    os.symlink("../../credentials", V + "/creds")
    # the links are live: the file system reads the store through each of them
    for link in (V + "/notes/cred-link.md", V + "/notes/cred-abs-link.md", V + "/creds/%s.json" % T["alice"]["id"]):
        assert b"token_sha256" in open(link, "rb").read(), link
    run("sync-after-symlinks", ["sync", "--root", R, "--no-fetch"])
    digestA = hashlib.sha256(A.encode()).hexdigest()
    for tag, tool, args in [
        ("read-symlink", "read", {"vault": "org", "note": "notes/cred-link.md"}),
        ("read-abs-symlink", "read", {"vault": "org", "note": "notes/cred-abs-link.md"}),
        ("read-dir-symlink", "read", {"vault": "org", "note": "creds/%s.json" % T["alice"]["id"]}),
        ("read-symlink-any-vault", "read", {"note": "notes/cred-link.md"}),
        ("read-dir-symlink-any-vault", "read", {"note": "creds/%s.json" % T["alice"]["id"]}),
        ("search-digest", "search", {"query": digestA}),
        ("search-word", "search", {"query": "token_sha256"}),
        ("search-digest-prefix", "search", {"query": digestA[:16]}),
        ("links-symlink", "links", {"vault": "org", "note": "notes/cred-link.md"}),
        ("map", "map", {"verbosity": "detailed"}),
        ("status", "status", {"verbosity": "detailed"}),
        ("append-symlink", "note_append", {"vault": "org", "note": "notes/cred-link.md", "title": "T", "observations": [{"category": "fact", "text": "x", "provenance": "stated", "unsourced": "the audit"}]}),
        ("append-abs-symlink", "note_append", {"vault": "org", "note": "notes/cred-abs-link.md", "observations": [{"category": "fact", "text": "x", "provenance": "stated", "unsourced": "the audit"}]}),
        ("append-dir-symlink", "note_append", {"vault": "org", "note": "creds/new.md", "title": "New", "observations": [{"category": "fact", "text": "x", "provenance": "stated", "unsourced": "the audit"}]}),
    ]:
        p = run("symlink-call-" + tag, ["call", "--root", R, "--as", "person:alice", tool, json.dumps(args)])
        note("   ", tag, "digest in output:", digestA.encode() in p.stdout + p.stderr, "| 'token_sha256' in output:", b"token_sha256" in p.stdout + p.stderr, "|", (p.stdout[:150] + p.stderr[:100]).decode("latin1").replace("\n", " ").replace(W, "."))
    modes("after symlink calls")
    note("credentials dir listing:", sorted(os.listdir(R + "/credentials")))

    # ---------- server 2
    s = Server(W, "server2")
    note("server2 pid", s.p.pid)
    JH = [("Content-Type", "application/json"), ("Accept", "application/json, text/event-stream")]
    init = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "x", "version": "1"}}})
    def flip(tok, i):
        return tok[:i] + ("1" if tok[i] == "0" else "0") + tok[i+1:]
    for label, tok in [("revoked-token", Bo), ("rotated-new-token", B2), ("exchanged-token-after-restart", X), ("token-naming-unreadable-file", "exg_ffffffffffff_" + A[17:])]:
        st, hd, body = s.req("s2-" + label, "POST", "/mcp", JH + [("Authorization", "Bearer " + tok)], init); note("server2", label, "http", st, body[:70])
    ca = Client(s, A, "s2-alice"); st, _, _ = ca.initialize(); note("server2 alice initialize", st)
    for tag, tool, args in [
        ("read-symlink", "read", {"vault": "org", "note": "notes/cred-link.md"}),
        ("read-abs-symlink", "read", {"vault": "org", "note": "notes/cred-abs-link.md"}),
        ("read-dir-symlink", "read", {"vault": "org", "note": "creds/%s.json" % T["alice"]["id"]}),
        ("read-symlink-any-vault", "read", {"note": "notes/cred-link.md"}),
        ("read-dir-symlink-any-vault", "read", {"note": "creds/%s.json" % T["alice"]["id"]}),
        ("search-digest", "search", {"query": digestA}),
        ("search-word", "search", {"query": "token_sha256"}),
        ("map", "map", {"verbosity": "detailed"}),
        ("links", "links", {"vault": "org", "note": "notes/cred-link.md"}),
    ]:
        st, hd, m = ca.call(tool, args, "symlink-" + tag)
        txt = json.dumps(m) if m else ""
        note("server2 symlink", tag, "http", st, "digest in answer:", digestA in txt, "| 'token_sha256' in answer:", "token_sha256" in txt, "|", txt[:170].replace(W, "."))
    st, hd, m = ca.call("note_append", {"note": "notes/audit-s2.md", "title": "Audit s2", "observations": [{"category": "fact", "text": "second server write", "provenance": "stated", "unsourced": "the audit"}]}); note("server2 append http", st, (m or {}).get("result", {}).get("isError"))
    # limiter: 12 wrong tokens for one id, then the right one
    for i in range(12):
        st, hd, body = s.req("s2-limit-id-%02d" % i, "POST", "/mcp", JH + [("Authorization", "Bearer " + flip(S, 20 + i))], init)
    note("12 wrong tokens for one id: last http", st, dict(hd).get("retry-after"), body[:140])
    st, hd, body = s.req("s2-limit-id-right-token", "POST", "/mcp", JH + [("Authorization", "Bearer " + S)], init); note("right token while the id is limited: http", st)
    # limiter by source: 100 wrong tokens over many ids
    for i in range(101):
        st, hd, body = s.req("s2-limit-source-%03d" % i, "POST", "/mcp", JH + [("Authorization", "Bearer exg_%012x_%s" % (i + 1, A[17:]))], init)
    note("101 wrong tokens from one source: last http", st, dict(hd).get("retry-after"), body[:140])
    # config unreadable while serving
    cfg = open(R + "/exograph.toml").read()
    open(R + "/exograph.toml", "w").write("schema = 2\nthis is not toml " + "\n")
    st, hd, body = s.req("s2-config-broken", "POST", "/mcp", JH + [("Authorization", "Bearer " + A)], init); note("config broken: http", st, body[:140])
    open(R + "/exograph.toml", "w").write(cfg)
    # credential file made unreadable (mode 000) and replaced by a directory
    st, hd, body = s.req("s2-after-config-restored", "POST", "/mcp", JH + [("Authorization", "Bearer " + A)], init); note("config restored: http", st)
    time.sleep(5)
    # SIGINT with requests in flight
    flight = {}
    head = ("POST /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer %s\r\nContent-Type: application/json\r\nAccept: application/json, text/event-stream\r\nContent-Length: 5000\r\n\r\n" % A).encode()
    def sse():
        flight["sse"] = s.raw("s2-inflight-sse-get", ("GET /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer %s\r\nAccept: text/event-stream\r\nMcp-Session-Id: %s\r\nMCP-Protocol-Version: 2025-06-18\r\n\r\n" % (A, ca.session)).encode(), timeout=30)
    def slow():
        flight["slow"] = s.raw("s2-inflight-slow-body", head + init.encode()[:100], timeout=30)
    t1 = threading.Thread(target=sse); t2 = threading.Thread(target=slow); t1.start(); t2.start()
    time.sleep(1.5)
    out = subprocess.run(["ps", "-ww", "-o", "pid,ppid,command", "-p", str(s.p.pid)], capture_output=True).stdout
    out += b"\n--- with environment (ps -Eww):\n" + subprocess.run(["ps", "-Eww", "-o", "pid,command", "-p", str(s.p.pid)], capture_output=True).stdout
    open(f"{W}/out/ps-server2-inflight.txt", "wb").write(out)
    rc = s.stop(signal.SIGINT)
    t1.join(); t2.join()
    note("server2 SIGINT with 2 requests in flight: exit", rc, "sse bytes", len(flight.get("sse", b"")), "slow answer", flight.get("slow", b"")[:40])
    run("sync-final", ["sync", "--root", R, "--no-fetch"])
    run("list-final", ["credential", "list", "--root", R])
    note("done phase 2")


def phase3(W):
    T = tokens(W); A = T["alice"]["token"]
    log = open(W + "/out/exercise.log", "a")
    def note(*a):
        line = " ".join(str(x) for x in a)
        assert A not in line
        print(line); log.write(line + "\n"); log.flush()
    s = Server(W, "server3")
    c = Client(s, A, "s3-alice"); st, _, _ = c.initialize(); note("server3 initialize", st)
    # cursors
    st, hd, m = c.call("search", {"query": "e", "limit": 1}, "cursor-page-1")
    sc = (m or {}).get("result", {}).get("structuredContent", {})
    cur = sc.get("cursor") or sc.get("next_cursor")
    note("search limit 1: more", sc.get("more"), "cursor present", cur is not None, "cursor length", len(cur or ""), "keys", sorted(sc.keys()))
    if cur:
        open(W + "/out/cursor-sample.txt", "w").write(cur)
        st, hd, m = c.call("search", {"query": "e", "limit": 1, "cursor": cur}, "cursor-page-2"); note("page 2 http", st, (m or {}).get("result", {}).get("isError"))
        # the same cursor presented by bob
        cb = Client(s, T["bob2"]["token"], "s3-bob2"); cb.initialize()
        st, hd, m = cb.call("search", {"query": "e", "limit": 1, "cursor": cur}, "cursor-of-alice-by-bob"); note("alice's cursor used by bob: http", st, "isError", (m or {}).get("result", {}).get("isError"), json.dumps(m)[:200])
    st, hd, m = c.call("links", {"note": "notes/pricing.md", "limit": 1}, "cursor-links"); note("links limit 1 keys", sorted(((m or {}).get("result", {}).get("structuredContent") or {}).keys()))
    st, hd, m = c.call("history", {"op": "log", "repo": ["example.test/a/b"], "limit": 1}, "cursor-history"); note("history limit 1 keys", sorted(((m or {}).get("result", {}).get("structuredContent") or {}).keys()))
    # odd inputs: looking for a panic
    odd = [
        ("search", {"query": ""}), ("search", {"query": "\u0000"}), ("search", {"query": "(" * 2000}), ("search", {"query": "a", "limit": 0}),
        ("search", {"query": "a", "limit": 10**30}), ("search", {"query": "a", "as_of": "9999-99-99"}), ("search", {"query": "😀" * 500, "case_sensitive": True}),
        ("read", {"note": "notes/pricing.md", "lines": [5, 1]}), ("read", {"note": "notes/pricing.md", "lines": [2**63, 2**64]}), ("read", {"repo": "example.test/a/b", "path": "src/lib.rs", "lines": [3, 2]}),
        ("read", {"repo": "example.test/a/b", "path": "src/lib.rs", "symbol": "é" * 300}), ("read", {"anchor": "code://"}), ("read", {"anchor": "code://example.test/a/b@zzzz/src/lib.rs#L0-L0"}),
        ("read", {"repo": "example.test/a/b", "commit": "--output=x"}), ("read", {"repo": "example.test/a/b", "commit": "HEAD~999999"}),
        ("symbol", {"op": "callers", "name": "price", "depth": 5}), ("symbol", {"op": "outline", "repo": ["example.test/a/b"], "path": ""}), ("symbol", {"op": "definitions", "name": ""}),
        ("map", {"node": "é/é", "budget_tokens": 200}), ("map", {"node": "example.test/a/b/src/../../..", "budget_tokens": 20000}),
        ("history", {"op": "log", "repo": ["example.test/a/b"], "since": "x", "until": "y"}), ("history", {"op": "pickaxe", "repo": ["example.test/a/b"], "query": "\\"}), ("history", {"op": "blame", "repo": ["example.test/a/b"], "path": "src/lib.rs", "lines": [9, 1]}),
        ("links", {"note": "notes/pricing.md", "line_id": "000000000000", "depth": 5}), ("links", {"repo": "\u0000"}),
        ("note_append", {"note": "notes/é.md", "title": "\u0000", "observations": [{"category": "fact", "text": "x\ny", "provenance": "stated", "unsourced": "a"}]}),
        ("note_append", {"note": "notes/audit-alice.md", "expected_checksum": "sha256:" + "0" * 64, "observations": [{"category": "fact", "text": "x", "provenance": "stated", "unsourced": "a"}]}),
        ("note_append", {"note": "a" * 5000 + ".md", "title": "t", "observations": []}),
        ("status", {"repo": ["\u0000", "../.."], "verbosity": "detailed"}),
    ]
    panics = 0
    for i, (tool, args) in enumerate(odd):
        st, hd, m = c.call(tool, args, "odd-%02d-%s" % (i, tool))
        txt = json.dumps(m) if m else ""
        if "panicked" in txt: panics += 1; note("PANIC via", tool, json.dumps(args)[:120], txt[:300])
    note("odd inputs:", len(odd), "answers naming a panic:", panics)
    # session end
    st, hd, body = s.req("s3-delete-session", "DELETE", "/mcp", [("Authorization", "Bearer " + A), ("Mcp-Session-Id", c.session), ("MCP-Protocol-Version", "2025-06-18")]); note("DELETE session http", st, body[:80])
    st, hd, body = s.req("s3-after-delete", "POST", "/mcp", [("Authorization", "Bearer " + A), ("Mcp-Session-Id", c.session), ("MCP-Protocol-Version", "2025-06-18"), ("Content-Type", "application/json"), ("Accept", "application/json, text/event-stream")], json.dumps({"jsonrpc": "2.0", "id": 99, "method": "tools/list", "params": {}})); note("after delete http", st, body[:80])
    time.sleep(4)
    rc = s.stop(signal.SIGTERM); note("server3 exit", rc)
    err = open(W + "/out/server3.stderr").read()
    note("server3 stderr lines:", err.count("\n"), "| mentions 'panicked':", "panicked" in err)


def timing(W, N, WORKERS):
    T = tokens(W); A = T["alice"]["token"]
    def flip(tok, i): return tok[:i] + ("1" if tok[i] == "0" else "0") + tok[i+1:]
    classes = {
        "wrong-first-secret-char": flip(A, 17),
        "wrong-middle-secret-char": flip(A, 17 + 32),
        "wrong-last-secret-char": flip(A, len(A) - 1),
        "unknown-id-right-secret": "exg_000000000001_" + A[17:],
        "not-token-shaped": "x" * len(A),
    }
    s = Server(W, "server-timing")
    addr = s.addr
    init = b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}'
    def one(tok):
        data = ("POST /mcp HTTP/1.1\r\nHost: %s:%d\r\nConnection: close\r\nAuthorization: Bearer %s\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % (addr[0], addr[1], tok, len(init))).encode() + init
        t0 = time.perf_counter()
        c = socket.create_connection(addr, timeout=60)
        c.sendall(data)
        first = c.recv(64)
        t1 = time.perf_counter()
        c.close()
        return t1 - t0, first[9:12]
    res = {k: [] for k in classes}; codes = {}
    lock = threading.Lock()
    jobs = [k for k in classes for _ in range(N)]
    random.Random(11).shuffle(jobs)
    it = iter(jobs)
    def work():
        while True:
            with lock:
                k = next(it, None)
            if k is None: return
            try: dt, code = one(classes[k])
            except Exception as e: dt, code = None, repr(e)[:20].encode()
            with lock:
                if dt is not None: res[k].append(dt)
                codes[(k, code)] = codes.get((k, code), 0) + 1
    t0 = time.time()
    ths = [threading.Thread(target=work) for _ in range(WORKERS)]
    [t.start() for t in ths]; [t.join() for t in ths]
    print("elapsed %.0f s, %d requests per class, %d workers" % (time.time() - t0, N, WORKERS))
    print("class\tn\tmedian_ms\tp25_ms\tp75_ms\tmin_ms\tstatus_counts")
    out = []
    for k, v in res.items():
        v.sort(); n = len(v)
        cs = ",".join("%s:%d" % (c.decode("latin1"), m) for (kk, c), m in sorted(codes.items()) if kk == k)
        row = "%s\t%d\t%.3f\t%.3f\t%.3f\t%.3f\t%s" % (k, n, 1000 * v[n // 2], 1000 * v[n // 4], 1000 * v[3 * n // 4], 1000 * v[0], cs)
        print(row); out.append(row)
    open(W + "/out/timing-http.tsv", "w").write("class\tn\tmedian_ms\tp25_ms\tp75_ms\tmin_ms\tstatus_counts\n" + "\n".join(out) + "\n")
    s.stop()


def write_evidence(W, rows, canaries):
    """The hits in the audit's table format. Credential ids become <id:name>."""
    ids = {d["id"]: c for c, d in canaries.items()}
    def mask(s):
        for i, c in ids.items(): s = s.replace(i, "<id:%s>" % c)
        return s
    with open(W + "/scan/evidence.tsv", "w") as f:
        f.write("file\tline\tpattern_or_lint\tclass\treason\tfinding_id\n")
        for where, c, kind, form, n, exp in rows:
            cls = "not applicable" if exp else "input-reachable defect"
            f.write("\t".join([mask(where), "-", "canary %s, %s: %s (%d matches)" % (c, kind, form, n), cls, exp or "UNEXPECTED", ""]) + "\n")


def scan_all(W):
    os.makedirs(W + "/scan", exist_ok=True)
    canaries = {}
    for n in sorted(os.listdir(W + "/out")):
        if n.startswith("issue-") and n.endswith(".stdout"):
            try: d = json.load(open(f"{W}/out/{n}"))
            except Exception: continue
            if "token" in d: canaries[n[6:-7]] = d
    pats = []   # (bytes, canary, kind, form)
    def add(b, c, kind, form):
        if isinstance(b, str): b = b.encode()
        pats.append((b, c, kind, form))
    for c, d in canaries.items():
        t = d["token"]; cid = d["id"]; secret = t[17:]
        assert t == "exg_" + cid + "_" + secret and len(secret) == 64
        for p in range(0, len(t) - 12 + 1):
            w = t[p:p+12]
            kind = "secret" if p >= 6 else "id-part"
            add(w, c, kind, "plain 12-char window")
            if p >= 6:
                add(w.upper(), c, kind, "uppercase 12-char window")
                add(w.encode().hex(), c, kind, "hex of 12-char window")
                add(w.encode().hex().upper(), c, kind, "HEX of 12-char window")
                add("".join("%%%02X" % x for x in w.encode()), c, kind, "percent-encoded 12-char window")
                add("".join("%%%02x" % x for x in w.encode()), c, kind, "percent-encoded (lower) 12-char window")
                add(w.encode("utf-16-le"), c, kind, "UTF-16LE 12-char window")
        for p in range(9, len(t) - 9 + 1):
            w = t[p:p+9].encode()
            add(base64.b64encode(w), c, "secret", "base64 of 9-byte window")
            if base64.urlsafe_b64encode(w) != base64.b64encode(w):
                add(base64.urlsafe_b64encode(w), c, "secret", "base64url of 9-byte window")
        raw = bytes.fromhex(secret)
        add(raw, c, "secret", "raw 32 secret bytes"); add(raw[:16], c, "secret", "raw first 16 secret bytes"); add(raw[16:], c, "secret", "raw last 16 secret bytes")
        add(base64.b64encode(raw)[:40], c, "secret", "base64 of raw secret"); add(base64.urlsafe_b64encode(raw)[:40], c, "secret", "base64url of raw secret")
        add(secret[::-1], c, "secret", "reversed secret")
        dig = hashlib.sha256(t.encode()).hexdigest()
        add(dig, c, "digest", "sha256 hex of token"); add(dig.upper(), c, "digest", "SHA256 HEX of token")
        add(bytes.fromhex(dig), c, "digest", "raw sha256 of token"); add(base64.b64encode(bytes.fromhex(dig))[:40], c, "digest", "base64 of raw sha256")
        add(dig[:16], c, "digest", "first 16 hex of sha256")
        ref = hashlib.sha256(("exograph-credential-ref/1\n" + dig).encode()).hexdigest()[:16]
        add(ref, c, "ref", "credential reference (16 hex)")
        add(cid, c, "id", "credential id")
    # de-duplicate patterns
    seen = set(); P = []
    for b, c, k, f in pats:
        if (b, c) in seen: continue
        seen.add((b, c)); P.append((b, c, k, f))
    big = re.compile(b"|".join(re.escape(b) for b, _, _, _ in sorted(P, key=lambda x: -len(x[0]))))
    lookup = collections.defaultdict(list)
    for b, c, k, f in P: lookup[b].append((c, k, f))
    hits = collections.Counter()
    cov = collections.Counter()
    def scan(blob, where):
        cov["blobs"] += 1; cov["bytes"] += len(blob)
        # overlapping search: step through every match start
        pos = 0
        found = set()
        while True:
            m = big.search(blob, pos)
            if not m: break
            # every pattern that matches at this offset (shorter ones too)
            for b in lookup:
                if blob.startswith(b, m.start()): found.add(b)
            pos = m.start() + 1
        for b in found:
            for c, k, f in lookup[b]:
                hits[(where, c, k, f)] += 1
    def rel(p): return os.path.relpath(p, W)
    gitdirs = []
    for top in ("out", "root", "tmp", "home", "shim", "up"):
        for dp, dn, fn in os.walk(W + "/" + top, followlinks=False):
            if dp.endswith(".git") or (os.path.exists(dp + "/HEAD") and os.path.isdir(dp + "/objects")):
                gitdirs.append(dp)
            for n in fn:
                p = dp + "/" + n
                if os.path.islink(p):
                    cov["symlinks (target text scanned)"] += 1
                    scan(os.readlink(p).encode(), rel(p) + "#symlink-target"); continue
                try: blob = open(p, "rb").read()
                except Exception as e:
                    cov["unreadable"] += 1; continue
                cov["files"] += 1
                scan(n.encode(), rel(p) + "#file-name")
                scan(blob, rel(p))
                if re.search(r"/objects/[0-9a-f]{2}/[0-9a-f]{38}$", p):
                    try: scan(zlib.decompress(blob), rel(p) + "#inflated"); cov["loose git objects inflated"] += 1
                    except Exception: pass
                if blob[:16] == b"SQLite format 3\x00":
                    # dump a copy (with its -wal and -shm, if any), so the root is not touched
                    cdir = W + "/scan/sqlite-copy-%d" % cov["sqlite files dumped"]
                    os.makedirs(cdir, exist_ok=True)
                    for suffix in ("", "-wal", "-shm"):
                        if os.path.exists(p + suffix):
                            open(cdir + "/db" + suffix, "wb").write(open(p + suffix, "rb").read())
                    r = subprocess.run(["sqlite3", cdir + "/db", ".dump"], capture_output=True)
                    cov["sqlite files dumped"] += 1; cov["sqlite dump bytes"] += len(r.stdout)
                    cov["sqlite tables dumped"] += r.stdout.count(b"CREATE TABLE")
                    if r.returncode != 0 or r.stderr.strip(): cov["sqlite dump errors"] += 1
                    scan(r.stdout + r.stderr, rel(p) + "#sqlite-dump")
    for g in gitdirs:
        r = subprocess.run(["git", "--git-dir", g, "cat-file", "--batch-all-objects", "--batch"], capture_output=True)
        n = subprocess.run(["git", "--git-dir", g, "cat-file", "--batch-all-objects", "--batch-check"], capture_output=True).stdout.count(b"\n")
        cov["git dirs"] += 1; cov["git objects (loose and packed) via cat-file"] += n
        scan(r.stdout, rel(g) + "#all-git-objects")
        r = subprocess.run(["git", "--git-dir", g, "log", "--all", "--format=%H %an <%ae> %cn <%ce>%n%B", "-p"], capture_output=True)
        scan(r.stdout, rel(g) + "#git-log-all-p")
    def expected(where, c, kind):
        w = where
        if kind in ("id", "id-part"): return "by design: the credential id is not secret (contract decision 82)"
        if kind == "ref": return "by design: the write log records the credential reference (contract 7.5)"
        if kind == "digest":
            if re.match(r"root/credentials/[0-9a-f]{12}\.json$", w): return "by design: the store holds the SHA-256"
            return ""
        if re.match(r"out/(cmd-)?issue-[a-z0-9-]+\.stdout$", w): return "by design: credential issue prints the token once on stdout (the canary source itself)"
        if re.match(r"out/http-resp/\d+-exchange-ok\.txt$", w): return "by design: the exchange answer carries the new token to the caller that asked"
        if re.match(r"out/http-resp/\d+-exchange-(agent-is-token|unknown-field-is-token)\.txt$", w): return "echo: the request body's own text returned in the 400 to the caller that sent it with this same token"
        if w == "out/cmd-revoke-token-as-id.stderr": return "echo: the operator typed the token as the id argument; the error repeats the argument on the operator's terminal"
        return ""
    rows = []
    for (where, c, kind, form), n in sorted(hits.items()):
        rows.append((where, c, kind, form, n, expected(where, c, kind)))
    with open(W + "/scan/hits.tsv", "w") as f:
        f.write("place\tcanary\tkind\tform\tmatches\texpected_because\n")
        for r in rows: f.write("\t".join(str(x) for x in r) + "\n")
    with open(W + "/scan/coverage.txt", "w") as f:
        f.write("canaries: %s\npatterns: %d\n" % (", ".join(canaries), len(P)))
        for k, v in sorted(cov.items()): f.write("%s: %d\n" % (k, v))
        f.write("git dirs: %s\n" % ", ".join(rel(g) for g in gitdirs))
    print(open(W + "/scan/coverage.txt").read())
    # summary: by (kind, place-with-ids-masked, expected)
    summ = collections.Counter()
    for where, c, kind, form, n, exp in rows:
        place = re.sub(r"[0-9a-f]{12}\.json", "<id>.json", where)
        place = re.sub(r"/\d{4}-", "/NNNN-", place)
        place = re.sub(r"objects/[0-9a-f]{2}/[0-9a-f]{38}", "objects/xx/<oid>", place)
        summ[(kind, place, exp or "UNEXPECTED")] += 1
    for (kind, place, exp), n in sorted(summ.items()):
        print("%-8s %-70s rows=%-4d %s" % (kind, place[:70], n, exp))
    unexp = [r for r in rows if not r[5]]
    print("UNEXPECTED rows:", len(unexp), "of which secret:", sum(1 for r in unexp if r[2] == "secret"), "| all rows:", len(rows))
    write_evidence(W, rows, canaries)
    return len(unexp)

def main():
    global B
    if len(sys.argv) < 3:
        print(__doc__); sys.exit(2)
    B = os.path.abspath(sys.argv[1]); W = os.path.abspath(sys.argv[2])
    n_timing = int(sys.argv[sys.argv.index("--timing") + 1]) if "--timing" in sys.argv else 0
    if "--scan-only" not in sys.argv:
        if os.path.exists(W) and os.listdir(W):
            sys.exit("the work directory must be new or empty")
        os.makedirs(W, exist_ok=True)
        setup(W)
        phase1(W); phase2(W); phase3(W)
        if n_timing: timing(W, n_timing, 32)
    unexpected = scan_all(W)
    sys.exit(1 if unexpected else 0)

if __name__ == "__main__":
    main()
