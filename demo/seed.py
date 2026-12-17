#!/usr/bin/env python3
"""Seeds the Larkspur scenario into an Exograph root and a plain-folder twin.

    python3 demo/seed.py --binary <exograph> --root <dir> [--twin <dir>] [--clones <dir>]
                         [--scenario demo/scenario/larkspur.json]

Python standard library only, 3.9 or later. Needs system git.

The root (contract version 2, docs/CONTRACT.md section 7):
  1. writes <root>/exograph.toml for the scenario's people, agents and repositories,
     each repository tracked at its release tag;
  2. writes the scenario's sources (meeting notes and the like) under
     vaults/<vault>/sources/ and commits them to that vault's git, as their author on
     their day, the way a person would add them;
  3. runs `exograph sync`: from local clones when --clones names a directory holding
     one clone per repository (cobra/, pflag/), else over https;
  4. for each step, starts one `exograph serve --root <root> --as <identity>
     [--for <identity>]...` over stdio, makes the step's planned reads (notes with
     `read`, code with `read` or `symbol`), reads the target note for its checksum, then
     calls `note_append`. So every write's read-set (`served`) is what the step planned,
     and nothing else; the seeder checks that and stops if it is not;
  5. runs `exograph sync --no-fetch` so that search and links see every line;
  6. writes <root>/seeded.json: for each observation key of the scenario, its vault,
     note, line id, the line as written, the write id, and each write's `served` set.
     Line ids depend on the day the seed runs (the server stamps that date on each line),
     so look them up here rather than copying them.

The twin (--twin) is the fair baseline for the tour's left column: a git repository
notes/ with one commit per source and one per write, authored by the writer on the
story day, with a `Chain:` trailer naming who the write was for and which agents acted.
A line holds only what the writer wrote, "- [category] text"; a replacing write edits
the old line in place, so the old value survives only in git history. organisation.toml
beside it lists the same people and agents as exograph.toml. This is the format of the
evaluation's baseline (eval/compare/seed2.py).

Exits non-zero on any failure.
"""
import argparse, json, os, select, shutil, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
CLIENT = {"name": "exograph-demo-seed", "version": "1"}
EMAIL = "%s@larkspur.example"
TIMEOUT = 60  # seconds for one server answer


class Fail(Exception):
    pass


# ---------------------------------------------------------------------------
# The scenario
# ---------------------------------------------------------------------------

def load(path):
    sc = json.load(open(path))
    check(sc)
    return sc


def check(sc):
    """The rules the scenario keeps: one current value per slot, no AI line without
    evidence, no seeder text."""
    people, agents = sc["people"], sc["agents"]
    idents = set("person:" + p for p in people) | set("agent:" + a for a in agents)
    keys, replaced = {}, set()
    for st in sc["steps"]:
        for x in [st["as"]] + st.get("for", []):
            if x not in idents:
                raise Fail("%s: unknown identity %s" % (st["id"], x))
        ap = st["append"]
        target = ap["vault"] + "/" + ap["note"]
        if target not in sc["notes"]:
            raise Fail("%s: note %s has no title in the scenario's notes" % (st["id"], target))
        ai = st["as"].startswith("agent:") and agents[st["as"][6:]]["kind"] == "ai"
        for o in ap["observations"]:
            k = o["key"]
            if k in keys:
                raise Fail("%s: key %s used twice" % (st["id"], k))
            if ai and "unsourced" in o:
                raise Fail("%s: %s is an AI line without a source" % (st["id"], k))
            if not (o.get("sources") or "code://" in o["text"] or o.get("unsourced")):
                raise Fail("%s: %s has no evidence" % (st["id"], k))
            if "planted" in o["text"] or "seed" in o["text"].lower():
                raise Fail("%s: %s carries seeder text" % (st["id"], k))
            s = o.get("supersedes")
            if s:
                if s not in keys:
                    raise Fail("%s: %s supersedes %s, which is not written before it" % (st["id"], k, s))
                if keys[s] != target:
                    raise Fail("%s: %s supersedes a line of another note" % (st["id"], k))
                if s in replaced:
                    raise Fail("%s: %s is replaced twice" % (st["id"], s))
                replaced.add(s)
            keys[k] = target


