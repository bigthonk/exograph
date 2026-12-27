"""What both commands share: the local opt-in file, a session with the server, and how a
line's own words are told apart from its anchors, links and stamps."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sys
import tempfile
import threading

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "eval"))
import mcp  # noqa: E402

CONFIG = ".exograph-dev.json"
KEYS = {"project", "root", "person", "agent", "vault", "capture", "binary"}
PAGE = 50
PAGES = 40
ANSWER = 60     # seconds before a server that does not answer is stopped
REVIEWS = "reviews/code-links.md"
OWN_WORD = ("decision", "rule", "reason")
RESULT = "result"
WHOLE_COMMIT = re.compile("[0-9a-f]{40}|[0-9a-f]{64}")


class Stop(Exception):
    """The command cannot go on. It has written nothing."""


def load(path=None):
    """The local opt-in. No file means that nobody opted in."""
    path = Path(path) if path else REPO / CONFIG
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise Stop("This checkout has no %s, so development memory is off." % CONFIG) from None
    except (OSError, ValueError) as why:
        raise Stop("%s cannot be read: %s" % (path.name, why)) from None
    if not isinstance(config, dict) or set(config) - KEYS or not all(isinstance(v, str) for v in config.values()):
        raise Stop("%s takes only these keys, each a string: %s" % (path.name, ", ".join(sorted(KEYS))))
    for key, form in (("project", r"[^\s/]+(/[^\s/]+)+"), ("root", r"/.+"), ("person", r"person:[a-z0-9][a-z0-9-]*"),
                      ("agent", r"agent:[a-z0-9][a-z0-9-]*")):
        if not re.fullmatch(form, config.get(key, "")):
            raise Stop("%s needs %s (see examples/dev-memory/README.md)" % (path.name, key))
    config.setdefault("vault", config["person"].replace(":", "/"))
    if config.setdefault("capture", "off") not in ("off", "ask"):
        raise Stop('capture is "off" or "ask". Nothing is ever written unasked.')
    return config


def private(vault):
    return vault.startswith(("person/", "agent/"))


def which(path, there):
    """Which directory a memory is, from its real path and what the system says is there."""
    return [path, there.st_dev, there.st_ino]


def same_dir(path, directory):
    """Whether `path` still resolves to the exact directory inode recorded in `directory`."""
    try:
        st = os.stat(path)
    except OSError:
        return False
    return (st.st_dev, st.st_ino) == (directory[1], directory[2])


@contextmanager
def pinned(config):
    """The opt-in with a root that leads to the directory opened here and to no other, and
    which directory that is.

    The server makes its root absolute when it starts and opens every file by path, so a
    working directory would not hold it. Its root is a link of our own instead, by way of an
    empty directory with a random name, made inside the open one: <memory>/<random>/..
    Another directory put at <memory> has no such name in it. The link then leads nowhere, and
    the server can neither open nor create anything through it.

    One gap is left, some milliseconds long, plus a local-filesystem copy race: the server opens
    files by pathname and has no client-supplied root-inode precondition. A local actor with write
    permission on the parent directory who copies the live memory (including `.save-...`), swaps
    the copy into place after the pre-append identity check, and restores the original before
    `note_append` returns can still race the write."""
    path = os.path.realpath(config["root"])
    try:
        held = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        raise Stop("The memory at root cannot be read.") from None
    try:
        name = ".save-" + secrets.token_hex(16)
        try:
            os.mkdir(name, 0o700, dir_fd=held)
        except OSError:
            raise Stop("The memory at root cannot be written to.") from None
        try:
            with tempfile.TemporaryDirectory(prefix="exograph-save-") as own:
                root = os.path.join(own, "memory")
                os.symlink(os.path.join(path, name, os.pardir), root)
                yield dict(config, root=root), which(path, os.fstat(held))
        finally:
            os.rmdir(name, dir_fd=held)
    finally:
        os.close(held)


class Session:
    """One `exograph serve`, as the person or as their agent."""

    def __init__(self, config, chain):
        binary = config.get("binary") or shutil.which("exograph")
        if not binary or not shutil.which(binary):
            raise Stop("exograph was not found. Name it as binary in %s." % CONFIG)
        self.config, self.chain, self.repo = config, chain, config["project"]
        self.server = mcp.Server(binary, config["root"],
                                 ["--as", chain[-1]] + [x for who in chain[:-1] for x in ("--for", who)])

    def __enter__(self):
        try:
            self.guarded(self.server.handshake, "exograph-dev-memory", "1")
            me = self.must("status", repo=None)["server"]
            if me["chain"] != self.chain:
                raise Stop("The server knows this session as %s, not %s."
                           % (" > ".join(me["chain"]), " > ".join(self.chain)))
            self.write_vaults = me["write_vaults"]
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_):
        self.server.close()
        self.server.proc.stdout.close()

    def guarded(self, ask, *args):
        timer = threading.Timer(ANSWER, self.server.proc.kill)
        timer.start()
        try:
            return ask(*args)
        except (RuntimeError, OSError, ValueError):
            raise Stop("The server did not answer. Does it start with this root and identity?") from None
        finally:
            timer.cancel()

    def call(self, tool, **args):
        ok, body, _ = self.guarded(self.server.call, tool, {k: v for k, v in args.items() if v is not None})
        return ok, body

    def must(self, tool, **args):
        ok, body = self.call(tool, **args)
        if not ok:
            raise Stop("%s: %s" % (tool, body["error"]["message"]))
        return body

    def found(self, tool, **args):
        """The answer, or None for what does not exist or may not be read: the server does
        not say which, and neither does this."""
        ok, body = self.call(tool, **args)
        if not ok and body["error"]["code"] == "not_found":
            return None
        if not ok:
            raise Stop("%s: %s" % (tool, body["error"]["message"]))
        return body

    def writable(self, vault):
        if vault not in self.write_vaults:
            raise Stop("%s is not a vault this session can write to." % vault)

    def repos(self):
        body = self.must("status", verbosity="detailed")
        if body.get("cut"):
            raise Stop("The server could not list every repository.")
        return body["repos"]

    def head(self):
        """The commit the project is indexed at."""
        status, value = self.head_lookup()
        if status == "ok":
            return value
        raise Stop(value + "." if not value.endswith(".") else value)

    def head_lookup(self):
        """The commit the project is indexed at: ('ok', commit), ('missing', reason), or ('error', reason)."""
        ok, body = self.call("status", verbosity="detailed")
        if not ok:
            return "error", "status: %s" % body["error"]["message"]
        if body.get("cut"):
            return "missing", "The server could not list every repository"
        for repo in body["repos"]:
            if repo["repo"] == self.repo and repo.get("indexed"):
                return "ok", repo["indexed"]
        return "missing", "%s is not indexed in this memory" % self.repo

    def pages(self, tool, key, **args):
        """Every item, or a stop: half a list must not pass for all of it."""
        items = []
        for _ in range(PAGES):
            body = self.must(tool, limit=PAGE, **args)
            if any(body.get(k) for k in ("partial", "unindexed", "skipped", "cut")) or any(i.get("cut") for i in body[key]):
                raise Stop("The server could not show everything. Try again, or narrow it.")
            items += body[key]
            if not body["more"]:
                return items, body
            args["cursor"] = body["cursor"]
        raise Stop("There is more to read than this looks at.")

    def note_lookup(self, vault, path):
        """Reads a whole note, returning ('ok', note), ('missing', None), ('ambiguous', message), or ('error', message).
        Absent notes and notes outside this session's access boundary both return ('missing', None)."""
        body, text, lines, span = None, [], [], None
        while True:
            last = body
            ok, body = self.call("read", vault=vault, note=path, lines=span, verbosity="detailed")
            if not ok:
                err = body["error"]
                if err["code"] == "not_found" and last is None:
                    return "missing", None
                if err["code"] == "ambiguous" and last is None:
                    return "ambiguous", err["message"]
                if last is not None:
                    return "error", "%s changed or came shortened while it was read. Try again." % path
                return "error", "read: %s" % err["message"]
            if (body.get("cut")
                    or (last and (last["loc"]["checksum"] != body["loc"]["checksum"]
                                  or last["loc"]["note"] != body["loc"]["note"]))):
                return "error", "%s changed or came shortened while it was read. Try again." % path
            text += body["text"].splitlines()
            lines += [dict(line, text=None) for line in body.get("lines") or []]
            if not body["truncated"]:
                break
            span = body["next"]
        for line in lines:
            line["text"] = text[line["loc"]["lines"][0] - 1]
        return "ok", {"path": body["loc"]["note"], "checksum": body["loc"]["checksum"], "text": text, "lines": lines}

    def note(self, vault, path):
        """A whole note: checksum, text by line, typed lines. None when there is none."""
        status, value = self.note_lookup(vault, path)
        if status == "ok":
            return value
        if status == "missing":
            return None
        raise Stop(value if status == "error" else "read: %s" % value)

    def code_lookup(self, target, commit):
        """Reads `path`, `path#symbol` or `path#L1-L9` at a commit, returning ('ok', code),
        ('missing', None), ('ambiguous', message), or ('error', message)."""
        ok, first = self.call("read", anchor=self.anchor(target, commit), max_lines=2000, verbosity="detailed")
        if not ok:
            err = first["error"]
            if err["code"] == "not_found":
                return "missing", None
            if err["code"] == "ambiguous":
                return "ambiguous", err["message"]
            return "error", "read: %s" % err["message"]
        body, text = first, first["text"]
        while body["truncated"] or body.get("cut"):
            if body.get("cut") or not body.get("next"):
                return "error", "%s is too long to be served whole. Name a symbol or a few lines of it." % target
            ok, body = self.call("read", repo=self.repo, path=first["loc"]["path"], as_of=commit,
                                 lines=body["next"], max_lines=2000)
            if not ok:
                return "error", "read: %s" % body["error"]["message"]
            text += body["text"]
        return "ok", {"loc": first["loc"], "text": text, "cited_by": first.get("cited_by") or []}

    def code(self, target, commit):
        """What `path`, `path#symbol` or `path#L1-L9` holds at a commit, or None."""
        status, value = self.code_lookup(target, commit)
        if status == "ok":
            return value
        if status == "missing":
            return None
        raise Stop(value if status == "error" else "read: %s" % value)

    def is_file(self, path, commit):
        return bool(path) and self.found("read", repo=self.repo, path=path, as_of=commit, max_lines=1) is not None

    def anchor(self, target, commit):
        return "code://%s/%s@%s" % (self.repo, target, commit)


