"""Check the founder copy against the local portable build and public records."""

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BINARY = Path(os.environ.get("EXOGRAPH_BIN", ROOT / "target/debug/exograph")).resolve()
DRAFTS = (HERE / "drafts.md").read_text(encoding="utf-8")


def copy_for(channel):
    section = DRAFTS.split(f"## {channel}\n", 1)[1].split("\n## ", 1)[0]
    return "\n".join(line[2:] for line in section.splitlines() if line.startswith(">"))


class Stories(unittest.TestCase):
    def test_copy(self):
        for channel in ("Instagram", "LinkedIn", "X", "Show HN"):
            with self.subTest(channel=channel):
                self.assertEqual(copy_for(channel).count("?"), 1)
        posts = copy_for("X").splitlines()
        self.assertEqual(len(posts), 2)
        for post in posts:
            self.assertLessEqual(len(post), 280)
        for doc in (HERE / "README.md", HERE / "drafts.md"):
            for link in re.findall(r"\]\(([^)]+)\)", doc.read_text(encoding="utf-8")):
                if not link.startswith("https://"):
                    path, _, anchor = link.partition("#")
                    target = HERE / path
                    self.assertTrue(target.exists(), link)
                    if anchor:
                        headings = re.findall(r"^## (.+)$", target.read_text(), re.MULTILINE)
                        self.assertIn(anchor, [h.lower().replace(" ", "-") for h in headings])

    def test_linkedin_walkthrough(self):
        replay = json.loads((ROOT / "demo/memory/replay-v1.json").read_text())
        current = replay["expected"]["handoff"]["current"]
        event = next(row for row in replay["events"] if row["id"] == current)
        self.assertEqual(event["text"], "The launch is Friday.")
        draft = " ".join(copy_for("LinkedIn").split())
        self.assertIn("Move launch to Friday”, then “Switch reader", draft)
        names = [replay[role].split(":")[1].title() for role in ("writer", "reader")]
        self.assertIn(f"from {names[0]} to {names[1]}", draft)

    def test_review_record(self):
        record = json.loads((ROOT / "site/experience/record.json").read_text())
        rounds = [entry["round"] for entry in record["rounds"]]
        self.assertEqual(rounds, list(range(36, 49)))
        self.assertIn(f"{len(rounds)} in a row had no blockers", copy_for("X"))
        source = next(q["text"] for q in record["quotations"] if q["step"] == "source")
        self.assertIn("Round 47 (no blocker; in the commit three should-fix and a nit, "
                      "outside it two should-fix)", source)
        self.assertIn("Round 47 had six findings and zero blockers", copy_for("X"))
        self.assertIn('id="source"', (ROOT / "site/experience/index.html").read_text())

    def test_show_hn_commands(self):
        commands = re.findall(r"^    (.+)$", copy_for("Show HN"), re.MULTILINE)
        self.assertEqual(commands, ["./exograph demo", "./exograph demo --without-correction"])
        with tempfile.TemporaryDirectory() as home:
            (Path(home) / "exograph").symlink_to(BINARY)
            for command, day in zip(commands, ("Friday", "Thursday")):
                with self.subTest(command=command):
                    output = subprocess.check_output(
                        command.split(), cwd=home, text=True,
                        env={"HOME": home, "TMPDIR": home, "PATH": os.environ["PATH"]},
                        timeout=30,
                    )
                    self.assertIn("Simulated clients", output)
                    self.assertIn("Fresh session for agent:relay", output)
                    self.assertRegex(output, rf"(?m)^Current .*{day}.*Alice")
                    self.assertRegex(output, r"(?m)^Unconfirmed .*accessibility review.*agent:scout")
                    self.assertIn("Alice gave no reason.", output)
                    if day == "Friday":
                        self.assertRegex(output, r"(?m)^History .*Thursday.*Replaced by")
                    else:
                        self.assertNotIn("Friday", output)
                        self.assertNotIn("History", output)

    def test_historical_comparison(self):
        results = ROOT / "eval/compare/results/2026-12-18"
        draft = " ".join(copy_for("Show HN").split())
        per_exact = []
        for name, subject in (("exograph2", "Rust implementation"), ("baseline", "plain agent")):
            rows = json.loads((results / f"{name}.json").read_text())["rows"]
            exact = sum(row["exact"] for row in rows)
            self.assertRegex(draft, rf"{subject} [^.]*got {exact}/{len(rows)}\b")
            per_exact.append(sum(row["input_tokens"] for row in rows) / exact)
        self.assertIn(f"{per_exact[0] / per_exact[1]:.2f} times", draft)


if __name__ == "__main__":
    unittest.main()
