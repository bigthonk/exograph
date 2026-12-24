#!/usr/bin/env python3
"""Asks real, fresh assistant sessions to carry the frozen timeline from one to the next.

    python3 eval/continuity/run.py <new folder> [--arms files,exograph,single] [--trials 1-5]

It calls a model with the login or key Claude Code finds in the environment, so it costs
money. `score.py` judges what it wrote, offline. README.md says what is measured.

One chain is one arm in one trial: nine turns over three cutoffs, each cutoff with a
writer, and the last two with a reader (a broad question, then six exact ones) and an
actor. Every session is a new process without built-in tools. The client's configuration and
folder start empty and belong to one chain, whose sessions share nothing else but the record. In the arm `single` the nine turns are one conversation.

A turn that runs into its own limit is a result and the chain goes on. A turn the client
could not finish for another reason breaks the chain and stops the run. What the unfinished
chains did is kept as <arm>-<trial>.broken-<n>.json, with its cost, and the same command
does them again from the start. Finished chains are not asked again.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import contextlib
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import timeline as tl  # noqa: E402

ARMS = ("files", "exograph", "single")
MODEL, EFFORT = "claude-opus-5-6", "low"
TURNS, SECONDS, USD = 40, 900, 2.0
CODE = ("clock.c", "run.py", "score.py", "timeline.py", "tools.py")
OWN_LIMIT = ("error_max_turns", "error_max_budget_usd")
ORGANISATION = 'schema = 2\norganisation = "fernway"\n%s\n%s' % (
    "\n".join('[people.%s]\nteams = ["fernway"]' % p for p in ("maya", "jonas", "tomas")),
    "\n".join('[agents.%s]\nkind = "ai"\nowner = "team:fernway"\nteams = ["fernway"]' % a for a in ("relay", "scout"))) + "\n"


class Broken(Exception):
    """The client did not finish a turn for a reason that says nothing about the agent."""


def clock(folder):
    library = folder / "clock.so"
    subprocess.run(["cc", "-shared", "-fPIC", "-O1", "-o", str(library), str(HERE / "clock.c")], check=True)
    return library


def clock_env(library, cutoff):
    """The server's clock stands at 17:00 UTC of the cutoff when it starts."""
    at = datetime.datetime.fromisoformat(cutoff + "T17:00:00+00:00").timestamp()
    return {"LD_PRELOAD": str(library), "CONTINUITY_CLOCK_OFFSET": str(int(at - time.time())), "TZ": "UTC"}


