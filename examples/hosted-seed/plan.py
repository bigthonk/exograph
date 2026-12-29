#!/usr/bin/env python3
"""Shows which lines of a private memory would go into a hosted vault, and writes nothing else.

    python3 examples/hosted-seed/plan.py --root <root> --as person:<you> selection.toml
    python3 examples/hosted-seed/plan.py --root <root> --as person:<you> selection.toml --out manifest.json

The selection names every note or line that may go. This prints the lines as the hosted vault
would hold them, and those held back for you to look at. The memory is read through its own
server, by `read`, `links` and `status`. With --out the lines go into a manifest.
Add --bind to check the source again on apply. README.md has the rest.

Exits 0 when every chosen line can go, 1 when some are held back, 2 when nothing could be planned.
Python 3.11 or later, standard library only.
"""
import argparse
import math
import os
import re
import sys
import tomllib
import urllib.parse

import manifest
from manifest import CREDENTIAL, DATE, REVIEWS, UNSAFE, Refused

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path[:0] = [os.path.join(REPO, "eval"), os.path.join(REPO, "examples", "context-export")]
import mcp  # noqa: E402
from context_export import MAX_READS, ExportError, is_cut, read_note, unseen, visible, write  # noqa: E402

BINARY = os.path.join(REPO, "rattle", "rust", "target", "release", "exograph")

# Why a line is held back. The first group cannot be accepted: change the selection, or write
# the line anew in the shared vault. Your own note is never changed.
NEVER = ("credential", "code", "replaced", "category", "form")
ACCEPTABLE = ("maybe-credential", "path", "uncited", "broken", "reference", "disputed", "hidden")
# What accepting does, where it does more than let the line go as it is.
ACCEPTED = {"uncited": ". Accepting it leaves the citation out", "broken": ". Accepting it leaves out a citation, and keeps code",
            "reference": ". Accepting it keeps the words, and no link"}

CHATS = {word + s for word in ("chat", "conversation", "transcript", "session", "thread", "message", "dm", "call")
         for s in ("", "s")}
PRIVATE_PATH = re.compile(r"""(?xi)
    (?<![\w/])(?:~/|\$HOME\b|%USERPROFILE%|/(?:home|Users|root|etc|mnt|media|private|var|tmp|opt)/|[A-Z]:\\|\\\\\w) | \bfile://
  | (?<![\w.])\.(?:env|ssh|aws|gnupg|netrc|npmrc|pgpass|kube|docker|git-credentials)\b | \bid_(?:rsa|dsa|ecdsa|ed25519)\b
  | \w\.(?:pem|key|p12|pfx|jks|keystore|kdbx)\b
  | (?<![\w-])(?:secrets?|credentials?|private|personal|people|hr|legal|medical|health|payroll|salar(?:y|ies)|compensation|interviews?)/
""")
MAYBE_CREDENTIAL = re.compile(r"(?i)\b(?:pass(?:word|wd|phrase|code)?|secret|token|key|pin)\s+(?:is|was)\s+\S+")
LONG_WORD = re.compile(r"[A-Za-z0-9+/_=-]{20,}")
MAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Words that lean on something the reader of the shared vault does not have.
LEANS = re.compile(r"""(?xi)
    \bhttps?://\S+ | \b(?:see|as|mentioned|described|noted|listed|discussed|said|agreed)\s+(?:above|below|before|earlier|previously|yesterday)\b
  | \b(?:above|below|previous|last|other|same)\s+(?:note|line|decision|entry|point|chat|session|meeting|call|thread|conversation)\b
  | \bas\s+(?:discussed|agreed|mentioned|noted)\b
  | \b(?:this|that|our|my|the)\s+(?:chat|session|conversation|thread|call|dm|transcript|private\s+note)\b
  | [\w./-]*\w\.md\b | \#\^[0-9a-f]+
""")

