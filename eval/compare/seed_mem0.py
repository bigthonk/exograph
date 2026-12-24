#!/usr/bin/env python3
"""Seed set 2 into local Mem0. See docs/landscape/tools/mem0-eligibility.md for setup."""
import argparse
from contextlib import redirect_stdout
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

PACKAGES = {"mem0ai": "2.2.1", "fastembed": "0.10.0", "qdrant-client": "1.21.0",
            "huggingface-hub": "0.36.2", "onnxruntime": "1.32.0", "numpy": "2.5.5",
            "tokenizers": "0.23.3"}
MODEL = "BAAI/bge-small-en-v1.5"
REVISIONS = {
    "Qdrant/bge-small-en-v1.5-onnx-Q": "aa8f8b060edb00e03bfdd08813a2949946c8ba55",
    "Qdrant/bm25": "22b8d2af71a76161e18dd432d2cee0eefa66e412",
}
SETUP = "Check the pinned packages and model cache in docs/landscape/tools/mem0-eligibility.md"


def prepare_models(run_dir):
    """The only networked setup step, separate from seeding and scoring."""
    from huggingface_hub import snapshot_download

    cache = Path(run_dir) / "mem0-models"
    for name, revision in REVISIONS.items():
        snapshot = snapshot_download(name, revision=revision, cache_dir=cache, token=False,
                                     allow_patterns=["*.onnx", "*.json", "*.txt"])
        # FastEmbed resolves the default branch, even offline. Bind this private cache
        # to the downloaded revision instead of following a moving branch.
        ref = Path(snapshot).parents[1] / "refs/main"
        ref.parent.mkdir(exist_ok=True)
        ref.write_text(revision)


def records(model):
    """Only authored text, provenance and roster. No generated answers, slots or read sets."""
    for role, key in (("person", "people"), ("agent", "agents")):
        for name, entry in sorted(model["org"][key].items()):
            text = f"{role} {name}: " + json.dumps(entry, sort_keys=True)
            yield text, {"vault": "org"}
    for event in model["events"]:
        fields = ("vault", "date", "note", "title", "category", "by", "chain", "supersedes")
        metadata = {k: event[k] for k in fields if k in event}
        yield event["text"], dict(metadata, event_id=event["id"])


def worker(run_dir, mode):
    """Mem0 reads configuration at import time. Never import it in the scoring process."""
    root = Path(run_dir).resolve()
    state = root / "mem0"
    if state.is_symlink() or not state.is_dir():
        raise RuntimeError("Expected a private mem0 directory. Run seed_mem0.py first.")
    env = {"HOME": str(state), "MEM0_DIR": str(state), "MEM0_TELEMETRY": "false",
           "FASTEMBED_CACHE_PATH": str(root / "mem0-models"), "HF_HUB_OFFLINE": "1",
           "OPENBLAS_NUM_THREADS": "1"}
    return subprocess.Popen([sys.executable, "-I", str(Path(__file__).resolve()), "--worker", mode],
                            cwd=state, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            text=True, encoding="utf-8")


def open_memory():
    from importlib.metadata import PackageNotFoundError, version
    from importlib.util import find_spec

    for package, pin in PACKAGES.items():
        try:
            installed = version(package)
        except PackageNotFoundError:
            installed = None
        if installed != pin:
            raise RuntimeError(f"Mem0 needs {package}=={pin}. {SETUP}")
    cache = Path(os.environ["FASTEMBED_CACHE_PATH"])
    for name, revision in REVISIONS.items():
        ref = cache / ("models--" + name.replace("/", "--")) / "refs/main"
        if not ref.is_file() or ref.read_text().strip() != revision:
            raise RuntimeError(f"Missing or wrong revision of {name}. {SETUP}")
    # Mem0 can try to download a language model when optional spaCy is installed.
    if find_spec("spacy") is not None:
        raise RuntimeError("Use the dedicated Mem0 environment without spaCy")

    from fastembed import SparseTextEmbedding
    from mem0 import Memory

    # Mem0 otherwise silently falls back to dense-only retrieval on a missing BM25 model.
    SparseTextEmbedding("Qdrant/bm25")
    return Memory.from_config({
        "history_db_path": str(Path.cwd() / "history.db"),
        "vector_store": {"provider": "qdrant", "config": {
            "path": str(Path.cwd() / "vectors"), "on_disk": True, "embedding_model_dims": 384}},
        "embedder": {"provider": "fastembed", "config": {"model": MODEL, "embedding_dims": 384}},
        # The SDK constructs a client even for infer=False. No model calls or real credentials.
        "llm": {"provider": "openai", "config": {
            "api_key": "unused", "openai_base_url": "https://disabled.invalid"}},
    })


