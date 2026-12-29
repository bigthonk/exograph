#!/usr/bin/env python3
"""Preview or release exact policy-approved observation excerpts locally. Never send them."""

import hashlib
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "verify-citations"))
import verify


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def load(stream):
    raw = stream.read(verify.MAX_BYTES + 1)
    if len(raw) > verify.MAX_BYTES:
        raise ValueError
    return verify.decode(raw)


def validate(refs, policy):
    if (not isinstance(refs, list) or len(refs) > verify.MAX_CITATIONS
            or not all(map(verify.location, refs)) or len(set(map(encoded, refs))) != len(refs)
            or not isinstance(policy, dict) or policy.keys() != {"destination", "allow"}
            or not isinstance(policy["destination"], str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}", policy["destination"])
            or not isinstance(policy["allow"], list) or len(policy["allow"]) > verify.MAX_CITATIONS):
        raise ValueError
    allowed = {}
    for item in policy["allow"]:
        if (not isinstance(item, dict) or item.keys() != {"loc", "quote"}
                or not verify.location(item["loc"])):
            raise ValueError
        # Only a literal prefix of the prose. No link, path or provenance markup.
        quote = item["quote"]
        if (not isinstance(quote, str) or not quote or quote != quote.strip()
                or not all(c.isalnum() or c in " .,!?'\"-" for c in quote)):
            raise ValueError
        key = encoded(item["loc"])
        if key in allowed:
            raise ValueError
        allowed[key] = quote
    return allowed


def visible_vaults(command, args):
    """A skipped file could hide a replacement even if the original still reads."""
    status = verify.call(command, "status", {})
    server = status["server"]
    vaults = server["vaults"]
    skipped = status["vault"]["skipped"]
    owners = [part.strip() for owner in args.owners for part in owner.split(">")]
    if ("config_error" in server or server["chain"] != [*owners, args.actor]
            or not isinstance(vaults, list) or not all(isinstance(v, str) for v in vaults)
            or skipped != {"oversize": 0, "unreadable": 0}
            or any(type(count) is not int for count in skipped.values())):
        raise verify.Incomplete
    return vaults


def review(command, loc, body, line, vaults):
    """Refuse replacements, including future ones. Never fetch their text."""
    children = line.get("superseded_by", [])
    summary = [{"line": loc["lines"][0], "by": children}] if children else []
    if not isinstance(children, list) or body.get("superseded", []) != summary:
        return "unavailable"
    if any(not verify.location(child) or child["vault"] != loc["vault"] for child in children):
        return "unavailable"
    if children:
        return "replaced"
    for key in ("pointers", "sources"):
        if not isinstance(line[key], list) or any(p["resolved"] is not True for p in line[key]):
            return "unavailable"
    if line["category"] in ("supersedes", "endorsed", "contradiction") and not line["pointers"]:
        return "unavailable"

    # A contradiction need not shorten validity or appear in superseded_by.
    query = {k: loc[k] for k in ("vault", "note", "line_id")}
    links = verify.call(command, "links", dict(query, direction="in", kind=["relation"], depth=1))
    if (links["vaults"] != vaults or links["more"] is not False or "cursor" in links
            or links.get("truncated") or not isinstance(links["edges"], list)):
        return "unavailable"
    for edge in links["edges"]:
        if (not isinstance(edge, dict) or edge.get("cut") or edge["kind"] != "relation"
                or edge["depth"] != 1
                or not verify.location(edge["to"]) or edge["to"] != loc
                or not verify.location(edge["from"])
                or edge["from"]["vault"] != loc["vault"]):
            return "unavailable"
        if edge["name"] == "contradicts":
            return "contradicted"
        if edge["name"] not in ("endorses", "mentions"):
            return "unavailable"
    return None


