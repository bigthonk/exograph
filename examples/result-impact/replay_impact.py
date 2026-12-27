"""Apply a verified synthetic retry receipt to disposable project vaults."""

import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import impact


PROJECTS = ["team/orders", "team/mail", "team/other"]
HIDDEN = "team/night"
STAMP = "#stated (by:alex 2026-01-01)"
CONFIG = """schema = 2
organisation = "port"
[people.alex]
teams = ["dock", "orders", "mail", "other"]
[people.bob]
teams = ["dock", "night"]
[people.eve]
teams = ["mail"]
"""


def pointer(title, line):
    return f"[[{title}#^{hashlib.sha256(line[2:].encode()).hexdigest()[:12]}]]"


class Fixture:
    def __init__(self, root, finding):
        self.root = root
        result = finding["result"]
        ref, = result["result_refs"]
        self.source = f"sources/retry-{ref}.md"
        self.title = f"Retry {ref}"
        self.cite = f"src:[[{self.title}]]"
        counts = ", ".join(map(str, finding["counts"]))
        self.copy = f"Investigation {result['attempt_id']} counted {counts}."
        self.direct = (f"- [decision] Check for an order before retrying. "
                       f"{STAMP} {self.cite} (2026-01-01)")

    def note(self, vault, name, title, body):
        path = self.root / "vaults" / vault / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# {title}\n\n{body}\n")

    def seed(self):
        (self.root / "exograph.toml").write_text(CONFIG)
        for vault in [impact.ORIGIN, *PROJECTS, HIDDEN]:
            self.note(vault, self.source, self.title, self.copy)
        self.note("team/orders", "retry.md", "Retry", self.direct)
        self.note("team/other", "retry.md", "Retry", self.direct.replace("src:", ""))
        self.note(HIDDEN, "secret.md", "Secret",
                  f"- [decision] Page night staff. {STAMP} {self.cite} (2026-01-01)")
        premise = (f"- [premise] A retry can resend mail. {STAMP} "
                   f"{self.cite} src:[[Loop]] (2026-01-01)")
        self.note("team/mail", "risk.md", "Risk", premise)
        self.note("team/mail", "loop.md", "Loop",
                  f"- [premise] Consult the risk. {STAMP} src:[[Risk]] (2026-01-01)")
        self.note("team/mail", "changed.md", "Correction",
                  f"- [supersedes] Mail now uses request IDs. {pointer('Risk', premise)} "
                  f"{STAMP} (2026-02-01)")
        self.note("team/mail", "retry.md", "Retry",
                  f"- [decision] Queue for manual resend. {STAMP} src:[[Risk]] (2026-01-01)")
        self.note(impact.ORIGIN, "control.md", "Control",
                  f"- [control] Counted 1, 1, 1. {STAMP} {self.cite} (2026-01-01)")

    def revoke(self):
        self.note(impact.ORIGIN, "withdraw.md", "Withdrawal",
                  f"- [withdrawal] Bad setup. {STAMP} {self.cite} (2026-02-01)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    impact.investigation_args(parser)
    parser.add_argument("--revoke", action="store_true")
    args = parser.parse_args()
    args.binary = args.binary.absolute()
    try:
        finding = impact.accepted(args)
    except impact.UNAVAILABLE:
        parser.exit(1, "Check the accepted retry result.\n")
    with tempfile.TemporaryDirectory() as home:
        env = {"HOME": home, "PATH": os.environ["PATH"]}
        fixture = Fixture(Path(home), finding)
        fixture.seed()
        if args.revoke:
            fixture.revoke()
        subprocess.run([args.binary, "sync", "--root", home, "--no-fetch"],
                       env=env, check=True, stdout=subprocess.DEVNULL)
        command = [sys.executable, "-B", Path(__file__).with_name("impact.py"),
                   "--binary", args.binary, "--state", args.state, "--records", args.records,
                   "--result", args.result, "--root", home, "--as", "person:alex"]
        for project in PROJECTS:
            command.extend(["--project", project])
        return subprocess.run(command, env=env).returncode


if __name__ == "__main__":
    sys.exit(main())
