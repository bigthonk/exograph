#!/usr/bin/env python3
"""Scores whether a second engineer can tell why an approach was rejected in review.

    python3 eval/forge_sources/run.py [--binary target/debug/exograph]
                                      [--tools examples/import/target/debug/examples] [--out report.json] [--keep DIR]

Python standard library and git. No model, no network, no account: the forge is three files
in `fixture/`, the repository a `git fast-import` stream beside them. README.md has the
story and what the result does not show.

In a temporary root, for each reading of the forge in turn (`case.json`), the mirror's
main branch is first put where it was on that day, and then:

1. `render.py` turns the export into a Markdown collection, and `examples/import/plan` and
   `examples/import/apply` copy it into `sources/forge/` of the team's vault. The copy
   must add exactly the files of the wordings that are new, and change no file there;
2. the same export is rendered and copied again, which must change nothing at all;
3. the linker (`link.py`) records the stage's lines for a person, as her assistant, and is
   run again, which must write nothing; the note may only have grown at its end;
4. `engineer.py`, another process and another person, is given the questions as text and
   nothing else. Each answer must be exactly the citation `expected.py` works out from
   the files: the line, its author, the file of the one wording of the one comment it
   rests on, the line it replaced with the wording that one rested on, and the commit it
   is pinned to with the code there;
5. a further process asks for the lines of each category, the source files that hold a
   phrase and whether the mirror has a commit, and these are compared with the case.

After the last reading a fork with colliding thread numbers is imported into a second
team vault. Two readers with different access resolve the same references. A join by
number alone must produce wrong attributions for both an issue and a pull request.

The index is deleted and rebuilt and the engineers must get the same
answers; the answers given after the first reading must be wrong by the last one's key
wherever the case says they changed; what the forge dropped must still be in the vault;
each fact of the rationale is looked for in the commit messages and diffs of the mirror,
by the server and by git itself; and a copy of the root whose linker does not look first
must end with duplicate lines.

Exits 1 when any of that does not hold. Calls and response bytes are measured, not judged.
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import engineer  # noqa: E402
import expected  # noqa: E402
import link  # noqa: E402
import render  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
handoff, mcp, session = engineer.handoff, engineer.mcp, expected.session
# Where the commits the case names are in fixture/history.fi.
REFS = {"start": "refs/heads/main~1", "first": "refs/pull/14/first", "head": "refs/pull/14/head",
        "merged": "refs/heads/main"}


GIT_NEEDED = (2, 32)       # the first Git that can be told to read no configuration but the repository's


def git_process(directory, *args, **kwargs):
    """Git as it is with no configuration of the person's or the machine's: what it does
    must depend on the repository alone. `directory` is the repository itself, named
    outright, so that no setting about finding one applies."""
    # Nothing of Git's comes in from the environment either: not configuration given there
    # (GIT_CONFIG_COUNT and its keys, GIT_CONFIG_PARAMETERS), a diff program, a directory.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k == "GIT_EXEC_PATH"}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               GIT_ATTR_NOSYSTEM="1", LC_ALL="C")
    # The person's attributes file can call a file binary; the repository has none of its own.
    return subprocess.run(["git", "-c", "core.attributesFile=" + os.devnull, "--git-dir=" + directory, *args],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, **kwargs)


def git(directory, *args, **kwargs):
    done = git_process(directory, *args, **kwargs)
    if done.returncode != 0:
        raise RuntimeError("git %s: status %d: %s" % (" ".join(args), done.returncode, done.stderr.decode()[-500:]))
    return done.stdout.decode()


def git_version():
    """The version of Git as a tuple of numbers, or None when it cannot be read."""
    found = re.match(r"git version (\d+)\.(\d+)", subprocess.run(
        ["git", "--version"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout.decode())
    return tuple(int(n) for n in found.groups()) if found else None


def load():
    with open(os.path.join(HERE, "case.json"), encoding="utf-8") as f:
        case = json.load(f)
    exports = {}
    for stage in case["stages"]:
        with open(os.path.join(HERE, "fixture", stage["export"]), encoding="utf-8") as f:
            exports[stage["export"]] = json.load(f)
    return case, exports


# ---- the root ----

def config(case):
    lines = ["schema = 2", "organisation = %s" % json.dumps(case["organisation"])]
    for name, person in case["people"].items():
        lines += ["", "[people.%s]" % name, "teams = %s" % json.dumps(person["teams"])]
    for name, agent in case["agents"].items():
        lines += ["", "[agents.%s]" % name, "kind = %s" % json.dumps(agent["kind"]),
                  "owner = %s" % json.dumps(agent["owner"])]
    lines += ["", "[[repo]]", "id = %s" % json.dumps(case["repository"]),
              "url = %s" % json.dumps("https://" + case["repository"]), 'refs = ["HEAD"]']
    return "\n".join(lines) + "\n"


def history(directory):
    """The whole of fixture/history.fi as a bare repository: name -> commit id. Each named
    commit also gets a ref, `refs/reading/<name>`, so that a fetch can ask for it."""
    os.makedirs(directory)
    git(directory, "init", "-q", "--bare", "-b", "main", "--object-format=sha1")
    with open(os.path.join(HERE, "fixture", "history.fi"), "rb") as stream:
        git(directory, "fast-import", "--quiet", "--done", stdin=stream)
    ids = {name: git(directory, "rev-parse", ref).strip() for name, ref in REFS.items()}
    for name, commit in ids.items():
        git(directory, "update-ref", "refs/reading/" + name, commit)
    return ids


def fetch(mirror, whole, name):
    """Put the mirror's main branch where a fetch on the day of a reading would leave it.
    Only what that commit reaches comes along, as with a clone of the branch."""
    git(mirror, "fetch", "-q", whole, "+refs/reading/%s:refs/heads/main" % name)


def sync(binary, root):
    done = subprocess.run([binary, "sync", "--root", root, "--no-fetch"],
                          capture_output=True, text=True, timeout=handoff.LIMIT)
    if done.returncode != 0:
        raise RuntimeError("exograph sync failed: %s%s" % (done.stdout, done.stderr))


def start(binary, work, case):
    """A root with the team's empty vault and an empty mirror, and the whole history beside
    it to fetch from. The mirror only ever gets the main branch, as a clone would, so the
    pull request's two heads are never in it."""
    root = os.path.join(work, "root")
    os.makedirs(vault_of(root, case))
    with open(os.path.join(root, "exograph.toml"), "w") as f:
        f.write(config(case))
    whole = os.path.join(work, "history.git")
    ids = history(whole)
    if ids != case["commits"]:
        raise RuntimeError("fixture/history.fi gives %r, the case names %r" % (ids, case["commits"]))
    mirror = os.path.join(root, "mirrors", *(case["repository"] + ".git").split("/"))
    os.makedirs(mirror)
    git(mirror, "init", "-q", "--bare", "-b", "main", "--object-format=sha1")
    return root, mirror, whole


