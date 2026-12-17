#!/usr/bin/env bash
# Audit P1, check 1.3 run B (tester), commit b0ae803: abandoned writes, hundreds of
# times, over the hosted HTTP server and the stdio server. Evidence for the check, and
# the many-round form of findings P1-03b-1 and P1-03b-2.
#
# Arrangements (ARRANGEMENT=all runs them in turn):
#   http         one hosted server; a second session sends note_append and abandons it:
#                closes the socket after the headers, after half the body, right after
#                the body, after a random delay (spread over one write's duration),
#                with a reset (SO_LINGER 0), after the first byte of the answer, sends
#                notifications/cancelled, or reads the answer (control). ROUNDS rounds.
#   stdio        a new `exograph serve` per round: half a frame then end of input, a
#                whole frame then end of input (at once or after a delay), a frame
#                without its line end, SIGTERM or SIGINT after a delay, or
#                notifications/cancelled then end of input. ROUNDS rounds.
#   http-signal  SIGTERM or SIGINT to the hosted server a random moment after a write
#                was sent; a new server each round. ROUNDS/3 rounds.
#   http-group   two writes, then SIGINT or SIGTERM to the hosted server's process group
#                (git included) around a hosted commit; a new server each round.
#                ROUNDS/10 rounds.
# After each abandoned write a control session retries it with the checksum the
# abandoned write expected. Checked: the retry lands when the abandoned write did not
# and is `stale_checksum` naming the note's checksum when it did, and takes under 10 s
# (no lock left behind); the note's lines are whole and each token is in it exactly
# once; the write log is one checksum chain from creation to the note, carrying the
# note's tokens; with no process killed, no abandoned or twin log entry; after a sync
# the index counts the file's lines and finds each token once at its line, credited to
# the write that made it; no temporary file or git lock is left; in hosted mode every
# landed write id is in a commit and the vault is clean.
#
# Known findings in the output: lines starting "CREDIT:" are P1-03b-1. In http-group,
# "left behind: .git/index.lock", "landed write ids are in no commit" and "uncommitted
# changes" are P1-03b-2. Anything else is new.
#
# Usage: 03b-cancel.sh <path to the exograph binary>   (needs bash, python3 and git)
# ARRANGEMENT=all|http|stdio|http-signal|http-group (default all), ROUNDS=<n> (default
# 300), AUDIT_03B_SEED=<n> (default 1303). Takes about 10 minutes with a debug build.
# Exits 1 when any arrangement found a disagreement, 0 when none did.
set -u
BIN=${1:?usage: 03b-cancel.sh <exograph binary>}
case "$BIN" in /*) ;; *) BIN="$PWD/$BIN" ;; esac
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

python3 -I - "$BIN" "$WORK" "${ARRANGEMENT:-all}" "${ROUNDS:-300}" <<'PY'
import glob, hashlib, http.client, json, os, random, re, signal, socket, subprocess, sys, threading, time

BIN, WORK, ARRANGEMENT, ROUNDS = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
SEED = int(os.environ.get("AUDIT_03B_SEED", "1303"))
CONFIG = """schema = 2
organisation = "acme"

[people.alex]

[agents.bot-a]
owner = "person:alex"
"""
VAULT = "vaults/person/alex"
NOTE = "c/ledger.md"
CLIENT = {"name": "audit-03b", "version": "1"}
PROTO = "2025-06-18"
STARTED = []
rng = random.Random(SEED)
RETRY_IDS = {}


def observation(token):
    return {"category": "fact", "text": "probe %s lands whole" % token,
            "provenance": "stated", "unsourced": "agent"}


def append_args(token, expected, title=None):
    args = {"note": NOTE, "observations": [observation(token)]}
    if expected is not None:
        args["expected_checksum"] = expected
    if title is not None:
        args["title"] = title
    return args


def exograph(*args, timeout=600):
    return subprocess.run([BIN] + list(args), capture_output=True, text=True, timeout=timeout)


def note_bytes(root):
    try:
        return open(os.path.join(root, VAULT, NOTE), "rb").read()
    except OSError:
        return b""


def checksum_of(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def count_token(root, token):
    return sum(1 for l in note_bytes(root).decode("utf-8", "replace").split("\n") if token in l)


# ---------------------------------------------------------------------------- stdio

class Stdio:
    """One `exograph serve` process and its MCP session over stdio."""

    def __init__(self, root, tag):
        self.id = 0
        self.log_path = os.path.join(WORK, "stdio-%s.log" % tag)
        self.process = subprocess.Popen(
            [BIN, "serve", "--root", root, "--as", "agent:bot-a", "--for", "person:alex"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=open(self.log_path, "a"),
            bufsize=0)
        STARTED.append(self.process)
        self.request("initialize", {"protocolVersion": PROTO, "capabilities": {}, "clientInfo": CLIENT})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def send_raw(self, data):
        self.process.stdin.write(data)
        self.process.stdin.flush()

    def send(self, message):
        self.send_raw((json.dumps(message) + "\n").encode())

    def readline(self):
        line = self.process.stdout.readline()
        if not line:
            raise RuntimeError("the stdio server closed its output")
        return json.loads(line)

    def request(self, method, params):
        self.id += 1
        self.send({"jsonrpc": "2.0", "id": self.id, "method": method, "params": params})
        while True:
            frame = self.readline()
            if frame.get("id") == self.id:
                return frame

    def tool(self, name, args):
        frame = self.request("tools/call", {"name": name, "arguments": args})
        if "error" in frame:
            return {"error": {"code": "protocol", "message": json.dumps(frame["error"])[:300]}}
        return frame["result"]["structuredContent"]

    def close(self):
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
            return False
        return True


# ---------------------------------------------------------------------------- HTTP

def start_http(root, tag, group=False):
    path = os.path.join(WORK, "http-%s.log" % tag)
    process = subprocess.Popen([BIN, "serve", "--root", root, "--http", "127.0.0.1:0"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=open(path, "w"), start_new_session=group)
    STARTED.append(process)
    deadline = time.time() + 120
    while time.time() < deadline:
        for line in open(path):
            if " over HTTP at http://" in line:
                return process, line.split(" over HTTP at http://")[1].strip().replace("/mcp", "")
        if process.poll() is not None:
            break
        time.sleep(0.02)
    raise RuntimeError("the HTTP server did not say where it listens: " + open(path).read())


def issue(root):
    done = exograph("credential", "issue", "--root", root, "--as", "agent:bot-a", "--for", "person:alex")
    return json.loads(done.stdout)["token"]


class Http:
    """One MCP session over HTTP."""

    def __init__(self, address, token):
        self.address, self.token, self.session, self.id = address, token, None, 0
        status, _ = self.post("initialize", {"protocolVersion": PROTO, "capabilities": {}, "clientInfo": CLIENT})
        if status != 200:
            raise RuntimeError("initialize answered %s" % status)
        self.post("notifications/initialized", None, notification=True)

    def next_id(self):
        self.id += 1
        return self.id

    def headers(self, length):
        host, port = self.address.rsplit(":", 1)
        lines = ["POST /mcp HTTP/1.1", "Host: %s" % self.address,
                 "Authorization: Bearer " + self.token, "Content-Type: application/json",
                 "Accept: application/json, text/event-stream", "Connection: close",
                 "Content-Length: %d" % length]
        if self.session:
            lines += ["Mcp-Session-Id: " + self.session, "MCP-Protocol-Version: " + PROTO]
        return ("\r\n".join(lines) + "\r\n\r\n").encode()

    def post(self, method, params, notification=False, wanted=None):
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        if not notification:
            wanted = self.next_id() if wanted is None else wanted
            message["id"] = wanted
        headers = {"Authorization": "Bearer " + self.token, "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream", "Connection": "close"}
        if self.session:
            headers["Mcp-Session-Id"] = self.session
            headers["MCP-Protocol-Version"] = PROTO
        host, port = self.address.rsplit(":", 1)
        connection = http.client.HTTPConnection(host, int(port), timeout=120)
        connection.request("POST", "/mcp", body=json.dumps(message), headers=headers)
        answer = connection.getresponse()
        if self.session is None and answer.getheader("mcp-session-id"):
            self.session = answer.getheader("mcp-session-id")
        found = None
        if not notification and answer.status == 200:
            if "event-stream" in (answer.getheader("content-type") or ""):
                while found is None:
                    line = answer.readline()
                    if not line:
                        break
                    line = line.decode("utf-8", "replace")
                    if line.startswith("data:"):
                        try:
                            frame = json.loads(line[5:].strip())
                        except ValueError:
                            continue
                        if frame.get("id") == wanted:
                            found = frame
            else:
                found = json.loads(answer.read())
        else:
            answer.read()
        connection.close()
        return answer.status, found

    def tool(self, name, args):
        status, frame = self.post("tools/call", {"name": name, "arguments": args})
        if frame is None or "result" not in frame:
            return {"error": {"code": "http %s" % status, "message": json.dumps(frame)[:300]}}
        return frame["result"]["structuredContent"]

    def raw_call(self, args):
        """The bytes of one tools/call request and its id."""
        wanted = self.next_id()
        body = json.dumps({"jsonrpc": "2.0", "id": wanted, "method": "tools/call",
                           "params": {"name": "note_append", "arguments": args}}).encode()
        return self.headers(len(body)), body, wanted

    def connect(self):
        host, port = self.address.rsplit(":", 1)
        return socket.create_connection((host, int(port)), timeout=30)


def abort_http(client, mode, args, delay):
    """Sends a note_append in `client`'s session and abandons it as `mode` says."""
    head, body, wanted = client.raw_call(args)
    sock = client.connect()
    try:
        if mode == "headers":
            sock.sendall(head)
        elif mode == "half-body":
            sock.sendall(head + body[: len(body) // 2])
        elif mode == "body-close":
            sock.sendall(head + body)
        elif mode == "body-delay":
            sock.sendall(head + body)
            time.sleep(delay)
        elif mode == "body-reset":
            sock.sendall(head + body)
            time.sleep(delay)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\x01\x00\x00\x00\x00\x00\x00\x00")
        elif mode == "answer-head":
            sock.sendall(head + body)
            sock.recv(1)
        elif mode == "mcp-cancel":
            sock.sendall(head + body)
            time.sleep(delay)
            client.post("notifications/cancelled", {"requestId": wanted, "reason": "audit"},
                        notification=True)
        elif mode == "none":
            sock.sendall(head + body)
            data = b""
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                data += chunk
                if b'"id":%d' % wanted in data and b"\n\n" in data.split(b'"id":%d' % wanted)[-1]:
                    break
    finally:
        sock.close()


# ---------------------------------------------------------------------------- checks

def read_log(root):
    entries, torn = [], 0
    for path in sorted(glob.glob(os.path.join(root, VAULT, ".exograph/writes/*/*.jsonl"))):
        for line in open(path, encoding="utf-8", errors="replace"):
            try:
                entry = json.loads(line)
            except ValueError:
                torn += 1
                continue
            if "id" in entry:
                entries.append(entry)
    return entries, torn


