"""Check the saved handoff or record it again. See README.md for render tools."""

import argparse
import json
import subprocess
import tempfile
from html import escape
from pathlib import Path
from string import Template

HERE = Path(__file__).resolve().parent
FIXTURE = HERE.parent / "memory/replay-v1.json"
SECONDS = 8


def check(run, control=False):
    expected = json.loads(FIXTURE.read_text(encoding="utf-8"))
    answers = expected.pop("expected")
    if control:
        expected["events"] = expected["events"][:2]
    expected["answer"] = answers["without_correction" if control else "handoff"]
    if run != expected:
        raise SystemExit("Recorded events, citation or answer differ from replay-v1.json")


def scenes(run):
    # The captions and layout tell this particular story. Stop for editorial
    # review if its subjects, decision, correction link or evidence change.
    original, guess, update = run["events"]
    source = run["source"]
    if not (
        run["client_label"] == "Simulated clients"
        and run["owner"] == original["actor"] == update["actor"] == "person:alice"
        and run["writer"] == guess["actor"] == "agent:scout"
        and run["reader"] == "agent:relay"
        and original["provenance"] == update["provenance"] == "stated"
        and guess["provenance"] == "inferred"
        and guess["text"] == "The launch may depend on the accessibility review."
        and original["text"] == "The launch is Thursday."
        and update["text"] == "The launch is Friday."
        and update["category"] == "supersedes"
        and update["supersedes"] == original["id"]
        and guess["sources"] == [{"title": source["title"]}]
        and source["text"].endswith("The accessibility review is still pending.\n")
        and run["answer"] == {
            "current": update["id"], "history": [original["id"]], "unconfirmed": [guess["id"]]
        }
    ):
        raise SystemExit("The handoff changed. Review the captions before recording.")

    path = f'{run["vault"]}/{run["note"]}'
    return [
        ("plan", "When do we launch?", "Alice · stated", original["id"],
         original["text"], path,
         "Alice puts Thursday in a Markdown note.",
         "Her assistant Scout can now read the plan."),
        ("scout", "Scout makes a guess", "Scout · inferred", guess["id"],
         guess["text"], f'Cites  /  {source["title"]}',
         "Scout sees a pending review on the checklist.",
         "It records a possible reason for the date."),
        ("correction", "Alice changes the date", "Alice · stated", update["id"],
         update["text"], f'Replaces  /  {original["text"]}  [{update["supersedes"]}]',
         "Alice moves the launch to Friday.",
         "Her correction points back to Thursday."),
        ("relay", "Switch assistants", "Relay · fresh session", "No transcript",
         run["question"], path,
         "Relay searches Alice’s notes without the old chat.",
         "A new session in Scout can do this too."),
        ("history", "Friday. Alice moved it.", "Relay · current", update["id"],
         update["text"], f'History  /  {original["text"]}  [{original["id"]}]',
         "Relay finds Alice’s Friday update in Exograph.",
         "Thursday stays in the note as history."),
        ("evidence", "Why Friday?", source["title"], source["note"],
         source["text"].splitlines()[-1], f'Cited by Scout  /  {guess["id"]} · inferred',
         "The checklist confirms a pending review.",
         "Alice never said why she moved the launch."),
    ]


def captions(frames):
    def stamp(i):
        return f"00:00:{i * SECONDS:02d}.000"

    if len(frames) * SECONDS >= 60:
        raise SystemExit("The walkthrough must take less than a minute")
    return "WEBVTT\n\n" + "\n".join(
        f"{stamp(i)} --> {stamp(i + 1)}\n{first}\n{second}\n"
        for i, (*_, first, second) in enumerate(frames)
    )


def render(run, frames, out):
    template = Template((HERE / "frame.svg").read_text(encoding="utf-8"))
    for i, frame in enumerate(frames, 1):
        name, headline, speaker, tag, quote, detail, first, second = map(escape, frame)
        svg = template.substitute(
            label=run["client_label"], headline=headline, speaker=speaker, tag=tag,
            quote=quote, size=35 if len(quote) > 44 else 43,
            detail=detail, first=first, second=second,
            accent="#ffbe72" if name in ("scout", "evidence") else "#81e2c4",
            step=f"{i:02d} / {len(frames):02d}", progress=64 + 1152 * i / len(frames),
        )
        png = subprocess.check_output(["resvg", "--resources-dir", HERE, "-", "-c"],
                                      input=svg.encode())
        # Opaque slides need no alpha channel. Compress the site stills losslessly.
        subprocess.run(["ffmpeg", "-v", "error", "-i", "-", "-pix_fmt", "rgb24",
                        "-compression_level", "9", out / f"{name}.png"], input=png, check=True)

    # Feed the same stills to the encoder, one every eight seconds.
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "image2pipe", "-framerate", f"1/{SECONDS}",
        "-i", "-", "-vf", "fps=12", "-c:v", "libx264", "-threads", "2",
        "-pix_fmt", "yuv420p", "-crf", "16", "-movflags", "+faststart", out / "launch.mp4",
    ], input=b"".join((out / f"{name}.png").read_bytes() for name, *_ in frames), check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", help="also verify live handoff and control with this build")
    parser.add_argument("--record", action="store_true", help="replace the recording and media")
    args = parser.parse_args()
    if args.record and not args.binary:
        parser.error("--record needs --binary")
    if args.binary:
        command = [args.binary, "demo", "--json"]
        live = json.loads(subprocess.check_output(command))
        check(live)
        check(json.loads(subprocess.check_output(command + ["--without-correction"])), control=True)

    saved = HERE / "run.json"
    run = live if args.record else json.loads(saved.read_text(encoding="utf-8"))
    check(run)
    frames = scenes(run)
    vtt = captions(frames)
    if args.record:
        with tempfile.TemporaryDirectory(dir=HERE) as directory:
            out = Path(directory)
            render(run, frames, out)
            (out / "launch.vtt").write_text(vtt, encoding="utf-8")
            (out / "run.json").write_text(json.dumps(run, indent=2) + "\n", encoding="utf-8")
            for file in out.iterdir():
                file.replace(HERE / file.name)
    elif (HERE / "launch.vtt").read_text(encoding="utf-8") != vtt:
        raise SystemExit("Stale captions. Record the walkthrough again.")
    print(f"Verified handoff, history and citation · {len(frames) * SECONDS} seconds")


if __name__ == "__main__":
    main()
