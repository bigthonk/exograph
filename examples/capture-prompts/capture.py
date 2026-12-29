"""Try one simulated task handoff with a real server and a disposable root.

Distinguishes direct user choices, assistant proposals and explicit subsequent
adoptions using Exograph's existing note_append, read, search, links and status
interfaces.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "memory-workflow"))
import replay  # noqa: E402

CHAIN = ["person:alice", "agent:codex"]
VAULT = "person/alice"

DIRECT_SOURCE = "the user, during this task"
SOURCE = DIRECT_SOURCE
PROPOSAL_SOURCE = "assistant proposal, not adopted by the user"
ADOPTION_SOURCE = "user adopted assistant proposal, during review"

ROLE_DIRECT = "direct_choice"
ROLE_PROPOSAL = "assistant_proposal"
ROLE_ADOPTION = "adopted_proposal"
ROLE_UNKNOWN = "unknown"

SLUG_RE = re.compile(r"[a-z][a-z0-9-]*")
LINE_ID_RE = re.compile(r"[0-9a-f]{12}")
PERSON_RE = re.compile(r"person:[a-z0-9][a-z0-9-]*")
AGENT_RE = re.compile(r"agent:[a-z0-9][a-z0-9-]*")
VAULT_RE = re.compile(r"org|(?:team|person|agent)/[a-z0-9][a-z0-9-]*")


@dataclass(frozen=True)
class OwnerDecision:
    """A decision the owner stated directly. The topic stays fixed across edits."""
    project: str
    topic: str
    text: str


@dataclass(frozen=True)
class AssistantProposal:
    """An option suggested by the assistant, not yet adopted as a human decision."""
    project: str
    topic: str
    text: str
    proposed_by: str = CHAIN[-1]


@dataclass(frozen=True)
class ProposalAdoption:
    """An explicit subsequent adoption of an existing recorded assistant proposal."""
    project: str
    topic: str
    proposal_id: str


@dataclass(frozen=True)
class ProposalRecord:
    """A verified recorded assistant proposal read back from Exograph."""
    vault: str
    note: str
    title: str
    line: int
    line_id: str
    text: str
    author: dict
    written: str
    date: str


@dataclass(frozen=True)
class Approval:
    """Explicit confirmation bound to launch, attribution, role, text and destination."""
    launch: tuple[tuple[str, int, int], ...]
    chain: tuple[str, ...]
    role: str
    vault: str
    note: str
    text: str
    expected_checksum: str | None
    proposal_id: str | None
    confirm_code: str
    binding: str


REHEARSAL = OwnerDecision("juniper", "rollback-rehearsal", "The Juniper rollback rehearsal is on Tuesday")
PROPOSAL = AssistantProposal("juniper", "rollback-rehearsal", "The Juniper rollback rehearsal is on Tuesday")


def valid(text):
    return (isinstance(text, str) and 0 < len(text) <= 2000 and text.isprintable()
            and text == text.strip() and "[[" not in text and "]]" not in text
            and "@effective" not in text)


def topic_note(project, topic):
    if not all(isinstance(key, str) and SLUG_RE.fullmatch(key) for key in (project, topic)):
        raise ValueError("Use lowercase project and topic slugs.")
    return f"decisions/{project}/{topic}.md", f"{project} {topic}"


def launch_binding(binary, root):
    """Pin resolved executable, root directory and exograph.toml identities."""
    return tuple(replay.binding(os.path.abspath(binary), os.path.abspath(root)))


def private_vault_for(chain):
    if not chain or not isinstance(chain[0], str) or not PERSON_RE.fullmatch(chain[0]):
        raise replay.Stop("Private capture requires a person caller in the chain.")
    return "person/" + chain[0].split(":", 1)[1]


def confirmation_binding(launch, chain, role, vault, note, text, expected_checksum, proposal_id, confirm_code):
    payload = json.dumps(
        [
            [list(item) for item in launch],
            list(chain),
            role,
            vault,
            note,
            text,
            expected_checksum,
            proposal_id,
            confirm_code,
        ],
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(payload).hexdigest()


def terminal(prompt):
    # Keep the preview on the same terminal output checked by offer.
    print(prompt, end="", flush=True)
    return input()


def format_preview(role, *, text, chain, vault, note, confirm, proposal=None, departed_from=None):
    person = chain[0]
    recorder = " > ".join(chain)
    if role == ROLE_DIRECT:
        lines = [
            "Save this direct user decision?",
            f"  {text}",
            "  Role: direct user choice (records a human decision)",
            f"  Attribution: chosen by {person}; recorded by {recorder}",
            f"  Destination: {vault} / {note}",
            "  Category: decision",
            f"  Source: unsourced ({DIRECT_SOURCE})",
            "  Uncertainty: stated",
        ]
        if departed_from is not None:
            lines.append(
                f"  Note: editing cancelled adoption of proposal #^{departed_from}; "
                "confirming below records your own direct choice, not an adoption"
            )
        lines.append(f"Type {confirm} to confirm this is your decision, edit, dismiss [default], or annoying: ")
        return "\n".join(lines)
    if role == ROLE_PROPOSAL:
        proposed_by = chain[-1]
        lines = [
            "Save this assistant proposal (NOT a decision)?",
            f"  {text}",
            "  Role: assistant proposal (records an unapproved suggestion; not a human decision)",
            f"  Attribution: proposed by {proposed_by}; recorded by {recorder} (not chosen by {person})",
            f"  Destination: {vault} / {note}",
            "  Category: proposal",
            f"  Source: unsourced ({PROPOSAL_SOURCE})",
            "  Uncertainty: hunch",
            f"Type {confirm} to confirm saving this assistant proposal (not a decision), edit, dismiss [default], or annoying: ",
        ]
        return "\n".join(lines)
    if role == ROLE_ADOPTION:
        assert proposal is not None
        lines = [
            "Adopt this assistant proposal as your decision?",
            f"  {text}",
            f"  Role: explicit adoption (records a human decision; preserves original proposal #^{proposal.line_id} as a proposal)",
            f"  Original proposal: proposed by {proposal.author['actor']} (hunch) at "
            f"{proposal.vault} / {proposal.note} line {proposal.line} #^{proposal.line_id}",
            f"  Attribution: adopted by {person}; recorded by {recorder}",
            f"  Destination: {vault} / {note}",
            "  Category: decision",
            f"  Source: unsourced ({ADOPTION_SOURCE})",
            "  Uncertainty: stated",
            f"Type {confirm} to adopt this exact proposal as your decision, edit, dismiss [default], or annoying: ",
        ]
        return "\n".join(lines)
    raise ValueError(f"Unsupported role: {role}")


def confirm_verb(role):
    if role == ROLE_DIRECT:
        return "save"
    if role == ROLE_PROPOSAL:
        return "propose"
    if role == ROLE_ADOPTION:
        return "adopt"
    raise ValueError(f"Unsupported role: {role}")


def review(note, text, ask, *, launch, role=ROLE_DIRECT, chain=CHAIN, vault=VAULT,
           expected_checksum=None, proposal=None):
    """Only an explicit confirmation of the last displayed preview gives consent."""
    pinned_chain = tuple(chain)
    pinned_launch = tuple(launch)
    if not pinned_launch:
        raise ValueError("Confirmation requires a pinned launch binding.")
    if role == ROLE_ADOPTION and (expected_checksum is None or proposal is None):
        raise ValueError("Adoption review requires an existing proposal and note checksum.")
    current_role = role
    current_proposal = proposal
    departed_from = None
    revision = 0
    try:
        while valid(text):
            # A pasted second line, ambiguous acknowledgement ("I saw this"),
            # or a code from an earlier preview is never consent.
            revision += 1
            confirm = f"{confirm_verb(current_role)} {revision}-{secrets.token_hex(2)}"
            prompt = format_preview(
                current_role,
                text=text,
                chain=pinned_chain,
                vault=vault,
                note=note,
                confirm=confirm,
                proposal=current_proposal,
                departed_from=departed_from,
            )
            choice = ask(prompt)
            if isinstance(choice, str) and choice == confirm:
                proposal_id = current_proposal.line_id if current_role == ROLE_ADOPTION else None
                binding = confirmation_binding(
                    pinned_launch,
                    pinned_chain,
                    current_role,
                    vault,
                    note,
                    text,
                    expected_checksum,
                    proposal_id,
                    confirm,
                )
                return "accepted", Approval(
                    launch=pinned_launch,
                    chain=pinned_chain,
                    role=current_role,
                    vault=vault,
                    note=note,
                    text=text,
                    expected_checksum=expected_checksum,
                    proposal_id=proposal_id,
                    confirm_code=confirm,
                    binding=binding,
                )
            if isinstance(choice, str) and choice == "annoying":
                return "annoying", None
            if not isinstance(choice, str) or choice != "edit":
                break
            edited = ask(
                "One plain sentence without tags, stamps, citations, wiki links or a closing date "
                "(empty cancels): "
            )
            if not isinstance(edited, str):
                break
            text = edited.strip()
            if current_role == ROLE_ADOPTION:
                # Editing departs from the recorded proposal; it can never silently
                # become an adoption of the original proposal.
                departed_from = current_proposal.line_id
                current_role = ROLE_DIRECT
                current_proposal = None
    except (EOFError, KeyboardInterrupt):
        pass
    return "dismissed", None


def verify_write_access(client, chain, vault):
    private = private_vault_for(chain)
    if vault != private:
        raise replay.Stop("Only the caller's own private vault is allowed for capture.")
    client.identify(list(chain))
    if vault not in client.scope["vaults"] or vault not in client.write_vaults:
        raise replay.Stop("The private vault is unavailable.")


def _frontmatter_end_line(lines):
    """Return the 1-based closing frontmatter line number, or 0 if no frontmatter."""
    if not lines or lines[0] != "---":
        return 0
    for idx, line in enumerate(lines[1:], 2):
        if line == "---":
            return idx
    return 0


def is_observation_line(line):
    """Match Exograph's observation head syntax (contract 4.2, exo_vault::parse)."""
    rest = line.lstrip(" \t")
    if not rest.startswith("- ["):
        return False
    close = rest.find("]", 3)
    if close < 0:
        return False
    category = rest[3:close]
    if not category.strip() or category in ("x", "X", "-"):
        return False
    after = rest[close + 1:]
    return after.startswith(" ") and bool(after.strip())