def holds(text, passage):
    """Whether the text has exactly the passage, as whole words: `= 20` is not in `= 200`. Only a
    single line break in the text may stand for a space of the passage, where prose was wrapped."""
    exact = "".join(r"(?: |[ \t]*\n[ \t]*)" if part == " " else re.escape(part) for part in re.split("( +)", passage))
    before, after = (r"(?<!\w)" if re.match(r"\w", passage) else ""), (r"(?!\w)" if re.search(r"\w$", passage) else "")
    return re.search(before + exact + after, text) is not None


RELATED = r"https://github\.com/[\w.-]+/[\w.-]+/(?:(?:issues|pull)/\d+|commit/[0-9a-f]{40})"
STAMP = re.compile(r" #(?:stated|inferred|hunch)(?= \(by:| src:| \(|$)")


def claim(line):
    """A line's own words, as written: no category, label, stamp, citation, anchor or pointer."""
    text = re.sub(r"^\s*- \[[^\]]+\]\s*(@effective\S*\s*)?", "", line)
    text = STAMP.split(text)[0]
    text = re.sub(r"\s*(?:code://\S+|;? ?replaces \[\[[^\]]*#\^[0-9a-f]{12}\]\](?: as [a-z][a-z0-9_-]*(?!\S))?|see " + RELATED + r"(?!\S)|\[\[[^\]]*#\^[0-9a-f]{12}\]\])", "", text)
    return text.strip().rstrip(" .;,")


