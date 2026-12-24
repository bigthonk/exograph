"""The writes of org.json as the documents a retrieval or memory tool is given.

One document per write, so that every tool seeded through this file is told the same
things, and the same things as the plain agent finds in its notes and their git history:
the note's title and path, the date, the writer, the chain the write was made for, and
the entry it replaced. What a writer had read is left out: these tools, like a folder,
have no place for it. The roster is a document per person and per agent (the baseline's
organisation.toml). Only a tool's own seeder decides how a document is stored.
"""
import hashlib, json, os
import gitenv, reach


def workspace(run_dir):
    """The workspace of a run: the folder in it, or the one its settings.json names (run.py)."""
    path = os.path.join(run_dir, "settings.json")
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f).get("workspace", os.path.join(run_dir, "workspace"))
    return os.path.join(run_dir, "workspace")


def sources(run_dir, repos=None):
    """What a store is built from, as digests: a seeder records them and its adapter holds
    the store to them, since access is decided by org.json as it is when a question is asked.
    `repos` is the workspace whose repositories count too."""
    with open(os.path.join(run_dir, "org.json"), "rb") as f:
        found = {"org.json": "sha256:" + hashlib.sha256(f.read()).hexdigest()}
    for r in sorted(os.listdir(os.path.join(repos, "repos"))) if repos else []:
        found["repos/" + r] = gitenv.git(os.path.join(repos, "repos", r), "rev-parse", "HEAD").strip()
    return found


def documents(model):
    """[{"id", "vault", "text", "note", "date", "writer", "chain", "category", "replaces"}],
    in the order the writes were made."""
    by_id, out = {}, []
    for e in model["events"]:
        by_id[e["id"]] = e
        lines = ["%s (%s/%s)" % (e["title"], e["vault"], e["note"]),
                 "[%s] %s" % (e["category"], e["text"]),
                 "Written on %s by %s." % (e["date"], e["by"])]
        if len(e["chain"]) > 1:
            lines.append("Acting for: %s." % " > ".join(e["chain"][:-1]))
        old = by_id[e["supersedes"]] if e.get("supersedes") else None
        if old:
            lines.append("Replaces the entry of %s by %s: %s" % (old["date"], old["by"], old["text"]))
        out.append({"id": e["id"], "vault": e["vault"], "note": e["note"], "date": e["date"], "writer": e["by"],
                    "chain": " > ".join(e["chain"]), "category": e["category"], "replaces": e.get("supersedes"),
                    "text": "\n".join(lines)})
    return out


def roster(model):
    """The people and agents, as documents of the vault `org`."""
    org, out = model["org"], []
    for p, d in sorted(org["people"].items()):
        out.append((p, "%s (%s) is a person. Teams: %s." % (d["name"], p, ", ".join(d["teams"]) or "none")))
    for a, d in sorted(org["agents"].items()):
        kind, owner = d["owner"].split(":", 1)
        out.append((a, "%s is an agent of kind %s. Accountable for it: the %s %s. Teams: %s.%s" % (
            a, d["kind"], kind, owner, ", ".join(d["teams"]) or "none",
            " Ceiling: %s." % ", ".join(d["ceiling"]) if sorted(d["ceiling"]) != ["agent", "org", "person", "team"] else "")))
    return [{"id": "roster:" + name, "vault": "org", "note": "organisation/%s" % name, "date": "", "writer": "", "chain": "",
             "category": "roster", "replaces": None, "text": "Organisation roster\n" + text} for name, text in out]


def vaults(model, user, acting_for):
    """The vaults the asking chain may read (reach.py, the rule Exograph enforces)."""
    return sorted(reach.reach(model["org"], [x for x in (acting_for or "").split(" > ") if x] + [user]))
