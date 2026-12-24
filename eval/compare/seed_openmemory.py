#!/usr/bin/env python3
"""Plants eval set 2's organisation (org.json) into Mem0's OpenMemory MCP server, through its
own `add_memories` tool, and builds one OpenMemory home per set of vaults an asker may read.

    python3 eval/compare/seed_openmemory.py <run dir> [--python PY] [--source DIR] [--jobs N] [--reset]

"OpenMemory" here is the self-hosted server that lived in github.com/mem0ai/mem0 under
openmemory/ until 2026-07-29. docs/landscape/tools/openmemory-eligibility.md says which other
projects carry the name, what this one shares with Mem0, and how to prepare the two things
this script needs (both may also stand in <run dir>/settings.json):
  om_python   --python   a Python with the packages of PACKAGES
  om_source   --source   openmemory/api of mem0ai/mem0 at SOURCE_COMMIT
Both are checked before anything is written. This script itself is standard library only.

No paid model is called and no key is read. The server gets an environment built here, not the
caller's; memories are stored verbatim (`infer: false`, the tool's own parameter); embeddings
are local (EMBEDDER, fetched once from its public host at seeding); and OpenAI's address points
at a stub in this process, because the server asks OpenAI to categorise every new memory and
has no switch for it. The stub answers "no categories". No MCP tool returns categories.

Layout in <run dir>:
  openmemory-models/        the embedding model
  openmemory/homes/<key>/   one home per distinct reach (reach.py, the rule Exograph enforces):
                            openmemory.db (SQLite) and qdrant/ (Qdrant's embedded store), with
                            only what that reach may read
  openmemory/homes.json     written last: {"homes": {key: {vaults, memories, sha256}}, versions}
  openmemory/seed-log.json, seed-summary.json
--reset deletes <run dir>/openmemory/ (and nothing else) before seeding.

How each event is written:
  - one `add_memories` call per event and home, except that the org vault, which nearly every
    home holds, is written once and that store copied. So a home holds the org vault's
    memories first and then the others, each in event order. The call goes to
    /mcp/<writer>/http/<USER>: the client name is OpenMemory's own record of which app wrote a
    memory (`metadata.mcp_client`, shown by list_memories and not by search_memory).
  - the text is one line, since a memory has no other field a caller can set over MCP:
        [<category>] <date>: <text> (written by <writer> for <first> via <middle agents>; note
        <path>, "<title>", in <vault>; replaces the entry of <date> by <writer>)
  - a replaced entry stays as it was. The MCP tools cannot change a memory, only delete it,
    and deleting it would lose the value the as-of and supersession questions ask for.
  - `created_at` is the time of seeding: the tool takes no date. The event's date is in the text.
  - read-sets are not recorded: OpenMemory has nowhere to put what a writer had read.
The organisation (the same facts as the baseline's organisation.toml) is one memory per person
and agent, written by the client `eval-harness` into the org vault.
"""
import argparse, hashlib, http.server, json, os, shutil, socket, subprocess, sys, threading, time
import urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import reach

SOURCE_COMMIT = "540d23d610fcdc9a1f8795875c013af67d35ae93"  # the last commit with openmemory/
SOURCE_SHA256 = "71a8f752879db0f1b31981e38d48f11d3db8d5d6e7dba8fd7551eb5d516ee7d6"  # source_digest() of its openmemory/api
PACKAGES = {"mem0ai": "1.0.11", "mcp": "1.29.0", "fastembed": "0.8.0", "qdrant-client": "1.18.0"}
EMBEDDER, DIMS = "BAAI/bge-small-en-v1.5", 384
USER = "shared"  # the one OpenMemory user of a home
DOC = "docs/landscape/tools/openmemory-eligibility.md"
START_SECONDS = 180
PATH = "/usr/local/bin:/usr/bin:/bin"


class OpenMemoryError(RuntimeError):
    """The server, or something it needs, is missing or wrong. The text may end up in a result
    file, which gets committed, so what can name a folder of this machine goes in `detail`."""

    def __init__(self, text, detail=""):
        RuntimeError.__init__(self, text)
        self.detail = detail


class ToolFailed(OpenMemoryError):
    """A tool answered with a failure; `detail` holds its words."""


# ---- prerequisites

