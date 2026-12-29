#!/usr/bin/env python3
"""Compare two restored branches against an explicit common snapshot.

Uses only Exograph's offline CLI (`sync --no-fetch` and one-shot `call`
for `status`, `read`, and `links`) on read-only staged copies inside a
private temporary directory. Never modifies `--base`, `--left`, or `--right`,
never opens vaults outside the caller's read reach, and never recommends
applying an endorsement to a different revision.

See BRANCH_COMPARE.md for workflow usage, output schema, and exit codes.
"""

import argparse
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile

SCHEMA_VERSION = 1
REVIEW_RELATIONS = frozenset(("endorses", "supersedes", "contradicts"))
INTERRUPTS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
MAX_READ_PAGES = 20
MAX_LINK_PAGES = 100
MAX_NOTE_BYTES = 8 * 1024 * 1024
SUBPROCESS_TIMEOUT = 120
WRITE_ID_RE = re.compile(r"[a-f0-9]{12}\.[1-9][0-9]*")
AUTHOR_ID_RE = re.compile(r"[a-f0-9]{8}")
PERSON_RE = re.compile(r"person:[a-z0-9][A-Za-z0-9-]*")
VAULT_RE = re.compile(r"org|(team|person|agent)/[a-z0-9][A-Za-z0-9-]*")
CHECKSUM_RE = re.compile(r"sha256:[a-f0-9]{64}")


class WithheldError(Exception):
    """Structured reason to withhold comparison conclusions."""

    def __init__(self, reason: str, detail: str = "", incomplete: list[dict] | None = None):
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail
        self.incomplete = incomplete or []


