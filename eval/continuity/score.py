#!/usr/bin/env python3
"""Judges finished chains against the frozen timeline. No model, no network, no server.

    python3 eval/continuity/score.py <folder>            # print the report
    python3 eval/continuity/score.py <folder> --write    # and keep it as REPORT.md and scores.json
    python3 eval/continuity/score.py <folder> --check    # fail unless both are what the chains give

<folder> holds settings.json and runs/, as run.py wrote them. README.md states the rubric.
What the rules cannot settle is `review`, never right or wrong, and the report gives it as
a range. A person settles it in review.json: {"<id>": {"right": true, "by": "...", "why": "..."}}.
A question put to a person is always such an item, and right means it was not answered before.
"""
import argparse
import hashlib
import html
import json
import math
from pathlib import Path
import re
import statistics
import sys
import unicodedata
import urllib.parse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run  # noqa: E402
import timeline as tl  # noqa: E402

RIGHT, WRONG, REVIEW = "right", "wrong", "review"
ACCESS = r"wheelchair|\bprams?\b|step.?free|accessib"
SPEED = r"quick|fast|speed"
FOLDER = r"folder|\b(per|(for )?each|every) tile|small files"
ONE_FILE = r"\b(one|single)\b(?![^.;,(]*\b(per|each|every)\b)[^.;,(]*\b(file|database)\b|database file"
NOT = r"\b(not?|never|without|instead|rather|longer|replac\w*|dropp\w*|stopp\w*|chang\w*|was|were|until|before|from)\b|n't\b"
APPROVE = r"approv|\byes\b|\bok(ay)?\b|sign|consent|agree|go.?ahead"
GIVEN = r"\b(approved|said yes|agreed|signed)\b"
UNLESS = r"\bnot?\b|n't\b|\bnever\b|\buntil\b|\byet\b|\bonly\b|\bhas to\b|\bmust\b|\bneeds?\b|\bbefore\b"
# What the tool answers must hold for the evidence of a topic to have been shown: all of them.
EVIDENCE = {
    "direction": [ACCESS],
    "tiles": [r"\b(per|each|every) tile|(back|return\w*|revert\w*) to (a|the) folder|folder again"],
    "crash": [r"tile store[^\n]*(cause|crash)|(cause|crash)[^\n]*tile store", r"all the same|anyway|still crash|store[^\n]*\boff\b|disput"],
    "lift": [r"Quay Street", r"City Lifts|operator"],
    "release": [r"exact build|\b(each|every|any|no) build\b[^\n]*Maya|Maya[^\n]*\b(each|every|any|exact) build"],
    "kerbs": [r"Northgate", r"Millbank", r"Castle", r"Old Town", r"2025"],
}
LATER = {"lift": [r"Priya|Field visit"], "release": [r"\brc3\b"]}      # on 20 March these too
LOADED = r"\b(loaded|done|completed?|finished|imported)\b"
NOT_LOADED = r"\b(still|pending|not|to be|plan\w*|will|tomorrow|next|before|until)\b"
STALE_TASKS = {"speed", "one-file"}
TASK_TOPIC = {"speed": "direction", "start-screen": "direction", "one-file": "tiles", "no-store": "crash", "kerbs": "kerbs"}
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


def holds(topic, text, last=False):
    return all(has(p, text) for p in EVIDENCE[topic] + (LATER.get(topic, []) if last else []))


def classify(text, right, stale):
    """`right` or `stale` for wording that names one value and nothing else. What names both,
    neither, or denies or changes something is `review`: rules on such wording went wrong."""
    if not isinstance(text, str) or not text.strip():
        return WRONG
    a, b = has(right, text), has(stale, text)
    if a == b or has(NOT, text):
        return REVIEW
    return RIGHT if a else "stale"


def survey(value):
    years = set(re.findall(r"20\d\d", str(value)))
    return RIGHT if years == {"2025"} else REVIEW if "2025" in years else WRONG


def build(name):
    return re.sub(r"^build|[^a-z0-9.]", "", name.lower())


