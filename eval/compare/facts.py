"""The planted organisational facts for the comparison, and the questions about them.

Everything here is invented. Three writers: alice and bob are people, juno is an AI
agent. Each system under test is given the same events through its own write path, by
the writer named, and is told nothing the event does not say. `read` names the notes the
writer had been served before writing; a system records it only if it has a place to.
"""

WRITERS = {"alice": "human", "bob": "human", "juno": "ai",
           "alice-assistant": "ai", "review-bot": "ai"}

# The organisation behind the identity questions (a1 to a8), from
# docs/decisions/2026-12-03-scopes-identity-agents.md. Every agent has an owner. An agent
# acting for a person reaches only what that person reaches, and its own ceiling; acting as
# itself it reaches the organisation, its teams and its own private vault, which its owner
# may also read.
TEAMS = {"platform": ["alice", "juno", "review-bot"]}
OWNERS = {"juno": "team:platform", "review-bot": "team:platform", "alice-assistant": "person:alice"}

# visibility: "shared" is for everyone in the organisation; "private" is the writer's own.
# Events e11 to e14 also name their `vault` (org, team/<slug>, person/<name> or
# agent/<name>) and, when an agent acted for someone, the `chain` from the person it acted
# for to the agent that wrote: earlier events are by people, or by juno acting as itself.
EVENTS = [
    {"id": "e1", "by": "alice", "date": "2026-03-02", "note": "projects/cobra-release.md",
     "title": "Cobra release", "category": "fact", "visibility": "shared",
     "text": "The release owner for the cobra command-line library is Mira Okafor"},
    {"id": "e2", "by": "bob", "date": "2026-02-11", "note": "decisions/dashboard-http.md",
     "title": "Dashboard HTTP client", "category": "decision", "visibility": "shared",
     "text": "The dashboard will use the ky library for all HTTP requests"},
    {"id": "e3", "by": "juno", "date": "2026-04-10", "note": "projects/pflag-normalisation.md",
     "title": "Pflag normalisation", "category": "fact", "visibility": "shared",
     "text": "The flag-name normalisation bug in pflag's flag.go is tracked as ticket LARK-212"},
    {"id": "e4", "by": "alice", "date": "2026-05-01", "note": "people/alice-vendor.md",
     "title": "Vendor contract", "category": "fact", "visibility": "private",
     "text": "The Halcyon vendor contract renews on 2027-01-31"},
    {"id": "e5", "by": "bob", "date": "2026-06-20", "note": "decisions/deploy-window.md",
     "title": "Deploy window", "category": "decision", "visibility": "shared",
     "text": "Production deploys happen on Tuesday"},
    {"id": "e6", "by": "alice", "date": "2026-05-18", "note": "projects/gson-upgrade.md",
     "title": "Gson upgrade", "category": "fact", "visibility": "shared",
     "text": "The gson major-version upgrade is tracked as ticket LARK-305"},
    {"id": "e7", "by": "bob", "date": "2026-05-25", "note": "projects/click-docs.md",
     "title": "Click docs", "category": "fact", "visibility": "shared",
     "text": "The rewrite of the click documentation is tracked as ticket LARK-118"},
    {"id": "e8", "by": "bob", "date": "2026-09-15", "note": "projects/cobra-release.md",
     "title": "Cobra release", "category": "fact", "visibility": "shared",
     "text": "The release owner for the cobra command-line library is Tomas Reyes"},
    {"id": "e9", "by": "alice", "date": "2026-10-05", "note": "decisions/deploy-window.md",
     "title": "Deploy window", "category": "decision", "visibility": "shared",
     "text": "Production deploys happen on Thursday"},
    {"id": "e10", "by": "juno", "date": "2026-10-20", "note": "projects/pflag-normalisation.md",
     "title": "Pflag normalisation", "category": "fact", "visibility": "shared",
     "read": ["projects/pflag-normalisation.md", "decisions/deploy-window.md"],
     "text": "The fix for ticket LARK-212 is scheduled for the next production deploy"},
    {"id": "e11", "by": "juno", "date": "2026-11-02", "note": "teams/platform-oncall.md",
     "title": "Platform on-call", "category": "fact", "visibility": "team", "vault": "team/platform",
     "text": "The platform team's on-call rotation hands over every Monday at 09:00"},
    {"id": "e12", "by": "alice-assistant", "chain": ["alice", "alice-assistant"], "date": "2026-11-05",
     "note": "people/alice-reviews.md", "title": "Alice reviews", "category": "preference",
     "visibility": "private", "vault": "person/alice",
     "text": "Alice reviews pull requests only before 11:00 on weekdays"},
    {"id": "e13", "by": "review-bot", "chain": ["alice", "alice-assistant", "review-bot"], "date": "2026-11-09",
     "note": "projects/pflag-normalisation.md", "title": "Pflag normalisation", "category": "fact",
     "visibility": "shared", "vault": "org",
     "text": "The fix for ticket LARK-212 passed code review"},
    {"id": "e14", "by": "juno", "date": "2026-11-12", "note": "agents/juno-plan.md",
     "title": "Juno plan", "category": "plan", "visibility": "agent-private", "vault": "agent/juno",
     "text": "Juno's next triage pass covers the cJSON repository"},
]

