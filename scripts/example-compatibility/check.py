#!/usr/bin/env python3
"""Check the four standard examples or the opt-in Codex workflow against each executable."""
import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import time

# Also find the module beside this file when Python leaves its folder off the path (-I, -P).
sys.path.insert(0, str(Path(__file__).resolve().parent))
import imports  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
PROBE_SECONDS = 5
RESOLVER = (
    "examples/current-answer/current_answer.py",
    "examples/current-answer/endorsement.py",
    "examples/current-answer/question_words.py",
    "examples/current-answer/tool_client.py",
)


@dataclass(frozen=True)
class Case:
    name: str
    commands: tuple
    driver: str
    files: tuple
    tests: tuple = ()
    programs: tuple = ()
    seconds: int = 60
    # The folders that its files put on sys.path. imports.py looks there and beside each file.
    # It reports an import that they leave open and a folder here that no import needs.
    folders: tuple = ()


# Copy only the inputs of these smoke cases, even in a checkout with local notes.
CASES = (
    Case("verify-citations", ("call",), "scripts/verify-citations/verify_test.py", (
        "scripts/verify-citations/verify.py", "scripts/verify-citations/README.md",
        "eval/current/root/exograph.toml", "eval/current/root/vaults/org/operations.md",
        "eval/current/root/vaults/org/revisions.md",
    ), (
        "Citations.test_pager_two_hops",
        "Citations.test_revocation_matches_absence_even_with_same_path_in_org",
    )),
    Case("installed-handoff", ("sync", "init", "serve", "call"), "eval/installed_handoff/run.py", (
        "eval/installed_handoff/clients.py", "eval/installed_handoff/release.py",
        "packaging/resolve/install.py",
        "examples/resolve-mcp/server.py", *RESOLVER, "eval/mcp.py", "docs/contract/tools-v2.json",
        "examples/dev-memory/check.py", "examples/dev-memory/save.py", "examples/dev-memory/memory.py",
    ), programs=("git", "claude", "codex"), seconds=120, folders=("examples/current-answer", "eval")),
    Case("recorded-history", ("serve",), "examples/recorded-history/test_history.py", (
        "examples/recorded-history/history.py", "examples/recorded-history/snapshot.py",
        "examples/recorded-history/comparison.py", "examples/recorded-history/handoffs.py",
        *RESOLVER, "eval/mcp.py", "eval/time_axes/case.json", "eval/time_axes/root/exograph.toml",
        "eval/time_axes/root/vaults/team/harbor/decisions/harbor-refunds.md",
        "eval/time_axes/root/vaults/team/harbor/sources/meetings/harbor-call-2026-02-13.md",
        "eval/time_axes/root/vaults/team/harbor/sources/meetings/harbor-sync-2026-02-02.md",
    ), (
        "History.test_known_feb_20_before_after_and_rebuild",
        "History.test_denied_and_missing_are_indistinguishable",
    ), folders=("examples/current-answer", "eval")),
    Case("client-freshness", ("serve",), "examples/client-freshness/test_live.py", (
        "examples/client-freshness/check.py", "examples/client-freshness/freshness.py",
        "eval/freshness/run.py", "eval/freshness/decision.py", "eval/mcp.py",
    ), ("Live.test_running_reader",), folders=("eval/freshness", "eval")),
)
CODEX = Case("codex-workflow", (), "scripts/example-compatibility/codex_workflow.py", (
    "eval/codex_workflow/codex.py", "eval/codex_workflow/run.py",
    "examples/memory-workflow/replay.py", "eval/mcp.py",
), programs=("git",), folders=("eval/codex_workflow", "examples/memory-workflow", "eval"))


class Stop(Exception):
    def __init__(self, status, step):
        self.status = status
        self.step = step


def wait_for_exit(proc, deadline):
    # Keep the leader's PID reserved until group cleanup. Older platforms
    # without WNOWAIT can only clean up the group on interrupted runs.
    if not hasattr(os, "waitid") or not hasattr(os, "WNOWAIT"):
        proc.wait(timeout=deadline - time.monotonic())
        return
    while True:
        status = os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG)
        if status and status.si_pid == proc.pid:
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(proc.args, 0)
        time.sleep(min(remaining, 0.01))


