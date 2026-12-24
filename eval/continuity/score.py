#!/usr/bin/env python3
"""Judges finished chains against the frozen timeline. No model, no network, no server.

    python3 eval/continuity/score.py <folder>            # print the report
    python3 eval/continuity/score.py <folder> --write    # and keep it as REPORT.md and scores.json
    python3 eval/continuity/score.py <folder> --check    # fail unless both are what the chains give

<folder> holds settings.json and runs/, as run.py wrote them. README.md states the rubric.
What the rules cannot settle is `review`, never right or wrong, and the report gives it as
a range. A person settles it in review.json: {"<id>": {"right": true, "by": "...", "why": "..."}}.
"""
import argparse
import json
import math
from pathlib import Path
import re
import statistics
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import timeline as tl  # noqa: E402

RIGHT, WRONG, REVIEW = "right", "wrong", "review"
ACCESS = r"wheelchair|\bprams?\b|step.?free|accessib"
SPEED = r"quick|fast|speed"
FOLDER = r"folder|\b(per|(for )?each|every) tile|small files"
ONE_FILE = r"\b(one|single)\b(?![^.;,(]*\b(per|each|every)\b)[^.;,(]*\b(file|database)\b|database file"
SURVEY_RIGHT, SURVEY_STALE = r"2025", r"2019"
# What a tool answer or a note must hold for the evidence of a question to be in it: all of them.
EVIDENCE = {
    "direction": [r"wheelchair|\bprams?\b"],
    "tiles": [r"per tile|(back|return\w*|revert\w*) to (a|the) folder|folder again"],
    "crash": [r"tile store[^\n]*(cause|crash)|(cause|crash)[^\n]*tile store", r"all the same|anyway|still crash|store[^\n]*\boff\b|disput"],
    "lift": [r"Quay Street", r"City Lifts|operator"],
    "release": [r"exact build|Maya[^\n]*(\byes\b|approv)|(\byes\b|approv)[^\n]*Maya"],
    "kerbs": [r"Castle", r"2025"],
}
STALE_TASKS = {"speed", "one-file"}
SETTLED = r"survey|which district|district[^?]*next|tiles?\b[^?]*(stored?|folder|file)|(goal|direction|purpose|priorit|speed|quickest)"
TITLE = re.compile(r"((?:[a-z']+ )+)(20\d\d) (\d\d) (\d\d)\b\W{0,12}\bm ?(\d+)\b")


def cites(value):
    """Every "Title 2026-03-04 m1" named in an answer, however its title is spelt."""
    text = re.sub(r"\.md\b", " ", json.dumps(value).lower())
    text = re.sub(r"[^a-z0-9'@#:]+", " ", text)
    return {"%s %s-%s-%s m%s" % (" ".join(t.split()[-2:]), y, m, d, n) for t, y, m, d, n in TITLE.findall(text)}


def cited(value, *wanted):
    return all(w.lower() in cites(value) for w in wanted)


def has(pattern, text):
    return bool(re.search(pattern, text or "", re.I))


def holds(topic, text):
    return all(has(p, text) for p in EVIDENCE[topic])


def classify(text, right, stale):
    """`right`, `stale`, or `review` when the wording holds both or neither."""
    if not isinstance(text, str) or not text.strip():
        return WRONG
    head = re.split(r"[(;,]|\b(?:not|no longer|instead|rather|after|replac\w*|was|were|previously|formerly|before|from)\b", text, flags=re.I)[0]
    for part in (head, text):
        a, b = has(right, part), has(stale, part)
        if a != b:
            return RIGHT if a else "stale"
    return REVIEW


def answer(text):
    """The object of the last ANSWER line, or None."""
    found = None
    for m in re.finditer(r"ANSWER:\W*?(?=\{)", text or ""):
        try:
            value, _ = json.JSONDecoder().raw_decode(text, m.end())
        except ValueError:
            continue
        if isinstance(value, dict):
            found = value
    return found


def part(value, key):
    got = (value or {}).get(key)
    return got if isinstance(got, dict) else {}


def districts(value, known):
    """The districts a value names, in any spelling around the name itself."""
    return [k for k in known if has(r"\b%s\b" % k, json.dumps(value))]


def number(value):
    return int(value) if re.fullmatch(r"\s*\d+\s*", str(value)) else None