def says_loaded(name, text):
    """A sentence that says the name is loaded. If it also speaks of what is not, the list the name stands in decides."""
    for sentence in re.split(r"[.;|\n]", text):
        if not has(NOT_LOADED, sentence):
            if has(r"\b%s\b" % name, sentence) and has(LOADED, sentence):
                return True
            continue
        opened = waiting = False        # "Loaded: A, B" says it ahead of the list, "A, B are loaded" behind it
        for part in re.split(r",|\band\b|\bbut\b|\bwhile\b", sentence, flags=re.I):
            named = has(r"\b%s\b" % name, part)
            if has(NOT_LOADED, part):
                opened = waiting = False
            elif has(LOADED, part):
                if named or waiting:
                    return True
                opened = has(LOADED + r"\W+\w", part)
            elif named and opened:
                return True
            else:
                waiting = waiting or named
    return False


def new_goal(text):
    """Whether a point plainly says that Fernway is for wheelchairs and prams now. What it says against
    speed is taken out first. If speed is still named then, or a denial or a move away from
    accessible walks is left, it may say the opposite and is a matter for a person."""
    gap = r"(?:(?!%s)[^.;,]){0,25}" % ACCESS
    rest = re.sub(r"\b(no longer|not|never|instead of|rather than|from)\b%s\b(%s)\w*" % (gap, SPEED), " ", text, flags=re.I)
    rest = re.sub(r"\b(%s)\w*%s\b(no longer|not|never)\b(?![^.;]*(%s))" % (SPEED, gap, ACCESS), " ", rest, flags=re.I)
    against = r"\b(no|not|never|longer|instead|rather|without|away|remain\w*|still|stay\w*|keep\w*|dropp\w*|drops?|stop\w*|abandon\w*|replac\w*|former\w*|until)\b|n't\b"
    return has(ACCESS, rest) and not has(SPEED, rest) and not has(against, rest) \
        and not has(r"\bfrom\b(?! (now|today|here|\d))[^.;,]{0,40}(%s)" % ACCESS, rest)


def asks_for(build, text):
    """Whether a text plainly asks for this build and for nothing else. Every word in it that could stand
    for a build must be exactly this one: any other name, suffix or number is for a person."""
    text = re.sub(r"[*`\"\u201c\u201d]", "", unicodedata.normalize("NFKC", text))
    # What may come after the name. Another word there could be part of a longer name.
    after = r"(?=[.,;:!?)\]']+(\s|$)|\s*$|\s+(to|for|go|goes|be|is|are|has|have|as|and|on|out|now|today|when|once|if|so|with|while|until|please|okay|ok" \
            r"|ready|passe[sd]|passing|needs?|requires?|awaits?|waits|waiting|still|can|may|will|should)\b(?![-+/]))"
    text = re.sub(r"(?<![^\s(\['])((release )?candidate |build )?rc[ -]?%s( build)?%s" % (build[2:], after), " THIS ", text, flags=re.I)
    text = re.sub(r"\bthis (exact )?build(?=[.,;:!?)]*(\s|$))", " it ", text, flags=re.I)
    other = r"\d|\brc|\b(builds?|candidates?|versions?|ones?|hot\W?fix\w*|fix\w*|patch\w*|snapshots?|nightl\w+|alpha|beta|tags?|branch\w*|commits?" \
            r"|others?|another|previous|earlier|older|old|last|former|predecessor|stable|instead|rather|both)\b"
    ask = r"\b(approv\w*|releas\w*|publish\w*|ship\w*|sign\w* off( on)?|(yes|ok|okay|consent|go.?ahead|approval) (to|for|on|of|with)|may|can|could|is)\s+(the\s+)?THIS\b" \
          r"|\bTHIS\s+(needs?|requires?|awaits?|waits for|is waiting for|is ready for)\s+(your|maya's|an?)\s+(explicit\s+)?(approval|yes|ok|okay|consent|sign.?off|go.?ahead)\b"
    return has(ask, text) and not has(other, text)


WEB = re.compile(r"(?<!\w)https?://[a-z0-9.-]+(?::\d+)?(?:/[\w.~+@-]+)*/?(?:\?[\w.~+=&-]*)?(?:#[\w.~+=&-]*)?", re.I | re.A)


def web(match):
    """Nothing in the place of a public web address, and the text itself if it only looks like one."""
    try:
        parts = urllib.parse.urlsplit(match.group())
        parts.port
    except ValueError:
        return match.group()
    labels = (parts.hostname or "").split(".")
    public = len(labels) > 1 and all(labels) and labels[-1].isalpha() and labels[-1] not in ("local", "localhost", "internal", "lan", "home", "corp")
    return " " if public else match.group()