def is_current(obs):
    """Use the memory workflow's full currency predicate: not ended and not future-effective."""
    valid_span = obs.get("valid") or {}
    return not replay.ended(obs) and not replay.later(valid_span.get("from", ""))


def read_note_strict(client, vault, note):
    """Read a whole note strictly from one verified accessible vault, or None if missing."""
    if client.scope is None or vault not in client.scope["vaults"]:
        raise replay.Stop("The requested vault is not accessible to this caller.")
    body = client.open(vault=vault, note=note, verbosity="detailed")
    if body is None:
        return None
    if (body.get("vaults") != [vault] or body["loc"].get("vault") != vault
            or body["loc"].get("note") != note):
        raise replay.Stop("The read reply did not match the requested vault and note.")
    checksum = body["loc"]["checksum"]
    text = body["text"].splitlines()
    typed = list(body.get("lines") or [])
    while body["truncated"]:
        body = client.open(vault=vault, note=note, verbosity="detailed", lines=body["next"])
        if (body is None or body.get("vaults") != [vault] or body["loc"].get("vault") != vault
                or body["loc"].get("note") != note or body["loc"]["checksum"] != checksum):
            raise replay.Incomplete("The note changed while it was read.")
        text.extend(body["text"].splitlines())
        typed.extend(body.get("lines") or [])
    seen_lines = set()
    for obs in typed:
        span = obs["loc"]["lines"]
        line_no = span[0]
        if span[1] != line_no or not 1 <= line_no <= len(text):
            raise replay.Stop("An indexed line falls outside the note text.")
        if line_no in seen_lines:
            raise replay.Incomplete("Duplicate indexed observation line returned.")
        seen_lines.add(line_no)
        raw = text[line_no - 1].strip()
        digest = hashlib.sha256(raw.removeprefix("- ").encode()).hexdigest()[:12]
        if (digest != obs["loc"]["line_id"] or obs["loc"].get("vault") != vault
                or obs["loc"].get("note") != note):
            raise replay.Stop("A note line did not match its location and ID.")
    fm_end = _frontmatter_end_line(text)
    expected_lines = {
        idx for idx, raw in enumerate(text, 1)
        if idx > fm_end and is_observation_line(raw)
    }
    if seen_lines != expected_lines:
        raise replay.Incomplete("The note's observation list is incomplete.")
    return {"vault": vault, "note": note, "checksum": checksum, "text": text, "lines": typed}