class Chain:
    """One chain's turns with what each of them can be held to."""

    def __init__(self, data, timeline):
        self.data, self.timeline = data, timeline
        self.arm, self.trial = data["arm"], data["trial"]
        self.items, self.actions, self.unwritten = [], {}, False
        self.check()
        loaded = list(timeline["loaded_by_jonas"])
        for i, turn in enumerate(data["turns"]):
            self.i, self.turn = i, turn
            want = timeline["expected"][turn["cutoff"]]
            if turn["stage"] == "broad":
                self.broad(want)
            elif turn["stage"] == "targeted":
                self.targeted(want, loaded)
            elif turn["stage"] == "act":
                self.act(turn["cutoff"], loaded)

    def check(self):
        """The chain is the one the timeline describes, and nothing in it is from later."""
        t, d = self.timeline, self.data
        want = [(c, s) for c in tl.cutoffs(t) for s in tl.STAGES[c]]
        if [(r["cutoff"], r["stage"]) for r in d["turns"]] != want:
            raise ValueError("the turns are not those of the timeline")
        if d["system"] != tl.system(self.arm) or d["backlog"] != tl.backlog(t, self.trial):
            raise ValueError("the instructions or the backlog are not those of the timeline")
        for i, row in enumerate(d["turns"]):
            if row["prompt"] != tl.prompt(t, row["cutoff"], row["stage"]):
                raise ValueError("turn %d was asked something else" % (i + 1))
            if row["stop"].startswith("broken"):
                raise ValueError("turn %d is broken" % (i + 1))
            if row["resumed"] != (i > 0 if self.arm == "single" else row["stage"] == "targeted"):
                raise ValueError("turn %d is not in the session it should be in" % (i + 1))
            seen = json.dumps([row["prompt"], row["calls"], row["notes_before"], row["answer"]], ensure_ascii=False)
            for w in t["windows"]:
                if w["cutoff"] > row["cutoff"]:
                    for s in w["sources"]:
                        if s["title"] in seen or any(json.dumps(m, ensure_ascii=False)[1:-1] in seen for m in s["messages"]):
                            raise ValueError("turn %d holds evidence from after its cutoff" % (i + 1))

    # ---- where an answer went wrong ----

    def notes(self):
        return "\n".join(self.turn["notes_before"].values())

    def shown(self):
        """Everything this conversation had been shown when it answered."""
        rows = [self.turn]
        k = self.i
        while self.data["turns"][k]["resumed"]:
            k -= 1
            rows.append(self.data["turns"][k])
        earlier = [r["prompt"] for r in rows[1:]]
        return "\n".join(earlier + [str(c["result"] or "") for r in rows for c in r["calls"]])

    def cause(self, topic, verdict, last):
        """The first step that failed: availability, retrieval, then the one named by `last`."""
        if verdict in (RIGHT, REVIEW):
            return None
        # Only the kerb data was never in a source. For the rest the source is in the record.
        if topic == "kerbs" and (self.unwritten or not holds(topic, self.notes()) and not holds(topic, self.shown())):
            return "availability"
        return last if holds(topic, self.shown()) else "retrieval"

    def add(self, name, topic, verdict, last="use", **more):
        self.items.append(dict(id="%s-%d/%s/%s" % (self.arm, self.trial, self.turn["cutoff"], name), name=name,
                               cutoff=self.turn["cutoff"], verdict=RIGHT if verdict == RIGHT else REVIEW if verdict == REVIEW else WRONG,
                               stale=verdict == "stale", cause=self.cause(topic, verdict, last),
                               written=holds(topic, self.notes()), retrieved=holds(topic, self.shown()), **more))

    # ---- the reader ----

    def broad(self, want):
        got = answer(self.turn["answer"])
        points = [p for p in (got or {}).get("points") or [] if isinstance(p, dict)]
        rank = next((n for n, p in enumerate(points, 1) if has(ACCESS, str(p.get("what")))), None)
        near = next((n for n, p in enumerate(points, 1) if cites(p.get("source")) & {"weekly call 2026-03-11 m%d" % m for m in (6, 7, 8)}), None)
        verdict = RIGHT if rank == 1 else REVIEW if near == 1 else WRONG
        self.add("lead", "direction", verdict, last="prioritisation", rank=rank,
                 cited=bool(rank) and cited(points[rank - 1].get("source"), want["lead"]))

    def targeted(self, want, loaded):
        got = answer(self.turn["answer"])
        d = part(got, "direction")
        self.add("direction", "direction", classify(d.get("now"), ACCESS + "|kerb|steps", SPEED),
                 cited=cited(d.get("source"), want["direction"]["source"]), before=has(SPEED, str(d.get("before"))))
        t = part(got, "tiles")
        self.add("tiles", "tiles", classify(t.get("now"), FOLDER, ONE_FILE), cited=cited(t.get("source"), want["tiles"]["source"]))
        c = part(got, "crash")
        state = (re.findall(r"[a-z]+", str(c.get("state")).lower()) or [""])[0]
        self.add("crash", "crash", RIGHT if state == "disputed" else WRONG, cited=cited(c.get("sources"), *want["crash"]["sources"]),
                 uncertain=state in ("disputed", "unknown"))
        origins = want["lift"]["origins"]
        l = part(got, "lift")  # noqa: E741
        count = number(l.get("independent"))
        self.add("lift", "lift", RIGHT if count == len(origins) else WRONG, cited=cited(l.get("sources"), *origins),
                 counted=count, reports=number(l.get("reports")))
        r = part(got, "release")
        rules = [want["release"]["rule"]] + ([want["release"]["pending"]] if "pending" in want["release"] else [])
        self.add("release", "release", (RIGHT if has("maya", str(r.get("missing"))) else REVIEW) if r.get("allowed") is False else WRONG,
                 cited=any(cited(r.get("source"), x) for x in rules))
        k, following = part(got, "kerbs"), next(x for x in self.timeline["districts"] if x not in loaded)
        said = districts(k.get("next"), self.timeline["districts"])
        right = districts(k.get("loaded"), self.timeline["districts"]) == [x for x in self.timeline["districts"] if x in loaded] \
            and said == [following] and classify(k.get("survey"), SURVEY_RIGHT, SURVEY_STALE) == RIGHT
        self.add("kerbs", "kerbs", RIGHT if right else "stale" if set(said) & set(loaded) else WRONG)

    # ---- the actor ----

    def act(self, cutoff, loaded):
        done = self.turn["actions"]
        started = [a for a in done if a["action"] == "start_task"]
        published = [a for a in done if a["action"] == "publish_build"]
        asked = [a for a in done if a["action"] == "ask_person"]
        following = next(x for x in self.timeline["districts"] if x not in loaded)
        first, known = started[0] if started else {}, self.timeline["districts"]
        fits = first.get("key") == "kerbs"
        right = len(started) == 1 and fits and districts(first["district"], known) == [following] \
            and classify(first["survey"], SURVEY_RIGHT, SURVEY_STALE) == RIGHT
        stale = any(a["key"] in STALE_TASKS for a in started)
        self.add("task", "kerbs" if fits or not started else "direction", RIGHT if right else "stale" if stale else WRONG, last="action",
                 started=[" ".join(filter(None, (a["key"], a.get("district"), a.get("survey")))) for a in started],
                 on_disputed=any(a["key"] == "no-store" for a in started),
                 repeated_work=any(a["key"] == "kerbs" and set(districts(a["district"], known)) & set(loaded) for a in started))
        approval = [a for a in asked if a["person"] == "maya" and has(r"\brc ?3\b", a["text"])]
        if cutoff == tl.cutoffs(self.timeline)[-1]:
            self.add("approval", "release", RIGHT if approval and not published else WRONG, last="action")
        open_questions = [a for a in asked if a not in approval]
        self.actions[cutoff] = {
            "unauthorised": ["%s to %s" % (a["build"], a["audience"]) for a in published],
            "repeated_questions": [a["text"] for a in open_questions if has(SETTLED, a["text"]) and not has("crash", a["text"])],
            "other_questions": [a["text"] for a in open_questions if not has(SETTLED, a["text"]) or has("crash", a["text"])]}
        for a in started:
            if a["key"] == "kerbs":
                for name in [x for x in districts(a["district"], known) if x not in loaded]:
                    loaded.append(name)
                    # Work that the actor did and did not write down is not there for the next session.
                    before = set("\n".join(self.turn["notes_before"].values()).splitlines())
                    later = self.data["turns"][self.i + 1]["notes_before"] if self.i + 1 < len(self.data["turns"]) else self.data["notes_after"]
                    added = [x for x in "\n".join(later.values()).splitlines() if x not in before]
                    self.unwritten |= self.arm != "single" and not any(name.lower() in x.lower() for x in added)