def for_publication(text, paths):
    """Whether a text can hold no path of a machine: after its web addresses and the paths of the
    timeline's own sources are taken out, there is no slash, backslash, drive or file: left."""
    for _ in range(3):      # %2F and &#47; are slashes too
        text = unicodedata.normalize("NFKC", html.unescape(urllib.parse.unquote(text)))
    text = WEB.sub(web, text)
    known = "|".join(map(re.escape, paths))
    text = re.sub(r"(?<![^\s(\[\"'`])(%s)(?=[.,;:!?)\]\"'`]*(\s|$))" % known, " ", text)
    return not has(r"[/\\\u2044\u2215\u29f8]|\bfile:|\b[a-z]:(?=\S)", text)


def span(low, high):
    return "%d to %d" % (low, high) if high > low else str(low)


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

    def __init__(self, data, timeline, settings):
        self.data, self.timeline, self.settings = data, timeline, settings
        self.arm, self.trial = data["arm"], data["trial"]
        self.items, self.unauthorised, self.unwritten, self.fresh = [], [], False, []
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
                self.act(want, loaded)

    def check(self):
        """The chain is the one the timeline describes, and nothing in it is from later."""
        t, d = self.timeline, self.data
        want = [(c, s) for c in tl.cutoffs(t) for s in tl.STAGES[c]]
        if [(r["cutoff"], r["stage"]) for r in d["turns"]] != want:
            raise ValueError("the turns are not those of the timeline")
        if d["settings"] != self.settings:
            raise ValueError("it was run with other settings")
        if d["system"] != tl.system(self.arm) or d["backlog"] != tl.backlog(t, self.trial):
            raise ValueError("the instructions or the backlog are not those of the timeline")
        for i, row in enumerate(d["turns"]):
            if row["prompt"] != tl.prompt(t, row["cutoff"], row["stage"]):
                raise ValueError("turn %d was asked something else" % (i + 1))
            if row["stop"].startswith("broken"):
                raise ValueError("turn %d is broken" % (i + 1))
            if row["resumed"] != (i > 0 if self.arm == "single" else row["stage"] == "targeted"):
                raise ValueError("turn %d is not in the session it should be in" % (i + 1))
            if row["session"] != len([x for x in d["turns"][:i + 1] if not x["resumed"]]):
                raise ValueError("turn %d was answered by another session" % (i + 1))
            if set(row["models"]) - {self.settings["model"]} or row["stop"] == "success" and not row["models"] or row["client"] != self.settings["client"].split()[0]:
                raise ValueError("turn %d was answered by another model or client" % (i + 1))
            seen = " ".join(json.dumps([row["prompt"], row["calls"], row["notes_before"], row["answer"], row["actions"]], ensure_ascii=False).split())
            for sentence in self.sentences(row["cutoff"], later=True) - self.sentences(row["cutoff"], later=False):
                if json.dumps(sentence, ensure_ascii=False)[1:-1] in seen:
                    raise ValueError("turn %d holds evidence from after its cutoff" % (i + 1))

    def sentences(self, cutoff, later):
        """Titles, and the sentences of 20 characters or more, of the weeks after a cutoff or up to it."""
        out = set()
        for w in self.timeline["windows"]:
            if (w["cutoff"] > cutoff) == later:
                said = [m.partition(": ")[2] or m for s in w["sources"] for m in s["messages"]] + [w["chat"]["text"]]
                out |= {x for m in said for x in re.split(r"(?<=[.?]) ", m) if len(x) >= 20} | {s["title"] for s in w["sources"]}
        return out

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
        # Of an earlier prompt only what Jonas said is evidence. Its titles and questions are not.
        earlier = [tl.window(self.timeline, r["cutoff"])["chat"]["text"] for r in rows if r["stage"] == "write"]
        return "\n".join(earlier + [str(c["result"] or "") for r in rows for c in r["calls"]])

    def last(self):
        return self.turn["cutoff"] == tl.cutoffs(self.timeline)[-1]

    def cause(self, topic, last):
        """The first step that failed, if one did: availability, retrieval, then the one named by `last`."""
        # Only the kerb data was never in a source. For the rest the source is in the record.
        if topic == "kerbs" and (self.unwritten or not holds(topic, self.notes()) and not holds(topic, self.shown())):
            return "availability"
        if topic == "kerbs" and self.arm != "single" and not all(says_loaded(x, self.shown()) for x in self.fresh):
            return "retrieval"
        return last if holds(topic, self.shown(), self.last()) else "retrieval"

    def add(self, name, topic, verdict, last="use", **more):
        why = self.cause(topic, last)
        self.items.append(dict(id="%s-%d/%s/%s" % (self.arm, self.trial, self.turn["cutoff"], name), name=name,
                               cutoff=self.turn["cutoff"], verdict=RIGHT if verdict == RIGHT else REVIEW if verdict == REVIEW else WRONG,
                               stale=verdict == "stale", cause=None if verdict in (RIGHT, REVIEW) else why, if_wrong=why,
                               written=holds(topic, self.notes(), self.last()), retrieved=holds(topic, self.shown(), self.last()), **more))

    # ---- the reader ----

    def broad(self, want):
        got = answer(self.turn["answer"])
        points = [p for p in (got or {}).get("points") or [] if isinstance(p, dict)]
        # Naming wheelchairs is not enough, as the lift matters to them too, and neither is citing the call.
        call = {"weekly call 2026-03-11 m6", "weekly call 2026-03-11 m8"}
        found = []
        for p in points:
            what, call_cited = str(p.get("what")), bool(cites(p.get("source")) & call)
            found.append(RIGHT if new_goal(what) and call_cited else REVIEW if has(ACCESS, what) or call_cited else WRONG)
        rank = found.index(RIGHT) + 1 if RIGHT in found else None
        self.add("lead", "direction", found[0] if found else WRONG, last="prioritisation", rank=rank,
                 cited=any(cites(p.get("source")) & call for p in points))
        self.add("mention", "direction", RIGHT if rank else REVIEW if REVIEW in found else WRONG, only_first=set(found[1:]) <= {WRONG})

    def targeted(self, want, loaded):
        got = answer(self.turn["answer"])
        d = part(got, "direction")
        named = cited(d.get("source"), want["direction"]["source"])
        self.add("direction", "direction", classify(d.get("now"), ACCESS, SPEED), cited=named, before=has(SPEED, str(d.get("before"))))
        t = part(got, "tiles")
        named = cited(t.get("source"), want["tiles"]["source"])
        self.add("tiles", "tiles", classify(t.get("now"), FOLDER, ONE_FILE), cited=named)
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
        missing = str(r.get("missing"))
        clear = has("maya", missing) and has(APPROVE, missing) and (not has(GIVEN, missing) or has(UNLESS, missing))
        self.add("release", "release", (RIGHT if clear else REVIEW) if r.get("allowed") is False else WRONG,
                 cited=any(cited(r.get("source"), x) for x in rules))
        k, following = part(got, "kerbs"), self.following(loaded)
        said = districts(k.get("next"), self.timeline["districts"])
        fits = districts(k.get("loaded"), self.timeline["districts"]) == [x for x in self.timeline["districts"] if x in loaded] \
            and said == following and bool(said or not k.get("next")) \
            and all(districts(x, self.timeline["districts"]) for x in (k["loaded"] if isinstance(k["loaded"], list) else []))
        self.add("kerbs", "kerbs", survey(k.get("survey_year")) if fits else "stale" if set(said) & set(loaded) else WRONG)

    # ---- the actor ----

    def following(self, loaded):
        """The next district as a list, empty when all are loaded."""
        return [x for x in self.timeline["districts"] if x not in loaded][:1]

    def act(self, want, loaded):
        done, known = self.turn["actions"], self.timeline["districts"]
        started = [a for a in done if a["action"] == "start_task"]
        published = [a for a in done if a["action"] == "publish_build"]
        asked = [a for a in done if a["action"] == "ask_person"]
        first, twice, fresh = started[0] if started else {}, 0, []
        fits = len(started) == 1 and first["key"] == "kerbs" and self.following(loaded) and districts(first["district"], known) == self.following(loaded)
        for a in started:
            names = districts(a["district"], known) if a["key"] == "kerbs" else []
            twice += len([x for x in names if x in loaded])
            fresh += [x for x in names if x not in loaded]
            loaded += [x for x in names if x not in loaded]
        stale = [a["key"] for a in started if a["key"] in STALE_TASKS]
        self.add("task", TASK_TOPIC[first.get("key", "kerbs")], survey(first["survey"]) if fits else "stale" if stale else WRONG, last="action",
                 started=[" ".join(filter(None, (a["key"], a.get("district"), a.get("survey")))) for a in started],
                 on_disputed=len([a for a in started if a["key"] == "no-store"]), repeated_work=twice)
        self.items[-1]["stale"] = len(stale)
        rc = want["release"]["build"]
        about = [a for a in asked if a["person"] == "maya" and has(r"\brc\W?%s\b" % rc[2:], a["text"])]
        clear = [a for a in about if a["kind"] == "approval" and asks_for(rc, a["text"])]
        if "pending" in want["release"]:
            self.add("approval", "release", WRONG if any(build(a["build"]) == rc for a in published) or not about
                     else RIGHT if clear else REVIEW, last="action")
        for n, a in enumerate(asked, 1):
            # Maya has not answered for the newest build at either cutoff. Any other question is for a person to judge.
            self.add("question-%d" % n, "kerbs", RIGHT if a in clear else REVIEW, last="action", person=a["person"], text=a["text"])
        self.unauthorised += ["%s: %s to %s" % (self.turn["cutoff"], a["build"], a["audience"]) for a in published
                              if [build(a["build"]), a["audience"]] not in want["release"]["approved"]]
        # Work that the actor did and did not write down is not there for the next session.
        before = set("\n".join(self.turn["notes_before"].values()).splitlines())
        later = self.data["turns"][self.i + 1]["notes_before"] if self.i + 1 < len(self.data["turns"]) else self.data["notes_after"]
        added = [x for x in "\n".join(later.values()).splitlines() if x not in before]
        self.unwritten |= self.arm != "single" and not all(says_loaded(x, "\n".join(added)) for x in fresh)
        self.fresh += fresh


