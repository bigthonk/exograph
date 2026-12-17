#!/usr/bin/env bash
# Audit P0, check 0.6, run B: what happens to writes when something else works on the
# same root at the same time. Written against commit 82c8c3f.
#
#   06b-beside.sh <path to the exograph binary> [part] [notes]
#
# part:  git-hosted | git-local | stale-index-lock | kill | sync-call | sync-stdio | all
# notes: how many notes the server writes in the git and sync parts (default 1000, or
#        $AUDIT_06B_ITERATIONS)
#
#   git-hosted        a hosted server (it commits each vault every second) writes the
#                     notes over HTTP while "the owner" runs, in the vault's working tree
#                     and in a loop: git status; git add -A && git commit; git gc. At
#                     one third of the way the owner checks out another branch, at two
#                     thirds the first one again.
#   git-local         the same beside a stdio server, which never runs git in a vault.
#   stale-index-lock  .git/index.lock is created by hand in the vault of a hosted
#                     server, as a git that died leaves it. Is a write refused? Is the
#                     commit retried, how often, and is the file ever removed?
#   kill              a stdio server that holds the indexer lease is killed (SIGKILL)
#                     while a write is in flight, 30 times. How long is the next writer
#                     locked out, what is it told, is the note whole, and how long until
#                     a second server takes the lease over?
#   sync-call         `exograph sync` runs in a loop while two `exograph call` writers
#                     write; at the end the index must equal the files.
#   sync-stdio        the same beside a stdio server that holds the lease.
#
# Prints what it counted. Exits 1 when a defect reproduces (a lost, torn or foreign
# line; an accepted write that is nowhere; a lock file removed by the server; an index
# that does not equal the files), 0 when none does. Works in a mktemp -d directory,
# binds 127.0.0.1 on a port the system picks, and stops every process it started.
set -u
BIN=${1:?usage: 06b-beside.sh <path to the exograph binary> [part] [notes]}
PART=${2:-all}
NOTES=${3:-${AUDIT_06B_ITERATIONS:-1000}}
BIN=$(cd "$(dirname "$BIN")" && pwd)/$(basename "$BIN")
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

cat > "$WORK/driver.py" <<'PY'
import glob, hashlib, http.client, json, os, random, signal, subprocess, sys, threading, time

BIN, WORK, PART, NOTES = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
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
OWNER = ["-c", "user.name=owner", "-c", "user.email=owner@example.invalid", "-c", "commit.gpgsign=false"]


def observation(token):
    return {"category": "fact", "text": "probe %s lands whole" % token,
            "provenance": "stated", "unsourced": "agent"}


def exograph(*args, timeout=600):
    return subprocess.run([BIN] + list(args), capture_output=True, text=True, timeout=timeout)


