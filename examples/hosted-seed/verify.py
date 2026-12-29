#!/usr/bin/env python3
"""Check an approved hosted seed as a second identity. This command never writes to the host."""
import sys
from urllib.parse import unquote

import apply
import manifest
import plan
import receipt
from apply import Client, Failure, smoke
from context_export import ExportError, MAX_READS, is_cut, read_note


class Incomplete(Exception):
    """The receiver could not establish a match. Never print the underlying answer."""


UNKNOWN = (Incomplete, Failure, ExportError, KeyError, TypeError, ValueError, IndexError,
           AttributeError, RecursionError, OSError)


def require(ok):
    if not ok:
        raise Incomplete


class Read:
    """Adapt hosted read to read_note's paging and line-id checks. Keep the exact bytes too."""

    def __init__(self, client, vault, path):
        self.client, self.vault, self.path = client, vault, path
        self.parts = []
        self.note = read_note(self, path, vault)
        text = "".join(self.parts)
        require(manifest.digest(text.encode()) == self.note.checksum)
        self.raw = text.split("\n")

    def call(self, tool, args):
        body = self.client.tool(tool, args)
        loc = body["loc"]
        require((loc["vault"], loc["note"]) == (self.vault, self.path))
        if not is_cut(body):
            require(type(body["truncated"]) is bool and isinstance(body["lines"], list))
            if "lines" not in args:       # a cut answer can restart paging at a smaller size
                self.parts.clear()
            self.parts.append(body["text"])
        return True, body

    def compare(self, line, importer):
        marked = [(n, raw.rstrip("\r")) for n, raw in enumerate(self.raw, 1) if manifest.mark(line) in raw]
        require(marked)
        if len(marked) != 1 or not manifest.is_there(line, marked[0][1]):
            return "changed (import marker)"
        number, raw = marked[0]
        found = self.note.at[number]
        obs = found.obs
        require(raw == "- " + found.text and len(self.note.by_id[found.id]) == 1)
        require(obs["author"]["identity_trust"] == "credential" and obs["author"]["chain"] == importer)
        require(all(obs.get(k) == line.get(k) for k in ("category", "date", "provenance", "unsourced")))
        if obs.get("superseded_by"):
            return "changed (superseded)"
        sources = line.get("sources", [])
        if obs["sources"] != [{"target": s["title"], "resolved": True,
                              **({"at": s["at"]} if "at" in s else {})} for s in sources]:
            return "unverified (citation)"
        anchors = [match.group() for match in plan.ANCHOR.finditer(line["text"])]
        require(len(anchors) == line["text"].count("code://"))
        require([a["anchor"] for a in obs["anchors"]] == anchors)
        for anchor in obs["anchors"]:
            if anchor["drift"] in ("changed", "gone"):
                return "changed (code)"
            if anchor["drift"] != "none":
                return "unverified (code)"
            pinned = self.client.tool("read", {"anchor": anchor["anchor"], "max_lines": 1})
            target, commit = anchor["anchor"].removeprefix("code://").rsplit("@", 1)
            loc = pinned["loc"]
            path = loc["repo"] + ("/" + loc["path"] if "path" in loc else "")
            require(not is_cut(pinned) and isinstance(pinned["text"], str) and loc["commit"] == commit
                    and path == unquote(target.partition("#")[0]))
        expected = {("src", s["title"]) for s in sources}
        expected.update(("mentions", m["link"]) for m in plan.TOKEN.finditer(line["text"]) if m["link"])
        if self.review(found, expected):
            return "changed (review)"
        return "retained"

    def review(self, found, expected):
        """Check incoming corrections and the exact targets of outbound citations and note links."""
        args = {"vault": self.vault, "note": self.path, "line_id": found.id,
                "direction": "both", "kind": ["relation"]}
        cursors, opened = set(), {}
        for _ in range(MAX_READS):
            body = self.client.tool("links", args)
            require(not is_cut(body) and isinstance(body["edges"], list) and type(body["more"]) is bool)
            for edge in body["edges"]:
                start, end = edge["from"], edge["to"]
                require(edge["kind"] == "relation" and found.obs["loc"] in (start, end))
                if end == found.obs["loc"] and edge["name"] in ("supersedes", "contradicts"):
                    return True
                if start == found.obs["loc"] and edge["name"] in ("src", "mentions"):
                    target = edge["name"], end["note"]
                    require(target in expected and end["vault"] == self.vault)
                    if target not in opened:
                        page = self.client.tool("read", {"vault": self.vault, "note": end["note"], "max_lines": 1})
                        require(not is_cut(page) and isinstance(page["text"], str) and smoke.CHECKSUM.fullmatch(end["checksum"]))
                        opened[target] = page["loc"]
                    require(all(opened[target][k] == end[k] for k in ("vault", "note", "checksum")))
            if not body["more"]:
                require(opened.keys() == expected)
                return False
            cursor = body["cursor"]
            require(isinstance(cursor, str) and cursor and cursor not in cursors)
            cursors.add(cursor)
            args["cursor"] = cursor
        raise Incomplete