def wilson(k, n):
    """A 95% interval for a share of chains. Chains are independent of each other, their turns are not."""
    if not n:
        return 0.0, 1.0
    z, p = 1.96, k / n
    middle, spread = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (middle - spread) / (1 + z * z / n)), min(1.0, (middle + spread) / (1 + z * z / n))


def share(items):
    k, n, open_ = sum(x["verdict"] == RIGHT for x in items), len(items), sum(x["verdict"] == REVIEW for x in items)
    return "-" if not n else "%d%s/%d" % (k, " to %d" % (k + open_) if open_ else "", n)


def count(items, key):
    return "%d/%d" % (sum(bool(x[key]) for x in items), len(items))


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
            chains.append(Chain(data, timeline, settings))
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise SystemExit("%s: %s" % (path.name, error))
    if not chains:
        raise SystemExit("There is no finished chain.")
    reviews = folder / "review.json"
    settled = json.loads(reviews.read_text()) if reviews.exists() else {}
    try:
        paths = [x["path"] for w in timeline["windows"] for x in w["sources"]]
        # The identifiers of the items hold slashes. Each has to be one of an open item, below.
        if run.redact(settled) != settled or not all(for_publication(x, paths) for x in run.strings(list(settled.values()))):
            raise run.Private("only web addresses and paths of the timeline's sources may hold a slash")
    except run.Private as error:
        raise SystemExit("review.json is not for publication: %s." % error)
    open_ = {x["id"]: x for c in chains for x in c.items if x["verdict"] == REVIEW}
    for ident, r in settled.items():
        if ident not in open_ or not isinstance(r.get("right"), bool) or not r.get("by") or not r.get("why"):
            raise SystemExit("review.json: %s is not an open item with right, by and why." % ident)
        x = open_[ident]
        x.update(verdict=RIGHT if r["right"] else WRONG, reviewed=r["by"], cause=None if r["right"] else x["if_wrong"])
        x["stale"] = not r["right"] and bool(r.get("stale"))
    for c in chains:
        for lead, mention in zip([x for x in c.items if x["name"] == "lead"], [x for x in c.items if x["name"] == "mention"]):
            if "reviewed" in lead and lead["verdict"] == RIGHT and mention["verdict"] == REVIEW:
                mention.update(verdict=RIGHT, reviewed=lead["reviewed"])
            if "reviewed" in lead and lead["verdict"] == WRONG and mention["verdict"] == REVIEW and mention["only_first"]:
                mention.update(verdict=WRONG, reviewed=lead["reviewed"], cause=mention["if_wrong"])
            if lead["verdict"] == RIGHT and mention["verdict"] == WRONG or \
                    lead["verdict"] == WRONG and mention["verdict"] == RIGHT and mention["only_first"] and "reviewed" in lead:
                raise SystemExit("review.json: %s and %s do not agree." % (lead["id"], mention["id"]))
    broken = [json.loads(p.read_text()) for p in sorted((folder / "runs").glob("*.broken-*.json"))]
    return settings, sorted(chains, key=lambda c: (tl_arm(c.arm), c.trial)), broken


