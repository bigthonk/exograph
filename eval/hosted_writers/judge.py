"""What must be true of a root after the workers are done, from its files and its Git history.

Python standard library only. No server is asked, except that `check_read` holds an answer of
`read` against the files. Which entries of the write log landed, and what a reader must be told
of a note, is worked out by `durable.py` of eval/interrupted_writes.

A problem is one line of text.
"""

import collections
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
EVAL = os.path.dirname(HERE)
sys.path += [EVAL, os.path.join(EVAL, "interrupted_writes")]      # last: it has a run.py too
import durable  # noqa: E402
import session  # noqa: E402

COMMITTER = "exograph <exograph@localhost>"
TRAILER = "Exograph-Write: "


def author(chain, owners, harness):
    """The author the contract gives a worker of a hosted server (7.5)."""
    by = {"kind": "ai", "actor": chain[-1], "chain": list(chain), "owners": owners,
          "identity_trust": "credential", "harness": harness, "harness_trust": "client-reported",
          "origin": "record"}
    return dict(by, id=session.author_id(by))


def record(by):
    """The fields of the author's record, without the day it was made."""
    return {"type": "author", "id": by["id"], "kind": by["kind"], "actor": by["actor"],
            "chain": " > ".join(by["chain"]), "owners": "; ".join("%s=%s" % x for x in by["owners"].items()),
            "identity_trust": by["identity_trust"], "harness": by["harness"], "harness_trust": by["harness_trust"]}


def is_record(content, by):
    """Whether a file is this author's record and nothing else."""
    want = "---\n%s\ncreated: DAY\n---\n" % "\n".join("%s: %s" % x for x in record(by).items())
    return bool(re.fullmatch(re.escape(want).replace("DAY", r"\d{4}-\d\d-\d\d"), content.decode(errors="replace")))


ENTRY = {"v", "id", "order", "time", "session", "author", "credential", "vault", "note", "before", "after", "lines",
         "served"}
READ = {"v", "write", "time", "vault", "notes"}


def strange(vault, path, content, authors, fragments):
    """What is wrong with a file under `.exograph/`, or None. It is the record of one of the
    `authors`, or the log of a session with that session's lines only. A line that was cut short
    is wrong unless the evaluation cut it itself: then it is one of the `fragments`."""
    who = re.fullmatch(r"\.exograph/authors/([0-9a-f]{8})\.md", path)
    if who:
        by = {x["id"]: x for x in authors}.get(who.group(1))
        return None if by and is_record(content, by) else "it is not the record of a worker"
    of = re.fullmatch(r"\.exograph/writes/\d{4}-\d\d/([0-9a-f]{12})\.jsonl", path)
    if not of:
        return "no write made it"
    last = 0
    for text in content.decode(errors="replace").split("\n"):
        if not text or text in fragments:
            continue
        try:
            line = json.loads(text)
            session, _, number = (line["id"] if "id" in line else line["write"]).partition(".")
            good = session == of.group(1) and line["v"] == 1
            good = good and re.fullmatch(r"\d{4}(-\d\d){2}T\d\d(:\d\d){2}Z", line["time"])
            if "id" in line:
                good = good and set(line) == ENTRY and line["session"] == session and line["vault"] == vault and int(number) > last
                last = int(number)
            else:
                good = good and set(line) == READ and line["vault"] != vault
        except (ValueError, KeyError, TypeError):
            good = False
        if not good:
            return "it has a line that is not of its session: %s" % text[:60]
    return None


def line_of(handoff, by, day):
    """The line the server must have written for this handoff (4.2)."""
    return "- [%s] %s #stated (by:%s@%s %s) (unsourced - owner fiat, %s) (%s)" % (
        handoff.category, handoff.words, by["actor"].partition(":")[2], by["id"], day, handoff.unsourced, handoff.date)


def by_note(entries, vault, held):
    """note -> the entries that landed in it, first to last."""
    out = {}
    for note in sorted({e["note"] for e in entries}):
        content = held.get("%s/%s" % (vault, note))
        out[note] = durable.landed([e for e in entries if e["note"] == note], content)
    return out


