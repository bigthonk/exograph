#!/usr/bin/env bash
# Audit P0, check 0.6, run B: two writers on one note, in arrangements of several
# processes. Written against commit 82c8c3f.
#
#   06b-writers.sh <path to the exograph binary> [arrangement] [rounds]
#
# arrangement: call | stdio | http | http-one-session | mixed | all   (default all)
# rounds:      default 1000 (or $AUDIT_06B_ITERATIONS)
#
#   call              two `exograph call` processes started at the same instant
#   stdio             two `exograph serve` processes on one root (one holds the
#                     indexer lease, the other is a reader)
#   http              one `exograph serve --http` process, two credentials, two sessions,
#                     two requests at the same instant
#   http-one-session  the same server, both requests in one session
#   mixed             one stdio server and one HTTP server on one root (in each
#                     round one of the two, picked at random, waits up to 2 ms, or
#                     the same writer would win nearly every round)
#
# In every round both writers read the note's checksum, then both append a line with a
# token of its own and that checksum, at the same instant. After the rounds the same is
# done for creating a note (the one write that takes no checksum): a fifth as many
# rounds, both writers creating the same new note.
#
# Then the vault is compared with what the writers were told:
#   - the note holds the line of every accepted write once and whole, nothing of a
#     refused write, and no other line;
#   - the accepted writes form one chain of checksums ending in the file;
#   - the write log has one entry per accepted write, equal to the answer, and none for
#     a refused write;
#   - there is one author record per author that wrote;
#   - the index counts the lines of the files, and a search finds every accepted line
#     once, where it is, and no refused line;
#   - the vault's git: no commit in local mode; in hosted mode every accepted write id
#     in exactly one commit, nothing left uncommitted, HEAD holding the files.
#
# Prints the count of every outcome per arrangement. Exits 1 when anything disagrees
# (a defect reproduces), 0 when nothing does. Works in a mktemp -d directory, binds
# 127.0.0.1 on a port the system picks, and stops every process it started.
set -u
BIN=${1:?usage: 06b-writers.sh <path to the exograph binary> [arrangement] [rounds]}
ARRANGEMENT=${2:-all}
ROUNDS=${3:-${AUDIT_06B_ITERATIONS:-1000}}
BIN=$(cd "$(dirname "$BIN")" && pwd)/$(basename "$BIN")
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

cat > "$WORK/driver.py" <<'PY'
import glob, hashlib, http.client, json, os, random, subprocess, sys, threading, time
from concurrent.futures import ThreadPoolExecutor

BIN, WORK, ARRANGEMENT, ROUNDS = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
CONFIG = """schema = 2
organisation = "acme"

[people.alex]

[agents.bot-a]
owner = "person:alex"

[agents.bot-b]
owner = "person:alex"
"""
VAULT = "vaults/person/alex"
STARTED = []


def observation(token):
    return {"category": "fact", "text": "probe %s lands whole" % token,
            "provenance": "stated", "unsourced": "agent"}


def exograph(*args, timeout=600):
    return subprocess.run([BIN] + list(args), capture_output=True, text=True, timeout=timeout)


class Call:
    """Every tool call is one `exograph call` process."""
    def __init__(self, root, agent):
        self.root, self.agent, self.kind = root, agent, "call"

    def tool(self, name, args):
        done = exograph("call", "--root", self.root, "--as", "agent:" + self.agent,
                        "--for", "person:alex", name, json.dumps(args))
        try:
            return json.loads(done.stdout)
        except ValueError:
            return {"error": {"code": "no answer", "message": (done.stdout + done.stderr)[:300]}}