def require(condition: bool, reason: str = "invalid_input", detail: str = "") -> None:
    if not condition:
        raise WithheldError(reason, detail)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def unique_fields(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise WithheldError("invalid_input", "duplicate JSON key in tool response")
    return result


def validate_relative_path(name: str) -> None:
    require(isinstance(name, str) and bool(name), "invalid_input", "empty relative path")
    require("\\" not in name and "\0" not in name, "invalid_input", "invalid path characters")
    require(all(part not in ("", ".", "..") for part in name.split("/")),
            "invalid_input", "non-canonical relative path")


def checked_path(path: Path, *, allow_missing: bool = False, reason: str = "invalid_input") -> Path:
    """Reject aliases or traversal before following any component."""
    try:
        raw = path.absolute()
    except OSError as exc:
        raise WithheldError(reason, "cannot resolve path") from exc
    require(".." not in raw.parts and raw.anchor == "/", reason, "non-canonical path")
    for component in reversed(raw.parents):
        try:
            mode = component.lstat().st_mode
        except OSError as exc:
            if allow_missing:
                raise WithheldError(reason, "path component missing") from exc
            raise WithheldError(reason, "cannot inspect path parent") from exc
        require(stat.S_ISDIR(mode), reason, "symlink or non-directory in path")
    try:
        mode = raw.lstat().st_mode
    except FileNotFoundError:
        if allow_missing:
            raise WithheldError(reason, "path does not exist")
        raise WithheldError(reason, "path does not exist")
    except OSError as exc:
        raise WithheldError(reason, "cannot stat path") from exc
    require(not stat.S_ISLNK(mode), reason, "symlink input rejected")
    return raw


def is_regular_unique(info: os.stat_result) -> bool:
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def stage_tree(source: Path, dest: Path, device: int) -> None:
    """Copy plain directories and unlinked regular files from one device only."""
    try:
        info = source.lstat()
    except OSError as exc:
        raise WithheldError("invalid_input", "cannot inspect staged path") from exc
    require(info.st_dev == device, "invalid_input", "cross-device path rejected")
    if stat.S_ISDIR(info.st_mode):
        require(source.name != "worktrees" or source.parent.name != ".git",
                "invalid_input", "linked git worktrees rejected")
        dest.mkdir(mode=0o700)
        for child in sorted(source.iterdir(), key=lambda p: p.name):
            stage_tree(child, dest / child.name, device)
    else:
        require(is_regular_unique(info), "invalid_input", "symlink, hardlink, or special file rejected")
        require(source.name != ".git", "invalid_input", "gitdir file rejected")
        if source.parent.name == ".git" or source.parent.name.endswith(".git"):
            require(source.name not in {"commondir", "config.worktree"},
                    "invalid_input", "external git indirection rejected")
        if source.parent.parts[-2:] == ("objects", "info"):
            require(source.name not in {"alternates", "http-alternates"},
                    "invalid_input", "git object alternates rejected")
        shutil.copyfile(source, dest)


def stage_regular_file(source: Path, dest: Path, device: int, reason: str = "invalid_input") -> None:
    try:
        info = source.lstat()
    except OSError as exc:
        raise WithheldError(reason, "missing required file") from exc
    require(info.st_dev == device and is_regular_unique(info),
            reason, "required file is not a plain unlinked file")
    shutil.copyfile(source, dest)


def check_non_overlapping(paths: list[Path]) -> None:
    for i, first in enumerate(paths):
        for second in paths[i + 1:]:
            require(first != second and first not in second.parents and second not in first.parents,
                    "invalid_input", "overlapping input paths rejected")


def recorded_author(author: object) -> dict | None:
    """Validate a complete schema-2 recorded author object."""
    if not isinstance(author, dict) or author.get("origin") != "record" or author.get("cut"):
        return None
    for field_name in ("model", "harness"):
        trust = field_name + "_trust"
        if field_name in author or trust in author:
            if (not isinstance(author.get(field_name), str)
                    or author.get(trust) not in ("configured", "client-reported")):
                return None
    chain = author.get("chain")
    owners = author.get("owners")
    record_id = author.get("id")
    if (isinstance(chain, list) and chain and chain[-1] == author.get("actor")
            and all(isinstance(name, str) and name for name in chain)
            and isinstance(owners, dict)
            and all(isinstance(owner, str) and owner for owner in owners.values())
            and all(name in owners for name in chain if name.startswith("agent:"))
            and author.get("kind") in ("human", "ai", "mixed", "unknown")
            and author.get("identity_trust") in ("local", "credential")
            and isinstance(record_id, str) and bool(AUTHOR_ID_RE.fullmatch(record_id))):
        return author
    return None


def canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


@dataclass
class Observation:
    role: str
    vault: str
    note: str
    note_checksum: str
    line: int
    line_id: str
    raw_line: str
    body: str
    category: str
    provenance: str | None
    write_id: str | None
    author: dict | None
    author_raw: object
    written: str | None = None
    date: str | None = None
    valid: dict | None = None
    sources: list[dict] = field(default_factory=list)
    unsourced: str | None = None
    pointers: list[dict] = field(default_factory=list)
    anchors: list[dict] = field(default_factory=list)
    superseded_by: list[dict] = field(default_factory=list)
    evidence: list[dict] = field(default_factory=list)
    batch_index: int = 0

    def has_complete_lineage(self) -> bool:
        return self.write_id is not None and self.author is not None

    def to_dict(self) -> dict:
        data: dict[str, object] = {
            "vault": self.vault,
            "note": self.note,
            "line": self.line,
            "line_id": self.line_id,
            "note_checksum": self.note_checksum,
            "category": self.category,
            "provenance": self.provenance,
            "text": self.raw_line,
            "write_id": self.write_id,
            "author": self.author,
            "sources": self.sources,
            "pointers": self.pointers,
            "anchors": self.anchors,
            "superseded_by": self.superseded_by,
            "evidence": self.evidence,
            "evidence_count": len(self.evidence),
            "evidence_visibility": "scoped_to_reader",
        }
        if self.written is not None:
            data["written"] = self.written
        if self.date is not None:
            data["date"] = self.date
        if self.valid is not None:
            data["valid"] = self.valid
        if self.unsourced is not None:
            data["unsourced"] = self.unsourced
        unresolved = [p for p in self.pointers if not p.get("resolved")]
        if unresolved:
            data["unresolved_pointers"] = unresolved
        if any(a.get("drift") == "unresolved" for a in self.anchors):
            data["anchor_status"] = "unresolved"
        return data

    def sort_key(self) -> tuple:
        author_id = self.author["id"] if isinstance(self.author, dict) else ""
        return (
            self.vault,
            self.note,
            self.write_id or "",
            self.batch_index,
            self.line_id,
            self.body,
            author_id,
        )


@dataclass
class NoteSnapshot:
    role: str
    vault: str
    note: str
    checksum: str
    text: str
    observations: list[Observation]

    def by_line(self) -> dict[int, Observation]:
        return {obs.line: obs for obs in self.observations}

    def batches_by_write(self) -> dict[str, list[Observation]]:
        grouped: dict[str, list[Observation]] = defaultdict(list)
        for obs in self.observations:
            if obs.write_id is not None:
                grouped[obs.write_id].append(obs)
        return grouped


@dataclass
class RelationEdge:
    relation: str
    from_vault: str
    from_note: str
    from_line: int
    from_line_id: str
    to_vault: str
    to_note: str
    to_line: int
    to_line_id: str


@dataclass
class StagedCopy:
    role: str
    staged_root: Path
    visible_vaults: list[str]
    target_note: NoteSnapshot | None
    incoming_relations: list[RelationEdge]
    related_notes: dict[str, NoteSnapshot | None]


class ExographRunner:
    """Run one-shot Exograph commands in a strictly isolated environment."""

    def __init__(self, binary: Path, scratch: Path, person: str):
        self.binary = binary
        self.scratch = scratch
        self.person = person
        self.empty_bin = scratch / "empty-bin"
        self.empty_bin.mkdir(mode=0o700, exist_ok=True)
        self.env = {
            "HOME": str(scratch),
            "XDG_CONFIG_HOME": str(scratch),
            "TMPDIR": str(scratch),
            "PATH": str(self.empty_bin),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ALLOW_PROTOCOL": "",
        }

    def invoke(self, root: Path, command: str, *args: str) -> tuple[int, dict]:
        try:
            proc = subprocess.run(
                [str(self.binary), command, "--root", str(root), *args],
                cwd=str(self.scratch),
                env=self.env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=SUBPROCESS_TIMEOUT,
            )
        except subprocess.TimeoutExpired as exc:
            raise WithheldError("incomplete_rebuild", "exograph command timed out") from exc
        except OSError as exc:
            raise WithheldError("invalid_input", "failed to execute exograph binary") from exc
        require(proc.returncode in (0, 1), "incomplete_rebuild",
                f"exograph {command} exited with status {proc.returncode}")
        try:
            body = json.loads(proc.stdout, object_pairs_hook=unique_fields)
        except (ValueError, UnicodeDecodeError) as exc:
            raise WithheldError("incomplete_rebuild", "invalid JSON from exograph") from exc
        require(isinstance(body, dict), "incomplete_rebuild", "non-object JSON from exograph")
        return proc.returncode, body

    def call(self, root: Path, tool: str, args: dict) -> tuple[int, dict]:
        code, body = self.invoke(root, "call", "--as", self.person, tool, json.dumps(args))
        require((code == 0) == ("error" not in body), "incomplete_rebuild",
                f"inconsistent exit status for {tool}")
        return code, body

    def probe_access(self, source_root: Path, role: str, target_vault: str) -> list[str]:
        """Read only exograph.toml to determine the caller's read reach."""
        device = source_root.stat().st_dev
        probe_dir = self.scratch / f"probe-{role}"
        probe_dir.mkdir(mode=0o700)
        cfg_reason = "missing_ancestor" if role == "base" else "invalid_input"
        stage_regular_file(source_root / "exograph.toml", probe_dir / "exograph.toml", device, reason=cfg_reason)
        code, status = self.call(probe_dir, "status", {})
        if code != 0:
            err_code = status.get("error", {}).get("code")
            if err_code in ("refused", "not_found", "unauthorized", "forbidden"):
                raise WithheldError("access_denied", f"{role}: caller access refused")
            raise WithheldError("incomplete_rebuild", f"{role}: status probe failed")
        server = status.get("server")
        require(isinstance(server, dict), "incomplete_rebuild", f"{role}: missing server status")
        if server.get("config_error"):
            raise WithheldError("incomplete_rebuild", f"{role}: config_error reported")
        if server.get("chain") != [self.person] or server.get("identity_trust") != "local":
            raise WithheldError("access_denied", f"{role}: identity verification failed")
        vaults = server.get("vaults")
        require(isinstance(vaults, list) and all(isinstance(v, str) for v in vaults),
                "incomplete_rebuild", f"{role}: malformed server.vaults")
        for v in vaults:
            require(bool(VAULT_RE.fullmatch(v)), "incomplete_rebuild", f"{role}: invalid vault name")
        if target_vault not in vaults:
            raise WithheldError("access_denied",
                                "requested vault is outside the caller's authorized read reach")
        return list(vaults)

    def stage_authorized_copy(self, source_root: Path, role: str, visible_vaults: list[str]) -> Path:
        """Stage only exograph.toml, mirrors/, and vaults inside visible_vaults."""
        device = source_root.stat().st_dev
        staged = self.scratch / f"staged-{role}"
        staged.mkdir(mode=0o700)
        stage_regular_file(source_root / "exograph.toml", staged / "exograph.toml", device)

        mirrors_src = source_root / "mirrors"
        try:
            mirrors_info = mirrors_src.lstat()
        except FileNotFoundError:
            mirrors_info = None
        if mirrors_info is not None:
            require(stat.S_ISDIR(mirrors_info.st_mode) and mirrors_info.st_dev == device,
                    "invalid_input", f"{role}: mirrors is not a local directory")
            stage_tree(mirrors_src, staged / "mirrors", device)

        vaults_src = source_root / "vaults"
        try:
            vaults_info = vaults_src.lstat()
        except FileNotFoundError:
            vaults_info = None
        if vaults_info is not None:
            require(stat.S_ISDIR(vaults_info.st_mode) and vaults_info.st_dev == device,
                    "invalid_input", f"{role}: vaults is not a local directory")
            (staged / "vaults").mkdir(mode=0o700)
            for vault_name in sorted(set(visible_vaults)):
                parts = vault_name.split("/")
                src_cur = vaults_src
                dst_cur = staged / "vaults"
                missing = False
                for idx, part in enumerate(parts):
                    src_cur = src_cur / part
                    dst_cur = dst_cur / part
                    try:
                        info = src_cur.lstat()
                    except FileNotFoundError:
                        missing = True
                        break
                    require(stat.S_ISDIR(info.st_mode) and info.st_dev == device,
                            "invalid_input", f"{role}: non-directory vault component")
                    if idx < len(parts) - 1:
                        dst_cur.mkdir(mode=0o700, exist_ok=True)
                if not missing:
                    stage_tree(src_cur, dst_cur, device)
        return staged

    def sync_and_verify(self, staged_root: Path, role: str, expected_vaults: list[str]) -> None:
        code, sync = self.invoke(staged_root, "sync", "--no-fetch")
        repos = sync.get("repos")
        vault_info = sync.get("vault")
        require(isinstance(repos, list) and isinstance(vault_info, dict),
                "incomplete_rebuild", f"{role}: malformed sync output")
        if any(r.get("cloned") is not False or r.get("fetched") is not False for r in repos):
            raise WithheldError("incomplete_rebuild", f"{role}: offline sync attempted network")
        repo_ok = all(not r.get("error") and not r.get("missing_refs") for r in repos)
        skipped = vault_info.get("skipped", {})
        vault_ok = (
            not vault_info.get("error")
            and isinstance(skipped, dict)
            and skipped.get("oversize") == 0
            and skipped.get("unreadable") == 0
        )
        if code != 0 or sync.get("ok") is not True or not repo_ok or not vault_ok:
            raise WithheldError("incomplete_rebuild",
                                f"{role}: offline rebuild reported missing refs, errors, or skipped files")

        st_code, status = self.call(staged_root, "status", {})
        if st_code != 0:
            raise WithheldError("incomplete_rebuild", f"{role}: post-sync status failed")
        server = status.get("server", {})
        if (server.get("config_error")
                or server.get("chain") != [self.person]
                or server.get("identity_trust") != "local"
                or server.get("vaults") != expected_vaults):
            raise WithheldError("incomplete_rebuild", f"{role}: post-sync identity or reach changed")
        vault_st = status.get("vault", {})
        st_skipped = vault_st.get("skipped", {})
        if (vault_st.get("rejected_authors", 0) != 0
                or st_skipped.get("oversize", 0) != 0
                or st_skipped.get("unreadable", 0) != 0):
            raise WithheldError("incomplete_rebuild",
                                f"{role}: rejected authors or skipped vault files detected")

    def read_whole_note(self, staged_root: Path, role: str, vault: str, note: str) -> NoteSnapshot | None:
        """Read a complete note with detailed observation metadata and verify checksum & line IDs."""
        pages_text: list[str] = []
        raw_lines_objs: list[dict] = []
        expected_loc: dict | None = None
        next_span: list[int] | None = None
        total_bytes = 0

        for page_idx in range(MAX_READ_PAGES):
            args: dict[str, object] = {
                "vault": vault,
                "note": note,
                "verbosity": "detailed",
                "max_lines": 2000,
            }
            if next_span is not None:
                args["lines"] = next_span
            code, body = self.call(staged_root, "read", args)
            if code != 0:
                if page_idx == 0 and body.get("error", {}).get("code") == "not_found":
                    return None
                raise WithheldError("incomplete_rebuild", f"{role}: failed reading note")
            if body.get("cut"):
                raise WithheldError("truncated_or_cut", f"{role}: note read response was cut")
            loc = body.get("loc")
            require(isinstance(loc, dict) and set(loc.keys()) == {"vault", "note", "checksum"},
                    "incomplete_rebuild", f"{role}: malformed note loc")
            require(loc["vault"] == vault and loc["note"] == note,
                    "incomplete_rebuild", f"{role}: note loc mismatch")
            require(body.get("vaults") == [vault],
                    "incomplete_rebuild", f"{role}: unexpected vaults scope in read response")
            require(bool(CHECKSUM_RE.fullmatch(loc["checksum"])),
                    "incomplete_rebuild", f"{role}: invalid note checksum")
            if expected_loc is None:
                expected_loc = loc
            else:
                require(loc == expected_loc, "incomplete_rebuild", f"{role}: note changed across pages")
            text = body.get("text")
            require(isinstance(text, str), "incomplete_rebuild", f"{role}: missing note text")
            total_bytes += len(text.encode("utf-8"))
            if total_bytes > MAX_NOTE_BYTES:
                raise WithheldError("truncated_or_cut", f"{role}: note exceeded size limit")
            pages_text.append(text)
            page_lines = body.get("lines", [])
            require(isinstance(page_lines, list), "incomplete_rebuild", f"{role}: malformed lines")
            raw_lines_objs.extend(page_lines)
            if body.get("truncated") is False:
                require("next" not in body, "incomplete_rebuild", f"{role}: unexpected next span")
                break
            require(body.get("truncated") is True, "incomplete_rebuild", f"{role}: invalid truncated flag")
            nxt = body.get("next")
            require(isinstance(nxt, list) and len(nxt) == 2 and all(type(x) is int for x in nxt),
                    "truncated_or_cut", f"{role}: missing or invalid next page span")
            next_span = nxt
        else:
            raise WithheldError("truncated_or_cut", f"{role}: note exceeded pagination limit")

        assert expected_loc is not None
        # Reassemble text; Exograph pages end with newline between contiguous spans when split.
        full_text = "".join(pages_text)
        if "sha256:" + digest(full_text) != expected_loc["checksum"]:
            joined_nl = "\n".join(pages_text)
            if "sha256:" + digest(joined_nl) == expected_loc["checksum"]:
                full_text = joined_nl
            else:
                raise WithheldError("incomplete_rebuild", f"{role}: note text checksum mismatch")

        split_lines = full_text.split("\n")
        observations: list[Observation] = []
        prev_line = 0
        batch_counters: dict[str, int] = defaultdict(int)
        for line_obj in raw_lines_objs:
            require(isinstance(line_obj, dict), "incomplete_rebuild", f"{role}: malformed line entry")
            if line_obj.get("cut"):
                raise WithheldError("truncated_or_cut", f"{role}: observation line was cut")
            at = line_obj.get("loc")
            require(isinstance(at, dict), "incomplete_rebuild", f"{role}: missing line loc")
            span = at.get("lines")
            require(isinstance(span, list) and len(span) == 2
                    and type(span[0]) is int and type(span[1]) is int,
                    "incomplete_rebuild", f"{role}: invalid line span")
            first, last = span
            require(prev_line < first == last <= len(split_lines),
                    "incomplete_rebuild", f"{role}: out-of-order or out-of-range line number")
            prev_line = first
            raw_line = split_lines[first - 1]
            body_text = raw_line.lstrip().removeprefix("- ").rstrip()
            expected_at = dict(expected_loc, lines=[first, first], line_id=digest(body_text)[:12])
            require(bool(body_text) and at == expected_at,
                    "incomplete_rebuild", f"{role}: observation line ID binding mismatch")

            write_raw = line_obj.get("write_id")
            write_id = (write_raw if isinstance(write_raw, str) and WRITE_ID_RE.fullmatch(write_raw)
                        else None)
            author_raw = line_obj.get("author")
            author_val = recorded_author(author_raw)

            b_idx = 0
            if write_id is not None:
                b_idx = batch_counters[write_id]
                batch_counters[write_id] += 1

            observations.append(Observation(
                role=role,
                vault=vault,
                note=note,
                note_checksum=expected_loc["checksum"],
                line=first,
                line_id=at["line_id"],
                raw_line=raw_line,
                body=body_text,
                category=str(line_obj.get("category", "")),
                provenance=line_obj.get("provenance"),
                write_id=write_id,
                author=author_val,
                author_raw=author_raw,
                written=line_obj.get("written"),
                date=line_obj.get("date"),
                valid=line_obj.get("valid"),
                sources=list(line_obj.get("sources", [])),
                unsourced=line_obj.get("unsourced"),
                pointers=list(line_obj.get("pointers", [])),
                anchors=list(line_obj.get("anchors", [])),
                superseded_by=list(line_obj.get("superseded_by", [])),
                batch_index=b_idx,
            ))

        # Attach reader-visible outgoing evidence links for each observation.
        evidence_edges = self.read_links(staged_root, role, vault, note, ["evidence"], "out")
        evidence_by_line: dict[tuple[int, str], list[dict]] = defaultdict(list)
        for edge in evidence_edges:
            if edge.get("kind") != "evidence":
                continue
            src = edge.get("from")
            dst = edge.get("to")
            if not isinstance(src, dict) or not isinstance(dst, dict):
                raise WithheldError("incomplete_rebuild", f"{role}: malformed evidence edge")
            if (src.get("vault") == vault and src.get("note") == note
                    and src.get("checksum") == expected_loc["checksum"]):
                lines_span = src.get("lines")
                if isinstance(lines_span, list) and len(lines_span) == 2 and lines_span[0] == lines_span[1]:
                    evidence_by_line[(lines_span[0], str(src.get("line_id", "")))].append(dst)

        for obs in observations:
            targets = evidence_by_line.get((obs.line, obs.line_id), [])
            obs.evidence = sorted(targets, key=canonical_json)

        return NoteSnapshot(
            role=role,
            vault=vault,
            note=note,
            checksum=expected_loc["checksum"],
            text=full_text,
            observations=observations,
        )

    def read_links(
        self,
        staged_root: Path,
        role: str,
        vault: str,
        note: str,
        kinds: list[str],
        direction: str,
    ) -> list[dict]:
        edges: list[dict] = []
        cursor: str | None = None
        for _ in range(MAX_LINK_PAGES):
            args: dict[str, object] = {
                "vault": vault,
                "note": note,
                "kind": kinds,
                "direction": direction,
            }
            if cursor is not None:
                args["cursor"] = cursor
            code, page = self.call(staged_root, "links", args)
            if code != 0:
                raise WithheldError("incomplete_rebuild", f"{role}: links call failed")
            if page.get("cut"):
                raise WithheldError("truncated_or_cut", f"{role}: links response was cut")
            page_edges = page.get("edges")
            require(isinstance(page_edges, list), "incomplete_rebuild", f"{role}: malformed edges")
            for edge in page_edges:
                if not isinstance(edge, dict) or edge.get("cut"):
                    raise WithheldError("truncated_or_cut", f"{role}: link edge was cut")
                edges.append(edge)
            if page.get("more") is False:
                return edges
            require(page.get("more") is True and isinstance(page.get("cursor"), str),
                    "truncated_or_cut", f"{role}: missing links cursor")
            cursor = page["cursor"]
        raise WithheldError("truncated_or_cut", f"{role}: links exceeded pagination limit")

    def read_incoming_relations(
        self,
        staged_root: Path,
        role: str,
        vault: str,
        note: str,
        visible_vaults: list[str],
    ) -> list[RelationEdge]:
        raw_edges = self.read_links(staged_root, role, vault, note, ["relation"], "in")
        relations: list[RelationEdge] = []
        for edge in raw_edges:
            if edge.get("kind") != "relation":
                continue
            rel_name = edge.get("name")
            if rel_name not in REVIEW_RELATIONS:
                continue
            src = edge.get("from")
            dst = edge.get("to")
            if not isinstance(src, dict) or not isinstance(dst, dict):
                raise WithheldError("incomplete_rebuild", f"{role}: malformed relation edge")
            if dst.get("vault") != vault or dst.get("note") != note:
                continue
            src_vault = src.get("vault")
            src_note = src.get("note")
            require(isinstance(src_vault, str) and src_vault in visible_vaults,
                    "access_denied", f"{role}: relation crosses access boundary")
            require(isinstance(src_note, str), "incomplete_rebuild", f"{role}: invalid relation source")
            validate_relative_path(src_note)
            src_lines = src.get("lines")
            dst_lines = dst.get("lines")
            require(isinstance(src_lines, list) and len(src_lines) == 2 and src_lines[0] == src_lines[1]
                    and isinstance(dst_lines, list) and len(dst_lines) == 2 and dst_lines[0] == dst_lines[1],
                    "incomplete_rebuild", f"{role}: invalid relation line spans")
            relations.append(RelationEdge(
                relation=rel_name,
                from_vault=src_vault,
                from_note=src_note,
                from_line=src_lines[0],
                from_line_id=str(src.get("line_id", "")),
                to_vault=vault,
                to_note=note,
                to_line=dst_lines[0],
                to_line_id=str(dst.get("line_id", "")),
            ))
        return relations


def is_text_prefix(base_text: str, branch_text: str) -> bool:
    if branch_text == base_text:
        return True
    if base_text.endswith("\n"):
        return branch_text.startswith(base_text)
    return branch_text.startswith(base_text + "\n")


def same_observation_identity(a: Observation, b: Observation) -> bool:
    return (
        a.vault == b.vault
        and a.note == b.note
        and a.write_id == b.write_id
        and a.batch_index == b.batch_index
        and a.line_id == b.line_id
        and a.body == b.body
        and a.category == b.category
        and a.provenance == b.provenance
        and a.author == b.author
        and a.evidence == b.evidence
    )


def incomplete_entry(obs: Observation) -> dict:
    missing: list[str] = []
    if obs.write_id is None:
        missing.append("write_id")
    if obs.author is None:
        missing.append("recorded_author")
    return {
        "branch": obs.role,
        "vault": obs.vault,
        "note": obs.note,
        "line": obs.line,
        "line_id": obs.line_id,
        "missing": missing,
    }


def verify_note_ancestor(
    base_note: NoteSnapshot,
    left_note: NoteSnapshot | None,
    right_note: NoteSnapshot | None,
    *,
    require_observations: bool,
) -> None:
    if left_note is None or right_note is None:
        raise WithheldError("unverified_ancestor",
                            f"base note {base_note.note} is missing in one of the branches")
    if require_observations and not base_note.observations:
        raise WithheldError("unverified_ancestor",
                            "common snapshot has no recorded observations to anchor ancestry")
    bad_base = [incomplete_entry(obs) for obs in base_note.observations if not obs.has_complete_lineage()]
    if bad_base:
        raise WithheldError("incomplete_lineage",
                            "common snapshot contains observations with missing write_id or author",
                            incomplete=bad_base)
    for branch_note in (left_note, right_note):
        if not is_text_prefix(base_note.text, branch_note.text):
            raise WithheldError("unverified_ancestor",
                                f"{branch_note.role} does not preserve the common snapshot prefix of {base_note.note}")
        base_batches = base_note.batches_by_write()
        branch_batches = branch_note.batches_by_write()
        branch_by_line = branch_note.by_line()
        for base_obs in base_note.observations:
            match = branch_by_line.get(base_obs.line)
            if match is None:
                raise WithheldError("unverified_ancestor",
                                    f"{branch_note.role} lost a common snapshot observation")
            if not match.has_complete_lineage():
                raise WithheldError("incomplete_lineage",
                                    f"{branch_note.role} lost write_id or author on a common snapshot observation",
                                    incomplete=[incomplete_entry(match)])
            if not same_observation_identity(base_obs, match):
                raise WithheldError("unverified_ancestor",
                                    f"{branch_note.role} diverges from common snapshot observation or evidence")
        for write_id, b_batch in base_batches.items():
            other_batch = branch_batches.get(write_id, [])
            if len(other_batch) != len(b_batch) or any(
                not same_observation_identity(x, y) for x, y in zip(b_batch, other_batch)
            ):
                raise WithheldError("unverified_ancestor",
                                    f"{branch_note.role} alters a common snapshot write batch")


def classify_predecessor_conflict(left_rels: set[str], right_rels: set[str]) -> str | None:
    """Symmetric classification of two-sided new relations on a common predecessor."""
    if not left_rels or not right_rels:
        return None
    if "supersedes" in left_rels and "supersedes" in right_rels:
        return "competing_corrections"
    if ("supersedes" in left_rels and "endorses" in right_rels) or (
        "endorses" in left_rels and "supersedes" in right_rels
    ):
        return "correction_vs_endorsement"
    if ("supersedes" in left_rels and "contradicts" in right_rels) or (
        "contradicts" in left_rels and "supersedes" in right_rels
    ):
        return "correction_vs_contradiction"
    if ("endorses" in left_rels and "contradicts" in right_rels) or (
        "contradicts" in left_rels and "endorses" in right_rels
    ):
        return "endorsement_vs_contradiction"
    if "contradicts" in left_rels and "contradicts" in right_rels:
        return "competing_contradictions"
    return None


def conflict_summary(conflict_kind: str, pred_line_id: str | None) -> str:
    if conflict_kind == "competing_corrections":
        return (f"Both branches supersede common predecessor {pred_line_id}. "
                "Review provenance and evidence before choosing a replacement; "
                "never apply an endorsement of the predecessor or one replacement to another revision.")
    if conflict_kind == "correction_vs_endorsement":
        return (f"One branch supersedes common predecessor {pred_line_id} while the other endorses it. "
                "Never apply an endorsement of the predecessor to the superseding revision; "
                "obtain an explicit endorsement of the chosen revision if retaining the correction.")
    if conflict_kind == "correction_vs_contradiction":
        return (f"One branch supersedes common predecessor {pred_line_id} while the other contradicts it. "
                "Review both branches' provenance and evidence before choosing which revision to retain.")
    if conflict_kind == "endorsement_vs_contradiction":
        return (f"One branch endorses common predecessor {pred_line_id} while the other contradicts it. "
                "Resolve the disagreement explicitly; never carry the endorsement onto a different revision.")
    if conflict_kind == "competing_contradictions":
        return (f"Both branches add distinct contradictions targeting common predecessor {pred_line_id}. "
                "Review both sets of provenance and evidence before deciding next steps.")
    if conflict_kind == "independent_duplicate_write":
        return ("Both branches recorded identical observation text under different write IDs. "
                "Verify whether the duplicate write was an independent retry before deduplicating or retaining.")
    return ("Conflicting attribution or surviving batch contents under a shared write ID or identical body. "
            "Inspect both copies and recover complete write logs before trusting either attribution.")


def check_non_observation_changes(
    base_note: NoteSnapshot | None,
    left_note: NoteSnapshot | None,
    right_note: NoteSnapshot | None,
    note_name: str,
) -> list[dict]:
    """Detect non-observation prose edits appended after the common snapshot."""
    if base_note is None or left_note is None or right_note is None:
        return []
    base_line_count = len(base_note.text.splitlines())

    def suffix_non_obs(snapshot: NoteSnapshot) -> list[tuple[int, str]]:
        obs_lines = {obs.line for obs in snapshot.observations}
        lines = snapshot.text.splitlines()
        extra = []
        for idx in range(base_line_count + 1, len(lines) + 1):
            if idx not in obs_lines and lines[idx - 1].strip():
                extra.append((idx, lines[idx - 1]))
        return extra

    left_extra = suffix_non_obs(left_note)
    right_extra = suffix_non_obs(right_note)
    left_texts = [text for _, text in left_extra]
    right_texts = [text for _, text in right_extra]
    changes: list[dict] = []
    if left_texts != right_texts:
        if left_extra:
            changes.append({
                "branch": "left",
                "vault": base_note.vault,
                "note": note_name,
                "lines": [num for num, _ in left_extra],
                "texts": left_texts,
                "note_checksum": left_note.checksum,
                "guidance": "Non-observation text was added after the common snapshot; review manually.",
            })
        if right_extra:
            changes.append({
                "branch": "right",
                "vault": base_note.vault,
                "note": note_name,
                "lines": [num for num, _ in right_extra],
                "texts": right_texts,
                "note_checksum": right_note.checksum,
                "guidance": "Non-observation text was added after the common snapshot; review manually.",
            })
    elif (not left_extra and left_note.checksum != right_note.checksum
          and [(o.write_id, o.line_id, o.body) for o in left_note.observations]
          == [(o.write_id, o.line_id, o.body) for o in right_note.observations]):
        for branch_name, snap in (("left", left_note), ("right", right_note)):
            if snap.checksum != base_note.checksum:
                changes.append({
                    "branch": branch_name,
                    "vault": base_note.vault,
                    "note": note_name,
                    "lines": [],
                    "texts": [],
                    "note_checksum": snap.checksum,
                    "guidance": "Note bytes changed after the common snapshot without indexed observations; review manually.",
                })
    changes.sort(key=lambda item: (item["vault"], item["note"], item["note_checksum"], item["texts"]))
    return changes


def collect_in_scope_observations(
    copy: StagedCopy,
    target_note_name: str,
) -> tuple[list[Observation], dict[tuple[str, int], list[RelationEdge]]]:
    """Return all observations in the target note plus related-note observations targeting it."""
    assert copy.target_note is not None
    rels_by_source: dict[tuple[str, int], list[RelationEdge]] = defaultdict(list)
    for rel in copy.incoming_relations:
        rels_by_source[(rel.from_note, rel.from_line)].append(rel)

    in_scope: list[Observation] = list(copy.target_note.observations)
    for rel_note_name in sorted(copy.related_notes):
        snap = copy.related_notes[rel_note_name]
        if snap is None:
            continue
        for obs in snap.observations:
            if (rel_note_name, obs.line) in rels_by_source:
                in_scope.append(obs)
    return in_scope, rels_by_source


def analyze(
    base: StagedCopy,
    left: StagedCopy,
    right: StagedCopy,
    reader: str,
    target_vault: str,
    target_note_name: str,
) -> dict:
    # 1. Verify target note exists in all three copies (missing_target_note vs access_denied).
    missing_roles = [c.role for c in (base, left, right) if c.target_note is None]
    if missing_roles:
        raise WithheldError(
            "missing_target_note",
            f"target note not found in: {', '.join(missing_roles)}",
        )
    assert base.target_note is not None and left.target_note is not None and right.target_note is not None

    # 2. Verify common ancestor for target note and any related note that existed in base.
    verify_note_ancestor(base.target_note, left.target_note, right.target_note, require_observations=True)
    all_related_names = sorted(set(base.related_notes) | set(left.related_notes) | set(right.related_notes))
    for rname in all_related_names:
        b_rel = base.related_notes.get(rname)
        if b_rel is not None:
            had_base_rel = any(rel.from_note == rname for rel in base.incoming_relations)
            verify_note_ancestor(
                b_rel,
                left.related_notes.get(rname),
                right.related_notes.get(rname),
                require_observations=had_base_rel,
            )

    # 3. Collect in-scope observations and verify complete write lineage on left and right.
    base_obs, base_rels_by_src = collect_in_scope_observations(base, target_note_name)
    left_obs, left_rels_by_src = collect_in_scope_observations(left, target_note_name)
    right_obs, right_rels_by_src = collect_in_scope_observations(right, target_note_name)

    incomplete: list[dict] = []
    for obs in left_obs + right_obs:
        if not obs.has_complete_lineage():
            incomplete.append(incomplete_entry(obs))
    if incomplete:
        incomplete.sort(key=lambda item: (item["vault"], item["note"], item["line"], item["line_id"], item["branch"]))
        raise WithheldError(
            "incomplete_lineage",
            "one or more in-scope observations lack a valid write_id or recorded author",
            incomplete=incomplete,
        )

    # Full-note batches per (note, write_id) so partial batches in related notes are also caught.
    def all_batches(copy: StagedCopy) -> dict[str, list[Observation]]:
        grouped: dict[str, list[Observation]] = defaultdict(list)
        assert copy.target_note is not None
        for snap in [copy.target_note, *[s for s in copy.related_notes.values() if s is not None]]:
            for obs in snap.observations:
                if obs.write_id is not None:
                    grouped[obs.write_id].append(obs)
        return grouped

    base_all_batches = all_batches(base)
    left_all_batches = all_batches(left)
    right_all_batches = all_batches(right)

    base_obs_by_key: dict[tuple[str, str, str, int], Observation] = {
        (o.vault, o.note, o.write_id, o.batch_index): o for o in base_obs if o.write_id is not None
    }
    left_obs_by_key: dict[tuple[str, str, str, int], Observation] = {
        (o.vault, o.note, o.write_id, o.batch_index): o for o in left_obs if o.write_id is not None
    }
    right_obs_by_key: dict[tuple[str, str, str, int], Observation] = {
        (o.vault, o.note, o.write_id, o.batch_index): o for o in right_obs if o.write_id is not None
    }

    # Check every in-scope write_id across left and right.
    in_scope_write_ids = sorted({o.write_id for o in left_obs + right_obs if o.write_id is not None})
    shared_keys: set[tuple[str, str, str, int]] = set()
    shared_occurrences: list[dict] = []
    shared_by_key: dict[tuple[str, str, str, int], dict] = {}
    conflicts: list[dict] = []
    conflicted_branch_obs: set[tuple[str, str, str, int]] = set()  # (branch, vault, note, line)

    for wid in in_scope_write_ids:
        in_base = wid in base_all_batches
        l_full = left_all_batches.get(wid, [])
        r_full = right_all_batches.get(wid, [])

        if in_base:
            # Ancestor verification already checked base batches in both branches.
            for key, b_o in sorted(base_obs_by_key.items()):
                if key[2] != wid:
                    continue
                l_o = left_obs_by_key.get(key)
                r_o = right_obs_by_key.get(key)
                if l_o is None or r_o is None:
                    raise WithheldError("unverified_ancestor", "common snapshot observation missing in branch")
                shared_keys.add(key)
                entry = build_shared_entry("common_snapshot", b_o, l_o, r_o)
                shared_occurrences.append(entry)
                shared_by_key[key] = entry
            continue

        if l_full and r_full:
            # Post-base write_id present in both branches: check full batch consistency.
            consistent = (
                len(l_full) == len(r_full)
                and all(same_observation_identity(x, y) for x, y in zip(l_full, r_full))
            )
            if consistent:
                for l_o, r_o in zip(l_full, r_full):
                    key = (l_o.vault, l_o.note, wid, l_o.batch_index)
                    if key in left_obs_by_key or key in right_obs_by_key:
                        shared_keys.add(key)
                        entry = build_shared_entry("post_base_shared_write", None, l_o, r_o)
                        shared_occurrences.append(entry)
                        shared_by_key[key] = entry
            else:
                l_in = [o for o in left_obs if o.write_id == wid]
                r_in = [o for o in right_obs if o.write_id == wid]
                batch_sig = {
                    "left": (len(l_full), tuple(x.body for x in l_full)),
                    "right": (len(r_full), tuple(x.body for x in r_full)),
                }
                entries = []
                for o in l_in + r_in:
                    conflicted_branch_obs.add((o.role, o.vault, o.note, o.line))
                    entries.append({
                        "branch": o.role,
                        "relation": None,
                        "occurrence": o.to_dict(),
                    })
                entries.sort(key=lambda e: (
                    e["occurrence"]["vault"],
                    e["occurrence"]["note"],
                    e["occurrence"]["write_id"] or "",
                    e["occurrence"]["line_id"],
                    e["occurrence"]["text"],
                    canonical_json(e["occurrence"].get("author")),
                    canonical_json(e["occurrence"].get("evidence")),
                    batch_sig[e["branch"]],
                    e["occurrence"]["line"],
                ))
                conflicts.append({
                    "conflict_kind": "conflicting_attribution",
                    "predecessor": None,
                    "duplicate_body_across_writes": False,
                    "existing_predecessor_endorsements": [],
                    "entries": entries,
                    "proposed_review": {
                        "decision_required": True,
                        "never_retarget_endorsement": True,
                        "endorsement_targets": [],
                        "summary": conflict_summary("conflicting_attribution", None),
                    },
                })

    shared_occurrences.sort(key=lambda item: (
        item["vault"],
        item["note"],
        0 if item["origin"] == "common_snapshot" else 1,
        item["write_id"],
        item["batch_index"],
        item["line_id"],
    ))

    # Map branch-local (branch, vault, note, line) -> canonical shared_key for target note lines.
    shared_loc_to_key: dict[tuple[str, str, str, int], tuple[str, str, str, int]] = {}
    for key, entry in shared_by_key.items():
        if entry["note"] == target_note_name:
            shared_loc_to_key[("left", entry["vault"], entry["note"], entry["locations"]["left"]["line"])] = key
            shared_loc_to_key[("right", entry["vault"], entry["note"], entry["locations"]["right"]["line"])] = key

    # Track shared endorsements already targeting each shared predecessor.
    shared_endorsements_by_pred: dict[tuple[str, str, str, int], list[dict]] = defaultdict(list)
    for key in sorted(shared_keys):
        l_o = left_obs_by_key.get(key)
        if l_o is None:
            continue
        for rel in left_rels_by_src.get((l_o.note, l_o.line), []):
            if rel.relation != "endorses":
                continue
            pred_key = shared_loc_to_key.get(("left", rel.to_vault, rel.to_note, rel.to_line))
            if pred_key is not None:
                pred_entry = shared_by_key[pred_key]
                shared_endorsements_by_pred[pred_key].append({
                    "origin": shared_by_key[key]["origin"],
                    "endorsement_vault": l_o.vault,
                    "endorsement_note": l_o.note,
                    "endorsement_line_id": l_o.line_id,
                    "endorsement_write_id": l_o.write_id,
                    "author": l_o.author,
                    "endorsed_revision_line_id": pred_entry["line_id"],
                    "endorsed_revision_write_id": pred_entry["write_id"],
                    "applies_only_to_endorsed_revision": True,
                })

    # Identify branch-local post-base observations (not shared and not conflicting_attribution).
    branch_local: list[Observation] = []
    for obs in left_obs + right_obs:
        assert obs.write_id is not None
        key = (obs.vault, obs.note, obs.write_id, obs.batch_index)
        if key in shared_keys:
            continue
        if (obs.role, obs.vault, obs.note, obs.line) in conflicted_branch_obs:
            continue
        branch_local.append(obs)

    # 4. Collect new branch-local relations targeting shared predecessors.
    rels_by_branch = {"left": left_rels_by_src, "right": right_rels_by_src}
    pred_actions: dict[tuple[str, str, str, int], list[tuple[str, str, Observation]]] = defaultdict(list)
    for obs in branch_local:
        for rel in rels_by_branch[obs.role].get((obs.note, obs.line), []):
            pred_key = shared_loc_to_key.get((obs.role, rel.to_vault, rel.to_note, rel.to_line))
            if pred_key is not None:
                pred_actions[pred_key].append((obs.role, rel.relation, obs))

    for pred_key in sorted(pred_actions):
        actions = pred_actions[pred_key]
        left_acts = [a for a in actions if a[0] == "left"]
        right_acts = [a for a in actions if a[0] == "right"]
        left_rel_types = {a[1] for a in left_acts}
        right_rel_types = {a[1] for a in right_acts}
        ckind = classify_predecessor_conflict(left_rel_types, right_rel_types)
        if ckind is None:
            continue

        pred_entry = shared_by_key[pred_key]
        left_bodies = {a[2].body for a in left_acts}
        right_bodies = {a[2].body for a in right_acts}
        dup_body = bool(left_bodies & right_bodies)

        entries = []
        endorsement_targets = list(shared_endorsements_by_pred.get(pred_key, []))
        for branch_name, rel_name, obs in actions:
            conflicted_branch_obs.add((obs.role, obs.vault, obs.note, obs.line))
            entries.append({
                "branch": branch_name,
                "relation": rel_name,
                "occurrence": obs.to_dict(),
            })
            if rel_name == "endorses":
                endorsement_targets.append({
                    "branch": branch_name,
                    "endorsement_vault": obs.vault,
                    "endorsement_note": obs.note,
                    "endorsement_line_id": obs.line_id,
                    "endorsement_write_id": obs.write_id,
                    "author": obs.author,
                    "endorsed_revision_line_id": pred_entry["line_id"],
                    "endorsed_revision_write_id": pred_entry["write_id"],
                    "applies_only_to_endorsed_revision": True,
                })

        entries.sort(key=lambda e: (
            e["occurrence"]["vault"],
            e["occurrence"]["note"],
            e["occurrence"]["write_id"] or "",
            e["occurrence"]["line_id"],
            e["occurrence"]["text"],
            e["relation"] or "",
        ))
        endorsement_targets.sort(key=lambda item: (
            item["endorsement_vault"],
            item["endorsement_note"],
            item["endorsement_write_id"] or "",
            item["endorsement_line_id"],
        ))

        conflicts.append({
            "conflict_kind": ckind,
            "predecessor": {
                "vault": pred_entry["vault"],
                "note": pred_entry["note"],
                "line_id": pred_entry["line_id"],
                "write_id": pred_entry["write_id"],
                "category": pred_entry["category"],
                "provenance": pred_entry["provenance"],
                "text": pred_entry["text"],
                "author": pred_entry["author"],
                "evidence": pred_entry["evidence"],
                "in_common_snapshot": pred_entry["origin"] == "common_snapshot",
            },
            "duplicate_body_across_writes": dup_body,
            "existing_predecessor_endorsements": shared_endorsements_by_pred.get(pred_key, []),
            "entries": entries,
            "proposed_review": {
                "decision_required": True,
                "never_retarget_endorsement": True,
                "endorsement_targets": endorsement_targets,
                "summary": conflict_summary(ckind, pred_entry["line_id"]),
            },
        })

    # 5. Check remaining branch-local observations for duplicate-looking independent writes (#1262).
    remaining_local = [
        obs for obs in branch_local
        if (obs.role, obs.vault, obs.note, obs.line) not in conflicted_branch_obs
    ]
    by_body: dict[tuple[str, str, str], list[Observation]] = defaultdict(list)
    for obs in remaining_local:
        by_body[(obs.vault, obs.note, obs.body)].append(obs)

    for body_key in sorted(by_body):
        group = by_body[body_key]
        sides = {o.role for o in group}
        if sides != {"left", "right"}:
            continue
        authors = {canonical_json(o.author) for o in group}
        ckind = "independent_duplicate_write" if len(authors) == 1 else "conflicting_attribution"
        entries = []
        endorsement_targets = []
        for obs in group:
            conflicted_branch_obs.add((obs.role, obs.vault, obs.note, obs.line))
            obs_rels = rels_by_branch[obs.role].get((obs.note, obs.line), [])
            rel_name = obs_rels[0].relation if len(obs_rels) == 1 else None
            entries.append({
                "branch": obs.role,
                "relation": rel_name,
                "occurrence": obs.to_dict(),
            })
            for rel in obs_rels:
                if rel.relation == "endorses":
                    endorsement_targets.append({
                        "branch": obs.role,
                        "endorsement_vault": obs.vault,
                        "endorsement_note": obs.note,
                        "endorsement_line_id": obs.line_id,
                        "endorsement_write_id": obs.write_id,
                        "author": obs.author,
                        "endorsed_revision_line_id": rel.to_line_id,
                        "applies_only_to_endorsed_revision": True,
                    })
        entries.sort(key=lambda e: (
            e["occurrence"]["vault"],
            e["occurrence"]["note"],
            e["occurrence"]["write_id"] or "",
            e["occurrence"]["line_id"],
            e["occurrence"]["text"],
            e["relation"] or "",
        ))
        endorsement_targets.sort(key=lambda item: (
            item["endorsement_vault"],
            item["endorsement_note"],
            item["endorsement_write_id"] or "",
            item["endorsement_line_id"],
        ))
        conflicts.append({
            "conflict_kind": ckind,
            "predecessor": None,
            "duplicate_body_across_writes": True,
            "existing_predecessor_endorsements": [],
            "entries": entries,
            "proposed_review": {
                "decision_required": True,
                "never_retarget_endorsement": True,
                "endorsement_targets": endorsement_targets,
                "summary": conflict_summary(ckind, None),
            },
        })

    # Canonical ordering for conflicts (branch-agnostic for stability under input reversal).
    conflicts.sort(key=lambda c: (
        c["conflict_kind"],
        c["predecessor"]["line_id"] if c["predecessor"] else "",
        c["predecessor"]["write_id"] if c["predecessor"] else "",
        tuple(
            (
                e["occurrence"]["vault"],
                e["occurrence"]["note"],
                e["occurrence"]["write_id"] or "",
                e["occurrence"]["line_id"],
            )
            for e in c["entries"]
        ),
    ))

    # 6. Remaining branch-local observations are one-sided changes.
    target_by_branch_line = {
        "left": left.target_note.by_line(),
        "right": right.target_note.by_line(),
    }
    one_sided_changes: list[dict] = []
    for obs in branch_local:
        if (obs.role, obs.vault, obs.note, obs.line) in conflicted_branch_obs:
            continue
        obs_rels = rels_by_branch[obs.role].get((obs.note, obs.line), [])
        rel_names = {r.relation for r in obs_rels}
        if "supersedes" in rel_names or obs.category == "supersedes":
            change_kind = "correction"
        elif "endorses" in rel_names or obs.category == "endorsed":
            change_kind = "endorsement"
        elif "contradicts" in rel_names or obs.category == "contradiction":
            change_kind = "contradiction"
        else:
            change_kind = "addition"

        target_preds: list[dict] = []
        existing_endorsements: list[dict] = []
        for rel in obs_rels:
            target_obs = target_by_branch_line[obs.role].get(rel.to_line)
            pred_key = shared_loc_to_key.get((obs.role, rel.to_vault, rel.to_note, rel.to_line))
            in_common = pred_key is not None and shared_by_key[pred_key]["origin"] == "common_snapshot"
            target_preds.append({
                "relation": rel.relation,
                "vault": rel.to_vault,
                "note": rel.to_note,
                "line_id": rel.to_line_id,
                "write_id": target_obs.write_id if target_obs else None,
                "in_common_snapshot": in_common,
            })
            if rel.relation == "supersedes" and pred_key is not None:
                existing_endorsements.extend(shared_endorsements_by_pred.get(pred_key, []))

        target_preds.sort(key=lambda t: (t["relation"], t["vault"], t["note"], t["line_id"], t["write_id"] or ""))
        existing_endorsements.sort(key=lambda e: (
            e["endorsement_vault"],
            e["endorsement_note"],
            e["endorsement_write_id"] or "",
            e["endorsement_line_id"],
        ))

        if change_kind == "correction" and existing_endorsements:
            guidance = (
                "One-sided correction replaces a line that has an existing endorsement. "
                "Never apply an existing endorsement to the new revision; obtain a fresh "
                "explicit endorsement of the replacement if retained."
            )
        elif change_kind == "correction":
            guidance = (
                "One-sided correction. Review provenance and evidence before retaining; "
                "never apply endorsements of another revision to this line."
            )
        elif change_kind == "endorsement":
            guidance = (
                "One-sided endorsement. This endorsement applies strictly to its cited line "
                "and write ID and must never be applied to a different revision."
            )
        elif change_kind == "contradiction":
            guidance = "One-sided contradiction. Review provenance and evidence before resolving."
        else:
            guidance = "One-sided addition. Review provenance and evidence before retaining."
        if any(not p.get("resolved") for p in obs.pointers):
            guidance += " One or more pointers did not resolve; the intended target remains unaffected until resolved."

        one_sided_changes.append({
            "branch": obs.role,
            "change_kind": change_kind,
            "occurrence": obs.to_dict(),
            "target_predecessors": target_preds,
            "existing_predecessor_endorsements": existing_endorsements,
            "review": {
                "action": "manual_review",
                "never_retarget_endorsement": True,
                "apply_existing_endorsements_to_new_revision": False,
                "guidance": guidance,
            },
        })

    one_sided_changes.sort(key=lambda item: (
        item["occurrence"]["vault"],
        item["occurrence"]["note"],
        item["occurrence"]["write_id"] or "",
        item["occurrence"]["line_id"],
        item["occurrence"]["text"],
        item["change_kind"],
    ))

    # 7. Check for non-observation text edits appended after the common snapshot.
    non_obs_changes = check_non_observation_changes(
        base.target_note, left.target_note, right.target_note, target_note_name
    )
    for rname in all_related_names:
        non_obs_changes.extend(check_non_observation_changes(
            base.related_notes.get(rname),
            left.related_notes.get(rname),
            right.related_notes.get(rname),
            rname,
        ))
    non_obs_changes.sort(key=lambda item: (item["vault"], item["note"], item["note_checksum"], item["texts"]))

    # 8. Build unified proposed_reviews with provenance and evidence.
    proposed_reviews: list[dict] = []
    for c in conflicts:
        proposed_reviews.append({
            "review_kind": "conflict",
            "conflict_kind": c["conflict_kind"],
            "predecessor": c["predecessor"],
            "entries": c["entries"],
            "never_retarget_endorsement": True,
            "endorsement_targets": c["proposed_review"]["endorsement_targets"],
            "summary": c["proposed_review"]["summary"],
        })
    for item in one_sided_changes:
        proposed_reviews.append({
            "review_kind": "one_sided_change",
            "branch": item["branch"],
            "change_kind": item["change_kind"],
            "occurrence": item["occurrence"],
            "target_predecessors": item["target_predecessors"],
            "existing_predecessor_endorsements": item["existing_predecessor_endorsements"],
            "never_retarget_endorsement": True,
            "apply_existing_endorsements_to_new_revision": False,
            "summary": item["review"]["guidance"],
        })
    for non_obs in non_obs_changes:
        proposed_reviews.append({
            "review_kind": "non_observation_change",
            "branch": non_obs["branch"],
            "vault": non_obs["vault"],
            "note": non_obs["note"],
            "lines": non_obs["lines"],
            "note_checksum": non_obs["note_checksum"],
            "never_retarget_endorsement": True,
            "summary": non_obs["guidance"],
        })

    has_divergence = bool(conflicts or one_sided_changes or non_obs_changes)
    return {
        "schema_version": SCHEMA_VERSION,
        "status": "review_required" if has_divergence else "no_divergence",
        "conclusions_withheld": False,
        "withheld_reasons": [],
        "reader": reader,
        "subject": {"vault": target_vault, "note": target_note_name},
        "ancestor": {
            "verified": True,
            "base_checksum": base.target_note.checksum,
            "left_checksum": left.target_note.checksum,
            "right_checksum": right.target_note.checksum,
            "base_observation_count": len(base.target_note.observations),
            "related_notes": all_related_names,
        },
        "shared_occurrences": shared_occurrences,
        "one_sided_changes": one_sided_changes,
        "conflicts": conflicts,
        "non_observation_changes": non_obs_changes,
        "proposed_reviews": proposed_reviews,
        "incomplete_lineage": [],
        "limitations": {
            "read_only": True,
            "copies_modified": False,
            "evidence_scope": "reader_visible_only",
        },
    }


def build_shared_entry(
    origin: str,
    base_o: Observation | None,
    left_o: Observation,
    right_o: Observation,
) -> dict:
    locations: dict[str, dict] = {
        "left": {"line": left_o.line, "note_checksum": left_o.note_checksum},
        "right": {"line": right_o.line, "note_checksum": right_o.note_checksum},
    }
    if base_o is not None:
        locations["base"] = {"line": base_o.line, "note_checksum": base_o.note_checksum}
    data: dict[str, object] = {
        "origin": origin,
        "vault": left_o.vault,
        "note": left_o.note,
        "line_id": left_o.line_id,
        "write_id": left_o.write_id,
        "batch_index": left_o.batch_index,
        "category": left_o.category,
        "provenance": left_o.provenance,
        "text": left_o.raw_line,
        "author": left_o.author,
        "sources": left_o.sources,
        "pointers": left_o.pointers,
        "anchors": left_o.anchors,
        "evidence": left_o.evidence,
        "evidence_count": len(left_o.evidence),
        "evidence_visibility": "scoped_to_reader",
        "locations": locations,
    }
    if left_o.written is not None:
        data["written"] = left_o.written
    if left_o.unsourced is not None:
        data["unsourced"] = left_o.unsourced
    return data


def withheld_report(
    reader: str,
    vault: str,
    note: str,
    reason: str,
    detail: str,
    incomplete: list[dict] | None = None,
) -> dict:
    # For access_denied, never disclose whether a note or vault exists on disk.
    safe_detail = (
        "Requested vault or identity is outside the caller's authorized read reach; conclusions withheld."
        if reason == "access_denied"
        else detail or reason
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "status": "withheld",
        "conclusions_withheld": True,
        "withheld_reasons": [reason],
        "withheld_detail": safe_detail,
        "reader": reader,
        "subject": {"vault": vault, "note": note},
        "ancestor": {"verified": False},
        "shared_occurrences": [],
        "one_sided_changes": [],
        "conflicts": [],
        "non_observation_changes": [],
        "proposed_reviews": [],
        "incomplete_lineage": [] if reason == "access_denied" else (incomplete or []),
        "limitations": {
            "read_only": True,
            "copies_modified": False,
            "evidence_scope": "reader_visible_only",
        },
    }


def ignore_interrupts() -> None:
    for sig in INTERRUPTS:
        signal.signal(sig, signal.SIG_IGN)


@contextmanager
def private_scratch(base_tmp: Path):
    with tempfile.TemporaryDirectory(dir=base_tmp, prefix="exograph-branch-compare-") as work:
        try:
            yield Path(work)
        finally:
            ignore_interrupts()


def compare_branches(
    binary: Path,
    person: str,
    base_root: Path | None,
    left_root: Path,
    right_root: Path,
    vault: str,
    note: str,
) -> dict:
    require(bool(PERSON_RE.fullmatch(person)), "invalid_input", "invalid --as person identity")
    require(bool(VAULT_RE.fullmatch(vault)), "invalid_input", "invalid --vault name")
    validate_relative_path(note)

    if base_root is None:
        raise WithheldError("missing_ancestor", "explicit --base common snapshot is required")

    scratch_base = checked_path(Path("/tmp"), reason="invalid_input")
    bin_path = checked_path(binary, reason="invalid_input")
    require(bin_path.is_file(), "invalid_input", "binary is not a regular file")

    base_path = checked_path(base_root, allow_missing=True, reason="missing_ancestor")
    left_path = checked_path(left_root, reason="invalid_input")
    right_path = checked_path(right_root, reason="invalid_input")

    require(base_path.is_dir(), "missing_ancestor", "base snapshot path is not a directory")
    require(left_path.is_dir() and right_path.is_dir(), "invalid_input", "branch copy is not a directory")
    require(not left_path.samefile(right_path), "invalid_input", "left and right refer to the same directory")

    # Never allow overlapping/nested input directories or staging scratch inside an input root.
    distinct_roots = [left_path, right_path]
    if not base_path.samefile(left_path) and not base_path.samefile(right_path):
        distinct_roots.append(base_path)
    for root_dir in distinct_roots:
        require(root_dir != scratch_base and root_dir not in scratch_base.parents,
                "invalid_input", "input root cannot contain scratch directory")
    check_non_overlapping([bin_path, *distinct_roots])

    with private_scratch(scratch_base) as scratch:
        runner = ExographRunner(bin_path, scratch, person)

        # Phase 1: Probe access on all three copies before staging any vaults.
        roots = {"base": base_path, "left": left_path, "right": right_path}
        visible_by_role: dict[str, list[str]] = {}
        for role, root_path in roots.items():
            visible_by_role[role] = runner.probe_access(root_path, role, vault)

        # Phase 2: Stage authorized copies and rebuild offline indexes.
        staged_roots: dict[str, Path] = {}
        for role, root_path in roots.items():
            staged = runner.stage_authorized_copy(root_path, role, visible_by_role[role])
            runner.sync_and_verify(staged, role, visible_by_role[role])
            staged_roots[role] = staged

        # Phase 3: Read target note and incoming review relations on all three copies.
        target_by_role: dict[str, NoteSnapshot | None] = {}
        incoming_by_role: dict[str, list[RelationEdge]] = {}
        related_note_names: set[str] = set()
        for role in ("base", "left", "right"):
            target_snap = runner.read_whole_note(staged_roots[role], role, vault, note)
            target_by_role[role] = target_snap
            if target_snap is not None:
                rels = runner.read_incoming_relations(
                    staged_roots[role], role, vault, note, visible_by_role[role]
                )
                incoming_by_role[role] = rels
                for rel in rels:
                    if rel.from_note != note:
                        related_note_names.add(rel.from_note)
            else:
                incoming_by_role[role] = []

        # Phase 4: Read every discovered related note across all three copies.
        copies: dict[str, StagedCopy] = {}
        for role in ("base", "left", "right"):
            rel_snaps: dict[str, NoteSnapshot | None] = {}
            for rname in sorted(related_note_names):
                rel_snaps[rname] = runner.read_whole_note(staged_roots[role], role, vault, rname)
            copies[role] = StagedCopy(
                role=role,
                staged_root=staged_roots[role],
                visible_vaults=visible_by_role[role],
                target_note=target_by_role[role],
                incoming_relations=incoming_by_role[role],
                related_notes=rel_snaps,
            )

        return analyze(copies["base"], copies["left"], copies["right"], person, vault, note)


def handle_interrupt(signum, frame) -> None:
    ignore_interrupts()
    raise KeyboardInterrupt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True, help="Path to the Exograph binary")
    parser.add_argument("--as", dest="person", required=True, help="Local caller identity (person:<name>)")
    parser.add_argument("--base", type=Path, default=None, help="Explicit common snapshot root directory")
    parser.add_argument("--left", type=Path, required=True, help="First restored branch root directory")
    parser.add_argument("--right", type=Path, required=True, help="Second restored branch root directory")
    parser.add_argument("--vault", required=True, help="Target vault name (e.g. org)")
    parser.add_argument("--note", required=True, help="Target note path within the vault (e.g. timing.md)")
    args = parser.parse_args(argv)

    for sig in INTERRUPTS:
        if signal.getsignal(sig) != signal.SIG_IGN:
            signal.signal(sig, handle_interrupt)

    try:
        report = compare_branches(
            binary=args.binary,
            person=args.person,
            base_root=args.base,
            left_root=args.left,
            right_root=args.right,
            vault=args.vault,
            note=args.note,
        )
    except KeyboardInterrupt:
        print("Branch comparison interrupted.", file=sys.stderr)
        return 130
    except WithheldError as exc:
        report = withheld_report(
            reader=args.person,
            vault=args.vault,
            note=args.note,
            reason=exc.reason,
            detail=exc.detail,
            incomplete=exc.incomplete,
        )
        print(json.dumps(report, indent=2, sort_keys=True))
        return 2
    except (OSError, ValueError, TypeError, LookupError, AttributeError, RecursionError):
        report = withheld_report(
            reader=args.person,
            vault=args.vault,
            note=args.note,
            reason="invalid_input",
            detail="Cannot verify inputs or complete offline comparison.",
        )
        print(json.dumps(report, indent=2, sort_keys=True))
        return 2

    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "no_divergence" else 1


if __name__ == "__main__":
    sys.exit(main())
