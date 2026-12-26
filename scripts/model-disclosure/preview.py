#!/usr/bin/env python3
"""Preview exact policy-approved observation excerpts locally. Never send them."""

import argparse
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


def confirm(command, loc, quote):
    """Use scoped read, never paths on disk. Ignore all linked or nested records."""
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
    except (verify.Invalid, *verify.UNAVAILABLE):
        return "unavailable"
    return None


def empty(status):
    return {"status": status, "bytes": 0, "payload": ""}


def preview(args, refs, policy):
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
        error = confirm(command, loc, quote)
        if error:
            return empty(error)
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
    if args.check is not None and args.check != receipt:
        return empty("approval_mismatch")
    return dict(report, status="preview", receipt=receipt, payload=payload.decode(), bytes=len(payload))


def main():
    parser = verify.Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="owners", action="append", default=[])
    parser.add_argument("--policy", type=Path, required=True)
    parser.add_argument("--destination", required=True)
    parser.add_argument("--check", help="require this previously approved receipt")
    try:
        args = parser.parse_args()
        if not args.root or not args.actor or sys.stdin is None:
            raise ValueError
        with args.policy.open("rb") as stream:
            policy = load(stream)
        report = preview(args, load(sys.stdin.buffer), policy)
    except (OSError, ValueError, RuntimeError):
        report = empty("invalid_input")
    print(json.dumps(report, sort_keys=True))
    if report["status"] == "invalid_input":
        return 2
    return int(report["status"] != "preview")


if __name__ == "__main__":
    sys.exit(main())
