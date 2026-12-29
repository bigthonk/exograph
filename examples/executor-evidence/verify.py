"""Verify a trusted Factory note measurement offline, without dispatching work."""

import argparse
from datetime import date
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import sys


LIMIT = 32768
# The public #958 request, independently of any supplied result or executor.
REQUEST = {
    "version": 1,
    "id": "explore-c6594bc137e06ed4cb49ab5a83be90ce1f51b145e3d30bc32a025f676123adfb",
    "question": "Save one decision, drop its acknowledgement and retry the same write once. "
                "Are there two durable copies?",
    "decision_refs": [],
    "evidence_refs": ["a1", "b1", "c1"],
    "hypotheses": ["The retry saves the same decision twice.",
                   "Only the display duplicates it. Storage contains one decision."],
    "test_id": "retry_after_ack_loss",
    "outcome_rules": {"duplicate_save": "supported", "single_save": "refuted"},
    "max_attempts": 1,
}
SOURCES = [{"ref": ref, "project": project, "revision": "r1"}
           for ref, project in zip(REQUEST["evidence_refs"], ("Quill", "Atlas", "Loft"))]
BUDGET = dict(attempt_seconds=60, total_seconds=360, attempt_tokens=2, total_tokens=2,
              spend_cents=0)
TARGET = dict(vault="org", note="retry.md")
PROFILES = {
    "retry": ("exograph-0.2.0-refresh-v1", "refresh_checksum_then_retry_once"),
    "read_first": ("exograph-0.2.0-read-first-v1", "read_before_retry"),
}
LIMITATION = "Synthetic local note and discarded reply only."


def scope_of(fixture):
    revision, policy = PROFILES[fixture]
    return dict(operation="note_append", implementation_revision=revision,
                retry_policy=policy, durability_boundary="physical_note_after_rebuild")


def protocol(scope):
    """The four labels the handoff reader compares, under its names for them."""
    return dict(operation=scope["operation"], retry_policy=scope["retry_policy"],
                measurement_point=scope["durability_boundary"],
                revision=scope["implementation_revision"])


# The question put to the reader: the blind retry of the public request.
# A finding applies only when its verified scope has the same four labels.
ACTION = protocol(scope_of("retry"))


def require(condition):
    if not condition:
        raise ValueError("unverified evidence")


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def decode(data):
    require(isinstance(data, bytes) and len(data) <= LIMIT)
    value = json.loads(data.decode("utf-8"), object_pairs_hook=unique,
                       parse_constant=lambda _: require(False))
    require(isinstance(value, dict))
    return value


def canonical(value):
    # Also distinguish true and 1.0 from 1 in counts, versions and limits.
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def checksum(data):
    return "sha256:" + sha256(data).hexdigest()


def local_bytes(path):
    """Only an owner-selected file. Never turn a result reference into a path."""
    path = Path(path).absolute()
    require(path.resolve(strict=True) == path)
    parent = path.parent.stat()
    require(parent.st_uid == os.geteuid() and not parent.st_mode & 0o077)
    require(stat.S_ISREG(path.lstat().st_mode))
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                and info.st_nlink == 1 and not info.st_mode & 0o077 and info.st_size <= LIMIT)
        data = stream.read(LIMIT + 1)
        require(len(data) == info.st_size)
        return data


def journal(seed, writes, submitted):
    """Reconstruct the only allowed note and its successive prefix checksums."""
    require(isinstance(writes, list) and 1 <= len(writes) <= (2 if submitted else 1))
    stamp = re.search(r"\(by:tester@([0-9a-f]{8}) ([0-9]{4}-[0-9]{2}-[0-9]{2})\)", seed["line"])
    require(stamp)
    author, created = stamp.groups()
    header = ("---\ntitle: Retry\ntype: note\nderived: true\nauthor: tester\n"
              f"created: {created}\n---\n# Retry\n\n## Observations\n\n")
    note = header
    previous = None
    ids = []
    for index, row in enumerate([seed, *writes]):
        text = "Start the trial" if index == 0 else REQUEST["id"]
        line = row["line"]
        day = date.fromisoformat(line[-11:-1]).isoformat()
        require(line == f"- [decision] {text} #stated (by:tester@{author} {day}) "
                        f"(unsourced - owner fiat, Synthetic fixture) ({day})")
        key = row["write_id"]
        require(re.fullmatch(r"[0-9a-f]{12}\.[1-9][0-9]*", key) and key not in ids)
        ids.append(key)
        note += line + "\n"
        after = checksum(note.encode())
        expected = dict(write_id=key, line=line, before=previous, after=after,
                        number=note.count("\n"))
        # Contract 4.4. Identical lines can have the same line ID.
        line_id = sha256(line[2:].encode()).hexdigest()[:12]
        if index == 0:
            expected["line_id"] = line_id
        require(canonical(row) == canonical(expected))
        previous = after
    return header, previous, line_id, ids[1:]


