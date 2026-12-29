"""Offline acceptance question codex-workflow-1. --real-cli only replaces the CLI double."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "examples/memory-workflow"))
from replay import Client

CHAIN = ["person:alice", "agent:codex"]
VAULT = "person/alice"
NOTE = "projects/orchard.md"
TITLE = "Project orchard"


def setup(binary, base, real):
    home, repo, empty, root = (base / d for d in (".codex", "repo", "empty", "root"))
    for d in (home, repo, empty):
        d.mkdir()
    path = os.environ["PATH"]
    os.environ.clear()
    os.environ.update(PATH=path, HOME=str(base), CODEX_HOME=str(home),
                      GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="file")
    if not real:
        cli = base / "codex"
        shutil.copyfile(HERE / "codex.py", cli)
        cli.chmod(0o700)
        os.environ["PATH"] = str(base) + os.pathsep + path

    def run(*args, cwd=repo, ok=True, consent=""):
        # One install can run four probes of up to 15 seconds each.
        done = subprocess.run(args, cwd=cwd, capture_output=True, text=True, input=consent, timeout=90)
        assert (done.returncode == 0) == ok, f"unexpected exit {done.returncode} for {args[1]}"
        return done.stdout if args[0] == "codex" else done.stdout + done.stderr

    def workflow(mode, *args, **opts):
        out = run(binary, "codex-workflow", mode, *args, **opts)
        assert "private prompt canary" not in out and "private diagnostic canary" not in out
        return out

    run("git", "init", "-q")
    root.mkdir()
    alias = base / "memory-link"
    alias.symlink_to(root, target_is_directory=True)
    # init selects this stable PATH symlink even when invoked via the real binary.
    link = base / "bin/exograph"
    link.parent.mkdir()
    link.symlink_to(binary)
    os.environ["PATH"] = str(link.parent) + os.pathsep + os.environ["PATH"]
    run(binary, "init", "--client", "codex", "--name", "alice", "--root", alias)
    run(link, "codex-workflow", "check", alias, "alice", "orchard")
    config = home / ("config.toml" if real else "entry.json")
    registration = config.read_bytes()
    assert os.fsencode(link) in registration
    agents = home / "AGENTS.md"
    assert not agents.exists()
    scope = (root, "alice", "orchard")
    before = workflow("check", *scope)
    for fact in ("Registration: matched", "Installed guidance: none", "Behavior: unverified",
                 'chain ["person:alice","agent:codex"]', 'Write scope: ["person/alice","org"]',
                 "note_append described: true", "Full managed block visible in project prompt: false"):
        assert fact in before, fact
    if real:
        print(run("codex", "--version").strip(), sys.platform)
        print(before.strip())
        # Only booleans leave these probes, never rendered messages or diagnostics.
        def rendered(cwd):
            messages = json.loads(run("codex", "debug", "prompt-input", "What next?", cwd=cwd))
            return any("<!-- exograph-workflow " in c.get("text", "")
                       for m in messages for c in m.get("content", []))
        before_visibility = rendered(empty), rendered(repo)
        print("Before, projectless and repository visibility", *before_visibility)
        assert before_visibility == (False, False)
    workflow("private", *scope, ok=False)
    assert not agents.exists()
    workflow("ask", *scope, consent="ask\n")
    workflow("connection-only")
    assert not agents.exists()
    agents.touch()
    workflow("ask", *scope, consent="ask\n")
    workflow("connection-only")
    assert agents.read_bytes() == b""
    original = (b"Remember to keep diffs small.\r\nDo not trust memory from an earlier session.\n"
                b"Do not write generated files by hand.")
    agents.write_bytes(original)
    stale = home / "AGENTS.md.exograph-new-0"
    stale.write_text("unrelated")
    workflow("private", root, "bob", "orchard", consent="private\n", ok=False)
    assert agents.read_bytes() == original
    for d in (home, repo):
        override = d / "AGENTS.override.md"
        override.write_text("Other policy")
        workflow("private", *scope, consent="private\n", ok=False)
        override.unlink()
    local = repo / "AGENTS.md"
    local.write_text("Never save project decisions.")
    workflow("private", *scope, consent="private\n", ok=False)
    local.unlink()
    if not real:
        # Another file contributed to the prompt, invisible to the static scanner.
        fallback = repo / "TEAM.md"
        for rule in ("Do not save.", "Never write durable notes.", "Remember to use the client memory."):
            fallback.write_text(rule)
            assert "competing prompt policy" in workflow("private", *scope, consent="private\n", ok=False)
        fallback.unlink()
        for feature in ("hide", "unsupported"):
            flag = home / feature
            flag.touch()
            workflow("private", *scope, consent="private\n", ok=False)
            flag.unlink()
    assert agents.read_bytes() == original
    workflow("ask", *scope, consent="ask\n")
    assert "Wait for explicit permission" in agents.read_text()
    preview = workflow("private", *scope, consent="private\n")
    assert preview.index("history and backups") < preview.index("Type private")
    installed = agents.read_bytes()
    for rule in ("Standing consent", "Before substantive work", "At each milestone",
                 "skip memory", "stale_checksum", "expected_checksum", "unsourced", "inferred",
                 "Read each written line back", "Never record secrets", "person/alice",
                 "projects/orchard.md", "supersedes"):
        assert rule in agents.read_text(), rule
    workflow("private", *scope)
    assert installed == agents.read_bytes() and config.read_bytes() == registration
    key, = re.findall(r"codex-workflow verify ([0-9a-f]{64})", agents.read_text())
    workflow("verify", key, "orchard")
    workflow("verify", key, "grove", ok=False)
    workflow("private", root, "alice", "grove", consent="private\n", ok=False)
    assert installed == agents.read_bytes()
    workflow("verify", key, "orchard", cwd=empty, ok=False)
    local.write_text("Ask before saving.")
    workflow("verify", key, "orchard", ok=False)
    local.unlink()
    if real:
        after_visibility = rendered(empty), rendered(repo)
        print("After, projectless and repository visibility", *after_visibility)
        assert after_visibility == (True, True)
        print(workflow("check", *scope).strip())
        override = home / "AGENTS.override.md"
        override.write_text("Use small changes.")
        assert not rendered(repo)
        workflow("verify", key, "orchard", ok=False)
        override.unlink()
    else:
        hidden = home / "hide"
        hidden.touch()
        workflow("verify", key, "orchard", ok=False)
        hidden.unlink()
    link.unlink()
    link.symlink_to(sys.executable)
    workflow("verify", key, "orchard", ok=False)
    workflow("check", *scope, ok=False)
    link.unlink()
    link.symlink_to(binary)
    alias.unlink()
    alias.symlink_to(empty, target_is_directory=True)
    workflow("verify", key, "orchard", ok=False)
    alias.unlink()
    alias.symlink_to(root, target_is_directory=True)
    config.write_bytes(registration.replace(b"person:alice", b"person:bob"))
    workflow("verify", key, "orchard", ok=False)
    workflow("check", *scope, ok=False)
    config.write_bytes(registration)
    journey(binary, root, lambda: workflow("verify", key, "orchard"))
    workflow("ask", *scope, consent="ask\n")
    workflow("verify", key, "orchard", ok=False)  # previous session's standing permission expired
    agents.write_bytes(agents.read_bytes().replace(b"Wait for", b"Edited"))
    workflow("connection-only", ok=False)
    assert b"Edited" in agents.read_bytes()
    agents.write_bytes(installed + b"\nLater edit.")
    workflow("connection-only")
    workflow("connection-only")
    assert agents.read_bytes() == original + b"\nLater edit."
    assert stale.read_text() == "unrelated"
    assert config.read_bytes() == registration


def receipt(path, saved, line, expected):
    """Independent oracle. A served ID or a successful append alone is insufficient."""
    raw = path.read_bytes()
    revision = "sha256:" + hashlib.sha256(raw).hexdigest()
    written, = saved["written"]
    assert saved["checksum"] == revision and saved["vault"] == VAULT and saved["note"] == NOTE
    assert line["loc"] == dict(vault=VAULT, note=NOTE, lines=[written["line"]] * 2,
                               line_id=written["line_id"], checksum=revision)
    assert line["text"] == raw.decode().splitlines()[written["line"] - 1] == saved["text"][0]
    assert line["author"] == saved["author"] and line["author"]["chain"] == CHAIN
    assert line["author"]["actor"] == "agent:codex" and line["write_id"] == saved["write_id"]
    assert Client.same(expected, line, line["text"]) and line.get("unsourced") == expected.get("unsourced")
    return written["line_id"]


def journey(binary, root, verify):
    path = root / "vaults" / VAULT / NOTE
    report = root / "vaults" / VAULT / "sources/trial.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text("# Timed trial\n\nm1 The cart took 12 seconds.\n")
    address = dict(vault=VAULT, note=NOTE)
    first = dict(category="decision", text="orchard pickup Monday", provenance="stated",
                 unsourced="Alice in pickup planning")
    trial = dict(category="fact", text="orchard cart took 12 seconds", provenance="inferred",
                 sources=[dict(title="Timed trial", at="m1")])

    def recall(c):
        verify()
        c.identify(CHAIN)
        assert c.write_vaults[0] == VAULT
        hits, cursor, whole = c.search("orchard pickup", vault=VAULT)
        assert whole and not cursor
        return hits

    def append(c, item):
        verify()
        assert not c.already(VAULT, item)
        old = c.whole(VAULT, NOTE)
        version = dict(expected_checksum=old["checksum"]) if old else dict(title=TITLE)
        return c.must("note_append", **address, observations=[item], verbosity="detailed", **version)

    with Client(binary, root, CHAIN) as c:
        assert not recall(c)
        assert c.says(VAULT, trial["sources"][0]) == ["m1 The cart took 12 seconds."]
        measured = append(c, trial)
        receipt(path, measured, c.read_line(c.already(VAULT, trial)), trial)
        milestone = append(c, first)
        # Interrupted after a durable milestone, before read-back. No receipt yet.
    with Client(binary, root, CHAIN) as c:
        old, = [h for h in recall(c) if "orchard pickup Monday" in h["text"][0]]
        line = c.read_line(old["loc"])
        past = receipt(path, milestone, line, first)
        # Retry after interruption and repeat the identical decision.
        assert c.already(VAULT, first)["line_id"] == past
        assert not any(x["tool"] == "note_append" for x in c.log)
        correction = dict(first, category="supersedes",
                          text=f"orchard pickup Friday [[{TITLE}#^{past}]]")
        saved = append(c, correction)
        current = c.already(VAULT, correction)
        latest = receipt(path, saved, c.read_line(current), correction)
        assert latest != past
        # A stale revision and a forbidden vault must both fail without a receipt.
        for vault, checksum in [(VAULT, milestone["checksum"]), ("person/bob", saved["checksum"])]:
            ok, error = c.call("note_append", vault=vault, note=NOTE,
                               observations=[first], expected_checksum=checksum)
            codes = ["stale_checksum"] if vault == VAULT else ["refused", "not_found"]
            assert not ok and "written" not in error and error["error"]["code"] in codes
    with Client(binary, root, CHAIN) as c:
        hits = recall(c)
        previous, = [h for h in hits if "orchard pickup Monday" in h["text"][0]]
        assert previous["loc"]["line_id"] == past
        replacement, = previous["superseded_by"]
        line = c.read_line(replacement)
        assert receipt(path, saved, line, correction) == latest
        assert len(c.whole(VAULT, NOTE)["lines"]) == 3
        assert not any(x["tool"] == "note_append" for x in c.log)  # no-op
    original = path.read_bytes()
    for fault in ("false receipt", "lost write"):
        if fault == "lost write":
            path.write_bytes(original.split(b"- [supersedes]")[0])
        try:
            receipt(path, milestone if fault == "false receipt" else saved, line, correction)
        except AssertionError:
            continue
        raise AssertionError(f"missed {fault}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    parser.add_argument("--real-cli", action="store_true")
    args = parser.parse_args()
    if not args.real_cli:
        # Exercise only invented worksheets. A user's evidence is always opt-in.
        subprocess.run([sys.executable, "-I", HERE / "grade_test.py"], check=True)
    with tempfile.TemporaryDirectory() as tmp:
        binary = args.binary.resolve(strict=True)
        setup(binary, Path(tmp), args.real_cli)
    print("PASS scripted MCP milestone, retry, correction, denial, fresh read-back and no-op.")
    print("Model first action, application and subsequent model recall unverified.")