def check_files(root, vault, expected, days):
    """`expected` has (handoff, author, reference of the credential, times its line must be
    there) for all that was ever sent. Nothing else may be in the notes that were written."""
    problems, held = [], durable.files(root)
    expected = [x for x in expected if x[0].vault == vault]
    entries, reads = durable.log(held)
    entries = [e for e in entries if e["vault"] == vault]
    orders = [e["order"] for e in entries]
    if orders != list(range(1, len(orders) + 1)):
        problems.append("the write order is %r" % orders)
    if len({e["id"] for e in entries}) != len(entries):
        problems.append("a write id is in the log twice")
    try:
        landed = by_note(entries, vault, held)
    except ValueError as e:
        return problems + ["the log does not account for a note: %s" % e]
    # Every line of a note, against the entries that landed in it.
    for note, chain in landed.items():
        content = held.get("%s/%s" % (vault, note), b"").decode()
        if [x for x in content.split("\n") if x.startswith("- [")] != [x for e in chain for x in e["lines"]]:
            problems.append("%s: its lines are not those of the writes that landed, in their order" % note)
    # What the session was served of another vault is counted here and named only there (5.2). These
    # vaults have no other whose notes every reader of this one may read.
    for e in [e for chain in landed.values() for e in chain]:
        named = [n["path"] for n in e["served"]["notes"] if n.get("vault") != vault]
        elsewhere = sum(len(r["notes"]) for of, r in reads if of != vault and (r["write"], r["vault"]) == (e["id"], vault))
        if named or elsewhere != e["served"].get("redacted", 0):
            problems.append("write %s names %r of other vaults, counts %d, and their logs have %d" % (
                e["id"], named, e["served"].get("redacted", 0), elsewhere))
    where = collections.defaultdict(list)       # line -> the entries that landed with it
    for chain in landed.values():
        for e in chain:
            for line in e["lines"]:
                where[(e["note"], line)].append(e)
    for handoff, by, ref, times in expected:
        found = [e for day in days for e in where.pop((handoff.note, line_of(handoff, by, day)), [])]
        name = "%s, %s of %s" % (handoff.note, handoff.attempt, by["actor"])
        if len(found) != times:
            problems.append("%s: its line landed %d times, not %d" % (name, len(found), times))
        for e in found:
            if (e["author"], e["vault"], e.get("credential")) != (by["id"], vault, ref):
                problems.append("%s: write %s is logged for author %s, vault %s and credential %s" % (
                    name, e["id"], e["author"], e["vault"], e.get("credential")))
        if found:
            kept = held.get("%s/.exograph/authors/%s.md" % (vault, by["id"]), b"")
            if not is_record(kept, by):
                problems.append("%s: its author record is %r" % (name, kept))
    problems += ["%s: a line nobody was to write: %s" % key for key in where]
    left = [p for p in held if durable.TEMPORARY.match(os.path.basename(p))]
    if left:
        problems.append("temporary files are left: %r" % left)
    return problems


# ---- the vault's Git history (7.7) ----

def git(directory, *args, stdin=None):
    env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": directory, "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"}
    return subprocess.run(["git", "-C", directory, "-c", "core.fsmonitor=false", *args], env=env, input=stdin,
                          capture_output=True, check=True, timeout=120).stdout


def tree(directory, commit):
    """path -> blob id, of a commit."""
    out = {}
    for row in git(directory, "ls-tree", "-r", "-z", commit).split(b"\0"):
        if row:
            meta, _, path = row.partition(b"\t")
            out[path.decode()] = meta.split()[2].decode()
    return out


def blobs(directory, idents):
    """blob id -> content."""
    idents = sorted(set(idents))
    data = git(directory, "cat-file", "--batch", stdin="".join(i + "\n" for i in idents).encode())
    out, at = {}, 0
    for ident in idents:
        end = data.index(b"\n", at)
        size = int(data[at:end].split()[2])
        out[ident] = data[end + 1:end + 1 + size]
        at = end + 1 + size + 1
    return out


def history(directory):
    """The commits, oldest first: (id, author and committer, message)."""
    if not git(directory, "rev-list", "-n1", "--all").strip():
        return []
    rows = git(directory, "log", "--reverse", "-z", "--format=%H%n%an <%ae>%n%cn <%ce>%n%B").decode().split("\0")
    out = []
    for row in rows:
        if row.strip():
            ident, by, committer, message = row.split("\n", 3)
            out.append((ident, {by, committer}, message.strip("\n")))
    return out


