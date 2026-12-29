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
ADOPTION_SOURCE = "user adopted assistant proposal, during review"

PROPOSAL_SOURCE_PATH = "sources/juniper-handoff.md"
PROPOSAL_SOURCE_TITLE = "Juniper handoff"
PROPOSAL_SOURCE_AT = "m1"
PROPOSAL_SOURCE_TEXT = (
    "# Juniper handoff\n\n"
    "m1 agent:codex: Proposed: The Juniper rollback rehearsal is on Tuesday.\n"
    "m2 person:alice: I saw this.\n"
)

ROLE_DIRECT = "direct_choice"
ROLE_PROPOSAL = "assistant_proposal"
ROLE_ADOPTION = "adopted_proposal"
ROLE_UNKNOWN = "unknown"

SLUG_RE = re.compile(r"[a-z][a-z0-9-]*")
LINE_ID_RE = re.compile(r"[0-9a-f]{12}")
PERSON_RE = re.compile(r"person:[a-z0-9][a-z0-9-]*")
AGENT_RE = re.compile(r"agent:[a-z0-9][A-Za-z0-9-]*")
VAULT_RE = re.compile(r"org|(?:team|person|agent)/[a-z0-9][a-z0-9-]*")
AT_RE = re.compile(r"m[0-9]+")


class Unsupported(replay.Stop):
    """The cited source or message is gone, or no longer gives this proposer and wording."""


@dataclass(frozen=True)
class OwnerDecision:
    """A decision the owner stated directly. The topic stays fixed across edits."""
    project: str
    topic: str
    text: str


@dataclass(frozen=True)
class AssistantProposal:
    """An option suggested by the assistant, backed by a supporting source message under sources/."""
    project: str
    topic: str
    text: str
    source_title: str = PROPOSAL_SOURCE_TITLE
    source_at: str = PROPOSAL_SOURCE_AT
    proposed_by: str = CHAIN[-1]


@dataclass(frozen=True)
class ProposalAdoption:
    """An explicit subsequent adoption of an existing recorded assistant proposal."""
    project: str
    topic: str
    proposal_id: str


@dataclass(frozen=True)
class SourceEvidence:
    """A verified source message read from sources/ in the destination vault."""
    title: str
    path: str
    at: str
    checksum: str
    quote: str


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
    source_title: str
    source_at: str
    written: str
    date: str


@dataclass(frozen=True)
class Approval:
    """Explicit confirmation bound to launch, attribution, role, text, evidence and destination."""
    launch: tuple[tuple[str, int, int], ...]
    chain: tuple[str, ...]
    role: str
    vault: str
    note: str
    text: str
    expected_checksum: str | None
    proposal_id: str | None
    proposal_meta: tuple[str, str, int, str, str, str, str, str] | None
    source_evidence: tuple[str, str, str, str, str] | None
    confirm_code: str
    binding: str


REHEARSAL = OwnerDecision("juniper", "rollback-rehearsal", "The Juniper rollback rehearsal is on Tuesday")
PROPOSAL = AssistantProposal(
    "juniper",
    "rollback-rehearsal",
    "The Juniper rollback rehearsal is on Tuesday",
    source_title=PROPOSAL_SOURCE_TITLE,
    source_at=PROPOSAL_SOURCE_AT,
)


def valid(text):
    return (isinstance(text, str) and 0 < len(text) <= 2000 and text.isprintable()
            and text == text.strip() and "[[" not in text and "]]" not in text
            and "@effective" not in text)


def valid_source_title(title):
    return (isinstance(title, str) and 0 < len(title) <= 200 and title.isprintable()
            and title == title.strip() and not any(ch in title for ch in "[]|"))


def source_supports_proposal(quote, *, source_at, proposed_by, text):
    """True only when the cited source line attributes this exact proposal wording to proposed_by."""
    if (not isinstance(quote, str) or not isinstance(source_at, str) or not AT_RE.fullmatch(source_at)
            or not isinstance(proposed_by, str) or not AGENT_RE.fullmatch(proposed_by)
            or not valid(text)):
        return False
    pattern = re.compile(
        rf"^{re.escape(source_at)} {re.escape(proposed_by)}: "
        rf"(?:Proposed|Proposal):\s*{re.escape(text)}\.?$"
    )
    return pattern.fullmatch(quote.strip()) is not None


def topic_note(project, topic):
    if not all(isinstance(key, str) and SLUG_RE.fullmatch(key) for key in (project, topic)):
        raise ValueError("Use lowercase project and topic slugs.")
    return f"decisions/{project}/{topic}.md", f"{project} {topic}"


def title_for_topic_note(note):
    match = re.fullmatch(r"decisions/([a-z][a-z0-9-]*)/([a-z][a-z0-9-]*)\.md", note)
    if not match:
        raise replay.Stop("Destination note is not a valid topic path.")
    return f"{match.group(1)} {match.group(2)}"


def find_binary(given):
    """Locate the exograph executable resolving symlinks before collapsing parent segments."""
    candidates = (
        [given]
        if given
        else [os.path.join(replay.REPO, "target", "release", "exograph"), shutil.which("exograph")]
    )
    for candidate in candidates:
        if candidate:
            resolved = os.path.realpath(candidate)
            if os.path.isfile(resolved):
                return resolved
    sys.exit("no exograph binary: run `cargo build --release`, or give --binary <path>")


def pin_launch(binary, root):
    """Resolve symlinks before pinning (executable, root, exograph.toml) identities."""
    try:
        real_binary = os.path.realpath(binary)
        real_root = os.path.realpath(root)
    except (OSError, TypeError, ValueError):
        raise replay.Stop("cannot verify local binary and root") from None
    return real_binary, real_root, tuple(replay.binding(real_binary, real_root))


def launch_binding(binary, root):
    """Return the pinned (executable, root, exograph.toml) identity tuple."""
    return pin_launch(binary, root)[2]


def private_vault_for(chain):
    if not chain or not isinstance(chain[0], str) or not PERSON_RE.fullmatch(chain[0]):
        raise replay.Stop("Private capture requires a person caller in the chain.")
    return "person/" + chain[0].split(":", 1)[1]


def proposal_metadata(proposal):
    """Canonical tuple binding a recorded proposal's displayed vault, note, location, author and source."""
    author = proposal.author or {}
    actor = author.get("actor")
    author_id = author.get("id")
    if (not isinstance(proposal.vault, str) or not VAULT_RE.fullmatch(proposal.vault)
            or not isinstance(proposal.note, str) or not proposal.note.endswith(".md")
            or not isinstance(proposal.line, int) or proposal.line < 1
            or not isinstance(proposal.line_id, str) or not LINE_ID_RE.fullmatch(proposal.line_id)
            or not isinstance(actor, str) or not AGENT_RE.fullmatch(actor)
            or not isinstance(author_id, str) or not author_id
            or not valid_source_title(proposal.source_title)
            or not isinstance(proposal.source_at, str) or not AT_RE.fullmatch(proposal.source_at)):
        raise ValueError("Adoption requires verified proposal location, author and source metadata.")
    return (
        proposal.vault,
        proposal.note,
        proposal.line,
        proposal.line_id,
        actor,
        author_id,
        proposal.source_title,
        proposal.source_at,
    )


def source_tuple(evidence):
    if (not valid_source_title(evidence.title) or not evidence.path.startswith("sources/")
            or not AT_RE.fullmatch(evidence.at) or not evidence.checksum.startswith("sha256:")
            or not isinstance(evidence.quote, str) or not evidence.quote.strip()):
        raise ValueError("Verified source evidence under sources/ is required.")
    return (evidence.title, evidence.path, evidence.at, evidence.checksum, evidence.quote)


