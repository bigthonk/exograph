"""The private receipt of `verify.py --receipt`: what the last check with it found, row by row.

It is bound to one manifest, one service address, one receiver and the importer expected of
it. The manifest names the organisation and the vault, so its digest stands for them. The
address is kept as a digest too, so that nothing a URL may carry is in the file. Beside those
four it holds, for each row of the report, the last result and whether the row was ever
retained. No text, path, key, line id or checksum of the hosted vault is in it, and nothing in
it can make a row pass: verify.py reads every row again, and the receipt only says how the new
result differs from the last.
"""
import json
import os
import re
import stat
import tempfile

import manifest
from plan import ExportError, write

VERSION = 1
RESULTS = ("retained", "changed", "unverified")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
# What ties a receipt to one check, and what a run for anything else is told. Fixed words only.
BOUND = {"manifest": "it is for another manifest", "service": "it is for another service address",
         "receiver": "it is for another receiver", "importer": "it expects another importer"}
SPARE = 1 << 16         # bytes read beyond the longest receipt of this check, to tell what another one is for
UNREADABLE = "it cannot be read"
PRIVATE = "it must be a regular file that only its owner can read (chmod 600)"
FOREIGN = "it is not as verify.py wrote it for this manifest"
FOLDER = "its folder cannot be written"
MOVED = "it changed while this check ran"
NEW, MISSING, REGRESSED = "newly accessible", "still missing", "regressed"
AGAIN, WAS_CHANGED, WAS_UNVERIFIED = "retained again", "was changed", "was unverified"


class Refused(Exception):
    """The receipt cannot be used, or kept. Its words never repeat anything from the file."""


def address(endpoint):
    """One spelling of where the service is, so that the same `--url` is the same destination."""
    return "%s://%s%s" % ("https" if endpoint.tls else "http", endpoint.authority, endpoint.path)


def service(endpoint):
    """What a receipt keeps of the address. A path may hold what should not lie in a second file."""
    return manifest.digest(address(endpoint).encode())


def differs(before, passed, now):
    """How a row's result differs from the receipt's, or None when it is the same answer again.

    `before` is the last result and `passed` whether any earlier run retained the row. A row
    that was ever retained and is not now has regressed, whatever the run between found. Only a
    retained row is called accessible: a row is found changed without opening all it cites.
    """
    if before == now:
        return {"retained": None, "changed": REGRESSED if passed else None,
                "unverified": REGRESSED if passed else MISSING}[now]
    if passed:
        return AGAIN if now == "retained" else REGRESSED
    if before == "unverified":
        return NEW if now == "retained" else WAS_UNVERIFIED
    return WAS_CHANGED


class Receipt:
    """The file at `path`, for the check that `bound` names of a manifest of this `shape`."""

    def __init__(self, path, bound, shape):
        self.path, self.bound, self.shape = path, bound, shape
        # More than a receipt of this check can take, by SPARE. A file is read that far and no further.
        self.most = SPARE + len(manifest.spell(bound)) + 64 * (sum(shape) + len(shape))
        self.folder = os.path.dirname(os.path.abspath(path))
        self.data = self.read()         # None: there is no receipt yet, and this run starts one
        if not os.path.isdir(self.folder) or not os.access(self.folder, os.W_OK | os.X_OK):
            raise Refused(FOLDER)
        self.rows = self.passed = None
        if self.data is not None:
            self.rows, self.passed = self.check(self.data)

    def read(self):
        if not self.path:
            raise Refused(UNREADABLE)
        try:
            handle = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)    # no link, and no wait at a pipe
        except FileNotFoundError:
            return None
        except OSError:
            raise Refused(UNREADABLE) from None
        try:
            about = os.fstat(handle)
            if not stat.S_ISREG(about.st_mode) or about.st_mode & 0o077:
                raise Refused(PRIVATE)
            parts, left = [], self.most + 1
            while left:
                part = os.read(handle, min(left, 1 << 16))
                if not part:
                    break
                parts.append(part)
                left -= len(part)
            return b"".join(parts)
        except OSError:
            raise Refused(UNREADABLE) from None
        finally:
            os.close(handle)

    def check(self, data):
        """The rows of a receipt that this script wrote for this very check, or a refusal."""
        try:
            value = json.loads(data)        # a longer file was cut, and so is not spelled as a receipt is
        except (ValueError, RecursionError):
            raise Refused(FOREIGN) from None

        def chain(names):
            return isinstance(names, list) and names and all(isinstance(name, str) for name in names)

        def table(rows, good):
            return isinstance(rows, list) and all(
                isinstance(row, list) and all(good(member) for member in row) for row in rows)

        if not (isinstance(value, dict) and value.keys() == {"version", "rows", "passed", *BOUND}
                and type(value["version"]) is int and value["version"] == VERSION
                and all(isinstance(value[name], str) and DIGEST.fullmatch(value[name]) for name in ("manifest", "service"))
                and chain(value["receiver"]) and chain(value["importer"])
                and table(value["rows"], lambda member: isinstance(member, str) and member in RESULTS)
                and table(value["passed"], lambda member: type(member) is bool)
                and manifest.spell(value) == data):
            raise Refused(FOREIGN)
        for name, why in BOUND.items():
            if value[name] != self.bound[name]:
                raise Refused(why)
        rows, passed = value["rows"], value["passed"]
        if not ([len(row) for row in rows] == [len(row) for row in passed] == self.shape
                and all(ever or result != "retained" for pair in zip(rows, passed) for result, ever in zip(*pair))):
            raise Refused(FOREIGN)
        return rows, passed

    def differs(self, i, j, now):
        """What to say of row i.j, counted from one as in the report. None on the first run."""
        if self.rows is None:
            return None
        return differs(self.rows[i - 1][j - 1], self.passed[i - 1][j - 1], now)

    def save(self, results):
        """Keeps this run's results, of every row. A new receipt never takes the place of another
        file. A later one is not replaced when it is no longer the file that this run read; the
        look comes just before the replacement, and is no lock."""
        rows = [[results[i, j] for j in range(1, count + 1)] for i, count in enumerate(self.shape, 1)]
        passed = [[result == "retained" or bool(self.passed and self.passed[i][j]) for j, result in enumerate(row)]
                  for i, row in enumerate(rows)]
        data = manifest.spell({**self.bound, "version": VERSION, "rows": rows, "passed": passed})
        if self.data is None:
            try:
                write(self.path, data.decode())
            except ExportError:             # a file took the name since this run looked
                raise Refused(MOVED) from None
            except OSError:
                raise Refused(FOLDER) from None
            return
        temp = None
        try:
            handle, temp = tempfile.mkstemp(prefix=".receipt-", dir=self.folder)    # only its owner reads it
            with os.fdopen(handle, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            try:
                now = self.read()
            except Refused:
                now = None
            if now != self.data:
                raise Refused(MOVED)
            os.replace(temp, self.path)
            temp = None
        except OSError:
            raise Refused(FOLDER) from None
        finally:
            if temp:
                try:
                    os.unlink(temp)
                except OSError:
                    pass            # the folder went away with it; no error of this may name a path
