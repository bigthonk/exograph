#!/usr/bin/env python3
"""Builds the index of the vector retrieval baseline (system_vector.py).

    <python with fastembed> eval/compare/seed_vector.py <run dir> [--embedder NAME]

<run dir> holds org.json and workspace/ (seed2.py). What is indexed, each chunk with one
vector: every write and roster entry as one document (records.py), and the code: every
text file git tracks at the head of each repository, in windows of 30 lines that overlap
by 5 and are cut at 2,000 characters, each headed by its path. Files of data (DATA below:
word lists, haystacks and measurements of the benchmarks), files over 512 KiB and files
that are not UTF-8 text are skipped and counted. No git history is indexed: a vector index of text has none, so the
history questions are out of its reach.

The embedder is `bge-small-en-v1.5` (MIT) through fastembed 0.10.0 (Apache-2.0), on this
machine: no key, and no text leaves it. Install it in a virtual environment outside the
repository (`pip install fastembed==0.10.0`); the model, about 70 MB, is fetched once.
Embedding is the slow part, some minutes on the --threads given, and is done once.
`--embedder hash` needs neither and is for tests only: it matches words, not meaning.

Writes <run dir>/vector/: chunks.jsonl, vectors.f32 (little-endian float32, one unit
vector per chunk) and index.json (embedder, sizes, seconds). To reset, delete that
folder; nothing is written while questions are asked.
"""
import argparse, array, hashlib, json, math, os, re, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import records  # noqa: E402

WINDOW, STEP, MAX_BYTES, MAX_CHARS = 30, 25, 512 * 1024, 2000
DATA = (".txt", ".csv", ".sum", ".lock")  # but not CMakeLists.txt, which is code
MODEL = "BAAI/bge-small-en-v1.5"
# What the model's own card asks to put before a query, and not before a passage.
QUERY = "Represent this sentence for searching relevant passages: "


def unit(v):
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


class HashEmbedder:
    """Words hashed into 256 places. Deterministic and offline; for tests."""
    name = "hash (tests only)"

    def __init__(self, threads=None):
        pass

    def passages(self, texts):
        for t in texts:
            v = [0.0] * 256
            for w in re.findall(r"[a-z0-9]+", t.lower()):
                v[int(hashlib.sha1(w.encode()).hexdigest()[:8], 16) % 256] += 1.0
            yield unit(v)

    def query(self, text):
        return next(self.passages([text]))


class Bge:
    name = MODEL + " through fastembed"

    def __init__(self, threads=4):
        from fastembed import TextEmbedding  # only this embedder needs a package
        self.model = TextEmbedding(MODEL, threads=threads)

    def passages(self, texts):
        for v in self.model.embed(texts, batch_size=16):
            yield unit([float(x) for x in v])

    def query(self, text):
        return next(self.passages([QUERY + text]))


EMBEDDERS = {"bge": Bge, "hash": HashEmbedder}


def code_chunks(workspace):
    """(chunks, files skipped) of the repositories' heads."""
    out, skipped = [], 0
    repos = os.path.join(workspace, "repos")
    for repo in sorted(os.listdir(repos)):
        root = os.path.join(repos, repo)
        for path in subprocess.run(["git", "-C", root, "ls-files", "-z"], check=True, capture_output=True).stdout.decode().split("\0"):
            full = os.path.join(root, path)
            if not path or not os.path.isfile(full) or os.path.islink(full):
                continue
            if path.endswith(DATA) and os.path.basename(path) != "CMakeLists.txt":
                skipped += 1
                continue
            with open(full, "rb") as f:
                data = f.read(MAX_BYTES + 1)
            try:
                text = data.decode()
            except UnicodeDecodeError:
                text = "\0"
            if len(data) > MAX_BYTES or "\0" in text:
                skipped += 1
                continue
            lines = text.splitlines()
            for at in range(0, max(1, len(lines) - (WINDOW - STEP)), STEP):
                body = "\n".join(lines[at:at + WINDOW])[:MAX_CHARS]
                if body.strip():
                    out.append({"kind": "code", "where": "%s/%s:%d-%d" % (repo, path, at + 1, min(at + WINDOW, len(lines))),
                                "text": body})
    return out, skipped


def build(run_dir, embedder):
    out_dir = os.path.join(run_dir, "vector")
    if os.path.exists(out_dir):
        raise SystemExit("%s exists; delete it to index again" % out_dir)
    with open(os.path.join(run_dir, "org.json")) as f:
        model = json.load(f)
    start = time.time()
    chunks = [{"kind": "notes", "vault": d["vault"], "where": "%s/%s" % (d["vault"], d["note"]), "text": d["text"]}
              for d in records.documents(model) + records.roster(model)]
    code, skipped = code_chunks(os.path.join(run_dir, "workspace"))
    notes = len(chunks)
    chunks += code
    vectors, dims = array.array("f"), 0
    for v in embedder.passages([c["text"] if c["kind"] == "notes" else c["where"] + "\n" + c["text"] for c in chunks]):
        vectors.extend(v)
        dims = len(v)
    if sys.byteorder == "big":
        vectors.byteswap()
    os.makedirs(out_dir)
    with open(os.path.join(out_dir, "chunks.jsonl"), "w") as f:
        f.writelines(json.dumps(c) + "\n" for c in chunks)
    with open(os.path.join(out_dir, "vectors.f32"), "wb") as f:
        vectors.tofile(f)
    info = {"embedder": embedder.name, "dims": dims, "notes": notes, "code": len(code), "files_skipped": skipped,
            "seconds": round(time.time() - start, 1)}
    with open(os.path.join(out_dir, "index.json"), "w") as f:
        json.dump(info, f, indent=1)
    return info


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("run_dir")
    ap.add_argument("--embedder", choices=sorted(EMBEDDERS), default="bge")
    ap.add_argument("--threads", type=int, default=8, help="threads the embedder may use")
    a = ap.parse_args()
    print(json.dumps(build(os.path.abspath(a.run_dir), EMBEDDERS[a.embedder](a.threads))))


if __name__ == "__main__":
    main()