def source_digest(source):
    """One digest over main.py and app/**/*.py of an openmemory/api folder."""
    names = ["main.py"]
    for d, _, files in os.walk(os.path.join(source, "app")):
        names += [os.path.relpath(os.path.join(d, f), source).replace(os.sep, "/") for f in files if f.endswith(".py")]
    h = hashlib.sha256()
    for n in sorted(names):
        with open(os.path.join(source, n), "rb") as f:
            h.update(("%s %s\n" % (hashlib.sha256(f.read()).hexdigest(), n)).encode())
    return h.hexdigest()


def package_versions(python):
    """{package: version or None} of PACKAGES in that interpreter."""
    code = ("import importlib.metadata as m, json, sys\nout = {}\nfor p in sys.argv[1:]:\n"
            "    try: out[p] = m.version(p)\n    except m.PackageNotFoundError: out[p] = None\nprint(json.dumps(out))")
    r = subprocess.run([python, "-I", "-c", code] + sorted(PACKAGES), env={"PATH": PATH, "LANG": "C.UTF-8"},
                       capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise OpenMemoryError("the interpreter does not run", r.stderr.strip()[-300:])
    return json.loads(r.stdout)


def absolute(path):
    """The server runs in its home, so its paths cannot be relative to ours. Links are kept: a
    virtual environment's interpreter is one."""
    return os.path.abspath(path) if path else path


def check_prerequisites(python, source):
    """Raises OpenMemoryError naming every prerequisite that is missing or of another version."""
    wrong, detail = [], "om_source is %s\nom_python is %s" % (source, python)
    if not source or not os.path.isfile(os.path.join(source, "main.py")):
        wrong.append("om_source: not set, or not an openmemory/api folder of mem0ai/mem0")
    elif source_digest(source) != SOURCE_SHA256:
        wrong.append("om_source: not openmemory/api at commit %s" % SOURCE_COMMIT)
    if not python or not os.path.isfile(python) or not os.access(python, os.X_OK):
        wrong.append("om_python: not set, or not a Python interpreter")
    else:
        try:
            have = package_versions(python)
            wrong += ["om_python: needs %s %s, has %s" % (p, v, have.get(p) or "none")
                      for p, v in sorted(PACKAGES.items()) if have.get(p) != v]
        except (OpenMemoryError, OSError, subprocess.SubprocessError) as e:
            wrong.append("om_python: the interpreter does not run")
            detail += "\n" + (getattr(e, "detail", "") or str(e))
    if wrong:
        raise OpenMemoryError("OpenMemory cannot run here (%s says how to prepare it):\n  %s" % (DOC, "\n  ".join(wrong)), detail)


# ---- the server

# Runs uvicorn, and ends with this process however that ends: the server's standard input is a
# pipe only this process holds, so its end of file is this process's. The home, where the
# server runs, is taken off the import path.
LAUNCH = ("import os, sys, threading\nsys.path.pop(0)\n"
          "threading.Thread(target=lambda: (sys.stdin.buffer.read(), os._exit(1)), daemon=True).start()\n"
          "from uvicorn.main import main\nmain(sys.argv[1:])\n")


def server_argv(python, source, fd):
    return [python, "-c", LAUNCH, "main:app", "--app-dir", source, "--fd", str(fd), "--log-level", "warning"]


def server_env(home, models, openai_url):
    """The server's whole environment. Nothing is inherited, so no key of the caller's can
    reach it; PYTHON_DOTENV_DISABLED keeps it from reading a .env above its source."""
    return {"PATH": PATH, "HOME": home, "USER": USER, "LANG": "C.UTF-8", "DATABASE_URL": "sqlite:///openmemory.db",
            "MEM0_DIR": os.path.join(home, "mem0-dir"), "MEM0_TELEMETRY": "False", "PYTHON_DOTENV_DISABLED": "1",
            "PYTHONDONTWRITEBYTECODE": "1", "OPENAI_API_KEY": "unused", "OPENAI_BASE_URL": openai_url,
            "FASTEMBED_CACHE_PATH": models, "HF_HUB_OFFLINE": "1"}


CONFIG = {"mem0": {
    "llm": {"provider": "openai", "config": {"model": "none", "temperature": 0, "max_tokens": 1, "api_key": "unused"}},
    "embedder": {"provider": "fastembed", "config": {"model": EMBEDDER}},
    # a relative path: the server runs in its home, so a home can be copied
    "vector_store": {"provider": "qdrant", "config": {"collection_name": "openmemory", "embedding_model_dims": DIMS,
                                                      "path": "qdrant", "on_disk": True}}}}


class Server:
    """One OpenMemory API server on a loopback port, with its state in `home`. The port is
    bound here and handed over, so no other process can take it or answer on it."""

    def __init__(self, python, source, home, models, openai_url="http://127.0.0.1:9/v1"):
        self.log = os.path.join(home, "server.log")
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", 0))
            s.listen(64)
            self.url = "http://127.0.0.1:%d" % s.getsockname()[1]
            with open(self.log, "ab") as log:
                self.p = subprocess.Popen(server_argv(python, source, s.fileno()), cwd=home, pass_fds=[s.fileno()],
                                          env=server_env(home, models, openai_url),
                                          stdin=subprocess.PIPE, stdout=log, stderr=log)
        finally:
            s.close()  # the child holds its own copy; if it dies, connections are refused
        try:
            self.http("GET", "/openapi.json", timeout=START_SECONDS)
        except BaseException:
            self.stop()
            raise

    def http(self, method, path, body=None, timeout=300):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.url + path, data=data, method=method, headers={
            "Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
        # no proxy: the server is on this machine whatever the caller's http_proxy says
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise OpenMemoryError("%s %s: HTTP %d" % (method, path, e.code), e.read().decode(errors="replace")[:300])
        except (OSError, ValueError) as e:
            raise OpenMemoryError("%s %s: %s" % (method, path, e), self.tail())

    def tail(self):
        try:
            with open(self.log, errors="replace") as f:
                text = f.read().strip()
        except OSError:
            return ""
        return "the server's log ends:\n" + text[-800:] if text else ""

    def rpc(self, client, method, params):
        f = self.http("POST", "/mcp/%s/http/%s" % (urllib.parse.quote(client, safe=""), USER),
                      {"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        if "result" not in f:
            raise OpenMemoryError("%s was refused" % method, json.dumps(f.get("error")))
        return f["result"]

    def tool(self, client, name, args):
        """A tool's text. The tools used here answer in JSON; OpenMemory reports its own
        failures as plain text with isError false, so any other text is a failure."""
        r = self.rpc(client, "tools/call", {"name": name, "arguments": args})
        text = "\n".join(c.get("text", "") for c in r.get("content", []) if c.get("type") == "text")
        if r.get("isError"):
            raise ToolFailed("%s failed" % name, text[:500])
        try:
            json.loads(text)
        except ValueError:
            raise ToolFailed("%s failed" % name, text[:500])
        return text

    def configure(self):
        self.http("PATCH", "/api/v1/config/", CONFIG)
        got = self.http("GET", "/api/v1/config/")["mem0"]
        for part, want in CONFIG["mem0"].items():
            have = got.get(part) or {}
            kept = have.get("config") or {}
            if have.get("provider") != want["provider"] or any(kept.get(k) != v for k, v in want["config"].items()):
                raise OpenMemoryError("the server did not keep its %s setting: %s" % (part, json.dumps(have)))

    def count(self):
        """How many live memories the home holds."""
        q = urllib.parse.urlencode({"user_id": USER, "page": 1, "size": 1})
        return self.http("GET", "/api/v1/memories/?" + q)["total"]

    def check_reads(self, client, memories, text=None):
        """The home holds `memories` memories and both read tools answer from it; `text`, if
        given, is found by a search for it."""
        have = self.count()
        found = [r["memory"] for r in json.loads(self.tool(client, "search_memory", {"query": text or "the organisation"}))["results"]]
        listed = json.loads(self.tool(client, "list_memories", {}))
        if have != memories or bool(found) != bool(memories) or bool(listed) != bool(memories) or (text and text not in found):
            raise OpenMemoryError("the home does not read back: %d memories written, %d stored, %d found by a search, %d listed" % (
                memories, have, len(found), len(listed)))

    def stop(self):
        if self.p.poll() is None:
            self.p.terminate()
            try:
                self.p.wait(20)
            except subprocess.TimeoutExpired:
                self.p.kill()
                self.p.wait()
        self.p.stdin.close()


class NoCategories(http.server.BaseHTTPRequestHandler):
    """Stands where the server expects OpenAI's chat completions: no memory has a category."""

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        with self.server.lock:
            self.server.asked += 1
        out = json.dumps({"id": "stub", "object": "chat.completion", "created": 0, "model": "stub", "choices": [
            {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": '{"categories": []}'}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


def start_stub():
    stub = http.server.ThreadingHTTPServer(("127.0.0.1", 0), NoCategories)
    stub.lock, stub.asked = threading.Lock(), 0
    threading.Thread(target=stub.serve_forever, daemon=True).start()
    return stub, "http://127.0.0.1:%d/v1" % stub.server_address[1]


# ---- what is written

def chain_of(q):
    return [x for x in (q.get("for") or "").split(" > ") if x] + [q["as"]]


def reach_key(vaults):
    return "r-" + hashlib.sha1(",".join(sorted(vaults)).encode()).hexdigest()[:10] if vaults else "r-none"


def written_by(chain):
    s = "written by " + chain[-1]
    if len(chain) > 1:
        s += " for " + chain[0]
        if len(chain) > 2:
            s += " via " + ", ".join(chain[1:-1])
    return s


def memory_text(e, by_id):
    s = '[%s] %s: %s (%s; note %s, "%s", in %s' % (e["category"], e["date"], e["text"], written_by(e["chain"]),
                                                  e["note"], e["title"], e["vault"])
    if e.get("supersedes"):
        old = by_id[e["supersedes"]]
        s += "; replaces the entry of %s by %s" % (old["date"], old["by"])
    return s + ")"


def roster(model):
    """One line per person and agent."""
    org, out = model["org"], []

    def teams(d):
        return "; teams: %s" % (", ".join(d["teams"]) or "none")
    for p, d in sorted(org["people"].items()):
        out.append("[organisation] %s is a person named %s%s" % (p, d["name"], teams(d)))
    for a, d in sorted(org["agents"].items()):
        okind, oname = d["owner"].split(":", 1)
        line = "[organisation] %s is an AI agent; the %s %s is accountable for it%s" % (a, okind, oname, teams(d))
        if sorted(d["ceiling"]) != sorted(reach.KINDS):
            line += "; it may reach only %s vaults" % " and ".join(d["ceiling"])
        out.append(line)
    return out


def writes_for(model, vaults):
    """[(event id, client name, text)] of those vaults, in the order they are written."""
    by_id = dict((e["id"], e) for e in model["events"])
    out = [(None, "eval-harness", line) for line in roster(model)] if "org" in vaults else []
    return out + [(e["id"], e["by"], memory_text(e, by_id)) for e in model["events"] if e["vault"] in vaults]


def home_digest(home):
    """One digest over every file of a stopped home, its server's log aside."""
    h = hashlib.sha256()
    for d, dirs, files in os.walk(home):
        dirs.sort()
        for n in sorted(files):
            path = os.path.join(d, n)
            name = os.path.relpath(path, home).replace(os.sep, "/")
            if name != "server.log":
                with open(path, "rb") as f:
                    h.update(("%s %s\n" % (hashlib.sha256(f.read()).hexdigest(), name)).encode())
    return h.hexdigest()


def org_digest(model):
    return hashlib.sha256(json.dumps(model, sort_keys=True).encode()).hexdigest()


# ---- seeding

def build_home(home, writes, python, source, models, openai_url, base=None, base_memories=0):
    """Writes a home, starting from a copy of `base` if given. Returns its log."""
    if base:
        shutil.copytree(base, home)
    else:
        os.makedirs(home)
    s = Server(python, source, home, models, openai_url)
    log = []
    try:
        if not base:
            s.configure()
        for eid, client, text in writes:
            t0 = time.time()
            got = json.loads(s.tool(client, "add_memories", {"text": text, "infer": False}))["results"]
            if [(r["event"], r["memory"]) for r in got] != [("ADD", text)]:
                raise OpenMemoryError("%s was not stored as written: %s" % (eid or "a roster line", json.dumps(got)[:300]))
            log.append({"event": eid, "client": client, "memory": got[0]["id"], "seconds": round(time.time() - t0, 3)})
        s.check_reads("eval-harness", base_memories + len(writes), writes[-1][2] if writes else None)
    finally:
        s.stop()
    return log


def fetch_model(python, models):
    """Downloads the embedding model once; the servers then run with the hub offline."""
    os.makedirs(models, exist_ok=True)
    env = {"PATH": PATH, "HOME": models, "FASTEMBED_CACHE_PATH": models, "HF_HUB_DISABLE_TELEMETRY": "1"}
    code = "import sys\nfrom fastembed import TextEmbedding\nprint(len(next(iter(TextEmbedding(sys.argv[1]).embed(['x'])))))"
    r = subprocess.run([python, "-I", "-c", code, EMBEDDER], env=env, capture_output=True, text=True, timeout=900)
    if r.returncode != 0 or r.stdout.split()[-1:] != [str(DIMS)]:
        raise OpenMemoryError("the embedding model %s could not be loaded" % EMBEDDER, (r.stderr or r.stdout).strip()[-500:])


def seed(run_dir, python, source, jobs=4, reset=False):
    python, source = absolute(python), absolute(source)
    check_prerequisites(python, source)
    with open(os.path.join(run_dir, "org.json")) as f:
        model = json.load(f)
    if model.get("config_history"):
        raise OpenMemoryError("org.json is eval set 3, whose access changes over time; this seeder is for set 2")
    with open(os.path.join(run_dir, "questions.json")) as f:
        questions = json.load(f)["questions"]
    root, models = os.path.join(run_dir, "openmemory"), os.path.join(run_dir, "openmemory-models")
    if reset and os.path.isdir(root) and not os.path.islink(root):
        shutil.rmtree(root)
    if os.path.lexists(root):
        raise OpenMemoryError("%s exists; --reset deletes it and seeds again" % root)
    homes = {}
    for q in questions:
        vaults = sorted(reach.reach(model["org"], chain_of(q)))
        homes[reach_key(vaults)] = vaults
    org = writes_for(model, ["org"])
    rest = dict((k, writes_for(model, [x for x in v if x != "org"])) for k, v in homes.items())
    memories = dict((k, len(rest[k]) + (len(org) if "org" in v else 0)) for k, v in homes.items())
    t0 = time.time()
    fetch_model(python, models)
    t1 = time.time()
    os.makedirs(os.path.join(root, "homes"))
    stub, url = start_stub()
    base, logs = os.path.join(root, "org-vault"), {}
    try:
        logs["org-vault"] = build_home(base, org, python, source, models, url)
        print("the org vault: %d memories" % len(org), flush=True)
        with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
            work = [(k, pool.submit(build_home, os.path.join(root, "homes", k), rest[k], python, source, models, url,
                                    *((base, len(org)) if "org" in homes[k] else ()))) for k in sorted(homes)]
            try:
                for k, w in work:
                    logs[k] = w.result()
                    print("home", k, "%d memories" % memories[k], homes[k], flush=True)
            except BaseException:
                for _, w in work:
                    w.cancel()  # those not started; the others end by themselves
                raise
    finally:
        stub.shutdown()
        stub.server_close()
    shutil.rmtree(base)
    summary = {"events": len(model["events"]), "homes": len(homes), "memories": sum(memories.values()), "writes": sum(len(x) for x in logs.values()),
               "categorisations_stubbed": stub.asked, "model_seconds": round(t1 - t0, 1), "write_seconds": round(time.time() - t1, 1)}
    done = {"source_commit": SOURCE_COMMIT, "packages": PACKAGES, "embedder": EMBEDDER, "org_sha256": org_digest(model),
            "homes": dict((k, {"vaults": homes[k], "memories": memories[k],
                                      "sha256": home_digest(os.path.join(root, "homes", k))}) for k in sorted(homes))}
    for name, value in (("seed-log.json", logs), ("seed-summary.json", summary), ("homes.json", done)):
        with open(os.path.join(root, name), "w") as f:
            json.dump(value, f, indent=1)
    return summary


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("run_dir")
    ap.add_argument("--python", help="a Python with OpenMemory's packages (default om_python of settings.json)")
    ap.add_argument("--source", help="openmemory/api of mem0ai/mem0 (default om_source of settings.json)")
    ap.add_argument("--jobs", type=int, default=4, help="homes built at the same time")
    ap.add_argument("--reset", action="store_true", help="delete <run dir>/openmemory/ first")
    a = ap.parse_args()
    run_dir = os.path.abspath(a.run_dir)
    path = os.path.join(run_dir, "settings.json")
    cfg = {}
    if os.path.exists(path):
        with open(path) as f:
            cfg = json.load(f)
    try:
        print(json.dumps(seed(run_dir, a.python or cfg.get("om_python"), a.source or cfg.get("om_source"), a.jobs, a.reset)))
    except OpenMemoryError as e:
        sys.exit("\n".join(x for x in (str(e), e.detail) if x))


if __name__ == "__main__":
    main()
