"""A case nobody has read: the same kind of handoff with everything about it drawn at random.

`case(seed)` gives the same case for the same seed. Names, the subject of the decision,
its values, the wording, the order of the lines, the number of corrections, the note a
correction is written to, and whether the next agent works for the same person or for a
teammate all come from the seed, so nobody has seen the case `run.py` asks about. The
sentence forms below are committed, and `reader.py` was written knowing them: what is
unseen is what they are filled with and how they are put together. Python standard
library only.
"""

import random

SYLLABLES = ["bar", "den", "fal", "gor", "hal", "kes", "lum", "mor", "nev", "pel", "rin", "sol", "tav", "vor", "wex",
             "zim"]
PEOPLE = ["amina", "bruno", "chen", "dalia", "emeka", "freya", "goran", "hana"]
AGENTS = ["scribe", "courier", "ledger", "beacon", "piper", "quill"]
SUBJECTS = {
    "launch day": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"],
    "retention period": ["14 days", "30 days", "60 days", "90 days"],
    "default region": ["Oslo", "Lisbon", "Osaka", "Quito"],
    "batch size": ["100 rows", "250 rows", "500 rows", "2000 rows"],
    "support tier": ["bronze", "silver", "gold", "platinum"],
    "request timeout": ["5 seconds", "10 seconds", "30 seconds", "45 seconds"],
}
DECISION = ["The {p} {subject} is {v}", "For {p} the {subject} is set to {v}", "{p} takes {v} as its {subject}"]
# Some of these do not name the project or the subject: only the pointer says what they are about.
CORRECTION = ["The {p} {subject} is now {v}; replaces {{replaces}}", "Changed to {v} after all, see {{replaces}}",
              "{v} instead, which replaces {{replaces}}"]
REJECTED = ["The alternative for {p} was {alt}, turned down because {why}",
            "{p} will not use the alternative of {alt}: {why}"]
ALT = ["a second vendor", "a manual checklist", "a shared queue", "a nightly export"]
WHY = ["nobody could own it", "it doubled the cost", "the audit forbids it", "it needs a new contract"]
HUNCH = ["{p} was probably held up by {cause}", "Perhaps {cause} is what slows {p} down"]
CAUSE = ["the certificate renewal", "a hiring freeze", "the holiday rota", "an old firewall rule"]
NEXT = ["The next task on {p} is to {task}", "Next task, for {p}: {task}"]
TASK = ["rehearse the rollback", "write the runbook", "ask legal for the final wording", "clear the backlog"]
CHATTER = ["the room is ours until noon.", "I will send the minutes.", "no news from the vendor.",
           "we skip the demo today."]


def case(seed):
    r = random.Random(seed)
    project, other = r.sample(sorted({(a + b).capitalize() for a in SYLLABLES for b in SYLLABLES if a != b}), 2)
    owner, mate = r.sample(PEOPLE, 2)
    writer, successor = r.sample(AGENTS, 2)
    subject, absent = r.sample(sorted(SUBJECTS), 2)
    values = r.sample(SUBJECTS[subject], r.choice([2, 3]))     # one or two corrections
    team, person = project.lower(), "person:" + owner
    main = {"note": "decisions/%s.md" % team, "title": "%s decisions" % project, "type": "decision"}
    side = {"note": "projects/%s-log.md" % team, "title": "%s log" % project, "type": "project"}

    said = []       # what the lines cite, in the order of the meetings below

    def line(key, category, provenance, text, meeting, **more):
        said.append((meeting, key, text.replace("{replaces}", "what we had")))
        return dict({"key": key, "category": category, "provenance": provenance, "text": text}, **more)

    first = [
        line("decision", "decision", "stated",
             r.choice(DECISION).format(p=project, subject=subject, v=values[0]), 0),
        line("rejected", "rejected", "stated",
             r.choice(REJECTED).format(p=project, alt=r.choice(ALT), why=r.choice(WHY)), 0),
        # Another project, with a value for the same subject and for the one nobody
        # decided here: the nearest wrong answers.
        line("other-subject", "decision", "stated",
             r.choice(DECISION).format(p=other, subject=subject, v=r.choice(SUBJECTS[subject])), 0),
        line("other-absent", "decision", "stated",
             r.choice(DECISION).format(p=other, subject=absent, v=r.choice(SUBJECTS[absent])), 0),
    ]
    second = [
        line("hunch", "fact", "hunch", r.choice(HUNCH).format(p=project, cause=r.choice(CAUSE)), 0),
        line("other-hunch", "fact", "hunch", r.choice(HUNCH).format(p=other, cause=r.choice(CAUSE)), 0),
        line("next", "next", "stated", r.choice(NEXT).format(p=project, task=r.choice(TASK)), 0),
    ]
    r.shuffle(first)
    r.shuffle(second)
    by_owner = {"as": person, "for": [], "client": {"name": "handoff-terminal", "version": "1"}}
    sessions = [
        dict(by_owner, writes=[dict(main, lines=first)]),
        {"as": "agent:" + writer, "for": [person], "client": {"name": "handoff-first-agent", "version": "1"},
         "model": "example/first-model", "writes": [dict(side, lines=second)]},
    ]
    before = "decision"
    for i, value in enumerate(values[1:], 1):
        key = "correction-%d" % i
        text = r.choice(CORRECTION).format(p=project, subject=subject, v=value)
        where = r.choice([main, side])
        sessions.append(dict(by_owner, writes=[{"note": where["note"], "lines": [
            line(key, "supersedes", "stated", text, i, replaces=before)]}]))
        before = key

    # Each meeting is what was said in it, in an order of its own, with a remark between.
    sources, cites = [], {}
    for m in range(len(values)):
        messages = [(k, t) for meeting, k, t in said if meeting == m] + [(None, t) for t in r.sample(CHATTER, 2)]
        r.shuffle(messages)
        title = "%s meeting %d" % (project, m + 1)
        sources.append({"path": "sources/meetings/%s-%d.md" % (team, m + 1), "title": title,
                        "messages": ["%s: %s" % (owner.capitalize(), t) for _, t in messages]})
        for i, (k, _) in enumerate(messages, 1):
            if k:
                cites[k] = {"sources": [{"title": title, "at": "m%d" % i}], "date": "2026-12-%02d" % (m + 1)}
    for s in sessions:
        for w in s["writes"]:
            for l in w["lines"]:
                l.update(cites[l["key"]])

    user = r.choice([owner, mate])
    questions = [
        {"id": "current", "text": "What is the %s of %s?" % (subject, project), "expect": [before]},
        {"id": "rejected", "text": "Which alternative for %s was rejected?" % project, "expect": ["rejected"]},
        {"id": "unresolved", "text": "What about %s is still only a hunch?" % project, "expect": ["hunch"]},
        {"id": "next", "text": "What is the next task on %s?" % project, "expect": ["next"]},
        {"id": "unknown", "text": "What is the %s of %s?" % (absent, project), "expect": []},
    ]
    r.shuffle(questions)
    return {
        "id": "unseen-%s" % seed,
        "about": "Drawn from seed %s by eval/handoff/unseen.py." % seed,
        "organisation": "%s-works" % team,
        "people": {owner: {"teams": [team]}, mate: {"teams": [team]}},
        "agents": {writer: {"kind": "ai", "owner": person},
                   successor: {"kind": "ai", "owner": "person:" + user}},
        "vault": "team/" + team,
        "sources": sources, "sessions": sessions,
        "reader": {"as": "agent:" + successor, "for": ["person:" + user],
                   "client": {"name": "handoff-second-agent", "version": "1"}},
        "questions": questions,
    }
