"""Read-only local Mem0 search. The harness fixes the readable vaults for each question."""
from contextlib import suppress
import hashlib
import json
from pathlib import Path
import select
import subprocess

import reach
from seed_mem0 import PACKAGES, REVISIONS, SETUP, worker

SYSTEM_NAME = "mem0"


class Mem0:
    def __init__(self, user, cfg):
        root = Path(cfg["run_dir"])
        state = root / "mem0"
        summary = state / "seed-summary.json"
        if state.is_symlink() or not summary.is_file() or not (state / "vectors").is_dir():
            raise RuntimeError("Missing Mem0 index. Run seed_mem0.py first.")
        seed = json.loads(summary.read_text())
        raw = (root / "org.json").read_bytes()
        if (seed["org_sha256"] != hashlib.sha256(raw).hexdigest()
                or seed["packages"] != PACKAGES or seed["models"] != REVISIONS):
            raise RuntimeError("Mem0 seed does not match this run. Reset and seed again.")
        self.seed = seed
        chain = [x for x in (cfg.get("acting_for") or "").split(" > ") if x] + [user]
        vaults = sorted(reach.reach(json.loads(raw)["org"], chain))
        self.process = worker(root, "search")
        try:
            reply = self._request({"count": seed["count"], "vaults": vaults}, startup=True)
            if reply != {"count": seed["count"]}:
                raise RuntimeError("Unexpected Mem0 startup response")
        except BaseException:
            self.close()
            raise

    def _request(self, request, startup=False):
        try:
            self.process.stdin.write(json.dumps(request) + "\n")
            self.process.stdin.flush()
            if not select.select([self.process.stdout], [], [], 180)[0]:
                self.process.kill()
                self.process.wait()
                raise RuntimeError("Mem0 worker timed out")
            reply = self.process.stdout.readline()
        except BrokenPipeError:
            reply = ""
        if not reply:
            raise RuntimeError(f"Mem0 worker exited. {SETUP}" if startup else "Mem0 worker exited")
        return json.loads(reply)

    def about(self):
        """For the result file: what seed_mem0.py recorded when it made the store."""
        store = {k: v for k, v in self.seed.items() if k != "seconds"}
        return {"versions": {**self.seed["packages"], **self.seed["models"]},
                "inputs": {"mem0": "sha256:" + hashlib.sha256(json.dumps(store, sort_keys=True).encode()).hexdigest()},
                "setup": {"seconds": self.seed["seconds"], "usd": 0, "note": "embedding on this machine"}}

    def tools(self):
        return [{"name": "search_memory",
                 "description": "Search readable notes and the organisation roster. Returns up to ten "
                                "matches with recorded dates, writers and chains where available.",
                 "input_schema": {"type": "object", "properties": {"query": {"type": "string"}},
                                  "required": ["query"], "additionalProperties": False}}]

    def call(self, name, args):
        if name != "search_memory":
            raise ValueError("no such tool")
        if (not isinstance(args, dict) or set(args) != {"query"}
                or not isinstance(args["query"], str) or not args["query"].strip()):
            raise ValueError("expected only a nonempty query string")
        hits = self._request(args["query"])
        if not isinstance(hits, list):
            raise RuntimeError(hits["error"])
        return json.dumps(hits)

    def close(self):
        with suppress(BrokenPipeError):
            self.process.stdin.close()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        finally:
            self.process.stdout.close()


SYSTEM_CLASS = Mem0
