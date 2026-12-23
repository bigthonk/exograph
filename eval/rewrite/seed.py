"""Seed just Exograph, without the plain agent's workspace or any remote."""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compare"))
import seed2  # noqa: E402

if __name__ == "__main__":
    binary, work = sys.argv[1:]
    corpus = Path(work) / "corpus"
    corpus.mkdir()
    model = json.loads((Path(work) / "org.json").read_bytes())
    seed2.seed_exograph(work, corpus, model, binary)
