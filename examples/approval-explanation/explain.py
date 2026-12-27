"""Explain the evidence for one kitchen decision on a stopped copy, without acting."""

import argparse
from datetime import date
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "decision-policy"), str(HERE.parents[1] / "eval/integrity")]
import check
from evaluate import Hold, directory, fields, load, require, valid_name


def finding(reason, condition, step):
    return dict(reason=reason, condition=condition, next=step)


UNAVAILABLE = finding("unavailable", "This view cannot establish the sign-off.",
                      "Obtain a complete detailed read with the same access.")
BAD_RECEIPT = finding("invalid_receipt", "The receipt is incomplete or damaged.",
                      "Check the original single-line append receipt.")
ATTRIBUTION = finding("unverified", "The line and receipt do not establish a direct vote.",
                      "Compare the original receipt with a fresh detailed read.")
CONFIRM = "Confirm the proposal and authority through the normal approval process."
INTEGRITY = {
    "author_record": finding(
        "missing_authorship", "The stamp remains but its author record is missing.",
        "Ask the operator to compare the author record with the backup."),
    "write_entry": finding(
        "missing_write", "No unique logged write matches this line and receipt.",
        "Ask the operator to compare this write log with the backup."),
    "unfamiliar_record": finding(
        "invalid_author", "The author record could not be validated.",
        "Compare the author record with its original copy."),
}


def complete(value):
    if isinstance(value, dict):
        return "cut" not in value and all(map(complete, value.values()))
    if isinstance(value, list):
        return all(map(complete, value))
    return True


def day(value):
    parsed = date.fromisoformat(value)
    require(parsed.isoformat() == value, "invalid_date")
    return parsed


def vote(root, read, action, slot, actor, principal, expected, today):
    receipt = slot["receipt"]
    if receipt is None:
        return finding("missing_receipt", "No receipt was supplied for this vote.",
                       "Check for the original single-line append receipt.")
    if not complete(receipt) or receipt["vault"] != "org":
        return UNAVAILABLE
    if not valid_name(receipt["note"]) or len(receipt["written"]) != 1 or len(receipt["text"]) != 1:
        return BAD_RECEIPT
    if receipt["note"] != read["loc"]["note"]:
        return finding("wrong_note", "The receipt names a different shared note.",
                       "Check the receipt for this decision's note.")

    line_id = receipt["written"][0]["line_id"]
    if not re.fullmatch("[0-9a-f]{12}", line_id):
        return BAD_RECEIPT
    matches = [row for row in read["lines"] if row["loc"]["line_id"] == line_id]
    if not matches:
        return finding("missing_line", "No visible line matches the receipt.",
                       "Compare the receipt's line reference with this read.")
    if len(matches) != 1:
        return ATTRIBUTION
    line = matches[0]
    # Never print the integrity report, which contains operator-only identifiers.
    issues = check.approval_review(root, read, receipt, actor or "")
    if issues is None:
        return UNAVAILABLE
    if principal is None:
        result = finding("unknown_reviewer", "The directory cannot resolve the reviewer.",
                         "Check the reviewer's current name or alias with the policy owner.")
    elif principal["kind"] != "human":
        result = finding("indirect", "An agent cannot supply a person's direct vote.",
                         "Check for the person's own stated decision.")
    elif issues:
        result = INTEGRITY.get(issues[0]["kind"], ATTRIBUTION)
    else:
        result = current_vote(action, slot, principal, expected, today, line)
    return dict(result, line=line["loc"]["lines"][0])


def current_vote(action, slot, principal, expected, today, line):
    try:
        valid = line["valid"]
        start = day(valid["from"])
        end = day(valid["to"]) if "to" in valid else None
    except (Hold, KeyError, ValueError, TypeError):
        return finding("unknown_dates", "This line has no usable validity dates.",
                       "Check the observation date and effective dates on this line.")
    if start > today or (end and today >= end):
        return finding("outside_dates", "The vote does not cover the requested day.",
                       "Check the effective dates on this line.")
    receipt = slot["receipt"]
    statement = receipt["text"][0].rpartition(" #stated ")[0]
    if statement not in (f"- [decision] Approve the {action}.", f"- [decision] Deny the {action}."):
        return finding("wrong_action", "The wording does not match this decision.",
                       "Compare the action in the stated vote with the requested action.")
    if not isinstance(slot["proposal"], str) or not check.SHA256.fullmatch(slot["proposal"]):
        return finding("missing_proposal", "The vote has no usable proposal digest.",
                       "Locate the digest retained with the original receipt.")
    if slot["proposal"] != expected:
        return finding("changed_proposal", "The recorded and current proposal digests differ.",
                       "Compare the two revisions before requesting a new vote.")
    if slot["role"] not in principal["roles"]:
        return finding("missing_role", "The current directory does not list the required role.",
                       "Check the role assignment with the policy owner.")
    try:
        expires = day(slot["expires"])
    except (Hold, ValueError, TypeError):
        return finding("unknown_expiry", "The end of this assignment is unknown.",
                       "Check its expiry with the policy owner.")
    if today >= expires:
        return finding("expired_authority", f"The role assignment expired on {expires}.",
                       "Check whether the role assignment was renewed.")
    if statement == f"- [decision] Deny the {action}.":
        return finding("denial", "This line explicitly denies the current proposal.",
                       "Check for a later decision before relying on this refusal.")
    return finding("approval", "The approval matches the receipt, role and proposal.", CONFIRM)