def confirm(command, loc, quote, vaults=None):
    """Use scoped read, never paths on disk."""
    query = {k: loc[k] for k in ("vault", "note", "lines")}
    try:
        body = verify.call(command, "read", dict(query, verbosity="detailed"))
        span = body["loc"]
        if (body["truncated"] is not False or body["vaults"] != [loc["vault"]]
                or not isinstance(span, dict) or span.keys() != query.keys() | {"checksum"}
                or any(span[k] != v for k, v in query.items())
                or not verify.location(dict(span, line_id=loc["line_id"]))):
            return "unavailable"
        if span["checksum"] != loc["checksum"]:
            return "changed"
        line, = body["lines"]
        if not verify.location(line["loc"]) or line["loc"] != loc:
            return "unavailable"
        prefix = f'- [{line["category"]}] {quote}'
        text = body["text"]
        if not isinstance(text, str) or not (text.rstrip("\r\n") + " ").startswith(prefix + " "):
            return "quote_mismatch"
        if vaults is not None:
            return review(command, loc, body, line, vaults)
    except (verify.Invalid, *verify.UNAVAILABLE):
        return "unavailable"
    return None


def empty(status):
    return {"status": status, "bytes": 0, "payload": ""}


def preview(args, refs, policy, *, release=False):
    allowed = validate(refs, policy)
    if args.destination != policy["destination"]:
        return empty("wrong_destination")

    command = [args.binary, "call", f"--root={args.root}", f"--as={args.actor}"]
    command.extend(f"--for={owner}" for owner in args.owners)
    quotes, included, omitted = [], [], {}
    for index, loc in enumerate(refs, 1):
        quote = allowed.get(encoded(loc))
        if quote is None:
            omitted.setdefault("unapproved", []).append(index)
            continue
        included.append(index)
        quotes.append(quote)

    report = dict(included=included, omitted=omitted,
                  excluded=["sources", "anchors", "pointers", "metadata", "other_text"])
    if not quotes:
        return dict(report, **empty("withheld"))

    # The only text in the payload came from the operator's allowlist.
    payload = encoded(quotes)
    scope = dict(version=1, root=str(Path(args.root).resolve()), actor=args.actor,
                 owners=args.owners, refs=refs, policy=policy, report=report)
    receipt = "sha256:" + hashlib.sha256(encoded(scope) + b"\n" + payload).hexdigest()
    vaults = None
    if release:
        if args.check != receipt:
            return empty("approval_mismatch")
        try:
            vaults = visible_vaults(command, args)
        except verify.UNAVAILABLE:
            return empty("unavailable")
    for index, quote in zip(included, quotes):
        loc = refs[index - 1]
        if vaults is not None and loc["vault"] not in vaults:
            return empty("unavailable")
        error = confirm(command, loc, quote, vaults)
        if error:
            return empty(error)
    if not release and args.check is not None and args.check != receipt:
        return empty("approval_mismatch")
    return dict(report, status="preview", receipt=receipt, payload=payload.decode(), bytes=len(payload))


def main():
    # Reserve stdout even when parsing fails (missing receipt, bad flag, help).
    release = any(arg.split("=", 1)[0] == "--release" for arg in sys.argv[1:])
    parser = verify.Parser(description=__doc__, allow_abbrev=False, add_help=not release)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="owners", action="append", default=[])
    parser.add_argument("--policy", type=Path, required=True)
    parser.add_argument("--destination", required=True, action="append" if release else "store")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", help="require this previously approved receipt")
    mode.add_argument("--release", action="append", metavar="RECEIPT",
                      help="revalidate and write only the approved UTF-8 payload to stdout")
    try:
        args = parser.parse_args()
        if release:
            args.destination, = args.destination
            args.check, = args.release
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", args.check):
                raise ValueError
        if not args.root or not args.actor or sys.stdin is None:
            raise ValueError
        with args.policy.open("rb") as stream:
            policy = load(stream)
        report = preview(args, load(sys.stdin.buffer), policy, release=release)
    except (OSError, ValueError, RuntimeError):
        report = empty("invalid_input")
    if not release:
        print(json.dumps(report, sort_keys=True))
    elif report["status"] == "preview":
        sys.stdout.buffer.write(report["payload"].encode("utf-8"))
    else:
        print("Review required:", report["status"], file=sys.stderr)
    if report["status"] == "invalid_input":
        return 2
    return int(report["status"] != "preview")


if __name__ == "__main__":
    sys.exit(main())