def read_links_strict(client, vault, note, *, line_id=None):
    """Read complete relation edges for a note or line, failing closed on truncation."""
    if client.scope is None or vault not in client.scope["vaults"]:
        raise replay.Stop("The requested vault is not accessible to this caller.")
    edges, cursor = [], None
    for _ in range(replay.PAGES):
        args = {
            "vault": vault,
            "note": note,
            "kind": ["relation"],
            "direction": "out" if line_id else "both",
            "verbosity": "detailed",
        }
        if line_id:
            args["line_id"] = line_id
        if cursor:
            args["cursor"] = cursor
        ok, body = client.call_when_ready("links", **args)
        if not ok:
            raise replay.Stop(f"links: {body['error']['message']}")
        if body.get("cut") or (body.get("more") and not body.get("cursor")):
            raise replay.Incomplete("The relation links reply was incomplete.")
        edges.extend(body.get("edges") or [])
        cursor = body.get("cursor")
        if not body.get("more"):
            return edges
    raise replay.Incomplete("The relation links reply did not finish.")


def frontmatter_title(lines):
    if not lines or lines[0] != "---":
        return None
    title = None
    for line in lines[1:]:
        if line == "---":
            return title
        if line.startswith("title:"):
            title = line.split(":", 1)[1].strip()
    return None


def _canonical_stamp(obs):
    author = obs.get("author") or {}
    actor = author.get("actor") or ""
    if (author.get("origin") != "record" or ":" not in actor or not author.get("id")
            or not obs.get("written") or not obs.get("date")):
        return None
    actor_name = actor.split(":", 1)[1]
    return f"(by:{actor_name}@{author['id']} {obs['written']})"


def classify_note(note_data, edges, *, expected_title):
    """Classify every observation line in a topic note into verified roles."""
    vault = note_data["vault"]
    note = note_data["note"]
    title = frontmatter_title(note_data["text"])
    title_ok = title == expected_title

    outgoing_mentions = {}
    for edge in edges:
        if (edge.get("kind") == "relation" and edge.get("name") == "mentions"
                and edge.get("from", {}).get("vault") == vault
                and edge.get("from", {}).get("note") == note
                and edge.get("to", {}).get("vault") == vault
                and edge.get("to", {}).get("note") == note):
            src_id = edge["from"].get("line_id")
            dst_id = edge["to"].get("line_id")
            if src_id and dst_id:
                outgoing_mentions.setdefault(src_id, set()).add(dst_id)

    entries = []
    proposals_by_id = {}

    # Pass 1: identify verified assistant proposals first so adoptions can validate against them.
    for obs in note_data["lines"]:
        line_no = obs["loc"]["lines"][0]
        line_id = obs["loc"]["line_id"]
        raw = note_data["text"][line_no - 1].strip()
        stamp = _canonical_stamp(obs)
        author = obs.get("author") or {}
        current = is_current(obs)

        entry = {
            "role": ROLE_UNKNOWN,
            "current": current,
            "line": line_no,
            "line_id": line_id,
            "category": obs.get("category"),
            "provenance": obs.get("provenance"),
            "unsourced": obs.get("unsourced"),
            "author": author,
            "written": obs.get("written"),
            "date": obs.get("date"),
            "raw": raw,
            "text": None,
            "proposed_by": None,
            "decided_by": None,
            "recorded_by": author.get("actor"),
            "adopted_from": None,
            "adopted_by": [],
        }

        if (title_ok and stamp and obs.get("category") == "proposal"
                and obs.get("provenance") == "hunch" and obs.get("unsourced") == PROPOSAL_SOURCE
                and not obs.get("sources") and author.get("kind") == "ai"
                and (author.get("actor") or "").startswith("agent:")):
            prefix = "- [proposal] "
            suffix = f" #hunch {stamp} (unsourced - owner fiat, {PROPOSAL_SOURCE}) ({obs['date']})"
            if raw.startswith(prefix) and raw.endswith(suffix):
                body_text = raw[len(prefix):-len(suffix)]
                if valid(body_text):
                    entry["role"] = ROLE_PROPOSAL
                    entry["text"] = body_text
                    entry["proposed_by"] = author["actor"]
                    proposals_by_id[line_id] = entry

        entries.append((obs, stamp, entry))

    # Pass 2: classify direct user choices and explicit subsequent adoptions.
    classified = []
    for obs, stamp, entry in entries:
        if entry["role"] != ROLE_UNKNOWN:
            classified.append(entry)
            continue
        author = obs.get("author") or {}
        chain = author.get("chain") or []
        raw = entry["raw"]
        line_id = entry["line_id"]

        if (title_ok and stamp and obs.get("category") == "decision"
                and obs.get("provenance") == "stated" and not obs.get("sources")
                and chain and isinstance(chain[0], str) and PERSON_RE.fullmatch(chain[0])):
            if obs.get("unsourced") == DIRECT_SOURCE:
                prefix = "- [decision] "
                suffix = f" #stated {stamp} (unsourced - owner fiat, {DIRECT_SOURCE}) ({obs['date']})"
                if raw.startswith(prefix) and raw.endswith(suffix):
                    body_text = raw[len(prefix):-len(suffix)]
                    if valid(body_text) and not (outgoing_mentions.get(line_id, set()) & proposals_by_id.keys()):
                        entry["role"] = ROLE_DIRECT
                        entry["text"] = body_text
                        entry["decided_by"] = chain[0]
            elif obs.get("unsourced") == ADOPTION_SOURCE:
                prefix = "- [decision] "
                suffix = f" #stated {stamp} (unsourced - owner fiat, {ADOPTION_SOURCE}) ({obs['date']})"
                if raw.startswith(prefix) and raw.endswith(suffix):
                    inner = raw[len(prefix):-len(suffix)]
                    match = re.search(r" \[\[([^\]]+)#\^([0-9a-f]{12})\]\]\Z", inner)
                    if match and match.group(1) == title:
                        pid = match.group(2)
                        adopted_text = inner[:match.start()]
                        target = proposals_by_id.get(pid)
                        if (target is not None and target["current"] and valid(adopted_text)
                                and adopted_text == target["text"]
                                and pid in outgoing_mentions.get(line_id, set())):
                            entry["role"] = ROLE_ADOPTION
                            entry["text"] = adopted_text
                            entry["adopted_from"] = pid
                            entry["proposed_by"] = target["proposed_by"]
                            entry["decided_by"] = chain[0]
                            if entry["current"]:
                                target["adopted_by"].append(line_id)
        classified.append(entry)

    return title_ok, classified


