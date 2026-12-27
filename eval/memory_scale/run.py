#!/usr/bin/env python3
"""Measure two simultaneous readers around one note_append. See README.md."""

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import date
import fcntl
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import mcp  # noqa: E402

SCHEMA_VERSION = 2
BINARY = HERE.parents[1] / "rattle/rust/target/release/exograph"
VAULT = "team/dispatch"
CALLER = ["--as", "person:alice"]
OUTSIDER = ["--as", "person:bob"]
ALICE_VAULTS = ["org", "person/alice", VAULT]
ALICE_WRITE_VAULTS = {"org", "person/alice", VAULT}
BOB_VAULTS = ["org", "person/bob"]
BOB_WRITE_VAULTS = {"org", "person/bob"}
STARTS = ("settled", "immediate")
SETTLE_SECONDS = 3
OWN_WAIT_SECONDS = 3
GNU_TIME = Path("/usr/bin/time")
TIMEOUT = 300
FRESH_IO_UNSUPPORTED = "one-shot process exits before /proc/<pid>/io can be sampled"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def note(i):
    return f"notes/parcel-{i:06}.md"


def source_note(i):
    return f"sources/log-{i:06}.md"


def write_bytes_fast(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o666)
    try:
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            view = view[written:]
    finally:
        os.close(fd)


def expected_source_bytes(i):
    return (
        f"---\ntitle: Dispatch {i}\ntype: source\n---\n# Dispatch {i}\n\n"
        f"m1 Alice: Bay {i} opened.\nm2 Alice: The shift ended.\n"
    ).encode()


def expected_note_bytes(i, sources):
    return (
        f"---\ntitle: Parcel {i}\ntype: log\nauthor: alice\n---\n# Parcel {i}\n\n"
        f"## Observations\n\n- [fact] parcel{i:06} arrived #stated (by:alice 2026-12-01) "
        f"src:[[Dispatch {i % sources}]] @m1 (2026-12-01)\n"
    ).encode()


def seed(root, count, percent):
    (root / "exograph.toml").write_text(
        'schema = 2\norganisation = "example"\n'
        '[people.alice]\nteams = ["dispatch"]\n'
        '[people.bob]\nteams = []\n'
    )
    vault = root / "vaults" / VAULT
    sources_dir = vault / "sources"
    notes_dir = vault / "notes"
    sources_dir.mkdir(parents=True)
    notes_dir.mkdir()
    sources = count * percent // 100
    s_prefix = os.fspath(sources_dir)
    n_prefix = os.fspath(notes_dir)
    for i in range(sources):
        write_bytes_fast(f"{s_prefix}/log-{i:06}.md", expected_source_bytes(i))
    for i in range(count - sources):
        write_bytes_fast(f"{n_prefix}/parcel-{i:06}.md", expected_note_bytes(i, sources))


