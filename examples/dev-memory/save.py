#!/usr/bin/env python3
"""Writes one approved preview of check.py, and nothing else.

    python3 examples/dev-memory/save.py <code from the preview> <<< '{"note": ...}'
    python3 examples/dev-memory/save.py <code from the preview> --bound <proposal.json>

Run it only after the person said save to that preview. It binds the proposal to the exact
supporting revisions reviewed (sources, cited code and indexed commit, superseded notes and
lines, and the destination note), re-reads them under the saving identity immediately before
append, and writes over a second connection that is shown the cited sources and nothing else.
If any supporting revision mismatches or cannot be verified, it writes nothing, keeps the
unsaved proposal available for comparison, and requests renewed review."""
import json
import os
import shlex
import sys

from check import (BUNDLE_VERSION, already_saved, already_saved_proposal, as_approved, check, dir_identity,
                   format_findings, load_bundle, opened, token, verify_revisions, write_json_file)
from memory import REPO, Session, Stop, pinned, place, same_dir, shown


def approved(memory, config, vault, proposal, code, directory, bound=None):
    """The write the preview showed and its bound supporting revisions, or a stop."""
    if bound is not None:
        if bound["code"] != code:
            raise Stop("The approval code does not match the bound proposal. Check it again and show the new preview.")
        if bound["vault"] != vault:
            raise Stop("Bound proposal is for vault %s, not %s. Check it again and show the new preview."
                       % (bound["vault"], vault))
        if bound["project"] != config["project"]:
            raise Stop("Bound proposal is for project %s, not %s. Check it again and show the new preview."
                       % (bound["project"], config["project"]))
        if bound["author"] != [config["person"], config["agent"]]:
            raise Stop("Bound proposal was reviewed by %s, not %s. Check it again and show the new preview."
                       % (" > ".join(bound["author"]), " > ".join([config["person"], config["agent"]])))
        if bound["directory"] != directory:
            raise Stop("This is not the memory the preview was for. Check it again and show the new preview.")
        if token(config, bound["proposal"], bound["args"], bound["revisions"], directory) != code:
            raise Stop("Bound proposal does not match its approval code. Check it again and show the new preview.")
        memory.writable(vault)
        findings = verify_revisions(memory, vault, bound["revisions"])
        problems = [f for f in findings if f[0] != "unchanged"]
        if problems and all(kind in ("destination", "supersedes") for _, kind, _, _ in problems):
            matched = already_saved(memory, vault, bound, config["agent"])
            if matched is not None:
                raise Stop("\n".join(["There is nothing new to save."]
                                     + ["  Already recorded at %s" % place(l["loc"]) for l in matched]))
            if all(kind == "destination" for _, kind, _, _ in problems):
                try:
                    args, lines, _, _ = check(memory, proposal, vault)
                except Stop:
                    args, lines = None, []
                else:
                    if args is None:
                        raise Stop("\n".join(["There is nothing new to save."] + lines))
        if problems:
            raise Stop("\n".join(["Renewed review required before saving:"] + format_findings(problems)))
    try:
        args, lines, _, revisions = check(memory, proposal, vault)
    except Stop as why:
        if bound is not None:
            refreshed = [f for f in verify_revisions(memory, vault, bound["revisions"]) if f[0] != "unchanged"]
            if refreshed:
                raise Stop("\n".join(["Renewed review required before saving:"] + format_findings(refreshed))) from None
            h_status, h_val = memory.head_lookup()
            if h_status != "ok":
                raise Stop("\n".join(["Renewed review required before saving:"] + format_findings([
                    ("missing", "code_head", "project %s" % memory.repo,
                     "cannot verify repository (%s)" % h_val)]))) from None
        elif "was superseded already" in str(why):
            matched = already_saved_proposal(memory, vault, proposal, config["agent"])
            if matched is not None:
                raise Stop("\n".join(["There is nothing new to save."]
                                     + ["  Already recorded at %s" % place(l["loc"]) for l in matched])) from None
        raise
    if args is None:
        raise Stop("\n".join(["There is nothing new to save."] + lines))
    if token(config, proposal, args, revisions, directory) != code:
        if bound is not None:
            refreshed = [f for f in verify_revisions(memory, vault, bound["revisions"]) if f[0] != "unchanged"]
            if refreshed:
                raise Stop("\n".join(["Renewed review required before saving:"] + format_findings(refreshed)))
        raise Stop("This is not what the preview showed: the proposal, a source, the note, the indexed commit or "
                   "the memory is another. Check it again and show the new preview.")
    return args, revisions