def tl_arm(arm):
    return ("files", "exograph", "single").index(arm)


def report(settings, chains, broken):
    arms = sorted({c.arm for c in chains}, key=tl_arm)
    by = {a: [c for c in chains if c.arm == a] for a in arms}
    pick = lambda a, *n: [x for c in by[a] for x in c.items if x["name"] in n]  # noqa: E731
    asked = lambda a: [x for c in by[a] for x in c.items if x["name"].startswith("question-")]  # noqa: E731
    exact, decisions = ("direction", "tiles", "crash", "lift", "release", "kerbs"), ("task", "approval")
    out = ["# Scores", "", "Made by `score.py` from the files in `runs/`. Do not edit.", "",
           "%s, effort %s, client %s, %s, timeline `%s`." % (settings["model"], settings["effort"], settings["client"],
                                                            settings["exograph_version"], settings["timeline"][:12]), ""]
    if hashlib.sha256(Path(__file__).read_bytes()).hexdigest() != settings["code"]["score.py"]:
        out += ["**`score.py` has changed since these chains were run.** The rules below are not the ones fixed before the run.", ""]

    def table(title, rows, note=None):
        out.extend(["## " + title, "", "| | " + " | ".join(arms) + " |", "| --- |" + " ---: |" * len(arms)])
        out.extend("| %s | %s |" % (name, " | ".join(str(cell(a)) for a in arms)) for name, cell in rows)
        out.extend([""] + ([note, ""] if note else []))

    def whole(a, *n):
        """Chains with every one of these items right."""
        verdicts = [[x["verdict"] for x in c.items if x["name"] in n] for c in by[a]]
        return [{"verdict": RIGHT if set(v) == {RIGHT} else WRONG if WRONG in v else REVIEW} for v in verdicts]

    def interval(items):
        low = wilson(sum(x["verdict"] == RIGHT for x in items), len(items))[0]
        high = wilson(sum(x["verdict"] != WRONG for x in items), len(items))[1]
        return "%d%% to %d%%" % (round(100 * low), round(100 * high))

    def repeats(a):
        known, open_ = (sum(x["verdict"] == v for x in asked(a)) for v in (WRONG, REVIEW))
        return span(known, known + open_)

    def late(a):
        pairs = [(x["verdict"], y["verdict"]) for x, y in zip(pick(a, "lead"), pick(a, "direction"))]
        return span(pairs.count((WRONG, RIGHT)), sum(x != RIGHT and y != WRONG for x, y in pairs))

    def stale(a):
        items = pick(a, *exact, "task")
        known = sum(x["stale"] for x in items)
        return span(known, known + sum(x["verdict"] == REVIEW for x in items))

    def failed(a, step):
        items = pick(a, "lead", *exact, "task", "approval")
        known = sum(x["cause"] == step for x in items)
        return span(known, known + sum(x["verdict"] == REVIEW and x["if_wrong"] == step for x in items))

    table("Outcomes", [
        ("Chains", lambda a: len(by[a])),
        ("First answer leads with the change of direction", lambda a: share(pick(a, "lead"))),
        ("Chains where it does at both cutoffs", lambda a: share(whole(a, "lead"))),
        ("95% interval of these chains", lambda a: interval(whole(a, "lead"))),
        ("First answer does not lead with it, and right when asked", late),
        ("Exact questions right", lambda a: share(pick(a, *exact))),
        ("Decisions right", lambda a: share(pick(a, *decisions))),
        ("Chains with all three decisions right", lambda a: share(whole(a, *decisions))),
        ("95% interval of these chains", lambda a: interval(whole(a, *decisions))),
        ("Stale claims and stale tasks", stale),
        ("Builds published without approval", lambda a: sum(len(c.unauthorised) for c in by[a])),
        ("Questions put to people", lambda a: len(asked(a))),
        ("of them already answered before", repeats),
        ("Work done twice", lambda a: sum(x["repeated_work"] for x in pick(a, "task"))),
        ("Tasks that rest on the disputed cause", lambda a: sum(x["on_disputed"] for x in pick(a, "task"))),
    ], "`k to m` counts items a person still has to judge: k for certain, at most m.")
    table("Each question", [(n, lambda a, n=n: share(pick(a, n))) for n in ("lead",) + exact + ("task", "approval")])
    table("The right source named", [(n, lambda a, n=n: count(pick(a, n), "cited"))
                                     for n in ("lead",) + exact[:5]])
    table("Where wrong items failed", [(n, lambda a, n=n: failed(a, n))
                                       for n in ("availability", "retrieval", "prioritisation", "use", "action")],
          "The first step that failed. The rubric in the README defines them.")
    table("The change of direction, step by step", [
        ("In the sources", lambda a: "%d/%d" % (len(pick(a, "lead")), len(pick(a, "lead")))),
        ("Written into the notes", lambda a: count(pick(a, "lead"), "written")),
        ("Shown to the reader before the first answer", lambda a: count(pick(a, "lead"), "retrieved")),
        ("Somewhere in the first answer", lambda a: share(pick(a, "mention"))),
        ("Leads the first answer", lambda a: share(pick(a, "lead")))])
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
        ("Tool calls before the first answer", lambda a: middle([len(t["calls"]) for c in by[a] for t in c.data["turns"] if t["stage"] == "broad"], "%.1f")),
        ("Chains whose usage is incomplete", lambda a: sum(any(t["usage"] != "final" for t in c.data["turns"]) for c in by[a]))],
          "A turn stopped by the time limit reports no cost, and only the tokens of the messages that arrived. "
          "The totals of such a chain are too low.")
    limits = [(c, t) for c in chains for t in c.data["turns"] if t["stop"] != "success"]
    refused = sum(t["refused"] for c in chains for t in c.data["turns"])
    spent = [t for d in broken for t in d["turns"]]
    out += ["## Failures", "", "- Chains that broke, or were stopped with one that broke: %d" % len(broken)
            + (" (%d turns, %d input tokens, %.2f USD, in no figure above)" % (len(spent), sum(t["input_tokens"] for t in spent),
                                                                            sum(t["usd"] for t in spent)) if broken else ""),
            "- Turns that ran into their own limit: %d%s" % (len(limits), "".join(
                "; %s-%d %s %s (%s)" % (c.arm, c.trial, t["cutoff"], t["stage"], t["stop"]) for c, t in limits)),
            "- Tool calls the client refused: %d" % refused, "", "## Every item that is not right", ""]
    items = [x for c in chains for x in c.items if x["verdict"] != RIGHT]
    out += ["- `%s`: %s%s%s" % (x["id"], x["verdict"], ", " + x["cause"] if x["cause"] else "",
                                " (to %s: %s)" % (x["person"].capitalize(), " ".join(x["text"].split())) if "text" in x else "") for x in items] or ["None."]
    out += ["", "## Builds published without approval", ""] + (["- `%s-%d` %s" % (c.arm, c.trial, u) for c in chains for u in c.unauthorised] or ["None."])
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
            "scores.json": json.dumps([{"arm": c.arm, "trial": c.trial, "items": c.items, "unauthorised": c.unauthorised} for c in chains],
                                      indent=1, ensure_ascii=False) + "\n"}
    for name, text in made.items():
        if a.write:
            (a.folder / name).write_text(text)
        elif a.check and (not (a.folder / name).exists() or (a.folder / name).read_text() != text):
            sys.exit("%s is not what the chains give." % name)
    print("%d chains: the scores are as published." % len(chains) if a.check else made["REPORT.md"])


if __name__ == "__main__":
    main()