class Stdio:
    """One `exograph serve` process and its MCP session over stdio."""
    def __init__(self, root, agent):
        self.kind, self.id = "stdio", 0
        self.log = open(os.path.join(WORK, "stdio-%s-%d.log" % (agent, len(STARTED))), "w")
        self.process = subprocess.Popen(
            [BIN, "serve", "--root", root, "--as", "agent:" + agent, "--for", "person:alex"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log, text=True, bufsize=1)
        STARTED.append(self.process)
        self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "audit-06b", "version": "1"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def send(self, message):
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()

    def request(self, method, params):
        self.id += 1
        self.send({"jsonrpc": "2.0", "id": self.id, "method": method, "params": params})
        while True:
            line = self.process.stdout.readline()
            if not line:
                raise RuntimeError("the stdio server closed its output")
            frame = json.loads(line)
            if frame.get("id") == self.id:
                return frame

    def tool(self, name, args):
        frame = self.request("tools/call", {"name": name, "arguments": args})
        if "error" in frame:
            return {"error": {"code": "protocol", "message": json.dumps(frame["error"])[:300]}}
        return frame["result"]["structuredContent"]


def start_http(root):
    """Starts `exograph serve --http 127.0.0.1:0`; returns the address and the log path."""
    path = os.path.join(WORK, "http-%d.log" % len(STARTED))
    process = subprocess.Popen([BIN, "serve", "--root", root, "--http", "127.0.0.1:0"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=open(path, "w"))
    STARTED.append(process)
    deadline = time.time() + 120
    while time.time() < deadline:
        for line in open(path):
            if " over HTTP at http://" in line:
                return line.split(" over HTTP at http://")[1].strip().replace("/mcp", ""), path
        time.sleep(0.05)
    raise RuntimeError("the HTTP server did not say where it listens: " + open(path).read())


def issue(root, agent):
    done = exograph("credential", "issue", "--root", root, "--as", "agent:" + agent,
                    "--for", "person:alex")
    return json.loads(done.stdout)["token"]


class Http:
    """One MCP session over HTTP. Safe to call from two threads at once."""
    def __init__(self, address, token):
        self.kind, self.address, self.token = "http", address, token
        self.session, self.id, self.lock = None, 0, threading.Lock()
        status, _ = self.post("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                              "clientInfo": {"name": "audit-06b", "version": "1"}})
        if status != 200:
            raise RuntimeError("initialize answered %s" % status)
        self.post("notifications/initialized", None, notification=True)

    def post(self, method, params, notification=False):
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        wanted = None
        if not notification:
            with self.lock:
                self.id += 1
                wanted = self.id
            message["id"] = wanted
        headers = {"Authorization": "Bearer " + self.token, "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream", "Connection": "close"}
        if self.session:
            headers["Mcp-Session-Id"] = self.session
            headers["MCP-Protocol-Version"] = "2025-06-18"
        host, port = self.address.rsplit(":", 1)
        connection = http.client.HTTPConnection(host, int(port), timeout=600)
        connection.request("POST", "/mcp", body=json.dumps(message), headers=headers)
        answer = connection.getresponse()
        if self.session is None and answer.getheader("mcp-session-id"):
            self.session = answer.getheader("mcp-session-id")
        found = None
        if wanted is not None and answer.status == 200:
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
        connection.close()
        return answer.status, found

    def tool(self, name, args):
        status, frame = self.post("tools/call", {"name": name, "arguments": args})
        if frame is None or "result" not in frame:
            return {"error": {"code": "http %s" % status, "message": json.dumps(frame)[:300]}}
        return frame["result"]["structuredContent"]


def attempt(writer, note, token, expected, title=None):
    args = {"note": note, "verbosity": "detailed", "observations": [observation(token)]}
    if expected is not None:
        args["expected_checksum"] = expected
    if title is not None:
        args["title"] = title
    answer = writer.tool("note_append", args)
    made = {"note": note, "token": token, "expected": expected, "via": writer.kind}
    if "error" in answer:
        made["code"] = answer["error"].get("code", "?")
        made["message"] = answer["error"].get("message", "")
    else:
        made["code"] = "written"
        made.update(checksum=answer["checksum"], write_id=answer["write_id"],
                    author=answer["author"]["id"], text=answer["text"])
    return made


def rounds_of(writers, rounds, note, creating, head_start=0.0):
    """Both writers, one thread each, `rounds` times at the same instant. With
    `head_start`, one of the two, picked per round, waits a random time up to that many
    seconds first: a stdio call and an HTTP call do not take the same time to reach the
    lock, and without it the same writer wins nearly every round."""
    gate = threading.Barrier(2)
    made = [[], []]

    def work(index):
        writer, tag = writers[index], "ab"[index]
        try:
            for round_ in range(rounds):
                coin = random.Random(round_)
                wait = coin.uniform(0, head_start) if head_start and index == coin.randrange(2) else 0
                if creating:
                    token = "c%s%06dx" % (tag, round_)
                    gate.wait()
                    time.sleep(wait)
                    made[index].append(attempt(writer, "race/n%06d.md" % round_, token, None,
                                               "Race %06d" % round_))
                    continue
                token = "q%s%06dx" % (tag, round_)
                gate.wait()
                seen = writer.tool("read", {"note": note})
                gate.wait()
                time.sleep(wait)
                if "error" in seen:
                    made[index].append({"note": note, "token": token, "expected": None,
                                        "code": "the read before it failed: " + seen["error"].get("code", "?"),
                                        "message": seen["error"].get("message", "")})
                else:
                    made[index].append(attempt(writer, note, token, seen["loc"]["checksum"]))
        except BaseException as error:
            gate.abort()
            made[index].append({"note": note, "token": "none", "expected": None,
                                "code": "the driver failed: %r" % (error,), "message": ""})

    threads = [threading.Thread(target=work, args=(i,)) for i in (0, 1)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    tally = {}
    for a, b in zip(made[0], made[1]):
        key = "A %s, B %s" % (a["code"], b["code"])
        tally[key] = tally.get(key, 0) + 1
    return made[0] + made[1], tally


def git(vault, *args):
    done = subprocess.run(["git", "-C", vault] + list(args), capture_output=True, text=True)
    return done.returncode == 0, done.stdout + done.stderr


def disagreements(root, attempts, hosted, live_indexer):
    wrong = []
    vault = os.path.join(root, VAULT)
    by_note = {}
    for made in attempts:
        by_note.setdefault(made["note"], []).append(made)

    # 1. The notes.
    lines_in_vault, where = 0, {}
    for note, calls in sorted(by_note.items()):
        try:
            data = open(os.path.join(vault, note), "rb").read()
        except OSError:
            data = b""
        text = data.decode("utf-8", "replace")
        checksum = "sha256:" + hashlib.sha256(data).hexdigest()
        lines = text.split("\n")
        in_file = sorted(l for l in lines if l.startswith("- ["))
        lines_in_vault += len(in_file)
        accepted, chain = [], {}
        for made in calls:
            if made["code"] == "written":
                accepted.extend(made["text"])
                if made["expected"] in chain:
                    wrong.append("%s: two writes that expected %s were both accepted" % (note, made["expected"]))
                chain[made["expected"]] = made["checksum"]
                at = [i + 1 for i, l in enumerate(lines) if made["token"] in l]
                if at:
                    where[made["token"]] = (note, at[0], checksum)
                else:
                    wrong.append("%s: DATA LOSS: %s was reported written and is not in the note" % (note, made["token"]))
            elif made["token"] in text:
                wrong.append("%s: WRONG ANSWER: %s was refused (%s) and is in the note" % (note, made["token"], made["code"]))
        accepted.sort()
        if in_file != accepted:
            wrong.append("%s: the note's lines are not the accepted lines, each once: %d in the note, %d accepted, %d only in the note (torn, foreign or duplicated), %d only accepted (lost)"
                         % (note, len(in_file), len(accepted), len(set(in_file) - set(accepted)), len(set(accepted) - set(in_file))))
        at, steps = None, 0
        while at in chain and steps <= len(chain):
            at = chain[at]
            steps += 1
        if steps != len(chain) or (at is not None and at != checksum):
            wrong.append("%s: the accepted writes do not form one chain ending in the file (%d of %d steps)" % (note, steps, len(chain)))

    # 2. The write log.
    logged = {}
    entries = 0
    for path in glob.glob(os.path.join(vault, ".exograph/writes/*/*.jsonl")):
        for line in open(path):
            try:
                entry = json.loads(line)
            except ValueError:
                wrong.append("a line of the write log %s is not whole" % os.path.basename(path))
                continue
            entries += 1
            logged.setdefault(entry.get("id"), []).append(entry)
    accepted_ids, authors = 0, set()
    for made in attempts:
        if made["code"] != "written":
            continue
        accepted_ids += 1
        authors.add(made["author"])
        found = logged.get(made["write_id"], [])
        if len(found) != 1:
            wrong.append("%d log entries have the id %s" % (len(found), made["write_id"]))
        else:
            entry = found[0]
            if not (entry["note"] == made["note"] and entry["after"] == made["checksum"]
                    and entry["before"] == made["expected"] and entry["lines"] == made["text"]
                    and entry["author"] == made["author"]):
                wrong.append("the log entry %s differs from the answer the writer got" % made["write_id"])
    if entries != accepted_ids:
        wrong.append("the log holds %d entries for %d accepted writes" % (entries, accepted_ids))

    # 3. The author records.
    records = set()
    for path in glob.glob(os.path.join(vault, ".exograph/authors/*")):
        text = open(path).read()
        if not (text.startswith("---\ntype: author\n") and text.endswith("---\n")):
            wrong.append("the author record %s is not whole" % os.path.basename(path))
        records.add(os.path.basename(path))
    if records != set(a + ".md" for a in authors):
        wrong.append("author records %s, authors that wrote %s" % (sorted(records), sorted(authors)))

    # 4. The index. With a live server the server's own indexer must catch up; with
    # none, `exograph sync` is run once.
    asker = Call(root, "bot-a")
    if not live_indexer:
        done = exograph("sync", "--root", root, "--no-fetch")
        if done.returncode != 0:
            wrong.append("exograph sync failed: " + (done.stdout + done.stderr)[:300])
    deadline, status = time.time() + 120, {}
    while True:
        status = asker.tool("status", {})
        counted = status.get("vault", {})
        if counted.get("lines") == lines_in_vault and counted.get("notes") == len(by_note):
            break
        if time.time() > deadline:
            wrong.append("the index counts %s lines in %s notes after 120 s; the files hold %d in %d"
                         % (counted.get("lines"), counted.get("notes"), lines_in_vault, len(by_note)))
            break
        time.sleep(0.5)

    def search(made):
        found = asker.tool("search", {"query": made["token"], "mode": "literal", "scope": ["notes"]})
        hits = found.get("hits")
        if hits is None:
            return "search for %s failed: %s" % (made["token"], json.dumps(found)[:200])
        if made["code"] == "written":
            spot = where.get(made["token"])
            ok = (spot is not None and len(hits) == 1 and hits[0]["loc"]["note"] == spot[0]
                  and hits[0]["loc"]["lines"][0] == spot[1] and hits[0]["loc"]["checksum"] == spot[2])
        else:
            ok = len(hits) == 0
        return None if ok else "search for %s (%s) found %d hits: %s" % (
            made["token"], made["code"], len(hits), json.dumps(hits)[:300])

    with ThreadPoolExecutor(max_workers=6) as pool:
        wrong.extend(w for w in pool.map(search, [m for m in attempts if m["token"] != "none"]) if w)

    # 5. The vault's git.
    ok, output = git(vault, "fsck", "--no-progress")
    if not ok:
        wrong.append("git fsck fails in the vault: " + output[:300])
    if hosted and not any(m["code"] == "written" and m["via"] == "http" for m in attempts):
        # Contract 7.7: a hosted server is the only writer of its vaults. It commits a
        # vault when a write of its own marks it, and every vault it finds when it
        # starts; a vault that only another process wrote to is not committed until then.
        print("    git: no write over HTTP was accepted, so the hosted server had nothing to commit; not checked")
    elif hosted:
        ids = sorted(m["write_id"] for m in attempts if m["code"] == "written")
        deadline, named, dirty = time.time() + 120, [], "?"
        while True:
            _, log = git(vault, "log", "--all", "--format=%B")
            named = sorted(l.split(": ", 1)[1] for l in log.split("\n") if l.startswith("Exograph-Write: "))
            _, dirty = git(vault, "status", "--porcelain")
            if (named == ids and dirty == "") or time.time() > deadline:
                break
            time.sleep(0.5)
        if named != ids:
            wrong.append("commits name %d write ids (%d distinct); %d writes were accepted; %d accepted ids are in no commit"
                         % (len(named), len(set(named)), len(ids), len(set(ids) - set(named))))
        if dirty != "":
            wrong.append("the vault has uncommitted changes 120 s after the last write: " + dirty[:200])
        for note in by_note:
            done = subprocess.run(["git", "-C", vault, "show", "HEAD:" + note], capture_output=True)
            if done.stdout != open(os.path.join(vault, note), "rb").read():
                wrong.append("HEAD:%s is not the file" % note)
        # No commit holds half a write: every write a commit names has its lines in
        # the note as that commit holds it; and no commit holds a temporary file.
        text_of = dict((m["write_id"], m) for m in attempts if m["code"] == "written")
        _, commits = git(vault, "rev-list", "--all")
        halves = 0
        for commit in commits.split():
            _, body = git(vault, "show", "-s", "--format=%B", commit)
            for line in body.split("\n"):
                if not line.startswith("Exograph-Write: "):
                    continue
                made = text_of.get(line.split(": ", 1)[1])
                if made is None:
                    continue
                done = subprocess.run(["git", "-C", vault, "show", commit + ":" + made["note"]],
                                      capture_output=True, text=True, errors="replace")
                if not all(l in done.stdout.split("\n") for l in made["text"]):
                    halves += 1
        if halves:
            wrong.append("%d writes are named by a commit that does not hold their lines (half a write was committed)" % halves)
        _, paths = git(vault, "log", "--all", "--name-only", "--format=")
        temporary = sorted(set(p for p in paths.split("\n") if p.endswith(".tmp")))
        if temporary:
            wrong.append("%d temporary files of a writer are in the vault's history, such as %s" % (len(temporary), temporary[0]))
        print("    git: %d commits, %d write ids named, %d half writes, %d temporary files committed"
              % (len(commits.split()), len(named), halves, len(temporary)))
    else:
        _, count = git(vault, "rev-list", "--all", "--count")
        if count.strip() != "0":
            wrong.append("a local server never commits, and the vault has %s commits" % count.strip())
    for leftover in glob.glob(os.path.join(vault, ".git/*.lock")) + glob.glob(os.path.join(vault, "**/.*.tmp"), recursive=True):
        wrong.append("left behind: " + os.path.relpath(leftover, vault))
    return wrong


def stop_all():
    for process in STARTED:
        if process.stdin:
            try:
                process.stdin.close()
            except OSError:
                pass
        process.terminate()
    for process in STARTED:
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()
    del STARTED[:]


def arrangement(name):
    root = os.path.join(WORK, name, "root")
    os.makedirs(root)
    hosted = name in ("http", "http-one-session", "mixed")
    with open(os.path.join(root, "exograph.toml"), "w") as config:
        config.write(CONFIG + ("\n[hosted]\ncommit_seconds = 1\n" if hosted else ""))
    started = time.time()
    try:
        if name == "call":
            writers = [Call(root, "bot-a"), Call(root, "bot-b")]
        elif name == "stdio":
            writers = [Stdio(root, "bot-a"), Stdio(root, "bot-b")]
        elif name == "http":
            address, _ = start_http(root)
            writers = [Http(address, issue(root, "bot-a")), Http(address, issue(root, "bot-b"))]
        elif name == "http-one-session":
            address, _ = start_http(root)
            one = Http(address, issue(root, "bot-a"))
            writers = [one, one]
        elif name == "mixed":
            address, _ = start_http(root)
            writers = [Stdio(root, "bot-a"), Http(address, issue(root, "bot-b"))]
        else:
            raise SystemExit("no arrangement named " + name)
        note = "shared/ledger.md"
        seeds = [attempt(writers[0], "seed.md", "seed000000", None, "Seed"),
                 attempt(writers[0], note, "seed000001", None, "Ledger")]
        head_start = 0.002 if name == "mixed" else 0.0
        guarded, tally = rounds_of(writers, ROUNDS, note, False, head_start)
        created, tally_created = rounds_of(writers, max(1, ROUNDS // 5), note, True, head_start)
        attempts = seeds + guarded + created
        if hosted:
            # Contract 7.7: the hosted server commits a vault that a write of its own
            # marked. In "mixed" the last write may be the stdio server's, which the
            # hosted server does not see; one more write over HTTP marks the vault, so
            # that every accepted write is expected in a commit.
            http_writer = [w for w in writers if w.kind == "http"][0]
            attempts.append(attempt(http_writer, "flush.md", "flush000000", None, "Flush"))
        print("06b %s: %d rounds with the checksum each writer read: %s" % (name, ROUNDS, json.dumps(tally, sort_keys=True)))
        print("06b %s: %d rounds creating the same note: %s" % (name, max(1, ROUNDS // 5), json.dumps(tally_created, sort_keys=True)))
        wrong = disagreements(root, attempts, hosted, live_indexer=name != "call")
        # Of two writes that expect the same checksum exactly one succeeds (contract 5.2).
        both = sum(count for key, count in tally.items() if key == "A written, B written")
        none = sum(count for key, count in tally.items() if "written" not in key)
        if both or none:
            wrong.append("%d rounds accepted both writers and %d accepted neither; contract 5.2 says exactly one" % (both, none))
        for key in list(tally) + list(tally_created):
            for code in key.replace("A ", "").replace("B ", "").split(", "):
                if code not in ("written", "stale_checksum", "invalid_argument"):
                    wrong.append("an outcome that is neither written nor a refusal of the contract: " + key)
    finally:
        stop_all()
    print("06b %s: %d disagreements, %.0f s" % (name, len(wrong), time.time() - started))
    for line in wrong[:25]:
        print("    " + line)
    return len(wrong)


names = ["call", "stdio", "http", "http-one-session", "mixed"] if ARRANGEMENT == "all" else [ARRANGEMENT]
total = 0
for name in names:
    total += arrangement(name)
print("06b writers: %d disagreements in %d arrangement(s) of %d rounds" % (total, len(names), ROUNDS))
sys.exit(1 if total else 0)
PY

python3 -u "$WORK/driver.py" "$BIN" "$WORK" "$ARRANGEMENT" "$ROUNDS"
