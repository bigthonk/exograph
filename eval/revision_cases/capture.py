#!/usr/bin/env python3
"""Check the capture portion of hall-before-v1 against the real portable service."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
from statistics import median
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import probe  # noqa: E402
from evidence_scope.run import HttpSession  # noqa: E402

sys.path.insert(0, str(HERE.parent / "resolve_parity"))
from warm import HttpServer  # noqa: E402

POLICY = "revision-cases.json"
STORE = ".revision-cases"


@contextmanager
def hosted(binary, root, writer):
    token = HttpServer.issue_token(binary, root, os.environ, writer)
    server = HttpServer(binary, root, os.environ, token)
    try:
        client = HttpSession(server.address, token)
        client.handshake()
        yield client
    finally:
        server.close()
        assert all(token.encode() not in p.read_bytes() for p in (root / STORE).glob("*"))


def batches(root):
    store = root / STORE
    assert store.is_dir(), "missing durable pre-change boundary"
    assert store.stat().st_mode & 0o077 == 0
    assert all(p.stat().st_mode & 0o077 == 0 for p in store.iterdir())
    head = json.loads((store / "head.json").read_bytes())
    result = []
    for pin in head["pins"]:
        path = store / pin["id"]
        assert path.stat().st_mode & 0o077 == 0
        raw = path.read_bytes()
        assert sha256(raw).hexdigest() == pin["id"]
        for hidden in (b"garage", b"Parking", b"The hall seats", b"credential", b"lentil",
                       b"private bracket prose", b"private vault text"):
            assert hidden not in raw
        batch = json.loads(raw)
        assert batch["version"] == 1 and batch["scope"] == "org" and batch["project"] == "fair"
        result.append(batch)
    return result


def check_hall(pair, revisions):
    first, second = pair
    assert [b["commit"] for b in pair] == [6, 7]
    assert [b["before"]["through"] for b in pair] == [5, 6]
    assert first["recorded_at"] <= second["recorded_at"]
    assert first["events"][0]["event"] != second["events"][0]["event"]
    for batch, name in zip(pair, ("hall", "seats")):
        event, = batch["events"]
        for key, number in (("prior", "1"), ("revision", "2")):
            line = event[key]
            assert (line["line_id"], line["checksum"]) == revisions[name + "-" + number]
            assert line["to"] is None
    new = first["events"][0]["revision"]
    assert (new["observed"], new["from"]) == ("2026-06-03", "2026-06-02")
    assert all(b["before"]["complete"] for b in pair)
    before = first["before"]
    notes = before["notes"]
    lines = {notes[o["note"]]["path"]: o for o in before["lines"]}
    assert len(lines) == len(before["lines"]) == 5
    orders = {w["write"]: w["order"] for w in before["writes"]}
    for order, (name, path) in enumerate(zip(("hall", "seats", "tickets", "lunch", "music"),
                                             ("capacity", "seating", "tickets", "lunch", "music")), 1):
        line = lines[path + ".md"]
        assert orders[line["write"]] == order
        assert (line["line_id"], notes[line["note"]]["checksum"]) == revisions[name + "-1"]
        assert line["category"] == ("fact" if order == 1 else "decision")
        assert line["observed"] == line["from"] == "2026-06-01" and line["to"] is None
    assert sorted((notes[r["note"]]["path"], notes[r["to_note"]]["path"])
                  for r in before["relations"] if r["kind"] == "mentions") == [
        ("seating.md", "capacity.md"), ("tickets.md", "seating.md")]
    assert sum(r["kind"] == "src" for r in before["relations"]) == 5
    assert before["served"] == [dict(write=lines["lunch.md"]["write"], path="capacity.md",
                                     checksum=revisions["hall-1"][1])]
    later = second["before"]
    assert any(n["checksum"] == revisions["hall-2"][1] for n in later["notes"])
    assert any(o["line_id"] == revisions["hall-1"][0] and o["to"] == "2026-06-02"
               for o in later["lines"])


def correction(revisions, count=1):
    prior, checksum = revisions["hall-2"]
    obs = dict(category="supersedes", provenance="stated", sources=[{"title": "Plan"}],
               text=f"Revise [[Capacity#^{prior}]] and [[Capacity#^{prior}]].")
    return dict(vault="org", note="capacity.md", expected_checksum=checksum, observations=[obs] * count)


def race(binary, root, revisions):
    request = correction(revisions, 2)
    with hosted(binary, root, "alex") as http, probe.client(binary, root, "bea") as stdio:
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda c: c.call("note_append", request), [http, stdio]))
        success, = [body for ok, body, _ in results if ok]
        failure, = [body for ok, body, _ in results if not ok]
        assert failure["error"]["code"] == "stale_checksum"
        ok, body, _ = http.call("note_append", request)
        assert not ok and body["error"]["code"] == "stale_checksum"
        assert not http.call("note_append", dict(request, vault="team/garage"))[0]
        batch = batches(root)
        assert len(batch) == 3
        last = batch[-1]
        assert last["write"] == success["write_id"]
        assert last["before"]["through"] == 7 and last["commit"] == 8
        assert len({e["event"] for e in last["events"]}) == 2
        assert [e["revision"]["line"] for e in last["events"]] == [w["line"] for w in success["written"]]
        line_id = success["written"][0]["line_id"]
        assert all(o["line_id"] != line_id for o in last["before"]["lines"])
        # A pointer to identical lines replaces each occurrence.
        request = correction({"hall-2": (line_id, success["checksum"])})
        result = probe.call(http, "note_append", **request)
        assert len(batches(root)[-1]["events"]) == 2
        request = correction({"hall-2": ("000000000000", result["checksum"])})
        unresolved = probe.call(stdio, "note_append", **request)
        assert unresolved["unresolved"] and len(batches(root)) == 4
        assert "unresolved" in (root / STORE / "gap").read_text()
        return unresolved["checksum"]


def other_vault(binary, root):
    store = root / STORE
    expected = {p.name: p.read_bytes() for p in store.iterdir()}
    with probe.client(binary, root, "alex") as writer:
        obs = dict(category="fact", text="private vault text", provenance="stated",
                   unsourced="fixture")
        first = probe.call(writer, "note_append", note="personal.md", title="Personal",
                           observations=[obs])
        prior = first["written"][0]["line_id"]
        obs.update(category="supersedes", text=f"Replace [[Personal#^{prior}]].")
        second = probe.call(writer, "note_append", note="personal.md",
                            expected_checksum=first["checksum"], observations=[obs])
        assert second["vault"] == "person/alex" and not second.get("unresolved")
    assert {p.name: p.read_bytes() for p in store.iterdir()} == expected


def replay(binary, root, enabled):
    case = probe.load_case()
    probe.seed(root, case)
    if enabled:
        (root / POLICY).write_text(json.dumps(dict(project="fair", scope="org", retention_seconds=3600)))
    probe.sync(binary, root)
    revisions = {}
    for row in case["before"]:
        with probe.client(binary, root, "alex") as writer:
            probe.append(writer, "org", row, revisions)
    # No reader between the two commits, nor any dependency on one process.
    with probe.client(binary, root, "alex") as writer, hosted(binary, root, "alex") as http:
        probe.append(writer, "org", case["correction"], revisions)
        probe.append(http, "org", case["later"], revisions)
    if not enabled:
        assert not (root / STORE).exists()
        return revisions
    assert not (root / STORE / "gap").exists()
    pair = batches(root)
    check_hall(pair, revisions)
    shutil.rmtree(root / "index")
    probe.sync(binary, root)
    assert batches(root) == pair
    probe.check_twin(binary, root, case)
    return revisions


def new_note(binary, root, revisions, prior_checksum):
    # A newly created file sorts before the target. The two snapshot-local
    # note indices must not be confused when resolving the legacy spelling.
    request = correction(revisions)
    del request["expected_checksum"]
    request.update(note="announcement.md", title="Announcement")
    request["observations"][0]["category"] = "superseded"
    with probe.client(binary, root, "alex") as writer:
        receipt = probe.call(writer, "note_append", **request)
    batch, = batches(root)
    event, = batch["events"]
    assert event["prior"]["path"] == "capacity.md"
    assert event["prior"]["checksum"] == prior_checksum
    assert event["revision"]["checksum"] == receipt["checksum"]
    assert all(n["path"] != "announcement.md" for n in batch["before"]["notes"])
    with probe.client(binary, root, "alex") as writer:
        probe.call(writer, "note_append", vault="org", note="announcement.md",
                   expected_checksum=receipt["checksum"],
                   relations=[dict(type="supersedes", target="Capacity")])
    assert "without a line target" in (root / STORE / "gap").read_text()
    assert batches(root) == [batch]


def maintenance(binary, root, reason):
    run = subprocess.run([binary, "sync", "--root", root, "--no-fetch"],
                         capture_output=True, check=True, timeout=60)
    assert b"revision case gap: " + reason in run.stderr


def recovery(binary, root, revisions):
    # Recreate the on-disk cuts just before and just after the atomic rename.
    # The very same write log entry exists in both.
    store = root / STORE
    head = store / "head.json"
    pending = store / "next.json"
    note = root / "vaults/org/capacity.md"
    before, old = head.read_bytes(), note.read_bytes()
    request = correction(revisions)
    with probe.client(binary, root, "alex") as writer:
        receipt = probe.call(writer, "note_append", **request)
    after, landed = head.read_bytes(), batches(root)
    assert len(landed) == 3 and landed[-1]["write"] == receipt["write_id"]
    pin = store / json.loads(after)["pins"][-1]["id"]
    raw = pin.read_bytes()

    def stage():
        pending.write_bytes(after)
        pending.chmod(0o600)

    for _ in range(2):
        stage()
        head.write_bytes(before)
        probe.sync(binary, root)
        assert batches(root) == landed and not pending.exists()
    stage()
    head.write_bytes(before)
    note.write_bytes(old)
    maintenance(binary, root, b"interrupted")
    assert batches(root) == landed[:2] and not pin.exists() and not pending.exists()
    with probe.client(binary, root, "alex") as writer:
        retry = probe.call(writer, "note_append", **request)
    assert retry["checksum"] == receipt["checksum"] and retry["write_id"] != receipt["write_id"]
    last = batches(root)[-1]
    assert last["write"] == retry["write_id"] and last["before"]["through"] == 7
    assert last["commit"] == 9
    assert last["events"][0]["event"] != landed[-1]["events"][0]["event"]
    # Stale journal for write 8, same final bytes as write 9. Only the
    # logged identity distinguishes them. Restore even the old pin.
    pin.write_bytes(raw)
    pin.chmod(0o600)
    stage()
    maintenance(binary, root, b"interrupted")
    assert batches(root) == landed[:2] + [last] and not pin.exists()
    # A lost pin stays missing. Neither a rebuild nor the newer note fills it in.
    (store / json.loads(head.read_bytes())["pins"][0]["id"]).unlink()
    maintenance(binary, root, b"missing")
    assert batches(root) == [landed[1], last]
    (root / POLICY).write_text(json.dumps(dict(project="fair", scope="org", retention_seconds=1)))
    time.sleep(1.05)
    probe.sync(binary, root)
    assert not batches(root) and set(store.iterdir()) == {head, store / "format", store / "gap"}
    # A storage fault must not fail a committed write or follow the link.
    away = root / "private"
    store.rename(away)
    store.symlink_to(away, target_is_directory=True)
    with hosted(binary, root, "alex") as writer:
        latest = {"hall-2": (retry["written"][0]["line_id"], retry["checksum"])}
        assert probe.call(writer, "note_append", **correction(latest))["written"]
    assert set(away.iterdir()) == {away / "head.json", away / "format", away / "gap"}
    log = (root.parent / "http-server.log").read_text()
    assert "write capture failed: revision case gap: private storage" in log


def entry_caps(binary, root, revisions):
    vault = root / "vaults/org"
    pair = batches(root)
    gap = root / STORE / "gap"
    # Non-notes still cost traversal work, independently of the byte caps.
    with tempfile.TemporaryDirectory(dir=vault / "sources") as work:
        for i in range(4097):
            (Path(work) / str(i)).touch()
        maintenance(binary, root, b"capture limit")
        assert "limit" in gap.read_text() and batches(root) == pair
    writes = vault / ".exograph/writes"
    with tempfile.TemporaryDirectory(dir=writes) as work:
        for i in range(8193):
            (Path(work) / str(i)).touch()
        # Set a different diagnostic so this must be a fresh report.
        config = (root / POLICY).read_bytes()
        (root / POLICY).write_text("")
        maintenance(binary, root, b"invalid")
        (root / POLICY).write_bytes(config)
        assert "invalid" in gap.read_text()
        with probe.client(binary, root, "alex") as writer:
            result = probe.call(writer, "note_append", **correction(revisions))
        assert "limit" in gap.read_text() and batches(root) == pair
    # An ambiguous journal id must neither poison further capture nor
    # lend its evidence to the wrong write.
    log = next(writes.glob("*/*.jsonl"))
    entry = json.loads(log.read_bytes().splitlines()[0])
    shutil.copyfile(log, log.parent / "duplicate.jsonl")
    revisions["hall-2"] = result["written"][0]["line_id"], result["checksum"]
    with probe.client(binary, root, "alex") as writer:
        result = probe.call(writer, "note_append", **correction(revisions))
    captured = batches(root)
    assert captured[:2] == pair and len(captured) == 3
    assert captured[-1]["write"] == result["write_id"]
    before = captured[-1]["before"]
    assert not before["complete"] and "missing" in gap.read_text()
    assert all(w["write"] != entry["id"] for w in before["writes"])


def permissions(binary, root, revisions):
    store = root / STORE
    vault = root / "vaults/org"
    pair = batches(root)
    with (root / ".lock").open("r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        maintenance(binary, root, b"maintenance skipped")
    if os.geteuid() == 0:
        return
    note = vault / "music.md"
    mode = note.stat().st_mode
    try:
        note.chmod(0)
        maintenance(binary, root, b"vault scan failed")
        assert "vault scan failed" in (store / "gap").read_text()
    finally:
        note.chmod(mode)
    # The journal and store stay writable, the note directory does not.
    # Confirm a real staged failure and that recovery cannot publish it.
    mode = vault.stat().st_mode
    old = (vault / "capacity.md").read_bytes()
    logs = vault / ".exograph/writes"
    size = sum(p.stat().st_size for p in logs.glob("*/*.jsonl"))
    try:
        vault.chmod(0o500)
        with probe.client(binary, root, "alex") as writer:
            ok, failure, _ = writer.call("note_append", correction(revisions))
            assert not ok and failure["error"]["code"] == "internal"
    finally:
        vault.chmod(mode)
    assert sum(p.stat().st_size for p in logs.glob("*/*.jsonl")) > size
    assert (vault / "capacity.md").read_bytes() == old
    probe.sync(binary, root)
    assert "interrupted" in (store / "gap").read_text()
    assert not (store / "next.json").exists() and batches(root) == pair


def gaps(binary, root, revisions):
    store = root / STORE
    policy = root / POLICY
    config = policy.read_bytes()
    vault = root / "vaults/org"
    pair = batches(root)
    permissions(binary, root, revisions)
    policy.write_text("")
    maintenance(binary, root, b"invalid")
    policy.write_bytes(config + b" " * 4096)
    maintenance(binary, root, b"invalid")
    policy.unlink()
    policy.symlink_to("exograph.toml")
    maintenance(binary, root, b"invalid")
    policy.unlink()
    policy.write_bytes(config)
    (vault / "ignored.md").symlink_to("capacity.md")
    (vault / "invalid\\name.md").write_text("- [decision] excluded\n")
    (vault / "sources/import.md").write_text("# Import\n")
    (vault / "hand.md").write_text("# Hand\n\n## Observations\n\n- [private bracket prose] detail\n")
    maintenance(binary, root, b"external")
    assert batches(root) == pair
    # Crossing a scan limit can withhold a new case, never the write or
    # unrelated stored cases. Expiry still runs even while over quota.
    oversized = vault / "sources/large.md"
    with oversized.open("wb") as f:
        f.truncate((8 << 20) + 1)
    with probe.client(binary, root, "alex") as writer:
        result = probe.call(writer, "note_append", **correction(revisions))
    maintenance(binary, root, b"capture limit")
    assert "limit" in (store / "gap").read_text() and batches(root) == pair
    oversized.unlink()
    maintenance(binary, root, b"external")
    assert batches(root) == pair
    # One torn fragment cannot disable all later capture.
    writes = vault / ".exograph/writes"
    (next(writes.glob("*/*.jsonl")).parent / "torn.jsonl").write_bytes(b'{"torn"')
    revisions["hall-2"] = result["written"][0]["line_id"], result["checksum"]
    with probe.client(binary, root, "alex") as writer:
        result = probe.call(writer, "note_append", **correction(revisions))
    captured = batches(root)
    assert len(captured) == 3 and captured[:2] == pair
    assert not captured[-1]["before"]["complete"] and captured[-1]["write"] == result["write_id"]
    before = captured[-1]["before"]
    hand, = [o for o in before["lines"] if before["notes"][o["note"]]["path"] == "hand.md"]
    assert hand["category"] is None
    assert not any("invalid" in n["path"] for n in before["notes"])
    assert "missing" in (store / "gap").read_text()
    revisions["hall-2"] = result["written"][0]["line_id"], result["checksum"]
    with (writes / "large").open("wb") as f:
        f.truncate((16 << 20) + 1)
    with probe.client(binary, root, "alex") as writer:
        assert probe.call(writer, "note_append", **correction(revisions))["written"]
    assert "limit" in (store / "gap").read_text() and batches(root) == captured
    policy.write_text(json.dumps(dict(project="fair", scope="org", retention_seconds=1)))
    with oversized.open("wb") as f:
        f.truncate((8 << 20) + 1)
    time.sleep(1.05)
    maintenance(binary, root, b"capture limit")
    assert not batches(root) and not any(len(p.name) == 64 for p in store.iterdir())


def journal_limits(binary, root):
    store = root / STORE
    vault = root / "vaults/org/.exograph"
    pad = vault / "writes/pad"
    pad.mkdir()
    fill = pad / "bytes"
    fill.touch()
    entries = [p for folder in ("authors", "writes") for p in (vault / folder).rglob("*")]
    for i in range(8192 - len(entries)):
        (pad / str(i)).touch()
    slack = (16 << 20) - sum(p.stat().st_size for p in entries if p.is_file())
    head = store / "head.json"
    pending = store / "next.json"
    original = batches(root)
    shutil.copy(head, pending)
    with fill.open("wb") as f:
        f.truncate(slack + 1)
    maintenance(binary, root, b"capture limit")
    assert pending.exists()
    with fill.open("wb") as f:
        f.truncate(slack)
    # Exactly 8192 entries and 16 MiB. The pending commit can be verified.
    probe.sync(binary, root)
    assert not pending.exists() and batches(root) == original
    shutil.copy(head, pending)
    (pad / "extra").touch()
    maintenance(binary, root, b"capture limit")
    assert pending.exists()
    (root / POLICY).write_text(json.dumps(dict(project="fair", scope="org", retention_seconds=1)))
    time.sleep(1.05)
    maintenance(binary, root, b"capture limit")
    assert not pending.exists() and not batches(root)


def large_cases(binary, root, revisions):
    # Exercise the larger store limits separately from the fast Cargo test.
    vault = root / "vaults/org"
    store = root / STORE
    crowd = vault / "crowd.md"
    source = (vault / "capacity.md").read_text()
    prior, = [line for line in source.splitlines() if line.startswith("- [supersedes]")]
    for count in (4097, 80000, 100001, 48000):
        # One pointer would produce too many events. Then a single event
        # with a large graph exceeds the batch limit. Finally fill the store.
        line = prior if count == 4097 else "- [decision] vote"
        if count == 100001:
            line = "plain"
        crowd.write_text("---\ntitle: Crowd\n---\n" + (line + "\n") * count)
        maintenance(binary, root, b"external")
        base = len(batches(root))
        with probe.client(binary, root, "alex") as writer:
            for _ in range(10):
                request = correction(revisions)
                if count == 4097:
                    request["observations"][0]["text"] = f"Revise [[Crowd#^{revisions['hall-2'][0]}]]."
                ok, result, seconds = writer.call("note_append", request)
                assert ok and not result.get("unresolved")
                revisions["hall-2"] = result["written"][0]["line_id"], result["checksum"]
                if "limit" in (store / "gap").read_text():
                    break
        assert "limit" in (store / "gap").read_text()
        pins = json.loads((store / "head.json").read_bytes())["pins"]
        total = sum(p["bytes"] for p in pins)
        assert total <= 32 << 20 and all(p["bytes"] <= 8 << 20 for p in pins)
        if count == 48000:
            assert len(pins) > base and total + pins[-1]["bytes"] > 32 << 20
        else:
            assert len(pins) == base
        start = time.monotonic()
        probe.sync(binary, root)
        elapsed = (time.monotonic() - start) * 1000
        assert json.loads((store / "head.json").read_bytes())["pins"] == pins
        print(f"lines={count} pins={len(pins)} retained={total} bytes "
              f"last correction={seconds * 1000:.2f} ms sync={elapsed:.2f} ms")


def measure(binary, root, revisions, enabled, count):
    times = []
    with probe.client(binary, root, "alex") as writer:
        for _ in range(count):
            ok, result, seconds = writer.call("note_append", correction(revisions))
            assert ok and not result.get("unresolved")
            revisions["hall-2"] = result["written"][0]["line_id"], result["checksum"]
            times.append(seconds * 1000)
    size = sum(p.stat().st_size for p in (root / STORE).glob("*"))
    if enabled:
        assert len(batches(root)) == count + 2
    else:
        assert size == 0
    if count == 126:
        with probe.client(binary, root, "alex") as writer:
            result = probe.call(writer, "note_append", **correction(revisions))
            revisions["hall-2"] = result["written"][0]["line_id"], result["checksum"]
        if enabled:
            assert len(batches(root)) == 128 and "limit" in (root / STORE / "gap").read_text()
    ordinary = []
    with probe.client(binary, root, "alex") as writer:
        for _ in range(count):
            request = correction(revisions)
            request["observations"][0].update(category="fact", text="The fair starts at noon.")
            ok, result, seconds = writer.call("note_append", request)
            assert ok
            revisions["hall-2"] = result["written"][0]["line_id"], result["checksum"]
            ordinary.append(seconds * 1000)
    syncs = []
    for _ in range(5):
        start = time.monotonic()
        probe.sync(binary, root)
        syncs.append((time.monotonic() - start) * 1000)
    print(f"capture={enabled} n={count} median={median(times):.2f} ms max={max(times):.2f} ms "
          f"retained={size} bytes after {count + 2} corrections "
          f"ordinary median={median(ordinary):.2f} ms max={max(ordinary):.2f} ms "
          f"sync median={median(syncs):.2f} ms")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--measure", type=int)
    options.add_argument("--limits", action="store_true")
    args = parser.parse_args()
    if args.measure is not None and not 1 <= args.measure <= 126:
        parser.error("--measure must be between 1 and 126")
    binary = args.binary.resolve()
    with tempfile.TemporaryDirectory() as work:
        path = os.environ["PATH"]
        # Keep the server stamp date stable through the identical-byte retry.
        zone = "UTC12" if time.gmtime().tm_hour >= 22 else "UTC"
        os.environ.clear()
        os.environ.update(HOME=work, PATH=path, TZ=zone, GIT_CONFIG_NOSYSTEM="1",
                          GIT_CONFIG_GLOBAL=os.devnull, GIT_AUTHOR_NAME="Test",
                          GIT_AUTHOR_EMAIL="test@example.test", GIT_COMMITTER_NAME="Test",
                          GIT_COMMITTER_EMAIL="test@example.test")
        for enabled in (False, True):
            root = Path(work) / str(enabled)
            revisions = replay(binary, root, enabled)
            if not enabled:
                baseline = revisions.copy()
            else:
                assert revisions == baseline
                other_vault(binary, root)
            if args.limits:
                if enabled:
                    large_cases(binary, root, revisions)
                    journal = Path(work) / "journal"
                    replay(binary, journal, True)
                    journal_limits(binary, journal)
            elif args.measure:
                measure(binary, root, revisions, enabled, args.measure)
            elif enabled:
                prior_checksum = race(binary, root, revisions)
                (root / "vaults/org/music.md").unlink()
                maintenance(binary, root, b"external")
                assert not batches(root)
                new_note(binary, root, revisions, prior_checksum)
                (root / POLICY).unlink()
                probe.sync(binary, root)
                assert list((root / STORE).iterdir()) == [root / STORE / "format"]
                other = Path(work) / "restart"
                recovery(binary, other, replay(binary, other, True))
                limited = Path(work) / "limits"
                gaps(binary, limited, replay(binary, limited, True))
                entries = Path(work) / "entries"
                entry_caps(binary, entries, replay(binary, entries, True))
    print("PASS hall-before-v1 capture")


if __name__ == "__main__":
    main()
