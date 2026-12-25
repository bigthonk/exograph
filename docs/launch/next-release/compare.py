#!/usr/bin/env python3
"""Asks the public release and the pinned candidate the same questions, on this machine.

    python3 docs/launch/next-release/compare.py --public pub --candidate cand > new.json

Each directory holds what the build was published with: the archives, SHA256SUMS and
install.sh. README.md says how to download them. Each build is installed with its own
install.sh. Homes and roots are temporary, every server listens on 127.0.0.1 and nothing is
downloaded. Needs git, curl and, for one question, Codex: `codex mcp` edits a settings file
in the temporary home and calls no model.

Python standard library only, 3.11 or later.
"""

import argparse
import hashlib
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path[:0] = [str(REPO / "packaging"), str(REPO / "examples" / "hosted-team"), str(REPO / "eval")]

import mcp                              # noqa: E402  eval/mcp.py, a client over stdio
import run as hosted                    # noqa: E402  examples/hosted-team/run.py, over HTTP
import test_install                     # noqa: E402  packaging/test_install.py

# What is compared. `sums` is the SHA-256 of the build's SHA256SUMS file, which names the
# SHA-256 of each archive and of install.sh. A new candidate changes its four values here.
BUILDS = {
    "public": {
        "name": "v0.1.0",
        "version": "0.1.0",
        "revision": "a7041dd5e16ea144b6397e6aa8dd697a7ef82b04",
        "sums": "80394367077f1936291a65dcda8804a76068c4201aa77da54f46db88cc54d956",
    },
    "candidate": {
        "name": "v0.2.0-rc.1-dev.d9de4a653755",
        "version": "0.2.0-rc.1",
        "revision": "d9de4a6537552decf4756c25b22989a421283b82",
        "sums": "7b587c0ee6d815029f3a3876de9a39f926c4a51c97657bebaa4e15d125553182",
    },
}
TARGETS = ("aarch64-apple-darwin", "aarch64-unknown-linux-musl",
           "x86_64-apple-darwin", "x86_64-unknown-linux-musl")
THURSDAY = "Kestrel launches on Thursday 2027-06-03"
FRIDAY = "Kestrel launches on Friday 2027-06-04"
VIEWS = ("atlas", "search", "inspect", "activity", "review", "status", "setup", "briefing")


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(directory, build):
    """The four archives and install.sh are the ones pinned above, byte for byte."""
    sums = directory / "SHA256SUMS"
    if sha256(sums) != build["sums"]:
        raise ValueError("%s is not the SHA256SUMS of %s" % (sums, build["name"]))
    named = {}
    for line in sums.read_text().splitlines():
        digest, name = line.split()
        named[name] = digest
        if sha256(directory / name) != digest:
            raise ValueError("%s is not the file of %s" % (directory / name, build["name"]))
    wanted = {"exograph-%s-%s.tar.gz" % (build["name"], t) for t in TARGETS} | {"install.sh"}
    if set(named) != wanted:
        raise ValueError("%s names %s, not %s" % (sums, sorted(named), sorted(wanted)))
    return named


def stamp(archive):
    """The commit that the executable in an archive says it was built from, or None."""
    with tarfile.open(archive) as t:
        binary = t.extractfile(archive.name[:-len(".tar.gz")] + "/exograph").read()
    found = set(re.findall(rb"exograph-revision=([0-9a-f]{40});", binary))
    return found.pop().decode() if len(found) == 1 else None


class Build:
    def __init__(self, directory, build, scratch):
        self.scratch, self.homes = scratch, 0
        self.release = test_install.Release(scratch / "served", build["name"], build["version"])
        shutil.copytree(directory, self.release.files)

    def machine(self):
        """A new home with this build installed in it by its own install.sh."""
        self.homes += 1
        m = test_install.Machine(self.scratch / ("home-%d" % self.homes))
        m.install(self.release)
        return m

    def personal(self):
        m = self.machine()
        m.run("exograph", "init", "--name", "alice", "--no-clients")
        return m


