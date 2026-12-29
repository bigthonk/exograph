"""Apply a verified synthetic retry receipt to disposable project vaults."""

import argparse
from datetime import date, timedelta
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import impact


PROJECTS = ["team/orders", "team/mail", "team/other"]
HIDDEN = "team/night"
TODAY = date.today()
INITIAL = (TODAY - timedelta(days=30)).isoformat()
CHANGE = (TODAY - timedelta(days=10)).isoformat()
STAMP = f"#stated (by:alex {INITIAL})"
CONFIG = """schema = 2
organisation = "port"
[people.alex]
teams = ["dock", "orders", "mail", "other"]
[people.bob]
teams = ["dock", "night"]
[people.eve]
teams = ["mail"]
[agents.pilot]
kind = "ai"
owner = "person:alex"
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
                       f"{STAMP} {self.cite} ({INITIAL})")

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
                  f"- [decision] Page night staff. {STAMP} {self.cite} ({INITIAL})")
        premise = (f"- [premise] A retry can resend mail. {STAMP} "
                   f"{self.cite} src:[[Loop]] ({INITIAL})")
        self.note("team/mail", "risk.md", "Risk", premise)
        self.note("team/mail", "loop.md", "Loop",
                  f"- [premise] Consult the risk. {STAMP} src:[[Risk]] ({INITIAL})")
        self.note("team/mail", "changed.md", "Correction",
                  f"- [supersedes] Mail now uses request IDs. {pointer('Risk', premise)} "
                  f"{STAMP} ({CHANGE})")
        self.note("team/mail", "retry.md", "Retry",
                  f"- [decision] Queue for manual resend. {STAMP} src:[[Risk]] ({INITIAL})")
        self.note(impact.ORIGIN, "control.md", "Control",
                  f"- [control] Counted 1, 1, 1. {STAMP} {self.cite} ({INITIAL})")

    def revoke(self):
        self.note(impact.ORIGIN, "withdraw.md", "Withdrawal",
                  f"- [withdrawal] Bad setup. {STAMP} {self.cite} ({CHANGE})")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revoke", action="store_true")
    args = impact.investigation_args(parser)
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
                   "--binary", args.binary, "--state", args.state, "--root", home,
                   "--as", "person:alex"]
        if args.import_request is not None:
            command.extend(["--import-request", args.import_request])
        else:
            command.extend(["--records", args.records, "--result", args.result])
        for project in PROJECTS:
            command.extend(["--project", project])
        return subprocess.run(command, env=env).returncode


if __name__ == "__main__":
    sys.exit(main())
