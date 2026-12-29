"""Record the synthetic lift example through the portable server, offline."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "why"))
import why  # noqa: E402


def report(actor, *sources):
    refs = " ".join(f"src:[[{title}]]" for title in sources)
    return f"- [status] Lift closed. #stated (by:{actor} 2026-03-20) {refs} (2026-03-20)"


NOTES = {
    "sources/notice": ("Notice", "City Lifts announced the closure."),
    "sources/visit": ("Visit", "Priya saw the doors taped over."),
    "digest": ("Digest", report("editor", "Notice")),
    "scout": ("Scout", report("scout", "Digest")),
    "paper": ("Paper", report("press", "Notice")),
    "loop": ("Loop", report("echo", "Loop back")),
    "back": ("Loop back", report("relay", "Loop")),
    "review": ("Review", "- [endorsed] Checked. [[Claims#^95dc972e5f14]] #stated (2026-03-20)"),
    "claims": ("Claims", "\n".join([
        report("alex", "Notice", "Digest", "Scout"),
        report("alex", "Notice", "Digest", "Scout", "Paper", "Visit"),
        report("alex", "Loop", "Missing", "Visit"),
    ])),
    "corrections": ("Corrections",
                    "- [withdrawal] City Lifts withdraws the notice. #stated "
                    "(by:alex 2026-03-22) src:[[Notice]] (2026-03-22)"),
    "field": ("Field updates", "\n".join([
        "- [status] Priya also checked the stairs. #stated "
        "(by:alex 2026-03-21) src:[[Visit]] (2026-03-21)",
        "- [withdrawal] Correction from Priya. She visited a different lift. #stated "
        "(by:alex 2026-03-25) src:[[Visit]] (2026-03-20)",
    ])),
}


def record(binary, root):
    (root / "exograph.toml").write_text(
        'schema = 2\norganisation = "city"\n[people.alex]\n[people.bob]\n', encoding="utf-8")
    org = root / "vaults/org"
    (org / "sources").mkdir(parents=True)
    for name, (title, text) in NOTES.items():
        (org / (name + ".md")).write_bytes(f"# {title}\n\n{text}\n".encode())
    subprocess.run([binary, "sync", "--root", root, "--no-fetch"], check=True,
                   stdout=subprocess.DEVNULL)
    return capture_notes(binary, root, "person:alex", NOTES, incoming=True)


def garden(binary, root):
    import demo
    demo.seed(binary, root)
    return capture_notes(binary, root, "person:bob", ["watering", "sources/walk"])


def capture_notes(binary, root, reader, names, incoming=False):
    rows = []
    with why.connect(binary, root, ["--as", reader]) as server:
        def capture(tool, **args):
            body = why.page(server, tool, args)
            rows.append([tool, args, body])
            return body

        for name in names:
            target = dict(vault="org", note=name + ".md")
            if name.startswith("sources/"):
                capture("read", **target, max_lines=1)
                continue
            note = capture("read", **target, verbosity="detailed", max_lines=2000)
            for obs in note.get("lines", []):
                for kinds in (["relation", "anchor"], ["evidence"]):
                    capture("links", **target, line_id=obs["loc"]["line_id"], direction="out",
                            depth=1, kind=kinds, limit=50)
        if incoming:
            for name in names:
                if name.startswith("sources/"):
                    capture("links", vault="org", note=name + ".md", direction="in",
                            depth=1, kind=["relation"], limit=50)
    return "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True)
    parser.add_argument("--garden", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        run = garden if args.garden else record
        print(run(args.binary, Path(directory)), end="")
