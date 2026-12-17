#!/usr/bin/env python3
"""Audit P0, check 0.7, group "v", run A: what a panic in vault code does to the server.

No input was found that makes the released code panic in src/vault/, so this experiment
uses FAULT INJECTION: a binary built by 07va-reach.sh from a throwaway copy of the tree
in which each lint hit is marked, and which panics at hit N when AUDIT_PANIC_AT=N is
set. The released binary has no such switch. The hit numbers are rows of 07va-hits.tsv.

It runs the marked binary the way a client does and prints what it saw:

  A  stdio server, a panic inside a tool call (read)
  B  stdio server, a panic inside every index pass
  B2 stdio server, a panic inside the index pass caused by one note of one vault
  C  stdio server, a panic inside a write while the write lock is held
  D  one-shot commands (exograph call, exograph sync)
  E  HTTP server, a panic inside a tool call

usage: 07va-panic-effect.py <marked exograph binary> <07va-hits.tsv>
Exits 0 when every observation matches the summary printed at the end, 1 otherwise.
"""
import http.client
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time

CONFIG = 'schema = 2\norganisation = "alex"\n\n[people.alex]\n\n[agents.test-agent]\nowner = "person:alex"\n'
NOTE = "# Pricing\n\n## Observations\n\n- [fact] the price is 40 #stated (by:alex 2024-01-01)\n"
WAIT = 90

failures = []


def check(what, ok, seen=""):
    print(f"  [{'ok' if ok else 'UNEXPECTED'}] {what}" + (f": {seen}" if seen else ""))
    if not ok:
        failures.append(what)


def hit(hits, path, line):
    """The number of the first hit at path:line."""
    for n, row in enumerate(hits, 1):
        if row[1] == path and row[2] == str(line):
            return n
    sys.exit(f"no hit at {path}:{line}")


def make_root(base, name):
    root = os.path.join(base, name)
    vault = os.path.join(root, "vaults", "person", "alex")
    os.makedirs(vault)
    os.makedirs(os.path.join(root, "vaults", "org"))
    with open(os.path.join(root, "exograph.toml"), "w", encoding="utf-8") as f:
        f.write(CONFIG)
    with open(os.path.join(vault, "pricing.md"), "w", encoding="utf-8") as f:
        f.write(NOTE)
    return root


def env_with(panic_at):
    env = dict(os.environ)
    env.pop("AUDIT_REACH_FILE", None)
    env.pop("AUDIT_PANIC_AT", None)
    if panic_at is not None:
        env["AUDIT_PANIC_AT"] = str(panic_at)
    return env


class Stdio:
    """One `exograph serve` process spoken to over its standard input and output."""

    def __init__(self, binary, root, who, panic_at):
        self.child = subprocess.Popen(
            [binary, "serve", "--root", root] + who,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env_with(panic_at),
        )
        self.frames = queue.Queue()
        self.stderr = []
        threading.Thread(target=self._read_out, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()
        self.next_id = 1
        self.request(
            "initialize",
            {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "audit", "version": "1"}},
        )
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _read_out(self):
        for line in self.child.stdout:
            self.frames.put(line.decode("utf-8", "replace"))

    def _read_err(self):
        for line in self.child.stderr:
            self.stderr.append(line.decode("utf-8", "replace"))

    def send(self, message):
        self.child.stdin.write((json.dumps(message) + "\n").encode())
        self.child.stdin.flush()

    def request(self, method, params):
        ident = self.next_id
        self.next_id += 1
        self.send({"jsonrpc": "2.0", "id": ident, "method": method, "params": params})
        deadline = time.time() + WAIT
        while True:
            frame = json.loads(self.frames.get(timeout=max(1, deadline - time.time())))
            if frame.get("id") == ident:
                return frame

    def call(self, tool, arguments):
        """(is an error, the answer's JSON as text)."""
        result = self.request("tools/call", {"name": tool, "arguments": arguments})["result"]
        return bool(result.get("isError")), json.dumps(result.get("structuredContent"), ensure_ascii=False)

    def alive(self):
        return self.child.poll() is None

    def close(self):
        self.child.stdin.close()
        try:
            status = self.child.wait(timeout=WAIT)
        except subprocess.TimeoutExpired:
            self.child.kill()
            status = "did not exit"
        time.sleep(0.2)
        return status, "".join(self.stderr)


