"""What the answers must be. Nothing here talks to a server, so that
`hosted_identity_test.py` can hand every rule a wrong answer and see it refused.

Each function returns a list of problems, empty when all is well.
"""

import hashlib
import json
import re

import fixture

UNAUTHORIZED = {"error": {"code": "refused", "message": "unauthorized"}}
FLOOR = 0.1        # seconds a refused token takes at least (contract 7.4)
# Every member of an event of the live activity, at any depth (`Event` in api-v1.json).
EVENT = {"seq", "t", "session", "tool", "ok", "ms", "transport", "via", "chain", "client", "args_summary",
         "counts", "hits", "edges", "lines", "subject", "touched", "kind", "vault", "note", "line_id", "rank",
         "repo", "path", "symbol", "commit", "write", "line_ids", "error", "code", "message"}


# ---- the access matrix ----

def matrix_problems(cells):
    """`cells[caller, vault]` holds what was seen three ways: `reported` by the server
    ("rw", "r" or "-"), and whether a `read` and a `write` that were tried went through."""
    problems = []
    for caller in fixture.CALLERS:
        for vault in fixture.VAULTS:
            want, seen = fixture.cell(caller, vault), cells.get((caller, vault))
            where = "%s, %s" % (caller, vault)
            if seen is None:
                problems.append("%s: not tried" % where)
                continue
            if seen["reported"] != want:
                problems.append("%s: the server reports %r, not %r" % (where, seen["reported"], want))
            for act, allowed in (("read", want != "-"), ("write", want == "rw")):
                if seen[act] is not allowed:
                    problems.append("%s: a %s %s" % (where, act, "went through" if seen[act] else "was refused"))
    return problems


def observed(cells):
    """The cells as the matrix prints them, from the reads and writes alone."""
    return {key: "rw" if c["read"] and c["write"] else "r" if c["read"] else "w" if c["write"] else "-"
            for key, c in cells.items()}


def author_problems(label, caller, author):
    """The author of a line that `caller` wrote (contract 7.5)."""
    chain = fixture.CALLERS[caller]
    want = {"actor": chain[-1], "chain": chain, "owners": fixture.owners(caller),
            "kind": "ai" if fixture.is_ai(caller) else "human", "identity_trust": "credential",
            "origin": "record"}
    return ["%s: author.%s is %r, not %r" % (label, key, author.get(key), value)
            for key, value in want.items() if author.get(key) != value]


def reference(token):
    """What a write log says of the credential with this token (contract 7.5)."""
    stored = hashlib.sha256(token.encode()).hexdigest()
    return hashlib.sha256(("exograph-credential-ref/1\n" + stored).encode()).hexdigest()[:16]


# ---- what must not surface ----

def words_problems(label, caller, text, readable=None, sent=""):
    """`text`, the JSON of an answer, holds nothing of a vault that `caller` does not
    read: not its word, and not its name. What the caller had `sent` may come back, and
    that alone: who names a vault may not be told the word of its note."""
    readable = fixture.readable(caller) if readable is None else readable
    folded, sent, problems = text.lower(), sent.lower(), []
    for vault, (word, _) in fixture.VAULTS.items():
        if vault in readable:
            continue
        if word in folded and word not in sent:
            problems.append("%s: %s was given the word of %s" % (label, caller, vault))
        # `org` is a part of many words, so it counts where a string of the JSON starts
        # with it: alone, or before a note's path.
        name = r'"org(?=[\\":/])' if vault == "org" else re.escape(vault) + r"(?![a-z0-9-])"
        if re.search(name, folded) and not re.search(name, sent) and not sent.endswith("=" + vault):
            problems.append("%s: %s was told of %s" % (label, caller, vault))
    return problems


def page_problems(label, key, ok, body, want, more, readable, identifiers):
    """Check the decoded answer as well as the run's check of the wire. None means
    the cursor must expire. An empty list means a successful page with no entries."""
    text = json.dumps(body)
    problems = words_problems(label, "the reader", text, readable)
    for vault, values in identifiers.items():
        if vault not in readable and any(value in text for value in values):
            problems.append(label + ": restricted identifier from " + vault)
    if not isinstance(body, dict):
        return problems + [label + ": missing page"]
    if want is None:
        error = body.get("error")
        if ok or set(body) != {"error"} or not isinstance(error, dict) or set(error) != {"code", "message"} \
                or error["code"] != "cursor_expired" or not isinstance(error["message"], str):
            problems.append(label + ": expected cursor_expired")
    elif not ok or "error" in body or body.get(key) != want:
        problems.append(label + ": missing or unexpected entries")
    else:
        cursor = body.get("cursor")
        valid = (isinstance(cursor, str) and bool(cursor)) if more else "cursor" not in body
        if body.get("more") is not more or not valid:
            problems.append(label + ": wrong more or cursor")
    return problems