def checksum(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


@contextmanager
def isolated_home():
    """Run subprocesses with an isolated temporary HOME and without ambient EXOGRAPH_ROOT."""
    with tempfile.TemporaryDirectory(prefix="exograph-home-") as home:
        old_home = os.environ.get("HOME")
        old_root = os.environ.get("EXOGRAPH_ROOT")
        os.environ["HOME"] = home
        os.environ.pop("EXOGRAPH_ROOT", None)
        try:
            yield Path(home)
        finally:
            if old_home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = old_home
            if old_root is not None:
                os.environ["EXOGRAPH_ROOT"] = old_root


def default_require_counters():
    return sys.platform.startswith("linux")


def probe_proc_io(pid):
    """Read Linux /proc/<pid>/io counters without converting missing values into zero."""
    path = Path("/proc") / str(pid) / "io"
    try:
        text = path.read_text()
    except OSError as error:
        reason = f"{path} unavailable ({error.__class__.__name__})"
        return dict(read_calls=None, read_bytes=None), dict(read_calls=reason, read_bytes=reason)
    values = {}
    for line in text.splitlines():
        if ": " in line:
            key, raw = line.split(": ", 1)
            values[key.strip()] = raw.strip()
    out = {}
    unsupported = {}
    for field, key in (("read_calls", "syscr"), ("read_bytes", "rchar")):
        raw = values.get(key)
        if raw is None:
            out[field] = None
            unsupported[field] = f"{key} missing from {path}"
            continue
        try:
            value = int(raw)
        except ValueError:
            out[field] = None
            unsupported[field] = f"invalid {key} value in {path}: {raw!r}"
            continue
        if value < 0:
            out[field] = None
            unsupported[field] = f"negative {key} value in {path}: {value}"
            continue
        out[field] = value
    return out, unsupported


def probe_proc_hwm(pid):
    """Read Linux /proc/<pid>/status VmHWM (KiB) without turning missing data into zero."""
    path = Path("/proc") / str(pid) / "status"
    try:
        lines = path.read_text().splitlines()
    except OSError as error:
        return None, f"{path} unavailable ({error.__class__.__name__})"
    for line in lines:
        if line.startswith("VmHWM:"):
            parts = line.split()
            if len(parts) >= 2:
                try:
                    value = int(parts[1])
                except ValueError:
                    return None, f"invalid VmHWM in {path}: {line!r}"
                if value <= 0:
                    return None, f"non-positive VmHWM in {path}: {value}"
                return value, None
            return None, f"malformed VmHWM in {path}: {line!r}"
    return None, f"VmHWM missing from {path}"


@lru_cache(maxsize=8)
def _probe_gnu_time_executable(path_str):
    path = Path(path_str)
    if not (path.is_file() and os.access(path, os.X_OK)):
        return False, f"{path} unavailable"
    try:
        proc = subprocess.run(
            [path_str, "-f", "%M", sys.executable, "-c", ""],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return False, f"{path} probe failed ({error.__class__.__name__})"
    if proc.returncode != 0:
        return False, f"{path} does not support GNU -f %M (exit {proc.returncode})"
    lines = proc.stderr.decode(errors="replace").splitlines()
    if not lines:
        return False, f"{path} -f %M produced no RSS line"
    try:
        value = int(lines[-1].strip())
    except ValueError:
        return False, f"{path} -f %M produced non-integer RSS: {lines[-1]!r}"
    if value <= 0:
        return False, f"{path} -f %M produced non-positive RSS: {value}"
    return True, None


def probe_gnu_time():
    """Verify GNU time exists and supports -f %M peak RSS reporting."""
    return _probe_gnu_time_executable(os.fspath(GNU_TIME))


def counter_support(require_counters):
    """Report which counter sources are available on this host."""
    pid = os.getpid()
    io_vals, io_err = probe_proc_io(pid)
    hwm_val, hwm_err = probe_proc_hwm(pid)
    time_ok, time_err = probe_gnu_time()
    io_ok = io_vals["read_calls"] is not None and io_vals["read_bytes"] is not None
    return dict(
        require_counters=require_counters,
        proc_io=dict(supported=io_ok, reason=None if io_ok else "; ".join(sorted(set(io_err.values())))),
        proc_status_hwm=dict(supported=hwm_val is not None, reason=hwm_err),
        gnu_time_rss=dict(supported=time_ok, reason=time_err),
    )


def counters(proc):
    """Return (syscr, rchar) for a /proc/<pid> directory, failing if either is missing."""
    vals, unsupported = probe_proc_io(int(Path(proc).name))
    for field in ("read_calls", "read_bytes"):
        require(vals[field] is not None, f"missing counter {field}: {unsupported.get(field)}")
    return vals["read_calls"], vals["read_bytes"]


def one_shot(argv, *, require_counters=True):
    # A direct wait4 can include this Python process's RSS at fork. GNU time
    # launches the executable from a small process and reports just its child.
    time_ok, time_err = probe_gnu_time()
    if not time_ok:
        if require_counters:
            raise ValueError(f"missing counter peak_rss_kib: {time_err}")
        cmd = list(argv)
    else:
        cmd = [str(GNU_TIME), "-f", "%M", *argv]
    start = time.perf_counter()
    with subprocess.Popen(cmd, start_new_session=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            output, err = proc.communicate(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            raise
        elapsed = time.perf_counter() - start
        require(proc.returncode == 0, f"{argv[1]} exited {proc.returncode}: {err!r}")
    rss = None
    unsupported = dict(read_calls=FRESH_IO_UNSUPPORTED, read_bytes=FRESH_IO_UNSUPPORTED)
    if time_ok:
        err_lines = err.decode(errors="replace").splitlines()
        if not err_lines:
            reason = "GNU time produced no peak RSS line"
            if require_counters:
                raise ValueError(f"missing counter peak_rss_kib: {reason}")
            unsupported["peak_rss_kib"] = reason
        else:
            try:
                parsed = int(err_lines[-1].strip())
                if parsed <= 0:
                    raise ValueError(f"non-positive RSS {parsed}")
                rss = parsed
            except ValueError as error:
                reason = f"invalid GNU time RSS ({error})"
                if require_counters:
                    raise ValueError(f"missing counter peak_rss_kib: {reason}") from error
                unsupported["peak_rss_kib"] = reason
    else:
        unsupported["peak_rss_kib"] = time_err
    return json.loads(output), dict(
        ms=elapsed * 1000,
        rss=rss,
        read_calls=None,
        read_bytes=None,
        unsupported=unsupported,
    )


@contextmanager
def session(binary, root, caller=CALLER):
    client = mcp.Server(binary, root, caller)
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


def call(binary, root, client, tool, args, *, caller=CALLER, require_counters=True):
    if client is None:
        return one_shot([binary, "call", "--root", root, *caller, tool, json.dumps(args)],
                        require_counters=require_counters)
    pid = client.proc.pid
    before_io, before_err = probe_proc_io(pid)
    with deadline(client):
        ok, body, elapsed = client.call(tool, args)
    require(ok, f"{tool} failed: {body}")
    after_io, after_err = probe_proc_io(pid)
    rss, rss_err = probe_proc_hwm(pid)
    sample = dict(ms=elapsed * 1000, rss=rss)
    unsupported = {}
    if rss is None:
        unsupported["peak_rss_kib"] = rss_err
    for field in ("read_calls", "read_bytes"):
        b_val = before_io[field]
        a_val = after_io[field]
        if b_val is None:
            sample[field] = None
            unsupported[field] = before_err[field]
        elif a_val is None:
            sample[field] = None
            unsupported[field] = after_err[field]
        elif a_val < b_val:
            sample[field] = None
            unsupported[field] = f"{field} decreased across call ({b_val} -> {a_val})"
        else:
            sample[field] = a_val - b_val
    if require_counters and unsupported:
        first_key = sorted(unsupported)[0]
        raise ValueError(f"missing counter {first_key}: {unsupported[first_key]}")
    if unsupported:
        sample["unsupported"] = unsupported
    return body, sample


def sync(binary, root, count, lines, *, require_counters=True):
    report, sample = one_shot([binary, "sync", "--root", root, "--no-fetch"],
                              require_counters=require_counters)
    vault = report["vault"]
    require(report["ok"] and vault["notes"] == count and vault["lines"] == lines
            and vault["defects"] == 0 and not any(vault["skipped"].values()),
            f"unexpected sync: {report}")
    # Snapshot the opaque artifact outside the timed sync. A later truncation
    # can otherwise pass every query via the reader's in-memory fallback.
    sample["index_checksum"] = stored_index_checksum(root)
    return sample


def stored_index_checksum(root):
    return checksum((root / "index/rattle-v1/vault/index").read_bytes())


def check_stored_index_artifact(root):
    """Verify the stored vault index artifact exists and is non-empty without parsing stamp bytes."""
    index_file = root / "index/rattle-v1/vault/index"
    require(index_file.is_file() and index_file.stat().st_size > 0,
            f"missing or empty stored vault index artifact: {index_file}")
    return index_bytes(root)


def index_bytes(root):
    size = 0
    for p in (root / "index").rglob("*"):
        if p.name.endswith(".tmp"):
            continue
        try:
            st = p.stat()
        except FileNotFoundError:
            continue
        if stat.S_ISREG(st.st_mode):
            size += st.st_size
    require(size > 0, "empty index")
    return size


def vault_time_bounds(root):
    """Oldest and newest whole-second file timestamps (max of mtime, ctime) under vaults/."""
    oldest = None
    newest = None
    stack = [os.fspath(root / "vaults")]
    while stack:
        current = stack.pop()
        with os.scandir(current) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    stack.append(entry.path)
                else:
                    st = entry.stat(follow_symlinks=False)
                    sec = max(st.st_mtime_ns // 1_000_000_000, st.st_ctime_ns // 1_000_000_000)
                    if oldest is None or sec < oldest:
                        oldest = sec
                    if newest is None or sec > newest:
                        newest = sec
    require(oldest is not None and newest is not None, "no vault files found")
    return oldest, newest


def wait_until_settled(root):
    """Wait until every file under vaults/ has aged past SETTLE_SECONDS via wall clock."""
    _, newest = vault_time_bounds(root)
    target = newest + SETTLE_SECONDS + 1
    while True:
        now = time.time()
        if int(now) >= target:
            break
        time.sleep(max(0.05, (target + 0.05) - now))
    _, newest_after = vault_time_bounds(root)
    require(int(time.time()) > newest_after + SETTLE_SECONDS, "vault files did not settle")


def check_start_timing(root, start, *, stage="before first search", mono_start=None):
    """Verify public vault file timestamps and monotonic wait match the requested regime."""
    oldest, newest = vault_time_bounds(root)
    now_sec = int(time.time())
    if start == "settled":
        require(newest + SETTLE_SECONDS < now_sec,
                f"expected settled vault files {stage} (newest={newest}, now={now_sec})")
    elif start == "immediate":
        require(oldest + SETTLE_SECONDS >= now_sec,
                f"vault files already settled {stage} in immediate refresh "
                f"(oldest={oldest}, now={now_sec}, settle_seconds={SETTLE_SECONDS})")
        if mono_start is not None:
            elapsed = time.monotonic() - mono_start
            require(elapsed < OWN_WAIT_SECONDS,
                    f"immediate trial crossed process-local monotonic wait threshold {stage} "
                    f"(elapsed={elapsed:.3f}s, limit={OWN_WAIT_SECONDS}s)")
    else:
        raise ValueError(f"unknown start mode: {start}")


def other_notes(root, path, count):
    """Public filesystem metadata snapshot of vault Markdown files except internal records and the edited note."""
    vaults_root = root / "vaults"
    notes = {}
    stack = [os.fspath(vaults_root)]
    prefix_len = len(os.fspath(vaults_root)) + 1
    while stack:
        current = stack.pop()
        with os.scandir(current) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name != ".exograph":
                        stack.append(entry.path)
                elif entry.name.endswith(".md"):
                    st = entry.stat(follow_symlinks=False)
                    rel = entry.path[prefix_len:].replace(os.sep, "/")
                    notes[rel] = (st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_dev, st.st_ino)
    require(len(notes) == count, f"unexpected Markdown count in vault: {len(notes)} != {count}")
    target = f"{VAULT}/{path}"
    require(target in notes, f"missing target note in vault: {target}")
    del notes[target]
    return notes


def check_other_notes_bytes(root, path, count, sources):
    """Verify every non-edited Markdown note under vaults/ still matches its deterministic seeded bytes.

    Runs outside timed phases so same-tick, same-length collateral edits cannot escape
    metadata-only checks.
    """
    vaults_root = root / "vaults"
    expected = {f"{VAULT}/{source_note(i)}": expected_source_bytes(i) for i in range(sources)}
    for i in range(count - sources):
        rel = f"{VAULT}/{note(i)}"
        if note(i) != path:
            expected[rel] = expected_note_bytes(i, sources)
    seen = set()
    stack = [os.fspath(vaults_root)]
    prefix_len = len(os.fspath(vaults_root)) + 1
    target = f"{VAULT}/{path}"
    while stack:
        current = stack.pop()
        with os.scandir(current) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name != ".exograph":
                        stack.append(entry.path)
                elif entry.name.endswith(".md"):
                    rel = entry.path[prefix_len:].replace(os.sep, "/")
                    if rel == target:
                        continue
                    require(rel in expected, f"unexpected Markdown file under vaults/: {rel}")
                    seen.add(rel)
                    with open(entry.path, "rb") as fh:
                        actual = fh.read()
                    require(actual == expected[rel], f"another note changed content: {rel}")
    require(seen == set(expected), f"missing non-edited vault notes: {len(seen)} != {len(expected)}")


def search(binary, root, client, token, *, caller=CALLER, require_counters=True):
    args = dict(query=token, scope=["notes"], verbosity="detailed")
    body, sample = call(binary, root, client, "search", args,
                        caller=caller, require_counters=require_counters)
    problems = mcp.check("search", args, True, body)
    require(not problems, f"invalid search response: {problems}")
    return body, sample


def links(binary, root, client, path, *, caller=CALLER, require_counters=True):
    args = dict(vault=VAULT, note=path, direction="out", kind=["relation"], verbosity="detailed")
    body, sample = call(binary, root, client, "links", args,
                        caller=caller, require_counters=require_counters)
    problems = mcp.check("links", args, True, body)
    require(not problems, f"invalid links response: {problems}")
    return body, sample


def read_note(binary, root, client, path, *, caller=CALLER, require_counters=True):
    args = dict(vault=VAULT, note=path, verbosity="detailed")
    body, sample = call(binary, root, client, "read", args,
                        caller=caller, require_counters=require_counters)
    problems = mcp.check("read", args, True, body)
    require(not problems, f"invalid read response: {problems}")
    return body, sample


def status(binary, root, client, *, caller=CALLER, require_counters=True):
    args = dict(verbosity="detailed")
    body, sample = call(binary, root, client, "status", args,
                        caller=caller, require_counters=require_counters)
    problems = mcp.check("status", args, True, body)
    require(not problems, f"invalid status response: {problems}")
    return body, sample


def cut(value):
    if isinstance(value, dict):
        return value.get("cut") or any(cut(item) for item in value.values())
    if isinstance(value, list):
        return any(cut(item) for item in value)
    return False


def check_search_complete(body, label):
    """Reject truncated, partial, unindexed or skipped search answers."""
    require(not body["more"] and not body.get("partial") and body.get("match") != "partial"
            and not cut(body) and not body.get("unindexed") and not body.get("skipped"),
            f"incomplete search response for {label}: {body}")


def check_negative_search(body, token, excluded_vault, *, expected_vaults=None):
    """Verify a negative search result is complete, excludes the protected vault, and searched expected reach."""
    check_search_complete(body, token)
    vaults = body.get("vaults", [])
    require(not body["hits"] and excluded_vault not in vaults,
            f"negative search leaked {token} or vault {excluded_vault}: {body}")
    if expected_vaults is not None:
        require(vaults == list(expected_vaults),
                f"negative search used unexpected vault reach {vaults!r}, expected {list(expected_vaults)!r}")


def check_hit(body, path, token, data, source, at, *, expected_vaults=ALICE_VAULTS):
    check_search_complete(body, token)
    if expected_vaults is not None:
        require(body.get("vaults") == list(expected_vaults),
                f"unexpected search vault reach for {token}: {body.get('vaults')!r}")
    require(len(body["hits"]) == 1, f"expected one complete hit for {token}: {body}")
    hit = body["hits"][0]
    loc = hit["loc"]
    require(loc["checksum"] == checksum(data), f"wrong checksum for {token}")
    require(hit["line"]["loc"] == loc, f"conflicting locations for {token}")
    lines = data.decode().splitlines()
    matches = [i for i, line in enumerate(lines, 1) if token in line]
    require(len(matches) == 1, f"expected one matching disk line for {token}, found {len(matches)}")
    number = matches[0]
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
    require("superseded_by" not in hit and "superseded_by" not in line,
            f"unexpected supersession metadata for {token}: {hit}")
    require(line.get("pointers", []) == [] and line.get("anchors", []) == [],
            f"unexpected pointers or anchors for {token}: {line}")
    if at == "m1":
        require("write_id" not in line and line["written"] == "2026-12-01",
                "wrong attribution for original observation")


def check_links(body, path, data, source_path, source_data, expected_line_ids, *,
                expected_hits=None, expected_vaults=ALICE_VAULTS):
    require(not body["more"] and not cut(body), f"incomplete links for {path}: {body}")
    require(body.get("vaults") == list(expected_vaults),
            f"unexpected links vault reach for {path}: {body.get('vaults')!r}")
    edges = body["edges"]
    require(len(edges) == len(expected_line_ids),
            f"expected {len(expected_line_ids)} outgoing references for {path}, got {len(edges)}")
    note_sum = checksum(data)
    source_sum = checksum(source_data)
    actual_ids = []
    for idx, edge in enumerate(edges):
        frm = edge["from"]
        to = edge["to"]
        require(edge["kind"] == "relation" and edge.get("name") == "src" and edge["depth"] == 1,
                f"unexpected reference edge for {path}: {edge}")
        require(frm.get("vault") == VAULT and frm.get("note") == path
                and frm.get("checksum") == note_sum,
                f"wrong reference source location or checksum for {path}: {edge}")
        require(to.get("vault") == VAULT and to.get("note") == source_path
                and to.get("checksum") == source_sum,
                f"wrong reference target location or checksum for {path}: {edge}")
        require(edge.get("by", {}).get("actor") == "person:alice",
                f"wrong reference actor for {path}: {edge}")
        if expected_hits is not None:
            hit = expected_hits[idx]
            require(frm == hit["loc"],
                    f"reference source location disagreed with search hit for {path}: {frm} != {hit['loc']}")
            require(edge.get("by") == hit.get("by"),
                    f"reference attribution disagreed with search hit for {path}: {edge.get('by')} != {hit.get('by')}")
            require(edge.get("text") == hit["text"][0],
                    f"reference text disagreed with search hit for {path}: {edge.get('text')!r} != {hit['text'][0]!r}")
        actual_ids.append(frm.get("line_id"))
    require(actual_ids == list(expected_line_ids),
            f"wrong reference line IDs for {path}: {actual_ids} != {list(expected_line_ids)}")


def check_read(body, path, data, expected_line_ids, *, expected_lines=None,
               expected_vaults=(VAULT,)):
    require(not body["truncated"] and not cut(body), f"incomplete read for {path}: {body}")
    require(body.get("vaults") == list(expected_vaults),
            f"unexpected read vault reach for {path}: {body.get('vaults')!r}")
    require(not body.get("superseded") and not body.get("drift"),
            f"unexpected read supersession or drift for {path}: {body}")
    loc = body["loc"]
    note_sum = checksum(data)
    require(loc.get("vault") == VAULT and loc.get("note") == path
            and loc.get("checksum") == note_sum,
            f"wrong read location or checksum for {path}: {loc}")
    require(body["text"] == data.decode(), f"wrong read text for {path}")
    lines = body.get("lines") or []
    require(len(lines) == len(expected_line_ids),
            f"expected {len(expected_line_ids)} observations in read for {path}, got {len(lines)}")
    actual_ids = []
    for line in lines:
        line_loc = line["loc"]
        require(line_loc.get("vault") == VAULT and line_loc.get("note") == path
                and line_loc.get("checksum") == note_sum,
                f"wrong observation checksum in read for {path}: {line_loc}")
        actual_ids.append(line_loc.get("line_id"))
    require(actual_ids == list(expected_line_ids),
            f"wrong observation line IDs in read for {path}: {actual_ids} != {list(expected_line_ids)}")
    if expected_lines is not None:
        require(lines == list(expected_lines),
                f"structured read observations disagree with verified search observations for {path}")


def normalize_status(body):
    """Return comparable status fields across readers and clean rebuilds.

    Excludes session-specific clientInfo harness fields and the harness-derived
    author id, which legitimately differ between MCP `serve` and one-shot `call`.
    """
    server = dict(body["server"])
    server["write_vaults"] = sorted(server.get("write_vaults", []))
    author = None
    if isinstance(body.get("author"), dict):
        author = {k: v for k, v in body["author"].items()
                  if k not in ("id", "harness", "harness_trust")}
    return dict(
        server=server,
        totals=body.get("totals"),
        repos=body.get("repos"),
        vault=body.get("vault"),
        author=author,
    )


def check_status(body, count, expected_lines, expected_role="reader"):
    require(not cut(body), f"cut status response: {body}")
    server = body["server"]
    require(server["role"] == expected_role,
            f"unexpected server role {server['role']!r}, expected {expected_role!r}")
    require(server.get("chain") == ["person:alice"]
            and server.get("principal") == "example"
            and server.get("agent") == "alice",
            f"unexpected caller identity in status: {server}")
    require(server["vaults"] == ALICE_VAULTS
            and set(server["write_vaults"]) == ALICE_WRITE_VAULTS
            and len(server["write_vaults"]) == len(ALICE_WRITE_VAULTS),
            f"unexpected vault reach in status: {server}")
    if "author" in body:
        author = body["author"]
        require(author.get("actor") == "person:alice" and author.get("chain") == ["person:alice"],
                f"unexpected status author identity: {author}")
    vault = body["vault"]
    skipped = vault["skipped"]
    require(skipped["oversize"] == 0 and skipped["unreadable"] == 0,
            f"vault has missing/skipped data: {skipped}")
    require(vault["notes"] == count and vault["lines"] == expected_lines
            and vault["defects"] == 0 and vault["rejected_authors"] == 0,
            f"unexpected status vault counts: {vault}")


CONTROL_MISSING_NOTE = "notes/nonexistent-control.md"


def check_outsider_error(tool, args, err_body, *, control_body=None, path=None,
                         control_path=CONTROL_MISSING_NOTE, forbidden_substrings=()):
    """Verify a refused/not_found outsider error matches contract shape and control parity.

    Control parity verifies that querying the protected note yields the same error code and
    path-normalized message as querying a non-existent control note in the same vault, while
    `forbidden_substrings` checks that neither denial discloses representative fixture tokens,
    metadata, write IDs or source content.
    """
    problems = mcp.check(tool, args, False, err_body)
    require(not problems, f"invalid outsider error response for {tool}: {problems}")
    require(err_body["error"]["code"] in ("not_found", "refused"),
            f"unexpected outsider error code for {tool}: {err_body}")
    message = err_body["error"].get("message", "")
    lower_message = message.lower()
    for secret in forbidden_substrings:
        require(secret.lower() not in lower_message,
                f"outsider {tool} error message leaked protected content {secret!r}: {err_body}")
    if control_body is not None:
        ctrl_args = dict(args, note=control_path)
        ctrl_problems = mcp.check(tool, ctrl_args, False, control_body)
        require(not ctrl_problems, f"invalid outsider control error for {tool}: {ctrl_problems}")
        ctrl_message = control_body["error"].get("message", "")
        lower_ctrl = ctrl_message.lower()
        for secret in forbidden_substrings:
            require(secret.lower() not in lower_ctrl,
                    f"outsider {tool} control error leaked protected content {secret!r}: {control_body}")
        require(err_body["error"]["code"] == control_body["error"]["code"],
                f"outsider {tool} error code differed from missing-note control: "
                f"{err_body} vs {control_body}")
        norm_real = message.replace(path, "<NOTE>") if path else message
        norm_ctrl = ctrl_message.replace(control_path, "<NOTE>")
        require(norm_real == norm_ctrl,
                f"outsider {tool} error message differed from missing-note control "
                f"(possible metadata/content leak): {err_body} vs {control_body}")


def check_access_boundary(binary, root, path, tokens, *, expected_role=None,
                          forbidden_substrings=(), require_counters=True):
    """Verify an outsider cannot see dispatch notes via search, links, read or status."""
    query_tokens = (tokens,) if isinstance(tokens, str) else tuple(tokens)
    require(bool(query_tokens), "check_access_boundary requires at least one token")
    secrets = tuple(dict.fromkeys([*query_tokens, *forbidden_substrings]))
    with session(binary, root, caller=OUTSIDER) as outsider:
        st, _ = status(binary, root, outsider, caller=OUTSIDER, require_counters=require_counters)
        require(not cut(st), "incomplete outsider status")
        server = st["server"]
        if expected_role is not None:
            require(server["role"] == expected_role,
                    f"unexpected outsider server role: {server['role']!r}")
        else:
            require(server["role"] in ("reader", "indexer"),
                    f"unexpected outsider server role: {server['role']!r}")
        require(server.get("chain") == ["person:bob"] and server.get("principal") == "example"
                and server.get("agent") == "bob"
                and st.get("author", {}).get("actor") == "person:bob"
                and st["author"].get("chain") == ["person:bob"],
                f"unexpected identity in outsider status: {st}")
        require(server["vaults"] == BOB_VAULTS
                and set(server["write_vaults"]) == BOB_WRITE_VAULTS
                and len(server["write_vaults"]) == len(BOB_WRITE_VAULTS),
                f"unexpected outsider vault reach: {server}")
        require(VAULT not in server["vaults"] and VAULT not in server["write_vaults"],
                f"outsider gained access to {VAULT}: {server}")
        require(st["vault"]["notes"] == 0 and st["vault"]["lines"] == 0
                and st["vault"]["defects"] == 0 and st["vault"]["rejected_authors"] == 0
                and not any(st["vault"]["skipped"].values()),
                f"outsider saw unexpected vault counts: {st['vault']}")
        for token in query_tokens:
            res, _ = search(binary, root, outsider, token, caller=OUTSIDER,
                            require_counters=require_counters)
            check_negative_search(res, token, VAULT, expected_vaults=BOB_VAULTS)
        for tool, args in (
            ("links", dict(vault=VAULT, note=path, direction="out", kind=["relation"],
                           verbosity="detailed")),
            ("read", dict(vault=VAULT, note=path, verbosity="detailed")),
        ):
            ctrl_args = dict(args, note=CONTROL_MISSING_NOTE)
            with deadline(outsider):
                ok, err_body, _ = outsider.call(tool, args)
            require(not ok, f"outsider {tool} unexpectedly succeeded on {VAULT}/{path}: {err_body}")
            with deadline(outsider):
                ctrl_ok, ctrl_body, _ = outsider.call(tool, ctrl_args)
            require(not ctrl_ok,
                    f"outsider control {tool} unexpectedly succeeded on {VAULT}/{CONTROL_MISSING_NOTE}: {ctrl_body}")
            check_outsider_error(tool, args, err_body, control_body=ctrl_body,
                                 path=path, forbidden_substrings=secrets)


def check_append(body, path, before, after, token, source, dates, *, args=None):
    require(after != before and len(after) > len(before),
            f"inactive writer: target note {path} did not grow on disk")
    require(checksum(after) != checksum(before),
            f"inactive writer: target note {path} checksum did not change")
    require(not cut(body), f"cut append response: {body}")
    require(not body.get("unresolved"), f"unexpected unresolved pointers in append: {body}")
    if args is not None:
        # Contract v2 §7.6 adds `vault` to `note_append`, while eval/mcp.py's
        # Check.note_append validates the remaining fields strictly.
        require(body.get("vault") == VAULT, f"wrong append vault: {body}")
        problems = mcp.check("note_append", args, True,
                             {k: v for k, v in body.items() if k != "vault"})
        require(not problems, f"invalid note_append response: {problems}")
    if "served" in body:
        # The separate writer session makes no tool calls prior to note_append.
        require(body["served"] == dict(code=[], commits=[], notes=[], tools={}),
                f"writer reported unexpected prior reads in served: {body['served']}")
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


def trial(binary, root, pool, mode, i, count, sources, rows, *, initial_checksum,
          start="settled", expected_lines=None, require_counters=True):
    path = note(i)
    src_path = source_note(i % sources)
    file = root / "vaults" / VAULT / path
    src_file = root / "vaults" / VAULT / src_path
    before = file.read_bytes()
    src_bytes = src_file.read_bytes()
    require(before == expected_note_bytes(i, sources),
            f"target note {path} did not match deterministic seeded bytes before trial")
    require(src_bytes == expected_source_bytes(i % sources),
            f"source note {src_path} did not match deterministic seeded bytes before trial")
    old, new = f"parcel{i:06}", f"receipt{i:06}"
    source = f"Dispatch {i % sources}"
    unchanged = other_notes(root, path, count)
    lines_after = (count - sources + 1) if expected_lines is None else expected_lines

    def query(phase, token, data):
        # Both readers issue a request against the same version of the vault.
        barrier = threading.Barrier(2, timeout=TIMEOUT)

        def read(client):
            barrier.wait()
            return search(binary, root, client, token, require_counters=require_counters)

        results = list(pool.map(read, readers))
        phase_index_size = index_bytes(root)
        answers = []
        for body, sample in results:
            check_hit(body, path, token, data, source, "m1" if token == old else "m2")
            if phase:
                rows[phase].append(dict(sample, index_bytes=phase_index_size))
            answers.append(body)
        require(answers[0] == answers[1], f"readers disagree at {phase}")
        return answers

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
        check_start_timing(root, start, stage="before first search")
        mono_start = time.monotonic()
        first_answers = query("first", old, before)
        if start == "immediate":
            # Confirm every vault file stayed unsettled through both readers' initial searches.
            check_start_timing(root, start, stage="after first search", mono_start=mono_start)
        first = first_answers[0]
        repeat_answers = query("repeat", old, before)
        require(repeat_answers[0] == first, "repeat changed the answer")

        obs = dict(category="fact", text=f"{new} issued", provenance="stated",
                   date="2026-12-01", sources=[dict(title=source, at="m2")])
        append_args = dict(vault=VAULT, note=path, expected_checksum=checksum(before),
                           observations=[obs], verbosity="detailed")
        start_day = date.today().isoformat()
        body, sample = call(binary, root, writer, "note_append", append_args,
                            require_counters=require_counters)
        append_index_size = index_bytes(root)
        dates = {start_day, date.today().isoformat()}
        after = file.read_bytes()
        written = check_append(body, path, before, after, new, source, dates, args=append_args)
        write_id = body["write_id"]
        require(re.fullmatch(r"[0-9a-f]{12}\.1", write_id), "expected one write from this session")
        logs = root / "vaults" / VAULT / ".exograph/writes"
        log_matches = list(logs.glob(f"*/{write_id.split('.')[0]}.jsonl"))
        require(len(log_matches) == 1, f"expected one session write log for {write_id}")
        require(json.loads(log_matches[0].read_bytes())["id"] == write_id, "wrong write in log")
        rows["append"].append(dict(sample, index_bytes=append_index_size))

        changed_answers = query("changed", new, after)
        if start == "immediate":
            # Ensure neither wall-clock timestamps nor process-local monotonic wait crossed the
            # settlement threshold before the measured post-append refresh completed.
            check_start_timing(root, start, stage="after changed search", mono_start=mono_start)
        changed = changed_answers[0]
        old_line_id = first["hits"][0]["loc"]["line_id"]
        new_line_id = changed["hits"][0]["loc"]["line_id"]
        require(old_line_id != new_line_id, "observations share a line ID")
        require(new_line_id == body["written"][0]["line_id"],
                "search missed the appended line")
        line = changed["hits"][0]["line"]
        require(line.get("write_id") == write_id and line["author"] == body["author"]
                and line["written"] == written, "search missed the write ID, date or author")
        repeat_changed_answers = query("repeat_changed", new, after)
        require(repeat_changed_answers[0] == changed, "changed answer did not persist")

        original_answers = query(None, old, after)
        prior = first["hits"][0]["line"]
        expected_original_line = dict(prior, loc=dict(prior["loc"], checksum=checksum(after)))
        for idx, answer in enumerate(original_answers):
            require(answer["hits"][0]["line"] == expected_original_line,
                    f"reader {idx + 1} saw append change the original observation")

        # Compare references (links), full note reads (checksums/text/lines) and status
        # across both readers before closing sessions.
        expected_ids = [old_line_id, new_line_id]
        expected_hits = [original_answers[0]["hits"][0], changed["hits"][0]]
        expected_obs_lines = [hit["line"] for hit in expected_hits]
        forbidden_leaks = (
            old, new, write_id, f"Parcel {i}", source,
            f"Bay {i % sources} opened", "The shift ended",
            "alice", "issued", "arrived",
        )
        reader_links = []
        reader_reads = []
        reader_statuses = []
        for idx, client in enumerate(readers):
            lk, _ = links(binary, root, client, path, require_counters=require_counters)
            check_links(lk, path, after, src_path, src_bytes, expected_ids,
                        expected_hits=expected_hits)
            reader_links.append(lk)
            rd, _ = read_note(binary, root, client, path, require_counters=require_counters)
            check_read(rd, path, after, expected_ids, expected_lines=expected_obs_lines)
            reader_reads.append(rd)
            st, _ = status(binary, root, client, require_counters=require_counters)
            check_status(st, count, lines_after, expected_role="reader")
            reader_statuses.append(normalize_status(st))
        require(reader_links[0] == reader_links[1], "readers disagree on references")
        require(reader_reads[0] == reader_reads[1], "readers disagree on note read")
        require(reader_statuses[0] == reader_statuses[1], "readers disagree on status")
        check_access_boundary(binary, root, path, (old, new),
                              expected_role="reader",
                              forbidden_substrings=forbidden_leaks,
                              require_counters=require_counters)

    require(stored_index_checksum(root) == initial_checksum, "stored index changed after initial sync")
    shutil.rmtree(root / "index")
    sample = sync(binary, root, count, lines_after, require_counters=require_counters)
    # Verify the rebuilt vault index artifact exists and measure rebuilt index size
    # right after sync, before post-rebuild verification calls can append runtime files.
    rebuilt_index_size = check_stored_index_artifact(root)
    require(file.read_bytes() == after, "target note changed during rebuild")
    require(other_notes(root, path, count) == unchanged, "another note changed")
    check_other_notes_bytes(root, path, count, sources)
    rebuilt_old, _ = search(binary, root, None, old, require_counters=require_counters)
    rebuilt_new, _ = search(binary, root, None, new, require_counters=require_counters)
    rebuilt_links, _ = links(binary, root, None, path, require_counters=require_counters)
    rebuilt_read, _ = read_note(binary, root, None, path, require_counters=require_counters)
    rebuilt_status, _ = status(binary, root, None, require_counters=require_counters)
    check_status(rebuilt_status, count, lines_after, expected_role="reader")
    rebuilt_status_norm = normalize_status(rebuilt_status)
    for idx in range(2):
        require(original_answers[idx] == rebuilt_old,
                f"reader {idx + 1} disagreed with clean rebuild for {old}")
        require(changed_answers[idx] == rebuilt_new,
                f"reader {idx + 1} disagreed with clean rebuild for {new}")
        require(reader_links[idx] == rebuilt_links,
                f"reader {idx + 1} disagreed with clean rebuild on references")
        require(reader_reads[idx] == rebuilt_read,
                f"reader {idx + 1} disagreed with clean rebuild on note read/checksum")
        require(reader_statuses[idx] == rebuilt_status_norm,
                f"reader {idx + 1} disagreed with clean rebuild on status")
    require(stored_index_checksum(root) == sample["index_checksum"], "stored index changed after rebuild")
    check_access_boundary(binary, root, path, (old, new),
                          forbidden_substrings=forbidden_leaks,
                          require_counters=require_counters)
    rows["rebuild"].append(dict(sample, index_bytes=rebuilt_index_size))


def percentile(values, p):
    return sorted(values)[math.ceil(len(values) * p / 100) - 1]


def summary(samples):
    require(bool(samples), "no samples to summarize")
    ms = [s["ms"] for s in samples]
    row = dict(
        n=len(samples),
        p50_ms=round(percentile(ms, 50), 3),
        p95_ms=round(percentile(ms, 95), 3),
        peak_rss_kib=None,
        index_bytes=max(s["index_bytes"] for s in samples),
    )
    unsupported = {}
    rss_values = [s.get("rss") for s in samples]
    if all(isinstance(v, int) and not isinstance(v, bool) and v > 0 for v in rss_values):
        row["peak_rss_kib"] = max(rss_values)
    else:
        reasons = sorted({
            (s.get("unsupported") or {}).get("peak_rss_kib", "peak_rss_kib counter missing")
            for s in samples if not (isinstance(s.get("rss"), int)
                                     and not isinstance(s.get("rss"), bool)
                                     and s.get("rss") > 0)
        })
        unsupported["peak_rss_kib"] = "; ".join(reasons)

    for key in ("read_calls", "read_bytes"):
        values = [s.get(key) for s in samples]
        if all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in values):
            row[key] = dict(min=min(values), p50=percentile(values, 50), max=max(values))
        else:
            row[key] = None
            reasons = sorted({
                (s.get("unsupported") or {}).get(key, f"{key} counter missing")
                for s in samples if not (isinstance(s.get(key), int)
                                         and not isinstance(s.get(key), bool)
                                         and s.get(key) >= 0)
            })
            unsupported[key] = "; ".join(reasons)
    if unsupported:
        row["unsupported_counters"] = unsupported
    return row


def measure(binary, count, percent, samples, *, start="settled", require_counters=None):
    require(start in STARTS, f"unknown start mode: {start}")
    if require_counters is None:
        require_counters = default_require_counters()
    sources = count * percent // 100
    require(2 * samples <= count - sources, "need one distinct authored note per trial")
    result = dict(notes=count, sources=sources, authored=count - sources, start=start)
    modes = ["persistent", "fresh"]
    rows = {mode: defaultdict(list) for mode in modes}
    with isolated_home(), ThreadPoolExecutor(2) as pool:
        # Use a freshly seeded root for every trial in both settled and immediate regimes so
        # both start from identical edit histories, log counts and author records.
        for pair in range(samples):
            for j, mode in enumerate(modes):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    seed(root, count, percent)
                    if start == "settled":
                        wait_until_settled(root)
                    initial = sync(binary, root, count, count - sources,
                                   require_counters=require_counters)
                    # Verify initial sync itself wrote a non-empty stored vault index artifact
                    # before opening readers (without parsing private stamp bytes).
                    check_stored_index_artifact(root)
                    trial(binary, root, pool, mode, 2 * pair + j, count, sources, rows[mode],
                          initial_checksum=initial["index_checksum"],
                          start=start, expected_lines=count - sources + 1,
                          require_counters=require_counters)
            modes.reverse()
    for mode, phases in rows.items():
        result[mode] = {name: summary(values) for name, values in phases.items()}
    return result


def machine():
    cpu = platform.machine()
    try:
        cpu = next((line.split(":", 1)[1].strip()
                    for line in Path("/proc/cpuinfo").read_text().splitlines()
                    if line.startswith("model name")), cpu)
    except OSError:
        pass
    ram_kib = None
    try:
        ram_kib = int(Path("/proc/meminfo").read_text().split()[1])
    except (OSError, ValueError, IndexError):
        pass
    try:
        logical_cpus = len(os.sched_getaffinity(0))
    except AttributeError:
        logical_cpus = os.cpu_count()
    return dict(cpu=cpu, arch=platform.machine(), logical_cpus=logical_cpus,
                ram_kib=ram_kib, kernel=platform.release())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=BINARY)
    parser.add_argument("--revision", required=True, help="commit used to build the release binary")
    parser.add_argument("--notes", type=int, nargs="+", choices=[20, 1000, 10000, 100000], default=[20])
    parser.add_argument("--source-percent", type=int, choices=[20, 80], default=20)
    parser.add_argument("--samples", type=int, default=1, help="trial pairs per size")
    parser.add_argument("--start", nargs="+", choices=list(STARTS), default=list(STARTS),
                        help="refresh start regimes to run (default: settled immediate)")
    parser.add_argument("--allow-unsupported-counters", action="store_true",
                        help="report unavailable Linux /proc or GNU time counters as null instead of failing")
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("--samples must be positive")
    starts = list(dict.fromkeys(args.start))
    require_counters = False if args.allow_unsupported_counters else default_require_counters()
    report = dict(
        schema_version=SCHEMA_VERSION,
        revision=args.revision,
        binary_sha256=hashlib.sha256(args.binary.read_bytes()).hexdigest(),
        machine=machine(),
        samples=args.samples,
        starts=starts,
        counter_support=counter_support(require_counters),
        cases=[],
    )
    resolved = args.binary.resolve()
    for count in args.notes:
        for start in starts:
            report["cases"].append(
                measure(resolved, count, args.source_percent, args.samples,
                        start=start, require_counters=require_counters)
            )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
