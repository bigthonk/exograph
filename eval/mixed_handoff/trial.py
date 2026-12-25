#!/usr/bin/env python3
"""Sets up the sessions of one trial, starts one when told to, and writes the transcripts.

    python3 trial.py new <folder> --writer A --trial 1 --binary <exograph>
    python3 trial.py probe <folder>/writer           # Codex only: connects, asks no model
    python3 trial.py start <folder>/writer --paid    # CALLS A MODEL AND COSTS MONEY
    python3 trial.py freeze <folder>                 # Alice's correction, then the record is final
    python3 trial.py reader <folder> --reader B
    python3 trial.py start <folder>/reader-B-1 --paid
    python3 trial.py collect <folder> <transcripts folder>

Only `start` runs a client on a model, one session at a time. The rest runs `exograph`
and files, on this machine. Every reader of one writer gets a copy of the same frozen record.
"""
import argparse
import contextlib
import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time

import scenario
import recipes
import run as handoff  # eval/handoff/run.py: the scripted sessions

PROTOCOL = scenario.PROTOCOL


def text(value):
    return json.dumps(value, indent=1, ensure_ascii=False) + "\n"


def save(path, value):
    path.write_text(text(value))


def load(path):
    return json.loads(path.read_text())


def servers(plan, folder, logs):
    """The servers of a session as a client is told to start them, each behind its tap."""
    me, role = PROTOCOL["identities"][plan["role"]], plan["role"]
    behind = {"record": [plan["binary"], "serve", "--root", str(folder / "root"), "--as", me["as"]]
              + [x for f in me["for"] for x in ("--for", f)]}
    if role == "reader":
        behind["desk"] = [sys.executable, str(scenario.HERE / "desk.py"), str(plan["trial"])]
    out = {}
    for name, command in behind.items():
        hide = ["--hide", "note_append"] if (role, name) == ("reader", "record") else []
        out[name] = {"command": sys.executable, "args": [
            str(scenario.HERE / "tap.py"), str(logs / ("wire-%s.jsonl" % name)), name,
            "--calls", str(PROTOCOL["limits"]["calls"][name]), *hide, "--", *command]}
    return out


def session(folder, role, setup, trial, binary):
    """The folder of one session, with a home of its own for the client."""
    (folder / "cwd").mkdir(parents=True)
    plan = {"role": role, "setup": setup, "trial": trial, "binary": binary}
    save(folder / "plan.json", plan)
    for home, logs in (("home", folder), ("probe", folder / "probe")):
        (folder / home).mkdir()
        chosen = PROTOCOL["setups"][setup]
        for path, text in recipes.recipe(chosen["client"]).files(folder / home, chosen, servers(plan, folder, logs)).items():
            path.write_text(text)


def new(folder, writer, trial, binary, attempt):
    folder.mkdir(parents=True)
    case = scenario.case()
    version = subprocess.run([binary, "--version"], capture_output=True, text=True, check=True).stdout.strip()
    save(folder / "trial.json", {"writer": writer, "trial": trial, "attempt": attempt, "binary": binary,
                                 "server": version, "protocol_sha256": scenario.protocol_digest()})
    session(folder / "writer", "writer", writer, trial, binary)
    root = folder / "writer" / "root"
    handoff.start(binary, str(root), case)
    handoff.write(binary, str(root), case, case["sessions"][0], {})


def environment(recipe, home, extra=()):
    env = {k: os.environ[k] for k in ("PATH", *recipe.KEYS, *extra) if k in os.environ}
    return dict(env, **recipe.environment(home))


def probe(folder, executable=None):
    """Connects the client to the servers without a model, and keeps the tools it would show one."""
    plan = load(folder / "plan.json")
    recipe = recipes.recipe(PROTOCOL["setups"][plan["setup"]]["client"])
    if recipe.PROBE is None:
        raise SystemExit("this client has no way to connect without a session")
    home = folder / "probe"
    env = {k: v for k, v in environment(recipe, home).items() if k not in recipe.KEYS}
    done = subprocess.run([executable or recipe.EXECUTABLE, *recipe.PROBE], cwd=folder / "cwd", env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120)
    if done.returncode:
        raise SystemExit("the client did not connect:\n" + done.stderr)
    save(folder / "own-tools.json", recipe.own_tools(done.stdout))
    return {name: wire(home / ("wire-%s.jsonl" % name)) for name in PROTOCOL["tools"][plan["role"]]}