def cut(event, readable, covered):
    """What somebody who reads only `readable` is shown of another's call (contract 7.8,
    row 100, and `args_summary` in api-v1.json): no place out of reach, counts of what is
    left, ranks closed up, and the words of the question unless they are about a place
    out of reach. A search is about all the vaults it `covered`."""
    event, seen = json.loads(json.dumps(event)), lambda place: place.get("vault") is None or place["vault"] in readable
    lost = "subject" in event and not seen(event["subject"])
    if lost:
        del event["subject"]
        if "lines" in event.get("counts", {}):
            event["counts"]["lines"] = 0
    if "write" in event and not seen(event["write"]):
        del event["write"]
    left = [place for place in event.get("touched", ()) if seen(place)]
    gone = len(event.get("touched", ())) - len(left)
    if gone:
        for count in ("hits", "edges"):
            if count in event.get("counts", {}):
                event["counts"][count] -= gone
        ranks = [place for place in left if "rank" in place]
        for n, place in enumerate(ranks, 1):
            place["rank"] = n
        event["touched"] = left
        if not left:
            del event["touched"]
    if lost or event["tool"] == "search" and not covered <= readable:
        event.pop("args_summary", None)
    return event


def trace_problems(label, page):
    """A page of `/api/trace` has its events, its two cursors and `reset`, and nothing
    beside them or in them that the contract does not know (`TracePage` in api-v1.json).
    A count of calls or notes held back would be such a thing."""
    problems = ["%s has %r" % (label, name) for name in sorted(
        set(page) - {"events", "older", "newest", "reset"} | members(page.get("events", [])) - EVENT)]
    if "events" not in page:
        problems.append("%s has no events" % label)
    for cursor in ("older", "newest"):
        if cursor in page and not re.fullmatch(r"[0-9a-f]{1,32}-[0-9]{1,20}", str(page[cursor])):
            problems.append("%s: %s is no cursor: %r" % (label, cursor, page[cursor]))
    if page.get("reset", True) is not True:
        problems.append("%s: reset is %r" % (label, page["reset"]))
    return problems


def left_problems(label, read, write, changed):
    """Somebody who has left the team asks for its note and writes to its vault: each is
    (ok, body), and `changed` what `disk_problems` says of the vaults since."""
    codes = [None if ok else body["error"]["code"] for ok, body in (read, write)]
    return ["%s: %s gives %s, not %s" % (label, act, code or "what was asked", want) for act, code, want in zip(
        ("a read", "a write"), codes, ("not_found", "refused")) if code != want] + [
            "%s: %s" % (label, p) for p in changed]


def since_problems(label, events, asked, word, vault, nowhere, readable, ids):
    """The calls of somebody who has left the team of `vault`, made since then. `asked`
    has (what, span, span): the first and the last `seq` of the questions about the note
    there, and those of the same questions about nothing. The events of the two may
    differ in the names that were asked for and nowhere else. The other events were not
    asked about the vault, so they have no word of it. `ids` are the lines of the vault."""
    def within(span):
        return [{k: v for k, v in e.items() if k not in ("seq", "t", "ms")}
                for e in events if span[0] <= e["seq"] <= span[1]]

    problems, by_name = [], []
    for what, about, nothing in asked:
        real, absent = within(about), within(nothing)
        by_name += [about, nothing]
        if not real or len(real) != len(absent):
            problems.append("%s: %s: %d calls about the note, %d about none" % (label, what, len(real), len(absent)))
        problems += ["%s: %s: a %s tells the note from none: %s" % (label, what, one["tool"], json.dumps(one)[:300])
                     for one, other in zip(real, absent) if tells_apart(one, other, word, vault, nowhere)]
        problems += words_problems("%s: %s" % (label, what), "nothing", json.dumps(absent), readable)
    others = [e for e in events if not any(first <= e["seq"] <= last for first, last in by_name)]
    problems += words_problems(label, "somebody who left", json.dumps(others), readable)
    text = json.dumps(events)
    return problems + ["%s: the id of a line in %s" % (label, vault) for line_id in ids if line_id in text]


# ---- what a write leaves on disk ----

def disk_problems(before, after, landed):
    """`before` and `after` are all files below `vaults`, {path: content}. Only the notes
    that `landed`, as (vault, note), may be new, and nothing else may have changed, in a
    vault or beside them all, but for the records of the vaults that were written to."""
    notes = {"%s/%s" % key for key in landed}
    records = tuple(vault + "/.exograph/" for vault, _ in landed)
    problems = ["%s was not there after its write" % path for path in sorted(notes - set(after))]
    for path in sorted(set(before) | set(after)):
        if before.get(path) != after.get(path) and not (path.startswith(records) or path in notes - set(before)):
            problems.append("%s %s" % (path, "is new" if path not in before else
                                       "is gone" if path not in after else "changed"))
    return problems


def set_problems(label, got, want):
    got, want = set(got), set(want)
    if got == want:
        return []
    return ["%s: missing %s, not expected %s" % (label, sorted(want - got), sorted(got - want))]


def neutral(body, word, vault):
    """An answer with the names that were asked for taken out."""
    text = json.dumps(body, sort_keys=True)
    for name in (word, word.capitalize()):
        text = text.replace(name, "<word>")
    return re.sub(r"(?<![\w/-])%s(?![\w/-])" % re.escape(vault), "<vault>", text)