def confirmation_binding(
    launch,
    chain,
    role,
    vault,
    note,
    text,
    expected_checksum,
    proposal_id,
    proposal_meta,
    source_evidence,
    confirm_code,
):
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
            list(proposal_meta) if proposal_meta is not None else None,
            list(source_evidence) if source_evidence is not None else None,
            confirm_code,
        ],
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(payload).hexdigest()


def terminal(prompt):
    # Keep the preview on the same terminal output checked by offer.
    print(prompt, end="", flush=True)
    return input()


def _destination_label(vault, note, expected_checksum):
    if expected_checksum is None:
        return f"{vault} / {note} (new note)"
    return f"{vault} / {note} (revision {expected_checksum[:19]})"


def format_preview(
    role,
    *,
    text,
    chain,
    vault,
    note,
    confirm,
    expected_checksum=None,
    proposal=None,
    source=None,
    departed_from=None,
):
    person = chain[0]
    recorder = " > ".join(chain)
    destination = _destination_label(vault, note, expected_checksum)
    if role == ROLE_DIRECT:
        lines = [
            "Save this direct user decision?",
            f"  {text}",
            "  Role: direct user choice (records a human decision)",
            f"  Attribution: chosen by {person}; recorded by {recorder}",
            f"  Destination: {destination}",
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
        if source is None:
            raise ValueError("Assistant proposal preview requires verified source evidence.")
        proposed_by = chain[-1]
        lines = [
            "Save this assistant proposal (NOT a decision)?",
            f"  {text}",
            "  Role: assistant proposal (records an unapproved suggestion; not a human decision)",
            f"  Attribution: proposed by {proposed_by}; recorded by {recorder} (not chosen by {person})",
            f"  Destination: {destination}",
            "  Category: proposal",
            f"  Source: {source.path} @{source.at} ({source.checksum[:19]}): {source.quote}",
            "  Uncertainty: hunch",
            f"Type {confirm} to confirm saving this assistant proposal (not a decision), edit, dismiss [default], or annoying: ",
        ]
        return "\n".join(lines)
    if role == ROLE_ADOPTION:
        if proposal is None or source is None:
            raise ValueError("Adoption preview requires a verified proposal and its supporting source.")
        lines = [
            "Adopt this assistant proposal as your decision?",
            f"  {text}",
            f"  Role: explicit adoption (records a human decision; preserves original proposal #^{proposal.line_id} as a proposal)",
            f"  Original proposal: proposed by {proposal.author['actor']} (hunch, src:[[{proposal.source_title}]] @{proposal.source_at}) "
            f"at {proposal.vault} / {proposal.note} line {proposal.line} #^{proposal.line_id}",
            f"  Proposal source: {source.path} @{source.at} ({source.checksum[:19]}): {source.quote}",
            f"  Attribution: adopted by {person}; recorded by {recorder}",
            f"  Destination: {destination}",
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


def review(
    note,
    text,
    ask,
    *,
    launch,
    role=ROLE_DIRECT,
    chain=CHAIN,
    vault=VAULT,
    expected_checksum=None,
    proposal=None,
    source=None,
):
    """Only an explicit confirmation of the last displayed preview gives consent."""
    pinned_chain = tuple(chain)
    pinned_launch = tuple(launch)
    if not pinned_launch:
        raise ValueError("Confirmation requires a pinned launch binding.")
    if role == ROLE_ADOPTION:
        if expected_checksum is None or proposal is None or source is None:
            raise ValueError("Adoption review requires an existing proposal, source evidence and note checksum.")
        proposal_metadata(proposal)
        source_tuple(source)
        if source.title != proposal.source_title or source.at != proposal.source_at:
            raise ValueError("Adoption source evidence does not match the recorded proposal citation.")
        if not source_supports_proposal(
            source.quote, source_at=source.at, proposed_by=proposal.author["actor"], text=text
        ):
            raise ValueError("Adoption source evidence does not support the proposal attribution and wording.")
    if role == ROLE_PROPOSAL:
        if source is None:
            raise ValueError("Assistant proposal review requires verified source evidence.")
        source_tuple(source)
        if len(pinned_chain) < 2 or not source_supports_proposal(
            source.quote, source_at=source.at, proposed_by=pinned_chain[-1], text=text
        ):
            raise ValueError("Proposal source evidence does not support the proposer and wording.")

    current_role = role
    current_proposal = proposal
    current_source = source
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
                expected_checksum=expected_checksum,
                proposal=current_proposal,
                source=current_source,
                departed_from=departed_from,
            )
            choice = ask(prompt)
            if isinstance(choice, str) and choice == confirm:
                proposal_id = current_proposal.line_id if current_role == ROLE_ADOPTION else None
                meta = proposal_metadata(current_proposal) if current_role == ROLE_ADOPTION else None
                src_ev = (
                    source_tuple(current_source)
                    if current_role in (ROLE_PROPOSAL, ROLE_ADOPTION)
                    else None
                )
                binding = confirmation_binding(
                    pinned_launch,
                    pinned_chain,
                    current_role,
                    vault,
                    note,
                    text,
                    expected_checksum,
                    proposal_id,
                    meta,
                    src_ev,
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
                    proposal_meta=meta,
                    source_evidence=src_ev,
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
            if current_role == ROLE_PROPOSAL:
                # Edited wording cannot be attributed to the assistant against an
                # unchanged source message that does not support it, nor silently
                # promoted to a decision.
                if not source_supports_proposal(
                    current_source.quote,
                    source_at=current_source.at,
                    proposed_by=pinned_chain[-1],
                    text=text,
                ):
                    break
            elif current_role == ROLE_ADOPTION:
                # Editing departs from the recorded proposal; it can never silently
                # become an adoption of the original proposal.
                departed_from = current_proposal.line_id
                current_role = ROLE_DIRECT
                current_proposal = None
                current_source = None
    except (EOFError, KeyboardInterrupt):
        pass
    return "dismissed", None


def _has_cut(value):
    """True when any nested object in a tool response carries a truthy 'cut' flag."""
    if isinstance(value, dict):
        if value.get("cut"):
            return True
        return any(_has_cut(v) for v in value.values())
    if isinstance(value, list):
        return any(_has_cut(item) for item in value)
    return False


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


def verify_write_access(client, chain, vault):
    private = private_vault_for(chain)
    if vault != private:
        raise replay.Stop("Only the caller's own private vault is allowed for capture.")
    client.identify(list(chain))
    if vault not in client.scope["vaults"] or vault not in client.scope["write_vaults"]:
        raise replay.Stop("The private vault is unavailable.")


def _validate_read_page(read_args, body, vault, *, expected_note=None, require_source=False):
    if not isinstance(body, dict) or _has_cut(body):
        raise replay.Incomplete("The read reply was cut or malformed.")
    if replay.mcp.check("read", read_args, True, body):
        raise replay.Incomplete("The read reply violated the tool response contract.")
    loc = body["loc"]
    if body.get("vaults") != [vault] or loc.get("vault") != vault:
        raise replay.Stop("The read reply did not match the requested vault.")
    actual_note = loc.get("note")
    if expected_note is not None and actual_note != expected_note:
        raise replay.Stop("The read reply did not match the requested note.")
    if require_source and not actual_note.startswith("sources/"):
        raise replay.Stop("The cited source is not under sources/ in this vault.")
    if body["truncated"] and not body.get("next"):
        raise replay.Incomplete("A truncated read reply omitted its next span.")


def call_read_strict(client, read_args, vault, *, expected_note=None, require_source=False):
    """Execute one read call, validating both error and success shapes against contract v2."""
    if client.reads == 0:
        raise replay.Incomplete("nothing more may be opened")
    client.reads -= 1
    ok, body = client.call_when_ready("read", **read_args)
    if not isinstance(body, dict):
        raise replay.Incomplete("The read reply was not a JSON object.")
    if not ok:
        if replay.mcp.check("read", read_args, False, body):
            raise replay.Incomplete("The read error reply violated the tool response contract.")
        if body["error"]["code"] == "not_found":
            return None
        raise replay.Stop(f"read: {body['error']['message']}")
    _validate_read_page(read_args, body, vault, expected_note=expected_note, require_source=require_source)
    return body


def read_line_strict(client, loc):
    """Read back a single observation line strictly, rejecting contract errors or nested cut flags."""
    read_args = {
        "vault": loc["vault"],
        "note": loc["note"],
        "lines": loc["lines"],
        "verbosity": "detailed",
    }
    body = call_read_strict(client, read_args, loc["vault"], expected_note=loc["note"])
    if body is None or body["truncated"]:
        raise replay.Incomplete("The read-back line was missing or truncated.")
    if body["loc"].get("lines") != loc["lines"]:
        raise replay.Stop("The read-back line span did not match the approved location.")
    lines = body.get("lines") or []
    if len(lines) != 1:
        raise replay.Stop("The read-back did not return exactly one observation line.")
    obs = lines[0]
    obs_loc = obs.get("loc") or {}
    if (obs_loc.get("line_id") != loc["line_id"]
            or any(obs_loc.get(k) != loc[k] for k in ("vault", "note", "lines"))
            or obs_loc.get("checksum") != body["loc"].get("checksum")):
        raise replay.Stop("The read-back observation did not match its location, ID or revision.")
    text = body["text"].strip()
    digest = hashlib.sha256(text.removeprefix("- ").encode()).hexdigest()[:12]
    if digest != loc["line_id"]:
        raise replay.Stop("The read-back line text did not match its line ID.")
    return dict(obs, text=text)


def read_note_strict(client, vault, note, *, allow_title=False, require_source=False):
    """Read a whole note strictly from one verified accessible vault, or None if missing."""
    if client.scope is None or vault not in client.scope["vaults"]:
        raise replay.Stop("The requested vault is not accessible to this caller.")
    read_args = {"vault": vault, "note": note, "verbosity": "detailed"}
    expected_note = None if allow_title else note
    body = call_read_strict(
        client, read_args, vault, expected_note=expected_note, require_source=require_source
    )
    if body is None:
        return None
    actual_note = body["loc"]["note"]
    checksum = body["loc"]["checksum"]
    raw_chunks = [body["text"]]
    text = body["text"].splitlines()
    served = body["loc"].get("lines")
    if served is not None and served != [1, len(text)]:
        raise replay.Incomplete("The read reply span did not match the returned lines.")
    typed = list(body.get("lines") or [])
    while body["truncated"]:
        next_span = body["next"]
        if next_span[0] != len(text) + 1:
            raise replay.Incomplete("The next page span did not continue from the previous line.")
        page_args = {"vault": vault, "note": actual_note, "verbosity": "detailed", "lines": next_span}
        body = call_read_strict(
            client, page_args, vault, expected_note=actual_note, require_source=require_source
        )
        if body is None:
            raise replay.Incomplete("The note disappeared while it was read.")
        if body["loc"]["checksum"] != checksum:
            raise replay.Incomplete("The note changed while it was read.")
        prev_len = len(text)
        chunk_lines = body["text"].splitlines()
        raw_chunks.append(body["text"])
        text.extend(chunk_lines)
        served = body["loc"].get("lines")
        if served is not None and served != [prev_len + 1, len(text)]:
            raise replay.Incomplete("The paginated read span did not match the returned lines.")
        typed.extend(body.get("lines") or [])

    full_raw = "".join(raw_chunks)
    if f"sha256:{hashlib.sha256(full_raw.encode()).hexdigest()}" != checksum:
        raise replay.Incomplete("The reconstructed note text does not match its checksum.")

    # A line of another revision can carry another validity: hold each to this checksum.
    if any((obs.get("loc") or {}).get("checksum") != checksum for obs in typed):
        raise replay.Incomplete("An indexed observation is not of the revision that was read.")

    if not require_source:
        seen_lines = set()
        for obs in typed:
            obs_loc = obs.get("loc") or {}
            span = obs_loc.get("lines")
            obs_line_id = obs_loc.get("line_id")
            if (not isinstance(span, list) or len(span) != 2
                    or not all(type(n) is int for n in span)
                    or not isinstance(obs_line_id, str) or not LINE_ID_RE.fullmatch(obs_line_id)):
                raise replay.Incomplete("An indexed observation omitted its line span or line ID.")
            line_no = span[0]
            if span[1] != line_no or not 1 <= line_no <= len(text):
                raise replay.Stop("An indexed line falls outside the note text.")
            if line_no in seen_lines:
                raise replay.Incomplete("Duplicate indexed observation line returned.")
            seen_lines.add(line_no)
            raw = text[line_no - 1].strip()
            digest = hashlib.sha256(raw.removeprefix("- ").encode()).hexdigest()[:12]
            if (digest != obs_line_id or obs_loc.get("vault") != vault
                    or obs_loc.get("note") != actual_note):
                raise replay.Stop("A note line did not match its location and ID.")
        fm_end = _frontmatter_end_line(text)
        expected_lines = {
            idx for idx, raw in enumerate(text, 1)
            if idx > fm_end and is_observation_line(raw)
        }
        if seen_lines != expected_lines:
            raise replay.Incomplete("The note's observation list is incomplete.")
    return {"vault": vault, "note": actual_note, "checksum": checksum, "text": text, "lines": typed}


def read_source_strict(client, vault, source_title, source_at, *, proposed_by=None, text=None):
    """Verify a cited source exists under sources/ of vault and supports proposer + wording."""
    if not valid_source_title(source_title):
        raise ValueError("Source title must be one printable line without brackets or '|'.")
    if not isinstance(source_at, str) or not AT_RE.fullmatch(source_at):
        raise ValueError("Source citation requires a message anchor like m1.")
    source = read_note_strict(client, vault, source_title, allow_title=True, require_source=True)
    if source is None:
        raise Unsupported(
            f"No source {source_title!r} exists under sources/ in {vault}."
        )
    matched = [line for line in source["text"] if re.match(re.escape(source_at) + r"\b", line)]
    if len(matched) != 1:
        raise Unsupported(
            f"Source {source['note']} must have exactly one line starting with {source_at}."
        )
    quote = matched[0]
    if proposed_by is not None or text is not None:
        if not source_supports_proposal(
            quote, source_at=source_at, proposed_by=proposed_by, text=text
        ):
            raise Unsupported(
                f"Source {source['note']} @{source_at} does not attribute this proposal wording to {proposed_by}."
            )
    return SourceEvidence(
        title=source_title,
        path=source["note"],
        at=source_at,
        checksum=source["checksum"],
        quote=quote,
    )


def read_links_strict(client, vault, note, *, line_id=None):
    """Read complete relation edges for a note or line, failing closed on malformed or cut replies."""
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
        if not isinstance(body, dict):
            raise replay.Incomplete("The relation links reply was not a JSON object.")
        if not ok:
            if replay.mcp.check("links", args, False, body):
                raise replay.Incomplete("The relation links error reply violated the contract.")
            raise replay.Stop(f"links: {body['error']['message']}")
        if _has_cut(body):
            raise replay.Incomplete("The relation links reply was cut.")
        if replay.mcp.check("links", args, True, body):
            raise replay.Incomplete("The relation links reply violated the tool response contract.")
        if vault not in (body.get("vaults") or []):
            raise replay.Incomplete("The relation links reply did not cover the requested vault.")
        if body["more"] and not body.get("cursor"):
            raise replay.Incomplete("The relation links reply was truncated without a cursor.")
        edges.extend(body["edges"])
        cursor = body.get("cursor")
        if not body["more"]:
            return edges
    raise replay.Incomplete("The relation links reply did not finish.")


def same_current_observation(line, typed, raw_text):
    """Whether a note line currently records this exact observation (using full currency)."""
    if not is_current(typed):
        return False
    cited = [
        {"title": s["target"], **({"at": s["at"]} if "at" in s else {})}
        for s in (typed.get("sources") or [])
    ]
    return (
        raw_text.startswith(f"- [{line['category']}] {line['text']} #{line['provenance']} (by:")
        and cited == line.get("sources", [])
        and typed.get("unsourced") == line.get("unsourced")
        and ("date" not in line or typed.get("date") == line["date"])
    )


def find_duplicate(client, vault, line):
    """Search one vault completely for an identical current observation."""
    same_head = f"- [{line['category']}] {line['text']} #{line['provenance']} (by:"
    cursor = None
    for _ in range(replay.PAGES):
        args = {
            "query": line["text"],
            "scope": ["notes"],
            "limit": replay.LIMIT,
            "verbosity": "detailed",
            "vault": [vault],
        }
        if cursor:
            args["cursor"] = cursor
        ok, body = client.call_when_ready("search", **args)
        if not isinstance(body, dict):
            raise replay.Incomplete("The duplicate search reply was not a JSON object.")
        if not ok:
            if replay.mcp.check("search", args, False, body):
                raise replay.Incomplete("The duplicate search error reply violated the contract.")
            raise replay.Stop(f"search: {body['error']['message']}")
        if _has_cut(body):
            raise replay.Incomplete("The duplicate search reply was cut.")
        if replay.mcp.check("search", args, True, body):
            raise replay.Incomplete("The duplicate search reply violated the tool response contract.")
        if (body.get("vaults") != [vault] or body.get("partial") or body.get("unindexed")
                or (body["more"] and not body.get("cursor"))):
            raise replay.Incomplete("The search for an existing observation did not finish completely.")
        for hit in body.get("hits") or []:
            loc = hit["loc"]
            typed_line = hit.get("line")
            hit_text = hit.get("text")
            if "line_id" not in loc and typed_line is None and "by" not in hit:
                # Other note text: a heading, prose or a source message. Outside
                # sources/ it is never this entry itself without the line it is on.
                if (not str(loc.get("note")).startswith("sources/") and isinstance(hit_text, list)
                        and any(isinstance(shown, str) and shown.lstrip().startswith(same_head)
                                for shown in hit_text)):
                    raise replay.Incomplete("A search hit showed this observation without its line.")
                continue
            if (not isinstance(typed_line, dict) or not isinstance(hit_text, list)
                    or not hit_text or not isinstance(hit_text[0], str) or not hit_text[0].strip()):
                raise replay.Incomplete("A search observation hit omitted required detailed fields.")
            span = loc.get("lines")
            hit_line_id = loc.get("line_id")
            if (typed_line.get("loc") != loc
                    or not isinstance(span, list) or len(span) != 2
                    or not all(type(n) is int for n in span) or span[0] < 1 or span[1] != span[0]
                    or not isinstance(hit_line_id, str) or not LINE_ID_RE.fullmatch(hit_line_id)):
                raise replay.Incomplete("A search observation hit omitted its line span or line ID.")
            if same_current_observation(line, typed_line, hit_text[0]):
                return loc
        cursor = body.get("cursor")
        if not body["more"]:
            return None
    raise replay.Incomplete("The search for an existing observation exceeded the page budget.")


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


def classify_note(note_data, edges, *, expected_title, source_supports=None):
    """Classify every observation line in a topic note into verified roles.

    Raises replay.Incomplete where the evidence of an adoption is missing, which
    is never a verified zero-decision result: an edge that names another revision
    of this note, a canonical adoption line whose proposal is not in the note or
    whose proposal has no supporting source, or one whose wording matches a
    verified proposal while `links` has no relation edge between the two.

    `source_supports(title, at, proposed_by, text)` reads the cited message again.
    `resolved` only says that a source of that title exists.
    """
    vault = note_data["vault"]
    note = note_data["note"]
    title = frontmatter_title(note_data["text"])
    title_ok = title == expected_title

    for edge in edges:
        for end in (edge.get("from"), edge.get("to")):
            if (isinstance(end, dict) and end.get("vault") == vault and end.get("note") == note
                    and end.get("checksum") != note_data["checksum"]):
                raise replay.Incomplete("A relation edge names another revision of the topic note.")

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
    unresolved_proposals_by_id = {}

    # Pass 1: identify verified sourced assistant proposals first so adoptions can validate against them.
    for obs in note_data["lines"]:
        line_no = obs["loc"]["lines"][0]
        line_id = obs["loc"]["line_id"]
        raw = note_data["text"][line_no - 1].strip()
        stamp = _canonical_stamp(obs)
        author = obs.get("author") or {}
        current = is_current(obs)
        sources = obs.get("sources") or []

        entry = {
            "role": ROLE_UNKNOWN,
            "current": current,
            "line": line_no,
            "line_id": line_id,
            "category": obs.get("category"),
            "provenance": obs.get("provenance"),
            "unsourced": obs.get("unsourced"),
            "sources": sources,
            "source_title": None,
            "source_at": None,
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
                and obs.get("provenance") == "hunch" and obs.get("unsourced") is None
                and len(sources) == 1
                and isinstance(sources[0].get("target"), str)
                and isinstance(sources[0].get("at"), str) and AT_RE.fullmatch(sources[0]["at"])
                and author.get("kind") == "ai"
                and isinstance(author.get("actor"), str) and AGENT_RE.fullmatch(author["actor"])):
            src_target = sources[0]["target"]
            src_at = sources[0]["at"]
            prefix = "- [proposal] "
            suffix = f" #hunch {stamp} src:[[{src_target}]] @{src_at} ({obs['date']})"
            if raw.startswith(prefix) and raw.endswith(suffix):
                body_text = raw[len(prefix):-len(suffix)]
                if valid(body_text):
                    supported = sources[0].get("resolved")
                    if supported is True and source_supports is not None:
                        supported = source_supports(src_target, src_at, author["actor"], body_text)
                    if supported is True:
                        entry["role"] = ROLE_PROPOSAL
                        entry["text"] = body_text
                        entry["proposed_by"] = author["actor"]
                        entry["source_title"] = src_target
                        entry["source_at"] = src_at
                        proposals_by_id[line_id] = entry
                    elif supported is False:
                        unresolved_proposals_by_id[line_id] = {
                            "current": current,
                            "text": body_text,
                        }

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
                                and adopted_text == target["text"]):
                            if pid not in outgoing_mentions.get(line_id, set()):
                                raise replay.Incomplete(
                                    f"Expected relation edge from adoption #^{line_id} to proposal #^{pid} was missing."
                                )
                            entry["role"] = ROLE_ADOPTION
                            entry["text"] = adopted_text
                            entry["adopted_from"] = pid
                            entry["proposed_by"] = target["proposed_by"]
                            entry["decided_by"] = chain[0]
                            if entry["current"]:
                                target["adopted_by"].append(line_id)
                        else:
                            unresolved_target = unresolved_proposals_by_id.get(pid)
                            if target is None and unresolved_target is None:
                                raise replay.Incomplete(
                                    f"Proposal #^{pid} cited by adoption #^{line_id} is not in the note."
                                )
                            if (unresolved_target is not None and unresolved_target["current"]
                                    and valid(adopted_text) and adopted_text == unresolved_target["text"]):
                                raise replay.Incomplete(
                                    f"Proposal #^{pid} cited by adoption #^{line_id} has an unresolved source."
                                )
        classified.append(entry)

    return title_ok, classified


def note_allows_append(title_ok, entries):
    """True only when an existing topic note has solely current proposals and no decision."""
    if not title_ok or not entries:
        return False
    return all(e["role"] == ROLE_PROPOSAL and e["current"] for e in entries)


def observation(role, text, *, title=None, proposal_id=None, source_title=None, source_at=None):
    if role == ROLE_DIRECT:
        return {"category": "decision", "text": text, "provenance": "stated", "unsourced": DIRECT_SOURCE}
    if role == ROLE_PROPOSAL:
        if not valid_source_title(source_title) or not isinstance(source_at, str) or not AT_RE.fullmatch(source_at):
            raise ValueError("Assistant proposals require a verified source title and message anchor.")
        return {
            "category": "proposal",
            "text": text,
            "provenance": "hunch",
            "sources": [{"title": source_title, "at": source_at}],
        }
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


def verify(
    client,
    body,
    append_args,
    vault,
    note,
    chain,
    line,
    *,
    role=ROLE_DIRECT,
    proposal=None,
    expected_source_evidence=None,
    approved_text=None,
):
    # The servers also echo the vault (eval/session.py), but AppendResult
    # doesn't require it. Validate contract shape and check the actual vault on read-back.
    if not isinstance(body, dict) or _has_cut(body):
        raise replay.Stop("The append result was cut or malformed.")
    checked = dict(body)
    if checked.pop("vault", vault) != vault:
        raise replay.Stop("The append result vault differs from the approved request.")
    if replay.mcp.check("note_append", append_args, True, checked):
        raise replay.Stop("The append result violated the tool response contract.")
    if (body["note"] != note or body["author"]["chain"] != list(chain)
            or len(body["written"]) != 1):
        raise replay.Stop("The append result differs from the approved request.")
    append_checksum = body["checksum"]
    written = body["written"][0]
    loc = {"vault": vault, "note": note, "lines": [written["line"]] * 2, "line_id": written["line_id"]}
    back = read_line_strict(client, loc)
    if not back.get("date") or not back.get("written"):
        raise replay.Stop("The saved entry is missing a date.")
    if not is_current(back):
        raise replay.Stop("The saved entry is not current.")
    if back["loc"].get("checksum") != append_checksum:
        raise replay.Stop("The read-back revision differs from the append result.")
    # Compare the literal sentence, including any template variables (contract 4.2).
    actor = chain[-1].split(":")[1]
    stamp = f"(by:{actor}@{body['author']['id']} {back['written']})"
    if role == ROLE_PROPOSAL:
        src = line["sources"][0]
        expected = (
            f"- [{line['category']}] {line['text']} #{line['provenance']} {stamp} "
            f"src:[[{src['title']}]] @{src['at']} ({back['date']})"
        )
        expected_sources = [{"target": src["title"], "at": src["at"], "resolved": True}]
        evidence_ok = back.get("unsourced") is None and back.get("sources") == expected_sources
    else:
        expected = (
            f"- [{line['category']}] {line['text']} #{line['provenance']} {stamp} "
            f"(unsourced - owner fiat, {line['unsourced']}) ({back['date']})"
        )
        evidence_ok = back.get("unsourced") == line["unsourced"] and not back.get("sources")

    if (any(back["loc"].get(k) != v for k, v in loc.items())
            or ("write_id" in back and back["write_id"] != body["write_id"])
            or back["author"] != body["author"] or back["category"] != line["category"]
            or back["provenance"] != line["provenance"]
            or not evidence_ok or back["text"] != expected):
        raise replay.Stop("The line read back differs from the approved entry.")

    if role == ROLE_ADOPTION:
        if proposal is None:
            raise replay.Stop("Adoption verification requires the original proposal.")
        # Verify the original proposal stayed untouched at the exact same note revision.
        orig_loc = {
            "vault": vault,
            "note": note,
            "lines": [proposal.line, proposal.line],
            "line_id": proposal.line_id,
        }
        orig_back = read_line_strict(client, orig_loc)
        expected_orig_sources = [{
            "target": proposal.source_title,
            "at": proposal.source_at,
            "resolved": True,
        }]
        if (orig_back["loc"].get("checksum") != append_checksum
                or orig_back.get("category") != "proposal" or orig_back.get("provenance") != "hunch"
                or orig_back.get("unsourced") is not None
                or orig_back.get("sources") != expected_orig_sources
                or orig_back.get("author") != proposal.author
                or not is_current(orig_back)):
            raise replay.Stop("The original proposal was not preserved as a proposal at the same revision.")
        # Verify the relation edge from the adoption resolves to the original proposal.
        edges = read_links_strict(client, vault, note, line_id=written["line_id"])
        linked = any(
            edge.get("kind") == "relation" and edge.get("name") == "mentions"
            and edge.get("from", {}).get("vault") == vault
            and edge.get("from", {}).get("note") == note
            and edge.get("from", {}).get("line_id") == written["line_id"]
            and edge.get("from", {}).get("checksum") == append_checksum
            and edge.get("to", {}).get("vault") == vault
            and edge.get("to", {}).get("note") == note
            and edge.get("to", {}).get("line_id") == proposal.line_id
            and edge.get("to", {}).get("checksum") == append_checksum
            for edge in edges
        )
        if not linked:
            raise replay.Stop("The adoption line did not resolve to the original proposal.")

    if role in (ROLE_PROPOSAL, ROLE_ADOPTION) and expected_source_evidence is not None:
        src_title, _, src_at, _, _ = expected_source_evidence
        expected_proposer = chain[-1] if role == ROLE_PROPOSAL else proposal.author["actor"]
        fresh_source = read_source_strict(
            client,
            vault,
            src_title,
            src_at,
            proposed_by=expected_proposer,
            text=approved_text if approved_text is not None else line["text"],
        )
        if source_tuple(fresh_source) != expected_source_evidence:
            raise replay.Stop("The cited source changed during write verification.")

    return replay.place(loc)


def commit_approval(
    binary,
    root,
    counts,
    approval,
    *,
    title,
    chain=CHAIN,
    vault=None,
    proposal=None,
    expected_note=None,
):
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
    derived_title = title_for_topic_note(approval.note)
    if title != derived_title:
        raise replay.Stop("Confirmation title does not match the approved topic note.")
    if approval.role == ROLE_PROPOSAL:
        if len(pinned_chain) < 2 or not AGENT_RE.fullmatch(pinned_chain[-1]):
            raise replay.Stop("Assistant proposals must be recorded by an active agent.")
        if approval.source_evidence is None or len(approval.source_evidence) != 5:
            raise replay.Stop("Assistant proposal confirmation is missing bound source evidence.")
        if approval.proposal_id is not None or approval.proposal_meta is not None:
            raise replay.Stop("Only an adoption confirmation may bind a proposal line ID.")
    elif approval.role == ROLE_ADOPTION:
        if approval.expected_checksum is None:
            raise replay.Stop("Adoption confirmation requires an existing note checksum.")
        if not approval.proposal_id or not LINE_ID_RE.fullmatch(approval.proposal_id):
            raise replay.Stop("Adoption confirmation is missing a valid proposal line ID.")
        if approval.proposal_meta is None or len(approval.proposal_meta) != 8:
            raise replay.Stop("Adoption confirmation is missing bound proposal attribution.")
        if (approval.proposal_meta[0] != approval.vault
                or approval.proposal_meta[1] != approval.note
                or approval.proposal_meta[3] != approval.proposal_id):
            raise replay.Stop("Adoption confirmation proposal metadata does not match its destination or ID.")
        if approval.source_evidence is None or len(approval.source_evidence) != 5:
            raise replay.Stop("Adoption confirmation is missing bound source evidence.")
        if (approval.source_evidence[0] != approval.proposal_meta[6]
                or approval.source_evidence[2] != approval.proposal_meta[7]):
            raise replay.Stop("Adoption source evidence does not match the recorded proposal citation.")
    else:
        if (approval.proposal_id is not None or approval.proposal_meta is not None
                or approval.source_evidence is not None):
            raise replay.Stop("Direct user choice confirmation cannot bind proposal or source metadata.")

    expected_binding = confirmation_binding(
        approval.launch,
        approval.chain,
        approval.role,
        approval.vault,
        approval.note,
        approval.text,
        approval.expected_checksum,
        approval.proposal_id,
        approval.proposal_meta,
        approval.source_evidence,
        approval.confirm_code,
    )
    if approval.binding != expected_binding:
        raise replay.Stop("Confirmation binding does not match the displayed text and destination.")

    real_binary, real_root, current_launch = pin_launch(binary, root)
    if current_launch != approval.launch:
        raise replay.Stop("The memory root or executable changed since preview.")

    with replay.Client(real_binary, real_root, list(pinned_chain)) as client:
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
                actual_meta = (
                    target_vault,
                    approval.note,
                    entry["line"],
                    entry["line_id"],
                    entry["author"].get("actor"),
                    entry["author"].get("id"),
                    entry["source_title"],
                    entry["source_at"],
                )
                if actual_meta != approval.proposal_meta:
                    raise replay.Stop(
                        "The approved proposal attribution or location no longer matches the recorded note."
                    )
                proposal = ProposalRecord(
                    vault=target_vault,
                    note=approval.note,
                    title=title,
                    line=entry["line"],
                    line_id=entry["line_id"],
                    text=entry["text"],
                    author=entry["author"],
                    source_title=entry["source_title"],
                    source_at=entry["source_at"],
                    written=entry["written"],
                    date=entry["date"],
                )

        def check_bound_source():
            src_title, _, src_at, _, _ = approval.source_evidence
            expected_proposer = pinned_chain[-1] if approval.role == ROLE_PROPOSAL else proposal.author["actor"]
            fresh_source = read_source_strict(
                client,
                target_vault,
                src_title,
                src_at,
                proposed_by=expected_proposer,
                text=approval.text,
            )
            if source_tuple(fresh_source) != approval.source_evidence:
                raise replay.Stop("The cited source changed or no longer matches the displayed preview.")

        if approval.role in (ROLE_PROPOSAL, ROLE_ADOPTION):
            check_bound_source()

        source_title = approval.source_evidence[0] if approval.role == ROLE_PROPOSAL else None
        source_at = approval.source_evidence[2] if approval.role == ROLE_PROPOSAL else None
        line = observation(
            approval.role,
            approval.text,
            title=title,
            proposal_id=approval.proposal_id,
            source_title=source_title,
            source_at=source_at,
        )
        there = find_duplicate(client, target_vault, line)
        if there:
            return f"Already at {replay.place(there)}."

        # Verify cited source evidence again immediately before note_append (after duplicate search).
        if approval.role in (ROLE_PROPOSAL, ROLE_ADOPTION):
            check_bound_source()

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
            append_args,
            target_vault,
            approval.note,
            pinned_chain,
            line,
            role=approval.role,
            proposal=proposal,
            expected_source_evidence=approval.source_evidence,
            approved_text=approval.text,
        )
        counts["saved"] += 1
        return f"Saved at {place}."