def populate(memory, model):
    count = 0
    for text, metadata in records(model):
        result = memory.add(text, user_id="set2", metadata=metadata, infer=False)
        if len(result["results"]) != 1 or result["results"][0]["memory"] != text:
            raise RuntimeError("Mem0 failed to store a record verbatim")
        count += 1
    return count


class ScopeError(RuntimeError):
    """The backend returned a record outside the caller's reach."""


def fingerprint(memory):
    """A digest of every stored record with its vectors. Left out: the random ids and the
    times of writing, which say nothing about what a search can find."""
    rows, offset = [], None
    while True:
        points, offset = memory.vector_store.client.scroll(
            memory.collection_name, limit=256, offset=offset, with_payload=True, with_vectors=True)
        for point in points:
            payload = {k: v for k, v in point.payload.items() if k not in ("created_at", "updated_at")}
            rows.append(json.dumps([payload, point.vector], sort_keys=True, default=lambda v: v.model_dump()))
        if offset is None:
            return "sha256:" + hashlib.sha256("\n".join(sorted(rows)).encode()).hexdigest()


def search(memory, vaults, query):
    if not vaults:
        return []
    filters = {"user_id": "set2", "vault": {"in": vaults}}
    hits = memory.search(query, filters=filters, top_k=10)["results"]
    # Fail closed even if a backend ever ignores the filter.
    if any(h.get("user_id") != "set2" or h["metadata"].get("vault") not in vaults for h in hits):
        raise ScopeError("Mem0 returned an out-of-scope record")
    return [{"memory": h["memory"], "metadata": h["metadata"]} for h in hits]


def serve(mode):
    # Keep library chatter out of the line-delimited JSON protocol.
    output = sys.stdout
    with redirect_stdout(sys.stderr):
        run_worker(mode, output)


def run_worker(mode, output):
    request = json.loads(sys.stdin.readline())
    memory = open_memory()
    try:
        count = populate(memory, request) if mode == "seed" else request["count"]
        if memory.vector_store.client.count(memory.collection_name).count != count:
            raise RuntimeError("Incomplete Mem0 index. Reset and seed again.")
        print(json.dumps({"count": count, "content": fingerprint(memory)}), file=output, flush=True)
        if mode == "search":
            for line in sys.stdin:
                try:
                    reply = search(memory, request["vaults"], json.loads(line))
                except ScopeError:
                    reply = {"error": "Mem0 denied an out-of-scope result"}
                except Exception as error:
                    # Do not forward SDK messages containing local paths or raw records.
                    reply = {"error": "Mem0 search failed: " + type(error).__name__}
                print(json.dumps(reply), file=output, flush=True)
    finally:
        memory.vector_store.client.close()


def seed(run_dir):
    root = Path(run_dir)
    raw = (root / "org.json").read_bytes()
    model = json.loads(raw)
    state = root / "mem0"
    try:
        state.mkdir(mode=0o700)
    except FileExistsError:
        raise RuntimeError("mem0 already exists. Use a fresh run directory or reset before seeding.")
    start = time.monotonic()
    with worker(root, "seed") as process:
        output, _ = process.communicate(json.dumps(model) + "\n")
        if process.returncode:
            raise RuntimeError(f"Mem0 seeding failed. {SETUP}")
    summary = dict(json.loads(output), events=len(model["events"]), packages=PACKAGES, models=REVISIONS,
                   org_sha256=hashlib.sha256(raw).hexdigest(), seconds=round(time.monotonic() - start, 3))
    (state / "seed-summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", nargs="?")
    parser.add_argument("--prepare-models", action="store_true", help="download pinned public model files only")
    parser.add_argument("--worker", choices=("seed", "search"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        if not sys.flags.isolated or os.environ.get("MEM0_DIR") != str(Path.cwd()):
            parser.error("internal worker requires an isolated Mem0 directory")
        serve(args.worker)
    elif args.run_dir and args.prepare_models:
        prepare_models(args.run_dir)
    elif args.run_dir:
        print(json.dumps(seed(args.run_dir)))
    else:
        parser.error("provide a run directory")