def write(memory, config, args, revisions, directory):
    """Re-reads every bound supporting revision under the saving identity immediately before
    append, then appends the lines over a connection that was shown the cited sources and nothing
    else, since the server keeps beside a line all that its connection was shown."""
    memory.writable(args["vault"])
    if revisions.get("code") is not None or revisions.get("supersedes") or "destination" in revisions:
        with Session(config, memory.chain) as verify:
            verify.writable(args["vault"])
            non_source = verify_revisions(verify, args["vault"], revisions, include=("code", "supersedes", "destination"))
            problems = [f for f in non_source if f[0] != "unchanged"]
            if problems:
                raise Stop("\n".join(["Renewed review required before saving:"] + format_findings(problems)))
    src_items = revisions.get("sources", ())
    src_findings = verify_revisions(memory, args["vault"], revisions, include=("sources",))
    src_problems = [(item, f) for item, f in zip(src_items, src_findings) if f[0] != "unchanged"]
    if src_problems:
        if len(src_problems) == 1:
            item, (status, _, label, detail) = src_problems[0]
            line = format_findings([src_problems[0][1]])[0]
            if status == "mismatch" and detail.startswith("changed "):
                raise Stop("%s changed since the preview.\n%s\nCheck it again and show the new preview." % (item["path"], line))
            if status == "missing":
                raise Stop("%s could not be read since the preview.\n%s\nCheck it again and show the new preview."
                           % (item["path"], line))
        raise Stop("\n".join(["Renewed review required before saving:"] + format_findings([f for _, f in src_problems])))
    if revisions.get("code") is not None:
        # Final indexed-head check on the write connection (status adds nothing to served notes/code).
        expected_head = revisions["code"]["head"]
        status, value = memory.head_lookup()
        if status in ("missing", "error"):
            raise Stop("\n".join(["Renewed review required before saving:"] + format_findings([
                ("missing", "code_head", "code repo %s" % memory.repo,
                 "cannot verify indexed commit (%s; reviewed %s)" % (value, expected_head[:12]))])))
        if value != expected_head:
            raise Stop("\n".join(["Renewed review required before saving:"] + format_findings([
                ("mismatch", "code_head", "code repo %s" % memory.repo,
                 "indexed commit changed (reviewed %s, now %s)" % (expected_head[:12], value[:12]))])))
    if not same_dir(config["root"], directory):
        raise Stop("The directory at root was replaced while this waited. Check it again and show the new preview.")
    try:
        ok, body = memory.call("note_append", **args)
    except Stop:
        sys.exit("It is not known whether this was saved. Look at %s in %s before you try again."
                 % (args["note"], args["vault"]))
    there = same_dir(config["root"], directory)     # the pinned link still leads to the exact reviewed memory inode
    if not ok:
        if not there:
            raise Stop("The directory at root was replaced while this waited. Check it again and show the new preview.")
        err = body["error"]
        if err["code"] == "stale_checksum":
            dest = revisions.get("destination", {})
            path, expected = dest.get("note", args["note"]), dest.get("checksum")
            detail = ("reviewed as new note, now exists" if expected is None
                      else "changed during save (reviewed %s)" % expected[:19])
            raise Stop("\n".join(["Renewed review required before saving:"] + format_findings([
                ("mismatch", "destination", "destination %s" % path, detail)])))
        raise Stop("note_append: %s" % err["message"])
    if not there:
        sys.exit("The directory at root was replaced during the save. The lines may be in the old one or in the "
                 "one there now: look at %s in %s in both." % (args["note"], args["vault"]))
    return body