READ_FAILURES = []


def read_note(client):
    """`read` of the note; a failed read is recorded and tried again."""
    for attempt in range(20):
        seen = client.tool("read", {"note": NOTE})
        if "loc" in seen:
            return seen
        READ_FAILURES.append(json.dumps(seen)[:300])
        time.sleep(0.5)
    raise SystemExit("read failed 20 times: " + READ_FAILURES[-1])


TOKEN = re.compile(r"probe (t\d{5}[a-z]) lands whole")


def verify(root, tokens, kills_allowed, hosted, live_server=None):
    """Compares the note, the write log, the index and git; returns the disagreements."""
    wrong, info = ["a read failed: " + f for f in READ_FAILURES], {}
    READ_FAILURES.clear()
    data = note_bytes(root)
    text = data.decode("utf-8", "replace")
    current = checksum_of(data)
    lines = [l for l in text.split("\n") if l.startswith("- [")]
    good_line = re.compile(r"^- \[fact\] probe t\d{5}[a-z] lands whole #stated \(by:bot-a@[0-9a-f]{8} \d{4}-\d\d-\d\d\) \(unsourced - owner fiat, agent\) \(\d{4}-\d\d-\d\d\)$")
    for l in lines:
        if not good_line.match(l):
            wrong.append("a line of the note is not one whole line: %r" % l[:120])
    in_note = {}
    for l in lines:
        for t in TOKEN.findall(l):
            in_note[t] = in_note.get(t, 0) + 1
    for t in tokens:
        if in_note.get(t, 0) != 1:
            wrong.append("token %s is in the note %d times (want exactly 1)" % (t, in_note.get(t, 0)))
    extra = set(in_note) - set(tokens)
    if extra:
        wrong.append("tokens no round sent are in the note: %s" % sorted(extra)[:5])

    # The write log: one chain of checksums from creation to the file.
    entries, torn = read_log(root)
    info["log entries"], info["torn log lines"] = len(entries), torn
    mine = [e for e in entries if e.get("note") == NOTE]
    befores = set(e["before"] for e in mine if e.get("before"))
    by_before = {}
    for e in mine:
        by_before.setdefault(e.get("before"), []).append(e)
    chain, state, steps = [], None, 0
    while steps <= len(mine):
        group = by_before.get(state, [])
        nxt = [e for e in group if e["after"] == current or e["after"] in befores]
        afters = set(e["after"] for e in nxt)
        if not nxt:
            break
        if len(afters) != 1:
            wrong.append("the log forks at %s: %d witnessed next states" % (state, len(afters)))
            break
        chain.append(nxt)
        state = nxt[0]["after"]
        steps += 1
        if state == current:
            break
    if state != current:
        wrong.append("the log's checksum chain does not end in the note (stopped after %d steps)" % len(chain))
    landed = [g for g in chain]
    chain_tokens = []
    for group in landed:
        toks = set()
        for e in group:
            for l in e["lines"]:
                toks.update(TOKEN.findall(l))
        chain_tokens.extend(sorted(toks))
    if sorted(chain_tokens) != sorted(in_note):
        wrong.append("the tokens along the log's chain are not the note's: %d on the chain, %d in the note"
                     % (len(chain_tokens), len(in_note)))
    on_chain = set(e["id"] for g in landed for e in g)
    abandoned = [e for e in mine if e["id"] not in on_chain]
    duplicates = sum(len(g) - 1 for g in landed)
    info["landed writes"], info["abandoned entries"], info["same-state twins"] = len(landed), len(abandoned), duplicates
    if not kills_allowed and (abandoned or duplicates):
        wrong.append("%d abandoned log entries and %d twin entries, with no process killed" % (len(abandoned), duplicates))
    # Which entry the contract credits: of twins (same before, after, lines), the later in log order.
    def order(e):
        return (e["time"] if isinstance(e["time"], (int, float)) else e["time"], e["id"].split(".")[0], int(e["id"].split(".")[1]))
    credited = {}
    for group in landed:
        group = sorted(group, key=lambda e: e["time"])
        last = group[-1]
        for t in set(t for l in last["lines"] for t in TOKEN.findall(l)):
            credited[t] = (last["id"], [e["id"] for e in group])

    # The index: a sync, then status counts and a literal search per token.
    if live_server is None:
        done = exograph("sync", "--root", root, "--no-fetch")
        if done.returncode != 0:
            wrong.append("exograph sync failed: " + (done.stdout + done.stderr)[:300])
    asker = Stdio(root, "asker")
    deadline = time.time() + 120
    while True:
        status = asker.tool("status", {})
        counted = status.get("vault", {})
        if counted.get("lines") == len(lines) and counted.get("notes") == 1:
            break
        if time.time() > deadline:
            wrong.append("the index counts %s lines in %s notes; the files hold %d in 1" % (counted.get("lines"), counted.get("notes"), len(lines)))
            break
        time.sleep(0.5)
    positions = dict((t, i + 1) for i, l in enumerate(text.split("\n")) for t in TOKEN.findall(l))
    credit_wrong = []
    for t in tokens:
        found = asker.tool("search", {"query": "probe %s lands" % t, "mode": "literal", "scope": ["notes"], "verbosity": "detailed"})
        hits = found.get("hits") or []
        if len(hits) != 1 or hits[0]["loc"]["lines"][0] != positions.get(t) or hits[0]["loc"]["checksum"] != current:
            wrong.append("search for %s: %d hits, want 1 at line %s" % (t, len(hits), positions.get(t)))
            continue
        got = hits[0]["line"].get("write_id")
        twins = credited.get(t, (None, []))[1]
        if t in RETRY_IDS and got != RETRY_IDS[t]:
            credit_wrong.append((t, got, RETRY_IDS[t], twins))
    asker.close()
    info["credited to an abandoned twin"] = len(credit_wrong)
    for t, got, want, twins in credit_wrong:
        wrong.append("CREDIT: the line of %s was written by the retry %s, and the index credits it to %s (log entries from that state: %s)"
                     % (t, want, got, twins))

    # Leftovers and git.
    vault = os.path.join(root, VAULT)
    left = glob.glob(os.path.join(vault, ".git/*.lock")) + glob.glob(os.path.join(vault, ".git/refs/**/*.lock"), recursive=True)
    for top, dirs, files in os.walk(vault):
        if top == os.path.join(vault, ".git"):
            dirs[:] = []
            continue
        left += [os.path.join(top, f) for f in files if f.endswith(".tmp")]
    for path in left:
        wrong.append("left behind: " + os.path.relpath(path, vault))
    if hosted:
        ids = sorted(e["id"] for g in landed for e in g)
        deadline = time.time() + 60
        while True:
            log = subprocess.run(["git", "-C", vault, "log", "--all", "--format=%B"], capture_output=True, text=True).stdout
            named = set(l.split(": ", 1)[1] for l in log.split("\n") if l.startswith("Exograph-Write: "))
            dirty = subprocess.run(["git", "-C", vault, "status", "--porcelain"], capture_output=True, text=True).stdout
            missing = [i for i in ids if i not in named]
            if (not missing and dirty == "") or time.time() > deadline:
                break
            time.sleep(0.5)
        if missing:
            wrong.append("%d landed write ids are in no commit" % len(missing))
        if dirty:
            wrong.append("the vault has uncommitted changes: " + dirty[:200])
        info["commits"] = subprocess.run(["git", "-C", vault, "rev-list", "--all", "--count"], capture_output=True, text=True).stdout.strip()
    return wrong, info


