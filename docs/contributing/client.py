"""Read the two lines of an invented on-call decision, recorded or live."""
import argparse
from pathlib import Path
import sys

example = Path(__file__).resolve().parents[2] / "examples" / "current-answer"
sys.path.insert(0, str(example))
from fixture_root import fixture_root
from tool_client import Replay, Session


def show(client):
    for number in (12, 13):
        ok, result = client.call("read", {
            "vault": "org", "note": "policies/on-call.md",
            "lines": [number, number], "verbosity": "detailed",
        })
        if not ok:
            raise SystemExit(result)
        line = result["lines"][0]
        print(number, line["author"]["actor"], result["text"].strip())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", help="run a local Exograph binary instead of replaying")
    binary = parser.parse_args().binary
    if binary == "":
        parser.error("--binary requires a nonempty executable path")
    if binary is not None:
        with fixture_root(binary) as root:
            with Session(binary, root, ["--as", "person:alice"]) as session:
                show(session)
    else:
        show(Replay(example / "responses.json"))