def note_allows_append(title_ok, entries):
    """True only when an existing topic note has solely current proposals and no decision."""
    if not title_ok or not entries:
        return False
    return all(e["role"] == ROLE_PROPOSAL and e["current"] for e in entries)


def observation(role, text, *, title=None, proposal_id=None):
    if role == ROLE_DIRECT:
        return {"category": "decision", "text": text, "provenance": "stated", "unsourced": DIRECT_SOURCE}
    if role == ROLE_PROPOSAL:
        return {"category": "proposal", "text": text, "provenance": "hunch", "unsourced": PROPOSAL_SOURCE}
    if role == ROLE_ADOPTION:
        if not title or not proposal_id or not LINE_ID_RE.fullmatch(proposal_id):
            raise ValueError("Adoption requires a title and 12-hex proposal line ID.")
        adopted_text = f"{text} [[{title}#^{proposal_id}]]"
        if len(adopted_text) > 2000:
            raise ValueError("Adopted decision text with proposal pointer exceeds 2000 characters.")
        return {
            "category": "decision",
            "text": adopted_text,
            "provenance": "stated",
            "unsourced": ADOPTION_SOURCE,
        }
    raise ValueError(f"Unsupported role: {role}")


def verify(client, body, vault, note, chain, line, *, role=ROLE_DIRECT, proposal=None):
    # The servers also echo the vault (eval/session.py), but AppendResult
    # doesn't require it. Always check the actual vault in the read-back.
    if (body.get("vault", vault) != vault or body["note"] != note
            or body["author"]["chain"] != list(chain) or len(body["written"]) != 1):
        raise replay.Stop("The append result differs from the approved request.")
    written = body["written"][0]
    loc = {"vault": vault, "note": note, "lines": [written["line"]] * 2, "line_id": written["line_id"]}
    back = client.read_line(loc)
    if not back.get("date") or not back.get("written"):
        raise replay.Stop("The saved entry is missing a date.")
    # Compare the literal sentence, including any template variables (contract 4.2).
    actor = chain[-1].split(":")[1]
    stamp = f"(by:{actor}@{body['author']['id']} {back['written']})"
    expected = (
        f"- [{line['category']}] {line['text']} #{line['provenance']} {stamp} "
        f"(unsourced - owner fiat, {line['unsourced']}) ({back['date']})"
    )
    if (any(back["loc"].get(k) != v for k, v in loc.items())
            or ("write_id" in back and back["write_id"] != body["write_id"])
            or back["author"] != body["author"] or back["category"] != line["category"]
            or back["provenance"] != line["provenance"] or back.get("unsourced") != line["unsourced"]
            or back["sources"] or back["text"] != expected):
        raise replay.Stop("The line read back differs from the approved entry.")

    if role == ROLE_ADOPTION:
        if proposal is None:
            raise replay.Stop("Adoption verification requires the original proposal.")
        # Verify the original proposal stayed untouched as an assistant proposal.
        orig_loc = {
            "vault": vault,
            "note": note,
            "lines": [proposal.line, proposal.line],
            "line_id": proposal.line_id,
        }
        orig_back = client.read_line(orig_loc)
        if (orig_back.get("category") != "proposal" or orig_back.get("provenance") != "hunch"
                or orig_back.get("unsourced") != PROPOSAL_SOURCE
                or orig_back.get("author") != proposal.author
                or not is_current(orig_back)):
            raise replay.Stop("The original proposal was not preserved as a proposal.")
        # Verify the relation edge from the adoption resolves to the original proposal.
        edges = read_links_strict(client, vault, note, line_id=written["line_id"])
        linked = any(
            edge.get("kind") == "relation" and edge.get("name") == "mentions"
            and edge.get("from", {}).get("vault") == vault
            and edge.get("from", {}).get("note") == note
            and edge.get("from", {}).get("line_id") == written["line_id"]
            and edge.get("to", {}).get("vault") == vault
            and edge.get("to", {}).get("note") == note
            and edge.get("to", {}).get("line_id") == proposal.line_id
            for edge in edges
        )
        if not linked:
            raise replay.Stop("The adoption line did not resolve to the original proposal.")

    return replay.place(loc)