def vault_of(root, case):
    return os.path.join(root, "vaults", *case["vault"].split("/"))


def rebuild(binary, root):
    index = os.path.join(root, "index")
    if not os.listdir(index):
        raise RuntimeError("%s is empty: there is no index to delete" % index)
    shutil.rmtree(index)
    sync(binary, root)


# ---- one reading of the forge ----

def tree(directory):
    """path -> (SHA-256, time of last change), for every file under a directory."""
    out = {}
    for base, _, names in os.walk(directory):
        for name in names:
            path = os.path.join(base, name)
            with open(path, "rb") as f:
                digest = hashlib.sha256(f.read()).hexdigest()
            out[os.path.relpath(path, directory).replace(os.sep, "/")] = (digest, os.stat(path).st_mtime_ns)
    return out


def copy(tools, collection, vault, name):
    """#377 and #378: plan the copy of a collection into sources/<name>/, then make it."""
    plan = subprocess.run([os.path.join(tools, "import"), collection, vault, name], capture_output=True)
    if plan.returncode != 0:
        raise RuntimeError("examples/import failed: %s" % plan.stderr.decode()[-600:])
    done = subprocess.run([os.path.join(tools, "import-apply"), "-", collection, vault, "--copy"],
                          input=plan.stdout, capture_output=True)
    if done.returncode != 0:
        raise RuntimeError("examples/import/apply refused the copy (status %d): %s%s" % (
            done.returncode, done.stdout.decode()[-1200:], done.stderr.decode()[-600:]))