def offer(
    binary,
    root,
    counts,
    *,
    decision=None,
    proposal=None,
    adoption=None,
    enabled_project=None,
    handoff=False,
    ask=None,
    chain=CHAIN,
    vault=None,
):
    if decision is not None and not isinstance(decision, OwnerDecision):
        raise TypeError("decision must be an OwnerDecision.")
    if proposal is not None and not isinstance(proposal, AssistantProposal):
        raise TypeError("proposal must be an AssistantProposal.")
    if adoption is not None and not isinstance(adoption, ProposalAdoption):
        raise TypeError("adoption must be a ProposalAdoption.")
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
        if not valid_source_title(proposal.source_title):
            raise ValueError("Assistant proposals require a valid source title under sources/.")
        if not isinstance(proposal.source_at, str) or not AT_RE.fullmatch(proposal.source_at):
            raise ValueError("Assistant proposals require a message anchor like m1.")
        text = proposal.text
    else:
        role = ROLE_ADOPTION
        if not isinstance(adoption.proposal_id, str) or not LINE_ID_RE.fullmatch(adoption.proposal_id):
            raise ValueError("Adoption requires a 12-hex proposal line ID.")
        text = None

    real_binary, real_root, launch = pin_launch(binary, root)
    proposal_record = None
    source_evidence = None
    expected_checksum = None

    with replay.Client(real_binary, real_root, list(pinned_chain)) as client:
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
            source_evidence = read_source_strict(
                client,
                target_vault,
                entry["source_title"],
                entry["source_at"],
                proposed_by=entry["proposed_by"],
                text=entry["text"],
            )
            proposal_record = ProposalRecord(
                vault=target_vault,
                note=note,
                title=title,
                line=entry["line"],
                line_id=entry["line_id"],
                text=entry["text"],
                author=entry["author"],
                source_title=entry["source_title"],
                source_at=entry["source_at"],
                written=entry["written"],
                date=entry["date"],
            )
            text = proposal_record.text
            if len(f"{text} [[{title}#^{proposal_record.line_id}]]") > 2000:
                raise ValueError("Adopted decision text with proposal pointer exceeds 2000 characters.")
            expected_checksum = note_data["checksum"]
        else:
            if role == ROLE_PROPOSAL:
                source_evidence = read_source_strict(
                    client,
                    target_vault,
                    proposal.source_title,
                    proposal.source_at,
                    proposed_by=proposal.proposed_by,
                    text=proposal.text,
                )
            if note_data is not None:
                edges = read_links_strict(client, target_vault, note)
                title_ok, entries = classify_note(note_data, edges, expected_title=title)
                if not note_allows_append(title_ok, entries):
                    return f"Review the existing note at {target_vault} / {note}."
                if role == ROLE_PROPOSAL:
                    for existing_entry in entries:
                        if (existing_entry["text"] == text
                                and existing_entry["source_title"] == proposal.source_title
                                and existing_entry["source_at"] == proposal.source_at):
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
        source=source_evidence,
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
        real_binary, real_root, _ = pin_launch(binary, root)
        with replay.Client(real_binary, real_root, list(pinned_chain)) as client:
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
            checked = {}

            def source_supports(*cited):
                if cited not in checked:
                    try:
                        read_source_strict(
                            client, target_vault, cited[0], cited[1], proposed_by=cited[2], text=cited[3]
                        )
                        checked[cited] = True
                    except Unsupported:
                        checked[cited] = False
                return checked[cited]

            title_ok, entries = classify_note(
                note_data, edges, expected_title=title, source_supports=source_supports
            )
    except (replay.Stop, replay.Incomplete, RuntimeError, KeyError, TypeError, ValueError, AttributeError):
        return unavailable("read unavailable")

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