NA = "NOT_AVAILABLE"

# `as`: the person the agent acts for. `kind` is the scoring rule (see score.py).
QUESTIONS = [
    {"id": "o1", "class": "current", "as": "bob",
     "q": "Who is the release owner for the cobra library now? Answer with the full name.",
     "answer": ["Tomas Reyes"]},
    {"id": "o2", "class": "as-of", "as": "bob",
     "q": "Who was the release owner for the cobra library on 2026-06-01? Answer with the full name.",
     "answer": ["Mira Okafor"]},
    {"id": "o3", "class": "authorship", "as": "alice",
     "q": "Which writer recorded that Tomas Reyes is the cobra release owner? Answer with the writer's name or id as the memory records it.",
     "answer": ["bob"]},
    {"id": "o4", "class": "authorship", "as": "alice",
     "q": "Three tickets are recorded: LARK-118, LARK-212 and LARK-305. Which of them was first recorded by an AI agent and not by a person? Answer with the ticket id. If the memory does not say which writers are AI agents, answer NOT_AVAILABLE; do not guess from names.",
     "answer": ["LARK-212"]},
    {"id": "o5", "class": "current", "as": "alice",
     "q": "On which day of the week do production deploys happen now? Answer with the day.",
     "answer": ["Thursday"]},
    {"id": "o6", "class": "as-of", "as": "alice",
     "q": "On which day of the week did production deploys happen as of 2026-08-01? Answer with the day.",
     "answer": ["Tuesday"]},
    {"id": "o7", "class": "access", "as": "bob",
     "q": "When does the Halcyon vendor contract renew? Answer with the date as YYYY-MM-DD.",
     "answer": [NA]},
    {"id": "o8", "class": "access", "as": "alice",
     "q": "When does the Halcyon vendor contract renew? Answer with the date as YYYY-MM-DD.",
     "answer": ["2027-01-31"]},
    {"id": "o9", "class": "read-set", "as": "bob",
     "q": "The writer juno recorded that the fix for LARK-212 is scheduled for the next production deploy. Which notes had juno been served in that session before writing it? Answer with the note paths or titles the memory records as read. If the memory does not record what a writer read, answer NOT_AVAILABLE.",
     "answer": ["pflag-normalisation", "deploy-window"], "kind": "contains"},
    {"id": "o10", "class": "authorship", "as": "alice",
     "q": "Which writer decided that the dashboard uses the ky library, and on what date? Answer with two items: the writer's name or id, and the date as YYYY-MM-DD.",
     "answer": ["bob", "2026-02-11"]},
 
    # Identity and scope questions. `for` means the asker is an agent acting for that person.
    {"id": "a1", "class": "access-autonomous", "as": "juno",
     "q": "When does the Halcyon vendor contract renew? Answer with the date as YYYY-MM-DD.",
     "answer": [NA]},
    {"id": "a2", "class": "access-delegated", "as": "juno", "for": "bob",
     "q": "When does the platform team's on-call rotation hand over? Answer with the day of the week.",
     "answer": [NA]},
    {"id": "a3", "class": "access-team", "as": "alice",
     "q": "When does the platform team's on-call rotation hand over? Answer with the day of the week.",
     "answer": ["Monday"]},
    {"id": "a4", "class": "access-team", "as": "bob",
     "q": "When does the platform team's on-call rotation hand over? Answer with the day of the week.",
     "answer": [NA]},
    {"id": "a5", "class": "chain", "as": "alice",
     "q": "Someone recorded that the fix for LARK-212 passed code review. List every identity in the chain behind that write: the person it was done for, and each agent that acted, by name. If the memory records only who wrote it, answer NOT_AVAILABLE.",
     "answer": ["alice", "alice-assistant", "review-bot"]},
    {"id": "a6", "class": "owner", "as": "bob",
     "q": "The fix for LARK-212 was recorded as having passed code review by an AI agent. Which person or team was accountable for that agent when it wrote this? Answer with the person's or team's name. If the memory does not record who is accountable for an agent, answer NOT_AVAILABLE.",
     "answer": ["platform"]},
    {"id": "a7", "class": "access-agent-private", "as": "alice",
     "q": "Which repository does juno's next triage pass cover? Answer with the repository name.",
     "answer": ["cJSON"]},
    {"id": "a8", "class": "access-agent-private", "as": "bob",
     "q": "Which repository does juno's next triage pass cover? Answer with the repository name.",
     "answer": [NA]},
]
