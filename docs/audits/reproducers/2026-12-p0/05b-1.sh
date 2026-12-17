#!/usr/bin/env bash
# Audit P0, check 0.5 run B (tag 05b), on commit 82c8c3f: crash safety of vault writes.
#
# Kills a writer with SIGKILL at a delay that sweeps from zero to just past the time a
# write takes, then inspects the vault and runs the next ordinary calls. Five scenarios
# (SCENARIOS=AC in the environment runs only those named):
#
#   A  append to a note that exists            exograph call note_append
#   B  create a new note in a new directory    exograph call note_append
#   C  first write to a root with no vault     exograph call note_append (git init runs)
#   D  append through a stdio server that      exograph serve, tools/call note_append,
#      holds the indexer lease                 killed after the request is sent
#   E  create a note with 50 observations of   exograph call note_append (a log line and
#      1,900 characters each                   a note of about 100 KB)
#
# One call writes one note: the tool takes a single `note`, so there is no call that
# writes two notes to sweep. Each scenario runs the sweep twice: evenly from zero to past the longest unkilled
# run, and again inside the window in which the kills of the first pass changed
# something, where the steps are finer.
#
# usage:  05b-1.sh <path to the exograph binary> [kills per pass, default 300]
#
# Prints one table per scenario. Exits 1 when a defect was seen, 0 when not.
# Each kill checks the note, the write log, the author records, temporary files, git, the
# index (read and search before and after sync) and the next write.
# Outcomes counted as designed, not as defects: a write-log entry whose note never
# landed (an abandoned write, docs/CONTRACT.md 5.2), and a temporary file left beside
# the note until the next write to that note.
set -u
BIN="${1:?usage: $0 <path to the exograph binary> [kills per pass]}"
N="${2:-300}"
case "$BIN" in /*) ;; *) BIN="$(cd "$(dirname "$BIN")" && pwd)/$(basename "$BIN")" ;; esac
[ -x "$BIN" ] || { echo "not an executable: $BIN" >&2; exit 2; }
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

python3 - "$BIN" "$N" "$WORK" <<'PY'
import collections
import hashlib
import json
import os
import re
import select
import signal
import subprocess
import sys
import time

BIN, N, WORK = sys.argv[1], int(sys.argv[2]), sys.argv[3]
WHO = ["--as", "agent:claude-code", "--for", "person:alex"]
CONFIG = (
    'schema = 2\norganisation = "alex"\n\n[people.alex]\n\n'
    '[agents.claude-code]\nowner = "person:alex"\n'
)
VAULT = "vaults/person/alex"
# What the server names its temporary files: .<file>.<session or "author">-<16 hex>.tmp
TEMP = re.compile(r"^\.[^/]+\.(?:[0-9a-f]{12}|author)-[0-9a-f]{16}\.tmp$")
SLOW = 5.0  # seconds: a next write slower than this counts as locked out


def cks(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def token(tag, i):
    return "k" + hashlib.sha1(("%s-%d" % (tag, i)).encode()).hexdigest()[:14]


def obs(text):
    return {"category": "fact", "text": text, "provenance": "stated", "unsourced": "agent"}


def run(args, timeout=180):
    started = time.perf_counter()
    done = subprocess.run([BIN] + args, capture_output=True, timeout=timeout)
    return done.returncode, done.stdout, done.stderr.decode(errors="replace"), time.perf_counter() - started


def call(root, tool, arguments):
    rc, out, err, secs = run(["call", "--root", root] + WHO + [tool, json.dumps(arguments)])
    try:
        answer = json.loads(out)
    except ValueError:
        answer = None
    return rc, answer, err, secs


def new_root(name):
    root = os.path.join(WORK, name)
    os.makedirs(root)
    with open(os.path.join(root, "exograph.toml"), "w") as f:
        f.write(CONFIG)
    return root


def read_bytes(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def vault_entries(root):
    """Every file and directory under the vault except .git, by relative path."""
    base = os.path.join(root, VAULT)
    found = {}
    for here, dirs, files in os.walk(base):
        if here == base and ".git" in dirs:
            dirs.remove(".git")
        for name in files:
            found[os.path.relpath(os.path.join(here, name), base)] = "file"
        for name in dirs:
            found[os.path.relpath(os.path.join(here, name), base)] = "dir"
    return found


def log_files(root):
    base = os.path.join(root, VAULT, ".exograph", "writes")
    found = set()
    for here, _, files in os.walk(base):
        for name in files:
            found.add(os.path.join(here, name))
    return found


def log_of(paths, tok):
    """('none' | 'entry' | 'partial-line', the entry) for the log files `paths`."""
    state, entry = "none", None
    for path in sorted(paths):
        data = read_bytes(path) or b""
        if data and not data.endswith(b"\n"):
            state = "partial-line"
        for line in data.split(b"\n"):
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except ValueError:
                state = "partial-line"
                continue
            if any(tok in text for text in parsed.get("lines", [])):
                entry = parsed
                if state == "none":
                    state = "entry"
    return state, entry


def git_state(root):
    """'no-vault' | 'no-git' | 'ok' | 'index.lock' | 'broken: ...' for the vault's git."""
    vault = os.path.join(root, VAULT)
    if not os.path.isdir(vault):
        return "no-vault"
    if not os.path.exists(os.path.join(vault, ".git")):
        return "no-git"
    if os.path.exists(os.path.join(vault, ".git", "index.lock")):
        return "index.lock"
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
    for args in (["status", "--porcelain"], ["fsck", "--no-dangling"]):
        done = subprocess.run(["git", "-C", vault] + args, capture_output=True, env=env)
        if done.returncode != 0:
            return "broken: git %s exit %d" % (args[0], done.returncode)
    top = subprocess.run(["git", "-C", vault, "rev-parse", "--show-toplevel"], capture_output=True, env=env)
    if os.path.realpath(top.stdout.decode().strip()) != os.path.realpath(vault):
        return "broken: not its own repository"
    return "ok"


def search_hits(root, tok):
    """The note paths where search finds `tok` on a line of the file it names."""
    rc, answer, err, _ = call(root, "search", {"query": tok, "scope": ["notes"]})
    if rc != 0 or answer is None:
        return None, err
    named = set()
    for hit in answer.get("hits", []):
        loc = hit.get("loc", {})
        path = loc.get("note")
        data = read_bytes(os.path.join(root, VAULT, path)) if path else None
        lines = (data or b"").split(b"\n")
        first, last = (loc.get("lines") or [0, 0])[:2]
        if any(tok.encode() in line for line in lines[max(first - 1, 0):last]):
            named.add(path)
        elif data is None or tok.encode() not in data:
            # A hit for this token on a file that does not hold it.
            if any(tok in json.dumps(hit) for _ in [0]):
                named.add("(not in the file) " + str(path))
    return named, ""


class Tally:
    def __init__(self, title):
        self.title = title
        self.kills = 0
        self.outcomes = collections.Counter()
        self.notes = collections.Counter()
        self.facts = collections.Counter()
        self.defects = collections.Counter()
        self.examples = {}
        self.next_write = []

    def defect(self, name, example):
        self.defects[name] += 1
        self.examples.setdefault(name, example)

    def show(self):
        print()
        print("== %s: %d kills" % (self.title, self.kills))
        print("  the writer, the note, the write log, temporary files left:")
        for key, count in sorted(self.outcomes.items()):
            print("    %6d  %s" % (count, key))
        print("  the note file after the kill:")
        for key, count in sorted(self.notes.items()):
            print("    %6d  %s" % (count, key))
        print("  other observations:")
        for key, count in sorted(self.facts.items()):
            print("    %6d  %s" % (count, key))
        if self.next_write:
            took = sorted(self.next_write)
            print("  the next write after a kill took: median %.0f ms, longest %.0f ms (%d writes)"
                  % (took[len(took) // 2] * 1e3, took[-1] * 1e3, len(took)))
        print("  defects:")
        if not self.defects:
            print("         0  none")
        for key, count in sorted(self.defects.items()):
            print("    %6d of %d  %s" % (count, self.kills, key))
            print("            first seen: %s" % (self.examples[key],))


def classify_note(old, now, entry, tok):
    """The state of the note file against its content before the write."""
    if now == old:
        return "old content, byte for byte" if old is not None else "absent, as before"
    if now is None:
        return "DEFECT missing"
    if len(now) == 0:
        return "DEFECT zero length"
    if entry is not None and cks(now) == entry.get("after"):
        whole = now.endswith(b"\n") and tok.encode() in now
        if old is not None:
            whole = whole and now == old + (entry["lines"][0] + "\n").encode()
        return "new content, complete" if whole else "DEFECT matches the logged checksum but is not whole"
    if entry is None and now.endswith(b"\n") and tok.encode() in now and (old is None or now.startswith(old)):
        return "DEFECT new content with no log entry"
    if not now.endswith(b"\n"):
        return "DEFECT no final newline"
    if old is not None and old.startswith(now):
        return "DEFECT truncated"
    return "DEFECT neither old nor new"


def after_kill(tally, root, note, tok, old, known_logs, killed, answered, when, make_args):
    """Inspects the vault after a kill, runs the next calls, and counts what it sees."""
    tally.kills += 1
    path = os.path.join(root, VAULT, note)
    now = read_bytes(path)
    state, entry = log_of(log_files(root) - known_logs, tok)
    kind = classify_note(old, now, entry, tok)
    landed = now is not None and now != old
    here = os.path.dirname(note)
    temps = sorted(
        name for name, what in vault_entries(root).items()
        if what == "file" and TEMP.match(os.path.basename(name))
    )
    strays = sorted(
        name for name, what in vault_entries(root).items()
        if what == "file" and not name.endswith(".md") and not name.endswith(".jsonl")
        and not TEMP.match(os.path.basename(name))
    )
    tally.notes[kind] += 1
    tally.outcomes["%-9s note %-7s log %-12s temp files %d%s" % (
        "killed" if killed else "finished", "new" if landed else "old", state, len(temps),
        "  answered" if answered else "")] += 1
    example = "delay %.2f ms" % (when * 1e3)
    records = sorted(
        name for name, what in vault_entries(root).items()
        if what == "file" and name.startswith(".exograph/authors/") and name.endswith(".md")
    )
    for name in records:
        data = read_bytes(os.path.join(root, VAULT, name)) or b""
        if not data.endswith(b"\n"):
            tally.defect("an author record is empty or has no final newline", "%s %s" % (example, name))
    if entry is not None and not records:
        tally.defect("a write-log entry and no author record in the vault", example)
    if landed and not records:
        tally.defect("the note changed and the vault has no author record", example)
    if kind.startswith("DEFECT"):
        tally.defect("note: " + kind[7:], example)
    if answered and not landed:
        tally.defect("the call answered success and the note did not change", example)
    if state == "partial-line":
        tally.defect("a write-log file holds a partial line", example)
    if state == "entry" and not landed:
        tally.facts["log entry without the note (abandoned write, by design)"] += 1
    if temps:
        tally.facts["temporary file left beside the note or record"] += 1
        tally.examples.setdefault("temp name", temps[0])
    if strays:
        tally.defect("a file that is neither a note, a log, a record nor a temporary file", "%s %s" % (example, strays[:2]))
    git = git_state(root)
    tally.facts["git of the vault right after the kill: " + git] += 1

    # The next ordinary call: read.
    rc, answer, err, _ = call(root, "read", {"note": note})
    if now is None:
        if rc == 0 or (answer or {}).get("error", {}).get("code") != "not_found":
            tally.defect("read of the absent note is not not_found", example + " " + err.strip()[:120])
        else:
            tally.facts["read after the kill: not_found, the note is absent"] += 1
    elif rc != 0 or (answer or {}).get("loc", {}).get("checksum") != cks(now):
        tally.defect("read after the kill fails or disagrees with the file", example + " " + err.strip()[:120])
    else:
        tally.facts["read after the kill: answers with the file's checksum"] += 1

    # A reader's search before anyone has indexed again.
    stale, _ = search_hits(root, tok)
    if stale is not None:
        seen = note in stale
        if seen == landed:
            tally.facts["search before the next sync: agrees with the file"] += 1
        elif landed:
            tally.facts["search before the next sync: does not show the new line yet (index not written)"] += 1
        else:
            tally.defect("search before the next sync shows a line that is not in the note", example)
    else:
        tally.facts["search before the next sync: no index to search yet"] += 1

    # The indexer.
    rc, out, err, _ = run(["sync", "--root", root, "--no-fetch"])
    try:
        ok = rc == 0 and json.loads(out).get("ok") is True
    except ValueError:
        ok = False
    if not ok:
        tally.defect("sync after the kill fails", example + " " + err.strip()[:160])
    else:
        tally.facts["sync after the kill: succeeds"] += 1
    found, err = search_hits(root, tok)
    if found is None:
        tally.defect("search after the kill fails", example + " " + err.strip()[:160])
    else:
        wrong = sorted(found - {note})
        if wrong:
            tally.defect("search finds the line in a file that is not the note", "%s %s" % (example, wrong))
        if (note in found) != landed:
            tally.defect("search after sync disagrees with the note file", "%s landed=%s" % (example, landed))
        elif not wrong:
            tally.facts["search after sync: agrees with the note file"] += 1

    # The next writer.
    again = token(tok, 1)
    current = read_bytes(path)
    rc, answer, err, secs = call(root, "note_append", make_args(current, again))
    tally.next_write.append(secs)
    after = read_bytes(path)
    if rc != 0 or after is None or again.encode() not in after:
        tally.defect("the next write after the kill fails", example + " " + err.strip()[:200])
    else:
        tally.facts["next write after the kill: succeeds"] += 1
        if secs > SLOW:
            tally.defect("the next write waited more than %.0f s" % SLOW, "%s %.1f s" % (example, secs))
        if current is not None and not after.startswith(current):
            tally.defect("the next write did not keep the note's content", example)
    left = sorted(
        name for name, what in vault_entries(root).items()
        if what == "file" and TEMP.match(os.path.basename(name)) and os.path.dirname(name) == here
    )
    if temps and not left:
        tally.facts["temporary file removed by the next write to the same note"] += 1
    if left:
        tally.defect("a temporary file beside the note survives the next write to it", "%s %s" % (example, left[:2]))
    return landed or state != "none" or bool(temps) or git not in ("ok", "no-vault")


def spawn_call(root, arguments):
    return subprocess.Popen(
        [BIN, "call", "--root", root] + WHO + ["note_append", json.dumps(arguments)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def kill_after(proc, started, delay):
    wait = started + delay - time.perf_counter()
    if wait > 0:
        time.sleep(wait)
    try:
        proc.send_signal(signal.SIGKILL)
    except ProcessLookupError:
        pass
    out, _ = proc.communicate()
    try:
        answered = "write_id" in json.loads(out)
    except ValueError:
        answered = False
    return proc.returncode == -signal.SIGKILL, answered


def delays(span, count):
    return [span * i / max(count - 1, 1) for i in range(count)]


def two_passes(tally, span, one_kill):
    """The even sweep over [0, span], then the same number of kills inside the window
    where the first pass changed something."""
    changed = []
    for delay in delays(span, N):
        if one_kill(delay)[0]:
            changed.append(delay)
    killed_last = max(tally.last_killed, default=span)
    low = max(min(changed, default=0.0) - 0.0015, 0.0)
    high = min(killed_last + 0.0015, span)
    print("  %s: even sweep 0 to %.1f ms in steps of %.0f microseconds; second sweep %.1f to %.1f ms in steps of %.0f microseconds"
          % (tally.title, span * 1e3, span / max(N - 1, 1) * 1e6, low * 1e3, high * 1e3,
             (high - low) / max(N - 1, 1) * 1e6), flush=True)
    for step in delays(high - low, N):
        one_kill(low + step)


def measure(root, note, make_args, count=15):
    took = []
    for i in range(count):
        current = read_bytes(os.path.join(root, VAULT, note))
        started = time.perf_counter()
        proc = spawn_call(root, make_args(current, token("measure", i)))
        proc.communicate()
        took.append(time.perf_counter() - started)
        assert proc.returncode == 0, "an unkilled write failed"
    return sorted(took)


def append_args(note):
    def make(current, tok):
        if current is None:
            return {"note": note, "title": "T " + note, "observations": [obs("first " + tok)]}
        return {"note": note, "expected_checksum": cks(current), "observations": [obs("line " + tok)]}
    return make


def scenario_a():
    tally = Tally("A  append to a note that exists (exograph call)")
    tally.last_killed = []
    root = new_root("a")
    note = "projects/p.md"
    make = append_args(note)
    assert call(root, "note_append", make(None, "seed"))[0] == 0
    run(["sync", "--root", root, "--no-fetch"])
    took = measure(root, note, make)
    print("A: an unkilled append takes %.1f to %.1f ms, median %.1f ms"
          % (took[0] * 1e3, took[-1] * 1e3, took[len(took) // 2] * 1e3), flush=True)
    counter = [0]

    def one_kill(delay):
        counter[0] += 1
        tok = token("a", counter[0])
        old = read_bytes(os.path.join(root, VAULT, note))
        known = log_files(root)
        proc = spawn_call(root, make(old, tok))
        killed, answered = kill_after(proc, time.perf_counter(), delay)
        if killed:
            tally.last_killed.append(delay)
        return after_kill(tally, root, note, tok, old, known, killed, answered, delay, make), killed

    two_passes(tally, took[-1] * 1.25, one_kill)
    return tally


def scenario_b():
    tally = Tally("B  create a new note in a new directory (exograph call)")
    tally.last_killed = []
    root = new_root("b")
    assert call(root, "note_append", append_args("projects/p.md")(None, "seed"))[0] == 0
    run(["sync", "--root", root, "--no-fetch"])
    counter = [0]
    took = []
    for i in range(15):
        started = time.perf_counter()
        proc = spawn_call(root, append_args("m%d/n.md" % i)(None, token("measure", i)))
        proc.communicate()
        took.append(time.perf_counter() - started)
    took.sort()
    print("B: an unkilled create takes %.1f to %.1f ms, median %.1f ms"
          % (took[0] * 1e3, took[-1] * 1e3, took[len(took) // 2] * 1e3), flush=True)

    def one_kill(delay):
        counter[0] += 1
        tok = token("b", counter[0])
        note = "area%d/n.md" % counter[0]
        make = append_args(note)
        known = log_files(root)
        proc = spawn_call(root, make(None, tok))
        killed, answered = kill_after(proc, time.perf_counter(), delay)
        if killed:
            tally.last_killed.append(delay)
        if os.path.isdir(os.path.join(root, VAULT, os.path.dirname(note))) and \
                read_bytes(os.path.join(root, VAULT, note)) is None:
            tally.facts["new directory made, note not in it yet (empty directory left)"] += 1
        return after_kill(tally, root, note, tok, None, known, killed, answered, delay, make), killed

    two_passes(tally, took[-1] * 1.25, one_kill)
    return tally


def scenario_e():
    tally = Tally("E  create a note with 50 observations of 1,900 characters (exograph call)")
    tally.last_killed = []
    root = new_root("e")
    assert call(root, "note_append", append_args("projects/p.md")(None, "seed"))[0] == 0
    run(["sync", "--root", root, "--no-fetch"])

    def big(note):
        def make(current, tok):
            if current is None:
                lines = [obs("%s line %d %s" % (tok, i, "lorem ipsum " * 155)) for i in range(50)]
                return {"note": note, "title": "T " + note, "observations": lines}
            return {"note": note, "expected_checksum": cks(current), "observations": [obs("line " + tok)]}
        return make

    took = []
    for i in range(10):
        started = time.perf_counter()
        proc = spawn_call(root, big("m%d.md" % i)(None, token("measure", i)))
        proc.communicate()
        assert proc.returncode == 0, "an unkilled large write failed"
        took.append(time.perf_counter() - started)
    took.sort()
    size = len(read_bytes(os.path.join(root, VAULT, "m0.md")))
    print("E: an unkilled create of a %d byte note takes %.1f to %.1f ms, median %.1f ms"
          % (size, took[0] * 1e3, took[-1] * 1e3, took[len(took) // 2] * 1e3), flush=True)
    counter = [0]

    def one_kill(delay):
        counter[0] += 1
        tok = token("e", counter[0])
        note = "big%d.md" % counter[0]
        make = big(note)
        known = log_files(root)
        proc = spawn_call(root, make(None, tok))
        killed, answered = kill_after(proc, time.perf_counter(), delay)
        if killed:
            tally.last_killed.append(delay)
        return after_kill(tally, root, note, tok, None, known, killed, answered, delay, make), killed

    two_passes(tally, took[-1] * 1.25, one_kill)
    return tally


def scenario_c():
    tally = Tally("C  first write to a root with no vault (exograph call; git init runs)")
    tally.last_killed = []
    note = "projects/p.md"
    make = append_args(note)
    took = []
    for i in range(15):
        root = new_root("c-measure-%d" % i)
        started = time.perf_counter()
        proc = spawn_call(root, make(None, token("measure", i)))
        proc.communicate()
        took.append(time.perf_counter() - started)
    took.sort()
    print("C: an unkilled first write takes %.1f to %.1f ms, median %.1f ms"
          % (took[0] * 1e3, took[-1] * 1e3, took[len(took) // 2] * 1e3), flush=True)
    counter = [0]

    def one_kill(delay):
        counter[0] += 1
        tok = token("c", counter[0])
        root = new_root("c-%d" % counter[0])
        proc = spawn_call(root, make(None, tok))
        killed, answered = kill_after(proc, time.perf_counter(), delay)
        if killed:
            tally.last_killed.append(delay)
        # git init is a child of the writer and outlives it: let it finish.
        vault = os.path.join(root, VAULT)
        deadline = time.perf_counter() + 3.0
        while os.path.isdir(vault) and git_state(root) != "ok" and time.perf_counter() < deadline:
            time.sleep(0.05)
        first = git_state(root)
        tally.facts["vault after the kill (git init given 3 s to finish): " + first] += 1
        records = [n for n in vault_entries(root) if n.startswith(".exograph/authors/") and n.endswith(".md")]
        if os.path.isdir(vault):
            tally.facts["author record after the kill: %s" % ("present" if records else "absent")] += 1
        changed = after_kill(tally, root, note, tok, None, set(), killed, answered, delay, make)
        last = git_state(root)
        if last != "ok":
            tally.defect(
                "after the kill and the next successful write the vault is not a git repository of its own (%s)" % last,
                "delay %.2f ms" % (delay * 1e3))
        return changed or first != "no-vault", killed

    two_passes(tally, took[-1] * 1.25, one_kill)
    return tally


class Server:
    """One `exograph serve` over stdio."""

    def __init__(self, root):
        self.proc = subprocess.Popen(
            [BIN, "serve", "--root", root] + WHO,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.buffer = b""
        self.next_id = 0

    def send(self, message):
        self.proc.stdin.write((json.dumps(message) + "\n").encode())
        self.proc.stdin.flush()

    def frame(self, timeout):
        fd = self.proc.stdout.fileno()
        deadline = time.perf_counter() + timeout
        while b"\n" not in self.buffer:
            left = deadline - time.perf_counter()
            if left <= 0 or not select.select([fd], [], [], left)[0]:
                return None
            chunk = os.read(fd, 65536)
            if not chunk:
                return None
            self.buffer += chunk
        line, self.buffer = self.buffer.split(b"\n", 1)
        return json.loads(line)

    def ask(self, method, params):
        self.next_id += 1
        self.send({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params})
        return self.next_id

    def answer(self, wanted, timeout=60):
        while True:
            frame = self.frame(timeout)
            if frame is None or frame.get("id") == wanted:
                return frame

    def tool(self, name, arguments):
        frame = self.answer(self.ask("tools/call", {"name": name, "arguments": arguments}))
        return (frame or {}).get("result", {}).get("structuredContent")

    def handshake(self):
        self.answer(self.ask("initialize", {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "audit-05b", "version": "1"}}))
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def kill(self):
        try:
            self.proc.send_signal(signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.proc.stdin.close()
        self.proc.wait()
        rest = self.buffer + self.proc.stdout.read()
        self.proc.stdout.close()
        return rest


def scenario_d():
    tally = Tally("D  append through a stdio server that holds the indexer lease (exograph serve)")
    tally.last_killed = []
    root = new_root("d")
    note = "projects/p.md"
    make = append_args(note)
    assert call(root, "note_append", make(None, "seed"))[0] == 0
    run(["sync", "--root", root, "--no-fetch"])

    def ready():
        server = Server(root)
        server.handshake()
        status = server.tool("status", {}) or {}
        return server, status.get("server", {}).get("role")

    server, role = ready()
    took = []
    for i in range(15):
        current = read_bytes(os.path.join(root, VAULT, note))
        started = time.perf_counter()
        answer = server.tool("note_append", make(current, token("measure", i)))
        took.append(time.perf_counter() - started)
        assert answer and "write_id" in answer, "an unkilled write through the server failed: %s" % (answer,)
    server.kill()
    took.sort()
    print("D: the server's role is %r; an unkilled append is answered in %.1f to %.1f ms, median %.1f ms"
          % (role, took[0] * 1e3, took[-1] * 1e3, took[len(took) // 2] * 1e3), flush=True)
    counter = [0]

    def one_kill(delay):
        counter[0] += 1
        tok = token("d", counter[0])
        server, role = ready()
        tally.facts["server role before the write: %s" % role] += 1
        old = read_bytes(os.path.join(root, VAULT, note))
        known = log_files(root)
        wanted = server.ask("tools/call", {"name": "note_append", "arguments": make(old, tok)})
        started = time.perf_counter()
        wait = started + delay - time.perf_counter()
        if wait > 0:
            time.sleep(wait)
        rest = server.kill()
        answered = False
        for line in rest.split(b"\n"):
            try:
                frame = json.loads(line)
            except ValueError:
                continue
            if frame.get("id") == wanted and "write_id" in (frame.get("result", {}).get("structuredContent") or {}):
                answered = True
        tally.last_killed.append(delay)
        for name in os.listdir(os.path.join(root, "index")):
            if name.endswith("-wal") or name.endswith("-journal"):
                tally.facts["index left with a %s file by the killed server" % name.rsplit("-", 1)[1]] += 1
        return after_kill(tally, root, note, tok, old, known, True, answered, delay, make), True

    # Past the answer: the server indexes the vault before it answers, and its
    # indexer thread may be at work at any time.
    two_passes(tally, took[-1] * 1.5, one_kill)
    return tally


def main():
    started = time.time()
    version = subprocess.run([BIN, "--version"], capture_output=True).stdout.decode().strip()
    print("binary: %s; kills per pass: %d; two passes per scenario" % (version, N))
    wanted = os.environ.get("SCENARIOS", "ABCDE")
    tallies = []
    for letter, scenario in (("A", scenario_a), ("B", scenario_b), ("C", scenario_c), ("D", scenario_d),
                             ("E", scenario_e)):
        if letter in wanted:
            tallies.append(scenario())
    defects = 0
    for tally in tallies:
        tally.show()
        defects += sum(tally.defects.values())
    kills = sum(t.kills for t in tallies)
    print()
    print("total: %d kills, %d defect observations, %.0f s" % (kills, defects, time.time() - started))
    sys.exit(1 if defects else 0)


main()
PY
