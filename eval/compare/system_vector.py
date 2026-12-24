"""A conventional vector retrieval baseline: chunks, one embedding each, cosine top-k.

One tool, `search`, over the index of seed_vector.py: the query is embedded with the model
that embedded the chunks, and the nearest chunks come back whole, best first. No keyword
search, reranking, graph or generated summary, so the row shows what plain retrieval
gives and not what a tuned pipeline could.

Access is given as a deployment on a vector store gives it, by a filter on each chunk's
metadata: a search sees only the vaults the asking chain may read (reach.py), and all the
code. The filter is the adapter's, so the access questions measure it and not the
retrieval. A chain that may not act at all sees no notes.

Run with the Python that has fastembed (seed_vector.py), since the query is embedded here:

    <that python> eval/compare/run.py <run dir> vector
"""
import array, hashlib, json, operator, os, sys
import records
from seed_vector import EMBEDDERS

SYSTEM_NAME = "vector"
MAX_K = 50
_indexes = {}  # vector folder -> (chunks, vectors, embedder, index.json), for the life of the process


def load(folder):
    if folder not in _indexes:
        with open(os.path.join(folder, "index.json")) as f:
            info = json.load(f)
        with open(os.path.join(folder, "chunks.jsonl"), "rb") as f:
            text = f.read()
        with open(os.path.join(folder, "vectors.f32"), "rb") as f:
            numbers = f.read()
        info["content"] = "sha256:" + hashlib.sha256(text + numbers).hexdigest()
        chunks = [json.loads(line) for line in text.decode().splitlines()]
        flat = array.array("f")
        flat.frombytes(numbers)
        if sys.byteorder == "big":
            flat.byteswap()
        n = info["dims"]
        if len(flat) != n * len(chunks):
            raise SystemExit("vector: %s holds %d numbers for %d chunks of %d" % (folder, len(flat), len(chunks), n))
        embedder = EMBEDDERS[info["name"]]()
        if embedder.identity != info["embedder"]:
            raise SystemExit("vector: indexed with %s; this is %s. Index again" % (info["embedder"], embedder.identity))
        _indexes[folder] = chunks, [flat[i:i + n] for i in range(0, len(flat), n)], embedder, info
    return _indexes[folder]


class Vector:
    def __init__(self, user, cfg):
        self.chunks, self.vectors, self.embedder, self.info = load(os.path.join(cfg["run_dir"], "vector"))
        if self.info["sources"] != records.sources(cfg["run_dir"], repos=cfg["workspace"]):
            raise SystemExit("vector: org.json or a repository is not what the index was made from. Index again")
        with open(os.path.join(cfg["run_dir"], "org.json")) as f:
            self.vaults = set(records.vaults(json.load(f), user, cfg.get("acting_for")))

    def about(self):
        return {"versions": {k: v for k, v in self.info.items() if k not in ("seconds", "content", "sources")}, "inputs": {"vector": self.info["content"]},
                "setup": {"seconds": self.info["seconds"], "usd": 0, "note": "embedding on this machine; seed2.py's time is not in it"}}

    def tools(self):
        return [{"name": "search", "description":
                 "Semantic search. Returns the passages whose meaning is nearest to the query, best first, each with its source. "
                 "Two kinds are indexed: `notes`, the organisation's memory (one passage per entry, with its note, date, writer, "
                 "who it was written for and the entry it replaced, and one per person and AI agent), and `code`, the files of the "
                 "repositories at their current head in windows of up to 30 lines. Git history is not indexed.",
                 "input_schema": {"type": "object", "required": ["query"], "properties": {
                     "query": {"type": "string"},
                     "kind": {"type": "string", "enum": ["notes", "code"], "description": "search only one kind; default both"},
                     "top_k": {"type": "integer", "description": "passages to return, default 10, at most %d" % MAX_K}}}}]

    def call(self, name, a):
        if name != "search":
            raise ValueError("no such tool")
        kind = a.get("kind")
        if kind not in (None, "notes", "code"):
            raise ValueError("kind is notes or code")
        k = max(1, min(MAX_K, int(10 if a.get("top_k") is None else a["top_k"])))
        q = self.embedder.query(str(a["query"]))
        found = []
        for i, c in enumerate(self.chunks):
            if kind in (None, c["kind"]) and (c["kind"] == "code" or c["vault"] in self.vaults):
                found.append((-sum(map(operator.mul, q, self.vectors[i])), i))
        found.sort()
        return "\n\n".join("%d. %s (score %.3f)\n%s" % (n, self.chunks[i]["where"], -s, self.chunks[i]["text"])
                           for n, (s, i) in enumerate(found[:k], 1)) or "no passages"

    def close(self):
        pass


SYSTEM_CLASS = Vector
