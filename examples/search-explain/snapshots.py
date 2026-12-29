"""Private, opt-in metadata for comparing a saved search with a live one."""

from hashlib import sha256
import json
import os
from pathlib import Path
import secrets


def digest(*values):
    return sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def binding(context, snapshot):
    # Detect mix-ups and accidental edits. Local files must still be trusted.
    return digest("search-explain-v1", context, snapshot)


def load(path, context):
    if not path.is_file():
        raise ValueError
    with path.open("rb") as source:
        data = source.read(4097)
    if len(data) > 4096:
        raise ValueError
    record = json.loads(data)
    snapshot = record["snapshot"]
    if record["binding"] != binding(context, snapshot):
        raise ValueError
    return snapshot


def save(path, context, snapshot):
    if path.resolve().is_relative_to(Path(context["root"])):
        raise ValueError
    record = dict(snapshot=snapshot, binding=binding(context, snapshot))
    with open(path, "x", encoding="utf-8",
              opener=lambda name, flags: os.open(name, flags, 0o600)) as output:
        json.dump(record, output)


def validity(body):
    return next((line["valid"] for line in body.get("lines", []) if "valid" in line), None)


def outside_path(note, path):
    return bool(path) and note != path and not note.startswith(path + "/")


def capture(search, body, scan, salt=None):
    if salt is None:
        salt = secrets.token_hex(16)
    filters = {key: digest(salt, search.get(key)) for key in ("mode", "path", "vault", "as_of")}
    filters["limit"] = search["limit"]
    filters["searched_vaults"] = digest(salt, scan.vaults)
    replacements = body.get("superseded", [])
    source = dict(revision=digest(salt, body["loc"]["checksum"]),
                  replacement=digest(salt, replacements), validity=digest(salt, validity(body)))
    result = "hit" if scan.rank else "miss"
    if scan.rank is None and scan.more:
        result = "unknown"
    observation = dict(result=result, rank=scan.rank, page=scan.page, hits_seen=scan.hits,
                       more=scan.more, partial_match=scan.fallback,
                       has_replacement=bool(replacements))
    return dict(salt=salt, filters=filters, source=source, observation=observation)


def assess(old, current, changes, search, body, scan):
    if "unknown" in (old["result"], current["result"]):
        return "incomplete"
    if old["result"] == "miss":
        return "no_baseline_hit"
    # A vault filter can change the returned vault list. A correction can
    # change both the links and the end of validity in a single operation.
    inputs = set(changes)
    if len(inputs) > 1 and inputs not in ({"vault", "searched_vaults"}, {"replacement", "validity"}):
        return "ambiguous"
    if "revision" in inputs:
        return "revision_changed"
    if inputs == {"mode"}:
        return "mode_changed"
    if current["result"] == "miss":
        loc = body["loc"]
        path = search.get("path")
        if inputs and inputs <= {"vault", "searched_vaults"} and loc["vault"] not in scan.vaults:
            return "scope_excluded"
        if inputs == {"path"} and outside_path(loc["note"], path):
            return "scope_excluded"
        day = search.get("as_of")
        valid = validity(body)
        if day and valid and (day < valid["from"] or ("to" in valid and day >= valid["to"])):
            if inputs == {"as_of"}:
                return "day_excluded"
            if (inputs == {"replacement", "validity"} and not old["has_replacement"]
                    and current["has_replacement"] and "to" in valid and day >= valid["to"]):
                return "replacement"
        return "unexplained"
    if inputs == {"limit"} and old["rank"] == current["rank"]:
        return "page_size_changed"
    if inputs:
        return "ambiguous"
    if old["rank"] != current["rank"]:
        return "rank_changed"
    return "same_rank"


def compare(before, search, body, scan):
    now = capture(search, body, scan, before["salt"])
    changes = [key for group in ("filters", "source") for key, value in now[group].items()
               if before[group][key] != value]
    old, current = before["observation"], now["observation"]
    if old["partial_match"] != current["partial_match"]:
        changes.append("partial_match")
    assessment = assess(old, current, changes, search, body, scan)
    if "revision" in changes and current["result"] == "hit":
        # A hit at the same coordinates now belongs to a different citation.
        current = dict(current, result="different_revision", rank=None)
    return dict(before=old, now=current, changes=changes, assessment=assessment)