def judge_retry(root, answer, token, before, latency, outcomes, wrong, label):
    mode = label.split("(")[-1].rstrip(")")
    """A retry with the checksum the aborted write expected: it lands when the aborted
    write did not, and is `stale_checksum` naming the current checksum when it did."""
    n = count_token(root, token)
    if latency > 10:
        wrong.append("%s: the retry took %.1f s" % (label, latency))
    if "error" in answer:
        code = answer["error"].get("code")
        if code == "stale_checksum":
            k = mode + ": aborted write landed, retry stale"
            outcomes[k] = outcomes.get(k, 0) + 1
            if answer["error"].get("checksum") != checksum_of(note_bytes(root)):
                wrong.append("%s: stale_checksum names %s, the note is %s" % (label, answer["error"].get("checksum"), checksum_of(note_bytes(root))))
        else:
            outcomes["retry failed: " + str(code)] = outcomes.get("retry failed: " + str(code), 0) + 1
            wrong.append("%s: the retry failed: %s" % (label, json.dumps(answer)[:300]))
    else:
        k = mode + ": aborted write did not land, retry written"
        outcomes[k] = outcomes.get(k, 0) + 1
        RETRY_IDS[token] = answer.get("write_id")
    if n != 1:
        wrong.append("%s: after the retry token %s is in the note %d times" % (label, token, n))


