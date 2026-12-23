#!/usr/bin/env python3
"""Measure two simultaneous readers around one note_append. See README.md."""

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import date
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import mcp  # noqa: E402

BINARY = HERE.parents[1] / "rattle/rust/target/release/exograph"
VAULT = "team/dispatch"
CALLER = ["--as", "person:alice"]
TIMEOUT = 300


def require(condition, message):
    if not condition:
        raise ValueError(message)


def note(i):
    return f"notes/parcel-{i:06}.md"


def seed(root, count, percent):
    (root / "exograph.toml").write_text(
        'schema = 2\norganisation = "example"\n[people.alice]\nteams = ["dispatch"]\n')
    vault = root / "vaults" / VAULT
    (vault / "sources").mkdir(parents=True)
    (vault / "notes").mkdir()
    sources = count * percent // 100
    for i in range(sources):
        (vault / f"sources/log-{i:06}.md").write_text(
            f"---\ntitle: Dispatch {i}\ntype: source\n---\n# Dispatch {i}\n\n"
            f"m1 Alice: Bay {i} opened.\nm2 Alice: The shift ended.\n")
    for i in range(count - sources):
        (vault / note(i)).write_text(
            f"---\ntitle: Parcel {i}\ntype: log\nauthor: alice\n---\n# Parcel {i}\n\n"
            f"## Observations\n\n- [fact] parcel{i:06} arrived #stated (by:alice 2026-12-01) "
            f"src:[[Dispatch {i % sources}]] @m1 (2026-12-01)\n")