def result(attempt, ref, observation):
    return dict(version=1, request_id=REQUEST["id"], attempt_id=attempt, result_refs=[ref],
                outcome=REQUEST["outcome_rules"][observation], limitations=[LIMITATION])


def measured(report, fixture, scope):
    """Factory #275 embeds the journal and omits the fixed header and v1 IDs."""
    if set(report) == {"retry", "read_first", "file"}:
        report = report[fixture]
    evidence = report["evidence"]
    seed, writes = evidence["seed"], evidence["writes"]
    submitted = fixture == "retry"
    _, rebuilt, line_id, ids = journal(seed, writes, submitted)
    expected = dict(TARGET, seed=seed, writes=writes, rebuilt_checksum=rebuilt,
                    retry="submitted" if submitted else "already_present")
    if submitted:
        expected["retry_line_id"] = line_id
    observation = "duplicate_save" if len(ids) == 2 else "single_save"
    row = dict(request_id=REQUEST["id"], executor_id=scope["implementation_revision"],
               scope=scope, sources=SOURCES, max_attempts=1, budget=BUDGET, evidence=expected,
               status="measured", copies=len(ids), observation=observation)
    require(canonical(report) == canonical(row))
    # Local citation handles, not new dispatch or reservation IDs.
    return ids[0], checksum(canonical(row)), observation, ids


def exported(receipt, path, scope):
    """Factory #399 preserves the #275 retry in a separately resolved file."""
    row = receipt["result"]
    attempt = row["attempt_id"]
    ref, = row["result_refs"]
    require(attempt != ref and all(re.fullmatch("[0-9a-f]{32}", key) for key in (attempt, ref)))
    require(re.fullmatch("sha256:[0-9a-f]{64}", receipt["digest"]))
    require(receipt["status"] == "exported" and row["request_id"] == REQUEST["id"])
    data = local_bytes(path)
    require(receipt["digest"] == checksum(data))
    bundle = decode(data)
    before = bundle["before_retry"]
    extra = bundle["retry"]["additional_writes"]
    require(isinstance(extra, list))
    seed, first = before["seed"], before["first"]
    header, rebuilt, line_id, ids = journal(seed, [first, *extra], True)
    expected = dict(request=REQUEST, attempt_id=attempt, result_ref=ref, scope=scope,
                    sources=SOURCES, budget=BUDGET, target=TARGET,
                    before_retry=dict(seed=seed, first=first),
                    retry=dict(action="submitted", line_id=line_id, additional_writes=extra),
                    rebuild=dict(header=header, checksum=rebuilt))
    require(canonical(bundle) == canonical(expected))
    observation = "duplicate_save" if len(ids) == 2 else "single_save"
    require(canonical(receipt) == canonical(dict(status="exported", digest=checksum(data),
                                                result=result(attempt, ref, observation))))
    return attempt, ref, observation, ids


def verify(data, *, fixture, trusted=False, evidence=None):
    """The caller must establish trust, current access and fixture selection independently."""
    try:
        require(trusted is True)
        scope = scope_of(fixture)
        report = decode(data)
        if evidence is None:
            attempt, ref, observation, ids = measured(report, fixture, scope)
        else:
            require(fixture == "retry")
            attempt, ref, observation, ids = exported(report, evidence, scope)
    except (KeyError, TypeError, ValueError, OSError, RuntimeError):
        return dict(status="unknown", view=dict(complete=False, findings=[]))

    # Exactly one first decision, then the verified journal excluding setup.
    # The rebuilt checksum matches precisely the same note.
    source = dict(request_id=REQUEST["id"], attempt_id=attempt, result_ref=ref,
                  counts=[1, len(ids), len(ids)], limitations=[LIMITATION], scope=scope,
                  target=TARGET.copy(), write_ids=ids)
    if fixture == "read_first":
        source["limitations"].append("The original decision was found. No retry was submitted.")
        return dict(status="control", source=source,
                    view=dict(complete=True, action=dict(ACTION), findings=[]))
    finding = dict(current=True, failed=False, source=source, protocol=protocol(scope))
    return dict(status="verified", source=source, result=result(attempt, ref, observation),
                view=dict(complete=True, action=dict(ACTION), findings=[finding]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--trust-result", action="store_true", help="authorize this private stdin")
    parser.add_argument("--fixture", required=True, choices=PROFILES)
    parser.add_argument("--evidence", type=Path, help="locally resolved Factory export file")
    args = parser.parse_args()
    data = sys.stdin.buffer.read(LIMIT + 1) if args.trust_result else b""
    checked = verify(data, fixture=args.fixture, trusted=args.trust_result, evidence=args.evidence)
    print(json.dumps(checked))
    sys.exit(1 if checked["status"] == "unknown" else 0)
