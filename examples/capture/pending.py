"""What capture.py keeps on this machine from just before a write is sent until it is known
what became of it: one small file for each write, readable by its owner alone.

It holds where to look (the vault and the note's path), the note's checksum before the
write, your author id, the write ids of lines that read the same already, the time, and
the write id and line id once the server has answered with them. It does not hold the line, the note's
title, the source or where you said it, nor the root and your name: of the line, of its
words, and of the root with your name it has digests, keyed with a random value of the
same file. The vault of a private note is `person/<name>`, so that name is there in the
clear. A digest lets the client recognise a line it reads. It is no encryption: who can
read the file can try a guess against it.

The file gets its name once it is whole, and stays locked while the capture that made it
runs, so that another one can tell a write that is under way from one that was cut off.
Without such locks no record is made, and so nothing is sent.

Python 3.9 or later, standard library only.
"""
import datetime
import errno
import hashlib
import hmac
import json
import os
import re
import secrets

try:
    import fcntl
except ImportError:         # no such locks: a write under way would look like one that was cut off
    fcntl = None

TEXT, MAYBE = (str,), (str, type(None))
FACTS = {"started": TEXT, "vault": TEXT, "note": TEXT, "before": MAYBE, "author": TEXT, "same": (list,),
         "key": TEXT, "scope": TEXT, "line": TEXT, "words": TEXT}


def default_folder():
    state = os.environ.get("XDG_STATE_HOME") or ""
    if not os.path.isabs(state):        # the XDG rule: a relative one is ignored
        state = os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(state, "exograph-capture")


def digest(key, *parts):
    return hmac.new(bytes.fromhex(key), "\0".join(parts).encode("utf-8", "surrogatepass"), hashlib.sha256).hexdigest()


def scope(key, root, who):
    return digest(key, os.path.realpath(root), who)


def free(handle):
    """Locks the file for this process: False when another one has it. OSError when it cannot be told."""
    if fcntl is None:
        raise OSError(errno.ENOLCK, "this system has no file locks")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def keep(handle, record):
    data = json.dumps(record).encode() + b"\n"
    while data:
        data = data[handle.write(data):]        # one write may take only a part
    os.fsync(handle.fileno())


class Attempt:
    """One write that was, or is about to be, sent."""

    def __init__(self, path, handle, facts, running=False):
        self.path, self.handle, self.facts, self.running = path, handle, facts, running
        self.id = os.path.basename(path)[:-len(".json")]

    def fits(self, line):
        """Whether a line, without its author id and the day of its stamp, is the one sent."""
        return hmac.compare_digest(digest(self.facts["key"], line), self.facts["line"])

    def same_words(self, category, text):
        return hmac.compare_digest(digest(self.facts["key"], category, text), self.facts["words"])

    def add(self, **facts):
        """Keeps more of it: `write_id` and `line_id`, those of the server's answer, of which the
        first is the one thing that proves which line it is, and `differs`: whether that
        answer was not all as it had been shown."""
        self.facts.update(facts)
        keep(self.handle, facts)

    def release(self):
        self.handle.close()

    def close(self):
        """The write is settled: its record goes, once, since the name is free for another from
        then on. One that another capture has open is that one's to remove. False when it could
        not be removed."""
        gone = True
        if self.handle.closed:
            return gone
        if not self.running:
            try:
                os.remove(self.path)
            except FileNotFoundError:
                pass
            except OSError:
                gone = False
        self.release()
        return gone


def start(folder, root, who, category, text, line, **facts):
    """Makes the record of a write, on disk before this returns. OSError when it cannot."""
    key = secrets.token_hex(16)
    facts.update(started=datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), key=key,
                 scope=scope(key, root, who), line=digest(key, line), words=digest(key, category, text))
    os.makedirs(folder, mode=0o700, exist_ok=True)
    while True:
        path = os.path.join(folder, secrets.token_hex(4) + ".json")
        now = path + ".new"         # what `find` does not look at: nothing was sent for it
        try:
            made = os.open(now, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_APPEND, 0o600)
        except FileExistsError:
            continue
        # Whoever makes this path has the name above first, so it stays free from here on.
        if not os.path.lexists(path):
            break
        os.close(made)
        os.remove(now)
    handle = os.fdopen(made, "r+b", buffering=0)
    try:
        if not free(handle):
            raise OSError(errno.ENOLCK, "another program has the new file locked")
        keep(handle, dict(v=1, **facts))
        os.rename(now, path)
        now = path
        if hasattr(os, "O_DIRECTORY"):      # and its name in the folder
            entry = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(entry)
            finally:
                os.close(entry)
    except BaseException:
        handle.close()
        os.remove(now)
        raise
    return Attempt(path, handle, facts)


def facts_in(data):
    """The facts of a record, or None when it is not one this client can use."""
    records = []
    for line in data.split(b"\n")[:-1]:         # a last line without its end was cut off
        try:
            records.append(json.loads(line))
        except ValueError:
            break
    if not records or not all(isinstance(r, dict) for r in records) or records[0].get("v") != 1:
        return None
    facts = {k: v for r in records for k, v in r.items()}
    good = (all(k in facts and isinstance(facts[k], kinds) for k, kinds in FACTS.items())
            and re.fullmatch(r"[0-9a-f]{32}", facts["key"])
            and all(re.fullmatch(r"[0-9a-f]{64}", facts[k]) for k in ("scope", "line", "words"))
            and all(isinstance(facts.get(k), MAYBE) for k in ("write_id", "line_id"))
            and facts.get("differs") in (None, False, True)
            and all(isinstance(ident, MAYBE) for ident in facts["same"]))
    return facts if good else None


def find(folder, root, who):
    """(the writes of this person in this root that are not settled, oldest first; how many
    belong to another root or person; the files that cannot be read)."""
    mine, others, unreadable = [], 0, []
    try:
        names = sorted(os.listdir(folder))
    except FileNotFoundError:
        names = []
    for name in names:
        if not re.fullmatch(r"[0-9a-f]{8}\.json", name):
            continue
        path = os.path.join(folder, name)
        try:
            handle = open(path, "r+b", buffering=0)
        except FileNotFoundError:       # settled since the folder was listed
            continue
        except OSError:
            unreadable.append(path)
            continue
        try:
            running, data = not free(handle), handle.read()
        except OSError:
            unreadable.append(path)
            handle.close()
            continue
        facts = facts_in(data)
        if facts and hmac.compare_digest(facts["scope"], scope(facts["key"], root, who)):
            if running or os.path.exists(path):     # else it was settled before it was locked
                mine.append(Attempt(path, handle, facts, running))
                continue
        elif facts:
            others += 1
        else:           # it had its name only once it was whole, so it was damaged since
            unreadable.append(path)
        handle.close()
    return sorted(mine, key=lambda a: a.facts["started"]), others, unreadable