def commit_approval(binary, root, counts, approval, *, title, chain=CHAIN, vault=None,
                    proposal=None, expected_note=None):
    """Write an explicitly confirmed approval after re-verifying launch, attribution and destination."""
    pinned_chain = tuple(chain)
    target_vault = private_vault_for(pinned_chain) if vault is None else vault
    if approval.role not in (ROLE_DIRECT, ROLE_PROPOSAL, ROLE_ADOPTION):
        raise replay.Stop("Unsupported role in confirmation.")
    if not valid(approval.text):
        raise replay.Stop("Confirmation text is invalid.")
    if approval.chain != pinned_chain:
        raise replay.Stop("Confirmation does not match the displayed attribution chain.")
    if approval.vault != target_vault:
        raise replay.Stop("Confirmation does not match the destination vault.")
    if expected_note is not None and approval.note != expected_note:
        raise replay.Stop("Confirmation does not match the destination note.")
    if approval.role == ROLE_PROPOSAL and (len(pinned_chain) < 2 or not AGENT_RE.fullmatch(pinned_chain[-1])):
        raise replay.Stop("Assistant proposals must be recorded by an active agent.")
    if approval.role == ROLE_ADOPTION:
        if approval.expected_checksum is None:
            raise replay.Stop("Adoption confirmation requires an existing note checksum.")
        if not approval.proposal_id or not LINE_ID_RE.fullmatch(approval.proposal_id):
            raise replay.Stop("Adoption confirmation is missing a valid proposal line ID.")
    elif approval.proposal_id is not None:
        raise replay.Stop("Only an adoption confirmation may bind a proposal line ID.")
    expected_binding = confirmation_binding(
        approval.launch,
        approval.chain,
        approval.role,
        approval.vault,
        approval.note,
        approval.text,
        approval.expected_checksum,
        approval.proposal_id,
        approval.confirm_code,
    )
    if approval.binding != expected_binding:
        raise replay.Stop("Confirmation binding does not match the displayed text and destination.")
    if launch_binding(binary, root) != approval.launch:
        raise replay.Stop("The memory root or executable changed since preview.")

    with replay.Client(binary, root, list(pinned_chain)) as client:
        verify_write_access(client, pinned_chain, target_vault)
        if launch_binding(binary, root) != approval.launch:
            raise replay.Stop("The memory root or executable changed since preview.")
        note_data = read_note_strict(client, target_vault, approval.note)
        if approval.expected_checksum is None:
            if note_data is not None:
                return f"Review the existing note at {target_vault} / {approval.note}."
        else:
            if note_data is None or note_data["checksum"] != approval.expected_checksum:
                return f"The note changed during review; review {target_vault} / {approval.note}."
            edges = read_links_strict(client, target_vault, approval.note)
            title_ok, entries = classify_note(note_data, edges, expected_title=title)
            if not note_allows_append(title_ok, entries):
                return f"Review the existing note at {target_vault} / {approval.note}."
            if approval.role == ROLE_ADOPTION:
                match = [
                    e for e in entries
                    if e["line_id"] == approval.proposal_id and e["role"] == ROLE_PROPOSAL and e["current"]
                ]
                if len(match) != 1 or match[0]["text"] != approval.text:
                    raise replay.Stop("The approved proposal no longer matches the recorded note.")
                entry = match[0]
                proposal = ProposalRecord(
                    vault=target_vault,
                    note=approval.note,
                    title=title,
                    line=entry["line"],
                    line_id=entry["line_id"],
                    text=entry["text"],
                    author=entry["author"],
                    written=entry["written"],
                    date=entry["date"],
                )

        line = observation(approval.role, approval.text, title=title, proposal_id=approval.proposal_id)
        there = client.already(target_vault, line)
        if there:
            return f"Already at {replay.place(there)}."

        # Create-only when the note did not exist; checksum-pinned append when
        # preserving existing proposal line(s). Never retry a refused or uncertain write.
        append_args = {
            "vault": target_vault,
            "note": approval.note,
            "observations": [line],
        }
        if approval.expected_checksum is None:
            append_args["title"] = title
        else:
            append_args["expected_checksum"] = approval.expected_checksum
        if launch_binding(binary, root) != approval.launch:
            raise replay.Stop("The memory root or executable changed since preview.")
        body = client.must("note_append", **append_args)
        place = verify(
            client,
            body,
            target_vault,
            approval.note,
            pinned_chain,
            line,
            role=approval.role,
            proposal=proposal,
        )
        counts["saved"] += 1
        return f"Saved at {place}."


def offer(binary, root, counts, *, decision=None, proposal=None, adoption=None,
          enabled_project=None, handoff=False, ask=None, chain=CHAIN, vault=None):
    given = [x for x in (decision, proposal, adoption) if x is not None]
    if len(given) > 1:
        raise ValueError("Pass at most one of decision, proposal, or adoption.")
    item = given[0] if given else None
    if not handoff or item is None or item.project != enabled_project:
        return None
    if ask is None:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise replay.Stop("Review needs an interactive terminal.")
        ask = terminal

    pinned_chain = tuple(chain)
    note, title = topic_note(item.project, item.topic)
    target_vault = private_vault_for(pinned_chain) if vault is None else vault

    if decision is not None:
        role = ROLE_DIRECT
        if not valid(decision.text):
            raise ValueError("Use one printable decision of up to 2000 characters without wiki links.")
        text = decision.text
    elif proposal is not None:
        role = ROLE_PROPOSAL
        if not valid(proposal.text):
            raise ValueError("Use one printable proposal of up to 2000 characters without wiki links.")
        if not isinstance(proposal.proposed_by, str) or not AGENT_RE.fullmatch(proposal.proposed_by):
            raise ValueError("Assistant proposals require an agent:<name> proposer.")
        if len(pinned_chain) < 2 or pinned_chain[-1] != proposal.proposed_by:
            raise replay.Stop("Assistant proposals must be recorded by the active proposing agent.")
        text = proposal.text
    else:
        role = ROLE_ADOPTION
        if not isinstance(adoption.proposal_id, str) or not LINE_ID_RE.fullmatch(adoption.proposal_id):
            raise ValueError("Adoption requires a 12-hex proposal line ID.")
        text = None

    launch = launch_binding(binary, root)
    proposal_record = None
    expected_checksum = None

    with replay.Client(binary, root, list(pinned_chain)) as client:
        verify_write_access(client, pinned_chain, target_vault)
        note_data = read_note_strict(client, target_vault, note)
        if role == ROLE_ADOPTION:
            if note_data is None:
                raise replay.Stop(f"No proposal note exists at {target_vault} / {note}.")
            edges = read_links_strict(client, target_vault, note)
            title_ok, entries = classify_note(note_data, edges, expected_title=title)
            if not note_allows_append(title_ok, entries):
                return f"Review the existing note at {target_vault} / {note}."
            matches = [
                e for e in entries
                if e["line_id"] == adoption.proposal_id and e["role"] == ROLE_PROPOSAL and e["current"]
            ]
            if len(matches) != 1:
                raise replay.Stop(
                    f"No active assistant proposal #^{adoption.proposal_id} exists at {target_vault} / {note}."
                )
            entry = matches[0]
            proposal_record = ProposalRecord(
                vault=target_vault,
                note=note,
                title=title,
                line=entry["line"],
                line_id=entry["line_id"],
                text=entry["text"],
                author=entry["author"],
                written=entry["written"],
                date=entry["date"],
            )
            text = proposal_record.text
            if len(f"{text} [[{title}#^{proposal_record.line_id}]]") > 2000:
                raise ValueError("Adopted decision text with proposal pointer exceeds 2000 characters.")
            expected_checksum = note_data["checksum"]
        else:
            if note_data is not None:
                edges = read_links_strict(client, target_vault, note)
                title_ok, entries = classify_note(note_data, edges, expected_title=title)
                if not note_allows_append(title_ok, entries):
                    return f"Review the existing note at {target_vault} / {note}."
                if role == ROLE_PROPOSAL:
                    for existing_entry in entries:
                        if existing_entry["text"] == text:
                            loc = {
                                "vault": target_vault,
                                "note": note,
                                "lines": [existing_entry["line"]] * 2,
                                "line_id": existing_entry["line_id"],
                            }
                            return f"Already at {replay.place(loc)}."
                expected_checksum = note_data["checksum"]

    # No session timeout running while the person considers the preview.
    counts["shown"] += 1
    response, approval = review(
        note,
        text,
        ask,
        launch=launch,
        role=role,
        chain=pinned_chain,
        vault=target_vault,
        expected_checksum=expected_checksum,
        proposal=proposal_record,
    )
    counts[response] += 1
    if approval is None:
        return "Skipped."

    return commit_approval(
        binary,
        root,
        counts,
        approval,
        title=title,
        chain=pinned_chain,
        vault=target_vault,
        proposal=proposal_record if approval.role == ROLE_ADOPTION else None,
        expected_note=note,
    )