def check_history(root, vault, authors, given=(), fragments=()):
    """The history has every write once, in a commit that holds it; no commit ever held half a
    write, or a file that no write by one of the `authors` made; and the last one is what is on
    disk. `given` has the paths, or their beginnings, that the evaluation itself put in the vault."""
    problems, directory = [], os.path.join(root, "vaults", vault)
    held = {p[len(vault) + 1:]: c for p, c in durable.files(root).items() if p.startswith(vault + "/")}
    held = {p: c for p, c in held.items() if not durable.TEMPORARY.match(os.path.basename(p))}
    commits = history(directory)
    if not commits:
        return ["the vault has no commit"]
    git(directory, "fsck", "--strict", "--no-dangling")
    trees = [tree(directory, ident) for ident, _, _ in commits]
    # The notes that writes go to and the logs, in every commit; the rest only in the last.
    entries, _ = durable.log(durable.files(root))
    notes = {e["note"] for e in entries if e["vault"] == vault}
    kept = [{p: b for p, b in t.items() if p in notes or p.startswith(".exograph/")} for t in trees]
    content = blobs(directory, [b for t in kept for b in t.values()] + list(trees[-1].values()))
    if {p: content[b] for p, b in trees[-1].items()} != held:
        problems.append("the last commit is not what is on disk")
    problems += ["commit %s: it has the temporary file %s" % (ident[:12], p) for (ident, _, _), t in zip(commits, trees)
                 for p in t if durable.TEMPORARY.match(os.path.basename(p))]
    allowed = tuple(given) + (".exograph/",)        # what is under that is looked at below
    problems += ["commit %s: it has %s, which no write made" % (ident[:12], p) for (ident, _, _), t in zip(commits, trees)
                 for p in t if p not in notes and not p.startswith(allowed)]
    before, everything, earlier = set(), [], {}
    there = collections.defaultdict(set)        # note -> the writes that are in it
    for (ident, people, message), files in zip(commits, kept):
        logged, _ = durable.log({"%s/%s" % (vault, p): content[b] for p, b in files.items()})
        added = [e["id"] for e in logged if e["id"] not in before]
        gone = before - {e["id"] for e in logged}
        named = [x[len(TRAILER):] for x in message.split("\n") if x.startswith(TRAILER)]
        subject = "exograph: %d write%s" % (len(named), "" if len(named) == 1 else "s")
        short = "commit %s" % ident[:12]
        if people != {COMMITTER}:
            problems.append("%s: it is by %s" % (short, ", ".join(sorted(people))))
        if sorted(named) != sorted(added) or gone:
            problems.append("%s: it names the writes %r and its log adds %r and loses %r" % (short, named, added, sorted(gone)))
        if named and message.split("\n")[0] != subject:
            problems.append("%s: its subject is %r" % (short, message.split("\n")[0]))
        # Notes and logs are only added to, and an author's record is never changed.
        now = {p: content[b] for p, b in files.items()}
        for path, old in earlier.items():
            new = now.get(path, b"")
            if not new.startswith(old) or path.startswith(".exograph/authors/") and new != old:
                problems.append("%s: it takes something away from %s" % (short, path))
        for path in now:
            wrong = path.startswith(".exograph/") and now[path] != earlier.get(path) and \
                not durable.TEMPORARY.match(os.path.basename(path)) and strange(vault, path, now[path], authors, fragments)
            if wrong:
                problems.append("%s: %s: %s" % (short, path, wrong))
        earlier = now
        before |= set(added)
        everything += named
        for note in notes:
            blob = files.get(note)
            try:
                chain = durable.landed([e for e in logged if e["note"] == note], blob and content[blob])
                late = {e["id"] for e in chain} - there[note] - set(added)
                if late:
                    problems.append("%s: %s has the writes %r, which an earlier commit logged" % (short, note, sorted(late)))
                there[note] |= {e["id"] for e in chain}
                for e in chain:
                    if ".exograph/authors/%s.md" % e["author"] not in files:
                        problems.append("%s: it has write %s and no record of its author" % (short, e["id"]))
            except ValueError:
                problems.append("%s: it has %s as no logged write left it" % (short, note))
    if sorted(everything) != sorted(e["id"] for e in entries if e["vault"] == vault):
        problems.append("the history names the writes %r" % everything)
    return problems


def head(root, vault):
    return git(os.path.join(root, "vaults", vault), "rev-parse", "HEAD").decode().strip()


def heads(root):
    """The last commit of every vault that has one: [(vault, commit)]."""
    out, top = [], os.path.join(root, "vaults")
    for folder, dirs, _ in os.walk(top):
        if ".git" in dirs and git(folder, "rev-list", "-n1", "--all").strip():
            vault = os.path.relpath(folder, top).replace(os.sep, "/")
            out.append((vault, head(root, vault)))
        dirs[:] = [d for d in dirs if not d.startswith(".")]
    return out


def check_kept(root, vault, old):
    """The history that ended in the commit `old` is still part of the one there is now."""
    try:
        git(os.path.join(root, "vaults", vault), "merge-base", "--is-ancestor", old, "HEAD")
        return []
    except subprocess.CalledProcessError:
        return ["%s: the commit %s is no longer in the history" % (vault, old[:12])]


def check_read(root, vault, note, body):
    """A detailed `read` against the files: text, checksum, and for every line its place, its
    write and its whole author."""
    want = durable.expected(root, vault, note, [vault], [])
    if body is None:
        return [] if want["text"] is None else ["%s: `read` finds no such note" % note]
    got = [(x["loc"]["lines"][0], x["loc"]["line_id"], x.get("write_id"), x["author"]["id"]) for x in body["lines"]]
    problems = []
    if (body["text"], body["loc"]["checksum"]) != (want["text"], want["checksum"]):
        problems.append("%s: `read` does not serve the file" % note)
    if got != want["lines"]:
        problems.append("%s: `read` gives the lines %s, and the files %s" % (
            note, json.dumps(got), json.dumps(want["lines"])))
    return problems


def check_authors(note, body, expected):
    """The author `read` gives for each line of an attempt, with its chain, owners and trust."""
    by_id = {by["id"]: by for _, by, _, _ in expected}
    return ["%s: `read` gives the author %s" % (note, json.dumps(x["author"], sort_keys=True))
            for x in (body or {"lines": []})["lines"] if x["author"] != by_id.get(x["author"]["id"])]