# ---------------------------------------------------------------------------- arrangements

def make_root(name, hosted):
    root = os.path.join(WORK, name, "root")
    os.makedirs(root)
    with open(os.path.join(root, "exograph.toml"), "w") as config:
        config.write(CONFIG + ("\n[hosted]\ncommit_seconds = 1\n" if hosted else ""))
    return root


def http_cancels(rounds):
    root = make_root("http", True)
    process, address = start_http(root, "http")
    cred = issue(root)
    control, aborter = Http(address, cred), Http(address, cred)
    first = control.tool("note_append", append_args("t00000a", None, "Ledger"))
    tokens, wrong, outcomes, modes = ["t00000a"], [], {}, {}
    # How long one write takes here: the delays are spread over that window.
    started = time.time()
    seen = read_note(control)
    w = control.tool("note_append", append_args("t00000b", seen["loc"]["checksum"]))
    tokens.append("t00000b")
    window = max(0.005, time.time() - started)
    session_lost = 0
    kinds = ["headers", "half-body", "body-close", "body-delay", "body-reset", "answer-head", "mcp-cancel", "none"]
    for i in range(1, rounds + 1):
        mode = kinds[i % len(kinds)]
        modes[mode] = modes.get(mode, 0) + 1
        token = "t%05dc" % i
        tokens.append(token)
        seen = read_note(control)
        before = seen["loc"]["checksum"]
        delay = rng.uniform(0, 1.5 * window)
        try:
            abort_http(aborter, mode, append_args(token, before), delay)
        except OSError as e:
            outcomes["abort socket error"] = outcomes.get("abort socket error", 0) + 1
        if rng.random() < 0.5:
            time.sleep(rng.uniform(0, window))
        t0 = time.time()
        answer = control.tool("note_append", append_args(token, before))
        judge_retry(root, answer, token, before, time.time() - t0, outcomes, wrong, "http round %d (%s)" % (i, mode))
        # Is the abandoned session still usable?
        if i % 25 == 0:
            probe = aborter.tool("status", {})
            if "error" in probe:
                session_lost += 1
                aborter = Http(address, cred)
    time.sleep(1.0)
    seen = read_note(control)
    final = control.tool("note_append", append_args("t99999z", seen["loc"]["checksum"]))
    tokens.append("t99999z")
    if "error" in final:
        wrong.append("the final write failed: %s" % json.dumps(final)[:300])
    more, info = verify(root, tokens, False, True, live_server=process)
    wrong += more
    info["abort modes"] = modes
    info["write window (s)"] = round(window, 4)
    info["aborting session lost"] = session_lost
    if process.poll() is not None:
        wrong.append("the HTTP server exited during the run")
    return wrong, outcomes, info