def ident_name(x):
    return x.split(":", 1)[1]


# ---------------------------------------------------------------------------
# One stdio MCP session
# ---------------------------------------------------------------------------

class Session:
    def __init__(self, argv):
        self.err = tempfile.TemporaryFile()
        self.argv = argv
        self.p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.err)
        self.buf = b""      # read with os.read, so select() sees every byte not yet parsed
        self.n = 0
        self._rq("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": CLIENT})
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _send(self, m):
        try:
            self.p.stdin.write((json.dumps(m) + "\n").encode())
            self.p.stdin.flush()
        except BrokenPipeError:
            raise Fail("the server exited: %s" % self._stderr())

    def _stderr(self):
        try:
            self.p.wait(2)
        except subprocess.TimeoutExpired:
            pass
        self.err.seek(0)
        return self.err.read().decode(errors="replace").strip()[-2000:]

    def _rq(self, method, params=None):
        self.n += 1
        m = {"jsonrpc": "2.0", "id": self.n, "method": method}
        if params is not None:
            m["params"] = params
        self._send(m)
        deadline = time.time() + TIMEOUT
        fd = self.p.stdout.fileno()
        while True:
            while b"\n" not in self.buf:
                left = deadline - time.time()
                if left <= 0 or not select.select([fd], [], [], left)[0]:
                    raise Fail("no answer to %s within %d s" % (method, TIMEOUT))
                chunk = os.read(fd, 1 << 16)
                if not chunk:
                    raise Fail("the server exited: %s" % self._stderr())
                self.buf += chunk
            line, self.buf = self.buf.split(b"\n", 1)
            if not line.strip():
                continue
            f = json.loads(line)
            if f.get("id") == self.n:
                return f

    def call(self, name, args):
        """The tool's JSON answer, or Fail with the tool's error."""
        f = self._rq("tools/call", {"name": name, "arguments": args})
        if "result" not in f:
            raise Fail("%s: %s" % (name, json.dumps(f.get("error"))))
        text = "\n".join(c.get("text", "") for c in f["result"].get("content", []))
        if f["result"].get("isError"):
            raise ToolError(text)
        return json.loads(text)

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(5)
        except Exception:
            self.p.kill()
        self.err.close()


class ToolError(Fail):
    def code(self):
        try:
            return json.loads(str(self))["error"]["code"]
        except Exception:
            return None


# ---------------------------------------------------------------------------
# The root
# ---------------------------------------------------------------------------

def git(cwd, *args, env=None):
    r = subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"] + list(args),
                       cwd=cwd, capture_output=True, text=True, env=env)
    if r.returncode:
        raise Fail("git %s in %s: %s" % (" ".join(args), cwd, r.stderr.strip()))
    return r.stdout