def checksum(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def one_shot(argv):
    # A direct wait4 can include this Python process's RSS at fork. GNU time
    # launches the executable from a small process and reports just its child.
    start = time.perf_counter()
    with subprocess.Popen(["/usr/bin/time", "-f", "%M", *argv], start_new_session=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            output, err = proc.communicate(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            raise
        elapsed = time.perf_counter() - start
        require(proc.returncode == 0, f"{argv[1]} exited {proc.returncode}: {err!r}")
        return json.loads(output), dict(ms=elapsed * 1000, rss=int(err.splitlines()[-1]))


@contextmanager
def session(binary, root):
    client = mcp.Server(binary, root, CALLER)
    try:
        with deadline(client):
            client.handshake()
        yield client
    finally:
        code = client.close()
        client.proc.stdout.close()
    require(code == 0, f"serve exited {code}")


@contextmanager
def deadline(client):
    timer = threading.Timer(TIMEOUT, client.proc.kill)
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


def counters(proc):
    values = dict(line.split(": ") for line in (proc / "io").read_text().splitlines())
    return int(values["syscr"]), int(values["rchar"])


def call(binary, root, client, tool, args):
    if client is None:
        return one_shot([binary, "call", "--root", root, *CALLER, tool, json.dumps(args)])
    proc = Path("/proc") / str(client.proc.pid)
    calls, chars = counters(proc)
    with deadline(client):
        ok, body, elapsed = client.call(tool, args)
    require(ok, f"{tool} failed: {body}")
    after_calls, after_chars = counters(proc)
    hwm = next(line for line in (proc / "status").read_text().splitlines()
               if line.startswith("VmHWM:"))
    return body, dict(ms=elapsed * 1000, rss=int(hwm.split()[1]),
                      read_calls=after_calls - calls, read_bytes=after_chars - chars)


def sync(binary, root, count, lines):
    report, sample = one_shot([binary, "sync", "--root", root, "--no-fetch"])
    vault = report["vault"]
    require(report["ok"] and vault["notes"] == count and vault["lines"] == lines
            and vault["defects"] == 0 and not any(vault["skipped"].values()),
            f"unexpected sync: {report}")
    return sample


def index_bytes(root):
    size = sum(p.stat().st_size for p in (root / "index").rglob("*") if p.is_file())
    require(size > 0, "empty index")
    return size


def other_notes(root, path, count):
    """The synced Markdown stamps except internal author records and the edited note."""
    stamp = (root / "index/rattle-v1/vault/stamp").read_text().splitlines()
    require(stamp[0] == "exo_tools vault stamp 1", "unknown stamp format")
    notes = {}
    for entry in stamp[1:]:
        size, modified, name = entry.split(" ", 2)
        if name.endswith(".md") and "/.exograph/" not in name:
            notes[name] = (size, modified)
    require(len(notes) == count, "unexpected Markdown count in vault stamp")
    del notes[f"{VAULT}/{path}"]
    return notes


def search(binary, root, client, token):
    args = dict(query=token, scope=["notes"], verbosity="detailed")
    body, sample = call(binary, root, client, "search", args)
    problems = mcp.check("search", args, True, body)
    require(not problems, f"invalid search response: {problems}")
    return body, sample


def check_stored_index(binary, root):
    """Only the stored index can resolve Dispatch 0 without its title.

    The rattle-v1 stamp checks path, length and mtime. Temporarily substitute
    a blank source with those attributes so a fallback parse loses the title.
    Keep the original file intact outside vaults/ and restore it before reuse.
    """
    source = root / "vaults" / VAULT / "sources/log-000000.md"
    info = source.stat()
    saved = source.rename(root / "saved-source")
    try:
        source.write_bytes(b" " * info.st_size)
        os.utime(source, ns=(info.st_atime_ns, info.st_mtime_ns))
        body, _ = search(binary, root, None, "parcel000000")
        data = (root / "vaults" / VAULT / note(0)).read_bytes()
        try:
            check_hit(body, note(0), "parcel000000", data, "Dispatch 0", "m1")
        except ValueError as error:
            raise ValueError(f"stored index check failed: {error}") from error
    finally:
        saved.replace(source)


def cut(value):
    if isinstance(value, dict):
        return value.get("cut") or any(cut(item) for item in value.values())
    if isinstance(value, list):
        return any(cut(item) for item in value)
    return False


def check_hit(body, path, token, data, source, at):
    require(not body["more"] and not body.get("partial") and body.get("match") != "partial"
            and not cut(body) and not body.get("unindexed") and not body.get("skipped")
            and len(body["hits"]) == 1,
            f"expected one complete hit for {token}: {body}")
    hit = body["hits"][0]
    loc = hit["loc"]
    require(loc["checksum"] == checksum(data), f"wrong checksum for {token}")
    require(hit["line"]["loc"] == loc, f"conflicting locations for {token}")
    lines = data.decode().splitlines()
    number, = [i for i, line in enumerate(lines, 1) if token in line]
    # Contract 4.4, the id is computed from the observation without its list marker.
    text = lines[number - 1].strip().removeprefix("- ")
    require(loc.get("line_id") == hashlib.sha256(text.encode()).hexdigest()[:12],
            f"wrong line ID for {token}")
    require(hit["scope"] == "notes" and loc["vault"] == VAULT and loc["note"] == path
            and loc["lines"] == [number, number] and hit["text"] == [lines[number - 1]]
            and hit["line"]["sources"] == [dict(target=source, at=at, resolved=True)],
            f"wrong note or evidence for {token}: {hit}")
    line = hit["line"]
    require(line["category"] == "fact" and line["provenance"] == "stated"
            and line["date"] == "2026-12-01" and line["author"]["actor"] == "person:alice",
            f"wrong metadata for {token}")
    if at == "m1":
        require("write_id" not in line and line["written"] == "2026-12-01",
                "wrong attribution for original observation")


def check_append(body, path, before, after, token, source, dates):
    line = after[len(before):].decode()
    author = body["author"]
    require(author["actor"] == "person:alice" and re.fullmatch("[0-9a-f]{8}", author["id"]),
            "wrong append author")
    expected = {
        f"- [fact] {token} issued #stated (by:alice@{author['id']} {day}) "
        f"src:[[{source}]] @m2 (2026-12-01)\n": day for day in dates
    }
    require(body["vault"] == VAULT and body["note"] == path and len(body["written"]) == 1
            and body["written"][0]["line"] == len(before.splitlines()) + 1
            and body["checksum"] == checksum(after) and after.startswith(before)
            and line in expected and body["text"] == [line.rstrip("\n")],
            f"wrong append: {body}")
    return expected[line]


def trial(binary, root, pool, mode, i, count, sources, rows):
    path = note(i)
    file = root / "vaults" / VAULT / path
    before = file.read_bytes()
    old, new = f"parcel{i:06}", f"receipt{i:06}"
    source = f"Dispatch {i % sources}"
    size = index_bytes(root)
    unchanged = other_notes(root, path, count)

    def query(phase, token, data):
        # Both readers issue a request against the same version of the vault.
        barrier = threading.Barrier(2, timeout=TIMEOUT)

        def read(client):
            barrier.wait()
            return search(binary, root, client, token)

        answers = []
        for body, sample in pool.map(read, readers):
            check_hit(body, path, token, data, source, "m1" if token == old else "m2")
            if phase:
                rows[phase].append(dict(sample, index_bytes=size))
            answers.append(body)
        require(answers[0] == answers[1], f"readers disagree at {phase}")
        return answers[0]

    # Hold the rewrite's indexer lease so the five-second tick cannot race the
    # changed-note phase. Drop it and close all servers before deleting index/.
    with ExitStack() as stack:
        lease = stack.enter_context((root / "index/rattle-v1/sync.lock").open("r+"))
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        readers = [None, None]
        writer = None
        if mode == "persistent":
            readers = [stack.enter_context(session(binary, root)) for _ in range(2)]
            writer = stack.enter_context(session(binary, root))
        first = query("first", old, before)
        require(query("repeat", old, before) == first, "repeat changed the answer")

        obs = dict(category="fact", text=f"{new} issued", provenance="stated",
                   date="2026-12-01", sources=[dict(title=source, at="m2")])
        start_day = date.today().isoformat()
        body, sample = call(binary, root, writer, "note_append",
                            dict(vault=VAULT, note=path, expected_checksum=checksum(before),
                                 observations=[obs], verbosity="detailed"))
        dates = {start_day, date.today().isoformat()}
        after = file.read_bytes()
        written = check_append(body, path, before, after, new, source, dates)
        write_id = body["write_id"]
        require(re.fullmatch(r"[0-9a-f]{12}\.1", write_id), "expected one write from this session")
        logs = root / "vaults" / VAULT / ".exograph/writes"
        log = next(logs.glob(f"*/{write_id.split('.')[0]}.jsonl"))
        require(json.loads(log.read_bytes())["id"] == write_id, "wrong write in log")
        rows["append"].append(dict(sample, index_bytes=size))

        changed = query("changed", new, after)
        require(first["hits"][0]["loc"]["line_id"] != changed["hits"][0]["loc"]["line_id"],
                "observations share a line ID")
        require(changed["hits"][0]["loc"]["line_id"] == body["written"][0]["line_id"],
                "search missed the appended line")
        line = changed["hits"][0]["line"]
        require(line.get("write_id") == write_id and line["author"] == body["author"]
                and line["written"] == written, "search missed the write ID, date or author")
        require(query("repeat_changed", new, after) == changed, "changed answer did not persist")
        original = query(None, old, after)  # The original observation must still be searchable.
        prior = first["hits"][0]["line"]
        require(original["hits"][0]["line"] == dict(prior, loc=dict(prior["loc"], checksum=checksum(after))),
                "append changed the original observation")

    shutil.rmtree(root / "index")
    sample = sync(binary, root, count, count - sources + i + 1)
    require(other_notes(root, path, count) == unchanged, "another note changed")
    for token, expected in [(old, original), (new, changed)]:
        rebuilt, _ = search(binary, root, None, token)
        require(rebuilt == expected, f"rebuild changed the answer for {token}")
    check_stored_index(binary, root)
    rows["rebuild"].append(dict(sample, index_bytes=index_bytes(root)))


def percentile(values, p):
    return sorted(values)[math.ceil(len(values) * p / 100) - 1]


def summary(samples):
    ms = [s["ms"] for s in samples]
    row = dict(n=len(samples), p50_ms=round(percentile(ms, 50), 3),
               p95_ms=round(percentile(ms, 95), 3), peak_rss_kib=max(s["rss"] for s in samples),
               index_bytes=max(s["index_bytes"] for s in samples))
    for key in ("read_calls", "read_bytes"):
        if key in samples[0]:
            values = [s[key] for s in samples]
            row[key] = dict(min=min(values), p50=percentile(values, 50), max=max(values))
    return row


def measure(binary, count, percent, samples):
    sources = count * percent // 100
    require(2 * samples <= count - sources, "need one distinct authored note per trial")
    result = dict(notes=count, sources=sources, authored=count - sources)
    modes = ["persistent", "fresh"]
    rows = {mode: defaultdict(list) for mode in modes}
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(2) as pool:
        root = Path(tmp)
        seed(root, count, percent)
        sync(binary, root, count, count - sources)
        check_stored_index(binary, root)
        for pair in range(samples):
            for j, mode in enumerate(modes):
                trial(binary, root, pool, mode, 2 * pair + j, count, sources, rows[mode])
            modes.reverse()
    for mode, phases in rows.items():
        result[mode] = {name: summary(values) for name, values in phases.items()}
    return result


def machine():
    cpu = next((line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                if line.startswith("model name")), platform.machine())
    return dict(cpu=cpu, arch=platform.machine(), logical_cpus=len(os.sched_getaffinity(0)),
                ram_kib=int(Path("/proc/meminfo").read_text().split()[1]), kernel=platform.release())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=BINARY)
    parser.add_argument("--revision", required=True, help="commit used to build the release binary")
    parser.add_argument("--notes", type=int, nargs="+", choices=[20, 1000, 10000, 100000], default=[20])
    parser.add_argument("--source-percent", type=int, choices=[20, 80], default=20)
    parser.add_argument("--samples", type=int, default=1, help="trial pairs per size")
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("--samples must be positive")
    report = dict(revision=args.revision, binary_sha256=hashlib.sha256(args.binary.read_bytes()).hexdigest(),
                  machine=machine(), samples=args.samples, cases=[])
    for count in args.notes:
        report["cases"].append(measure(args.binary.resolve(), count, args.source_percent, args.samples))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