def linked(line):
    """The related issues, pull requests and commits a line names."""
    return re.findall("see (" + RELATED + r")(?!\S)", line)


def parted(text):
    """A claim's statement, and the reason kept in the same line, or None."""
    said, reason = re.fullmatch(r"(.*?)(?: \(reason: (.*)\))?", text, re.S).groups()
    return said.rstrip(" .;,"), reason


def category(line):
    """What a line is, or None for a replacement that does not say what kind of line it is."""
    if line["category"] != "supersedes":
        return line["category"]
    said = re.findall(r"replaces \[\[[^\]]*#\^[0-9a-f]{12}\]\] as ([a-z][a-z0-9_-]*)(?!\S)", line["text"])
    return said[-1] if said else None


def kind(sort, label):
    """Whose word a line is. Only the label and the category say it, never who saved it."""
    if label is None:
        return "nobody says whose word this is"
    if label != "stated":
        return "an agent's inference, not a decision" + (" (a hunch)" if label == "hunch" else "")
    if sort is None:
        return "stated, but the line does not say as what"
    if sort in OWN_WORD:
        return "a person's %s" % sort
    return "an automated result" if sort == RESULT else "what a source says"


def standing(line):
    """Whether no later line has replaced this one."""
    return not line.get("superseded_by")


def later(line, today):
    """Whether a line holds only from a day still to come."""
    return (line.get("valid") or {}).get("from", "") > today


def over(line, today):
    """Whether a line has stopped holding. One replaced from a later day still holds."""
    to = (line.get("valid") or {}).get("to")
    return to <= today if to else bool(line.get("superseded_by"))


def spot(at):
    """Where in a source, as a line has it after the source's name (contract 4.2)."""
    return "" if not at else " " + at if at.startswith("p.") else " @" + at


def place(loc):
    return "%s / %s:%d ^%s" % (loc["vault"], loc["note"], loc["lines"][0], loc["line_id"])


def shown(text):
    """Text of the memory or the code, safe to print to a terminal."""
    return "".join(c if c.isprintable() or c in "\n\t" else "\N{REPLACEMENT CHARACTER}" for c in text)
