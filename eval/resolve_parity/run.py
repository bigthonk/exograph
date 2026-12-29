"""Offline checks of the note resolver through exograph call and warm MCP sessions."""

import argparse
from dataclasses import replace
from hashlib import sha256
from itertools import chain
import json
from pathlib import Path
import subprocess
import tempfile

from cases import (ARRIVED, BEFORE, BOTH, CHAIN, CHANGED, CONFIG, LATE, PENDING,
                   PUBLIC, TEAM, cases)
from checker import Missing, check_links, check_read, key, require
from warm import warm_samples

SPEC = Path(__file__).resolve().parents[2] / "rattle/rt/crates/exo_notes/specs/Resolve.antt"
DIGEST = "1e2343151091e6e41d0cd10cb67fefae0d636fa879220a8276b3706e57c17e22"
READERS = {"ali": ["org", "person/ali", TEAM], "bo": ["org", "person/bo"]}


def write(root, case):
    (root / "exograph.toml").write_text(CONFIG, encoding="utf-8")
    for note in case.notes:
        path = root / "vaults" / note.vault / note.path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(note.text.encode())


def call(binary, root, reader, note, tool, denied=False):
    args = dict(note=note.path, vault=note.vault, verbosity="detailed")
    if tool == "links":
        args.update(direction="out", depth=1)
    cmd = [binary, "call", "--root", root, "--as", "person:" + reader, tool, json.dumps(args)]
    try:
        proc = subprocess.run(cmd, cwd=root, env={"HOME": str(root), "TMPDIR": str(root)},
                              capture_output=True, stdin=subprocess.DEVNULL, timeout=15)
        reply = json.loads(proc.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise Missing(type(exc).__name__) from None
    if denied:
        error = reply.get("error") if isinstance(reply, dict) else None
        require(proc.returncode == 1 and isinstance(error, dict)
                and error.get("code") == "not_found", "expected not_found")
    else:
        require(proc.returncode == 0, "call failed")
    return reply, proc.stderr


def observe(binary, root, case, reader="ali"):
    issues = []
    answers = {}
    probes = [(n, False) for n in case.notes]
    if reader == "bo":
        # Ask about exactly the same paths in the control without team files.
        probes.extend((n, True) for n in BOTH.notes if n.vault == TEAM)
    for note, denied in probes:
        for tool in ("read", "links"):
            label = f"{note.vault}/{note.path} {tool}"
            try:
                reply, stderr = call(binary, root, reader, note, tool, denied)
                answers[label] = (key(reply), stderr)
                if denied:
                    continue
                if tool == "read":
                    problems = check_read(case, note, reply)
                else:
                    problems = check_links(case, note, reply, READERS[reader])
                issues.extend(f"{label} {problem}" for problem in problems)
            except Missing as exc:
                issues.append(f"{label} no usable result ({exc})")
    return issues, answers


def samples(binary, wrong):
    groups = [(case,) for case in cases()] + [(BEFORE, LATE, CHAIN), (PENDING, ARRIVED, CHANGED)]
    for group in groups:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            for case in group:
                write(root, case)
                if wrong and case.name == "holder":
                    case = replace(case, edges=(("edit", "copy"),))
                yield case.name, observe(binary, root, case)

    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        write(root, PUBLIC)
        control = observe(binary, root, PUBLIC, "bo")
        yield "control", control
        write(root, BOTH)
        yield "vaults", observe(binary, root, BOTH)
        issues, limited = observe(binary, root, PUBLIC, "bo")
        if limited != control[1]:
            issues.append("restricted replies changed when team notes were added")
        yield "limited", (issues, limited)


def run(label, binary, wrong, stale=False):
    observations = {}
    failures = 0
    resolved = binary.resolve()
    all_samples = chain(samples(resolved, wrong), warm_samples(resolved, stale=stale))
    for name, (issues, answers) in all_samples:
        observations[name] = answers
        failures += bool(issues)
        print(label, name, "FAIL" if issues else "PASS")
        for issue in issues:
            print("  ", issue)
    print(f"{label} {len(observations) - failures}/{len(observations)} examples passed")
    return observations, failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True, help="portable Cargo binary")
    parser.add_argument("--native", type=Path, help="native exograph_rt on x86-64 Linux with AVX2")
    parser.add_argument("--wrong-edge", action="store_true", help="expect the wrong holder (must fail)")
    parser.add_argument(
        "--stale-edge",
        action="store_true",
        help="expect the vanished target edge on a warm reader (must fail)",
    )
    args = parser.parse_args()
    for binary in (args.binary, args.native):
        if binary is not None and not binary.is_file():
            parser.error("requested binary missing")
    if args.native and args.native.samefile(args.binary):
        parser.error("native and portable binaries must be distinct")
    if not SPEC.is_file() or sha256(SPEC.read_bytes()).hexdigest() != DIGEST:
        parser.error("Resolve.antt missing or changed, check the clause map and examples")
    print("Examples only. Unobserved: internal indices, full candidate lists, trim laws, invalid UTF-8.")
    portable, failures = run("portable", args.binary, args.wrong_edge, stale=args.stale_edge)
    if args.native:
        native, bad = run("native", args.native, args.wrong_edge, stale=args.stale_edge)
        failures += bad
        for name in sorted(portable.keys() | native.keys()):
            p_calls = portable.get(name, {})
            n_calls = native.get(name, {})
            for label in sorted(p_calls.keys() | n_calls.keys()):
                if p_calls.get(label) == n_calls.get(label):
                    continue
                failures += 1
                print("DIFFER", name, label, "portable and native replies")
    else:
        print("Native comparison SKIPPED (no --native)")
    print("FAIL" if failures else "PASS")
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