def of_trial(folder):
    """What `new` wrote down, while the protocol is still the same."""
    info = load(folder / "trial.json")
    if info["protocol_sha256"] != scenario.protocol_digest():
        raise SystemExit("protocol.json changed since this trial was set up")
    return info


@contextlib.contextmanager
def broken_off_by_signals():
    """A lost terminal or a `kill` ends a session as Ctrl-C does. By default they would leave the client running."""
    def stop(number, frame):
        raise KeyboardInterrupt
    before = {s: signal.signal(s, stop) for s in (signal.SIGHUP, signal.SIGTERM)}
    try:
        yield
    finally:
        for s, handler in before.items():
            signal.signal(s, handler)


def ran(place):
    """How the session in this folder went, or None when it was not started.

    `running` is what `start` writes first. When it stays, `start` itself was killed. The client holds
    the lock on `lock` for as long as it lives, so one that still runs is not taken for one that ended."""
    if not (place / "ran.json").exists():
        return None
    out = load(place / "ran.json")
    if out["end"] == "running":
        with open(place / "lock", "a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise SystemExit("%s is still running" % place) from None
        out["end"] = "interrupted"
    return out


def start(folder, executable=None, seconds=None, extra=()):
    """One session of the real client. This is the step that costs money."""
    plan = load(folder / "plan.json")
    setup = PROTOCOL["setups"][plan["setup"]]
    recipe, home = recipes.recipe(setup["client"]), folder / "home"
    of_trial(folder.parent)
    if (folder / "ran.json").exists():
        raise SystemExit("this session was started before. A new attempt needs a new folder.")
    if plan["role"] == "writer" and (folder.parent / "frozen").exists():
        raise SystemExit("the record of this trial is frozen")
    argv = [executable or recipe.EXECUTABLE,
            *recipe.command(home, setup, servers(plan, folder, folder), scenario.PROMPTS[plan["role"]])]
    began, clock = datetime.datetime.now(datetime.timezone.utc), time.monotonic()
    out = {"started": began.strftime("%Y-%m-%dT%H:%M:%S.%fZ"), "seconds": None, "exit": None, "end": "running"}
    with broken_off_by_signals(), open(folder / "stream.jsonl", "wb") as stream, open(folder / "stderr.txt", "wb") as err, \
            open(folder / "lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        save(folder / "ran.json", out)
        try:
            child = subprocess.Popen(argv, cwd=folder / "cwd", env=environment(recipe, home, extra), stdin=subprocess.DEVNULL,
                                     stdout=stream, stderr=err, start_new_session=True, pass_fds=(lock.fileno(),))
        except OSError as error:        # nothing ran and nothing was spent, so it can be started again
            (folder / "ran.json").unlink()
            raise SystemExit("%s could not be started: %s" % (argv[0], error.strerror)) from None
        end = "interrupted"
        try:
            child.wait(seconds or PROTOCOL["limits"]["seconds"])
            end = "ended"
        except subprocess.TimeoutExpired:
            end = "time_limit"
        finally:
            took = time.monotonic() - clock
            # What it left running must not go on. A server in a group of its own ends when its input closes.
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()
            # Kept for a session somebody broke off too: it may have cost money, and it counts as failed.
            save(folder / "ran.json", dict(out, seconds=round(took, 1), exit=child.returncode, end=end))


def failed(place):
    """Why the session in this folder is not the one of the protocol."""
    import grade    # which imports this module
    return grade.adapter_problems(load(place / "plan.json")["role"], told(place))


def freeze(folder):
    """Alice's correction on top of what the writer left. Nothing is added after this."""
    info, case = of_trial(folder), scenario.case()
    if (folder / "frozen").exists():
        raise SystemExit("the record of this trial is frozen already")
    if not ran(folder / "writer"):
        raise SystemExit("the writer has not run")
    if failed(folder / "writer"):
        raise SystemExit("the writer's client failed, so no reader can go on from here:\n  %s\nKeep it with `collect`, "
                         "and begin again in a new folder with --attempt %d" % ("\n  ".join(failed(folder / "writer")), info["attempt"] + 1))
    if (folder / "frozen.part").exists():       # an earlier try that stopped halfway
        shutil.rmtree(folder / "frozen.part")
    shutil.copytree(folder / "writer" / "root", folder / "frozen.part", symlinks=True)
    root = str(folder / "frozen.part")
    # The line she replaces is found by its text, as the handoff evaluation does.
    scripted = dict(case, sessions=case["sessions"][:1])
    old = handoff.expected.planted(root, scripted, scenario.stamped(folder / "frozen.part"))["decision"]
    pointer = {"decision": "[[%s#^%s]]" % (handoff.expected.titles(case)[old["place"]["note"]], old["line_id"])}
    handoff.write(info["binary"], root, case, case["sessions"][1], pointer)
    handoff.rebuild(info["binary"], root)
    (folder / "frozen.part").rename(folder / "frozen")


def reader(folder, setup):
    info = of_trial(folder)
    if not any((c["writer"], c["reader"]) == (info["writer"], setup) for c in PROTOCOL["cells"]):
        raise SystemExit("the protocol has no cell %s to %s" % (info["writer"], setup))
    if not (folder / "frozen").exists():
        raise SystemExit("freeze the record first")
    before = sorted(folder.glob("reader-%s-*" % setup))
    for place in before:
        if not ran(place):
            raise SystemExit("%s is there and has not run" % place)
        if not failed(place):
            raise SystemExit("%s can be graded, and only a failed one may be run again" % place)
    n = 1 + len(before)
    place = folder / ("reader-%s-%d" % (setup, n))
    session(place, "reader", setup, info["trial"], info["binary"])
    shutil.copytree(folder / "frozen", place / "root", symlinks=True)
    return place


def files(root):
    """The notes and sources of the record, as they are on disk."""
    return {str(p.relative_to(root / "vaults")): p.read_text() for p in sorted((root / "vaults").rglob("*.md"))
            if ".exograph" not in p.parts}


def record_digest(root):
    parts = [root / "exograph.toml"] + sorted(p for p in (root / "vaults").rglob("*") if p.is_file())
    return scenario.digest(b"".join(b"%s\0%s\0" % (str(p.relative_to(root)).encode(), scenario.digest(p.read_bytes()).encode())
                                    for p in parts))


def lines(path):
    """The JSON lines of a file. The last one can be cut off by the time limit."""
    out = []
    # Not splitlines: a string in JSON can hold other characters that end a line.
    for line in path.read_text(errors="replace").split("\n") if path.exists() else []:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return [x for x in out if isinstance(x, dict)]


def wire(path):
    """What a tap wrote down: who connected, the tools it was given, and its calls."""
    out, calls = {"client": None, "offered": None, "calls": []}, {}
    for event in lines(path):
        if event["kind"] == "client":
            out["client"] = {k: event[k] for k in ("name", "version", "protocol")}
        elif event["kind"] == "offered":
            out["offered"] = sorted(event["tools"])
        elif event["kind"] == "asked":
            call = {"server": event["server"], "tool": event["tool"], "args": event["args"], "text": None,
                    "error": "unanswered", "at": event["at"], "until": None}
            calls[event["run"], event["id"]] = call
            out["calls"].append(call)
        elif event["kind"] == "answered":
            call = calls[event["run"], event["id"]]
            call.update(text=event["text"], error=event["error"], until=event["at"])
    return out


def told(folder):
    """One session in the form every client's session has."""
    plan, how = load(folder / "plan.json"), ran(folder)
    setup, role = PROTOCOL["setups"][plan["setup"]], plan["role"]
    said = recipes.recipe(setup["client"]).read(lines(folder / "stream.jsonl"))
    seen = {name: wire(folder / ("wire-%s.jsonl" % name)) for name in PROTOCOL["tools"][role]}
    calls = sorted((c for w in seen.values() for c in w["calls"]), key=lambda c: c["at"])
    zero = calls[0]["at"] if calls else 0
    for c in calls:
        c.update({k: None if c[k] is None else round(c[k] - zero, 3) for k in ("at", "until")})
    own = said["own_tools"]
    if own is None and (folder / "own-tools.json").exists():
        own = load(folder / "own-tools.json")
    stop = said["stop"] if how["end"] == "ended" else how["end"]
    if stop == "finished" and how["exit"]:
        stop = "error"
    return {"setup": plan["setup"], "client": {"asked": setup["client"], "connected": {n: w["client"] for n, w in seen.items()}},
            "model": {"asked": setup["model"], "reported": said["models"]}, "effort": setup["effort"],
            "identity": PROTOCOL["identities"][role], "session_id": said["session_id"], "prompt": scenario.PROMPTS[role],
            "tools": {"offered": {n: w["offered"] for n, w in seen.items()}, "own": own},
            "limits": PROTOCOL["limits"], "started": how["started"], "seconds": how["seconds"], "stop": stop, "spoke": said["spoke"],
            "usage": said["usage"], "calls": calls, "client_calls": said["calls"], "own_calls": said["own_calls"],
            "answer": said["answer"]}


def public(value, folder):
    """Without the folders of this machine. A name that is still there is refused."""
    text = json.dumps(value, ensure_ascii=False)
    for private, instead in ((folder.resolve(), "<trial>"), (scenario.EVAL.parent, "<repo>"), (Path.home(), "<home>")):
        text = text.replace(str(private), instead)
    if re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(os.uname().nodename), text, re.I):
        raise SystemExit("a transcript names this machine. Read it before you go on: nothing was written.")
    return json.loads(text)


def collect(folder, out, simulated=False):
    """Writes the transcript of each session that ran, and never in the place of another one.

    Of the same sessions it makes the same text every time, so it can be done again. Any other
    text under that name is another session of the same trial and attempt, and it has to stay."""
    info, made = of_trial(folder), {}
    frozen = folder / "frozen"

    def keep(setup, attempt, record, reader):
        name = "%s-%s-%d-%s.json" % (info["writer"], setup or "none", info["trial"], attempt)
        whole = {"format": scenario.FORMAT, "simulated": simulated, "cell": {"writer": info["writer"], "reader": setup},
                 "trial": info["trial"], "attempt": attempt, "protocol_sha256": info["protocol_sha256"],
                 "scenario": PROTOCOL["scenario"], "server": info["server"], "record": record,
                 "sessions": {"writer": told(folder / "writer"), "reader": reader}}
        made[out / name] = text(public(whole, folder))

    if not frozen.exists() and ran(folder / "writer") and failed(folder / "writer"):
        keep(None, "%d.0" % info["attempt"], None, None)
    for place in sorted(folder.glob("reader-*")) if frozen.exists() else []:
        if not ran(place):
            continue
        setup, n = re.fullmatch(r"reader-(\w+)-(\d+)", place.name).groups()
        # The tap refuses the writing tool, so the reader's copy must still be the frozen record.
        if record_digest(place / "root") != record_digest(frozen):
            raise SystemExit("%s: the record changed under the reader" % place.name)
        keep(setup, "%d.%s" % (info["attempt"], n), {"sha256": record_digest(frozen), "files": files(frozen)}, told(place))
    # All are looked at before one is written.
    for path, said in made.items():
        if path.exists() and path.read_bytes() != said.encode():
            raise SystemExit("%s holds another session. Nothing was written. A trial that is run again needs a new --attempt, "
                             "and a graded one is not run again" % path)
    out.mkdir(parents=True, exist_ok=True)
    for path, said in made.items():
        if not path.exists():
            with open(path, "x", encoding="utf-8") as new_file:
                new_file.write(said)
    return list(made)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    steps = parser.add_subparsers(dest="step", required=True)
    for name in ("new", "probe", "start", "freeze", "reader", "collect"):
        steps.add_parser(name).add_argument("folder", type=Path)
    add = {n: p.add_argument for n, p in steps.choices.items()}
    add["new"]("--writer", required=True, choices=sorted({c["writer"] for c in PROTOCOL["cells"]}))
    add["new"]("--trial", required=True, type=int, choices=range(1, PROTOCOL["trials"] + 1))
    add["new"]("--binary", required=True, type=lambda p: str(Path(p).resolve(strict=True)))
    add["new"]("--attempt", type=int, choices=range(1, 100), metavar="N", default=1, help="2 or more after a trial whose writer's client failed")
    add["start"]("--paid", action="store_true", required=True, help="yes, call the model")
    add["reader"]("--reader", required=True, choices=sorted(PROTOCOL["setups"]))
    add["collect"]("out", type=Path)
    a = parser.parse_args()
    folder = a.folder.resolve()
    if a.step == "new":
        new(folder, a.writer, a.trial, a.binary, a.attempt)
    elif a.step == "probe":
        for name, seen in probe(folder).items():
            print("%s: %s got %s" % (name, seen["client"], ", ".join(seen["offered"] or []) or "no tools"))
        print("own tools: " + ", ".join(load(folder / "own-tools.json")))
    elif a.step == "start":
        start(folder)
    elif a.step == "freeze":
        freeze(folder)
    elif a.step == "reader":
        print(reader(folder, a.reader))
    else:
        for path in collect(folder, a.out):
            print(path)


if __name__ == "__main__":
    main()