def is_manifest(path, case):
    name = path[len(case["collection"]) + 1:]
    return "/" not in name and name.startswith("import-") and name.endswith(".json")


def item_in(path, case, export):
    """`forge/example.test/juniper/webhooks/pull-14/review-4001/<revision>.md` -> `pull-14/review-4001`."""
    prefix = "%s/%s/%s/" % (case["collection"], export["forge"], export["repository"])
    if not path.startswith(prefix):
        raise RuntimeError("%s is not under %s" % (path, prefix))
    return path[len(prefix):].rsplit("/", 1)[0]


def refresh(tools, case, export, collection, vault):
    """Render one export, copy it into the vault, and say what that did to `sources/`:
    (problems, the files added that are no manifest, the manifests added, item -> path)."""
    problems = []
    files, current = render.render(export)
    render.write(files, collection)
    originals, sources = tree(collection), os.path.join(vault, "sources")
    before = tree(sources)
    copy(tools, collection, vault, case["collection"])
    after = tree(sources)
    if tree(collection) != originals:
        problems.append("the copy changed the collection it read")
    problems += ["the copy changed or removed %s, which was in the vault" % p
                 for p in sorted(before) if after.get(p) != before[p]]
    added = sorted(set(after) - set(before))
    notes = [p for p in added if not is_manifest(p, case)]
    under = {"%s/%s" % (case["collection"], p): content for p, content in files.items()}
    if notes != sorted(set(under) - set(before)):
        problems.append("the copy added %r; new in this reading were %r" % (notes, sorted(set(under) - set(before))))
    problems += ["%s is not the rendered file byte for byte" % p for p in notes
                 if p in under and after[p][0] != hashlib.sha256(under[p]).hexdigest()]
    return problems, notes, [p for p in added if is_manifest(p, case)], current


def write(binary, root, case, stages, blind=False):
    """One session of the linker, as the assistant of the person it records for."""
    who = case["writer"]
    server = mcp.Server(binary, root, ["--as", who["as"]] + [x for f in who["for"] for x in ("--for", f)],
                        check_shapes=True)
    timer = handoff.kill_after(handoff.LIMIT, server)
    try:
        server.handshake(who["client"]["name"], who["client"]["version"])
        wrote = link.link(server, case, stages, blind)
    finally:
        code = server.close()
        timer.cancel()
        if code != 0:
            raise RuntimeError("the linker's server exited with status %r" % code)
    unknown = unlisted(server.violations)
    if unknown:
        raise RuntimeError("the linker's server answered against the contract: %s" % "; ".join(unknown))
    return wrote


def unlisted(violations):
    """The answers against the contract that are not a difference already written down
    (`eval/session.py`, KNOWN: `note_append` answers with a `vault` field)."""
    known = [message for _, message, _ in session.KNOWN]
    return [v for v in violations if not any(v.endswith(": " + message) for message in known)]