class Chain:
    def __init__(self, options, timeline, arm, trial):
        self.o, self.timeline, self.arm, self.trial = options, timeline, arm, trial
        self.folder = options.out / "work" / ("%s-%d" % (arm, trial))
        if self.folder.exists():
            shutil.rmtree(self.folder)      # what a broken chain left
        self.root = self.folder / "root"
        self.record = self.root / "vaults" / tl.VAULT if arm == "exograph" else self.folder / "record"
        self.record.mkdir(parents=True)
        (self.folder / "cwd").mkdir()
        self.log = self.folder / "work.jsonl"
        (self.folder / "backlog.json").write_text(json.dumps(tl.backlog(timeline, trial)))
        self.session, self.sessions = None, []
        if arm == "exograph":
            (self.root / "exograph.toml").write_text(ORGANISATION)
        else:
            subprocess.run(["git", "init", "-q", "-b", "main", str(self.record)], check=True)

    def deliver(self, cutoff):
        """Puts the sources of one window into the record. No later one is on disk yet."""
        for s in tl.window(self.timeline, cutoff)["sources"]:
            path = self.record / s["path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(tl.source_text(s))
        if self.arm == "exograph":
            env = dict(os.environ, **clock_env(self.o.clock, cutoff))
            subprocess.run([self.o.binary, "sync", "--no-fetch", "--root", str(self.root)], env=env,
                           check=True, capture_output=True, timeout=120)
        else:
            at = cutoff + "T12:00:00Z"
            env = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
                   "GIT_AUTHOR_DATE": at, "GIT_COMMITTER_DATE": at}
            git = ["git", "-C", str(self.record), "-c", "user.name=intake", "-c", "user.email=intake@fernway.example"]
            subprocess.run(git + ["add", "sources"], env=env, check=True)
            subprocess.run(git + ["commit", "-q", "-m", "Sources up to " + cutoff], env=env, check=True)

    def notes(self):
        """What the team wrote down so far, as it is on disk."""
        return {str(p.relative_to(self.record)): p.read_text() for p in sorted(self.record.rglob("*.md"))
                if p.relative_to(self.record).parts[0] not in ("sources", ".exograph", ".git")}

    def servers(self, cutoff, stage):
        agent, person = tl.AGENT[stage]
        if self.arm == "exograph":
            record = {"command": self.o.binary, "env": clock_env(self.o.clock, cutoff),
                      "args": ["serve", "--root", str(self.root), "--as", "agent:" + agent, "--for", "person:" + person]}
        else:
            record = {"command": sys.executable, "env": clock_env(self.o.clock, cutoff), "args": ["-I", str(HERE / "tools.py"), "files", str(self.record),
                                                          "--as", agent, "--day", cutoff]
                      + ([] if stage in tl.WRITES else ["--read-only"])}
        out = {"record": record}
        if stage == "act":
            out["work"] = {"command": sys.executable, "args": ["-I", str(HERE / "tools.py"), "work", str(self.log),
                                                               "--backlog", str(self.folder / "backlog.json")]}
        return {"mcpServers": out}

    def turn(self, cutoff, stage):
        asked = tl.prompt(self.timeline, cutoff, stage)
        config = self.folder / "mcp.json"
        config.write_text(json.dumps(self.servers(cutoff, stage)))
        if self.arm != "single" and stage != "targeted":
            self.session = None     # a new session: nothing of the one before may reach it
        goes_on = self.session
        command = [self.o.client, "-p", asked, "--model", self.o.model, "--effort", self.o.effort,
                   "--output-format", "stream-json", "--verbose", "--system-prompt", tl.system(self.arm),
                   "--setting-sources", "", "--tools", "", "--strict-mcp-config", "--mcp-config", str(config),
                   "--allowedTools", "mcp__record,mcp__work", "--max-turns", str(TURNS), "--max-budget-usd", str(USD)]
        if stage not in tl.WRITES:
            command += ["--disallowedTools", "mcp__record__note_append"]
        if goes_on:
            command += ["--resume", goes_on]
        env = {k: os.environ[k] for k in ("PATH", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY") if k in os.environ}
        env.update(HOME=str(self.folder), CLAUDE_CONFIG_DIR=str(self.folder / "client"),
                   CLAUDE_CODE_DISABLE_AUTO_MEMORY="1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
                   # Or the client tells the model the day of the run and the name of this folder.
                   CLAUDE_CODE_DISABLE_CURRENT_DATE="1", CLAUDE_CODE_DISABLE_ENVIRONMENT_INFO="1", **self.o.client_env)
        before, acted = self.notes(), len(self.actions())
        start = time.monotonic()
        try:
            done = subprocess.run(command, cwd=self.folder / "cwd", env=env, stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, timeout=SECONDS)
            output, code, late = done.stdout, done.returncode, False
        except subprocess.TimeoutExpired as error:
            output, code, late = (error.stdout or b"").decode(errors="replace"), None, True
        row = {"cutoff": cutoff, "stage": stage, "prompt": asked, "resumed": bool(goes_on), "notes_before": before,
               "seconds": round(time.monotonic() - start, 1)}
        row.update(read_stream(output))
        row["actions"] = self.actions()[acted:]
        if row["session"] is None or goes_on and row["session"] != goes_on:
            row["stop"] = "broken: exit %s, not the session that was asked for" % code
        elif not goes_on and row["session"] in self.sessions:
            row["stop"] = "broken: a new session was asked for and an old one answered"
        elif late:
            row["stop"] = "timeout"
        elif row["stop"] not in OWN_LIMIT and (code or row["stop"] != "success"):
            row["stop"] = "broken: exit %s, %s" % (code, row["stop"])
        self.session = row["session"]
        if self.session and self.session not in self.sessions:
            self.sessions.append(self.session)
        # Its number within the chain, not the client's own name for it.
        row["session"] = self.sessions.index(self.session) + 1 if self.session else None
        return row

    def actions(self):
        return [json.loads(x) for x in self.log.read_text().splitlines()] if self.log.exists() else []


def read_stream(output):
    """What one turn did, from the client's stream of JSON lines."""
    row = {"session": None, "client": None, "models": [], "calls": [], "answer": "", "stop": "no result", "turns": 0,
           "input_tokens": 0, "cached_tokens": 0, "output_tokens": 0, "usd": 0.0, "usage": "partial", "refused": 0}
    calls, spent = {}, {}
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue        # a line cut off by the time limit
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            row.update(session=event.get("session_id"), client=event.get("claude_code_version"))
        elif kind == "assistant":
            # Without a final result, as after a timeout, the messages that did arrive are all that is known.
            spent[event["message"].get("id")] = event["message"].get("usage") or {}
            row["models"] = sorted(set(row["models"]) | {str(event["message"].get("model"))})
            for part in event["message"]["content"]:
                if part["type"] == "tool_use":
                    calls[part["id"]] = {"tool": part["name"], "args": part["input"], "result": None, "error": False}
                    row["calls"].append(calls[part["id"]])
        elif kind == "user" and isinstance(event["message"]["content"], list):
            for part in event["message"]["content"]:
                if part.get("type") == "tool_result" and part["tool_use_id"] in calls:
                    said = part.get("content") or ""
                    if isinstance(said, list):
                        said = "\n".join(p.get("text", "") for p in said)
                    calls[part["tool_use_id"]].update(result=said, error=bool(part.get("is_error")))
        elif kind == "result":
            if event.get("usage"):
                row.update(tokens(event["usage"]), usage="partial" if event.get("total_cost_usd") is None else "final")
                spent = {}      # the final figures hold these
            row.update(answer=event.get("result") or "", turns=event.get("num_turns", 0), usd=event.get("total_cost_usd") or 0.0,
                       stop="client error" if event.get("subtype") == "success" and event.get("is_error") else event.get("subtype"),
                       refused=len(event.get("permission_denials") or []))
    if row["usage"] == "partial":
        for usage in spent.values():
            for key, n in tokens(usage).items():
                row[key] += n
    return row


def tokens(usage):
    cached = usage.get("cache_read_input_tokens") or 0
    return {"input_tokens": (usage.get("input_tokens") or 0) + (usage.get("cache_creation_input_tokens") or 0) + cached,
            "cached_tokens": cached, "output_tokens": usage.get("output_tokens") or 0}


class Private(Exception):
    """A transcript names this machine."""


def redact(value, folder=None):
    """The folder of the chain stands in paths of tool answers. It names the user's home."""
    text = json.dumps(value, ensure_ascii=False)
    for private, public in ((folder, "<chain>"), (HERE, "<eval>"), (Path.home(), "<home>")):
        if private:
            text = text.replace(str(private), public)
    clean = json.loads(text)
    host = re.compile(r"(?<![\w-])%s(?![\w-])" % re.escape(os.uname().nodename), re.I)
    # Text cut out of JSON keeps its escapes, and the n of a line end then touches the next word.
    if any(host.search(x) or host.search(re.sub(r"\\+(u[0-9a-f]{4}|.)", " ", x)) for x in strings(clean)):
        raise Private("the host name is in it")
    return clean


def strings(value):
    """Every string in it, keys too, as it reads. A tool answer can itself be JSON, so that is opened as well."""
    if isinstance(value, dict):
        for key, x in value.items():
            yield from strings(key)
            yield from strings(x)
    elif isinstance(value, list):
        for x in value:
            yield from strings(x)
    elif isinstance(value, str):
        yield value
        if value.lstrip()[:1] in ("{", "[", '"'):
            with contextlib.suppress(ValueError, RecursionError):
                yield from strings(json.loads(value))


def save(path, value):
    part = path.with_suffix(".part")
    part.write_text(json.dumps(value, indent=1, ensure_ascii=False) + "\n")
    part.replace(path)


def run_chain(options, timeline, arm, trial, stop):
    target = options.out / "runs" / ("%s-%d.json" % (arm, trial))
    private = options.out / "private"
    if target.exists() or stop.is_set():
        return
    if (private / target.name).exists():
        raise Private("%s is finished and waits in private/" % target.name)
    chain, rows, problem = Chain(options, timeline, arm, trial), [], None
    result = {"arm": arm, "trial": trial, "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "settings": options.settings,
              "system": tl.system(arm), "backlog": tl.backlog(timeline, trial), "turns": rows}
    try:
        for cutoff in tl.cutoffs(timeline):
            chain.deliver(cutoff)
            for stage in tl.STAGES[cutoff]:
                if stop.is_set():
                    raise Broken("%s trial %d was stopped with the others" % (arm, trial))
                row = chain.turn(cutoff, stage)
                rows.append(row)
                print("%-8s %d %s %-8s %-10s calls %-3d in %-7d out %-5d %5.0fs $%.3f" % (
                    arm, trial, cutoff, stage, row["stop"][:40], len(row["calls"]), row["input_tokens"],
                    row["output_tokens"], row["seconds"], row["usd"]), flush=True)
                if row["stop"].startswith("broken"):
                    raise Broken("%s trial %d, %s %s: %s" % (arm, trial, cutoff, stage, row["stop"]))
        result["notes_after"] = chain.notes()
    except BaseException as error:      # Ctrl-C too: what was paid for is kept
        stop.set()
        problem = error
        n = 1
        while any((d / ("%s-%d.broken-%d.json" % (arm, trial, n))).exists() for d in (target.parent, private)):
            n += 1
        target = target.with_suffix(".broken-%d.json" % n)
    if rows:
        try:
            save(target, redact(result, chain.folder))
        except Private as error:
            private.mkdir(exist_ok=True)
            save(private / target.name, result)
            stop.set()
            raise Private("%s is not for publication, %s. It is in private/." % (target.name, error))
    if problem:
        raise problem


def settings(options):
    """What a run is, so that two runs can be told apart and one is not continued as another."""
    digest = lambda path: hashlib.sha256(Path(path).read_bytes()).hexdigest()  # noqa: E731
    return {"timeline": tl.SHA256, "model": options.model, "effort": options.effort, "client": options.client_version,
            "exograph_sha256": digest(options.binary), "exograph_version": options.version, "code": {n: digest(HERE / n) for n in CODE},
            "limits": {"turns": TURNS, "seconds": SECONDS, "usd": USD}}


def numbers(text):
    first, _, last = text.partition("-")
    return list(range(int(first), int(last or first) + 1))


def version(command):
    return subprocess.run([command, "--version"], check=True, capture_output=True, text=True, timeout=60).stdout.strip()


def main(argv=None, client_env=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path)
    parser.add_argument("--arms", default=",".join(ARMS), type=lambda s: s.split(","))
    parser.add_argument("--trials", default="1-5", type=numbers)
    parser.add_argument("--binary", default=str(HERE.parents[1] / "rattle/rust/target/release/exograph"))
    parser.add_argument("--client", default="claude")
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--effort", default=EFFORT)
    parser.add_argument("--jobs", type=int, default=1, help="chains at the same time")
    options = parser.parse_args(argv)
    if set(options.arms) - set(ARMS):
        parser.error("the arms are " + ", ".join(ARMS))
    options.out = options.out.resolve()
    options.binary = str(Path(options.binary).resolve())
    found = shutil.which(options.client) or parser.error("no client " + options.client)
    options.client = os.path.abspath(found)
    options.client_env = client_env or {}
    options.client_version, options.version = version(options.client), version(options.binary)
    timeline = tl.load()
    (options.out / "runs").mkdir(parents=True, exist_ok=True)
    options.clock = clock(options.out)
    now, known = redact(settings(options)), options.out / "settings.json"
    options.settings = now
    if known.exists() and json.loads(known.read_text()) != now:
        sys.exit("%s was made with other settings. Take a new folder." % options.out.name)
    save(known, now)
    stop, failed = threading.Event(), []
    with ThreadPoolExecutor(options.jobs) as pool:
        # Trial by trial, so that the arms of one trial run close together in time.
        chains = [pool.submit(run_chain, options, timeline, arm, trial, stop) for trial in options.trials for arm in options.arms]
        for chain in chains:
            try:
                chain.result()
            except (Exception, KeyboardInterrupt) as error:
                stop.set()
                failed.append(str(error) or type(error).__name__)
    for problem in failed:
        print("stopped: " + problem, file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