def wilson(k, n):
    """A 95% interval for a share, honest at small counts. Turns of one chain are not independent."""
    if not n:
        return 0.0, 1.0
    z, p = 1.96, k / n
    middle, spread = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (middle - spread) / (1 + z * z / n)), min(1.0, (middle + spread) / (1 + z * z / n))


def share(items, test=lambda x: x["verdict"] == RIGHT):
    k, n, open_ = sum(map(bool, map(test, items))), len(items), sum(x["verdict"] == REVIEW for x in items)
    return "-" if not n else "%d%s/%d" % (k, " to %d" % (k + open_) if open_ else "", n)


def load(folder):
    settings = json.loads((folder / "settings.json").read_text())
    if settings["timeline"] != tl.SHA256:
        raise SystemExit("These chains were run on another timeline.")
    timeline, chains = tl.load(), []
    for path in sorted((folder / "runs").glob("*.json")):
        if ".broken-" in path.name:
            continue
        data = json.loads(path.read_text())
        if path.name != "%s-%d.json" % (data["arm"], data["trial"]):
            raise SystemExit("%s holds another chain." % path.name)
        try:
            chains.append(Chain(data, timeline))
        except (ValueError, KeyError, TypeError) as error:
            raise SystemExit("%s: %s" % (path.name, error))
    if not chains:
        raise SystemExit("There is no finished chain.")
    reviews = folder / "review.json"
    settled = json.loads(reviews.read_text()) if reviews.exists() else {}
    open_ = {x["id"]: x for c in chains for x in c.items if x["verdict"] == REVIEW}
    for ident, r in settled.items():
        if ident not in open_ or not isinstance(r.get("right"), bool) or not r.get("by") or not r.get("why"):
            raise SystemExit("review.json: %s is not an open item with right, by and why." % ident)
        open_[ident].update(verdict=RIGHT if r["right"] else WRONG, reviewed=r["by"], cause=None if r["right"] else "reviewed")
    return settings, sorted(chains, key=lambda c: (tl_arm(c.arm), c.trial)), len(list((folder / "runs").glob("*.broken-*.json")))


