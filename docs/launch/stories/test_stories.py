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
BINARY = ROOT / "target/portable/debug/exograph"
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
                    self.assertTrue((HERE / link.split("#")[0]).exists(), link)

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