def summarize(rule, checks, owners):
    yes = sum(item["reason"] == "approval" for item in checks)
    no = sum(item["reason"] == "denial" for item in checks)
    shared = len(owners) != len(set(owners))
    if shared and yes and no:
        return finding("hold", "One owner has conflicting votes.",
                       "Confirm which vote is current with the reviewer.")
    # Independence is required for two approvals. A verified refusal only
    # excludes the paths it covers, even when one person holds both roles.
    if no == len(checks) or (rule == "all" and no):
        return finding("explicit_denial", "An explicit refusal rules out each approval path.",
                       "Check the cited refusal before reopening the decision.")
    if shared:
        if rule == "all" and any(item["reason"] == "indirect" for item in checks):
            return finding("shared_owner", "The roles share an owner and include an agent.",
                           "Check for direct votes from two independent people.")
        if rule == "any" and yes:
            return finding("supported", "The roles share an owner. One approval suffices.", CONFIRM)
        return finding("shared_owner", "Two roles resolve to the same owner.",
                       "Check for a vote from a separately controlled reviewer.")
    if rule == "any" and yes and yes < len(checks):
        return finding("valid_alternative", "Either vote suffices. One matching approval remains.",
                       "Check the surviving approval against the original proposal.")
    if yes == len(checks):
        return finding("supported", "All required approvals have matching evidence.", CONFIRM)
    if yes:
        return finding("missing_second_vote", "Both votes are required. Only one can be verified.",
                       "Follow the check for the other vote.")
    if all(item["reason"] == "missing_write" for item in checks):
        return dict(INTEGRITY["write_entry"], reason="hold")
    return finding("hold", "The visible votes do not settle this decision.",
                   "Check the unresolved evidence below.")


def validate_record(record):
    fields(record, "action rule slots", "invalid_record")
    action, rule, slots = record["action"], record["rule"], record["slots"]
    require(re.fullmatch("[a-z][a-z0-9-]*", action) and rule in ("any", "all")
            and isinstance(slots, list) and 1 <= len(slots) <= 2, "invalid_record")
    for slot in slots:
        fields(slot, "reviewer role expires proposal receipt", "invalid_slot")
        require(valid_name(slot["reviewer"]) and valid_name(slot["role"]), "invalid_slot")


def located(row):
    loc = row.get("loc") if isinstance(row, dict) else None
    if not isinstance(loc, dict) or not valid_name(loc.get("line_id")):
        return False
    span = loc.get("lines")
    return (isinstance(span, list) and len(span) == 2
            and all(type(n) is int and n > 0 for n in span) and span[0] == span[1])


def explain(args):
    try:
        read = load(args.read, "read")
    except Hold:
        return finding("invalid_read", "The read file could not be loaded.",
                       "Check the file supplied with --read.")
    loc = read.get("loc")
    lines = read.get("lines")
    if (read.get("truncated") is not False or not complete(read) or lines is None
            or "next" in read or "error" in read or read.get("vaults") != ["org"]
            or not isinstance(loc, dict) or loc.get("vault") != "org"):
        return UNAVAILABLE
    if (not isinstance(lines, list) or not isinstance(read.get("text"), str)
            or not valid_name(loc.get("note")) or not valid_name(loc.get("checksum"))
            or not all(map(located, lines))):
        return finding("invalid_read", "The detailed read is malformed.",
                       "Check the file supplied with --read.")
    # A title-only note is visible. A list stripped of observations still
    # present in the text cannot establish an empty note.
    if not lines and any(check.read_line(text) is not None
                         for _, text in check.text_lines(read["text"].split("\n"))):
        return UNAVAILABLE
    try:
        record = load(args.record, "record")
        validate_record(record)
    except (Hold, TypeError):
        return finding("invalid_record", "The approval record is missing or malformed.",
                       "Check the action, rule and required slots in --record.")
    action = record["action"]
    if loc.get("note") != f"{action}.md":
        return finding("wrong_note", "The shared read does not match the requested action.",
                       "Check the note selected for --read.")
    try:
        policy = load(args.trusted_policy, "policy")
        aliases = directory(policy)
        require(policy["vault"] == "org", "wrong_vault")
    except Hold:
        return finding("invalid_policy", "The shared reviewer directory could not be validated.",
                       "Check --trusted-policy with the policy owner.")
    if not check.SHA256.fullmatch(args.expected):
        return finding("invalid_digest", "The current proposal digest is malformed.",
                       "Supply all 64 lowercase hexadecimal digits with --expected.")
    try:
        today = day(args.on)
    except (Hold, ValueError):
        return finding("invalid_date", "The check day is invalid.",
                       "Supply a UTC day as YYYY-MM-DD with --on.")
    org = args.root / "vaults/org"
    if org.parent.is_symlink() or org.is_symlink() or not org.is_dir():
        return finding("invalid_root", "The stopped shared copy is unavailable.",
                       "Check the copy selected with --root.")

    checks, owners = [], []
    for slot in record["slots"]:
        actor = aliases.get(slot["reviewer"])
        principal = policy["principals"].get(actor)
        try:
            result = vote(args.root, read, action, slot, actor, principal, args.expected, today)
        except (ValueError, LookupError, TypeError, AttributeError):
            # A damaged receipt cannot disqualify an independent alternative.
            result = BAD_RECEIPT
        # Compare owners of actual votes. Under "all", a known agent assignment
        # also needs a separate person, even before that person can vote.
        if result["reason"] in ("approval", "denial") or (
                record["rule"] == "all" and result["reason"] == "indirect"):
            owners.append(principal["owner"])
        checks.append(result)
    if all(item == UNAVAILABLE for item in checks):
        return UNAVAILABLE
    return dict(summarize(record["rule"], checks, owners), checks=checks)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        raise SystemExit(2)


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    for name in ("root", "read", "record", "trusted-policy"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--expected", required=True)
    parser.add_argument("--on", required=True, help="UTC day, YYYY-MM-DD")
    args = parser.parse_args()
    try:
        result = explain(args)
    except (OSError, RecursionError):
        result = UNAVAILABLE
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