def read_back(memory, args, body, agent):
    """The lines as the memory has them now, each with its place."""
    there = [(w["line"], w["line_id"]) for w in body["written"]]      # the same words twice have one id
    try:
        note = memory.note(args["vault"], body["note"])
    except Stop:
        note = None
    found = {(line["loc"]["lines"][0], line["loc"]["line_id"]): line for line in note["lines"]} if note else {}
    if not set(there) <= set(found):
        return "Saved to %s / %s, but it could not be read back. Look at the note." % (args["vault"], body["note"])
    lines, sent = [found[w] for w in there], args["observations"]
    same = len(lines) == len(sent) and all(as_approved(line["text"], o, agent) for line, o in zip(lines, sent))
    return "\n".join(["Saved, and read back:" if same else
                      "Saved, but not word for word what the preview showed. Show the person what is there now:"]
                     + ["  %s\n    %s" % (place(l["loc"]), l["text"]) for l in lines])


def not_replaced(body):
    """A word on each line that was to replace another and found it changed: both may stand now."""
    return ["Line %d of the note replaced nothing: the older line it names changed meanwhile and may still stand. Tell the "
            "person, and look at both." % u["line"] for u in body.get("unresolved") or []]


def keep_note(bound_path, keep_path, config, vault, code, proposal, reason, same, forbidden_roots):
    """Keeps the unsaved proposal available for comparison and says where it is."""
    if bound_path:
        return ("\nUnsaved proposal kept at %s\nCompare or re-check with: "
                "python3 examples/dev-memory/check.py --compare %s%s" % (bound_path, shlex.quote(bound_path), same))
    if keep_path and proposal is not None and config is not None:
        payload = {
            "version": BUNDLE_VERSION,
            "code": code,
            "vault": vault,
            "project": config["project"],
            "author": [config["person"], config["agent"]],
            "proposal": proposal,
            "reason": reason,
        }
        roots = list(forbidden_roots) + [dir_identity(config["root"]), REPO]
        write_json_file(keep_path, payload, roots, overwrite=False)
        return ("\nUnsaved proposal kept at %s\nRe-preview with: "
                "python3 examples/dev-memory/check.py --from %s%s" % (keep_path, shlex.quote(keep_path), same))
    return ""


def main():
    bound_path, keep_path, config, vault, code, proposal, same = None, None, None, None, None, None, ""
    forbidden_roots = []
    try:
        def add_flags(parser):
            parser.add_argument("--bound", metavar="FILE",
                                help="read the bound proposal and supporting revisions written by check.py --bind")
            parser.add_argument("--keep-unsaved", metavar="FILE",
                                help="write the unsaved proposal to FILE (outside the memory and checkout) if saving is refused")

        options, config, vault, _ = opened(__doc__, "code", allow_off=True, read_stdin=False, extra_args=add_flags)
        code = options.code
        same = "".join(" --%s %s" % (k, shlex.quote(v)) for k, v in (("config", options.config), ("share", options.share)) if v)
        if options.bound and options.keep_unsaved:
            raise Stop("--bound already keeps the unsaved proposal.")
        keep_path = options.keep_unsaved
        initial_root = dir_identity(config["root"])
        if initial_root is not None:
            forbidden_roots.append(initial_root)
        if config["capture"] != "ask":
            raise Stop("Capture is off for this project.")
        bound = None
        if options.bound:
            bound = load_bundle(options.bound)
            bound_path = options.bound
            proposal = bound["proposal"]
        else:
            try:
                proposal = json.load(sys.stdin)
            except ValueError as why:
                raise Stop("The proposal is not JSON: %s" % why) from None
        chain = [config["person"], config["agent"]]
        with pinned(config) as (pinned_config, directory):
            forbidden_roots.append(directory)
            with Session(pinned_config, chain) as memory:
                args, revisions = approved(memory, pinned_config, vault, proposal, code, directory, bound=bound)
            if not same_dir(pinned_config["root"], directory):
                raise Stop("The directory at root was replaced while this waited. Check it again and show the new preview.")
            with Session(pinned_config, chain) as memory:
                body = write(memory, pinned_config, args, revisions, directory)
                print(shown("\n".join(not_replaced(body) + [read_back(memory, args, body, config["agent"])])))
    except Stop as why:
        msg = str(why)
        note = ""
        if not msg.startswith("There is nothing new to save."):
            try:
                note = keep_note(bound_path, keep_path, config, vault, code, proposal, msg, same, forbidden_roots)
            except Stop as keep_err:
                note = "\n" + str(keep_err)
        sys.exit("Not saved. %s" % shown(msg + note))


if __name__ == "__main__":
    main()
