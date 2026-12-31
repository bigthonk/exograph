#!/usr/bin/env python3
"""Preview a local comparison of two approved Exograph support reports."""

import json
import os
import re
import stat
import sys

from report import Once, Parser, preview_and_save, release, unique

LOCAL_STATUS = ("ok", "partial", "mismatch", "unavailable", "malformed", "config",
                "refused", "invalid_argument", "not_indexed", "internal", "error")
MAX_BYTES = 1024 * 1024


def read_report(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError
    body = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    if not isinstance(body, dict):
        raise ValueError
    return observations(body)


def vault_count(labels):
    if (not isinstance(labels, list)
            or not all(isinstance(v, str) and re.fullmatch("[0-9a-f]{24}", v) for v in labels)
            or len(set(labels)) != len(labels)):
        raise ValueError
    return len(labels)


def observations(body):
    # Discard labels before the two observations ever meet. Nothing from counts
    # (including note totals), free text or an embedded root is used.
    protocol, status = body.get("transport"), body.get("status")
    if protocol == "local-call":
        if status not in LOCAL_STATUS:
            raise ValueError
    elif protocol in ("mcp-stdio", "mcp-http"):
        # A manually approved observation of an interruption, never raw MCP.
        if status != "interrupted" or set(body) != {"transport", "status"}:
            raise ValueError
    else:
        raise ValueError

    out = {"protocol": protocol, "status": status,
           "cli_version": release(body.get("cli_version")), "server_version": None,
           "identity_matches": False if status == "mismatch" else None,
           "readable_vaults": None, "writable_vaults": None,
           "private_writable": None, "private_default": None}
    access = body.get("access")
    if access is None:
        if status == "ok":
            raise ValueError
        return out
    if status not in ("ok", "partial") or not isinstance(access, dict):
        raise ValueError

    # report.status sets access only after checking the chain and local trust.
    out["identity_matches"] = True
    out["server_version"] = release(body.get("server_version"))
    out["readable_vaults"] = vault_count(access.get("read"))
    out["writable_vaults"] = vault_count(access.get("write"))
    for key in ("private_writable", "private_default"):
        if type(access.get(key)) is not bool:
            raise ValueError
        out[key] = access[key]
    return out


def same_root(paths):
    # The operator independently established both launch paths. Verify only
    # directory identity now, without opening configuration or vaults.
    try:
        roots = []
        for path in paths:
            if not os.path.isabs(path):
                return None
            info = os.stat(path)
            config = os.path.join(path, "exograph.toml")
            if not stat.S_ISDIR(info.st_mode) or not os.path.isfile(config):
                return None
            roots.append(info)
        return os.path.samestat(*roots)
    except OSError:
        return None


def compare(left, right, paths):
    result = {"same_root": None}
    if paths and "mcp-http" not in (left["protocol"], right["protocol"]):
        result["same_root"] = same_root(paths)
    for key, a in left.items():
        b = right[key]
        comparison = "unobserved"
        if a is not None and b is not None:
            comparison = "same" if a == b else "different"
        result[key] = {"left": a, "right": b, "comparison": comparison}
    return result


def main():
    parser = Parser(prog="compare.py", description=__doc__, allow_abbrev=False)
    parser.add_argument("left")
    parser.add_argument("right")
    parser.add_argument("--verified-local-roots", nargs=2, action=Once, metavar=("LEFT", "RIGHT"),
                        help="check two independently verified absolute local launch paths")
    parser.add_argument("--save", action=Once, metavar="NEW_FILE",
                        help="ask before creating a private file")
    args = parser.parse_args()
    if sys.stdout is None:
        sys.exit("Preview unavailable.")
    left, right = read_report(args.left), read_report(args.right)
    preview_and_save(compare(left, right, args.verified_local_roots), args.save)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RecursionError, KeyboardInterrupt):
        sys.exit("Could not complete the comparison.")
