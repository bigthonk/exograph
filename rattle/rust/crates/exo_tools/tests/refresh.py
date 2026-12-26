"""Measure two open readers across one append, then compare with a clean rebuild.

Run with a release exograph binary on Linux. Pass --baseline for the old binary,
which reports the measurements without requiring a reduction in reads.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

# Use the public fixtures, MCP driver and counters without assuming a stamp format.
sys.path.insert(0, str(Path(__file__).resolve().parents[5] / "eval/memory_scale"))
import run as scale  # noqa: E402


def measure(binary, root, count, baseline, young):
    scale.seed(root, count, 20)
    # Both mtime and ctime must have settled before the readers first open them.
    if not young:
        time.sleep(4.1)
    scale.sync(binary, root, count, count * 4 // 5)
    target = dict(vault=scale.VAULT, note=scale.note(0))
    path = root / "vaults" / scale.VAULT / scale.note(0)
    links = dict(target, direction="out", kind=["relation"])

    def query(client):
        body, sample = scale.search(binary, root, client, "receipt000000")
        scale.check_hit(body, scale.note(0), "receipt000000", path.read_bytes(), "Dispatch 0", "m2")
        edges, _ = scale.call(binary, root, client, "links", links)
        scale.require(edges["edges"], "no outgoing citation")
        original, _ = scale.search(binary, root, client, "parcel000000")
        scale.check_hit(original, scale.note(0), "parcel000000", path.read_bytes(), "Dispatch 0", "m1")
        return (body, edges, original), sample

    with ExitStack() as stack:
        lease = stack.enter_context((root / "index/rattle-v1/sync.lock").open("r+"))
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        readers = [stack.enter_context(scale.session(binary, root)) for _ in range(2)]
        writer = stack.enter_context(scale.session(binary, root))
        cold = []
        for client in readers:
            old, sample = scale.search(binary, root, client, "parcel000000")
            scale.check_hit(old, scale.note(0), "parcel000000", path.read_bytes(), "Dispatch 0", "m1")
            cold.append(sample)
        obs = dict(category="fact", text="receipt000000 issued", provenance="stated",
                   date="2026-12-01", sources=[dict(title="Dispatch 0", at="m2")])
        args = dict(target, expected_checksum=scale.checksum(path.read_bytes()),
                    observations=[obs], verbosity="detailed")
        ack, _ = scale.call(binary, root, writer, "note_append", args)
        scale.require(ack["checksum"] == scale.checksum(path.read_bytes()), "wrong append checksum")
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(query, readers))

    shutil.rmtree(root / "index")
    scale.sync(binary, root, count, count * 4 // 5 + 1)
    rebuilt, _ = query(None)
    for first, (result, sample) in zip(cold, results):
        print(count, json.dumps(sample), flush=True)
        scale.require(result == rebuilt, "rebuild changed search or links")
        if not baseline:
            # A fresh file still needs its body read and an EOF check, once.
            limit = 3 * count if young else count
            scale.require(sample["read_calls"] < limit, "too many reads after one append")
            scale.require(sample["read_bytes"] < first["read_bytes"], "no byte reduction")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--young", action="store_true", help="start without waiting for timestamps to settle")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as home:
        os.environ["HOME"] = home
        for size in (1000, 10000):
            with tempfile.TemporaryDirectory() as tmp:
                measure(args.binary.resolve(), Path(tmp), size, args.baseline, args.young)