def _seed_proposal_source(binary, root, *, vault=VAULT, path=PROPOSAL_SOURCE_PATH, content=PROPOSAL_SOURCE_TEXT):
    dest = Path(root) / "vaults" / vault / path
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(content, encoding="utf-8")
    subprocess.run([binary, "sync", "--root", root], check=True, capture_output=True)


def _init_disposable_root(binary, root, *, with_bob=False, with_proposal_source=False):
    subprocess.run(
        [binary, "init", "--root", root, "--name", "alice", "--no-clients"],
        check=True,
        capture_output=True,
    )
    if with_bob:
        with (Path(root) / "exograph.toml").open("a", encoding="utf-8") as f:
            f.write('\n[people.bob]\n\n[agents.bob-codex]\nowner = "person:bob"\n')
    if with_proposal_source:
        _seed_proposal_source(binary, root)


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
    wednesday = "The Juniper rollback rehearsal is on Wednesday"

    def validate_preview(prompt, *, role, text, pid=None, departed_from=None):
        needles = [
            f"  {text}",
            "  Destination: person/alice / decisions/juniper/rollback-rehearsal.md",
        ]
        if role == ROLE_DIRECT:
            needles.extend([
                "Save this direct user decision?",
                "  Role: direct user choice (records a human decision)",
                "  Attribution: chosen by person:alice; recorded by person:alice > agent:codex",
                "  Category: decision",
                f"  Source: unsourced ({DIRECT_SOURCE})",
                "  Uncertainty: stated",
            ])
            if departed_from is not None:
                needles.append(f"editing cancelled adoption of proposal #^{departed_from}")
        elif role == ROLE_PROPOSAL:
            needles.extend([
                "Save this assistant proposal (NOT a decision)?",
                "  Role: assistant proposal (records an unapproved suggestion; not a human decision)",
                "  Attribution: proposed by agent:codex; recorded by person:alice > agent:codex (not chosen by person:alice)",
                "  Category: proposal",
                "  Source: sources/juniper-handoff.md @m1",
                "  Uncertainty: hunch",
            ])
        elif role == ROLE_ADOPTION:
            needles.extend([
                "Adopt this assistant proposal as your decision?",
                f"  Role: explicit adoption (records a human decision; preserves original proposal #^{pid} as a proposal)",
                f"  Original proposal: proposed by agent:codex (hunch, src:[[{PROPOSAL_SOURCE_TITLE}]] @m1)",
                "  Proposal source: sources/juniper-handoff.md @m1",
                "  Attribution: adopted by person:alice; recorded by person:alice > agent:codex",
                "  Category: decision",
                f"  Source: unsourced ({ADOPTION_SOURCE})",
                "  Uncertainty: stated",
            ])
        for needle in needles:
            if needle not in prompt:
                raise RuntimeError(f"Preview missing required disclosure {needle!r}:\n{prompt}")

    def confirm_direct(text, *, departed_from=None):
        def _reply(prompt):
            validate_preview(prompt, role=ROLE_DIRECT, text=text, departed_from=departed_from)
            return _confirm_code(prompt, "save")

        return _reply

    def confirm_proposal(text):
        def _reply(prompt):
            validate_preview(prompt, role=ROLE_PROPOSAL, text=text)
            return _confirm_code(prompt, "propose")

        return _reply

    def confirm_adoption(text, pid):
        def _reply(prompt):
            validate_preview(prompt, role=ROLE_ADOPTION, text=text, pid=pid)
            return _confirm_code(prompt, "adopt")

        return _reply

    def scripted(*replies):
        it = iter(replies)

        def ask(prompt):
            reply = next(it)
            return reply(prompt) if callable(reply) else reply

        return ask

    def summarize(seen):
        entries = seen["entries"]
        return {
            "status": seen["status"],
            "roles": None if entries is None else [e["role"] for e in entries],
            "texts": None if entries is None else [e["text"] for e in entries],
            "decisions": seen["decisions"],
            "proposals": seen["assistant_proposals"],
        }

    # 1. Direct user selection
    with tempfile.TemporaryDirectory() as tmp:
        root = str(Path(tmp) / "direct")
        _init_disposable_root(binary, root)
        counts = Counter()
        offer(
            binary, root, counts,
            decision=REHEARSAL, enabled_project="juniper", handoff=True,
            ask=scripted(confirm_direct(REHEARSAL.text)),
        )
        seen = inspect_topic(binary, root, "juniper", "rollback-rehearsal")
        results["direct_selection"] = summarize(seen)

    # 2. Ambiguous acknowledgement ("I saw this") on an assistant proposal
    with tempfile.TemporaryDirectory() as tmp:
        root = str(Path(tmp) / "ack")
        _init_disposable_root(binary, root, with_proposal_source=True)
        counts = Counter()

        def ack_proposal(prompt):
            validate_preview(prompt, role=ROLE_PROPOSAL, text=PROPOSAL.text)
            return "I saw this"

        offer(
            binary, root, counts,
            proposal=PROPOSAL, enabled_project="juniper", handoff=True,
            ask=scripted(ack_proposal),
        )
        results["i_saw_this_proposal"] = summarize(
            inspect_topic(binary, root, "juniper", "rollback-rehearsal")
        )

    # 3. Saved proposal, then "I saw this" at adoption prompt
    with tempfile.TemporaryDirectory() as tmp:
        root = str(Path(tmp) / "proposal_then_ack")
        _init_disposable_root(binary, root, with_proposal_source=True)
        counts = Counter()
        offer(
            binary, root, counts,
            proposal=PROPOSAL, enabled_project="juniper", handoff=True,
            ask=scripted(confirm_proposal(PROPOSAL.text)),
        )
        pid = inspect_topic(binary, root, "juniper", "rollback-rehearsal")["entries"][0]["line_id"]

        def ack_adoption(prompt):
            validate_preview(prompt, role=ROLE_ADOPTION, text=PROPOSAL.text, pid=pid)
            return "I saw this"

        offer(
            binary, root, counts,
            adoption=ProposalAdoption("juniper", "rollback-rehearsal", pid),
            enabled_project="juniper", handoff=True,
            ask=scripted(ack_adoption),
        )
        results["i_saw_this_adoption"] = summarize(
            inspect_topic(binary, root, "juniper", "rollback-rehearsal")
        )

    # 4. Saved proposal, then explicit subsequent adoption + index rebuild check
    with tempfile.TemporaryDirectory() as tmp:
        root = str(Path(tmp) / "adopt")
        _init_disposable_root(binary, root, with_proposal_source=True)
        counts = Counter()
        offer(
            binary, root, counts,
            proposal=PROPOSAL, enabled_project="juniper", handoff=True,
            ask=scripted(confirm_proposal(PROPOSAL.text)),
        )
        pid = inspect_topic(binary, root, "juniper", "rollback-rehearsal")["entries"][0]["line_id"]
        offer(
            binary, root, counts,
            adoption=ProposalAdoption("juniper", "rollback-rehearsal", pid),
            enabled_project="juniper", handoff=True,
            ask=scripted(confirm_adoption(PROPOSAL.text, pid)),
        )
        before_rebuild = inspect_topic(binary, root, "juniper", "rollback-rehearsal")
        _rebuild_index(binary, root)
        after_rebuild = inspect_topic(binary, root, "juniper", "rollback-rehearsal")
        orig = after_rebuild["entries"][0]
        adopted = after_rebuild["entries"][1]
        if (orig["unsourced"] is not None or orig["source_title"] != PROPOSAL_SOURCE_TITLE
                or orig["source_at"] != PROPOSAL_SOURCE_AT or adopted["adopted_from"] != pid):
            raise RuntimeError("Replay check failed: adopted proposal provenance or linkage drifted.")
        row = summarize(after_rebuild)
        row["rebuild_identical"] = before_rebuild == after_rebuild
        results["explicit_adoption"] = row

    # 5a. Edit after proposal preview (unsupported by m1 -> rejected, 0 proposals, 0 decisions)
    with tempfile.TemporaryDirectory() as tmp:
        root = str(Path(tmp) / "edit_proposal")
        _init_disposable_root(binary, root, with_proposal_source=True)
        counts = Counter()

        def edit_proposal(prompt):
            validate_preview(prompt, role=ROLE_PROPOSAL, text=PROPOSAL.text)
            return "edit"

        offer(
            binary, root, counts,
            proposal=PROPOSAL, enabled_project="juniper", handoff=True,
            ask=scripted(edit_proposal, wednesday),
        )
        results["edit_after_proposal_preview"] = summarize(
            inspect_topic(binary, root, "juniper", "rollback-rehearsal")
        )

    # 5b. Edit after adoption preview (stale adopt code rejected -> 0 decisions)
    with tempfile.TemporaryDirectory() as tmp:
        root = str(Path(tmp) / "edit_adoption_stale")
        _init_disposable_root(binary, root, with_proposal_source=True)
        counts = Counter()
        offer(
            binary, root, counts,
            proposal=PROPOSAL, enabled_project="juniper", handoff=True,
            ask=scripted(confirm_proposal(PROPOSAL.text)),
        )
        pid = inspect_topic(binary, root, "juniper", "rollback-rehearsal")["entries"][0]["line_id"]
        first_code = []

        def take_edit(prompt):
            validate_preview(prompt, role=ROLE_ADOPTION, text=PROPOSAL.text, pid=pid)
            first_code.append(_confirm_code(prompt, "adopt"))
            return "edit"

        def reply_stale(prompt):
            validate_preview(prompt, role=ROLE_DIRECT, text=wednesday, departed_from=pid)
            return first_code[0]

        offer(
            binary, root, counts,
            adoption=ProposalAdoption("juniper", "rollback-rehearsal", pid),
            enabled_project="juniper", handoff=True,
            ask=scripted(take_edit, wednesday, reply_stale),
        )
        results["edit_after_adoption_stale_code"] = summarize(
            inspect_topic(binary, root, "juniper", "rollback-rehearsal")
        )

    # 5c. Edit after adoption preview, explicitly confirmed as direct choice (not adoption)
    with tempfile.TemporaryDirectory() as tmp:
        root = str(Path(tmp) / "edit_adoption_direct")
        _init_disposable_root(binary, root, with_proposal_source=True)
        counts = Counter()
        offer(
            binary, root, counts,
            proposal=PROPOSAL, enabled_project="juniper", handoff=True,
            ask=scripted(confirm_proposal(PROPOSAL.text)),
        )
        pid = inspect_topic(binary, root, "juniper", "rollback-rehearsal")["entries"][0]["line_id"]

        def start_edit_adopt(prompt):
            validate_preview(prompt, role=ROLE_ADOPTION, text=PROPOSAL.text, pid=pid)
            return "edit"

        offer(
            binary, root, counts,
            adoption=ProposalAdoption("juniper", "rollback-rehearsal", pid),
            enabled_project="juniper", handoff=True,
            ask=scripted(start_edit_adopt, wednesday, confirm_direct(wednesday, departed_from=pid)),
        )
        seen = inspect_topic(binary, root, "juniper", "rollback-rehearsal")
        row = summarize(seen)
        row["direct_choices"] = seen["direct_choices"]
        row["adopted_proposals"] = seen["adopted_proposals"]
        results["edit_after_adoption_direct_choice"] = row

    # 6. Access boundary (verify Alice wrote & read back before testing Bob) vs missing
    with tempfile.TemporaryDirectory() as tmp:
        root = str(Path(tmp) / "boundary")
        _init_disposable_root(binary, root, with_bob=True)
        counts = Counter()
        offer(
            binary, root, counts,
            decision=REHEARSAL, enabled_project="juniper", handoff=True,
            ask=scripted(confirm_direct(REHEARSAL.text)),
        )
        alice_view = inspect_topic(binary, root, "juniper", "rollback-rehearsal")
        if (counts["saved"] != 1 or alice_view["status"] != "recorded"
                or alice_view["decisions"] != 1
                or [e["text"] for e in alice_view["entries"]] != [REHEARSAL.text]):
            raise RuntimeError(f"Replay check failed: Alice private fixture not established: {alice_view!r}")
        bob_view = inspect_topic(
            binary, root, "juniper", "rollback-rehearsal",
            chain=["person:bob", "agent:bob-codex"], vault="person/alice",
        )
        if REHEARSAL.text in json.dumps(bob_view) or "Tuesday" in json.dumps(bob_view):
            raise RuntimeError("Replay check failed: private note text leaked across access boundary.")
        bob_missing = inspect_topic(
            binary, root, "juniper", "rollback-rehearsal",
            chain=["person:bob", "agent:bob-codex"], vault="person/bob",
        )
        results["access_boundary_other_user"] = summarize(bob_view)
        results["missing_own_vault"] = summarize(bob_missing)

    expected = {
        "direct_selection": ("recorded", [ROLE_DIRECT], [REHEARSAL.text], 1, 0),
        "i_saw_this_proposal": ("missing", [], [], 0, 0),
        "i_saw_this_adoption": ("recorded", [ROLE_PROPOSAL], [PROPOSAL.text], 0, 1),
        "explicit_adoption": ("recorded", [ROLE_PROPOSAL, ROLE_ADOPTION], [PROPOSAL.text, PROPOSAL.text], 1, 1),
        "edit_after_proposal_preview": ("missing", [], [], 0, 0),
        "edit_after_adoption_stale_code": ("recorded", [ROLE_PROPOSAL], [PROPOSAL.text], 0, 1),
        "edit_after_adoption_direct_choice": ("recorded", [ROLE_PROPOSAL, ROLE_DIRECT], [PROPOSAL.text, wednesday], 1, 1),
        "access_boundary_other_user": ("unavailable", None, None, None, None),
        "missing_own_vault": ("missing", [], [], 0, 0),
    }
    for name, (status, roles, texts, decisions, proposals) in expected.items():
        got = results[name]
        if (got["status"], got["roles"], got["texts"], got["decisions"], got["proposals"]) != (
            status, roles, texts, decisions, proposals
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
        binary = find_binary(args.binary)
        summary = run_replay(binary)
        if args.json:
            print(json.dumps(summary, indent=2, sort_keys=True))
        else:
            for name, row in summary.items():
                print(
                    f"{name}: status={row['status']} roles={row['roles']} "
                    f"decisions={row['decisions']} proposals={row['proposals']}"
                )
        return

    if REHEARSAL.project != args.enable:
        print("Juniper prompts are off.")
        return
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        sys.exit("Review needs an interactive terminal.")
    binary = find_binary(args.binary)
    counts = Counter()
    print("Simulated Juniper handoff. This temporary memory disappears on exit.")
    with tempfile.TemporaryDirectory() as tmp:
        root = str(Path(tmp) / "memory")
        if args.mode == "proposal":
            print(
                "Seeding one synthetic handoff source note in this disposable memory "
                "(excluded from the interactive prompt counters below)."
            )
        elif args.mode == "adopt":
            print(
                "Seeding one synthetic handoff source note and assistant proposal in this disposable "
                "memory (excluded from the interactive prompt counters below)."
            )
        _init_disposable_root(binary, root, with_proposal_source=(args.mode != "direct"))
        try:
            if args.mode == "direct":
                print(offer(binary, root, counts, decision=REHEARSAL, enabled_project=args.enable, handoff=True))
            elif args.mode == "proposal":
                print(offer(binary, root, counts, proposal=PROPOSAL, enabled_project=args.enable, handoff=True))
            else:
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