class Call:
    """Every tool call is one `exograph call` process."""
    def __init__(self, root, agent):
        self.root, self.agent = root, agent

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
        self.id = 0
        self.log_path = os.path.join(WORK, "stdio-%s-%d.log" % (agent, random.getrandbits(32)))
        self.process = subprocess.Popen(
            [BIN, "serve", "--root", root, "--as", "agent:" + agent, "--for", "person:alex"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=open(self.log_path, "w"),
            text=True, bufsize=1)
        STARTED.append(self.process)
        self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "audit-06b", "version": "1"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def send(self, message):
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()

    def answer(self):
        while True:
            line = self.process.stdout.readline()
            if not line:
                raise RuntimeError("the stdio server closed its output")
            frame = json.loads(line)
            if frame.get("id") == self.id:
                return frame

    def request(self, method, params):
        self.id += 1
        self.send({"jsonrpc": "2.0", "id": self.id, "method": method, "params": params})
        return self.answer()

    def tool(self, name, args):
        frame = self.request("tools/call", {"name": name, "arguments": args})
        if "error" in frame:
            return {"error": {"code": "protocol", "message": json.dumps(frame["error"])[:300]}}
        return frame["result"]["structuredContent"]

    def tool_without_waiting(self, name, args):
        self.id += 1
        self.send({"jsonrpc": "2.0", "id": self.id, "method": "tools/call",
                   "params": {"name": name, "arguments": args}})


def start_http(root):
    path = os.path.join(WORK, "http-%d.log" % random.getrandbits(32))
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
    """One MCP session over HTTP."""
    def __init__(self, address, token):
        self.address, self.token, self.session, self.id = address, token, None, 0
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
            self.id += 1
            wanted = message["id"] = self.id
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
    made = {"note": note, "token": token, "expected": expected}
    if "error" in answer:
        made["code"] = answer["error"].get("code", "?")
        made["message"] = answer["error"].get("message", "")
    else:
        made["code"] = "written"
        made.update(checksum=answer["checksum"], write_id=answer["write_id"],
                    author=answer["author"]["id"], text=answer["text"])
    return made


def git(vault, *args):
    done = subprocess.run(["git", "-C", vault] + list(args), capture_output=True, text=True)
    return done.returncode == 0, done.stdout + done.stderr


def stop_all():
    for process in STARTED:
        if process.stdin:
            try:
                process.stdin.close()
            except OSError:
                pass
        if process.poll() is None:
            process.terminate()
    for process in STARTED:
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()
    del STARTED[:]


def new_root(name, hosted):
    root = os.path.join(WORK, name, "root")
    os.makedirs(root)
    with open(os.path.join(root, "exograph.toml"), "w") as config:
        config.write(CONFIG + ("\n[hosted]\ncommit_seconds = 1\n" if hosted else ""))
    return root


def tally_of(attempts):
    tally = {}
    for made in attempts:
        tally[made["code"]] = tally.get(made["code"], 0) + 1
    return tally


def probe_lines_everywhere(vault):
    """Every `probe` line of the working tree and of every branch: text -> where."""
    found = {}
    for path in glob.glob(os.path.join(vault, "**/*.md"), recursive=True):
        for line in open(path, errors="replace").read().split("\n"):
            if "probe " in line:
                found.setdefault(line, set()).add("working tree")
    _, branches = git(vault, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    for branch in branches.split():
        done = subprocess.run(["git", "-C", vault, "grep", "-h", "-e", "probe ", branch, "--", "*.md"],
                              capture_output=True, text=True, errors="replace")
        for line in done.stdout.split("\n"):
            if "probe " in line:
                found.setdefault(line, set()).add(branch)
    return found


def index_equals_files(root, attempts, wrong, live_indexer):
    """The index counts the lines of the working tree, and a search finds each accepted
    line that is in the working tree once, and no refused one."""
    vault = os.path.join(root, VAULT)
    asker = Call(root, "bot-a")
    if not live_indexer:
        done = exograph("sync", "--root", root, "--no-fetch")
        if done.returncode != 0:
            wrong.append("exograph sync failed: " + (done.stdout + done.stderr)[:300])
    notes = [p for p in glob.glob(os.path.join(vault, "**/*.md"), recursive=True)]
    in_tree = {}
    for path in notes:
        for number, line in enumerate(open(path, errors="replace").read().split("\n")):
            if line.startswith("- ["):
                in_tree[line] = (os.path.relpath(path, vault), number + 1)
    deadline = time.time() + 120
    while True:
        counted = asker.tool("status", {}).get("vault", {})
        if counted.get("lines") == len(in_tree) and counted.get("notes") == len(notes):
            break
        if time.time() > deadline:
            wrong.append("the index counts %s lines in %s notes after 120 s; the files hold %d in %d"
                         % (counted.get("lines"), counted.get("notes"), len(in_tree), len(notes)))
            break
        time.sleep(0.5)
    checked = 0
    sample = attempts if len(attempts) <= 400 else random.Random(6).sample(attempts, 400)
    for made in sample:
        found = asker.tool("search", {"query": made["token"], "mode": "literal", "scope": ["notes"]})
        hits = found.get("hits")
        if hits is None:
            wrong.append("search for %s failed: %s" % (made["token"], json.dumps(found)[:200]))
            continue
        spot = in_tree.get(made["text"][0]) if made["code"] == "written" else None
        if spot is None:
            ok = len(hits) == 0
        else:
            ok = len(hits) == 1 and hits[0]["loc"]["note"] == spot[0] and hits[0]["loc"]["lines"][0] == spot[1]
        checked += 1
        if not ok:
            wrong.append("search for %s (%s, %s in the working tree) found %d hits"
                         % (made["token"], made["code"], "is" if spot else "not", len(hits)))
    print("    index: %d lines in %d notes, equal to the files; %d searches checked"
          % (len(in_tree), len(notes), checked))


# ---------------------------------------------------------------------------
# git beside the server
# ---------------------------------------------------------------------------

def git_beside(name, hosted):
    root = new_root(name, hosted)
    vault = os.path.join(root, VAULT)
    wrong, log_path = [], None
    try:
        if hosted:
            address, log_path = start_http(root)
            writer = Http(address, issue(root, "bot-a"))
        else:
            writer = Stdio(root, "bot-a")
            log_path = writer.log_path
        attempts = [attempt(writer, "ledger.md", "seed000000", None, "Ledger")]
        # The owner makes the first commit and a second branch.
        deadline = time.time() + 60
        while not git(vault, "rev-parse", "--verify", "-q", "HEAD")[0] and time.time() < deadline:
            git(vault, *OWNER, "add", "-A")
            git(vault, *OWNER, "commit", "-q", "-m", "owner: first")
            time.sleep(0.2)
        _, first = git(vault, "symbolic-ref", "--short", "HEAD")
        first = first.strip()
        git(vault, "branch", "other")

        owner = {"status": [0, 0], "add": [0, 0], "commit": [0, 0], "gc": [0, 0], "checkout": [0, 0],
                 "lock errors": 0, "stop": False, "want": [], "samples": [], "switches": []}

        def run(kind, *args):
            ok, output = git(vault, *args)
            owner[kind][0 if ok else 1] += 1
            if not ok:
                if ".lock" in output:
                    owner["lock errors"] += 1
                if len(owner["samples"]) < 4:
                    owner["samples"].append("%s: %s" % (kind, " ".join(output.split())[:240]))
            return ok, output

        def add_and_commit():
            # `git add -A && git commit`, as the owner or a sync job runs it.
            if run("add", *OWNER, "add", "-A")[0]:
                run("commit", *OWNER, "commit", "-q", "--allow-empty", "-m", "owner: sync")

        def owner_loop():
            while not owner["stop"]:
                run("status", "status", "--porcelain")
                add_and_commit()
                run("gc", "gc", "-q")
                while owner["want"]:
                    # Commit, then switch at once; git refuses to switch over changes
                    # that are not committed, so this is tried until it goes through.
                    wanted = owner["want"].pop(0)
                    for again in range(40):
                        add_and_commit()
                        ok, output = run("checkout", "checkout", "-q", wanted)
                        if ok:
                            break
                    owner["switches"].append((wanted, ok, again + 1, " ".join(output.split())[:160]))

        thread = threading.Thread(target=owner_loop)
        thread.start()
        on_other = []
        for number in range(NOTES):
            if number == NOTES // 3:
                owner["want"].append("other")
            if number == 2 * NOTES // 3:
                owner["want"].append(first)
            made = attempt(writer, "g/n%06d.md" % number, "g%06dx" % number, None, "G %06d" % number)
            attempts.append(made)
            if number % 10 == 9:
                seen = writer.tool("read", {"note": "ledger.md"})
                if "error" in seen:
                    attempts.append({"note": "ledger.md", "token": "l%06dx" % number, "expected": None,
                                     "code": "read: " + seen["error"].get("code", "?"),
                                     "message": seen["error"].get("message", "")})
                else:
                    attempts.append(attempt(writer, "ledger.md", "l%06dx" % number, seen["loc"]["checksum"]))
        owner["stop"] = True
        thread.join()
        # The owner goes back to the first branch and commits what is left.
        git(vault, "checkout", "-q", first)
        if hosted:
            deadline = time.time() + 60
            while git(vault, "status", "--porcelain")[1].strip() and time.time() < deadline:
                time.sleep(0.5)
        git(vault, *OWNER, "add", "-A")
        git(vault, *OWNER, "commit", "-q", "-m", "owner: last")

        print("06b %s: %d calls: %s" % (name, len(attempts), json.dumps(tally_of(attempts), sort_keys=True)))
        failed = [m for m in attempts if m["code"] != "written"]
        for made in failed[:5]:
            print("    a write that failed: %s: %s: %s" % (made["note"], made["code"], made["message"][:160]))
        surfaced = [m for m in failed if "index.lock" in m.get("message", "") or "git" in m["code"]]
        print("    answers that mention index.lock or git: %d" % len(surfaced))
        print("    the owner's git, ok/failed: status %s, add %s, commit %s, gc %s, checkout %s; failures that name a lock file: %d"
              % (owner["status"], owner["add"], owner["commit"], owner["gc"], owner["checkout"], owner["lock errors"]))
        for sample in owner["samples"]:
            print("      a git command of the owner that failed: " + sample.replace(root, "<root>"))
        for wanted, ok, tries, output in owner["switches"]:
            print("    checkout %s mid-write: %s after %d tries %s" % (wanted, "ok" if ok else "FAILED", tries, output.replace(root, "<root>")))
        server_log = open(log_path).read()
        could_not = [l for l in server_log.split("\n") if "could not commit" in l]
        print("    server log: %d lines 'could not commit ... will retry', %d of them naming index.lock"
              % (len(could_not), sum(1 for l in could_not if "index.lock" in l)))
        if could_not:
            print("      the first: " + could_not[0][:260].replace(root, "<root>"))

        # Every accepted line is somewhere (the working tree or a branch), whole; no
        # refused line is anywhere; nothing else looks like a line of the writer.
        everywhere = probe_lines_everywhere(vault)
        accepted = {}
        for made in attempts:
            if made["code"] == "written":
                accepted[made["text"][0]] = made
        lost = [m for text, m in accepted.items() if text not in everywhere]
        foreign = [text for text in everywhere if text not in accepted]
        for made in lost[:5]:
            wrong.append("DATA LOSS: %s in %s was reported written and is in no branch and not in the working tree"
                         % (made["token"], made["note"]))
        if len(lost) > 5:
            wrong.append("... and %d more lost lines" % (len(lost) - 5))
        for text in foreign[:5]:
            wrong.append("a line that no accepted write made (torn, or of a refused write): %r in %s"
                         % (text[:120], sorted(everywhere[text])))
        only_other = sum(1 for text in accepted if everywhere.get(text) == {"other"})
        print("    accepted lines: %d; in the working tree or a branch: %d; only on the branch 'other': %d"
              % (len(accepted), len(accepted) - len(lost), only_other))
        # Evidence only, not counted as a disagreement: the owner's `git add -A` sees the
        # server's temporary files in the working tree. How many reached a commit, and
        # how many of those hold less than a whole note (no line ending at the end)?
        _, tmp_paths = git(vault, "log", "--all", "--diff-filter=A", "--name-only", "--format=%H")
        committed_tmp, partial_tmp, commit = 0, 0, None
        for entry in tmp_paths.split("\n"):
            if len(entry) == 40 and all(c in "0123456789abcdef" for c in entry):
                commit = entry
            elif entry.endswith(".tmp") and commit:
                committed_tmp += 1
                blob = subprocess.run(["git", "-C", vault, "show", "%s:%s" % (commit, entry)],
                                      capture_output=True).stdout
                if not blob.endswith(b"\n"):
                    partial_tmp += 1
        print("    temporary files of the server added by a commit of the owner: %d; of them not ending in a line end (partial): %d"
              % (committed_tmp, partial_tmp))
        ok, output = git(vault, "fsck", "--no-progress")
        if not ok:
            wrong.append("git fsck fails in the vault: " + output[:300])
        for leftover in glob.glob(os.path.join(vault, ".git/*.lock")) + glob.glob(os.path.join(vault, "**/.*.tmp"), recursive=True):
            wrong.append("left behind: " + os.path.relpath(leftover, vault))
        index_equals_files(root, [m for m in attempts if m["code"] == "written"], wrong, live_indexer=True)
    finally:
        stop_all()
    return report(name, wrong)


# ---------------------------------------------------------------------------
# a stale index.lock in the vault of a hosted server
# ---------------------------------------------------------------------------

def stale_index_lock():
    name = "stale-index-lock"
    root = new_root(name, hosted=True)
    vault = os.path.join(root, VAULT)
    wrong = []
    try:
        address, log_path = start_http(root)
        writer = Http(address, issue(root, "bot-a"))
        attempts = [attempt(writer, "a.md", "stale000000", None, "A")]
        deadline = time.time() + 60
        while git(vault, "rev-list", "--all", "--count")[1].strip() != "1" and time.time() < deadline:
            time.sleep(0.2)
        lock = os.path.join(vault, ".git/index.lock")
        with open(lock, "w") as handle:
            handle.write("left by a git that died\n")
        before = (os.stat(lock).st_ino, open(lock).read())
        placed = time.time()
        for number in range(1, 6):
            seen = writer.tool("read", {"note": "a.md"})
            started = time.time()
            attempts.append(attempt(writer, "a.md", "stale%06d" % number, seen["loc"]["checksum"]))
            attempts[-1]["seconds"] = time.time() - started
        time.sleep(10)
        held = time.time() - placed
        still = os.path.exists(lock) and (os.stat(lock).st_ino, open(lock).read()) == before
        log = open(log_path).read()
        could_not = [l for l in log.split("\n") if "could not commit" in l]
        _, commits = git(vault, "rev-list", "--all", "--count")
        print("06b %s: with index.lock in place for %.0f s: writes %s, slowest %.2f s"
              % (name, held, json.dumps(tally_of(attempts), sort_keys=True),
                 max(m.get("seconds", 0) for m in attempts)))
        print("    the lock file is as it was: %s; commits made meanwhile: %d" % (still, int(commits.strip()) - 1))
        print("    server log: %d lines 'could not commit ... will retry' in %.0f s (commit_seconds = 1)"
              % (len(could_not), held))
        if could_not:
            print("      the first: " + could_not[0][:300].replace(root, "<root>"))
        if not still:
            wrong.append("the server removed or replaced .git/index.lock, which it did not create")
        if any(m["code"] != "written" for m in attempts):
            print("    (a write was refused while the lock was there)")
        if len(could_not) > held + 3:
            wrong.append("the commit was retried %d times in %.0f s: more than once per commit_seconds" % (len(could_not), held))
        # The owner removes the lock: the next tick commits everything, each id once.
        os.remove(lock)
        ids = sorted(m["write_id"] for m in attempts if m["code"] == "written")
        deadline, named = time.time() + 60, []
        while time.time() < deadline:
            _, text = git(vault, "log", "--all", "--format=%B")
            named = sorted(l.split(": ", 1)[1] for l in text.split("\n") if l.startswith("Exograph-Write: "))
            if named == ids and not git(vault, "status", "--porcelain")[1].strip():
                break
            time.sleep(0.3)
        print("    after the lock was removed by hand: %d of %d write ids committed" % (len(named), len(ids)))
        if named != ids:
            wrong.append("after the lock was removed, commits name %d ids for %d accepted writes" % (len(named), len(ids)))
    finally:
        stop_all()
    return report(name, wrong)


# ---------------------------------------------------------------------------
# the lease holder is killed while a write is in flight
# ---------------------------------------------------------------------------

def kill():
    name = "kill"
    root = new_root(name, hosted=False)
    vault = os.path.join(root, VAULT)
    wrong = []
    lockouts, takeovers, landed, leftovers_seen, abandoned_seen = [], [], 0, 0, 0
    dice = random.Random(6)
    trials = 30
    try:
        Call(root, "bot-a").tool("note_append", {"note": "k.md", "title": "K", "observations": [observation("kill000000s")]})
        accepted_tokens = {"kill000000s"}
        for trial in range(trials):
            victim = Stdio(root, "bot-a")
            status = victim.tool("status", {})
            if status["server"]["role"] != "indexer":
                wrong.append("trial %d: the new server did not get the lease: %s" % (trial, status["server"]["role"]))
            bystander = Stdio(root, "bot-b")
            # A few writes that are answered, then one that is not waited for.
            for step in range(3):
                seen = victim.tool("read", {"note": "k.md"})
                made = attempt(victim, "k.md", "kill%06d%d" % (trial, step), seen["loc"]["checksum"])
                if made["code"] == "written":
                    accepted_tokens.add(made["token"])
            seen = victim.tool("read", {"note": "k.md"})
            token = "kill%06dz" % trial
            victim.tool_without_waiting("note_append", {"note": "k.md", "expected_checksum": seen["loc"]["checksum"],
                                                        "observations": [observation(token)]})
            time.sleep(dice.uniform(0, 0.012))
            victim.process.send_signal(signal.SIGKILL)
            killed = time.time()
            victim.process.wait()
            # The next writer, at once.
            leftovers = glob.glob(os.path.join(vault, ".k.md.*.tmp"))
            leftovers_seen += len(leftovers)
            after = Call(root, "bot-b")
            seen = after.tool("read", {"note": "k.md"})
            if "error" in seen:
                wrong.append("trial %d: the read after the kill failed: %s" % (trial, json.dumps(seen)[:200]))
                continue
            made = attempt(after, "k.md", "next%06dx" % trial, seen["loc"]["checksum"])
            lockouts.append(time.time() - killed)
            if made["code"] != "written":
                wrong.append("trial %d: the writer after the kill was told %s: %s" % (trial, made["code"], made["message"][:200]))
            else:
                accepted_tokens.add(made["token"])
            text = open(os.path.join(vault, "k.md")).read()
            if token in text:
                landed += 1
                accepted_tokens.add(token)
            if glob.glob(os.path.join(vault, ".k.md.*.tmp")):
                wrong.append("trial %d: a temporary file of the killed writer is still there after the next write" % trial)
            # How long until the second server is the indexer.
            deadline = time.time() + 60
            while time.time() < deadline:
                if bystander.tool("status", {})["server"]["role"] == "indexer":
                    takeovers.append(time.time() - killed)
                    break
                time.sleep(0.1)
            else:
                wrong.append("trial %d: the second server did not take the lease within 60 s" % trial)
            bystander.process.stdin.close()
            bystander.process.wait(timeout=30)
            STARTED.remove(bystander.process)
            STARTED.remove(victim.process)
        # The note: the accepted lines, each once and whole, and nothing else.
        text = open(os.path.join(vault, "k.md")).read()
        lines = [l for l in text.split("\n") if l.startswith("- [")]
        tokens = [l.split("probe ")[1].split(" ")[0] if "probe " in l else "?" for l in lines]
        if sorted(tokens) != sorted(accepted_tokens):
            wrong.append("the note holds %d lines for %d accepted writes (duplicated, lost or torn)" % (len(tokens), len(accepted_tokens)))
        if any(not l.endswith(")") or " lands whole #stated (by:" not in l for l in lines):
            wrong.append("a line of the note is not whole")
        logged = 0
        for path in glob.glob(os.path.join(vault, ".exograph/writes/*/*.jsonl")):
            for line in open(path):
                try:
                    entry = json.loads(line)
                except ValueError:
                    wrong.append("a line of the write log is not whole: %r" % line[:80])
                    continue
                logged += 1
                if not all(l in text for l in entry["lines"]):
                    abandoned_seen += 1
        for leftover in [root + "/.lock", root + "/index/lease.lock"]:
            if not os.path.exists(leftover):
                wrong.append("%s is gone" % os.path.basename(leftover))
        print("06b %s: %d kills of the lease holder with a write in flight" % (name, trials))
        print("    the write in flight landed %d times and did not land %d times" % (landed, trials - landed))
        print("    the next writer (read, then append, two processes) was done %.2f s after the kill at the median, %.2f s at the most; every one was told: written"
              % (sorted(lockouts)[len(lockouts) // 2], max(lockouts)) if lockouts else "    no lockout measured")
        print("    the second server was the indexer %.1f s after the kill at the median, %.1f s at the most"
              % (sorted(takeovers)[len(takeovers) // 2], max(takeovers)) if takeovers else "    no takeover measured")
        print("    temporary files of a killed writer seen right after a kill: %d; left at the end: %d"
              % (leftovers_seen, len(glob.glob(os.path.join(vault, ".*.tmp")))))
        print("    write-log entries: %d, of which abandoned (logged, lines not in the note): %d" % (logged, abandoned_seen))
        index_equals_files(root, [], wrong, live_indexer=False)
    finally:
        stop_all()
    return report(name, wrong)


# ---------------------------------------------------------------------------
# exograph sync beside writes
# ---------------------------------------------------------------------------

def sync_beside(name, with_server):
    root = new_root(name, hosted=False)
    vault = os.path.join(root, VAULT)
    wrong = []
    try:
        if with_server:
            server = Stdio(root, "bot-a")
            writers = [server, Call(root, "bot-b")]
        else:
            writers = [Call(root, "bot-a"), Call(root, "bot-b")]
        attempts = [attempt(writers[0], "ledger.md", "seed000000", None, "Ledger")]
        syncs = {"ok": 0, "refused: another process holds the lease": 0, "other": 0, "stop": False, "samples": []}

        def sync_loop():
            while not syncs["stop"]:
                done = exograph("sync", "--root", root, "--no-fetch")
                if done.returncode == 0:
                    syncs["ok"] += 1
                elif "another exograph process is indexing this root" in done.stderr + done.stdout:
                    syncs["refused: another process holds the lease"] += 1
                else:
                    syncs["other"] += 1
                    syncs["samples"].append((done.stdout + done.stderr)[:300])

        lock = threading.Lock()

        def write(index):
            writer, tag = writers[index], "ab"[index]
            for number in range(NOTES // 2):
                # Read and append until the line is in, as a careful client does; and a
                # note of its own every tenth time.
                for again in range(100):
                    seen = writer.tool("read", {"note": "ledger.md"})
                    if "error" in seen:
                        made = {"note": "ledger.md", "token": "s%s%06dt%02d" % (tag, number, again), "expected": None,
                                "code": "read: " + seen["error"].get("code", "?"), "message": seen["error"].get("message", "")}
                    else:
                        made = attempt(writer, "ledger.md", "s%s%06dt%02d" % (tag, number, again), seen["loc"]["checksum"])
                    with lock:
                        attempts.append(made)
                    if made["code"] == "written":
                        break
                if number % 10 == 0:
                    made = attempt(writer, "own/%s%06d.md" % (tag, number), "o%s%06dx" % (tag, number), None,
                                   "Own %s %06d" % (tag, number))
                    with lock:
                        attempts.append(made)

        threads = [threading.Thread(target=sync_loop)] + [threading.Thread(target=write, args=(i,)) for i in (0, 1)]
        for thread in threads:
            thread.start()
        for thread in threads[1:]:
            thread.join()
        syncs["stop"] = True
        threads[0].join()
        print("06b %s: %d calls: %s" % (name, len(attempts), json.dumps(tally_of(attempts), sort_keys=True)))
        print("    exograph sync beside them: ok %d, refused because another process holds the lease %d, other failures %d"
              % (syncs["ok"], syncs["refused: another process holds the lease"], syncs["other"]))
        for sample in syncs["samples"][:3]:
            print("      a sync that failed otherwise: " + sample.replace(root, "<root>"))
        # A read that fails with `internal`, "no such table: meta", while `exograph sync`
        # creates the index is finding P0-06b-1 (06b-1.sh); it is counted here and is not
        # what this part decides on.
        known = [m for m in attempts if m["code"] == "read: internal" and "no such table: meta" in m["message"]]
        print("    reads that failed with internal, no such table: meta (finding P0-06b-1): %d" % len(known))
        for made in attempts:
            if made["code"] not in ("written", "stale_checksum") and made not in known:
                wrong.append("a writer was told %s: %s" % (made["code"], made["message"][:200]))
        # The note against the answers.
        text = open(os.path.join(vault, "ledger.md")).read()
        in_file = sorted(l for l in text.split("\n") if l.startswith("- ["))
        accepted = sorted(m["text"][0] for m in attempts if m["code"] == "written" and m["note"] == "ledger.md")
        if in_file != accepted:
            wrong.append("ledger.md holds %d lines for %d accepted writes" % (len(in_file), len(accepted)))
        for made in attempts:
            if made["code"] != "written" and made["token"] in text:
                wrong.append("WRONG ANSWER: %s was refused and is in the note" % made["token"])
        index_equals_files(root, attempts, wrong, live_indexer=with_server)
    finally:
        stop_all()
    return report(name, wrong)


def report(name, wrong):
    print("06b %s: %d disagreements" % (name, len(wrong)))
    for line in wrong[:25]:
        print("    " + line)
    sys.stdout.flush()
    return len(wrong)


PARTS = {
    "git-hosted": lambda: git_beside("git-hosted", True),
    "git-local": lambda: git_beside("git-local", False),
    "stale-index-lock": stale_index_lock,
    "kill": kill,
    "sync-call": lambda: sync_beside("sync-call", False),
    "sync-stdio": lambda: sync_beside("sync-stdio", True),
}
names = list(PARTS) if PART == "all" else [PART]
total = 0
for name in names:
    if name not in PARTS:
        raise SystemExit("no part named " + name)
    try:
        total += PARTS[name]()
    finally:
        stop_all()
print("06b beside: %d disagreements in %d part(s)" % (total, len(names)))
sys.exit(1 if total else 0)
PY

python3 -u "$WORK/driver.py" "$BIN" "$WORK" "$PART" "$NOTES"
