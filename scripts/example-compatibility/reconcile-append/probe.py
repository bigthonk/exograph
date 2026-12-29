"""Check installed support for local lost-append recovery on synthetic data."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import check

COMMAND = "reconcile-append"


def exercise(binary):
    # Cargo dispatches this separately from the shared top-level help.
    step = COMMAND + " --help"
    with tempfile.TemporaryDirectory() as tmp:
        code, text = check.run([binary, COMMAND, "--help"], Path(tmp).resolve(), binary,
                               step, check.PROBE_SECONDS, isolated=True)
    if code and 'exograph: unknown command "reconcile-append"' in text.splitlines():
        raise check.Stop("unavailable_command", COMMAND)
    if code or not re.search(r"^exograph reconcile-append capture\|check FILE\b", text, re.M):
        raise check.Stop("incompatible_response", step)

    fixture = HERE / "fixture.py"
    if not fixture.is_file() or fixture.is_symlink():
        raise check.Stop("missing_prerequisite", "fixture")
    with tempfile.TemporaryDirectory() as tmp:
        code, text = check.run([sys.executable, "-IB", fixture, binary],
                               Path(tmp).resolve(), binary, "fixture", 60, isolated=True)
    step = text.strip()
    if code == 0 and step == "PASS":
        return
    if code == 1 and step in ("init", "seed", "append", "read"):
        raise check.Stop("missing_prerequisite", step)
    if code == 1 and step in ("capture", "private baseline", "capture changed files",
                              "observation", "read changed files",
                              "unchanged", "matched", "missing baseline", "check changed files"):
        raise check.Stop("incompatible_response", step)
    if code == 2 and step in ("capture", "unchanged", "matched", "output limit"):
        raise check.Stop("inconclusive", step)
    raise check.Stop("inconclusive", "fixture")


def probe(path):
    digest = version = None
    row = dict(workflow=COMMAND, status="pass")
    try:
        binary = path.resolve()
        if not binary.is_file() or not os.access(binary, os.X_OK):
            raise check.Stop("missing_prerequisite", "binary")
        with binary.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        try:
            reported = check.probe(binary, "--version", isolated=True)
            if match := re.fullmatch(r"exograph ([0-9]+\.[0-9]+\.[0-9]+(?:[-+][\w.+-]+)?)",
                                     reported, re.ASCII):
                version = match[1]
        except check.Stop:
            pass  # Informational only.
        exercise(binary)
    except check.Stop as problem:
        row.update(status=problem.status, step=problem.step)
    except (OSError, RuntimeError):
        row.update(status="missing_prerequisite", step="setup")
    return dict(binary_sha256=digest, version=version, checkout_head=check.checkout_head(),
                platform=f"{os.uname().sysname} {os.uname().machine}", results=[row])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", action="append", required=True, type=Path,
                        help="trusted executable path, repeat to compare in order")
    args = parser.parse_args()
    if os.name != "posix" or sys.version_info < (3, 11):
        parser.error("requires POSIX and Python 3.11+")
    reports = [probe(path) for path in args.binary]
    print(json.dumps(reports, indent=2))
    return int(any(report["results"][0]["status"] != "pass" for report in reports))


if __name__ == "__main__":
    sys.exit(main())