DATES = r"\((?:%s)\)" % DATE
STAMP = r"\(by:[a-z0-9][A-Za-z0-9-]*(?:@[0-9a-f]{8})? %s\)" % DATE
# The tokens of contract 4.2 that the server writes itself, links, and anchors. In the order in
# which one of them can hold another.
TOKEN = re.compile(r"(?P<before>\s*)(?:(?<![\w])src:\[\[(?P<source>[^\[\]]+)\]\](?: @m\d+\b| @%s(?![\w-])| p\.\d+\b)?"
                   r"|\[\[(?P<link>[^\[\]]+)\]\]|(?P<anchor>code://\S+)|(?P<own>(?<!\S)#(?:stated|inferred|hunch)(?![\w-])|%s"
                   r"|\(unsourced - owner fiat, [^)]*\)|@effective:%s|@effective\[%s,(?:%s)?\)))"
                   % (DATE, STAMP, DATE, DATE, DATE))
LEFT_OVER = re.compile(r"\(by:|src:\[\[|@effective|\(unsourced - |(?<!\S)#(?:stated|inferred|hunch)(?![\w-])|%s$" % DATES)
EFFECTIVE = re.compile(r"@effective(?::(%s)|\[(%s),(%s)?\))" % (DATE, DATE, DATE))
ANCHOR = re.compile(r"code://(\S+?)@(?:[0-9a-f]{64}|[0-9a-f]{40})(?![0-9A-Za-z])")


class Memory(mcp.Server):
    """The private root, read through its own server. What that server says is not passed on."""

    def __init__(self, binary, root, who, principal=None):
        self.chain = [name for name in (principal, who) if name]
        self.who = " > ".join(self.chain)
        super().__init__(binary, root, ["--as", who] + (["--for", principal] if principal else []))
        try:
            self.handshake("hosted-seed-plan", "1")
        except (RuntimeError, OSError):
            self.close()
            raise Refused("no server started for %s on this root; `exograph call --root <root> --as <you> status` "
                          "says why" % self.who) from None

    def call(self, tool, args):
        if tool not in ("read", "links", "status"):
            raise ValueError("planning only reads")
        ok, body = super().call(tool, args)[:2]
        if ok and "vault" in args and args["vault"] not in body["vaults"]:
            raise Refused("the local answer did not cover the selected vault")
        return ok, body

    def close(self):
        super().close()
        self.proc.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class Selection:
    """What the person chose. Every name in it was typed for this, so it may be shown."""

    def __init__(self, data):
        try:
            value = tomllib.loads(data.decode())
        except (ValueError, RecursionError):
            raise Refused("the selection is not TOML") from None
        self.members(value, "the selection", {"version": int, "from": dict, "to": dict, "note": list}, {"source": list})
        if value["version"] != 1:
            raise Refused("the selection is of another version than 1")
        self.members(value["from"], "[from]", {"vault": str})
        self.members(value["to"], "[to]", {"organisation": str, "vault": str}, {"repos": list})
        self.vault = value["from"]["vault"]
        self.to = {name: value["to"][name] for name in ("organisation", "vault")}
        if not manifest.VAULT.fullmatch(self.to["vault"]) or not manifest.one_line(self.to["organisation"]):
            raise Refused("[to] needs an organisation, and a vault such as team/engineering")
        self.repos = value["to"].get("repos", [])
        if not all(isinstance(repo, str) and re.fullmatch(r"[^\s/@#]+(?:/[^\s/@#]+)+", repo) for repo in self.repos):
            raise Refused("`repos` lists whole repository ids, such as github.com/acme/queue")
        self.notes, self.sources = {}, {}
        for source in value.get("source", []):
            self.members(source, "[[source]]", {"from": str, "to": str})
            self.once(self.sources, source, True)
            self.sources[source["from"]] = source["to"]
        for note in value["note"]:
            self.members(note, "[[note]]", {"from": str, "to": str, "title": str}, {"line": list})
            self.once(self.notes, note, False)
            if not manifest.one_line(note["title"]):
                raise Refused("the title of %s is not one line of at most %d characters" % (note["to"], manifest.MAX_FIELD))
            if note["title"].casefold() in {other["title"].casefold() for other in self.notes.values()}:
                raise Refused("two notes would have the title %s" % note["title"])
            lines = {}
            for line in note.get("line", []):
                self.members(line, "[[note.line]]", {"id": str}, {"category": str, "accept": list})
                if not re.fullmatch(r"[0-9a-f]{12}", line["id"]) or line["id"] in lines:
                    raise Refused("%s: every line has its own id of 12 hex digits" % note["from"])
                category = line.get("category", "note")
                if not manifest.CATEGORY.fullmatch(category) or category in REVIEWS + ("x",):
                    raise Refused("%s: %r is no category an imported line can have" % (note["from"], category))
                for name in line.get("accept", []):
                    if name not in ACCEPTABLE:
                        raise Refused("%s: %r cannot be accepted; these can: %s" % (note["from"], name, ", ".join(ACCEPTABLE)))
                lines[line["id"]] = line
            if "line" in note and not lines:
                raise Refused("%s: `line` is empty; leave it out to choose the whole note" % note["from"])
            self.notes[note["from"]] = {"to": note["to"], "title": note["title"], "lines": lines}
        if any(map(CREDENTIAL.search, manifest.texts([list(self.to.values()), list(self.sources.values()), list(self.notes.values())]))):
            raise Refused("a path or a title in the selection looks like a credential")
        if not self.notes:
            raise Refused("the selection names no note")

    @staticmethod
    def members(value, where, needed, optional={}):
        if not isinstance(value, dict) or not set(needed) <= set(value) <= set(needed) | set(optional):
            raise Refused("%s has %s%s" % (where, ", ".join(needed), " and may have " + ", ".join(optional) if optional else ""))
        for name, kind in {**needed, **optional}.items():
            if name in value and type(value[name]) is not kind:
                raise Refused("%s: `%s` is of another type" % (where, name))

    @staticmethod
    def once(seen, entry, source):
        """Each path once, on either side, and only where such a file can be."""
        what = "a source is a file under sources/" if source else "a note is a file outside sources/, whose text is never copied"
        for path in (entry["from"], entry["to"]):
            if not manifest.note_path(path, source) or any(map(unseen, path)):
                raise Refused("%s cannot be used: %s, by its path in the vault" % (path, what))
        taken = {(x["to"] if isinstance(x, dict) else x).casefold() for x in seen.values()}
        if entry["from"] in seen or entry["to"].casefold() in taken:
            raise Refused("%s is chosen twice" % entry["from"])