def tells_apart(real, absent, word, vault, absent_vault):
    """Whether the answer about something hidden can be told from the answer about
    something that does not exist, once the names in the questions are taken out."""
    return neutral(real, word, vault) != neutral(absent, fixture.ABSENT_WORD, absent_vault)


# ---- when a credential stops working ----

def unauthorized_problems(label, answer):
    """The one answer of contract 7.4 to a token that is not good."""
    problems = []
    if answer.status != 401:
        return ["%s: HTTP %d, not 401" % (label, answer.status)]
    if answer.headers.get("www-authenticate") != "Bearer":
        problems.append("%s: 401 without WWW-Authenticate: Bearer" % label)
    try:
        body = answer.json()
    except ValueError:
        body = answer.body
    if body != UNAUTHORIZED:
        problems.append("%s: the 401 says %s" % (label, str(body)[:200]))
    if answer.took < FLOOR:
        problems.append("%s: refused after %.1f ms, sooner than 100 ms" % (label, 1000 * answer.took))
    return problems


def cutoff_problems(label, probes, before, after):
    """`probes` are answers in the order they were asked for. None whose status came by
    `before` may be a refusal, however long its body took, and those that began at `after`
    or later must be. In between either is right, but a credential that was refused never
    works again."""
    problems, refused = [], False
    served = [p for p in probes if p.ended <= before]
    late = [p for p in probes if p.began >= after]
    if not served:
        problems.append("%s: no request ended before the cutoff, so nothing shows it worked" % label)
    if not late:
        problems.append("%s: no request began after the cutoff" % label)
    for p in probes:
        if p.status not in (200, 401):
            problems.append("%s: HTTP %d" % (label, p.status))
        elif p.status == 200 and p.began >= after:
            problems.append("%s: served %.3f s after the cutoff" % (label, p.began - after))
        elif p.status == 401 and p.told <= before:
            problems.append("%s: refused %.3f s before the cutoff" % (label, before - p.told))
        elif p.status == 200 and refused:
            problems.append("%s: served again after a refusal" % label)
        if p.status == 401:
            refused = True
            problems += unauthorized_problems(label, p)
    return problems


def denied_problems(label, events, ended, cutoff, limit, late):
    """A live activity stream whose credential stopped working at `cutoff`: calls came
    before, the server says `denied` within `limit` seconds, sends nothing after that
    and ends. Until then it may send calls from before the cutoff, and not the one with
    the words `late`, which somebody else of the same name made after it."""
    denied = [at for at, event, _ in events if event == "denied"]
    if not any(event == "call" and at <= cutoff[0] for at, event, _ in events):
        return ["%s: no call came before the cutoff, so nothing shows the stream worked" % label]
    if not denied:
        return ["%s: the stream was never told `denied`" % label]
    problems = ["%s: was sent a call made after the cutoff" % label for _, event, data in events
                if event == "call" and json.loads(data).get("args_summary") == late]
    if denied[0] < cutoff[0]:
        problems.append("%s: denied %.3f s before the cutoff" % (label, cutoff[0] - denied[0]))
    if denied[0] - cutoff[1] > limit:
        problems.append("%s: denied only %.1f s after the cutoff" % (label, denied[0] - cutoff[1]))
    said = [data for _, event, data in events if event == "denied"][0]
    if not is_error(said, "the credential is no longer valid"):
        problems.append("%s: `denied` says %s" % (label, said[:200]))
    if events[-1][1] != "denied" or len(denied) != 1:
        problems.append("%s: the stream went on after `denied`" % label)
    if ended is None:
        problems.append("%s: the stream stayed open after `denied`" % label)
    return problems


def is_error(text, message):
    """Whether `text` is the body of contract 3.3 with code `refused`, nothing beside it
    and a message that starts with `message`."""
    try:
        error = json.loads(text)
        return set(error) == {"error"} and set(error["error"]) == {"code", "message"} \
            and error["error"]["code"] == "refused" and error["error"]["message"].startswith(message)
    except (ValueError, TypeError, AttributeError):
        return False


def members(value):
    """The name of every member in some JSON, at any depth."""
    if isinstance(value, dict):
        return set(value).union(*map(members, value.values()))
    return set().union(*map(members, value)) if isinstance(value, list) else set()


def lockout_problems(label, answers, allowed):
    """Wrong tokens for one credential id from one address: `allowed` times 401, and 429
    with a time to wait from then on."""
    problems = []
    if len(answers) <= allowed:
        problems.append("%s: only %d tries" % (label, len(answers)))
    for n, answer in enumerate(answers, 1):
        if n <= allowed:
            problems += unauthorized_problems("%s, try %d" % (label, n), answer)
            continue
        wait = answer.headers.get("retry-after", "")
        if answer.status != 429 or not wait.isdigit() or not 1 <= int(wait) <= 60:
            problems.append("%s, try %d: HTTP %d, Retry-After %r" % (label, n, answer.status, wait))
        elif not is_error(answer.body, "too many failed attempts"):
            problems.append("%s, try %d: the 429 says %s" % (label, n, answer.body[:200]))
        elif answer.took < FLOOR:
            problems.append("%s, try %d: 429 after %.1f ms" % (label, n, 1000 * answer.took))
    return problems