def stdio_cancels(rounds):
    root = make_root("stdio", False)
    s = Stdio(root, "seed")
    s.tool("note_append", append_args("t00000a", None, "Ledger"))
    started = time.time()
    seen = read_note(s)
    s.tool("note_append", append_args("t00000b", seen["loc"]["checksum"]))
    window = max(0.005, time.time() - started)
    s.close()
    tokens, wrong, outcomes, modes, answered, no_exit = ["t00000a", "t00000b"], [], {}, {}, {}, 0
    kinds = ["midframe", "eof", "eof-delay", "no-newline", "term", "int", "mcp-cancel"]
    for i in range(1, rounds + 1):
        mode = kinds[i % len(kinds)]
        modes[mode] = modes.get(mode, 0) + 1
        token = "t%05dc" % i
        tokens.append(token)
        victim = Stdio(root, "victim")
        seen = read_note(victim)
        before = seen["loc"]["checksum"]
        victim.id += 1
        frame = (json.dumps({"jsonrpc": "2.0", "id": victim.id, "method": "tools/call",
                             "params": {"name": "note_append", "arguments": append_args(token, before)}}) + "\n").encode()
        delay = rng.uniform(0, 1.5 * window)
        try:
            if mode == "midframe":
                victim.send_raw(frame[: len(frame) // 2])
                victim.process.stdin.close()
            elif mode == "eof":
                victim.send_raw(frame)
                victim.process.stdin.close()
            elif mode == "eof-delay":
                victim.send_raw(frame)
                time.sleep(delay)
                victim.process.stdin.close()
            elif mode == "no-newline":
                victim.send_raw(frame[:-1])
                victim.process.stdin.close()
            elif mode in ("term", "int"):
                victim.send_raw(frame)
                time.sleep(delay)
                victim.process.send_signal(signal.SIGTERM if mode == "term" else signal.SIGINT)
            elif mode == "mcp-cancel":
                victim.send_raw(frame)
                time.sleep(delay)
                victim.send({"jsonrpc": "2.0", "method": "notifications/cancelled",
                             "params": {"requestId": victim.id, "reason": "audit"}})
                victim.process.stdin.close()
        except OSError:
            outcomes["victim pipe error"] = outcomes.get("victim pipe error", 0) + 1
        got = False
        try:
            rest = victim.process.stdout.read()
            got = b'"id":%d' % victim.id in rest
        except OSError:
            pass
        try:
            victim.process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            no_exit += 1
            victim.process.kill()
            victim.process.wait()
        key = "%s: answered" % mode if got else "%s: no answer" % mode
        answered[key] = answered.get(key, 0) + 1
        t0 = time.time()
        r = Stdio(root, "retry")
        answer = r.tool("note_append", append_args(token, before))
        latency = time.time() - t0
        if not r.close():
            no_exit += 1
        judge_retry(root, answer, token, before, latency, outcomes, wrong, "stdio round %d (%s)" % (i, mode))
    s = Stdio(root, "final")
    seen = read_note(s)
    final = s.tool("note_append", append_args("t99999z", seen["loc"]["checksum"]))
    s.close()
    tokens.append("t99999z")
    if "error" in final:
        wrong.append("the final write failed: %s" % json.dumps(final)[:300])
    if no_exit:
        wrong.append("%d server processes did not exit within 30 s of EOF" % no_exit)
    more, info = verify(root, tokens, True, False)
    wrong += more
    info["abort modes"] = modes
    info["answers seen before exit"] = answered
    info["write window (s)"] = round(window, 4)
    return wrong, outcomes, info


def http_signals(rounds):
    root = make_root("http-signal", True)
    cred = issue(root)
    process, address = start_http(root, "sig-0")
    control = Http(address, cred)
    control.tool("note_append", append_args("t00000a", None, "Ledger"))
    started = time.time()
    seen = read_note(control)
    control.tool("note_append", append_args("t00000b", seen["loc"]["checksum"]))
    window = max(0.005, time.time() - started)
    tokens, wrong, outcomes, no_exit = ["t00000a", "t00000b"], [], {}, 0
    for i in range(1, rounds + 1):
        mode = ["term", "int"][i % 2]
        token = "t%05dc" % i
        tokens.append(token)
        seen = read_note(control)
        before = seen["loc"]["checksum"]
        head, body, _ = control.raw_call(append_args(token, before))
        sock = control.connect()
        sock.sendall(head + body)
        time.sleep(rng.uniform(0, 1.5 * window))
        process.send_signal(signal.SIGTERM if mode == "term" else signal.SIGINT)
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            no_exit += 1
            process.kill()
            process.wait()
        sock.close()
        process, address = start_http(root, "sig-%d" % i)
        control = Http(address, cred)
        t0 = time.time()
        answer = control.tool("note_append", append_args(token, before))
        judge_retry(root, answer, token, before, time.time() - t0, outcomes, wrong, "http-signal round %d (%s)" % (i, mode))
    seen = read_note(control)
    final = control.tool("note_append", append_args("t99999z", seen["loc"]["checksum"]))
    tokens.append("t99999z")
    if "error" in final:
        wrong.append("the final write failed: %s" % json.dumps(final)[:300])
    if no_exit:
        wrong.append("%d HTTP server processes did not exit within 30 s of a signal" % no_exit)
    more, info = verify(root, tokens, True, True, live_server=process)
    wrong += more
    info["write window (s)"] = round(window, 4)
    return wrong, outcomes, info


def http_group_signals(rounds):
    """As a terminal's Ctrl-C does: SIGINT (or SIGTERM) to the server's whole process
    group, git children included, at a time when a hosted commit (every second) may be
    running, with writes before it."""
    root = make_root("http-group", True)
    cred = issue(root)
    process, address = start_http(root, "grp-0", True)
    control = Http(address, cred)
    control.tool("note_append", append_args("t00000a", None, "Ledger"))
    tokens, wrong, outcomes, no_exit = ["t00000a"], [], {}, 0
    for i in range(1, rounds + 1):
        mode = ["group-int", "group-term"][i % 2]
        # Two writes that land, then one more sent and abandoned by the signal.
        for k in "ab":
            seen = read_note(control)
            t = "t%05d%s" % (i, k)
            answer = control.tool("note_append", append_args(t, seen["loc"]["checksum"]))
            tokens.append(t)
            if "error" in answer:
                wrong.append("http-group round %d: an ordinary write failed: %s" % (i, json.dumps(answer)[:300]))
        time.sleep(rng.uniform(0.6, 1.4))
        token = "t%05dc" % i
        tokens.append(token)
        seen = read_note(control)
        before = seen["loc"]["checksum"]
        head, body, _ = control.raw_call(append_args(token, before))
        sock = control.connect()
        sock.sendall(head + body)
        time.sleep(rng.uniform(0, 0.03))
        os.killpg(process.pid, signal.SIGINT if mode == "group-int" else signal.SIGTERM)
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            no_exit += 1
            process.kill()
            process.wait()
        sock.close()
        vault = os.path.join(root, VAULT)
        stale = glob.glob(os.path.join(vault, ".git/*.lock"))
        if stale:
            k = "git lock left after the signal"
            outcomes[k] = outcomes.get(k, 0) + 1
        process, address = start_http(root, "grp-%d" % i, True)
        control = Http(address, cred)
        t0 = time.time()
        answer = control.tool("note_append", append_args(token, before))
        judge_retry(root, answer, token, before, time.time() - t0, outcomes, wrong, "http-group round %d (%s)" % (i, mode))
    seen = read_note(control)
    final = control.tool("note_append", append_args("t99999z", seen["loc"]["checksum"]))
    tokens.append("t99999z")
    if "error" in final:
        wrong.append("the final write failed: %s" % json.dumps(final)[:300])
    if no_exit:
        wrong.append("%d HTTP server processes did not exit within 30 s of a signal" % no_exit)
    more, info = verify(root, tokens, True, True, live_server=process)
    wrong += more
    return wrong, outcomes, info


def stop_all():
    for process in STARTED:
        if process.poll() is None:
            try:
                if process.stdin:
                    process.stdin.close()
            except OSError:
                pass
            process.terminate()
    for process in STARTED:
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()


def main():
    names = ["http", "stdio", "http-signal", "http-group"] if ARRANGEMENT == "all" else [ARRANGEMENT]
    failed = False
    for name in names:
        t0 = time.time()
        RETRY_IDS.clear()
        try:
            run = {"http": http_cancels, "stdio": stdio_cancels, "http-signal": http_signals,
                   "http-group": http_group_signals}[name]
            n = {"http-signal": max(1, ROUNDS // 3), "http-group": max(1, ROUNDS // 10)}.get(name, ROUNDS)
            wrong, outcomes, info = run(n)
        finally:
            stop_all()
        print("03b %s: %s" % (name, json.dumps(outcomes, sort_keys=True)))
        print("03b %s: %s" % (name, json.dumps(info, sort_keys=True)))
        print("03b %s: %d disagreements, %.0f s" % (name, len(wrong), time.time() - t0))
        for w in wrong[:40]:
            print("    " + w)
        failed = failed or bool(wrong)
    sys.exit(1 if failed else 0)


main()
PY