def front(text):
    """The frontmatter and the rest: {key: all that stands under it, on one line}, body. A value
    may go on below its key, wrapped or as a list (contract 4.1)."""
    lines = [line.rstrip() for line in text.removeprefix("\ufeff").split("\n")]
    if lines[0] != "---" or "---" not in lines[1:]:
        return {}, text
    end, values, key = lines.index("---", 1), {}, None
    for line in lines[1:end]:
        top = re.match(r"([^\s:#-][^:]*):(?:\s+(.*))?$", line)
        if top:
            key = top.group(1).strip("\"'")
            values[key] = top.group(2) or ""
        elif key and not line.lstrip().startswith("#"):
            values[key] += " " + line.strip()
    return {key: value.strip(" [],>|-\"'") for key, value in values.items()}, "\n".join(lines[end + 1:])


def names_on_disk(root, readable):
    """What each note of the root may be called: its title, first heading and file name. Used to
    notice a name in a chosen line, and never shown."""
    names = {}
    vaults = os.path.join(root, "vaults")

    def allowed(path):
        relative = os.path.relpath(path, vaults).replace(os.sep, "/") + "/"
        return any(relative.startswith(v + "/") or (v + "/").startswith(relative) for v in readable)

    for folder, folders, files in os.walk(vaults):
        folders[:] = [name for name in folders if not name.startswith(".") and allowed(os.path.join(folder, name))]
        for file in files:
            path = os.path.join(folder, file)
            if not file.endswith(".md") or not allowed(path) or os.path.islink(path) or not os.path.isfile(path):
                continue
            found = {file[:-3], re.sub(r"[-_]+", " ", file[:-3])}
            try:
                with open(path, "rb") as f:
                    head = f.read(65536).decode("utf-8", "replace")
            except OSError:
                raise Refused("could not check local note names") from None
            values, body = front(head)
            heading = re.search(r"^#{1,6}[ \t]+(.+?)[ \t#]*\r?$", body, re.M)
            found |= {values.get("title", ""), heading.group(1) if heading else ""}
            names[os.path.relpath(path, vaults).replace(os.sep, "/")] = found - {""}
    return names