def one_shot(binary, args, panic_at):
    done = subprocess.run([binary] + args, capture_output=True, env=env_with(panic_at), timeout=WAIT)
    return done.returncode, done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace")


def short(text, limit=220):
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + " ..."


def scrub(text, base):
    """The temporary directory is not part of what was seen."""
    return text.replace(os.path.realpath(base), "<tmp>").replace(base, "<tmp>")


class Http:
    """One `exograph serve --http` process on 127.0.0.1, on a port the system picks."""

    def __init__(self, binary, root, panic_at):
        self.child = subprocess.Popen(
            [binary, "serve", "--root", root, "--http", "127.0.0.1:0"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            env=env_with(panic_at),
        )
        self.stderr = []
        self.addr = None
        started = threading.Event()

        def read():
            for raw in self.child.stderr:
                line = raw.decode("utf-8", "replace")
                self.stderr.append(line)
                if " over HTTP at http://" in line and self.addr is None:
                    self.addr = line.split(" over HTTP at http://")[1].strip()
                    if self.addr.endswith("/mcp"):
                        self.addr = self.addr[: -len("/mcp")]
                    started.set()

        threading.Thread(target=read, daemon=True).start()
        if not started.wait(WAIT):
            self.child.kill()
            sys.exit("the HTTP server did not say where it listens: " + "".join(self.stderr))

    def alive(self):
        return self.child.poll() is None

    def stop(self):
        self.child.terminate()
        try:
            self.child.wait(timeout=WAIT)
        except subprocess.TimeoutExpired:
            self.child.kill()
        time.sleep(0.2)
        return "".join(self.stderr)


class HttpClient:
    def __init__(self, server, token):
        self.server = server
        self.token = token
        self.session = None
        self.next_id = 1
        status, _ = self.request(
            "initialize",
            {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "audit", "version": "1"}},
        )
        if status != 200:
            sys.exit(f"initialize over HTTP answered {status}")
        self.post({"jsonrpc": "2.0", "method": "notifications/initialized"}, None)

    def post(self, message, ident):
        host, port = self.server.addr.rsplit(":", 1)
        conn = http.client.HTTPConnection(host, int(port), timeout=WAIT)
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Connection": "close",
        }
        if self.session:
            headers["Mcp-Session-Id"] = self.session
            headers["MCP-Protocol-Version"] = "2025-06-18"
        try:
            conn.request("POST", "/mcp", body=json.dumps(message), headers=headers)
            response = conn.getresponse()
        except OSError as e:
            return 0, None, f"connection failed: {e}"
        session = response.getheader("mcp-session-id")
        if session and not self.session:
            self.session = session
        found = None
        body = ""
        if ident is not None:
            # The answer is JSON, or an event stream that may stay open: read line by line.
            while found is None:
                line = response.fp.readline()
                if not line:
                    break
                text = line.decode("utf-8", "replace").strip()
                body += text
                if text.startswith("data:"):
                    text = text[len("data:") :].strip()
                start = text.find("{")
                if start < 0:
                    continue
                try:
                    message = json.loads(text[start:])
                except ValueError:
                    continue
                if message.get("id") == ident:
                    found = message
        conn.close()
        return response.status, found, body

    def request(self, method, params):
        ident = self.next_id
        self.next_id += 1
        status, message, _ = self.post({"jsonrpc": "2.0", "id": ident, "method": method, "params": params}, ident)
        return status, message

    def call(self, tool, arguments):
        status, message = self.request("tools/call", {"name": tool, "arguments": arguments})
        if status != 200 or message is None:
            return None, f"HTTP {status}"
        result = message["result"]
        return bool(result.get("isError")), json.dumps(result.get("structuredContent"), ensure_ascii=False)


