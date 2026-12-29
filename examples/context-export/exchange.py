#!/usr/bin/env python3
"""Invite one recipient to return one refresh request for an approved pair."""

import argparse
import datetime
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys

if __name__ == "__main__":
    sys.dont_write_bytecode = True

import context_export as ce

INVITE_SIZE = 65 + 72  # 32 random bytes in hex and a sha256: digest, both newline-terminated
RECEIPT_OVERHEAD = 65 + 1 + 72  # reply key, end of the position row, checksum


def invitation_key(raw, approved):
    if not re.fullmatch(rb"[a-f0-9]{64}\n" + approved.encode() + rb"\n", raw):
        raise ValueError
    return bytes.fromhex(raw[:64].decode())


def private_directory(create):
    directory = Path.home() / ".context-export"
    if create:
        directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or (
            os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077)):
        raise PermissionError
    return directory


def marker(key, approved, create=False):
    """Only the issuing home can consume the invitation. No packet-supplied paths."""
    directory = private_directory(create)
    name = hmac.digest(key, ("context-export:pending:" + approved).encode(), "sha256").hex()
    return directory / name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approved", required=True, help="saved digest of the approved pair")
    parser.add_argument("--out", required=True, help="new private invitation file")
    args = parser.parse_args()
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", args.approved):
        parser.error("expected a pair digest")
    key = secrets.token_bytes(32)
    try:
        pending = marker(key, args.approved, create=True)
        ce.write(pending, "")
        try:
            ce.write(args.out, f"{key.hex()}\n{args.approved}\n")
        except BaseException:
            pending.unlink()
            raise
    except (ce.ExportError, OSError, RuntimeError):
        print("Cannot create invitation")
        return 2
    print("Created one private invitation. Nothing was sent.")
    return 0


def request(key, approved, ids):
    rows = "".join(f"refresh {entry}\n" for entry in ids)
    if key is None:
        return rows  # Original manual list, never accepted by --resolve.
    message = f"context-export:refresh:{approved}\n{rows}".encode()
    tag = hmac.digest(key, message, "sha256").hex()
    return rows + f"exchange {tag}\n"


def consume(key, approved, raw, entries):
    """Reconstruct the only accepted encoding in packet order. Reject unknown,
    duplicated or reordered IDs, partial returns and any extra data before lookup."""
    selected = set(re.findall(rb"refresh ([a-f0-9]{24})\n", raw))
    indices = [i for i, entry in enumerate(entries) if entry.encode() in selected]
    expected = request(key, approved, [entries[i] for i in indices])
    if not indices or not hmac.compare_digest(raw, expected.encode()):
        raise ValueError
    # An atomic claim even across concurrent processes. A failed read spends it too.
    marker(key, approved).unlink()
    return indices


def reply_key(key, raw):
    """Only for replies to this exact request. Never keep the invitation in a receipt."""
    return hmac.digest(key, b"context-export:reply\n" + raw, "sha256")


def reply_tag(secret, entry, digest):
    tag = hmac.digest(secret, f"{entry}:{digest}".encode(), "sha256").hex()
    return f"{entry}.{tag}"


def receipt(args, raw, create=False):
    root = None if args.replay else os.path.realpath(args.root)
    scope = [root, args.chain, args.who, args.vault, args.note, args.approved, ce.digest(raw)]
    name = ce.digest(json.dumps(scope).encode()).split(":")[1]
    return private_directory(create) / ("received-" + name)


def retain(args, key, text, rows):
    raw = text.encode()
    path = receipt(args, raw, create=True)
    selected = set(args.refresh)
    baseline = "".join("r" if entry in selected else "v" if state == "verified" else "-"
                       for entry, state in rows.items())
    body = reply_key(key, raw).hex() + "\n" + baseline + "\n"
    ce.write(path, body + ce.digest((path.name + body).encode()) + "\n")
    try:
        ce.write(args.out, text)
    except BaseException:
        path.unlink()
        raise


def retained(path, saved, entries):
    """Check for a damaged or swapped private receipt. The home must be trusted."""
    match = re.fullmatch(rb"([a-f0-9]{64})\n([rv-]+)\n(sha256:[a-f0-9]{64})\n", saved)
    if (not match or len(match[2]) != len(entries)
            or ce.digest(path.name.encode() + saved[:match.start(3)]) != match[3].decode()):
        raise ValueError
    return bytes.fromhex(match[1].decode()), match[2].decode()


def corrections(line, selection):
    return [new for _, new in selection.items
            if selection.states[new.number] == "holds" and selection.settles(new)
            and len(new.obs["pointers"]) == 1 and selection.replaces(new) == [line]]


def preview(item, result, current, selection, who):
    """Return the digest only if --decision isolates this claim or its correction."""
    if result not in ("unchanged", "replaced"):
        return False
    line, = current[item["hash"]]
    if result == "replaced":
        candidates = corrections(line, selection)
        if len(candidates) != 1:
            return False
        line = candidates[0]
    if len(selection.note.by_id[line.id]) != 1:
        return False
    try:
        made = ce.Export(selection.note, selection.day, datetime.date.today().isoformat(), who,
                         decision=line.id)
    except ce.Nothing:
        return False
    if made.selection.unsafe or [candidate for _, candidate in made.selection.items] != [line]:
        return False
    manifest = ce.revisions(made)
    shown, hidden = ce.visible(made.text)
    print(f"LOCAL PREVIEW for --decision {line.id} --manifest")
    print(shown, end="")
    if hidden:
        print(f"Escaped {hidden} invisible characters in the preview.")
    print(manifest, end="")
    digest = ce.digest(manifest.encode())
    print("Digest of the pair:", digest)
    return digest


if __name__ == "__main__":
    sys.exit(main())