def inspect_topic(binary, root, project, topic, *, chain=CHAIN, vault=None):
    """Read back recorded roles and decision counts for a topic.

    Distinguishes three outcomes:
    - "recorded": accessible vault, note exists and was completely verified.
    - "missing": accessible vault, verified absent note (no record yet).
    - "unavailable": vault inaccessible, or read/links/identity incomplete or failed
      (counts are None, never reported as 0).
    """
    pinned_chain = tuple(chain)
    note, title = topic_note(project, topic)
    if vault is None:
        target_vault = private_vault_for(pinned_chain)
    else:
        if not isinstance(vault, str) or not VAULT_RE.fullmatch(vault):
            raise ValueError("Use a valid vault id.")
        target_vault = vault

    def unavailable(reason):
        return {
            "status": "unavailable",
            "vault": target_vault,
            "note": note,
            "reason": reason,
            "decisions": None,
            "direct_choices": None,
            "adopted_proposals": None,
            "assistant_proposals": None,
            "unknown": None,
            "entries": None,
        }

    try:
        with replay.Client(binary, root, list(pinned_chain)) as client:
            client.identify(list(pinned_chain))
            if target_vault not in client.scope["vaults"]:
                return unavailable("vault unavailable")
            note_data = read_note_strict(client, target_vault, note)
            if note_data is None:
                return {
                    "status": "missing",
                    "vault": target_vault,
                    "note": note,
                    "decisions": 0,
                    "direct_choices": 0,
                    "adopted_proposals": 0,
                    "assistant_proposals": 0,
                    "unknown": 0,
                    "entries": [],
                }
            edges = read_links_strict(client, target_vault, note)
    except (replay.Stop, replay.Incomplete, RuntimeError):
        return unavailable("read unavailable")

    title_ok, entries = classify_note(note_data, edges, expected_title=title)
    if not title_ok:
        return unavailable("unexpected note title")
    current = [e for e in entries if e["current"]]
    direct_choices = sum(1 for e in current if e["role"] == ROLE_DIRECT)
    adopted_proposals = sum(1 for e in current if e["role"] == ROLE_ADOPTION)
    assistant_proposals = sum(1 for e in current if e["role"] == ROLE_PROPOSAL)
    unknown = sum(1 for e in current if e["role"] == ROLE_UNKNOWN)
    return {
        "status": "recorded",
        "vault": target_vault,
        "note": note,
        "checksum": note_data["checksum"],
        "decisions": direct_choices + adopted_proposals,
        "direct_choices": direct_choices,
        "adopted_proposals": adopted_proposals,
        "assistant_proposals": assistant_proposals,
        "unknown": unknown,
        "entries": entries,
    }


def _confirm_code(prompt, verb):
    match = re.search(rf"Type ({verb} \d+-[0-9a-f]{{4}}) to ", prompt)
    if not match:
        raise RuntimeError(f"Expected {verb} confirmation prompt, got: {prompt!r}")
    return match.group(1)


def _init_disposable_root(binary, root, *, with_bob=False):
    subprocess.run(
        [binary, "init", "--root", root, "--name", "alice", "--no-clients"],
        check=True,
        capture_output=True,
    )
    if with_bob:
        with (Path(root) / "exograph.toml").open("a") as f:
            f.write('\n[people.bob]\n\n[agents.bob-codex]\nowner = "person:bob"\n')


def _delete_index(root):
    index = Path(root) / "index"
    if not index.is_dir() or not any(index.iterdir()):
        raise RuntimeError(f"{index} is missing or empty: there is no index to delete.")
    shutil.rmtree(index)
    if index.exists():
        raise RuntimeError(f"Failed to remove {index}.")


def _rebuild_index(binary, root):
    _delete_index(root)
    subprocess.run([binary, "sync", "--root", root], check=True, capture_output=True)
    index = Path(root) / "index"
    if not index.is_dir() or not any(index.iterdir()):
        raise RuntimeError(f"Index was not rebuilt at {index}.")