def attempt(m, *args):
    r = subprocess.run([str(m.bin), *map(str, args)], env=m.env, cwd=m.home,
                       capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout, r.stderr


def unknown(m, command):
    code, _, err = attempt(m, command, "--help")
    return code == 2 and 'unknown command "%s"' % command in err


def remember(m, text=THURSDAY, category="decision", **more):
    """Writes one line to kestrel.md, new or not, and returns the answer."""
    line = {"category": category, "text": text, "provenance": "stated", "unsourced": "Alice said so"}
    return m.call("note_append", note="kestrel.md", observations=[line], **more)


def checksum(m):
    return m.call("read", note="kestrel.md")["loc"]["checksum"]


def note_file(m):
    return m.root / "vaults/person/alice/kestrel.md"


def repository(m, name="code"):
    code = m.home / name
    code.mkdir()
    m.git(code, "init", "--quiet", "--initial-branch=main")
    (code / "lib.rs").write_text("pub fn larkspur_total() -> u32 {\n    7\n}\n")
    m.git(code, "add", "lib.rs")
    m.git(code, "commit", "--quiet", "--message=Add larkspur_total")
    return code


def finds(m, query):
    return bool(m.call("search", query=query)["hits"])


# Each question takes a Build and returns a short answer that is the same every time.

def version(build):
    return build.machine().run("exograph", "--version").strip()


def demo(build):
    """`exograph demo` replays the handoff, offline."""
    m = build.machine()
    if unknown(m, "demo"):
        return "unknown command"
    return "runs" if "Friday" in m.run("exograph", "demo") else "ran without the answer"


def views(build):
    """The views in the web UI that `exograph ui` serves."""
    m = build.personal()
    if unknown(m, "ui"):
        return "unknown command"
    m.web_ui()                          # the pages, their files and the API of this executable
    binary = m.bin.read_bytes()
    found = [v for v in VIEWS if b'path:"/%s"' % v.encode() in binary or b"path:`/%s`" % v.encode() in binary]
    if not found:
        raise RuntimeError("the pages are served, but their routes cannot be read from the program")
    return " ".join(found)


def repo_add(build):
    """A server that is running takes up a repository added from another process."""
    m = build.personal()
    if unknown(m, "repo"):
        return "unknown command"
    code = repository(m)
    server = mcp.Server(str(m.bin), str(m.root), ["--as", "person:alice"])
    try:
        server.handshake()
        m.run("exograph", "repo", "add", code)
        end = time.monotonic() + 60
        while time.monotonic() < end:
            ok, body, _ = server.call("search", {"query": "larkspur_total", "scope": ["code"]})
            if ok and body["hits"]:
                return "found with no restart"
            time.sleep(0.2)
        return "not found"
    finally:
        server.close()


def codex(build):
    """What `init` does to a server named exograph that Codex already has."""
    program = shutil.which("codex")
    if not program:
        return "not run"
    m = build.machine()
    tools = m.home / "tools"
    tools.mkdir()
    (tools / "codex").symlink_to(program)
    m.env.update(PATH="%s:%s" % (tools, m.env["PATH"]), CODEX_HOME=str(m.home / ".codex"))
    (m.home / ".codex").mkdir()
    m.run("codex", "mcp", "add", "exograph", "--", "/opt/mine", "serve", "--root", "/srv/mine")
    config = m.home / ".codex/config.toml"
    before = config.read_bytes()
    if b"/srv/mine" not in before:
        return "codex kept no entry"
    said = m.run("exograph", "init", "--name", "alice", "--client", "codex")
    after = config.read_bytes()
    if after != before:
        return "changed" if b"/srv/mine" in after else "replaced"
    return "kept, and says how to replace it" if "codex mcp remove exograph" in said else "kept"


def question(build):
    """The question that the README tells a new user to ask."""
    m = build.personal()
    remember(m, title="Kestrel")
    m.sync()
    if not finds(m, "Kestrel launches"):
        return "the note is not found at all"
    if finds(m, "When does Kestrel launch?"):
        return "found"
    return "found only without the question mark" if finds(m, "When does Kestrel launch") else "no hits"


def dangling(build):
    """A correction that names no line of the note."""
    m = build.personal()
    remember(m, title="Kestrel")
    answer = remember(m, FRIDAY + "; replaces [[Kestrel#^000000000000]]", "supersedes",
                      expected_checksum=checksum(m))
    return "reported" if answer.get("unresolved") else "written with no warning"


def failing(build):
    """A repository that cannot be cloned."""
    m = build.machine()
    gone = repository(m, "gone")
    m.run("exograph", "init", "--name", "alice", "--no-clients", "--repo", gone.as_uri())
    shutil.rmtree(gone)
    attempt(m, "sync")
    repos = m.call("status", verbosity="detailed")["repos"]
    return "reason given" if repos[0].get("sync_error", {}).get("message") else "no reason given"


def uncommitted(build):
    """Whether a local write is in the vault's Git history."""
    m = build.personal()
    remember(m, title="Kestrel")
    if not note_file(m).is_file():
        return "no file"
    said = m.run("git", "-C", m.root / "vaults/person/alice", "status", "--porcelain", "--untracked-files=all")
    return "a file, not committed" if "?? kestrel.md" in said else "committed"


def corrected(build):
    """The line that a correction replaced, after the index is deleted and built again."""
    m = build.personal()
    old = remember(m, title="Kestrel")
    remember(m, "%s. Replaces [[Kestrel#^%s]]" % (FRIDAY, old["written"][0]["line_id"]), "supersedes",
             expected_checksum=old["checksum"])
    m.sync()
    shutil.rmtree(m.root / "index")
    m.sync()
    kept = THURSDAY in note_file(m).read_text() and THURSDAY in json.dumps(m.call("read", note="kestrel.md"))
    return "still readable" if kept else "gone"


def hosted_session(build, change):
    """Reads a team's note in an open hosted session after `change(machine, root, issued)`."""
    m = build.machine()
    root = m.home / "shared"
    root.mkdir(mode=0o700)
    (root / "exograph.toml").write_text('schema = 2\norganisation = "acme"\n\n[people.alice]\nteams = ["platform"]\n')
    issued = json.loads(m.run("exograph", "credential", "issue", "--root", root, "--as", "person:alice",
                              "--expires", "1h"))
    server = hosted.Hosted(str(m.bin), str(root))
    try:
        session = hosted.Session(server.address, issued["token"])
        ok, body = session.ask("note_append", vault="team/platform", note="rota.md", title="Rota", observations=[
            {"category": "fact", "text": "Handoff is Monday", "provenance": "stated", "unsourced": "test"}])
        if not ok:
            raise RuntimeError(body)
        ok, body = session.ask("read", vault="team/platform", note="rota.md")
        if not ok or "Handoff is Monday" not in json.dumps(body):
            raise RuntimeError("the note can't be read before the change: %s" % body)
        change(m, root, issued)
        try:
            ok, body = session.ask("read", vault="team/platform", note="rota.md")
        except RuntimeError as refused:     # the client's, for an answer that is not HTTP 200
            if "tools/call: HTTP 401" not in str(refused):
                raise
            return "HTTP 401"
        return "still reads the team's note" if ok else body["error"]["code"]
    finally:
        server.stop()


def removed_member(build):
    """The person is taken out of the team in exograph.toml."""
    def leave(m, root, issued):
        config = root / "exograph.toml"
        config.write_text(config.read_text().replace('teams = ["platform"]\n', ""))
    return hosted_session(build, leave)


def revoked(build):
    """The credential is revoked."""
    return hosted_session(build, lambda m, root, issued: m.run(
        "exograph", "credential", "revoke", "--root", root, issued["id"]))


# What the table in README.md calls each question, and the function that asks it.
QUESTIONS = {
    "version": ("`exograph --version`", version),
    "demo": ("`exograph demo`", demo),
    "views": ("Views that `exograph ui` serves", views),
    "repo_add": ("`exograph repo add` beside a running server", repo_add),
    "codex": ("`init` when Codex already has a server named `exograph`", codex),
    "question": ("Searching notes for \"When does Kestrel launch?\"", question),
    "dangling": ("A correction that names no existing line", dangling),
    "failing": ("`status` for a repository that cannot be cloned", failing),
    "uncommitted": ("A note written in local mode", uncommitted),
    "corrected": ("The replaced line, after a correction and a rebuilt index", corrected),
    "removed_member": ("Hosted: an open session after its person leaves the team", removed_member),
    "revoked": ("Hosted: an open session after its credential is revoked", revoked),
}


def table(evidence):
    """The answers as README.md shows them."""
    rows = ["| Asked of both | 0.1.0 | Candidate |", "| --- | --- | --- |"]
    for name, (label, _) in QUESTIONS.items():
        answer = evidence["answers"][name]
        rows.append("| %s | %s | %s |" % (label, answer["public"], answer["candidate"]))
    return "\n".join(rows) + "\n"


def returning(old, new):
    """Someone with a memory from the public release: back up, upgrade, go back, restore."""
    m = old.machine()
    m.run("exograph", "init", "--name", "alice", "--no-clients", "--repo", repository(m))
    remember(m, title="Kestrel")
    m.sync()
    config, note = (m.root / "exograph.toml").read_bytes(), note_file(m).read_bytes()
    backup = m.home / "exograph-backup"
    m.run("cp", "-RLp", m.root, backup)

    answers = {}
    m.install(new.release)
    answers["notes at once"] = finds(m, "Kestrel launches")
    answers["code before sync"] = m_code(m)
    m.sync()
    answers["code after sync"] = m_code(m)
    answers["config and note unchanged"] = (
        (m.root / "exograph.toml").read_bytes() == config and note_file(m).read_bytes() == note)
    remember(m, "Kestrel needs a press kit", "fact", expected_checksum=checksum(m))

    m.install(old.release)
    m.sync()
    answers["after going back, the old line"] = finds(m, "Kestrel launches")
    answers["after going back, the new line"] = finds(m, "press kit")
    answers["after going back, code"] = m_code(m)

    shutil.rmtree(m.root)
    m.run("cp", "-Rp", backup, m.root)
    m.sync()
    answers["restored backup, the old line"] = finds(m, "Kestrel launches")
    answers["restored backup, the later line"] = finds(m, "press kit")
    return answers


def m_code(m):
    code, out, _ = attempt(m, "call", "--as", "person:alice", "search",
                           '{"query": "larkspur_total", "scope": ["code"]}')
    return code == 0 and bool(json.loads(out)["hits"])


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--public", required=True, type=pathlib.Path, help="the files of v0.1.0")
    ap.add_argument("--candidate", required=True, type=pathlib.Path, help="the files of the candidate")
    a = ap.parse_args()
    directories = {"public": a.public.resolve(), "candidate": a.candidate.resolve()}
    out = {"target": test_install.this_target(), "builds": {}, "answers": {q: {} for q in QUESTIONS}}
    if shutil.which("codex"):
        out["codex"] = subprocess.run(["codex", "--version"], capture_output=True, text=True).stdout.strip()
    with tempfile.TemporaryDirectory(prefix="exograph-compare-") as tmp:
        builds = {}
        for which, directory in directories.items():
            pin = BUILDS[which]
            files = verify(directory, pin)
            stamps = {t: stamp(directory / ("exograph-%s-%s.tar.gz" % (pin["name"], t))) for t in TARGETS}
            out["builds"][which] = {"name": pin["name"], "files": files, "stamps": stamps}
            builds[which] = Build(directory, pin, pathlib.Path(tmp).resolve() / which)
        # The builds share nothing, so each has a thread of its own.
        with ThreadPoolExecutor(len(builds)) as threads:
            asked = {which: threads.submit(lambda b: {q: ask(b) for q, (_, ask) in QUESTIONS.items()}, build)
                     for which, build in builds.items()}
            for which, answers in asked.items():
                for name, answer in answers.result().items():
                    out["answers"][name][which] = answer
        out["returning"] = returning(builds["public"], builds["candidate"])
    json.dump(out, sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main()