def main():
    binary, hits_tsv = sys.argv[1:3]
    with open(hits_tsv, encoding="utf-8") as f:
        hits = [line.rstrip("\n").split("\t") for line in f]
    if hits and hits[0][0] == "file":
        # 07va-hits.tsv: file, line, pattern_or_lint, ... -> lint, file, line
        hits = [[row[2], row[0], row[1]] for row in hits[1:]]
    in_read = hit(hits, "src/vault/query.rs", 1328)
    in_index = hit(hits, "src/vault/index.rs", 567)
    in_write = hit(hits, "src/vault/append.rs", 766)
    in_list = hit(hits, "src/vault/frontmatter.rs", 385)
    person = ["--as", "person:alex"]
    agent = ["--as", "agent:test-agent", "--for", "person:alex"]
    fact = lambda text: [{"category": "fact", "text": text, "provenance": "stated", "unsourced": "the owner"}]

    with tempfile.TemporaryDirectory() as base:
        print(f"A. stdio server; panic injected at hit {in_read} (query.rs:1328, the text of a read span)")
        root = make_root(base, "a")
        code, _, err = one_shot(binary, ["sync", "--root", root, "--no-fetch"], None)
        check("the root is indexed by an unmarked run of sync", code == 0, short(scrub(err, base)))
        server = Stdio(binary, root, person, in_read)
        is_error, answer = server.call("read", {"note": "pricing.md"})
        check("the call that panics is answered with an error, code internal", is_error and '"internal"' in answer and "panicked" in answer, short(answer))
        is_error, answer = server.call("status", {})
        check("the next call on the same session is answered", not is_error, short(answer, 80))
        is_error, answer = server.call("search", {"query": "price", "scope": ["notes"]})
        check("a search on the same session finds the note", not is_error and "pricing.md" in answer, short(answer, 120))
        is_error, answer = server.call("read", {"note": "pricing.md"})
        check("the same call panics again and is answered again", is_error and "panicked" in answer)
        check("the server process is still running", server.alive())
        status, stderr = server.close()
        check("the server exits with status 0 when its input closes", status == 0, str(status))
        check("standard error carries the panic message", "audit fault injection" in stderr, short(scrub(stderr, base)))

        print(f"B. stdio server; panic injected at hit {in_index} (index.rs:567, every index pass over a note)")
        root = make_root(base, "b")
        server = Stdio(binary, root, person, in_index)
        deadline = time.time() + WAIT
        while time.time() < deadline and not any("an index pass panicked" in line for line in server.stderr):
            time.sleep(0.2)
        check("the indexer logs that a pass panicked", any("an index pass panicked" in line for line in server.stderr), short(scrub("".join(server.stderr), base)))
        is_error, answer = server.call("status", {})
        check("the server still answers status", not is_error, short(answer, 80))
        is_error, answer = server.call("search", {"query": "price", "scope": ["notes"]})
        check("search is answered, and does not find the note: the vault never gets indexed", "pricing.md" not in answer, short(answer, 160))
        is_error, answer = server.call("read", {"note": "pricing.md"})
        print(f"      read of the note by path: error={is_error} {short(answer, 160)}")
        time.sleep(6)
        passes = sum("an index pass panicked" in line for line in server.stderr)
        check("the indexer goes on trying: more than one pass panicked", passes > 1, f"{passes} passes so far")
        check("the server process is still running", server.alive())
        status, _ = server.close()
        check("the server exits with status 0 when its input closes", status == 0, str(status))

        print(f"B2. stdio server; panic injected at hit {in_list} (frontmatter.rs:385, reached only by a note whose frontmatter holds a [list]); that note is in person/alex, another note is in org")
        root = make_root(base, "b2")
        with open(os.path.join(root, "vaults", "person", "alex", "list.md"), "w", encoding="utf-8") as f:
            f.write("---\ntags: [a, b]\n---\n# List\n")
        with open(os.path.join(root, "vaults", "org", "handbook.md"), "w", encoding="utf-8") as f:
            f.write("# Handbook\n\n- [rule] holidays are booked a month ahead #stated (by:alex 2024-01-01)\n")
        server = Stdio(binary, root, person, in_list)
        deadline = time.time() + WAIT
        while time.time() < deadline and not any("an index pass panicked" in line for line in server.stderr):
            time.sleep(0.2)
        check("the indexer logs that a pass panicked", any("an index pass panicked" in line for line in server.stderr))
        is_error, answer = server.call("search", {"query": "holidays", "scope": ["notes"]})
        check("the note of the OTHER vault is not found either: one note that panics the pass keeps every vault of the root out of the index", not is_error and "handbook.md" not in answer, short(answer, 160))
        os.remove(os.path.join(root, "vaults", "person", "alex", "list.md"))
        deadline = time.time() + WAIT
        found = False
        while time.time() < deadline and not found:
            time.sleep(0.5)
            is_error, answer = server.call("search", {"query": "holidays", "scope": ["notes"]})
            found = not is_error and "handbook.md" in answer
        check("once the note is removed the same server indexes the root and finds the other note", found, short(answer, 120))
        server.close()

        print(f"C. stdio server; panic injected at hit {in_write} (append.rs:766, placing a line in a section that exists, under the write lock)")
        root = make_root(base, "c")
        note = os.path.join(root, "vaults", "person", "alex", "pricing.md")
        before = open(note, "rb").read()
        checksum = "sha256:" + __import__("hashlib").sha256(before).hexdigest()
        server = Stdio(binary, root, agent, in_write)
        is_error, answer = server.call("note_append", {"note": "pricing.md", "expected_checksum": checksum, "observations": fact("the price is 45")})
        check("the write that panics is answered with an error, code internal", is_error and "panicked" in answer, short(answer))
        check("the note is byte for byte what it was", open(note, "rb").read() == before)
        left = sorted(name for name in os.listdir(os.path.dirname(note)) if name != "pricing.md" and not name.startswith(".git"))
        print(f"      other entries beside the note after the panic: {left}")
        is_error, answer = server.call("note_append", {"note": "new.md", "title": "New", "observations": fact("a new note")})
        check("a second write on the same server, which does not reach the hit, succeeds: the write lock was released", not is_error, short(answer, 120))
        code, out, err = one_shot(binary, ["call", "--root", root] + agent + ["note_append", json.dumps({"note": "other.md", "title": "Other", "observations": fact("from another process")})], None)
        check("a write from another process succeeds while the server is up", code == 0, short(scrub(out + err, base), 120))
        check("the server process is still running", server.alive())
        server.close()

        print("D. one-shot commands")
        root = make_root(base, "d")
        one_shot(binary, ["sync", "--root", root, "--no-fetch"], None)
        code, out, err = one_shot(binary, ["call", "--root", root] + person + ["read", '{"note": "pricing.md"}'], in_read)
        print(f"      exograph call read, panic in the tool: exit status {code}; stdout {short(out, 160)!r}; stderr {short(scrub(err, base), 200)!r}")
        check("exograph call reports the panic as an error and exits with a failure status", code != 0 and "panicked" in (out + err))
        code, out, err = one_shot(binary, ["sync", "--root", root, "--no-fetch"], in_index)
        print(f"      exograph sync, panic in the index pass: exit status {code}; stderr {short(scrub(err, base), 200)!r}")
        check("exograph sync ends with a failure status", code != 0)
        code, out, err = one_shot(binary, ["call", "--root", root] + person + ["read", '{"note": "pricing.md"}'], None)
        check("the next unmarked call reads the note: nothing was left broken on disk", code == 0 and "the price is 40" in out, short(scrub(err, base)))

        print(f"E. HTTP server; panic injected at hit {in_read} (query.rs:1328)")
        root = make_root(base, "e")
        one_shot(binary, ["sync", "--root", root, "--no-fetch"], None)
        code, out, err = one_shot(binary, ["credential", "issue", "--root", root, "--as", "person:alex"], None)
        if code != 0:
            sys.exit("credential issue failed: " + scrub(err, base))
        token = json.loads(out)["token"]
        server = Http(binary, root, in_read)
        first = HttpClient(server, token)
        is_error, answer = first.call("read", {"note": "pricing.md"})
        check("the request that panics gets a tool error, code internal", is_error is True and "panicked" in answer, short(answer))
        is_error, answer = first.call("status", {})
        check("the next request of the same session is answered", is_error is False, short(answer, 80))
        second = HttpClient(server, token)
        is_error, answer = second.call("search", {"query": "price", "scope": ["notes"]})
        check("a second session is answered and finds the note", is_error is False and "pricing.md" in answer, short(answer, 120))
        check("the server process is still running", server.alive())
        stderr = server.stop()
        check("standard error carries the panic message", "audit fault injection" in stderr)

    print()
    if failures:
        print(f"{len(failures)} observation(s) did not match:")
        for what in failures:
            print(f"  - {what}")
        sys.exit(1)
    print(
        "Summary: a panic inside a tool call is caught. The caller gets the error code `internal` "
        "with the panic message, the server process and the session go on, the write lock is "
        "released, and the note is unchanged. A panic inside an index pass is caught and logged; "
        "the indexer tries again at its next tick, and until the cause is removed no vault of the "
        "root is indexed (notes are still read by path); once it is removed indexing resumes. One-shot commands end with a failure status."
    )


if __name__ == "__main__":
    main()