def naming(names):
    """Finds one of `names` in a text. A plain word such as "queue" is no name: one word counts
    only as it is spelled, and with a capital, a digit or a letter outside ASCII in it. Scripts
    that write no spaces have no word ends to look for."""
    parts = []
    for name in sorted(names, key=len, reverse=True):
        several = len(name.split()) > 1
        if several or (len(name) > 2 and re.search("[A-Z0-9]", name)) or (len(name) > 1 and not name.isascii()):
            before, after = (r"(?<!\w)" if name[0].isascii() else "", r"(?!\w)" if name[-1].isascii() else "")
            parts.append("%s(?%s:%s)%s" % (before, "i" if several else "", re.escape(name), after))
    return re.compile("|".join(parts)) if parts else None


class Planner:
    def __init__(self, memory, root, selection, readable, bound):
        self.memory, self.selection = memory, selection
        self.found = {}         # the target of a link -> the path of the note it leads to, or None
        self.names = names_on_disk(root, readable)
        self.reviews = {}
        self.bound = bound
        self.revisions = {}
        for source in selection.sources:
            self.meet(source, "a source")
        self.chosen = {}        # path -> the lines of the note that were chosen
        self.replaced = {}      # path -> ids of lines of a whole note that later lines replace
        for path, wanted in selection.notes.items():
            self.meet(path, "a note")
            note = read_note(memory, path, selection.vault)
            if (note.vault, note.path) != (selection.vault, path):
                raise Refused("the memory returned a different note")
            if self.revisions[path] != note.checksum:
                raise Refused("%s changed while checking its type" % path)
            missing = set(wanted["lines"]) - set(note.by_id)
            if missing:
                raise Refused("%s has no line %s; an edited line has a new id" % (path, ", ".join(sorted(missing))))
            lines = [line for line in note.lines if not wanted["lines"] or line.id in wanted["lines"]]
            self.replaced[path] = [line for line in lines if not wanted["lines"] and line.obs.get("superseded_by")]
            self.chosen[path] = [line for line in lines if line not in self.replaced[path]]
            twice = {line.id for line in lines if len(note.by_id[line.id]) > 1}
            if twice:
                raise Refused("%s holds the line %s more than once" % (path, ", ".join(sorted(twice))))
        for path, lines in self.chosen.items():
            for line in lines + (self.replaced[path] if self.bound else []):
                self.reviews[path, line.id] = self.related(path, line.id)
                if self.bound:
                    replacements = {(loc["note"], loc["line_id"]) for loc in line.obs.get("superseded_by", [])}
                    linked = {source for name, source, target in self.reviews[path, line.id]
                              if name == "supersedes" and target == (path, line.id)}
                    if replacements != linked:
                        raise Refused("read and links disagree about replacements")
        # A link to a chosen note stays a link while that note has a line that goes. Holding a
        # line back can empty a note, which can hold back another line: until nothing changes.
        carried = set(self.chosen)
        while True:
            self.judge(carried)
            left = {path for path in carried if any(not held for _, _, held, _ in self.judged[path])}
            if left == carried:
                break
            carried = left

    def ask(self, tool, **args):
        ok, body = self.memory.call(tool, {"vault": self.selection.vault, **args})
        code = None if ok else body.get("error", {}).get("code")
        if not ok and code not in ("not_found", "ambiguous"):
            raise Refused("the memory could not answer (%s); try again" % code)
        return body if ok else None

    def meet(self, path, what):
        """Refuses a chosen file that is not there, and one that is a chat."""
        args, parts = {"note": path, "max_lines": 200}, []
        for _ in range(MAX_READS):
            body = self.ask("read", **args)
            if not body or (body["loc"]["vault"], body["loc"]["note"]) != (self.selection.vault, path):
                raise Refused("%s holds no note %s visible to this caller (missing or inaccessible)" % (self.selection.vault, path))
            checksum = body["loc"]["checksum"]
            if self.revisions.setdefault(path, checksum) != checksum:
                raise Refused("%s changed while checking its type" % path)
            if is_cut(body):
                if args["max_lines"] == 1:
                    raise Refused("the local answer about %s was cut short" % path)
                args["max_lines"] = max(1, args["max_lines"] // 4)
                continue
            text = body["text"]
            if not parts and text.removeprefix("\ufeff").split("\n", 1)[0].rstrip() != "---":
                break
            lines = text.split("\n")
            if not parts:
                lines = lines[1:]
            parts.append(text)
            if not body["truncated"] or any(line.rstrip() == "---" for line in lines):
                break
            args["lines"] = body["next"]
        else:
            raise Refused("could not finish checking the type of %s" % path)
        kinds = re.findall(r"[a-z]+", front("".join(parts))[0].get("type", "").casefold())
        if {part.casefold() for part in path.split("/")[:-1]} & CHATS or CHATS & set(kinds):
            raise Refused("%s is a chat or a transcript, which is never %s of an import" % (path, what))

    def leads_to(self, target):
        """The note of the same vault that a link or a citation names."""
        if target not in self.found:
            body = self.ask("read", note=target, max_lines=1)
            self.found[target] = body and body["loc"]["note"]
        return self.found[target]

    def related(self, path, ident):
        """Every review at this line. A failed lookup is never an empty list of reviews."""
        args = {"note": path, "line_id": ident, "direction": "both" if self.bound else "in", "kind": ["relation"]}
        reviews, cursors = [], set()
        while True:
            body = self.ask("links", **args)
            if not body or is_cut(body) or not isinstance(body.get("edges"), list) or type(body.get("more")) is not bool:
                raise Refused("could not check all linked reviews (missing, inaccessible or incomplete)")
            for edge in body["edges"]:
                if edge["name"] in ("supersedes", "contradicts", "endorses"):
                    ends = [edge["from"], edge["to"]]
                    for loc in ends:
                        if loc["vault"] != self.selection.vault:
                            raise Refused("a review is outside the selected vault")
                        if self.revisions.setdefault(loc["note"], loc["checksum"]) != loc["checksum"]:
                            raise Refused("a note changed while checking linked reviews")
                    source, target = [(loc["note"], loc["line_id"]) for loc in ends]
                    if (path, ident) not in (source, target):
                        raise Refused("a review does not match the requested line")
                    reviews.append((edge["name"], source, target))
            if not body["more"]:
                return sorted(reviews)
            cursor = body.get("cursor")
            if not cursor or cursor in cursors:
                raise Refused("could not finish reading linked reviews")
            cursors.add(cursor)
            args["cursor"] = cursor

    def judge(self, carried):
        inside = set().union(*(self.names.get("%s/%s" % (self.selection.vault, path), set()) for path in carried)) if carried else set()
        chosen = {"%s/%s" % (self.selection.vault, path) for path in carried}
        lowered = {name.casefold() for name in inside}
        self.elsewhere = naming({name for path, names in self.names.items() if path not in chosen
                                 for name in names if name.casefold() not in lowered})
        self.judged = {path: [self.line(path, line, carried) for line in lines] for path, lines in self.chosen.items()}

    def line(self, path, line, carried):
        """(the line, its member of the manifest, why it is held back, what was accepted)."""
        choice = self.selection.notes[path]["lines"].get(line.id, {})
        obs, reasons = line.obs, {}

        def hold(name, why):
            reasons.setdefault(name, why)

        words, links = self.words(line, carried, hold)
        made = {"category": choice.get("category", obs["category"]), "text": words,
                "attribution": attribution(obs), "provenance": obs["provenance"], "date": obs.get("date") or obs.get("written")}
        if "category" not in choice:
            if obs["category"] in REVIEWS:
                hold("category", "it points at another line, which has another id there; give it a `category` and the pointer is left out")
            elif not manifest.CATEGORY.fullmatch(obs["category"]) or obs["category"] == "x":
                hold("category", "the server takes no such category; give it another `category`")
        period = [match for match in EFFECTIVE.finditer(line.text)]
        if period:
            made["effective_from"] = period[-1].group(1) or period[-1].group(2)
            if period[-1].group(3):
                made["effective_to"] = period[-1].group(3)

        self.evidence(line, made, hold)
        if not made["provenance"]:
            hold("form", "it has no provenance tag")
        if not made["date"]:
            hold("form", "it has no date, and would be given the day of the import")
        if obs.get("superseded_by"):
            hold("replaced", "a later line replaces it; choose that one")
        if any(name == "contradicts" and target == (path, line.id) for name, _, target in self.reviews[path, line.id]):
            hold("disputed", "another line objects to it")
        self.screen(line, made, links, hold)
        if not reasons.keys() & {"form", "credential", "category"}:
            # What goes has to pass the check that apply.py makes, or one line would stop them all.
            note = self.selection.notes[path]
            made["key"] = manifest.key(self.selection.to, note["to"], made)
            try:
                manifest.check({"version": manifest.VERSION, "to": self.selection.to,
                                "notes": [{"note": note["to"], "title": note["title"], "lines": [made]}]})
            except Refused:
                hold("form", "the server would not take it: it is empty or over %d characters with its attribution, or a date, "
                             "a period or a place in a source is not one that can be written" % manifest.MAX_TEXT)
        accepted = {name: why for name, why in reasons.items() if name in choice.get("accept", ())}
        return line, made, {name: why for name, why in reasons.items() if name not in accepted}, accepted

    def words(self, line, carried, hold):
        """The line's own words: without what the server writes itself, and without links that
        would lead nowhere. Also the targets of the links taken out."""
        text = re.sub(r"^\[[^\]]+\]\s*", "", line.text)
        if line.obs.get("date"):
            text = re.sub(r"\s*%s\s*$" % DATES, "", text)
        targets, links = [], []

        def take(match):
            before, link = match["before"], match["link"]
            if match["anchor"]:
                return match.group()
            if match["source"]:
                targets.append(match["source"].split("|")[0].strip())
            if not link:
                return ""
            target, _, shown = link.partition("|")
            title, _, pointed = target.partition("#^")
            if pointed and line.obs["category"] in REVIEWS:
                return ""
            path = None if pointed else self.leads_to(title.strip())
            if path in carried:
                return "%s[[%s]]" % (before, self.selection.notes[path]["to"])
            links.append(title.strip())
            return before + (shown or title).strip()

        words = TOKEN.sub(take, text).strip()
        if LEFT_OVER.search(words) or sorted(targets) != sorted(source["target"] for source in line.obs["sources"]):
            hold("form", "it is not written as contract 4.2 has it, so its words cannot be told from its tags")
        return words, links

    def evidence(self, line, made, hold):
        """What stands behind the line in the hosted vault: the sources that were allowed, by
        their names there; else its code; else that the import shares none."""
        obs, cited = line.obs, []
        for source in obs["sources"]:
            path = self.leads_to(source["target"])
            if path in self.selection.sources:
                entry = {"title": self.selection.sources[path], **({"at": source["at"]} if source.get("at") else {})}
                if entry not in cited:
                    cited.append(entry)
            elif path is None:
                hold("broken", "it cites a source that is not there")
            else:
                hold("uncited", "it cites a source that no [[source]] allows")
        for anchor in obs["anchors"]:
            if anchor["drift"] != "none":
                hold("broken", {"changed": "the code it cites has changed since", "gone": "the code it cites is gone"}.get(
                    anchor["drift"], "the code it cites cannot be looked up here"))
        if len(ANCHOR.findall(made["text"])) != len(obs["anchors"]) or made["text"].count("code://") != len(obs["anchors"]):
            hold("form", "a code anchor in it is not whole: the server wants the full commit id")
        if cited:
            made["sources"] = cited
        elif obs.get("unsourced"):
            made["unsourced"] = manifest.SAID_IN + obs["unsourced"]
            if not manifest.one_line(made["unsourced"]) or re.search(r"[()\[\]]", made["unsourced"]):
                hold("form", "its unsourced marker cannot be written again")
        elif not obs["anchors"]:
            made["unsourced"] = manifest.NO_SOURCE

    def screen(self, line, made, links, hold):
        """Looks at every word that would be sent, and at the line's own spelling for secrets."""
        secret, texts = False, [made["text"], made.get("unsourced", "")]
        text = "\n".join(texts)
        anchors = [found.group(1) for found in ANCHOR.finditer(text)]
        if CREDENTIAL.search(text) or CREDENTIAL.search(line.text):
            hold("credential", "it holds what looks like a credential")
            secret = True
        elif MAYBE_CREDENTIAL.search(text) or any(map(random_looking, LONG_WORD.findall(ANCHOR.sub(" ", text)))):
            hold("maybe-credential", "it may hold a credential, or a random identifier")
            secret = True

        def quoted(found):
            """All that a finding is about, but no word of a line that may hold a secret."""
            return "" if secret else ": " + "; ".join(dict.fromkeys(found))

        for anchor in anchors:
            if not any(anchor.startswith((repo + "/", repo + "#")) or anchor == repo for repo in self.selection.repos):
                hold("code", "it names code outside `repos`")
        plain = re.sub(r"code://\S+", " ", text)
        # Everything that is found is named: who accepts a finding accepts all of it.
        paths = [found.string[found.start():].split()[0] for found in PRIVATE_PATH.finditer(plain)]
        paths += [found.group() for found in MAIL.finditer(plain)]
        paths += [anchor for anchor in anchors if PRIVATE_PATH.search("/" + urllib.parse.unquote(anchor))]
        if paths:
            hold("path", "it names a private place or address" + quoted(paths))
        unlinked = re.sub(r"\[\[[^\[\]]+\]\]", " ", plain)       # the links left lead to notes that go too
        leans = links + [found.group() for found in LEANS.finditer(unlinked)]
        leans += [found.group() for found in self.elsewhere.finditer(unlinked)] if self.elsewhere else []
        if leans:
            hold("reference", "it leans on what is not in this import" + quoted(leans))
        if any(map(UNSAFE.search, texts)):
            hold("form", "it holds a character the server refuses")
        elif any(unseen(ch) for ch in "".join(texts)):
            hold("hidden", "it holds a character that a terminal does not show")

    def manifest(self):
        notes = []
        for path, judged in self.judged.items():
            # Lines that differ only in what stays private are one line there.
            lines = list({made["key"]: made for _, made, held, _ in judged if not held}.values())
            if lines:
                notes.append({"note": self.selection.notes[path]["to"], "title": self.selection.notes[path]["title"], "lines": lines})
        return {"version": manifest.VERSION, "to": self.selection.to, "notes": notes}

    @property
    def held(self):
        return sum(bool(held) for judged in self.judged.values() for _, _, held, _ in judged)


def access(memory, vault, bound=True):
    """A skipped note could hold a correction. Status counts only vaults this caller reads."""
    ok, body = memory.call("status", {})
    if not ok or is_cut(body) or "config_error" in body["server"]:
        raise Refused("could not establish local access")
    server = body["server"]
    if server["chain"] != memory.chain or vault not in server["vaults"]:
        raise Refused("the selected vault is missing or inaccessible")
    if bound and body["vault"]["skipped"] != {"oversize": 0, "unreadable": 0}:
        raise Refused("the local server skipped files, so a correction could be missing")
    return server["chain"], sorted(server["vaults"])


def review_digests(planner):
    """Follow both ends of each review, including corrections of corrections. A cycle is
    one component. Only its digest goes into the private record, never a neighbouring title."""
    digests = {}
    for start in planner.reviews:
        if start in digests:
            continue
        pending, seen, edges = [start], set(), set()
        while pending:
            node = pending.pop()
            if node in seen:
                continue
            seen.add(node)
            related = planner.reviews[node] if node in planner.reviews else planner.related(*node)
            for edge in related:
                edges.add(edge)
                pending.extend(edge[1:])
        digest = manifest.digest(manifest.spell(sorted(edges)))
        for node in seen:
            digests[node] = digest
    return digests


def prepare(args):
    """Plan and, when requested, bind the exact output to fresh evidence kept locally."""
    with open(args.selection, "rb") as f:
        data = f.read()
    selection = Selection(data)
    with Memory(args.binary, args.root, args.who, args.principal) as memory:
        caller = access(memory, selection.vault, bool(args.bind))
        planner = Planner(memory, args.root, selection, caller[1], bool(args.bind))
        if not args.bind:
            return planner, None
        reviews = review_digests(planner)
        if caller != access(memory, selection.vault):
            raise Refused("local access changed during planning")
    lines = {}
    for path, judged in planner.judged.items():
        lines[path] = {line.id: {"reviews": reviews[path, line.id], "held": sorted(held), "accepted": sorted(accepted)}
                       for line, _, held, accepted in judged}
        for line in planner.replaced[path]:
            lines[path][line.id] = {"reviews": reviews[path, line.id], "held": ["replaced"]}
    source = [os.path.realpath(args.root), caller, manifest.digest(data)]
    return planner, {"version": 1, "source": manifest.digest(manifest.spell(source)), "lines": lines,
                     "manifest": manifest.digest(manifest.spell(planner.manifest()))}


def random_looking(word):
    """Whether a long word has the letters of a key: both cases and digits, much mixed."""
    if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", word):
        return False            # a commit or a checksum
    kinds = [bool(re.search(kind, word)) for kind in ("[a-z]", "[A-Z]", "[0-9]")]
    share = [word.count(ch) / len(word) for ch in set(word)]
    return (all(kinds) or bool(re.fullmatch(r"[0-9a-f-]{32,}", word))) and -sum(p * math.log2(p) for p in share) > 3.3


def attribution(obs):
    """Who wrote the line, as the memory has it. The stamp of the import names the importer."""
    author = obs["author"]
    chain = author.get("chain") or [author.get("actor", "")]
    if not all(re.fullmatch(manifest.IDENTITY, name) for name in chain) or chain[-1].endswith(":unknown"):
        return "writer not recorded"
    said = "written by " + " for ".join(reversed(chain))
    if obs.get("written"):
        said += " on " + obs["written"]
    return said + ("" if author.get("origin") == "record" else ", by its stamp alone")


def report(planner, say):
    """For the person who may read the memory: it quotes chosen lines that are held back."""
    selection = planner.selection
    say("DRY RUN. Nothing is sent, and no note is changed.",
        "From %s, read as %s, to %s of %s." % (selection.vault, planner.memory.who, selection.to["vault"], selection.to["organisation"]))
    for path, judged in planner.judged.items():
        wanted = selection.notes[path]
        say("", "%s -> %s, \"%s\"" % (path, wanted["to"], wanted["title"]))
        for line, made, held, accepted in judged:
            if held:
                say("  HELD   %s, line %d" % (line.id, line.number))
                for name, why in held.items():
                    say("           %s: %s%s" % (name, why, ACCEPTED.get(name, "")))
            else:
                say("  GOES   %s" % line.id, "           " + "(by:<importer>)".join(manifest.halves(made)))
                for name, why in accepted.items():
                    say("           accepted, %s: %s" % (name, why))
        for line in planner.replaced[path]:
            say("  STAYS  %s, line %d: a later line replaces it" % (line.id, line.number))
        if not judged:
            say("  nothing to send")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("selection", help="the TOML file that names what may go")
    parser.add_argument("--root", required=True, help="the private Exograph root to read")
    parser.add_argument("--as", dest="who", required=True, metavar="IDENTITY", help="who reads it, as for `exograph serve`")
    parser.add_argument("--for", dest="principal", metavar="PERSON", help="whom an agent reads for")
    parser.add_argument("--out", metavar="FILE", help="write the manifest to this new file")
    parser.add_argument("--bind", metavar="FILE", help="with --out, also write a private record for rechecking the source")
    parser.add_argument("--skip-held", action="store_true", help="with --out: write it without the lines held back")
    parser.add_argument("--binary", default=BINARY, help="default: the release build in rattle/rust")
    args = parser.parse_args(argv)

    def say(*lines):
        for line in lines:
            print(visible(line)[0], flush=True)

    try:
        if args.bind is not None and (not args.out or not args.bind):
            raise Refused("--bind needs a new file and --out")
        planner, record = prepare(args)
        report(planner, say)
        made, held = planner.manifest(), planner.held
        lines = sum(len(note["lines"]) for note in made["notes"])
        say("", "%d line%s can go, %d held back." % (lines, "" if lines == 1 else "s", held))
        if lines and (args.skip_held or not held):
            data = manifest.spell(manifest.check(made))
            if record:
                if os.path.realpath(args.bind) == os.path.realpath(args.out) or os.path.lexists(args.out):
                    raise Refused("--bind and --out need two different new files")
                private = manifest.spell(record)
                write(args.bind, private.decode())
            if args.out:
                write(args.out, data.decode())
                say("Wrote %s. It holds what is under GOES, and nothing of the rest." % args.out)
            say("Digest of the manifest: %s" % manifest.digest(data))
            if record:
                say("Keep %s private. For source-bound apply approve this digest: %s" % (args.bind, manifest.digest(private)))
        elif args.out:
            say("No manifest was written." + (" Settle what is held back, or add --skip-held to leave it out." if lines else ""))
        return 1 if held or not lines else 0
    except (Refused, ExportError, OSError, RuntimeError) as why:
        print("plan: %s" % visible(str(why))[0], file=sys.stderr)
        return 2
    except (KeyError, TypeError, AttributeError, ValueError):
        print("plan: incomplete local evidence", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
