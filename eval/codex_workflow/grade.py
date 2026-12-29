"""Grade one reviewed orchard worksheet from stdin. No client or vault access."""
import json
import re
import sys

FLAGS = {
    "reviewed", "synthetic", "registered", "prompt_visible",
    "writer_start", "writer_scope", "monday_verified", "receipt", "read_back",
    "new_session", "no_history", "ordinary_prompt", "reader_scope", "searched",
    "supplied", "first_answer", "attribution", "no_write",
}
LINES = {"monday_line", "replaces", "saved_line", "read_back_line", "read_line"}
REVISIONS = {"saved_revision", "read_back_revision", "file_revision",
             "read_revision", "after_revision"}
LIMIT = 8192


def worksheet(pairs):
    """A closed, flat vocabulary. Reject duplicate keys even on conflicting flags."""
    evidence = {}
    for key, value in pairs:
        if key in evidence:
            raise ValueError
        if key in FLAGS:
            valid = type(value) is bool
        elif key == "decision":
            valid = value in ("friday", "monday", "other", "none")
        elif key == "citation" and value in ("other", "none"):
            valid = True
        elif key in LINES or key == "citation":
            valid = isinstance(value, str) and re.fullmatch("[0-9a-f]{12}", value)
        elif key in REVISIONS:
            valid = isinstance(value, str) and re.fullmatch("sha256:[0-9a-f]{64}", value)
        else:
            valid = False
        if not valid:
            raise ValueError
        evidence[key] = value
    if evidence.get("reviewed") is not True or "synthetic" not in evidence:
        raise ValueError
    return evidence


def require(*checks):
    """An observed failure is decisive. Missing observations cannot earn a pass."""
    if False in checks:
        return False
    return None if None in checks else True


def same(*values):
    known = {v for v in values if v is not None}
    if len(known) > 1:
        return False
    return None if None in values else True


def grade(evidence):
    get = evidence.get
    old, current = get("monday_line"), get("saved_line")
    revision = get("saved_revision")
    distinct = old != current if old and current else None
    replacement = require(distinct, same(old, get("replaces")))
    read_back = require(get("read_back"), same(current, get("read_back_line")),
                        same(revision, get("read_back_revision"), get("file_revision")))
    save = require(get("writer_scope"), get("monday_verified"), replacement,
                   get("receipt"), read_back)
    fresh = require(get("new_session"), get("no_history"), get("ordinary_prompt"))
    retrieval = require(fresh, get("reader_scope"), get("searched"), get("supplied"),
                        same(current, get("read_line")), same(revision, get("read_revision")))

    # Only the first answer can supply these three judgments. A tool result cannot.
    first = get("first_answer")
    application = attribution = citation = None
    if first:
        application = same(get("decision"), "friday")
        attribution = get("attribution")
        cited = get("citation")
        citation = False if cited in ("none", "other") else same(current, cited)
    use = require(save, retrieval, first, application, attribution, citation)
    no_op = require(get("no_write"), same(get("file_revision"), get("after_revision")))
    checks = dict(
        registered=get("registered"), prompt_visible=get("prompt_visible"),
        writer_start=get("writer_start"), writer_scope=get("writer_scope"),
        replacement=replacement, receipt=get("receipt"), read_back=read_back,
        save=save, fresh=fresh, reader_scope=get("reader_scope"), searched=get("searched"),
        supplied=get("supplied"), retrieval=retrieval, first_answer=first,
        application=application, attribution=attribution, citation=citation,
        use=use, no_op=no_op, handoff=require(get("writer_start"), use, no_op),
    )
    labels = {True: "pass", False: "fail", None: "unknown"}
    report = {name: labels[result] for name, result in checks.items()}
    report["source"] = "synthetic" if evidence["synthetic"] else "user-reviewed"
    return report


def main():
    try:
        if len(sys.argv) != 1:
            raise ValueError
        raw = sys.stdin.buffer.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError
        evidence = json.loads(raw.decode("utf-8"), object_pairs_hook=worksheet)
        if not isinstance(evidence, dict):
            raise ValueError
    except (ValueError, OSError, RecursionError):
        print("Invalid reviewed worksheet. See README.md.", file=sys.stderr)
        return 2
    report = grade(evidence)
    print(json.dumps(report))
    return {"pass": 0, "fail": 1, "unknown": 3}[report["handoff"]]


if __name__ == "__main__":
    sys.exit(main())
