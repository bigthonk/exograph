#!/usr/bin/env python3
"""Plays the whole move on two temporary roots: an invented private memory and an empty hosted one.

    python3 examples/hosted-seed/demo.py [--binary <exograph>]

It plans with --bind, keeps the private root for both applies, approves the private record
digest and restores the hosted vault from a copy. No account and no network beyond this
machine. Exits 1 if anything is not as README.md says.
"""
import argparse
import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.append(os.path.join(os.path.dirname(HERE), "hosted-team"))
import apply  # noqa: E402
import bootstrap  # noqa: E402
import plan  # noqa: E402
import run  # noqa: E402
import verify  # noqa: E402

FIXTURE = os.path.join(HERE, "fixture")
TEAM = "team/engineering"
REVIEW = "sources/meetings/queue-review-2026-11-12.md"
VARIABLE = "HOSTED_SEED_TOKEN"


def private_root(folder):
    """A copy of the invented private memory. Serving it adds an index/, so never the fixture itself."""
    return shutil.copytree(os.path.join(FIXTURE, "home"), os.path.join(folder, "home"))


class Shared:
    """A hosted root of the team of examples/hosted-team, with a note of its own in the vault."""

    def __init__(self, binary, folder):
        self.binary, self.root = binary, os.path.join(folder, "shared")
        self.vault = os.path.join(self.root, "vaults", *TEAM.split("/"))
        with open(bootstrap.SAMPLE, "rb") as f:
            bootstrap.bootstrap(binary, self.root, f.read())
        self.token, self.reader = self.issue("person:dana"), self.issue("agent:builder-one")
        self.server = None
        self.start()
        ok, body = run.write(self.session(), TEAM, "decisions/region.md", "The team works in one region", None)
        if not ok:
            raise RuntimeError(body["error"]["message"])
        self.put(REVIEW, "# Queue review 2026-11-12\n\nThe minutes, as the team has them.\n")

    def issue(self, chain):
        return run.issue(self.binary, self.root, chain)

    def put(self, path, text):
        """A source, put into the vault on the host by whoever runs the server."""
        path = os.path.join(self.vault, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def start(self):
        self.server = run.Hosted(self.binary, self.root)

    def stop(self):
        if self.server:
            code, self.server = self.server.stop(), None
            if code != 0:
                raise RuntimeError("the hosted server ended with status %s" % code)

    @property
    def url(self):
        return "http://%s/mcp" % self.server.address

    def session(self, token=None):
        return run.Session(self.server.address, token or self.token)

    def text(self, note):
        """The note as another member of the team is given it, or None."""
        ok, body = self.session(self.reader).ask("read", vault=TEAM, note=note, max_lines=2000)
        return body["text"] if ok else None


def call(main, *args, token=None):
    """Runs a script of this folder in this process. Returns its status and all that it printed."""
    said = io.StringIO()
    if token:
        os.environ[VARIABLE] = token
    try:
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            code = main([str(arg) for arg in args])
    finally:
        os.environ.pop(VARIABLE, None)
    return code, said.getvalue()


def play(binary, folder):
    problems = []
    home, shared, out = private_root(folder), Shared(binary, folder), os.path.join(folder, "manifest.json")

    def step(title, main, *args, expect=0, holds=(), token=shared.token):
        code, said = call(main, *args, token=token)
        print("\n== %s\n%s" % (title, said.rstrip()))
        problems.extend([] if code == expect else ["%s: it ended with %d, not %d" % (title, code, expect)])
        problems.extend("%s: it did not say %r" % (title, text) for text in holds if text not in said)
        return said

    try:
        read = ("--root", home, "--as", "person:alex", "--binary", binary)
        step("A first choice", plan.main, *read, os.path.join(FIXTURE, "selection.toml"), expect=1, holds=["5 held back"])
        selection, record = os.path.join(FIXTURE, "settled.toml"), os.path.join(folder, "private.json")
        said = step("The choice, settled", plan.main, *read, selection, "--out", out, "--bind", record,
                    holds=["6 lines can go, 0 held"])
        approved = said.split("approve this digest: ")[-1].strip()
        digest = said.rpartition("Digest of the manifest: ")[2].partition("\n")[0]
        bound = ("--bind", record, "--selection", selection, *read)
        send = (out, "--url", shared.url, "--token", "env:" + VARIABLE, *bound)
        step("A look at the hosted vault", apply.main, *send, holds=["Nothing was written"])
        shared.stop()
        shutil.copytree(shared.root, shared.root + ".before")
        shared.start()
        send = (out, "--url", shared.url, "--token", "env:" + VARIABLE, *bound, "--approve", approved)
        step("Apply", apply.main, *send, holds=["wrote 2 lines", "wrote 4 lines", "Done"])
        said = step("Apply again", apply.main, *send, holds=["0 to write, 4 there already", "Done"])
        problems.extend(["Apply again: it wrote"] if "wrote" in said else [])
        step("Verify as a teammate", verify.main, out, "--url", shared.url, "--token", "env:" + VARIABLE,
             "--digest", digest, "--importer", "person:dana", "--receiver", "agent:builder-one",
             token=shared.reader, holds=["6 retained, 0 changed, 0 unverified"])
        print("\n== What a teammate now reads\n" + (shared.text("decisions/queue.md") or "").rstrip())
        shared.stop()
        shutil.rmtree(shared.vault)
        shutil.copytree(os.path.join(shared.root + ".before", "vaults", *TEAM.split("/")), shared.vault)
        shutil.rmtree(os.path.join(shared.root, "index"))
        shared.start()
        gone, kept = shared.text("decisions/queue.md") is None, "one region" in (shared.text("decisions/region.md") or "")
        print("\n== The vault, put back from the copy\nthe import is %s, the team's own note is %s"
              % ("gone" if gone else "STILL THERE", "there" if kept else "GONE"))
        problems.extend([] if gone and kept else ["the vault was not put back"])
    finally:
        shared.stop()
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--binary", default=plan.BINARY, help="default: the release build in rattle/rust")
    args = parser.parse_args()
    if not os.path.isfile(args.binary):
        sys.exit("no exograph at %s: build it as README.md says, or give --binary" % args.binary)
    for name in [name for name in os.environ if name.startswith("GIT_")]:
        del os.environ[name]            # a git hook's repository is not the server's
    with tempfile.TemporaryDirectory() as folder:
        try:
            problems = play(args.binary, folder)
        except (bootstrap.Refused, RuntimeError, OSError, subprocess.SubprocessError) as why:
            problems = ["it stopped: %s" % why]
    print("\n%s" % ("FAIL\n" + "\n".join(problems) if problems else "PASS"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