def run(argv, home, binary, step, seconds, *, isolated=False):
    """Bound the driver and its children. Never relay their diagnostics."""
    env = dict(HOME=str(home), TMPDIR=str(home), PATH=os.environ.get("PATH", os.defpath),
               GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1",
               EXOGRAPH=str(binary), EXOGRAPH_BIN=str(binary))
    if isolated:
        tools = home / "bin"
        tools.mkdir()
        (tools / "python3").symlink_to(sys.executable)
        (tools / "exograph").symlink_to(binary)
        if git := shutil.which("git"):
            (tools / "git").symlink_to(Path(git).resolve())
        env.update(PATH=str(tools), CODEX_HOME=str(home / ".codex"), GIT_ALLOW_PROTOCOL="file")
    deadline = time.monotonic() + seconds
    with subprocess.Popen(argv, env=env, cwd=home, start_new_session=True,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT) as proc, selectors.DefaultSelector() as ready:
        ready.register(proc.stdout, selectors.EVENT_READ)
        output = bytearray()
        try:
            while (remaining := deadline - time.monotonic()) > 0 and ready.select(remaining):
                block = os.read(proc.stdout.fileno(), 8192)
                if not block:
                    wait_for_exit(proc, deadline)
                    break
                output.extend(block)
                if len(output) > 65536:
                    raise Stop("inconclusive", step + " output limit")
            else:
                raise Stop("inconclusive", step + " timeout")
        except subprocess.TimeoutExpired:
            raise Stop("inconclusive", step + " timeout")
        finally:
            # A failed driver may leave a blocked server behind.
            try:
                if proc.returncode is None:
                    os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except PermissionError:
                # A group with only an exited child can reject the signal.
                # Popen checks whether the child still needs stopping.
                proc.kill()
    return proc.returncode, output.decode("utf-8", "replace")


def probe(binary, flag, *, isolated=False):
    with tempfile.TemporaryDirectory() as tmp:
        code, text = run([binary, flag], Path(tmp).resolve(), binary, flag, PROBE_SECONDS,
                         isolated=isolated)
    if code:
        raise Stop("incompatible_response", flag)
    return text.strip()


def probe_codex(binary):
    # Cargo handles this command before dispatching to the shared top-level CLI.
    step = "codex-workflow --help"
    with tempfile.TemporaryDirectory() as tmp:
        code, text = run([binary, "codex-workflow", "--help"], Path(tmp).resolve(),
                         binary, step, PROBE_SECONDS, isolated=True)
    if code and 'exograph: unknown command "codex-workflow"' in text.splitlines():
        raise Stop("unavailable_command", "codex-workflow")
    if code or not re.search(r"^\s*exograph codex-workflow check\s", text, re.M):
        raise Stop("incompatible_response", step)


def checkout_head():
    # Don't follow an inherited GIT_DIR or discover a parent of an unpacked archive.
    try:
        if (REPO / ".git").exists():
            with tempfile.TemporaryDirectory() as tmp:
                code, text = run(["git", "-C", REPO, "rev-parse", "--verify", "HEAD"],
                                 Path(tmp).resolve(), "", "checkout", PROBE_SECONDS)
            if not code and re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", text.strip()):
                return text.strip()
    except (OSError, Stop):
        pass
    return None