def check(client, value, receiver, importer):
    vault = value["to"]["vault"]
    client.initialize()
    status = client.tool("status", {})
    server = status["server"]
    require(not is_cut(status) and "config_error" not in server and server["identity_trust"] == "credential"
            and server["chain"] == receiver and server["principal"] == value["to"]["organisation"]
            and vault in smoke.names(server["vaults"])
            and status["vault"]["skipped"] == {"oversize": 0, "unreadable": 0})
    for i, note in enumerate(value["notes"], 1):
        try:
            read = Read(client, vault, note["note"])
        except UNKNOWN:
            continue
        for j, line in enumerate(note["lines"], 1):
            try:
                yield (i, j), read.compare(line, importer)
            except UNKNOWN:
                yield (i, j), "unverified"


def chain(text):
    names = text.split(" > ")
    if (len(set(names)) != len(names) or not all(smoke.IDENTITY.fullmatch(name) for name in names)
            or not all(name.startswith("agent:") for name in names[1:])):
        raise ValueError
    return names


def main(argv=None):
    parser = smoke.Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("manifest")
    parser.add_argument("--digest", required=True, help="approved manifest digest, even with a bound apply")
    parser.add_argument("--importer", required=True, type=chain, help="expected writer chain")
    parser.add_argument("--receiver", required=True, type=chain, help="expected receiver chain")
    parser.add_argument("--url", required=True)
    parser.add_argument("--token", required=True, help="receiver credential, env:NAME or file:PATH")
    parser.add_argument("--ca-file")
    parser.add_argument("--timeout", type=apply.seconds, default=30)
    parser.add_argument("--receipt", help="private file of the last results, to compare this check with and replace")
    try:
        args = parser.parse_args(argv)
        require(args.importer[-1] != args.receiver[-1])
        with open(args.manifest, "rb") as f:
            data = f.read()
        require(manifest.digest(data) == args.digest)
        value = manifest.load(data)
        where = apply.endpoint(args.url, args.ca_file)
        client = Client("Verify", where, smoke.token(args.token, "--token"), args.timeout)
        kept = None if args.receipt is None else receipt.Receipt(
            args.receipt, {"manifest": args.digest, "service": receipt.service(where), "receiver": args.receiver,
                           "importer": args.importer}, [len(note["lines"]) for note in value["notes"]])
    except receipt.Refused as why:
        print("verify: the receipt cannot be used: %s. The host was not contacted and no file was changed." % why,
              file=sys.stderr)
        return 2
    except UNKNOWN + (manifest.Refused,):
        print("verify: check the manifest, digest, distinct identities and connection options", file=sys.stderr)
        return 2

    # Only manifest positions and fixed diagnostics leave this process, even on errors.
    results = {(i, j): "unverified" for i, note in enumerate(value["notes"], 1)
               for j in range(1, len(note["lines"]) + 1)}
    try:
        results.update(check(client, value, args.receiver, args.importer))
    except UNKNOWN:
        pass
    finally:
        if client.session:
            try:
                client.close()
            except Failure:
                pass
    counts = {"retained": 0, "changed": 0, "unverified": 0}
    since, found = {receipt.NEW: 0, receipt.MISSING: 0, receipt.REGRESSED: 0}, {}
    for (i, j), result in results.items():
        found[i, j] = result.split()[0]
        counts[found[i, j]] += 1
        # The receipt never decides a result. It says how this run's differs from the last.
        differs = kept.differs(i, j, found[i, j]) if kept else None
        since[differs] = since.get(differs, 0) + 1
        print("%d.%d %s%s" % (i, j, result, ", " + differs if differs else ""))
    print("{retained} retained, {changed} changed, {unverified} unverified".format(**counts))
    code = 0 if counts["retained"] == len(results) else 1
    if kept:
        if kept.rows is not None:
            print("Since the receipt: %d newly accessible, %d still missing, %d regressed"
                  % (since[receipt.NEW], since[receipt.MISSING], since[receipt.REGRESSED]))
        try:
            kept.save(found)
            print("Receipt saved. There was none to compare with." if kept.rows is None else "Receipt replaced.")
        except receipt.Refused as why:
            print("verify: the receipt was not saved: %s. The results above are of this run." % why, file=sys.stderr)
            code = 1
    return code


if __name__ == "__main__":
    sys.exit(main())