def engineer_process(binary, root, task):
    done = subprocess.run([sys.executable, os.path.join(HERE, "engineer.py"), "--binary", binary, "--root", root],
                          input=json.dumps(task), capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError("the engineer failed: %s" % done.stderr[-2000:])
    return json.loads(done.stdout)


def ask(binary, root, case):
    """Two new processes, each with a new server. The first gets who it is and the questions
    as text, and nothing else. The second, which answers no question, gets the probes: the
    categories, the phrases and the commits to look for."""
    out = engineer_process(binary, root, dict(case["reader"], questions=[q["text"] for q in case["questions"]]))
    if len(out["answers"]) != len(case["questions"]):
        raise RuntimeError("%d questions, %d answers" % (len(case["questions"]), len(out["answers"])))
    for q, a in zip(case["questions"], out["answers"]):
        a["id"] = q["id"]
    probes = engineer_process(binary, root, dict(case["reader"], probes={
        "kinds": case["kinds"], "vault": case["vault"], "repository": case["repository"],
        "commits": sorted(case["commits"].values()),
        "phrases": expected.probed(case)}))
    return dict(probes, answers=out["answers"], violations=out["violations"] + probes["violations"])


# ---- the score ----

def differences(want, got, path=""):
    """Where two JSON values differ, as readable lines."""
    if isinstance(want, dict) and isinstance(got, dict):
        return [d for k in sorted(set(want) | set(got))
                for d in differences(want.get(k), got.get(k), "%s.%s" % (path, k) if path else k)]
    if isinstance(want, list) and isinstance(got, list) and len(want) == len(got):
        return [d for i, (w, g) in enumerate(zip(want, got)) for d in differences(w, g, "%s[%d]" % (path, i))]
    return [] if want == got else ["%s: expected %s, got %s" % (path, json.dumps(want)[:300], json.dumps(got)[:300])]


def score(want, answer):
    """What is wrong with one answer; nothing when it is exactly the expected citations."""
    order = lambda lines: sorted(lines, key=lambda l: l["line_id"])     # noqa: E731
    want_ids, got_ids = [[l["line_id"] for l in order(x)] for x in (want, answer["lines"])]
    if want_ids != got_ids:
        said = "; ".join(l["place"]["text"] for l in answer["lines"]) or "unknown"
        return ["expected the lines %r, got %r: %s" % (want_ids, got_ids, said[:400])]
    if not want and not answer["passed_over_lines"]:
        return ["unknown, but the search returned no line that shares some of the question's words: "
                "it was not put to the test"]
    return differences(order(want), order(answer["lines"]))


def score_all(want, answers):
    """question id -> what is wrong with its answer."""
    got = {a["id"]: a for a in answers}
    return {q: score(want[q], got[q]) for q in want}


def in_git(mirror, phrase):
    """The commits of a repository whose message holds a phrase, and those whose diff does,
    whatever its case: what `git log -p` shows, and so all that Git alone can give back."""
    commits = git(mirror, "log", "--all", "--format=%H").split()
    said = {"messages": lambda c: git(mirror, "log", "-1", "--format=%B", c),
            "diffs": lambda c: git(mirror, "show", "--format=", c)}
    return {where: sorted(c for c in commits if phrase.lower() in text(c).lower()) for where, text in said.items()}


def has(mirror, commit):
    """Does a repository have a commit? Git is asked what the object is and answers
    `<id> commit <size>` or `<id> missing`. A Git that fails says neither, and that is a
    failure, not an absent commit."""
    done = git_process(mirror, "cat-file", "--batch-check", input=(commit + "\n").encode())
    said = done.stdout.decode().split()
    if done.returncode != 0 or done.stderr or len(said) < 2 or said[0] != commit:
        raise RuntimeError("git could not say whether %s has %s: status %d: %s %s" % (
            mirror, commit, done.returncode, done.stdout.decode()[-200:], done.stderr.decode()[-500:]))
    return said[1] == "commit"


def judge(root, mirror, case, exports, at, days, out):
    """The problems of what the engineer got after stage `at`, and the wrong answers."""
    stage = case["stages"][at]
    want = expected.answers(root, case, exports, at, days)
    wrong = score_all(want, out["answers"])
    problems = ["%s: %s" % (q, p) for q, ps in wrong.items() for p in ps]
    promised = expected.hits(root, case, exports, at, days)
    problems += ["%s: search left out %r" % (a["id"], sorted(set(promised[a["id"]]) - set(a["held"])))
                 for a in out["answers"] if set(promised[a["id"]]) - set(a["held"])]
    problems += ["kinds: " + d for d in differences(expected.kinds(root, case, exports, at, days), out["kinds"])]
    problems += misplaced(expected.source_hits(root, case, exports, at), out["phrases"])
    for name, commit in case["commits"].items():
        there = name in stage["in_the_mirror"]
        if out["commits"][commit] != there or has(mirror, commit) != there:
            problems.append("the %s commit %s: the case says the mirror %s it, the server says %r, git says %r" % (
                name, commit[:12], "has" if there else "lacks", out["commits"][commit], has(mirror, commit)))
    problems += in_commits(mirror, case, stage, out)
    problems += ["engineer: " + v for v in out["violations"]]
    return problems, wrong


def in_commits(mirror, case, stage, out):
    """Each fact's phrase must be in the messages and diffs of exactly the commits the case
    names, of those the mirror has at this reading: by the server's search and by git."""
    problems = []
    for f in case["facts"]:
        want = {where: sorted(case["commits"][name] for name in f["git"][where] if name in stage["in_the_mirror"])
                for where in ("messages", "diffs")}
        served = {where: out["phrases"][f["phrase"]][where] for where in ("messages", "diffs")}
        plain = in_git(mirror, f["phrase"])
        if served != want or plain != want:
            problems.append("fact %s: %r should be in the commits %r; the server finds %r, git %r" % (
                f["id"], f["phrase"], want, served, plain))
    return problems


def misplaced(want, phrases):
    """Phrases that `search` finds in other source files than the ones that hold them. A file
    copied twice, or one the index lost, shows here."""
    return ["%r is in the source files %r, search finds it in %r" % (phrase, paths, phrases[phrase]["sources"])
            for phrase, paths in want.items() if phrases[phrase]["sources"] != paths]


def without_sizes(value):
    """What the engineer was served, without the byte count of each response: two answers
    that say the same are the same, however the server spaced them."""
    if isinstance(value, dict):
        return {k: without_sizes(v) for k, v in value.items() if k != "bytes"}
    return [without_sizes(v) for v in value] if isinstance(value, list) else value


def places(lines, phrase):
    """Where an answer has a phrase: in the `line` that holds now, in a `source` it cites,
    in the `code` at its pin, in the line it `replaced`, or in a `replaced_source`."""
    said = {"line": [l["place"]["text"] for l in lines],
            "source": [s["text"] or "" for l in lines for s in l["sources"]],
            "code": [a["pinned"] or "" for l in lines for a in l["anchors"]],
            "replaced": [(r["place"] or {}).get("text") or "" for l in lines for r in l["replaces"]],
            "replaced_source": [s["text"] or "" for l in lines for r in l["replaces"] for s in r["sources"] or []]}
    return [where for where, texts in said.items() if any(phrase.lower() in t.lower() for t in texts)]


def compare_with_git(mirror, case, out):
    """Each fact of the rationale: where in the engineer's last answer is it, and in which
    commits? What the reviewer corrected must be only in what was replaced, and what she
    corrected it to in the line that holds now and in its source. That the server finds a
    fact in those commits and no other is judged at each reading."""
    problems, rows = [], []
    answers = {a["id"]: a for a in out["answers"]}
    for f in case["facts"]:
        linked = places(answers[f["question"]]["lines"], f["phrase"])
        if sorted(linked) != sorted(f["in"]):
            problems.append("fact %s: %r should be in %r of the answer to %r, and is in %r" % (
                f["id"], f["phrase"], f["in"], f["question"], linked))
        rows.append({"id": f["id"], "what": f["what"], "phrase": f["phrase"], "linked": linked,
                     "git": in_git(mirror, f["phrase"])})
    return problems, rows


def number_only(answer, threads):
    """Broken control: keep the real citation, join it to every project with this number."""
    number = answer["affects"].rsplit("/", 1)[1]
    return [dict(answer, affects=t) for t in threads if t.rsplit("/", 1)[1] == number]


def quote_only(claim, answers):
    """Broken control: answer the upstream wait from the visible copy alone."""
    before = answers["quoted"]["upstream"]["seconds"]
    after = answers["corrected"]["upstream"]["seconds"]
    if claim["seconds"] != before or claim["seconds"] == after:
        raise RuntimeError("quote-only control must pass before the edit and fail afterwards")
    return {"claim": claim, "rejected": differences(after, claim["seconds"], "upstream.seconds")[0]}


def ask_identity(binary, root, case, exports, dispatch):
    readers, controls = {}, {}
    for person in ("sam", "lee"):
        task = {**case["reader"], "as": "person:" + person, "identity": case["identity"]["questions"]}
        out = engineer_process(binary, root, task)
        if out["violations"]:
            raise RuntimeError("identity: %s" % out["violations"])
        got = out["identity"]
        want = expected.identities(case, exports, dispatch, person)
        if got != want:
            raise RuntimeError("identity (%s): %s" % (person, differences(want, got)))
        readers[person] = out
        if person == "sam":
            for key in ("link", "copy"):
                joined = number_only(got["answers"][key], got["threads"])
                right = want["answers"][key]
                if len(joined) != 2 or right not in joined:
                    raise RuntimeError("identity: expected a real match and a same-number decoy for " + key)
                wrong, = [claim for claim in joined if claim != right]
                controls[key] = {"claim": wrong, "rejected": differences(right, wrong)[0]}
    return readers, controls


def run(binary, tools, work):
    """The report. What stops the run halfway is a problem like any other, and what was
    found before it stays in the report."""
    case, exports = load()
    report = {"case": case["id"], "stages": [], "problems": []}
    try:
        unfit = expected.check_case(case, exports)
        if unfit:
            report["problems"] += ["the case: " + p for p in unfit]
        else:
            score_case(binary, tools, work, case, exports, report)
    except Exception as e:
        traceback.print_exc()
        report["problems"].append("%s: %s" % (type(e).__name__, e))
    return report


def score_case(binary, tools, work, case, exports, report):
    problems, stages = report["problems"], report["stages"]
    linked, outs, days = [], [], {str(datetime.date.today())}
    root, mirror, whole = start(binary, work, case)
    vault = vault_of(root, case)
    note = os.path.join(vault, *case["note"]["path"].split("/"))

    def note_bytes():
        if not os.path.exists(note):
            return b""
        with open(note, "rb") as f:
            return f.read()

    for at, stage in enumerate(case["stages"]):
        name, export = "reading %d (%s)" % (at + 1, stage["export"]), exports[stage["export"]]
        fetch(mirror, whole, stage["main"])
        found, added, manifests, current = refresh(tools, case, export, os.path.join(work, "collection-%d" % at), vault)
        problems += ["%s: %s" % (name, p) for p in found]
        new = sorted(item_in(p, case, export) for p in added)
        if new != sorted(stage["new"]):
            problems.append("%s: new wordings of %r, the case expects %r" % (name, new, sorted(stage["new"])))
        found, again, more, same = refresh(tools, case, export, os.path.join(work, "collection-%d-again" % at), vault)
        problems += ["%s, again: %s" % (name, p) for p in found]
        if again or more or same != current:
            found.append("the second copy added %r" % (again + more))
            problems.append("%s, again: %s" % (name, found[-1]))
        copied_again = "nothing" if not found else "NOT THE SAME"
        sync(binary, root)

        linked.append((stage, current))
        before = note_bytes()
        wrote = write(binary, root, case, linked)
        days.add(str(datetime.date.today()))
        after = note_bytes()
        if wrote != len(stage["lines"]):
            problems.append("%s: the linker wrote %d lines, the stage has %d" % (name, wrote, len(stage["lines"])))
        if not after.startswith(before):
            problems.append("%s: the linker's write changed what the note already held" % name)
        rewrote = write(binary, root, case, linked)
        if rewrote or note_bytes() != after:
            problems.append("%s, again: the linker wrote %d lines and should have written none" % (name, rewrote))
            copied_again = "NOT THE SAME"
        twice = link.duplicates(after.decode())
        problems += ["%s: the note holds a line twice: %s" % (name, t[:120]) for t in twice]

        out = ask(binary, root, case)
        found, wrong = judge(root, mirror, case, exports, at, days, out)
        problems += ["%s: %s" % (name, p) for p in found]
        outs.append(out)
        stages.append({
            "export": stage["export"], "new": new, "manifests": len(manifests), "lines_written": wrote,
            "again": copied_again,
            "questions": [{"id": a["id"], "text": q["text"], "right": not wrong[a["id"]],
                           "lines": [l["place"]["text"] for l in a["lines"]],
                           "cites": [s["target"] for l in a["lines"] for s in l["sources"]],
                           "calls": len(a["calls"]), "response_bytes": sum(c["bytes"] for c in a["calls"])}
                          for q, a in zip(case["questions"], out["answers"])],
            "kinds": out["kinds"]["counts"], "engineer": out})

    last = len(case["stages"]) - 1
    identity = case["identity"]
    with open(os.path.join(HERE, "fixture", identity["export"]), encoding="utf-8") as f:
        dispatch = json.load(f)
    other = vault_of(root, identity)
    os.makedirs(other)
    for attempt in range(2):
        found, added, manifests, _ = refresh(tools, case, dispatch, os.path.join(work, "dispatch-%d" % attempt), other)
        problems += ["dispatch: " + p for p in found]
        if attempt and (added or manifests):
            problems.append("dispatch: the repeat copy added files")
    sync(binary, root)
    readers, controls = ask_identity(binary, root, case, exports, dispatch)
    report["identity"] = readers
    report["number_only"] = controls
    claim = readers["lee"]["identity"]["answers"]["corrected"]["quote"]
    report["quote_only"] = quote_only(claim, readers["sam"]["identity"]["answers"])

    rebuild(binary, root)
    replay, _ = ask_identity(binary, root, case, exports, dispatch)
    same = (without_sizes(ask(binary, root, case)) == without_sizes(outs[last])
            and without_sizes(replay) == without_sizes(readers))
    if not same:
        problems.append("the answers after deleting and rebuilding the index are not the same")

    # The key of the last reading must tell the readings apart, or it proves nothing.
    want = expected.answers(root, case, exports, last, days)
    stale = score_all(want, outs[0]["answers"])
    changed = sorted(q["id"] for q in case["questions"] if q["expect"][0] != q["expect"][last])
    if sorted(q for q, ps in stale.items() if ps) != changed:
        problems.append("the first reading's answers are wrong by the last one's key for %r; the case says %r changed" % (
            sorted(q for q, ps in stale.items() if ps), changed))

    held = tree(os.path.join(vault, "sources"))
    final = {"%s/%s" % (case["collection"], p) for p in render.render(exports[case["stages"][last]["export"]])[0]}
    kept = sorted(item_in(p, case, exports[case["stages"][last]["export"]])
                  for p in held if p not in final and not is_manifest(p, case))
    if kept != sorted(case["kept_after_the_forge_dropped_it"]):
        problems.append("kept after the forge dropped it: %r, the case expects %r" % (
            kept, sorted(case["kept_after_the_forge_dropped_it"])))

    found, facts = compare_with_git(mirror, case, outs[last])
    problems += found

    blind = os.path.join(work, "blind")
    shutil.copytree(root, blind, symlinks=True)
    total = sum(len(s["lines"]) for s in case["stages"])
    wrote = write(binary, blind, case, linked, blind=True)
    with open(os.path.join(vault_of(blind, case), *case["note"]["path"].split("/")), encoding="utf-8") as f:
        twice = link.duplicates(f.read())
    if wrote != total or len(twice) != total:
        problems.append("control: a linker that does not look first wrote %d lines and left %d of %d twice; "
                        "the check for duplicates was not put to the test" % (wrote, len(twice), total))

    report.update(same_after_rebuild=same, kept=kept, facts=facts, blind_duplicates=len(twice),
                  commits={name: has(mirror, c) for name, c in case["commits"].items()})


def show(result):
    for at, stage in enumerate(result.get("stages", [])):
        print("reading %d, %s: %d new wordings copied, %d lines recorded; the same again: %s" % (
            at + 1, stage["export"], len(stage["new"]), stage["lines_written"], stage["again"]))
        for r in stage["questions"]:
            print("  %-5s %-48s %2d calls %7d bytes" % (
                "right" if r["right"] else "WRONG", r["text"][:48], r["calls"], r["response_bytes"]))
            for l in r["lines"] or ["(unknown)"]:
                print("        %s" % (l if len(l) < 150 else l[:147] + "..."))
            for c in r["cites"]:
                print("          cites %s" % c)
        print("  lines by category: %s" % ", ".join("%s %d" % kv for kv in sorted(stage["kinds"].items())))
    for person, out in result.get("identity", {}).items():
        print("identity as %s (%d visible revisions):" % (person, len(out["identity"]["visible"])))
        for key, a in out["identity"]["answers"].items():
            if a["status"] == "traced":
                local = a["local"]
                policy = "%ds" % local["seconds"] if local["status"] == "adopted" else local["status"]
                print("  %s: quoted %ds, upstream %ds, local %s" % (
                    key, a["quote"]["seconds"], a["upstream"]["seconds"], policy))
            else:
                print("  %s: %s" % (key, a["origin"]["note"] + " affects " + a["affects"]
                                     if "origin" in a else a["status"]))
    if "quote_only" in result:
        print("  rejected quote-only answer: " + result["quote_only"]["rejected"])
    for key, control in result.get("number_only", {}).items():
        print("  rejected number-only join for %s: %s" % (key, control["rejected"]))
    if "facts" in result:
        print("the rationale, linked and from Git alone (%s after rebuilding the index):" % (
            "the same answers" if result["same_after_rebuild"] else "DIFFERENT ANSWERS"))
        for f in result["facts"]:
            git_has = ["the %s of %s" % (where[:-1], c[:12]) for where in ("messages", "diffs") for c in f["git"][where]]
            print("  %-44s %-28r linked: %-27s git: %s" % (
                f["what"], f["phrase"], ", ".join(f["linked"]) or "NOWHERE", ", ".join(git_has) or "nowhere"))
        print("in the mirror: %s" % ", ".join("%s %s" % (n, "yes" if there else "no")
                                               for n, there in result["commits"].items()))
        print("kept in the vault after the forge dropped it: %s" % ", ".join(result["kept"]))
        print("control, a linker that does not look first: %d lines twice" % result["blind_duplicates"])
    for p in result["problems"]:
        print("  PROBLEM %s" % p)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", default=os.path.join(REPO_ROOT, "target", "debug", "exograph"))
    parser.add_argument("--tools", default=os.path.join(REPO_ROOT, "examples", "import", "target", "debug", "examples"),
                        help="the directory with the built examples `import` and `import-apply`")
    parser.add_argument("--out", help="write the report as JSON, with every call of both engineer processes at each reading")
    parser.add_argument("--keep", help="work in this new directory and leave it there")
    args = parser.parse_args()
    binary, tools = os.path.abspath(args.binary), os.path.abspath(args.tools)
    for needed in (binary, os.path.join(tools, "import"), os.path.join(tools, "import-apply")):
        if not os.path.exists(needed):
            sys.exit("%s is not built; README.md has the two build commands" % needed)
    if (git_version() or (0, 0)) < GIT_NEEDED:
        sys.exit("Git %d.%d or later is needed, to run it without the configuration of this machine" % GIT_NEEDED)
    version = subprocess.run([binary, "--version"], capture_output=True, text=True, check=True).stdout.strip()
    print(version)
    work = os.path.realpath(args.keep) if args.keep else os.path.realpath(tempfile.mkdtemp(prefix="exograph-forge-"))
    try:
        if args.keep:
            os.makedirs(work)
        result = run(binary, tools, work)
    finally:
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
    show(result)
    if args.out:
        with open(args.out, "w") as f:
            json.dump({"version": version, "result": result}, f, indent=1)
            f.write("\n")
    failed = bool(result["problems"])
    print("FAIL" if failed else "PASS")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