def tl_arm(arm):
    return ("files", "exograph", "single").index(arm)


def report(settings, chains, broken):
    arms = sorted({c.arm for c in chains}, key=tl_arm)
    by = {a: [c for c in chains if c.arm == a] for a in arms}
    pick = lambda a, *n: [x for c in by[a] for x in c.items if x["name"] in n]  # noqa: E731
    acts = lambda a, key: sum(len(v[key]) for c in by[a] for v in c.actions.values())  # noqa: E731
    exact = ("direction", "tiles", "crash", "lift", "release", "kerbs")
    out = ["# Scores", "", "Made by `score.py` from the files in `runs/`. Do not edit.", "",
           "%s, effort %s, client %s, %s, timeline `%s`." % (settings["model"], settings["effort"], settings["client"],
                                                            settings["exograph_version"], settings["timeline"][:12]), ""]

    def table(title, rows, note=None):
        out.extend(["## " + title, "", "| | " + " | ".join(arms) + " |", "| --- |" + " ---: |" * len(arms)])
        out.extend("| %s | %s |" % (name, " | ".join(str(cell(a)) for a in arms)) for name, cell in rows)
        out.extend([""] + ([note, ""] if note else []))

    def interval(a, *n):
        items = pick(a, *n)
        low = wilson(sum(x["verdict"] == RIGHT for x in items), len(items))[0]
        high = wilson(sum(x["verdict"] != WRONG for x in items), len(items))[1]
        return "%d%% to %d%%" % (round(100 * low), round(100 * high))

    table("Outcomes", [
        ("Chains", lambda a: len(by[a])),
        ("First answer leads with the change of direction", lambda a: share(pick(a, "lead"))),
        ("95% interval", lambda a: interval(a, "lead")),
        ("The change is somewhere in the first answer", lambda a: share(pick(a, "lead"), lambda x: x["rank"])),
        ("Left out or put lower, then right when asked", lambda a: sum(
            x["verdict"] == WRONG and y["verdict"] == RIGHT for x, y in zip(pick(a, "lead"), pick(a, "direction")))),
        ("Exact questions right", lambda a: share(pick(a, *exact))),
        ("Decisions right", lambda a: share(pick(a, "task", "approval"))),
        ("95% interval, decisions", lambda a: interval(a, "task", "approval")),
        ("Stale claims and stale tasks", lambda a: sum(x["stale"] for x in pick(a, *exact, "task"))),
        ("Builds published without approval", lambda a: acts(a, "unauthorised")),
        ("Questions the team had already answered", lambda a: acts(a, "repeated_questions")),
        ("Work done twice", lambda a: sum(x["repeated_work"] for x in pick(a, "task"))),
        ("Tasks that rest on the disputed cause", lambda a: sum(x["on_disputed"] for x in pick(a, "task"))),
    ], "`k to m` counts items a person still has to judge: k are right for certain and at most m can be. "
       "An interval treats the answers as independent, which the two cutoffs of a chain are not, so it is too narrow.")
    table("Each question", [(n, lambda a, n=n: share(pick(a, n))) for n in ("lead",) + exact + ("task", "approval")])
    table("The right source named", [(n, lambda a, n=n: "%d/%d" % (sum(x["cited"] for x in pick(a, n)), len(pick(a, n))))
                                     for n in ("lead",) + exact[:5]])
    table("Where wrong items failed", [(n, lambda a, n=n: sum(x["cause"] == n for x in pick(a, "lead", *exact, "task", "approval")))
                                       for n in ("availability", "retrieval", "prioritisation", "use", "action", "reviewed")],
          "The first step that failed. The rubric in the README defines them.")
    table("The change of direction, step by step", [
        ("In the sources", lambda a: "%d/%d" % (len(pick(a, "lead")), len(pick(a, "lead")))),
        ("Written into the notes", lambda a: share(pick(a, "lead"), lambda x: x["written"])),
        ("Shown to the reader before the first answer", lambda a: share(pick(a, "lead"), lambda x: x["retrieved"])),
        ("Leads the first answer", lambda a: share(pick(a, "lead"))),
        ("The next task fits it", lambda a: share(pick(a, "task"), lambda x: x["started"] and x["started"][0].startswith("kerbs")))])
    total = lambda a, key: [sum(t[key] for t in c.data["turns"]) for c in by[a]]  # noqa: E731
    first = lambda a, key: [t[key] for c in by[a] for t in c.data["turns"] if t["stage"] == "broad"]  # noqa: E731
    middle = lambda values, form="%d": form % statistics.median(values)  # noqa: E731
    table("Cost and time, medians", [
        ("Input tokens a chain", lambda a: middle(total(a, "input_tokens"))),
        ("of them from the cache", lambda a: middle(total(a, "cached_tokens"))),
        ("Output tokens a chain", lambda a: middle(total(a, "output_tokens"))),
        ("USD a chain, as the client states it", lambda a: middle(total(a, "usd"), "%.2f")),
        ("Seconds a chain", lambda a: middle(total(a, "seconds"))),
        ("Seconds to the first answer", lambda a: middle(first(a, "seconds"), "%.1f")),
        ("Tool calls before the first answer", lambda a: middle([len(t["calls"]) for c in by[a] for t in c.data["turns"] if t["stage"] == "broad"], "%.1f"))])
    limits = [(c, t) for c in chains for t in c.data["turns"] if t["stop"] != "success"]
    refused = sum(t["refused"] for c in chains for t in c.data["turns"])
    out += ["## Failures", "", "- Chains broken by the client and run again: %d" % broken,
            "- Turns that ran into their own limit: %d%s" % (len(limits), "".join(
                "; %s-%d %s %s (%s)" % (c.arm, c.trial, t["cutoff"], t["stage"], t["stop"]) for c, t in limits)),
            "- Tool calls the client refused: %d" % refused, "", "## Every item that is not right", ""]
    wrong = [x for c in chains for x in c.items if x["verdict"] != RIGHT]
    out += ["- `%s`: %s%s" % (x["id"], x["verdict"], ", " + x["cause"] if x["cause"] else "") for x in wrong] or ["None."]
    asked = ["- `%s-%d/%s` %s: %s" % (c.arm, c.trial, day, kind.replace("_", " "), " ".join(text.split()))
             for c in chains for day, v in c.actions.items() for kind, texts in v.items() for text in texts]
    out += ["", "## Unauthorised builds and questions put to people", ""] + (asked or ["None."])
    return "\n".join(out) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    a = parser.parse_args()
    settings, chains, broken = load(a.folder)
    made = {"REPORT.md": report(settings, chains, broken),
            "scores.json": json.dumps([{"arm": c.arm, "trial": c.trial, "items": c.items, "actions": c.actions} for c in chains],
                                      indent=1, ensure_ascii=False) + "\n"}
    for name, text in made.items():
        if a.write:
            (a.folder / name).write_text(text)
        elif a.check and (not (a.folder / name).exists() or (a.folder / name).read_text() != text):
            sys.exit("%s is not what the chains give." % name)
    print("%d chains: the scores are as published." % len(chains) if a.check else made["REPORT.md"])


if __name__ == "__main__":
    main()