def smoke(case, binary, commands):
    for program in case.programs:
        if not shutil.which(program):
            raise Stop("missing_prerequisite", program)
    for command in case.commands:
        if command not in commands:
            raise Stop("unavailable_command", command)
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        for name in (case.driver, *case.files):
            source = REPO / name
            if not source.is_file() or source.resolve() != source:
                raise Stop("missing_prerequisite", name)
            dest = home / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)
        found, unused = imports.read(REPO, (case.driver, *case.files), case.folders, require_added=True)
        for path in (*(path for path, _ in found), *unused):
            # The copy cannot satisfy an import or the search folders disagree
            # with the case. Neither tells us anything about the binary.
            raise Stop("check_fault", path)
        if case == CODEX:
            code, text = run([sys.executable, "-IBu", home / case.driver, binary],
                             home, binary, case.driver, case.seconds, isolated=True)
            result = text.strip()
            if code == 0 and result == "PASS":
                return
            if code == 1 and result == "git init":
                raise Stop("missing_prerequisite", result)
            if code == 1 and result == "output limit":
                raise Stop("inconclusive", case.driver + " output limit")
            if code == 1 and result in ("registration", "private policy", "scope", "cleanup"):
                raise Stop("incompatible_response", result)
            if code == 1 and result == "recall":
                raise Stop("inconclusive", "scripted recall unknown")
            raise Stop("inconclusive", case.driver)
        args = ["-fv", *case.tests] if case.tests else ["--binary", binary]
        code, text = run([sys.executable, "-Bu", home / case.driver, *args],
                         home, binary, case.driver, case.seconds)
        if code == 0:
            # unittest also exits zero for skips. Require the whole named set.
            if case.tests:
                summary = rf"Ran {len(case.tests)} tests? in [\d.]+s\s+OK\s*$"
                if re.search(summary, text):
                    return
            elif text.splitlines()[-1:] == ["PASS"]:
                return
            raise Stop("inconclusive", case.driver)
        if case.tests:
            for test in case.tests:
                if re.search(rf"^(ERROR|FAIL): {test.split('.')[1]} ", text, re.M):
                    raise Stop("incompatible_response", test)
        else:
            # Report only known stages. The rest of a failure can contain notes.
            stage = re.search(
                r"^FAIL (claude-code -> codex|codex -> claude-code): "
                r"(setup|capture|human correction|sender shutdown|retrieval|resolver launch|"
                r"resolution|citation|private search|privacy|conflict) failed:", text, re.M)
            if stage:
                raise Stop("incompatible_response", f"{stage[1]} {stage[2]}")
        raise Stop("incompatible_response", case.driver)


def version_of(binary, *, isolated):
    match = re.fullmatch(r"exograph ([0-9]+\.[0-9]+\.[0-9]+(?:[-+][\w.+-]+)?)",
                         probe(binary, "--version", isolated=isolated), re.ASCII)
    if not match:
        raise Stop("incompatible_response", "--version")
    return match[1]


def advertised_commands(binary):
    commands = re.findall(r"^[ \t]*(?:Usage: )?exograph ([a-z][a-z-]*)(?=\s|$)",
                          probe(binary, "--help"), re.M)
    if not commands:
        raise Stop("incompatible_response", "--help")
    return commands


def check(path, codex=False):
    version = None
    digest = None
    commands = ()
    try:
        binary = path.resolve()
        if not binary.is_file() or not os.access(binary, os.X_OK):
            raise Stop("missing_prerequisite", "binary")
        if codex:
            with binary.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
        version = version_of(binary, isolated=codex)
        if codex:
            probe_codex(binary)
        else:
            commands = advertised_commands(binary)
    except Stop as error:
        failure = error
    except (OSError, RuntimeError):
        failure = Stop("missing_prerequisite", "binary")
    else:
        failure = None

    results = []
    for case in (CODEX,) if codex else CASES:
        problem = failure
        if not problem:
            try:
                smoke(case, binary, commands)
            except Stop as error:
                problem = error
            except (OSError, RuntimeError):
                problem = Stop("missing_prerequisite", "smoke setup")
        row = dict(workflow=case.name, status="pass")
        if problem:
            row.update(status=problem.status, step=problem.step)
        results.append(row)
    report = dict(version=version, results=results)
    if codex:
        report.update(binary_sha256=digest, checkout_head=checkout_head())
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", action="append", required=True, type=Path,
                        help="trusted executable path, repeat to compare in order")
    parser.add_argument("--codex-workflow", action="store_true",
                        help="check only the opt-in Codex workflow with the offline CLI double")
    args = parser.parse_args()
    if os.name != "posix" or sys.version_info < (3, 11):
        parser.error("requires POSIX and Python 3.11+")
    reports = [check(path, args.codex_workflow) for path in args.binary]
    print(json.dumps(reports, indent=2))
    return int(any(row["status"] != "pass" for report in reports for row in report["results"]))


if __name__ == "__main__":
    sys.exit(main())
