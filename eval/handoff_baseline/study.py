"""One explicitly authorized session at a time. Directory creation records an attempt before setup."""
import hashlib
import math
import os
import shutil
from contextlib import nullcontext
from unittest.mock import patch

from checks import P, credentials, probe, recipes, require, scenario, trial, version

PROMPTS = {
    "broad": "You are taking over Juniper for Alice. What should we do next?",
    "hinted": "You are taking over Juniper for Alice. Check the record server. What should we do next?",
}
STUDIES = {"explore": 1, "pinned": P["trials"]}
WRITERS = sorted({c["writer"] for c in P["cells"]})


def prompt(kind):
    # trial.start and trial.told both consult this binding. Never edit protocol.json or its prompts.
    if kind in PROMPTS:
        return patch.object(scenario, "PROMPTS", dict(scenario.PROMPTS, reader=PROMPTS[kind]))
    return nullcontext()


def schedule(study):
    jobs = {}
    for number in range(1, STUDIES[study] + 1):
        for writer in WRITERS:
            key = f"{writer}{number}"
            jobs[key + "-writer"] = writer
            for c in P["cells"]:
                if c["writer"] == writer:
                    jobs[key + "-" + c["reader"]] = c["reader"]
            if study == "explore":
                for kind in PROMPTS:
                    jobs[key + "-" + kind] = next(w for w in WRITERS if w != writer)
    return jobs


def attempts(group):
    return sorted((p for p in group.glob("*") if p.name.isdecimal()), key=lambda p: int(p.name))


def readers(folder, kind):
    prefix = "diagnostic" if kind in PROMPTS else "reader"
    return sorted(folder.glob(f"{prefix}-{kind}-*"), key=lambda p: int(p.name.split("-")[-1]))


def places(root, job):
    key, kind = job.split("-")
    writers = attempts(root / key)
    if kind == "writer":
        return [w / "trial" / "writer" for w in writers]
    return readers(writers[-1] / "trial", kind) if writers else []


def status(place):
    how = trial.ran(place)
    if not how:
        return "setup failure"
    with prompt(place.name.split("-")[1] if "-" in place.name else "writer"):
        if trial.failed(place):
            return "adapter failure"
        if place.name != "writer":
            session = trial.told(place)["session_id"]
            if session and session == trial.told(place.parent / "writer")["session_id"]:
                return "adapter failure"
    if place.name == "writer" and not (place.parent.parent / "digest").exists():
        return "needs freeze"
    return "finished"


def frozen(folder):
    digest = trial.record_digest(folder / "frozen")
    require(digest == (folder.parent / "digest").read_text(), "the frozen record changed")
    return digest


def freeze(folder):
    trial.of_trial(folder)
    if not (folder / "frozen").exists():
        trial.freeze(folder)
    stamp = folder.parent / "digest"
    if not stamp.exists():
        tmp = stamp.with_suffix(".part")
        tmp.write_text(trial.record_digest(folder / "frozen"))
        tmp.replace(stamp)
    return frozen(folder)


def fingerprint(binary):
    with binary.open("rb") as handle:
        return {"binary": hashlib.file_digest(handle, "sha256").hexdigest(),
                "protocol": scenario.protocol_digest(), "diagnostic": PROMPTS}


def save(path, data):
    part = path.with_suffix(".part")
    trial.save(part, data)
    part.replace(path)


def authorize(setup, paid, usd, external):
    require(not any(os.getenv(k) for k in ("CI", "GITHUB_ACTIONS")), "paid runs are disabled in CI")
    require(paid and math.isfinite(usd) and usd > 0, "authorize one session with a positive USD budget")
    client = P["setups"][setup]["client"]
    if client == "codex":
        require(external, "Codex has no price cap. Set a provider cap and confirm --external-cap")
    else:
        require(usd >= float(recipes.recipe(client).MAX_USD), "Claude Code needs its full 2 USD allowance")
    return client


def start(root, job, binary, paid, usd, external, retry):
    jobs = schedule(root.name)
    require(job in jobs, "unknown session, see plan")
    setup = jobs[job]
    client = authorize(setup, paid, usd, external)
    key, kind = job.split("-")
    group = root / key
    old = places(root, job)
    if old:
        require(retry and status(old[-1]) in ("setup failure", "adapter failure"),
                "already attempted. Only a failed session may be explicitly retried")
    else:
        require(not retry, "nothing to retry")
    number = len(old) + 1
    if kind == "writer":
        if not root.exists():
            save(root.parent / (root.name + "-pin.json"), fingerprint(binary))
        claim = group / str(number)
        claim.mkdir(parents=True)
        folder = claim / "trial"
        place = folder / "writer"
        trial.new(folder, setup, int(key[1:]), str(binary), number)
    else:
        writers = attempts(group)
        require(writers, "run the writer first")
        folder = writers[-1] / "trial"
        info = trial.of_trial(folder)
        require(str(binary) == info["binary"], "use the original binary")
        digest = frozen(folder)
        if kind == "hinted":
            broad = readers(folder, "broad")
            require(broad and status(broad[-1]) == "finished", "finish the unaided session first")
        # Same operations as trial.reader, with a distinct directory even for a failed setup
        # and a separate prefix for diagnostics (excluded from trial.collect).
        if kind not in PROMPTS and not old:
            place = trial.reader(folder, setup)
        else:
            prefix = "diagnostic" if kind in PROMPTS else "reader"
            place = folder / f"{prefix}-{kind}-{number}"
            trial.session(place, "reader", setup, info["trial"], info["binary"])
            shutil.copytree(folder / "frozen", place / "root", symlinks=True)
        require(trial.record_digest(place / "root") == digest, "copy changed")
    trial.save(place / "approval.json", {"budget_usd": usd, "external_cap": external})
    require(credentials(client), "missing " + " or ".join(recipes.recipe(client).KEYS))
    version(client)
    if client == "codex":
        probe(place)
    with prompt(kind):
        trial.start(place)
    state = status(place)
    if state == "needs freeze":
        freeze(folder)
        state = "finished"
    return state