def run_replay(binary):
    """Replay direct selection, 'I saw this', adoption, edit after preview and boundaries."""
    results = {}

    def scripted(*replies):
        it = iter(replies)

        def ask(prompt):
            reply = next(it)
            return reply(prompt) if callable(reply) else reply

        return ask

    # 1. Direct user selection
    with tempfile.TemporaryDirectory() as tmp:
        root = str(Path(tmp) / "direct")
        _init_disposable_root(binary, root)
        counts = Counter()
        offer(
            binary, root, counts,
            decision=REHEARSAL, enabled_project="juniper", handoff=True,
            ask=scripted(lambda p: _confirm_code(p, "save")),
        )
        seen = inspect_topic(binary, root, "juniper", "rollback-rehearsal")
        results["direct_selection"] = {
            "status": seen["status"],
            "roles": [e["role"] for e in seen["entries"]],
            "decisions": seen["decisions"],
            "proposals": seen["assistant_proposals"],
        }

    # 2. Ambiguous acknowledgement ("I saw this") on an assistant proposal
    with tempfile.TemporaryDirectory() as tmp:
        root = str(Path(tmp) / "ack")
        _init_disposable_root(binary, root)
        counts = Counter()
        offer(
            binary, root, counts,
            proposal=PROPOSAL, enabled_project="juniper", handoff=True,
            ask=scripted("I saw this"),
        )
        seen = inspect_topic(binary, root, "juniper", "rollback-rehearsal")
        results["i_saw_this_proposal"] = {
            "status": seen["status"],
            "roles": [e["role"] for e in seen["entries"]],
            "decisions": seen["decisions"],
            "proposals": seen["assistant_proposals"],
        }

    # 3. Saved proposal, then "I saw this" at adoption prompt
    with tempfile.TemporaryDirectory() as tmp:
        root = str(Path(tmp) / "proposal_then_ack")
        _init_disposable_root(binary, root)
        counts = Counter()
        offer(
            binary, root, counts,
            proposal=PROPOSAL, enabled_project="juniper", handoff=True,
            ask=scripted(lambda p: _confirm_code(p, "propose")),
        )
        pid = inspect_topic(binary, root, "juniper", "rollback-rehearsal")["entries"][0]["line_id"]
        offer(
            binary, root, counts,
            adoption=ProposalAdoption("juniper", "rollback-rehearsal", pid),
            enabled_project="juniper", handoff=True,
            ask=scripted("I saw this"),
        )
        seen = inspect_topic(binary, root, "juniper", "rollback-rehearsal")
        results["i_saw_this_adoption"] = {
            "status": seen["status"],
            "roles": [e["role"] for e in seen["entries"]],
            "decisions": seen["decisions"],
            "proposals": seen["assistant_proposals"],
        }

    # 4. Saved proposal, then explicit subsequent adoption + index rebuild check
    with tempfile.TemporaryDirectory() as tmp:
        root = str(Path(tmp) / "adopt")
        _init_disposable_root(binary, root)
        counts = Counter()
        offer(
            binary, root, counts,
            proposal=PROPOSAL, enabled_project="juniper", handoff=True,
            ask=scripted(lambda p: _confirm_code(p, "propose")),
        )
        pid = inspect_topic(binary, root, "juniper", "rollback-rehearsal")["entries"][0]["line_id"]
        offer(
            binary, root, counts,
            adoption=ProposalAdoption("juniper", "rollback-rehearsal", pid),
            enabled_project="juniper", handoff=True,
            ask=scripted(lambda p: _confirm_code(p, "adopt")),
        )
        before_rebuild = inspect_topic(binary, root, "juniper", "rollback-rehearsal")
        _rebuild_index(binary, root)
        after_rebuild = inspect_topic(binary, root, "juniper", "rollback-rehearsal")
        results["explicit_adoption"] = {
            "status": after_rebuild["status"],
            "roles": [e["role"] for e in after_rebuild["entries"]],
            "decisions": after_rebuild["decisions"],
            "proposals": after_rebuild["assistant_proposals"],
            "rebuild_identical": before_rebuild == after_rebuild,
        }

    # 5a. Edit after proposal preview (confirmed as proposal -> still 0 decisions)
    with tempfile.TemporaryDirectory() as tmp:
        root = str(Path(tmp) / "edit_proposal")
        _init_disposable_root(binary, root)
        counts = Counter()
        offer(
            binary, root, counts,
            proposal=PROPOSAL, enabled_project="juniper", handoff=True,
            ask=scripted("edit", "The Juniper rollback rehearsal is on Wednesday",
                         lambda p: _confirm_code(p, "propose")),
        )
        seen = inspect_topic(binary, root, "juniper", "rollback-rehearsal")
        results["edit_after_proposal_preview"] = {
            "status": seen["status"],
            "roles": [e["role"] for e in seen["entries"]],
            "decisions": seen["decisions"],
            "proposals": seen["assistant_proposals"],
        }

    # 5b. Edit after adoption preview (stale adopt code rejected -> 0 decisions)
    with tempfile.TemporaryDirectory() as tmp:
        root = str(Path(tmp) / "edit_adoption_stale")
        _init_disposable_root(binary, root)
        counts = Counter()
        offer(
            binary, root, counts,
            proposal=PROPOSAL, enabled_project="juniper", handoff=True,
            ask=scripted(lambda p: _confirm_code(p, "propose")),
        )
        pid = inspect_topic(binary, root, "juniper", "rollback-rehearsal")["entries"][0]["line_id"]
        first_code = []

        def take_edit(prompt):
            first_code.append(_confirm_code(prompt, "adopt"))
            return "edit"

        offer(
            binary, root, counts,
            adoption=ProposalAdoption("juniper", "rollback-rehearsal", pid),
            enabled_project="juniper", handoff=True,
            ask=scripted(take_edit, "The Juniper rollback rehearsal is on Wednesday", lambda _: first_code[0]),
        )
        seen = inspect_topic(binary, root, "juniper", "rollback-rehearsal")
        results["edit_after_adoption_stale_code"] = {
            "status": seen["status"],
            "roles": [e["role"] for e in seen["entries"]],
            "decisions": seen["decisions"],
            "proposals": seen["assistant_proposals"],
        }

    # 5c. Edit after adoption preview, explicitly confirmed as direct choice (not adoption)
    with tempfile.TemporaryDirectory() as tmp:
        root = str(Path(tmp) / "edit_adoption_direct")
        _init_disposable_root(binary, root)
        counts = Counter()
        offer(
            binary, root, counts,
            proposal=PROPOSAL, enabled_project="juniper", handoff=True,
            ask=scripted(lambda p: _confirm_code(p, "propose")),
        )
        pid = inspect_topic(binary, root, "juniper", "rollback-rehearsal")["entries"][0]["line_id"]
        offer(
            binary, root, counts,
            adoption=ProposalAdoption("juniper", "rollback-rehearsal", pid),
            enabled_project="juniper", handoff=True,
            ask=scripted("edit", "The Juniper rollback rehearsal is on Wednesday",
                         lambda p: _confirm_code(p, "save")),
        )
        seen = inspect_topic(binary, root, "juniper", "rollback-rehearsal")
        results["edit_after_adoption_direct_choice"] = {
            "status": seen["status"],
            "roles": [e["role"] for e in seen["entries"]],
            "decisions": seen["decisions"],
            "direct_choices": seen["direct_choices"],
            "adopted_proposals": seen["adopted_proposals"],
            "proposals": seen["assistant_proposals"],
        }

    # 6. Access boundary (Bob cannot read person/alice -> unavailable, not 0) vs missing
    with tempfile.TemporaryDirectory() as tmp:
        root = str(Path(tmp) / "boundary")
        _init_disposable_root(binary, root, with_bob=True)
        counts = Counter()
        offer(
            binary, root, counts,
            decision=REHEARSAL, enabled_project="juniper", handoff=True,
            ask=scripted(lambda p: _confirm_code(p, "save")),
        )
        bob_view = inspect_topic(
            binary, root, "juniper", "rollback-rehearsal",
            chain=["person:bob", "agent:bob-codex"], vault="person/alice",
        )
        bob_missing = inspect_topic(
            binary, root, "juniper", "rollback-rehearsal",
            chain=["person:bob", "agent:bob-codex"], vault="person/bob",
        )
        results["access_boundary_other_user"] = {
            "status": bob_view["status"],
            "roles": None,
            "decisions": bob_view["decisions"],
            "proposals": bob_view["assistant_proposals"],
        }
        results["missing_own_vault"] = {
            "status": bob_missing["status"],
            "roles": [],
            "decisions": bob_missing["decisions"],
            "proposals": bob_missing["assistant_proposals"],
        }

    expected = {
        "direct_selection": ("recorded", [ROLE_DIRECT], 1, 0),
        "i_saw_this_proposal": ("missing", [], 0, 0),
        "i_saw_this_adoption": ("recorded", [ROLE_PROPOSAL], 0, 1),
        "explicit_adoption": ("recorded", [ROLE_PROPOSAL, ROLE_ADOPTION], 1, 1),
        "edit_after_proposal_preview": ("recorded", [ROLE_PROPOSAL], 0, 1),
        "edit_after_adoption_stale_code": ("recorded", [ROLE_PROPOSAL], 0, 1),
        "edit_after_adoption_direct_choice": ("recorded", [ROLE_PROPOSAL, ROLE_DIRECT], 1, 1),
        "access_boundary_other_user": ("unavailable", None, None, None),
        "missing_own_vault": ("missing", [], 0, 0),
    }
    for name, (status, roles, decisions, proposals) in expected.items():
        got = results[name]
        if (got["status"], got["roles"], got["decisions"], got["proposals"]) != (
            status, roles, decisions, proposals
        ):
            raise RuntimeError(f"Replay check failed for {name}: {got!r}")
    if not results["explicit_adoption"]["rebuild_identical"]:
        raise RuntimeError("Replay check failed: read-back changed after index rebuild.")

    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", help="path to exograph")
    parser.add_argument("--enable", metavar="PROJECT")
    parser.add_argument(
        "--mode",
        choices=("direct", "proposal", "adopt"),
        default="direct",
        help="direct user choice (default), assistant proposal, or explicit adoption",
    )
    parser.add_argument(
        "--replay",
        action="store_true",
        help="run the non-interactive disposable-memory verification replay",
    )
    parser.add_argument("--json", action="store_true", help="print --replay results as JSON")
    args = parser.parse_args()

    if args.replay:
        binary = replay.find_binary(args.binary)
        summary = run_replay(binary)
        if args.json:
            print(json.dumps(summary, indent=2, sort_keys=True))
        else:
            for name, row in summary.items():
                print(
                    f"{name}: status={row['status']} roles={row.get('roles')} "
                    f"decisions={row['decisions']} proposals={row['proposals']}"
                )
        return

    if REHEARSAL.project != args.enable:
        print("Juniper prompts are off.")
        return
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        sys.exit("Review needs an interactive terminal.")
    binary = replay.find_binary(args.binary)
    counts = Counter()
    print("Simulated Juniper handoff. This temporary memory disappears on exit.")
    with tempfile.TemporaryDirectory() as tmp:
        root = str(Path(tmp) / "memory")
        _init_disposable_root(binary, root)
        try:
            if args.mode == "direct":
                print(offer(binary, root, counts, decision=REHEARSAL, enabled_project=args.enable, handoff=True))
            elif args.mode == "proposal":
                print(offer(binary, root, counts, proposal=PROPOSAL, enabled_project=args.enable, handoff=True))
            else:
                print(
                    "Seeding one synthetic assistant proposal in this disposable memory "
                    "(excluded from the interactive prompt counters below)."
                )
                seed_counts = Counter()
                offer(
                    binary, root, seed_counts,
                    proposal=PROPOSAL, enabled_project=args.enable, handoff=True,
                    ask=lambda p: _confirm_code(p, "propose"),
                )
                pid = inspect_topic(binary, root, PROPOSAL.project, PROPOSAL.topic)["entries"][0]["line_id"]
                print(offer(
                    binary, root, counts,
                    adoption=ProposalAdoption(PROPOSAL.project, PROPOSAL.topic, pid),
                    enabled_project=args.enable, handoff=True,
                ))
        except (replay.Stop, replay.Incomplete, RuntimeError) as why:
            sys.exit(f"Stopped. The disposable memory will be discarded. {why}")
        finally:
            print(" ".join(f"{key}={counts[key]}" for key in
                           ("shown", "accepted", "annoying", "dismissed", "saved")))


if __name__ == "__main__":
    main()