def git_env(name, day, n):
    when = "%sT%02d:%02d:00+0000" % (day, 9 + n // 60, n % 60)
    return dict(os.environ, GIT_AUTHOR_NAME=name, GIT_AUTHOR_EMAIL=EMAIL % name, GIT_AUTHOR_DATE=when,
                GIT_COMMITTER_NAME=name, GIT_COMMITTER_EMAIL=EMAIL % name, GIT_COMMITTER_DATE=when)


def repo_url(repo, clones):
    if not clones:
        return repo["url"]
    d = os.path.join(clones, repo["id"].rsplit("/", 1)[1])
    if not os.path.isdir(d):
        raise Fail("--clones: no clone of %s at %s" % (repo["id"], d))
    r = subprocess.run(["git", "-C", d, "rev-parse", "--verify", "-q", "refs/tags/%s^{commit}" % repo["ref"]],
                       capture_output=True, text=True)
    if r.returncode:
        raise Fail("--clones: %s has no tag %s" % (d, repo["ref"]))
    return "file://" + os.path.abspath(d)


def config_toml(sc, clones):
    out = ["# Written by demo/seed.py from demo/scenario/larkspur.json. Invented organisation.",
           "schema       = 2", 'organisation = "%s"' % sc["organisation"]]
    for p, d in sorted(sc["people"].items()):
        out += ["", "[people.%s]" % p]
        if d["teams"]:
            out.append("teams = %s" % json.dumps(d["teams"]))
    for a, d in sorted(sc["agents"].items()):
        out += ["", "[agents.%s]" % a, 'kind  = "%s"' % d["kind"], 'owner = "%s"' % d["owner"]]
        if d.get("teams"):
            out.append("teams = %s" % json.dumps(d["teams"]))
    for r in sc["repos"]:
        out += ["", "[[repo]]", 'url  = "%s"' % repo_url(r, clones), 'id   = "%s"' % r["id"],
                'refs = ["%s"]' % r["ref"]]
    return "\n".join(out) + "\n"


def source_text(s):
    return "---\ntitle: %s\ntype: source\ndate: %s\n---\n# %s\n\n%s\n" % (
        s["title"], s["day"], s["title"], "\n".join(s["body"]))


def write_sources(sc, vaults_dir):
    """Each source as a file under its vault's sources/, committed by the person who
    added it, on its day. A vault that has no git yet gets one."""
    for n, s in enumerate(sc["sources"]):
        vdir = os.path.join(vaults_dir, s["vault"])
        path = os.path.join(vdir, s["path"])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not os.path.isdir(os.path.join(vdir, ".git")):
            git(vdir, "-c", "init.defaultBranch=main", "init", "-q")
        with open(path, "w") as f:
            f.write(source_text(s))
        env = git_env(s["added_by"], s["day"], n)
        git(vdir, "add", s["path"], env=env)
        git(vdir, "commit", "-q", "-m", "Add %s" % s["title"], env=env)


def serve_argv(binary, root, step):
    argv = [binary, "serve", "--root", root, "--as", step["as"]]
    for x in step.get("for", []):
        argv += ["--for", x]
    return argv


def run_step(binary, root, sc, step, lines, log):
    ap = step["append"]
    vault, note = ap["vault"], ap["note"]
    meta = sc["notes"][vault + "/" + note]
    s = Session(serve_argv(binary, root, step))
    try:
        for r in step.get("reads", []):
            s.call("read", {"vault": r["vault"], "note": r["note"]})
        for c in step.get("code_reads", []):
            s.call(c["tool"], c["args"])
        checksum = None
        try:
            checksum = s.call("read", {"vault": vault, "note": note, "verbosity": "detailed"})["loc"]["checksum"]
        except ToolError as e:
            if e.code() != "not_found":
                raise
        obs = []
        for o in ap["observations"]:
            x = {"category": o["category"], "text": o["text"], "provenance": o["provenance"],
                 "date": o.get("date", step["day"])}
            for k in ("sources", "unsourced", "effective_from", "effective_to"):
                if k in o:
                    x[k] = o[k]
            if o.get("supersedes"):
                old = lines[o["supersedes"]]
                x["category"] = "supersedes"
                x["text"] = "%s; replaces [[%s#^%s]]" % (o["text"], sc["notes"][old["vault"] + "/" + old["note"]]["title"],
                                                        old["line_id"])
            obs.append(x)
        args = {"vault": vault, "note": note, "observations": obs, "verbosity": "detailed"}
        if checksum:
            args["expected_checksum"] = checksum
        else:
            args["title"] = meta["title"]
            if meta.get("type"):
                args["type"] = meta["type"]
        agent = sc["agents"].get(ident_name(step["as"])) if step["as"].startswith("agent:") else None
        if agent and agent.get("model"):
            args["model"] = agent["model"]
        got = s.call("note_append", args)
    finally:
        s.close()

    # The read-set is the planned reads plus the target note (read for its checksum).
    want = set((r["vault"], r["note"]) for r in step.get("reads", []))
    if checksum:
        want.add((vault, note))
    served = got.get("served", {})
    have = set((n["vault"], n["path"]) for n in served.get("notes", []))
    if have != want:
        raise Fail("%s: served notes %s, planned %s" % (step["id"], sorted(have), sorted(want)))
    if bool(step.get("code_reads")) != bool(served.get("code")):
        raise Fail("%s: served code %s, planned code reads %s" % (step["id"], served.get("code"), step.get("code_reads")))
    if len(got["written"]) != len(obs):
        raise Fail("%s: %d lines written, %d asked" % (step["id"], len(got["written"]), len(obs)))
    for o, w, text in zip(ap["observations"], got["written"], got.get("text", [None] * len(obs))):
        lines[o["key"]] = {"vault": vault, "note": note, "line_id": w["line_id"], "line_no": w["line"],
                           "line": text, "step": step["id"], "write_id": got["write_id"],
                           "author": got["author"]["id"], "chain": got["author"]["chain"],
                           "supersedes": o.get("supersedes")}
    log.append({"step": step["id"], "as": step["as"], "for": step.get("for", []), "vault": vault, "note": note,
                "write_id": got["write_id"], "served": served})
    return got


def seed_root(sc, binary, root, clones, quiet):
    if os.path.exists(os.path.join(root, "exograph.toml")):
        raise Fail("%s already holds an exograph.toml; remove the root to seed it again" % root)
    os.makedirs(root, exist_ok=True)
    t0 = time.time()
    with open(os.path.join(root, "exograph.toml"), "w") as f:
        f.write(config_toml(sc, clones))
    write_sources(sc, os.path.join(root, "vaults"))
    r = subprocess.run([binary, "sync", "--root", root], capture_output=True, text=True)
    report = None
    try:
        report = json.loads(r.stdout)
    except ValueError:
        pass
    if r.returncode or not report or not report.get("ok"):
        raise Fail("exograph sync failed (exit %d): %s %s" % (r.returncode, r.stdout[-1500:], r.stderr[-1500:]))
    for repo in report["repos"]:
        if repo.get("error") or repo.get("missing_refs"):
            raise Fail("sync of %s: %s, missing refs %s" % (repo["repo"], repo.get("error"), repo.get("missing_refs")))
    t_sync = time.time() - t0
    say(quiet, "sync: %d repositories in %.1f s (%s)" % (len(report["repos"]), t_sync, "local clones" if clones else "https"))

    lines, log = {}, []
    t1 = time.time()
    for step in sc["steps"]:
        got = run_step(binary, root, sc, step, lines, log)
        chain = " > ".join(step.get("for", []) + [step["as"]])
        say(quiet, "%s %-10s %-45s %-40s %d line(s), served %d note(s)" % (
            step["id"], step["day"], chain, step["append"]["vault"] + "/" + step["append"]["note"],
            len(got["written"]), len(got.get("served", {}).get("notes", []))))
    t_writes = time.time() - t1

    t2 = time.time()
    r = subprocess.run([binary, "sync", "--root", root, "--no-fetch"], capture_output=True, text=True)
    if r.returncode:
        raise Fail("exograph sync --no-fetch failed: %s" % r.stderr[-1500:])
    vault = json.loads(r.stdout).get("vault", {})
    if vault.get("defects"):
        raise Fail("the seeded vaults have %d defect(s)" % vault["defects"])
    t_index = time.time() - t2
    n = sum(len(s["append"]["observations"]) for s in sc["steps"])
    say(quiet, "writes: %d lines in %d sessions in %.1f s; index: %.1f s; vault %s" % (
        n, len(sc["steps"]), t_writes, t_index, json.dumps(vault, sort_keys=True)))
    with open(os.path.join(root, "seeded.json"), "w") as f:
        json.dump({"scenario": sc["name"], "lines": lines, "writes": log,
                   "seconds": {"sync": round(t_sync, 2), "writes": round(t_writes, 2), "index": round(t_index, 2)}},
                  f, indent=1, sort_keys=True)
        f.write("\n")


# ---------------------------------------------------------------------------
# The plain-folder twin
# ---------------------------------------------------------------------------

def roster_toml(sc):
    out = ["# The organisation behind the notes: the same people and agents Exograph is",
           "# configured with. Written by demo/seed.py.", 'organisation = "%s"' % sc["organisation"]]
    for p, d in sorted(sc["people"].items()):
        out += ["", "[people.%s]" % p, 'name = "%s"' % d["name"], 'kind = "human"', "teams = %s" % json.dumps(d["teams"])]
    for a, d in sorted(sc["agents"].items()):
        out += ["", "[agents.%s]" % a, 'kind = "%s"' % d["kind"], 'owner = "%s"' % d["owner"],
                "teams = %s" % json.dumps(d.get("teams", []))]
    return "\n".join(out) + "\n"


def seed_twin(sc, twin, quiet):
    notes = os.path.join(twin, "notes")
    if os.path.exists(notes):
        raise Fail("%s already exists; remove it to seed the twin again" % notes)
    os.makedirs(notes)
    with open(os.path.join(twin, "organisation.toml"), "w") as f:
        f.write(roster_toml(sc))
    git(notes, "-c", "init.defaultBranch=main", "init", "-q")
    # Sources and writes in story order; on one day, the sources first.
    events = [(s["day"], 0, i, "source", s) for i, s in enumerate(sc["sources"])]
    events += [(s["day"], 1, i, "step", s) for i, s in enumerate(sc["steps"])]
    events.sort(key=lambda e: e[:3])
    bodies = {}          # note path -> [[key, line]]
    per_day = {}
    for day, _, _, kind, e in events:
        n = per_day.get(day, 0)
        per_day[day] = n + 1
        if kind == "source":
            rel = os.path.join(e["vault"], e["path"])
            path = os.path.join(notes, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(source_text(e))
            env = git_env(e["added_by"], day, n)
            git(notes, "add", rel, env=env)
            git(notes, "commit", "-q", "-m", "Add %s" % rel, env=env)
            continue
        ap = e["append"]
        rel = os.path.join(ap["vault"], ap["note"])
        body = bodies.setdefault(rel, [])
        for o in ap["observations"]:
            line = "- [%s] %s" % (o["category"], o["text"])
            if o.get("supersedes"):
                pos = [i for i, (k, _) in enumerate(body) if k == o["supersedes"]]
                if len(pos) != 1:
                    raise Fail("twin: %s replaces %s, not found in %s" % (o["key"], o["supersedes"], rel))
                body[pos[0]] = [o["key"], line]
            else:
                body.append([o["key"], line])
        path = os.path.join(notes, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write("# %s\n\n" % sc["notes"][rel]["title"] + "".join(l + "\n" for _, l in body))
        writer = ident_name(e["as"])
        env = git_env(writer, day, n)
        msg = "Update %s\n\nChain: %s" % (rel, " > ".join(e.get("for", []) + [e["as"]]))
        git(notes, "add", rel, env=env)
        git(notes, "commit", "-q", "-m", msg, env=env)
    say(quiet, "twin: %d commits in %s" % (len(events), notes))


# ---------------------------------------------------------------------------

def say(quiet, msg):
    if not quiet:
        print(msg, flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--binary", required=True, help="the exograph binary")
    ap.add_argument("--root", required=True, help="the root to create; it must not hold an exograph.toml")
    ap.add_argument("--twin", help="also build the plain-folder twin in this directory")
    ap.add_argument("--clones", help="a directory with one local clone per repository (cobra/, pflag/)")
    ap.add_argument("--scenario", default=os.path.join(HERE, "scenario", "larkspur.json"))
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()
    if shutil.which("git") is None:
        print("seed.py: git is not on PATH", file=sys.stderr)
        return 1
    try:
        sc = load(a.scenario)
        t0 = time.time()
        seed_root(sc, os.path.abspath(a.binary), os.path.abspath(a.root),
                  os.path.abspath(a.clones) if a.clones else None, a.quiet)
        if a.twin:
            seed_twin(sc, os.path.abspath(a.twin), a.quiet)
        say(a.quiet, "seeded in %.1f s" % (time.time() - t0))
    except Fail as e:
        print("seed.py: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
