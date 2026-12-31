#!/usr/bin/env python3
"""Compare two restored branches against an explicit common snapshot.

Uses only Exograph's offline CLI (`sync --no-fetch` and one-shot `call`
for `status`, `read`, and `links`) on disposable staged copies inside a
private temporary directory (source files staged mode 0400 while a fresh
`index/` is built in the temp copy). Never modifies `--base`, `--left`, or
`--right`, never opens vaults outside the caller's read reach, and never
recommends applying an endorsement to a different revision.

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
COMMIT_RE = re.compile(r"[a-f0-9]{40}|[a-f0-9]{64}")
MOUNT_ESCAPE_RE = re.compile(r"\\([0-7]{3})")

REASON_DETAILS = {
    "access_denied": "Requested vault or identity is outside the caller's authorized read reach; conclusions withheld.",
    "incomplete_lineage": "One or more in-scope observations lack a valid write_id or recorded author.",
    "incomplete_rebuild": "Offline rebuild or tool verification was incomplete or inconsistent.",
    "invalid_input": "Input paths, arguments, or staging safety checks failed.",
    "missing_ancestor": "An explicit valid --base common snapshot is required.",
    "missing_target_note": "The target note was not found in one or more accessible copies.",
    "truncated_or_cut": "A tool response was cut or exceeded safe pagination/size limits.",
    "unverified_ancestor": "Common ancestry from --base could not be verified across both branches.",
}


class WithheldError(Exception):
    """Structured reason(s) to withhold comparison conclusions."""

    def __init__(
        self,
        reason: str | list[str],
        detail: str = "",
        incomplete: list[dict] | None = None,
    ):
        reasons = [reason] if isinstance(reason, str) else list(reason)
        deduped = sorted(set(reasons))
        if "access_denied" in deduped:
            deduped = ["access_denied"]
        self.reasons = deduped
        self.reason = deduped[0]
        if deduped == ["access_denied"]:
            self.detail = REASON_DETAILS["access_denied"]
            self.incomplete: list[dict] = []
        else:
            if len(deduped) > 1 or not detail:
                self.detail = " ".join(REASON_DETAILS.get(r, r) for r in deduped)
            else:
                self.detail = detail
            self.incomplete = list(incomplete or [])
        super().__init__(self.detail)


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


def validate_relative_path(name: str, reason: str = "invalid_input") -> None:
    require(isinstance(name, str) and bool(name), reason, "empty relative path")
    require("\\" not in name and "\0" not in name, reason, "invalid path characters")
    require(all(part not in ("", ".", "..") for part in name.split("/")),
            reason, "non-canonical relative path")


def validate_evidence_target(target: object, visible_vaults: list[str]) -> None:
    """Validate structure and caller read-reach scope of a links evidence destination."""
    require(isinstance(target, dict) and bool(target), "incomplete_rebuild", "malformed evidence destination")
    if "note" in target:
        require(set(target.keys()) == {"vault", "note", "checksum"},
                "incomplete_rebuild", "malformed note evidence destination")
        vault = target["vault"]
        require(isinstance(vault, str) and bool(VAULT_RE.fullmatch(vault)),
                "incomplete_rebuild", "invalid vault in evidence destination")
        require(vault in visible_vaults, "access_denied")
        validate_relative_path(target["note"], reason="incomplete_rebuild")
        require(isinstance(target["checksum"], str) and bool(CHECKSUM_RE.fullmatch(target["checksum"])),
                "incomplete_rebuild", "invalid checksum in evidence destination")
    else:
        require("repo" in target,
                "incomplete_rebuild", "malformed code/commit evidence destination")
        validate_relative_path(target["repo"], reason="incomplete_rebuild")
        if set(target.keys()) == {"repo"}:
            return
        require("commit" in target,
                "incomplete_rebuild", "malformed code/commit evidence destination")
        require(isinstance(target["commit"], str) and bool(COMMIT_RE.fullmatch(target["commit"])),
                "incomplete_rebuild", "invalid commit oid in evidence destination")
        if "path" in target:
            validate_relative_path(target["path"], reason="incomplete_rebuild")
            require(set(target.keys()) <= {"repo", "path", "commit", "lines", "symbol"},
                    "incomplete_rebuild", "unexpected keys in code evidence destination")
            if "lines" in target:
                span = target["lines"]
                require(
                    isinstance(span, list) and len(span) == 2
                    and type(span[0]) is int and type(span[1]) is int
                    and 1 <= span[0] <= span[1] and "symbol" not in target,
                    "incomplete_rebuild",
                    "invalid line span in code evidence destination",
                )
            if "symbol" in target:
                require(isinstance(target["symbol"], str) and bool(target["symbol"]),
                        "incomplete_rebuild", "invalid symbol in code evidence destination")
        else:
            require(set(target.keys()) == {"repo", "commit"},
                    "incomplete_rebuild", "unexpected keys in commit evidence destination")


def unescape_mount_path(raw: str) -> str:
    return MOUNT_ESCAPE_RE.sub(lambda m: chr(int(m.group(1), 8)), raw)


def load_mount_points(mountinfo_path: Path = Path("/proc/self/mountinfo")) -> set[Path]:
    """Read active Linux mount points; fail closed when unavailable."""
    try:
        content = mountinfo_path.read_text(encoding="utf-8", errors="surrogateescape")
    except OSError as exc:
        raise WithheldError(
            "invalid_input",
            "cannot read mount table to verify staging boundaries",
        ) from exc
    mounts: set[Path] = set()
    for line in content.splitlines():
        fields = line.split(" ")
        if len(fields) >= 5:
            mounts.add(Path(unescape_mount_path(fields[4])))
    if not mounts:
        raise WithheldError(
            "invalid_input",
            "mount table contained no entries; cannot verify staging boundaries",
        )
    return mounts


def checked_path(path: Path, *, reason: str = "invalid_input") -> Path:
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
            raise WithheldError(reason, "cannot inspect path parent") from exc
        require(stat.S_ISDIR(mode), reason, "symlink or non-directory in path")
    try:
        mode = raw.lstat().st_mode
    except FileNotFoundError as exc:
        raise WithheldError(reason, "path does not exist") from exc
    except OSError as exc:
        raise WithheldError(reason, "cannot stat path") from exc
    require(not stat.S_ISLNK(mode), reason, "symlink input rejected")
    return raw


def is_regular_unique(info: os.stat_result) -> bool:
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def reject_nested_mount(path: Path, root: Path, mount_points: set[Path]) -> None:
    if path != root and path in mount_points:
        raise WithheldError("invalid_input", "nested mount or bind mount inside input root rejected")


def stage_tree(
    source: Path,
    dest: Path,
    device: int,
    root: Path,
    mount_points: set[Path],
) -> None:
    """Copy plain directories and unlinked regular files from one device with no nested mounts."""
    reject_nested_mount(source, root, mount_points)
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
            stage_tree(child, dest / child.name, device, root, mount_points)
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
        os.chmod(dest, 0o400)


def stage_regular_file(
    source: Path,
    dest: Path,
    device: int,
    root: Path,
    mount_points: set[Path],
    reason: str = "invalid_input",
) -> None:
    reject_nested_mount(source, root, mount_points)
    try:
        info = source.lstat()
    except OSError as exc:
        raise WithheldError(reason, "missing required file") from exc
    require(info.st_dev == device and is_regular_unique(info),
            reason, "required file is not a plain unlinked file")
    shutil.copyfile(source, dest)
    os.chmod(dest, 0o400)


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


def without_branch(item: dict) -> dict:
    return {k: v for k, v in item.items() if k != "branch"}


def branch_sort_rank(item: dict) -> int:
    b = item.get("branch")
    if b == "both":
        return 0
    if b in ("left", "right"):
        return 1
    return 2


def collapse_indistinguishable_branch_pairs(items: list[dict], key_fn) -> list[dict]:
    """Sort branch-tagged items deterministically by non-branch content and collapse
    matching left/right pairs whose non-branch content is 100% identical into
    `branch: "both"` entries so reversal invariance always holds."""
    grouped: dict[str, list[dict]] = defaultdict(list)
    for item in items:
        grouped[canonical_json(without_branch(item))].append(item)
    merged: list[dict] = []
    for group in grouped.values():
        lefts = [g for g in group if g.get("branch") == "left"]
        rights = [g for g in group if g.get("branch") == "right"]
        others = [g for g in group if g.get("branch") not in ("left", "right")]
        pairs = min(len(lefts), len(rights))
        for idx in range(pairs):
            combined = dict(lefts[idx])
            combined["branch"] = "both"
            merged.append(combined)
        merged.extend(lefts[pairs:])
        merged.extend(rights[pairs:])
        merged.extend(others)
    merged.sort(key=lambda item: (key_fn(item), branch_sort_rank(item)))
    return merged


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

    def identity_tuple(self) -> tuple:
        return (
            self.vault,
            self.note,
            self.write_id,
            self.batch_index,
            self.line_id,
            self.body,
            self.category,
            self.provenance,
            canonical_json(self.author),
            self.written,
            self.date,
            self.unsourced,
            canonical_json(self.evidence),
        )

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


@dataclass(frozen=True)
class RelationEdge:
    relation: str
    from_vault: str
    from_note: str
    from_checksum: str
    from_line: int
    from_line_id: str
    to_vault: str
    to_note: str
    to_checksum: str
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
    outgoing_relations: list[RelationEdge] = field(default_factory=list)
    outgoing_target_notes: dict[str, NoteSnapshot | None] = field(default_factory=dict)
    # Review relations that start in a discovered related note and end in a note that was read.
    related_relations: list[RelationEdge] = field(default_factory=list)


class ExographRunner:
    """Run one-shot Exograph commands in a strictly isolated environment."""

    def __init__(self, binary: Path, scratch: Path, person: str, mount_points: set[Path]):
        self.binary = binary
        self.scratch = scratch
        self.person = person
        self.mount_points = mount_points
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
        stage_regular_file(
            source_root / "exograph.toml",
            probe_dir / "exograph.toml",
            device,
            source_root,
            self.mount_points,
            reason=cfg_reason,
        )
        code, status = self.call(probe_dir, "status", {})
        if code != 0:
            err_code = status.get("error", {}).get("code")
            if err_code in ("refused", "not_found", "unauthorized", "forbidden"):
                raise WithheldError("access_denied")
            raise WithheldError("incomplete_rebuild", "status probe failed")
        server = status.get("server")
        require(isinstance(server, dict), "incomplete_rebuild", "missing server status")
        if server.get("config_error"):
            raise WithheldError("incomplete_rebuild", "config_error reported")
        if server.get("chain") != [self.person] or server.get("identity_trust") != "local":
            raise WithheldError("access_denied")
        vaults = server.get("vaults")
        require(isinstance(vaults, list) and all(isinstance(v, str) for v in vaults),
                "incomplete_rebuild", "malformed server.vaults")
        for v in vaults:
            require(bool(VAULT_RE.fullmatch(v)), "incomplete_rebuild", "invalid vault name")
        if target_vault not in vaults:
            raise WithheldError("access_denied")
        return list(vaults)

    def stage_authorized_copy(self, source_root: Path, role: str, visible_vaults: list[str]) -> Path:
        """Stage only exograph.toml, mirrors/, and vaults inside visible_vaults."""
        device = source_root.stat().st_dev
        staged = self.scratch / f"staged-{role}"
        staged.mkdir(mode=0o700)
        stage_regular_file(
            source_root / "exograph.toml",
            staged / "exograph.toml",
            device,
            source_root,
            self.mount_points,
        )

        mirrors_src = source_root / "mirrors"
        reject_nested_mount(mirrors_src, source_root, self.mount_points)
        try:
            mirrors_info = mirrors_src.lstat()
        except FileNotFoundError:
            mirrors_info = None
        if mirrors_info is not None:
            require(stat.S_ISDIR(mirrors_info.st_mode) and mirrors_info.st_dev == device,
                    "invalid_input", "mirrors is not a local directory")
            stage_tree(mirrors_src, staged / "mirrors", device, source_root, self.mount_points)

        vaults_src = source_root / "vaults"
        reject_nested_mount(vaults_src, source_root, self.mount_points)
        try:
            vaults_info = vaults_src.lstat()
        except FileNotFoundError:
            vaults_info = None
        if vaults_info is not None:
            require(stat.S_ISDIR(vaults_info.st_mode) and vaults_info.st_dev == device,
                    "invalid_input", "vaults is not a local directory")
            (staged / "vaults").mkdir(mode=0o700)
            for vault_name in sorted(set(visible_vaults)):
                parts = vault_name.split("/")
                src_cur = vaults_src
                dst_cur = staged / "vaults"
                missing = False
                for idx, part in enumerate(parts):
                    src_cur = src_cur / part
                    dst_cur = dst_cur / part
                    reject_nested_mount(src_cur, source_root, self.mount_points)
                    try:
                        info = src_cur.lstat()
                    except FileNotFoundError:
                        missing = True
                        break
                    require(stat.S_ISDIR(info.st_mode) and info.st_dev == device,
                            "invalid_input", "non-directory vault component")
                    if idx < len(parts) - 1:
                        dst_cur.mkdir(mode=0o700, exist_ok=True)
                if not missing:
                    stage_tree(src_cur, dst_cur, device, source_root, self.mount_points)
        return staged

    def sync_and_verify(self, staged_root: Path, role: str, expected_vaults: list[str]) -> None:
        code, sync = self.invoke(staged_root, "sync", "--no-fetch")
        repos = sync.get("repos")
        vault_info = sync.get("vault")
        require(isinstance(repos, list) and isinstance(vault_info, dict),
                "incomplete_rebuild", "malformed sync output")
        if any(r.get("cloned") is not False or r.get("fetched") is not False for r in repos):
            raise WithheldError("incomplete_rebuild", "offline sync attempted network")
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
                                "offline rebuild reported missing refs, errors, or skipped files")

        st_code, status = self.call(staged_root, "status", {})
        if st_code != 0:
            raise WithheldError("incomplete_rebuild", "post-sync status failed")
        server = status.get("server", {})
        if (server.get("config_error")
                or server.get("chain") != [self.person]
                or server.get("identity_trust") != "local"
                or server.get("vaults") != expected_vaults):
            raise WithheldError("incomplete_rebuild", "post-sync identity or reach changed")
        vault_st = status.get("vault", {})
        st_skipped = vault_st.get("skipped", {})
        if (vault_st.get("rejected_authors", 0) != 0
                or st_skipped.get("oversize", 0) != 0
                or st_skipped.get("unreadable", 0) != 0):
            raise WithheldError("incomplete_rebuild",
                                "rejected authors or skipped vault files detected")

    def read_whole_note(
        self,
        staged_root: Path,
        role: str,
        vault: str,
        note: str,
        visible_vaults: list[str],
    ) -> NoteSnapshot | None:
        """Read a complete note with detailed observation metadata and verify checksum, line IDs, and evidence."""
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
                raise WithheldError("incomplete_rebuild", "failed reading note")
            if body.get("cut"):
                raise WithheldError("truncated_or_cut", "note read response was cut")
            loc = body.get("loc")
            require(isinstance(loc, dict) and set(loc.keys()) == {"vault", "note", "checksum"},
                    "incomplete_rebuild", "malformed note loc")
            require(loc["vault"] == vault and loc["note"] == note,
                    "incomplete_rebuild", "note loc mismatch")
            require(body.get("vaults") == [vault],
                    "incomplete_rebuild", "unexpected vaults scope in read response")
            require(bool(CHECKSUM_RE.fullmatch(loc["checksum"])),
                    "incomplete_rebuild", "invalid note checksum")
            if expected_loc is None:
                expected_loc = loc
            else:
                require(loc == expected_loc, "incomplete_rebuild", "note changed across pages")
            text = body.get("text")
            require(isinstance(text, str), "incomplete_rebuild", "missing note text")
            total_bytes += len(text.encode("utf-8"))
            if total_bytes > MAX_NOTE_BYTES:
                raise WithheldError("truncated_or_cut", "note exceeded size limit")
            pages_text.append(text)
            require("lines" in body and isinstance(body["lines"], list),
                    "incomplete_rebuild", "detailed read response omitted lines")
            raw_lines_objs.extend(body["lines"])
            if body.get("truncated") is False:
                require("next" not in body, "incomplete_rebuild", "unexpected next span")
                break
            require(body.get("truncated") is True, "incomplete_rebuild", "invalid truncated flag")
            nxt = body.get("next")
            require(isinstance(nxt, list) and len(nxt) == 2 and all(type(x) is int for x in nxt),
                    "truncated_or_cut", "missing or invalid next page span")
            next_span = nxt
        else:
            raise WithheldError("truncated_or_cut", "note exceeded pagination limit")

        assert expected_loc is not None
        full_text = "".join(pages_text)
        if "sha256:" + digest(full_text) != expected_loc["checksum"]:
            joined_nl = "\n".join(pages_text)
            if "sha256:" + digest(joined_nl) == expected_loc["checksum"]:
                full_text = joined_nl
            else:
                raise WithheldError("incomplete_rebuild", "note text checksum mismatch")

        split_lines = full_text.split("\n")
        observations: list[Observation] = []
        prev_line = 0
        batch_counters: dict[str, int] = defaultdict(int)
        for line_obj in raw_lines_objs:
            require(isinstance(line_obj, dict), "incomplete_rebuild", "malformed line entry")
            if line_obj.get("cut"):
                raise WithheldError("truncated_or_cut", "observation line was cut")
            at = line_obj.get("loc")
            require(isinstance(at, dict), "incomplete_rebuild", "missing line loc")
            span = at.get("lines")
            require(isinstance(span, list) and len(span) == 2
                    and type(span[0]) is int and type(span[1]) is int,
                    "incomplete_rebuild", "invalid line span")
            first, last = span
            require(prev_line < first == last <= len(split_lines),
                    "incomplete_rebuild", "out-of-order or out-of-range line number")
            prev_line = first
            raw_line = split_lines[first - 1]
            body_text = raw_line.lstrip().removeprefix("- ").rstrip()
            expected_at = dict(expected_loc, lines=[first, first], line_id=digest(body_text)[:12])
            require(bool(body_text) and at == expected_at,
                    "incomplete_rebuild", "observation line ID binding mismatch")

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

        # Bind every returned evidence edge strictly to an indexed observation AND validate
        # every destination schema and caller read reach.
        obs_by_line_id = {(obs.line, obs.line_id): obs for obs in observations}
        evidence_edges = self.read_links(staged_root, role, vault, note, ["evidence"], "out", visible_vaults)
        evidence_by_line: dict[tuple[int, str], list[dict]] = defaultdict(list)
        for edge in evidence_edges:
            require(edge.get("kind") == "evidence", "incomplete_rebuild",
                    "unexpected non-evidence edge in evidence query")
            src = edge.get("from")
            dst = edge.get("to")
            require(isinstance(src, dict), "incomplete_rebuild", "malformed evidence edge source")
            validate_evidence_target(dst, visible_vaults)
            require(
                src.get("vault") == vault
                and src.get("note") == note
                and src.get("checksum") == expected_loc["checksum"],
                "incomplete_rebuild",
                "evidence edge source does not match note location or checksum",
            )
            lines_span = src.get("lines")
            require(
                isinstance(lines_span, list)
                and len(lines_span) == 2
                and type(lines_span[0]) is int
                and lines_span[0] == lines_span[1],
                "incomplete_rebuild",
                "evidence edge source has invalid line span",
            )
            edge_key = (lines_span[0], str(src.get("line_id", "")))
            require(edge_key in obs_by_line_id, "incomplete_rebuild",
                    "evidence edge does not bind to an indexed observation")
            assert isinstance(dst, dict)
            evidence_by_line[edge_key].append(dst)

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
        visible_vaults: list[str],
    ) -> list[dict]:
        edges: list[dict] = []
        cursor: str | None = None
        allowed = set(visible_vaults)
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
                raise WithheldError("incomplete_rebuild", "links call failed")
            if page.get("cut"):
                raise WithheldError("truncated_or_cut", "links response was cut")
            page_vaults = page.get("vaults")
            require(
                isinstance(page_vaults, list) and all(isinstance(v, str) for v in page_vaults),
                "incomplete_rebuild",
                "links response missing valid vaults scope",
            )
            require(set(page_vaults) <= allowed, "access_denied")
            require(vault in page_vaults, "incomplete_rebuild",
                    "links response vaults scope omitted requested vault")
            page_edges = page.get("edges")
            require(isinstance(page_edges, list), "incomplete_rebuild", "malformed edges")
            for edge in page_edges:
                if not isinstance(edge, dict) or edge.get("cut"):
                    raise WithheldError("truncated_or_cut", "link edge was cut")
                edges.append(edge)
            if page.get("more") is False:
                return edges
            require(page.get("more") is True and isinstance(page.get("cursor"), str),
                    "truncated_or_cut", "missing links cursor")
            cursor = page["cursor"]
        raise WithheldError("truncated_or_cut", "links exceeded pagination limit")

    def parse_review_relations(
        self,
        raw_edges: list[dict],
        vault: str,
        note: str,
        visible_vaults: list[str],
        *,
        direction: str,
    ) -> list[RelationEdge]:
        relations: list[RelationEdge] = []
        for edge in raw_edges:
            require(edge.get("kind") == "relation", "incomplete_rebuild",
                    "unexpected non-relation edge in relation query")
            rel_name = edge.get("name")
            if rel_name not in REVIEW_RELATIONS:
                continue
            src = edge.get("from")
            dst = edge.get("to")
            require(isinstance(src, dict) and isinstance(dst, dict),
                    "incomplete_rebuild", "malformed relation edge")
            src_vault = src.get("vault")
            src_note = src.get("note")
            dst_vault = dst.get("vault")
            dst_note = dst.get("note")
            src_checksum = src.get("checksum")
            dst_checksum = dst.get("checksum")
            require(isinstance(src_vault, str) and src_vault in visible_vaults, "access_denied")
            require(isinstance(dst_vault, str) and dst_vault in visible_vaults, "access_denied")
            # Contract §4.4: review pointers resolve strictly within the target note's vault.
            require(src_vault == vault and dst_vault == vault, "incomplete_rebuild",
                    "review relation crossed vault boundary")
            require(isinstance(src_note, str) and isinstance(dst_note, str),
                    "incomplete_rebuild", "invalid relation note path")
            validate_relative_path(src_note, reason="incomplete_rebuild")
            validate_relative_path(dst_note, reason="incomplete_rebuild")
            require(
                isinstance(src_checksum, str) and bool(CHECKSUM_RE.fullmatch(src_checksum))
                and isinstance(dst_checksum, str) and bool(CHECKSUM_RE.fullmatch(dst_checksum)),
                "incomplete_rebuild",
                "relation endpoint missing valid checksum",
            )
            if direction == "in":
                require(dst_note == note, "incomplete_rebuild",
                        "incoming review relation destination does not match requested target")
            else:
                require(src_note == note, "incomplete_rebuild",
                        "outgoing review relation source does not match requested note")
            src_lines = src.get("lines")
            dst_lines = dst.get("lines")
            require(
                isinstance(src_lines, list) and len(src_lines) == 2
                and type(src_lines[0]) is int and src_lines[0] == src_lines[1]
                and isinstance(dst_lines, list) and len(dst_lines) == 2
                and type(dst_lines[0]) is int and dst_lines[0] == dst_lines[1],
                "incomplete_rebuild",
                "invalid relation line spans",
            )
            relations.append(RelationEdge(
                relation=rel_name,
                from_vault=src_vault,
                from_note=src_note,
                from_checksum=src_checksum,
                from_line=src_lines[0],
                from_line_id=str(src.get("line_id", "")),
                to_vault=dst_vault,
                to_note=dst_note,
                to_checksum=dst_checksum,
                to_line=dst_lines[0],
                to_line_id=str(dst.get("line_id", "")),
            ))
        return relations

    def read_incoming_relations(
        self,
        staged_root: Path,
        role: str,
        vault: str,
        note: str,
        visible_vaults: list[str],
    ) -> list[RelationEdge]:
        raw_edges = self.read_links(staged_root, role, vault, note, ["relation"], "in", visible_vaults)
        return self.parse_review_relations(raw_edges, vault, note, visible_vaults, direction="in")

    def read_outgoing_relations(
        self,
        staged_root: Path,
        role: str,
        vault: str,
        note: str,
        visible_vaults: list[str],
    ) -> list[RelationEdge]:
        raw_edges = self.read_links(staged_root, role, vault, note, ["relation"], "out", visible_vaults)
        return self.parse_review_relations(raw_edges, vault, note, visible_vaults, direction="out")


def is_text_prefix(base_text: str, branch_text: str) -> bool:
    if branch_text == base_text:
        return True
    if base_text.endswith("\n"):
        return branch_text.startswith(base_text)
    return branch_text.startswith(base_text + "\n")


def same_observation_identity(a: Observation, b: Observation) -> bool:
    return a.identity_tuple() == b.identity_tuple()


def batch_has_single_author(batch: list[Observation]) -> bool:
    return len({canonical_json(o.author) for o in batch}) <= 1


def batch_is_single_note(batch: list[Observation]) -> bool:
    return len({(o.vault, o.note) for o in batch}) <= 1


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


def copy_note_map(copy: StagedCopy) -> dict[str, NoteSnapshot]:
    notes: dict[str, NoteSnapshot] = {}
    if copy.target_note is not None:
        notes[copy.target_note.note] = copy.target_note
    for name, snap in copy.related_notes.items():
        if snap is not None:
            notes[name] = snap
    for name, snap in copy.outgoing_target_notes.items():
        if snap is not None:
            notes[name] = snap
    return notes


def all_copy_relations(copy: StagedCopy) -> list[RelationEdge]:
    seen: set[RelationEdge] = set()
    ordered: list[RelationEdge] = []
    for rel in copy.incoming_relations + copy.outgoing_relations + copy.related_relations:
        if rel not in seen:
            seen.add(rel)
            ordered.append(rel)
    return ordered


def obs_has_resolved_pointer(obs: Observation, relation: str, target_line_id: str) -> bool:
    return any(
        ptr.get("type") == relation
        and ptr.get("line_id") == target_line_id
        and ptr.get("resolved") is True
        for ptr in obs.pointers
    )


def validate_copy_relations(
    copy: StagedCopy,
    target_vault: str,
    target_note_name: str,
    errors: list[str],
) -> None:
    """Bind every incoming and outgoing review relation strictly to actual read observations,
    including endpoint checksums and bidirectional pointer consistency."""
    if copy.target_note is None:
        return
    notes = copy_note_map(copy)
    by_note_line = {name: snap.by_line() for name, snap in notes.items()}

    def check_edge(rel: RelationEdge, *, expected_from_note: str | None, expected_to_note: str | None) -> None:
        if rel.from_vault != target_vault or rel.to_vault != target_vault:
            errors.append("incomplete_rebuild")
            return
        if expected_from_note is not None and rel.from_note != expected_from_note:
            errors.append("incomplete_rebuild")
            return
        if expected_to_note is not None and rel.to_note != expected_to_note:
            errors.append("incomplete_rebuild")
            return
        src_obs = by_note_line.get(rel.from_note, {}).get(rel.from_line)
        dst_obs = by_note_line.get(rel.to_note, {}).get(rel.to_line)
        if (src_obs is None
                or src_obs.line_id != rel.from_line_id
                or src_obs.vault != rel.from_vault
                or src_obs.note != rel.from_note
                or src_obs.note_checksum != rel.from_checksum):
            errors.append("incomplete_rebuild")
            return
        if (dst_obs is None
                or dst_obs.line_id != rel.to_line_id
                or dst_obs.vault != rel.to_vault
                or dst_obs.note != rel.to_note
                or dst_obs.note_checksum != rel.to_checksum):
            errors.append("incomplete_rebuild")
            return
        if not obs_has_resolved_pointer(src_obs, rel.relation, rel.to_line_id):
            errors.append("incomplete_rebuild")

    for rel in copy.incoming_relations:
        check_edge(rel, expected_from_note=None, expected_to_note=target_note_name)
    for rel in copy.outgoing_relations:
        check_edge(rel, expected_from_note=target_note_name, expected_to_note=None)
    for rel in copy.related_relations:
        if copy.related_notes.get(rel.from_note) is None:
            errors.append("incomplete_rebuild")
            continue
        check_edge(rel, expected_from_note=None, expected_to_note=None)

    # Ensure every resolved review pointer on the target note is backed by a validated relation edge.
    edges_by_src: dict[tuple[str, int], set[tuple[str, str]]] = defaultdict(set)
    for rel in all_copy_relations(copy):
        edges_by_src[(rel.from_note, rel.from_line)].add((rel.relation, rel.to_line_id))
    for obs in copy.target_note.observations:
        for ptr in obs.pointers:
            if ptr.get("type") in REVIEW_RELATIONS and ptr.get("resolved") is True:
                if (ptr["type"], ptr.get("line_id")) not in edges_by_src.get((obs.note, obs.line), set()):
                    errors.append("incomplete_rebuild")


def collect_note_ancestor_errors(
    base_note: NoteSnapshot,
    left_note: NoteSnapshot | None,
    right_note: NoteSnapshot | None,
    *,
    require_observations: bool,
    reasons: list[str],
    incomplete: list[dict],
) -> None:
    """Check both branches without short-circuiting so withholding reasons are order-independent."""
    if require_observations and not base_note.observations:
        reasons.append("unverified_ancestor")
    bad_base = [incomplete_entry(obs) for obs in base_note.observations if not obs.has_complete_lineage()]
    if bad_base:
        reasons.append("incomplete_lineage")
        incomplete.extend(bad_base)

    base_batches = base_note.batches_by_write()
    for b_batch in base_batches.values():
        if not batch_has_single_author(b_batch):
            reasons.append("unverified_ancestor")

    for branch_note in (left_note, right_note):
        if branch_note is None:
            reasons.append("unverified_ancestor")
            continue
        if not is_text_prefix(base_note.text, branch_note.text):
            reasons.append("unverified_ancestor")
        branch_batches = branch_note.batches_by_write()
        branch_by_line = branch_note.by_line()
        for base_obs in base_note.observations:
            match = branch_by_line.get(base_obs.line)
            if match is None:
                reasons.append("unverified_ancestor")
                continue
            if not match.has_complete_lineage():
                reasons.append("incomplete_lineage")
                incomplete.append(incomplete_entry(match))
                continue
            if base_obs.has_complete_lineage() and not same_observation_identity(base_obs, match):
                reasons.append("unverified_ancestor")
        for write_id, b_batch in base_batches.items():
            other_batch = branch_batches.get(write_id, [])
            if len(other_batch) != len(b_batch) or any(
                not same_observation_identity(x, y) for x, y in zip(b_batch, other_batch)
            ):
                if all(x.has_complete_lineage() for x in b_batch):
                    reasons.append("unverified_ancestor")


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
    return ("Conflicting attribution, cross-note write-ID reuse, relation resolution, or surviving batch contents. "
            "Inspect both copies and recover complete write logs before trusting either attribution.")


def extract_non_observation_residual(base_text: str, branch_note: NoteSnapshot) -> list[dict]:
    """Capture every post-base non-observation line with exact bytes and placement."""
    base_lines = base_text.splitlines(keepends=True)
    branch_lines = branch_note.text.splitlines(keepends=True)
    obs_lines = {obs.line for obs in branch_note.observations}
    residual: list[dict] = []
    obs_seen_after_base = 0
    for idx in range(len(base_lines) + 1, len(branch_lines) + 1):
        if idx in obs_lines:
            obs_seen_after_base += 1
        else:
            residual.append({
                "line": idx,
                "after_post_base_observations": obs_seen_after_base,
                "raw": branch_lines[idx - 1],
            })
    return residual


def extract_freeform_prose_from_new_note(branch_note: NoteSnapshot) -> list[dict]:
    """For a one-sided newly created note, capture any non-observation freeform prose
    outside standard Exograph YAML frontmatter and initial H1 title heading."""
    lines = branch_note.text.splitlines(keepends=True)
    obs_lines = {obs.line for obs in branch_note.observations}
    start_idx = 0
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                start_idx = i + 1
                break
    seen_title = False
    obs_seen = 0
    prose: list[dict] = []
    for idx in range(start_idx + 1, len(lines) + 1):
        if idx in obs_lines:
            obs_seen += 1
            continue
        raw = lines[idx - 1]
        stripped = raw.strip()
        if obs_seen == 0:
            if not stripped:
                continue
            if not seen_title and stripped.startswith("# "):
                seen_title = True
                continue
        if stripped:
            prose.append({
                "line": idx,
                "after_post_base_observations": obs_seen,
                "raw": raw,
            })
    return prose


def residual_signature(residual: list[dict]) -> list[tuple[int, str]]:
    return [(item["after_post_base_observations"], item["raw"]) for item in residual]


def check_non_observation_changes(
    base_note: NoteSnapshot | None,
    left_note: NoteSnapshot | None,
    right_note: NoteSnapshot | None,
    note_name: str,
    shared_keys: set[tuple[str, str, str, int]],
    covered_notes: set[str],
) -> list[dict]:
    """Detect non-observation prose, whitespace, placement, shared-write ordering (even
    with identical note bytes), one-sided freeform prose, or unexplained checksum changes."""
    if left_note is None and right_note is None:
        return []
    if left_note is None or right_note is None:
        present_branch, snap = ("left", left_note) if left_note is not None else ("right", right_note)
        assert snap is not None
        prose = extract_freeform_prose_from_new_note(snap)
        if prose:
            return [{
                "branch": present_branch,
                "vault": snap.vault,
                "note": note_name,
                "lines": [item["line"] for item in prose],
                "texts": [item["raw"] for item in prose],
                "placements": [item["after_post_base_observations"] for item in prose],
                "note_checksum": snap.checksum,
                "guidance": "One-sided related note contains additional freeform prose; review manually.",
            }]
        if note_name in covered_notes:
            return []
        return [{
            "branch": present_branch,
            "vault": snap.vault,
            "note": note_name,
            "lines": [],
            "texts": [],
            "placements": [],
            "note_checksum": snap.checksum,
            "guidance": "Related note exists on only one branch; review manually.",
        }]

    base_text = base_note.text if base_note is not None else ""
    base_checksum = base_note.checksum if base_note is not None else None

    left_res = extract_non_observation_residual(base_text, left_note)
    right_res = extract_non_observation_residual(base_text, right_note)
    left_sig = residual_signature(left_res)
    right_sig = residual_signature(right_res)

    left_shared_order = [
        (o.write_id, o.batch_index, o.line_id, o.raw_line)
        for o in left_note.observations
        if (o.vault, o.note, o.write_id, o.batch_index) in shared_keys
    ]
    right_shared_order = [
        (o.write_id, o.batch_index, o.line_id, o.raw_line)
        for o in right_note.observations
        if (o.vault, o.note, o.write_id, o.batch_index) in shared_keys
    ]

    changes: list[dict] = []
    if left_sig != right_sig:
        for branch_name, snap, res in (("left", left_note, left_res), ("right", right_note, right_res)):
            if res:
                changes.append({
                    "branch": branch_name,
                    "vault": snap.vault,
                    "note": note_name,
                    "lines": [item["line"] for item in res],
                    "texts": [item["raw"] for item in res],
                    "placements": [item["after_post_base_observations"] for item in res],
                    "note_checksum": snap.checksum,
                    "guidance": "Non-observation text or whitespace changed between branches; review manually.",
                })
    elif left_shared_order != right_shared_order:
        # Check ordering independently of byte equality so reordered identical-body writes
        # under distinct write_ids never report no_divergence.
        for branch_name, snap, order in (
            ("left", left_note, left_shared_order),
            ("right", right_note, right_shared_order),
        ):
            changes.append({
                "branch": branch_name,
                "vault": snap.vault,
                "note": note_name,
                "lines": [],
                "texts": [],
                "placements": [],
                "write_order": [f"{wid}:{bidx}" for wid, bidx, _, _ in order],
                "note_checksum": snap.checksum,
                "guidance": "Shared-write ordering or raw lines differ between branches; review manually.",
            })
    elif left_note.checksum != right_note.checksum:
        all_shared_left = len(left_shared_order) == len(left_note.observations)
        all_shared_right = len(right_shared_order) == len(right_note.observations)
        if (all_shared_left and all_shared_right) or note_name not in covered_notes:
            for branch_name, snap in (("left", left_note), ("right", right_note)):
                if base_checksum is None or snap.checksum != base_checksum:
                    changes.append({
                        "branch": branch_name,
                        "vault": snap.vault,
                        "note": note_name,
                        "lines": [],
                        "texts": [],
                        "placements": [],
                        "note_checksum": snap.checksum,
                        "guidance": "Note bytes or related-note contents differ between branches; review manually.",
                    })

    changes.sort(key=lambda item: (
        item["vault"],
        item["note"],
        item["note_checksum"],
        item["placements"],
        item["texts"],
        item.get("write_order", []),
    ))
    return changes


def collect_in_scope_observations(
    copy: StagedCopy,
    target_note_name: str,
) -> tuple[list[Observation], dict[tuple[str, int], list[RelationEdge]]]:
    """Return all observations in the target note AND all observations in every discovered
    incoming related note so related-note additions, duplicate writes, missing write logs,
    and unresolved pointers are never silently skipped."""
    assert copy.target_note is not None
    rels_by_source: dict[tuple[str, int], list[RelationEdge]] = defaultdict(list)
    for rel in all_copy_relations(copy):
        rels_by_source[(rel.from_note, rel.from_line)].append(rel)

    in_scope: list[Observation] = list(copy.target_note.observations)
    for rel_note_name in sorted(copy.related_notes):
        snap = copy.related_notes[rel_note_name]
        if snap is None:
            continue
        in_scope.extend(snap.observations)
    return in_scope, rels_by_source


def build_endorsement_target(
    *,
    obs: Observation,
    target_obs: Observation,
    branch: str | None = None,
    origin: str | None = None,
    historical_base_resolution: bool = False,
) -> dict:
    if target_obs.write_id is None:
        raise WithheldError(
            "incomplete_lineage",
            "endorsed target observation lacks a valid write_id",
            incomplete=[incomplete_entry(target_obs)],
        )
    record: dict[str, object] = {
        "endorsement_vault": obs.vault,
        "endorsement_note": obs.note,
        "endorsement_line_id": obs.line_id,
        "endorsement_write_id": obs.write_id,
        "endorsement_provenance": obs.provenance,
        "endorsement_evidence": obs.evidence,
        "author": obs.author,
        "endorsed_revision_vault": target_obs.vault,
        "endorsed_revision_note": target_obs.note,
        "endorsed_revision_line_id": target_obs.line_id,
        "endorsed_revision_write_id": target_obs.write_id,
        "endorsed_revision_author": target_obs.author,
        "endorsed_revision_evidence": target_obs.evidence,
        "applies_only_to_endorsed_revision": True,
    }
    if obs.written is not None:
        record["endorsement_written"] = obs.written
    if obs.date is not None:
        record["endorsement_date"] = obs.date
    if obs.unsourced is not None:
        record["endorsement_unsourced"] = obs.unsourced
    if branch is not None:
        record["branch"] = branch
    if origin is not None:
        record["origin"] = origin
    if historical_base_resolution:
        record["historical_base_resolution"] = True
    return record


def endorsement_target_sort_key(item: dict) -> tuple:
    return (
        item["endorsement_vault"],
        item["endorsement_note"],
        item["endorsement_write_id"] or "",
        item["endorsement_line_id"],
        item["endorsed_revision_vault"],
        item["endorsed_revision_note"],
        item["endorsed_revision_write_id"] or "",
        item["endorsed_revision_line_id"],
        canonical_json(without_branch(item)),
    )


def location_branch_metadata(obs: Observation) -> dict:
    meta: dict[str, object] = {
        "line": obs.line,
        "note_checksum": obs.note_checksum,
        "text": obs.raw_line,
        "anchors": obs.anchors,
        "pointers": obs.pointers,
        "sources": obs.sources,
        "superseded_by": obs.superseded_by,
    }
    if obs.valid is not None:
        meta["valid"] = obs.valid
    unresolved = [p for p in obs.pointers if not p.get("resolved")]
    if unresolved:
        meta["unresolved_pointers"] = unresolved
    if any(a.get("drift") == "unresolved" for a in obs.anchors):
        meta["anchor_status"] = "unresolved"
    return meta


def build_shared_entry(
    origin: str,
    base_o: Observation | None,
    left_o: Observation,
    right_o: Observation,
) -> dict:
    locations: dict[str, dict] = {
        "left": location_branch_metadata(left_o),
        "right": location_branch_metadata(right_o),
    }
    if base_o is not None:
        locations["base"] = location_branch_metadata(base_o)
    data: dict[str, object] = {
        "origin": origin,
        "vault": left_o.vault,
        "note": left_o.note,
        "line_id": left_o.line_id,
        "write_id": left_o.write_id,
        "batch_index": left_o.batch_index,
        "category": left_o.category,
        "provenance": left_o.provenance,
        "author": left_o.author,
        "evidence": left_o.evidence,
        "evidence_count": len(left_o.evidence),
        "evidence_visibility": "scoped_to_reader",
        "locations": locations,
    }
    if left_o.written is not None:
        data["written"] = left_o.written
    if left_o.date is not None:
        data["date"] = left_o.date
    if left_o.unsourced is not None:
        data["unsourced"] = left_o.unsourced

    # Populate top-level raw text and contextual fields ONLY when both branches match,
    # so reversing --left and --right never changes top-level fields.
    differs = False
    if left_o.raw_line == right_o.raw_line:
        data["text"] = left_o.raw_line
    else:
        differs = True
    for attr in ("anchors", "pointers", "sources", "superseded_by"):
        l_val = getattr(left_o, attr)
        r_val = getattr(right_o, attr)
        if l_val == r_val:
            data[attr] = l_val
        else:
            differs = True
    if left_o.valid == right_o.valid:
        if left_o.valid is not None:
            data["valid"] = left_o.valid
    else:
        differs = True
    if left_o.pointers == right_o.pointers:
        unresolved = [p for p in left_o.pointers if not p.get("resolved")]
        if unresolved:
            data["unresolved_pointers"] = unresolved
    if left_o.anchors == right_o.anchors and any(a.get("drift") == "unresolved" for a in left_o.anchors):
        data["anchor_status"] = "unresolved"
    if differs:
        data["branch_metadata_differs"] = True
    return data


def relation_signature(
    obs: Observation,
    rels_by_src: dict[tuple[str, int], list[RelationEdge]],
    notes_by_line: dict[str, dict[int, Observation]],
    copy_all_batches: dict[str, list[Observation]],
) -> tuple:
    """Include full destination observation identity and destination batch contents
    so tampering with an endorsed or referenced destination never passes as a shared relation."""
    sigs = []
    for rel in rels_by_src.get((obs.note, obs.line), []):
        dst = notes_by_line.get(rel.to_note, {}).get(rel.to_line)
        dst_batch = (
            tuple(x.identity_tuple() for x in copy_all_batches.get(dst.write_id, []))
            if dst is not None and dst.write_id is not None
            else None
        )
        sigs.append((
            rel.relation,
            rel.to_vault,
            rel.to_note,
            rel.to_line_id,
            dst.identity_tuple() if dst is not None else None,
            dst_batch,
        ))
    sigs.sort()
    return tuple(sigs)


def relation_targets_clean_batches(
    obs: Observation,
    rels_by_src: dict[tuple[str, int], list[RelationEdge]],
    notes_by_line: dict[str, dict[int, Observation]],
    copy_all_batches: dict[str, list[Observation]],
) -> bool:
    """Require every outgoing relation target to belong to a clean single-author, single-note batch."""
    for rel in rels_by_src.get((obs.note, obs.line), []):
        dst = notes_by_line.get(rel.to_note, {}).get(rel.to_line)
        if dst is None or dst.write_id is None:
            return False
        dst_batch = copy_all_batches.get(dst.write_id, [])
        if not dst_batch or not batch_has_single_author(dst_batch) or not batch_is_single_note(dst_batch):
            return False
    return True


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
        raise WithheldError("missing_target_note")
    assert base.target_note is not None and left.target_note is not None and right.target_note is not None

    # 2. Validate every incoming and outgoing relation edge binds to real, read, same-vault observations.
    rel_errors: list[str] = []
    for copy in (base, left, right):
        validate_copy_relations(copy, target_vault, target_note_name, rel_errors)
    if rel_errors:
        raise WithheldError(rel_errors)

    # 3. Verify common ancestor across target note, base related notes, AND base outgoing target notes
    #    without branch-order bias.
    ancestor_reasons: list[str] = []
    ancestor_incomplete: list[dict] = []
    collect_note_ancestor_errors(
        base.target_note,
        left.target_note,
        right.target_note,
        require_observations=True,
        reasons=ancestor_reasons,
        incomplete=ancestor_incomplete,
    )
    all_related_names = sorted(set(base.related_notes) | set(left.related_notes) | set(right.related_notes))
    all_outgoing_names = sorted(
        set(base.outgoing_target_notes) | set(left.outgoing_target_notes) | set(right.outgoing_target_notes)
    )
    checked_ancestor_notes: set[str] = {target_note_name}
    for rname in all_related_names:
        if rname in checked_ancestor_notes:
            continue
        checked_ancestor_notes.add(rname)
        b_rel = base.related_notes.get(rname)
        if b_rel is not None:
            had_base_rel = any(rel.from_note == rname for rel in base.incoming_relations)
            collect_note_ancestor_errors(
                b_rel,
                left.related_notes.get(rname),
                right.related_notes.get(rname),
                require_observations=had_base_rel,
                reasons=ancestor_reasons,
                incomplete=ancestor_incomplete,
            )
    for oname in all_outgoing_names:
        if oname in checked_ancestor_notes:
            continue
        checked_ancestor_notes.add(oname)
        b_out = base.outgoing_target_notes.get(oname)
        if b_out is not None:
            had_base_out = any(rel.to_note == oname for rel in base.outgoing_relations)
            collect_note_ancestor_errors(
                b_out,
                left.outgoing_target_notes.get(oname),
                right.outgoing_target_notes.get(oname),
                require_observations=had_base_out,
                reasons=ancestor_reasons,
                incomplete=ancestor_incomplete,
            )

    # Full-note batches across ALL read notes (target + incoming related + outgoing targets, deduplicated)
    # so cross-note write_id reuse is detected regardless of which note is selected as --note.
    def all_batches(copy: StagedCopy) -> dict[str, list[Observation]]:
        grouped: dict[str, list[Observation]] = defaultdict(list)
        notes_map = copy_note_map(copy)
        for name in sorted(notes_map):
            for obs in notes_map[name].observations:
                if obs.write_id is not None:
                    grouped[obs.write_id].append(obs)
        return grouped

    base_all_batches = all_batches(base)
    for b_batch in base_all_batches.values():
        if not batch_is_single_note(b_batch) or not batch_has_single_author(b_batch):
            ancestor_reasons.append("unverified_ancestor")

    if ancestor_reasons:
        ancestor_incomplete.sort(key=lambda item: (
            item["vault"], item["note"], item["line"], item["line_id"], item["branch"]
        ))
        raise WithheldError(ancestor_reasons, incomplete=ancestor_incomplete)

    # 4. Collect all observations in target note and all discovered related notes, and verify
    #    complete write lineage on all in-scope observations and all relation endpoints.
    base_obs, base_rels_by_src = collect_in_scope_observations(base, target_note_name)
    left_obs, left_rels_by_src = collect_in_scope_observations(left, target_note_name)
    right_obs, right_rels_by_src = collect_in_scope_observations(right, target_note_name)

    notes_by_branch_line = {
        role: {name: snap.by_line() for name, snap in copy_note_map(copy).items()}
        for role, copy in (("base", base), ("left", left), ("right", right))
    }

    incomplete: list[dict] = []
    seen_incomplete: set[tuple[str, str, str, int, str]] = set()

    def record_incomplete(obs: Observation) -> None:
        key = (obs.role, obs.vault, obs.note, obs.line, obs.line_id)
        if key not in seen_incomplete:
            seen_incomplete.add(key)
            incomplete.append(incomplete_entry(obs))

    # Every observation of every note read on a branch, whether or not a relation touches it:
    # an outgoing target note with an unlogged line is missing data, not a clean negative result.
    for copy in (left, right):
        for snap in copy_note_map(copy).values():
            for obs in snap.observations:
                if not obs.has_complete_lineage():
                    record_incomplete(obs)
    for role, copy in (("base", base), ("left", left), ("right", right)):
        for rel in all_copy_relations(copy):
            src_obs = notes_by_branch_line[role].get(rel.from_note, {}).get(rel.from_line)
            dst_obs = notes_by_branch_line[role].get(rel.to_note, {}).get(rel.to_line)
            if src_obs is not None and not src_obs.has_complete_lineage():
                record_incomplete(src_obs)
            if dst_obs is not None and not dst_obs.has_complete_lineage():
                record_incomplete(dst_obs)
    if incomplete:
        incomplete.sort(key=lambda item: (item["vault"], item["note"], item["line"], item["line_id"], item["branch"]))
        raise WithheldError("incomplete_lineage", incomplete=incomplete)

    rels_by_branch = {"left": left_rels_by_src, "right": right_rels_by_src}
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

    # Build author-per-body index across ALL in-scope observations (including shared history)
    # so incompatible attribution between two shared writes or against base is always caught.
    all_authors_by_body: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for obs in left_obs + right_obs:
        all_authors_by_body[(obs.vault, obs.note, obs.body)].add(canonical_json(obs.author))
    base_authors_by_body: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for obs in base_obs:
        base_authors_by_body[(obs.vault, obs.note, obs.body)].add(canonical_json(obs.author))

    in_scope_write_ids = sorted({o.write_id for o in base_obs + left_obs + right_obs if o.write_id is not None})
    shared_keys: set[tuple[str, str, str, int]] = set()
    shared_occurrences: list[dict] = []
    shared_by_key: dict[tuple[str, str, str, int], dict] = {}
    conflicts: list[dict] = []
    conflicted_branch_obs: set[tuple[str, str, str, int]] = set()  # (branch, vault, note, line)

    def emit_conflicting_attribution(
        wid: str,
        l_full: list[Observation],
        r_full: list[Observation],
        *,
        duplicate_body: bool = False,
    ) -> None:
        l_in = [o for o in left_obs if o.write_id == wid]
        r_in = [o for o in right_obs if o.write_id == wid]
        b_in = [o for o in base_obs if o.write_id == wid]
        batch_sig = {
            "left": (len(l_full), tuple((x.note, x.body, canonical_json(x.author)) for x in l_full)),
            "right": (len(r_full), tuple((x.note, x.body, canonical_json(x.author)) for x in r_full)),
        }
        raw_entries: list[dict] = []
        raw_endorsement_targets: list[dict] = []
        base_endorsed_obs: list[Observation] = []

        # Preserve verified historical base endorsement pins even if both branches lost resolution.
        for b_o in b_in:
            for rel in base_rels_by_src.get((b_o.note, b_o.line), []):
                if rel.relation == "endorses":
                    b_target = notes_by_branch_line["base"].get(rel.to_note, {}).get(rel.to_line)
                    if b_target is not None:
                        base_endorsed_obs.append(b_target)
                        raw_endorsement_targets.append(build_endorsement_target(
                            obs=b_o,
                            target_obs=b_target,
                            origin="common_snapshot",
                            historical_base_resolution=True,
                        ))

        for o in l_in + r_in:
            conflicted_branch_obs.add((o.role, o.vault, o.note, o.line))
            obs_rels = rels_by_branch[o.role].get((o.note, o.line), [])
            rel_name = obs_rels[0].relation if len(obs_rels) == 1 else None
            raw_entries.append({
                "branch": o.role,
                "relation": rel_name,
                "occurrence": o.to_dict(),
            })
            for rel in obs_rels:
                if rel.relation == "endorses":
                    target_obs = notes_by_branch_line[o.role].get(rel.to_note, {}).get(rel.to_line)
                    assert target_obs is not None
                    raw_endorsement_targets.append(build_endorsement_target(
                        obs=o,
                        target_obs=target_obs,
                        branch=o.role,
                    ))

        def entry_sort_key(e: dict) -> tuple:
            b = e["branch"]
            return (
                e["occurrence"]["vault"],
                e["occurrence"]["note"],
                e["occurrence"]["write_id"] or "",
                e["occurrence"]["line_id"],
                canonical_json(without_branch(e)),
                batch_sig[b] if b in batch_sig else (),
            )

        entries = collapse_indistinguishable_branch_pairs(raw_entries, entry_sort_key)
        endorsement_targets = collapse_indistinguishable_branch_pairs(
            raw_endorsement_targets, endorsement_target_sort_key
        )

        # If a verified single base predecessor was endorsed, surface it on the conflict too.
        pred_obj = None
        if len({o.identity_tuple() for o in base_endorsed_obs}) == 1 and base_endorsed_obs:
            p = base_endorsed_obs[0]
            pred_obj = {
                "vault": p.vault,
                "note": p.note,
                "line_id": p.line_id,
                "write_id": p.write_id,
                "category": p.category,
                "provenance": p.provenance,
                "text": p.raw_line,
                "author": p.author,
                "evidence": p.evidence,
                "in_common_snapshot": True,
            }

        conflicts.append({
            "conflict_kind": "conflicting_attribution",
            "predecessor": pred_obj,
            "duplicate_body_across_writes": duplicate_body,
            "existing_predecessor_endorsements": [],
            "entries": entries,
            "proposed_review": {
                "decision_required": True,
                "never_retarget_endorsement": True,
                "endorsement_targets": endorsement_targets,
                "summary": conflict_summary("conflicting_attribution", pred_obj["line_id"] if pred_obj else None),
            },
        })

    for wid in in_scope_write_ids:
        in_base = wid in base_all_batches
        l_full = left_all_batches.get(wid, [])
        r_full = right_all_batches.get(wid, [])

        # Any write_id spanning multiple authors OR multiple notes (including outgoing targets)
        # is conflicting_attribution.
        if (
            (l_full and (not batch_has_single_author(l_full) or not batch_is_single_note(l_full)))
            or (r_full and (not batch_has_single_author(r_full) or not batch_is_single_note(r_full)))
        ):
            emit_conflicting_attribution(wid, l_full, r_full)
            continue

        if in_base:
            b_full = base_all_batches[wid]
            b_rels = [
                relation_signature(x, base_rels_by_src, notes_by_branch_line["base"], base_all_batches)
                for x in b_full
            ]
            base_body_ok = all(len(base_authors_by_body[(x.vault, x.note, x.body)]) <= 1 for x in b_full)
            l_match = (
                len(l_full) == len(b_full)
                and all(same_observation_identity(x, y) for x, y in zip(b_full, l_full))
                and [
                    relation_signature(x, left_rels_by_src, notes_by_branch_line["left"], left_all_batches)
                    for x in l_full
                ] == b_rels
                and all(
                    relation_targets_clean_batches(x, left_rels_by_src, notes_by_branch_line["left"], left_all_batches)
                    for x in l_full
                )
            )
            r_match = (
                len(r_full) == len(b_full)
                and all(same_observation_identity(x, y) for x, y in zip(b_full, r_full))
                and [
                    relation_signature(x, right_rels_by_src, notes_by_branch_line["right"], right_all_batches)
                    for x in r_full
                ] == b_rels
                and all(
                    relation_targets_clean_batches(x, right_rels_by_src, notes_by_branch_line["right"], right_all_batches)
                    for x in r_full
                )
            )
            if base_body_ok and l_match and r_match:
                for key, b_o in sorted(base_obs_by_key.items()):
                    if key[2] != wid:
                        continue
                    l_o = left_obs_by_key.get(key)
                    r_o = right_obs_by_key.get(key)
                    if l_o is None or r_o is None:
                        raise WithheldError("unverified_ancestor")
                    shared_keys.add(key)
                    entry = build_shared_entry("common_snapshot", b_o, l_o, r_o)
                    shared_occurrences.append(entry)
                    shared_by_key[key] = entry
                continue
            emit_conflicting_attribution(wid, l_full, r_full, duplicate_body=not base_body_ok)
            continue

        if l_full and r_full:
            body_author_ok = all(len(all_authors_by_body[(o.vault, o.note, o.body)]) <= 1 for o in l_full)
            consistent = (
                len(l_full) == len(r_full)
                and all(same_observation_identity(x, y) for x, y in zip(l_full, r_full))
                and all(
                    relation_signature(x, left_rels_by_src, notes_by_branch_line["left"], left_all_batches)
                    == relation_signature(y, right_rels_by_src, notes_by_branch_line["right"], right_all_batches)
                    for x, y in zip(l_full, r_full)
                )
                and all(
                    relation_targets_clean_batches(x, left_rels_by_src, notes_by_branch_line["left"], left_all_batches)
                    for x in l_full
                )
                and all(
                    relation_targets_clean_batches(y, right_rels_by_src, notes_by_branch_line["right"], right_all_batches)
                    for y in r_full
                )
            )
            if consistent and body_author_ok:
                for l_o, r_o in zip(l_full, r_full):
                    key = (l_o.vault, l_o.note, wid, l_o.batch_index)
                    if key in left_obs_by_key and key in right_obs_by_key:
                        shared_keys.add(key)
                        entry = build_shared_entry("post_base_shared_write", None, l_o, r_o)
                        shared_occurrences.append(entry)
                        shared_by_key[key] = entry
            else:
                emit_conflicting_attribution(wid, l_full, r_full, duplicate_body=not body_author_ok)

    shared_occurrences.sort(key=lambda item: (
        item["vault"],
        item["note"],
        0 if item["origin"] == "common_snapshot" else 1,
        item["write_id"],
        item["batch_index"],
        item["line_id"],
    ))

    # Map branch-local (branch, vault, note, line) -> canonical key of every verified shared
    # observation in every note read: the subject note, discovered related notes and outgoing
    # target notes. An observation is a verified predecessor when it is the same on both branches
    # and its write batch is clean (one author, one note) and the same on both branches. That holds
    # for every shared occurrence, and also for the members of a batch reported above as
    # conflicting_attribution only because of a relation or a repeated body: relations that
    # target such a member still meet on a common predecessor.
    shared_loc_to_key: dict[tuple[str, str, str, int], tuple[str, str, str, int]] = {}
    predecessor_by_key: dict[tuple[str, str, str, int], dict] = {}
    predecessor_obs_by_key: dict[tuple[str, str, str, int], Observation] = {}

    base_notes = copy_note_map(base)
    left_notes = copy_note_map(left)
    right_notes = copy_note_map(right)
    for nname in sorted(set(left_notes) & set(right_notes)):
        b_note = base_notes.get(nname)
        l_note = left_notes[nname]
        r_note = right_notes[nname]
        base_prefix_ok = (
            b_note is not None
            and is_text_prefix(b_note.text, l_note.text)
            and is_text_prefix(b_note.text, r_note.text)
        )
        b_by_key = (
            {(o.vault, o.note, o.write_id, o.batch_index): o for o in b_note.observations if o.has_complete_lineage()}
            if base_prefix_ok and b_note is not None else {}
        )
        l_by_key = {(o.vault, o.note, o.write_id, o.batch_index): o for o in l_note.observations if o.has_complete_lineage()}
        r_by_key = {(o.vault, o.note, o.write_id, o.batch_index): o for o in r_note.observations if o.has_complete_lineage()}
        for key in sorted(set(l_by_key) & set(r_by_key)):
            l_o, r_o = l_by_key[key], r_by_key[key]
            assert l_o.write_id is not None
            l_batch = left_all_batches.get(l_o.write_id, [])
            r_batch = right_all_batches.get(l_o.write_id, [])
            if (
                not same_observation_identity(l_o, r_o)
                or not batch_has_single_author(l_batch)
                or not batch_is_single_note(l_batch)
                or not batch_has_single_author(r_batch)
                or not batch_is_single_note(r_batch)
                or len(l_batch) != len(r_batch)
                or any(not same_observation_identity(x, y) for x, y in zip(l_batch, r_batch))
            ):
                continue
            entry = shared_by_key.get(key)
            if entry is None:
                b_o = b_by_key.get(key)
                in_common = b_o is not None and same_observation_identity(b_o, l_o)
                origin = "common_snapshot" if in_common else "post_base_shared_write"
                entry = build_shared_entry(origin, b_o if in_common else None, l_o, r_o)
            shared_loc_to_key[("left", l_o.vault, l_o.note, l_o.line)] = key
            shared_loc_to_key[("right", r_o.vault, r_o.note, r_o.line)] = key
            predecessor_by_key[key] = entry
            predecessor_obs_by_key[key] = l_o

    # Track shared endorsements that resolve to the exact same shared predecessor on BOTH branches.
    shared_endorsements_by_pred: dict[tuple[str, str, str, int], list[dict]] = defaultdict(list)
    for key in sorted(shared_keys):
        l_o = left_obs_by_key.get(key)
        r_o = right_obs_by_key.get(key)
        if l_o is None or r_o is None:
            continue
        left_pred_keys = {
            shared_loc_to_key[("left", rel.to_vault, rel.to_note, rel.to_line)]
            for rel in left_rels_by_src.get((l_o.note, l_o.line), [])
            if rel.relation == "endorses"
            and ("left", rel.to_vault, rel.to_note, rel.to_line) in shared_loc_to_key
        }
        right_pred_keys = {
            shared_loc_to_key[("right", rel.to_vault, rel.to_note, rel.to_line)]
            for rel in right_rels_by_src.get((r_o.note, r_o.line), [])
            if rel.relation == "endorses"
            and ("right", rel.to_vault, rel.to_note, rel.to_line) in shared_loc_to_key
        }
        for pred_key in sorted(left_pred_keys & right_pred_keys):
            pred_obs = predecessor_obs_by_key[pred_key]
            shared_endorsements_by_pred[pred_key].append(build_endorsement_target(
                obs=l_o,
                target_obs=pred_obs,
                origin=shared_by_key[key]["origin"],
            ))
    for pred_key in shared_endorsements_by_pred:
        shared_endorsements_by_pred[pred_key].sort(key=endorsement_target_sort_key)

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

    # 5. Collect new branch-local relations targeting shared predecessors (target or outgoing).
    pred_actions: dict[tuple[str, str, str, int], list[tuple[str, str, Observation]]] = defaultdict(list)
    for obs in branch_local:
        for rel in rels_by_branch[obs.role].get((obs.note, obs.line), []):
            pred_key = shared_loc_to_key.get((obs.role, rel.to_vault, rel.to_note, rel.to_line))
            if pred_key is not None:
                pred_actions[pred_key].append((obs.role, rel.relation, obs))

    def predecessor_summary(pred_key: tuple[str, str, str, int]) -> dict:
        pred_entry = predecessor_by_key[pred_key]
        summary: dict[str, object] = {
            "vault": pred_entry["vault"],
            "note": pred_entry["note"],
            "line_id": pred_entry["line_id"],
            "write_id": pred_entry["write_id"],
            "category": pred_entry["category"],
            "provenance": pred_entry["provenance"],
            "author": pred_entry["author"],
            "evidence": pred_entry["evidence"],
            "in_common_snapshot": pred_entry["origin"] == "common_snapshot",
        }
        if "text" in pred_entry:
            summary["text"] = pred_entry["text"]
        return summary

    for pred_key in sorted(pred_actions):
        actions = pred_actions[pred_key]
        left_acts = [a for a in actions if a[0] == "left"]
        right_acts = [a for a in actions if a[0] == "right"]
        left_rel_types = {a[1] for a in left_acts}
        right_rel_types = {a[1] for a in right_acts}
        ckind = classify_predecessor_conflict(left_rel_types, right_rel_types)
        if ckind is None:
            continue

        pred_entry = predecessor_by_key[pred_key]
        left_bodies = {a[2].body for a in left_acts}
        right_bodies = {a[2].body for a in right_acts}
        dup_body = bool(left_bodies & right_bodies)

        raw_entries = []
        raw_endorsement_targets = list(shared_endorsements_by_pred.get(pred_key, []))
        pinned: set[tuple[str, str, int, str, int]] = set()
        replaced_preds = {pred_key}
        for branch_name, rel_name, obs in actions:
            conflicted_branch_obs.add((obs.role, obs.vault, obs.note, obs.line))
            raw_entries.append({
                "branch": branch_name,
                "relation": rel_name,
                "occurrence": obs.to_dict(),
            })
            # This conflict takes the observation out of the one-sided changes, so it carries
            # every pin a one-sided change would: each line the observation endorses, and the
            # shared endorsements of each other line it replaces, not only this predecessor's.
            for rel in rels_by_branch[obs.role].get((obs.note, obs.line), []):
                pin = (obs.role, obs.note, obs.line, rel.to_note, rel.to_line)
                if pin in pinned:
                    continue
                pinned.add(pin)
                if rel.relation == "endorses":
                    target_obs = notes_by_branch_line[obs.role].get(rel.to_note, {}).get(rel.to_line)
                    assert target_obs is not None
                    raw_endorsement_targets.append(build_endorsement_target(
                        obs=obs,
                        target_obs=target_obs,
                        branch=branch_name,
                    ))
                elif rel.relation == "supersedes":
                    other_key = shared_loc_to_key.get((obs.role, rel.to_vault, rel.to_note, rel.to_line))
                    if other_key is not None and other_key not in replaced_preds:
                        replaced_preds.add(other_key)
                        raw_endorsement_targets.extend(shared_endorsements_by_pred.get(other_key, []))

        entries = collapse_indistinguishable_branch_pairs(
            raw_entries,
            lambda e: (
                e["occurrence"]["vault"],
                e["occurrence"]["note"],
                e["occurrence"]["write_id"] or "",
                e["occurrence"]["line_id"],
                canonical_json(without_branch(e)),
            ),
        )
        endorsement_targets = collapse_indistinguishable_branch_pairs(
            raw_endorsement_targets, endorsement_target_sort_key
        )

        conflicts.append({
            "conflict_kind": ckind,
            "predecessor": predecessor_summary(pred_key),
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

    # 5b. A branch-local relation whose destination belongs to a write batch with more than one
    #     author or more than one note is conflicting_attribution, as it is for base and shared
    #     writes: never an ordinary one-sided change, and its pin never an ordinary endorsement.
    all_batches_by_branch = {"left": left_all_batches, "right": right_all_batches}
    citing_by_batch: dict[tuple[str, str], list[Observation]] = defaultdict(list)
    for obs in branch_local:
        for rel in rels_by_branch[obs.role].get((obs.note, obs.line), []):
            dst = notes_by_branch_line[obs.role].get(rel.to_note, {}).get(rel.to_line)
            assert dst is not None and dst.write_id is not None
            dst_batch = all_batches_by_branch[obs.role].get(dst.write_id, [])
            if batch_has_single_author(dst_batch) and batch_is_single_note(dst_batch):
                continue
            citing = citing_by_batch[(dst.vault, dst.write_id)]
            if all(seen is not obs for seen in citing):
                citing.append(obs)

    for batch_key in sorted(citing_by_batch):
        raw_entries = []
        raw_endorsement_targets = []
        for obs in citing_by_batch[batch_key]:
            conflicted_branch_obs.add((obs.role, obs.vault, obs.note, obs.line))
            obs_rels = rels_by_branch[obs.role].get((obs.note, obs.line), [])
            raw_entries.append({
                "branch": obs.role,
                "relation": obs_rels[0].relation if len(obs_rels) == 1 else None,
                "occurrence": obs.to_dict(),
            })
            for rel in obs_rels:
                if rel.relation == "endorses":
                    target_obs = notes_by_branch_line[obs.role].get(rel.to_note, {}).get(rel.to_line)
                    assert target_obs is not None
                    raw_endorsement_targets.append(build_endorsement_target(
                        obs=obs,
                        target_obs=target_obs,
                        branch=obs.role,
                    ))
        conflicts.append({
            "conflict_kind": "conflicting_attribution",
            "predecessor": None,
            "duplicate_body_across_writes": False,
            "existing_predecessor_endorsements": [],
            "entries": collapse_indistinguishable_branch_pairs(
                raw_entries,
                lambda e: (
                    e["occurrence"]["vault"],
                    e["occurrence"]["note"],
                    e["occurrence"]["write_id"] or "",
                    e["occurrence"]["line_id"],
                    canonical_json(without_branch(e)),
                ),
            ),
            "proposed_review": {
                "decision_required": True,
                "never_retarget_endorsement": True,
                "endorsement_targets": collapse_indistinguishable_branch_pairs(
                    raw_endorsement_targets, endorsement_target_sort_key
                ),
                "summary": conflict_summary("conflicting_attribution", None),
            },
        })

    # 6. Check remaining branch-local observations for duplicate-looking independent writes (#1262).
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
        incompat_author = len(all_authors_by_body[body_key]) > 1
        if sides != {"left", "right"} and not incompat_author:
            continue
        ckind = "conflicting_attribution" if incompat_author else "independent_duplicate_write"
        raw_entries = []
        raw_endorsement_targets = []
        shared_preds_hit: set[tuple[str, str, str, int]] = set()
        for obs in group:
            conflicted_branch_obs.add((obs.role, obs.vault, obs.note, obs.line))
            obs_rels = rels_by_branch[obs.role].get((obs.note, obs.line), [])
            rel_name = obs_rels[0].relation if len(obs_rels) == 1 else None
            raw_entries.append({
                "branch": obs.role,
                "relation": rel_name,
                "occurrence": obs.to_dict(),
            })
            for rel in obs_rels:
                pred_key = shared_loc_to_key.get((obs.role, rel.to_vault, rel.to_note, rel.to_line))
                if pred_key is not None:
                    shared_preds_hit.add(pred_key)
                if rel.relation == "endorses":
                    target_obs = notes_by_branch_line[obs.role].get(rel.to_note, {}).get(rel.to_line)
                    assert target_obs is not None
                    raw_endorsement_targets.append(build_endorsement_target(
                        obs=obs,
                        target_obs=target_obs,
                        branch=obs.role,
                    ))
        pred_obj = None
        existing_ends: list[dict] = []
        if len(shared_preds_hit) == 1:
            only_pred = next(iter(shared_preds_hit))
            pred_obj = predecessor_summary(only_pred)
            existing_ends = list(shared_endorsements_by_pred.get(only_pred, []))
            raw_endorsement_targets.extend(existing_ends)

        entries = collapse_indistinguishable_branch_pairs(
            raw_entries,
            lambda e: (
                e["occurrence"]["vault"],
                e["occurrence"]["note"],
                e["occurrence"]["write_id"] or "",
                e["occurrence"]["line_id"],
                canonical_json(without_branch(e)),
            ),
        )
        endorsement_targets = collapse_indistinguishable_branch_pairs(
            raw_endorsement_targets, endorsement_target_sort_key
        )
        conflicts.append({
            "conflict_kind": ckind,
            "predecessor": pred_obj,
            "duplicate_body_across_writes": True,
            "existing_predecessor_endorsements": existing_ends,
            "entries": entries,
            "proposed_review": {
                "decision_required": True,
                "never_retarget_endorsement": True,
                "endorsement_targets": endorsement_targets,
                "summary": conflict_summary(ckind, pred_obj["line_id"] if pred_obj else None),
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
                canonical_json(without_branch(e)),
            )
            for e in c["entries"]
        ),
        canonical_json(without_branch(c["proposed_review"])),
    ))

    # 7. Remaining branch-local observations are one-sided changes.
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
        endorsement_targets: list[dict] = []
        for rel in obs_rels:
            target_obs = notes_by_branch_line[obs.role].get(rel.to_note, {}).get(rel.to_line)
            assert target_obs is not None
            pred_key = shared_loc_to_key.get((obs.role, rel.to_vault, rel.to_note, rel.to_line))
            in_common = pred_key is not None and predecessor_by_key[pred_key]["origin"] == "common_snapshot"
            target_preds.append({
                "relation": rel.relation,
                "vault": rel.to_vault,
                "note": rel.to_note,
                "line_id": rel.to_line_id,
                "write_id": target_obs.write_id,
                "in_common_snapshot": in_common,
            })
            if rel.relation == "supersedes" and pred_key is not None:
                existing_endorsements.extend(shared_endorsements_by_pred.get(pred_key, []))
            if rel.relation == "endorses":
                endorsement_targets.append(build_endorsement_target(
                    obs=obs,
                    target_obs=target_obs,
                    branch=obs.role,
                ))

        target_preds.sort(key=lambda t: (t["relation"], t["vault"], t["note"], t["line_id"], t["write_id"] or ""))
        existing_endorsements.sort(key=endorsement_target_sort_key)
        endorsement_targets.sort(key=endorsement_target_sort_key)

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
            "endorsement_targets": endorsement_targets,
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
        canonical_json(without_branch(item)),
    ))

    # 8. Check for non-observation text, whitespace, ordering (including identical-body reorders),
    #    one-sided freeform prose, or unexplained checksum differences across target and related notes.
    covered_notes: set[str] = set()
    for c in conflicts:
        for e in c["entries"]:
            covered_notes.add(e["occurrence"]["note"])
    for item in one_sided_changes:
        covered_notes.add(item["occurrence"]["note"])

    non_obs_changes = check_non_observation_changes(
        base.target_note, left.target_note, right.target_note, target_note_name, shared_keys, covered_notes
    )
    for rname in all_related_names:
        non_obs_changes.extend(check_non_observation_changes(
            base.related_notes.get(rname),
            left.related_notes.get(rname),
            right.related_notes.get(rname),
            rname,
            shared_keys,
            covered_notes,
        ))
    non_obs_changes.sort(key=lambda item: (
        item["vault"],
        item["note"],
        item["note_checksum"],
        item["placements"],
        item["texts"],
        item.get("write_order", []),
    ))

    # 9. Build unified proposed_reviews with provenance and evidence.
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
            "endorsement_targets": item["endorsement_targets"],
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
            "read_only_inputs": True,
            "copies_modified": False,
            "evidence_scope": "reader_visible_only",
        },
    }


def withheld_report(
    reader: str,
    vault: str,
    note: str,
    reasons: list[str],
    detail: str,
    incomplete: list[dict] | None = None,
) -> dict:
    deduped = sorted(set(reasons))
    if "access_denied" in deduped:
        deduped = ["access_denied"]
        safe_detail = REASON_DETAILS["access_denied"]
        safe_incomplete: list[dict] = []
    else:
        safe_detail = detail or " ".join(REASON_DETAILS.get(r, r) for r in deduped)
        safe_incomplete = list(incomplete or [])
    return {
        "schema_version": SCHEMA_VERSION,
        "status": "withheld",
        "conclusions_withheld": True,
        "withheld_reasons": deduped,
        "withheld_detail": safe_detail,
        "reader": reader,
        "subject": {"vault": vault, "note": note},
        "ancestor": {"verified": False},
        "shared_occurrences": [],
        "one_sided_changes": [],
        "conflicts": [],
        "non_observation_changes": [],
        "proposed_reviews": [],
        "incomplete_lineage": safe_incomplete,
        "limitations": {
            "read_only_inputs": True,
            "copies_modified": False,
            "evidence_scope": "reader_visible_only",
        },
    }


def ignore_interrupts() -> None:
    for sig in INTERRUPTS:
        signal.signal(sig, signal.SIG_IGN)


@contextmanager
def private_scratch(base_tmp: Path):
    # Save dispositions BEFORE entering the protected block so even if handle_interrupt()
    # installs SIG_IGN before raising KeyboardInterrupt, original handlers are restored.
    previous = {sig: signal.getsignal(sig) for sig in INTERRUPTS}
    try:
        with tempfile.TemporaryDirectory(dir=base_tmp, prefix="exograph-branch-compare-") as work:
            try:
                yield Path(work)
            finally:
                ignore_interrupts()
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def compare_branches(
    binary: Path,
    person: str,
    base_root: Path | None,
    left_root: Path,
    right_root: Path,
    vault: str,
    note: str,
    *,
    scratch_base: Path = Path("/tmp"),
    mount_points: set[Path] | None = None,
) -> dict:
    require(bool(PERSON_RE.fullmatch(person)), "invalid_input", "invalid --as person identity")
    require(bool(VAULT_RE.fullmatch(vault)), "invalid_input", "invalid --vault name")
    validate_relative_path(note)

    if base_root is None:
        raise WithheldError("missing_ancestor", "explicit --base common snapshot is required")

    resolved_scratch = checked_path(scratch_base, reason="invalid_input")
    bin_path = checked_path(binary, reason="invalid_input")
    require(bin_path.is_file(), "invalid_input", "binary is not a regular file")

    base_path = checked_path(base_root, reason="missing_ancestor")
    left_path = checked_path(left_root, reason="invalid_input")
    right_path = checked_path(right_root, reason="invalid_input")

    require(base_path.is_dir(), "missing_ancestor", "base snapshot path is not a directory")
    require(left_path.is_dir() and right_path.is_dir(), "invalid_input", "branch copy is not a directory")
    require(not left_path.samefile(right_path), "invalid_input", "left and right refer to the same directory")

    distinct_roots = [left_path, right_path]
    if not base_path.samefile(left_path) and not base_path.samefile(right_path):
        distinct_roots.append(base_path)
    for root_dir in distinct_roots:
        require(root_dir != resolved_scratch and root_dir not in resolved_scratch.parents,
                "invalid_input", "input root cannot contain scratch directory")
    check_non_overlapping([bin_path, *distinct_roots])

    active_mounts = load_mount_points() if mount_points is None else mount_points

    with private_scratch(resolved_scratch) as scratch:
        runner = ExographRunner(bin_path, scratch, person, active_mounts)
        roots = {"base": base_path, "left": left_path, "right": right_path}

        # Phase 1: Probe access across all three copies before staging any vault.
        visible_by_role: dict[str, list[str]] = {}
        phase_reasons: list[str] = []
        for role, root_path in roots.items():
            try:
                visible_by_role[role] = runner.probe_access(root_path, role, vault)
            except WithheldError as exc:
                phase_reasons.extend(exc.reasons)
        if phase_reasons:
            raise WithheldError(phase_reasons)

        # Phase 2: Stage authorized copies and rebuild offline indexes across all three copies.
        staged_roots: dict[str, Path] = {}
        for role, root_path in roots.items():
            try:
                staged = runner.stage_authorized_copy(root_path, role, visible_by_role[role])
                runner.sync_and_verify(staged, role, visible_by_role[role])
                staged_roots[role] = staged
            except WithheldError as exc:
                phase_reasons.extend(exc.reasons)
        if phase_reasons:
            raise WithheldError(phase_reasons)

        # Phase 3: Read target note plus incoming and outgoing review relations on all three copies.
        target_by_role: dict[str, NoteSnapshot | None] = {}
        incoming_by_role: dict[str, list[RelationEdge]] = {}
        outgoing_by_role: dict[str, list[RelationEdge]] = {}
        related_note_names: set[str] = set()
        outgoing_target_names: set[str] = set()
        for role in ("base", "left", "right"):
            try:
                target_snap = runner.read_whole_note(
                    staged_roots[role], role, vault, note, visible_by_role[role]
                )
                target_by_role[role] = target_snap
                if target_snap is not None:
                    in_rels = runner.read_incoming_relations(
                        staged_roots[role], role, vault, note, visible_by_role[role]
                    )
                    out_rels = runner.read_outgoing_relations(
                        staged_roots[role], role, vault, note, visible_by_role[role]
                    )
                    incoming_by_role[role] = in_rels
                    outgoing_by_role[role] = out_rels
                    for rel in in_rels:
                        if rel.from_note != note:
                            related_note_names.add(rel.from_note)
                    for rel in out_rels:
                        if rel.to_note != note:
                            outgoing_target_names.add(rel.to_note)
                else:
                    incoming_by_role[role] = []
                    outgoing_by_role[role] = []
            except WithheldError as exc:
                phase_reasons.extend(exc.reasons)
        if phase_reasons:
            raise WithheldError(phase_reasons)

        # Phase 4: Read every discovered related note and outgoing target note across ALL THREE copies.
        copies: dict[str, StagedCopy] = {}
        for role in ("base", "left", "right"):
            rel_snaps: dict[str, NoteSnapshot | None] = {}
            out_snaps: dict[str, NoteSnapshot | None] = {}
            for rname in sorted(related_note_names):
                try:
                    rel_snaps[rname] = runner.read_whole_note(
                        staged_roots[role], role, vault, rname, visible_by_role[role]
                    )
                except WithheldError as exc:
                    phase_reasons.extend(exc.reasons)
            for oname in sorted(outgoing_target_names):
                if oname in rel_snaps:
                    out_snaps[oname] = rel_snaps[oname]
                    continue
                try:
                    out_snaps[oname] = runner.read_whole_note(
                        staged_roots[role], role, vault, oname, visible_by_role[role]
                    )
                except WithheldError as exc:
                    phase_reasons.extend(exc.reasons)
            # All observations of a discovered related note are compared, so its own review
            # relations count too, as far as they end in a note read here (itself included).
            read_names = {note} | related_note_names | outgoing_target_names
            related_rels: list[RelationEdge] = []
            for rname in sorted(related_note_names):
                if rel_snaps.get(rname) is None:
                    continue
                try:
                    related_rels.extend(
                        rel for rel in runner.read_outgoing_relations(
                            staged_roots[role], role, vault, rname, visible_by_role[role]
                        )
                        if rel.to_note in read_names
                    )
                except WithheldError as exc:
                    phase_reasons.extend(exc.reasons)
            copies[role] = StagedCopy(
                role=role,
                staged_root=staged_roots[role],
                visible_vaults=visible_by_role[role],
                target_note=target_by_role[role],
                incoming_relations=incoming_by_role[role],
                related_notes=rel_snaps,
                outgoing_relations=outgoing_by_role[role],
                outgoing_target_notes=out_snaps,
                related_relations=related_rels,
            )
        if phase_reasons:
            raise WithheldError(phase_reasons)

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
            reasons=exc.reasons,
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
            reasons=["invalid_input"],
            detail=REASON_DETAILS["invalid_input"],
        )
        print(json.dumps(report, indent=2, sort_keys=True))
        return 2

    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "no_divergence" else 1


if __name__ == "__main__":
    sys.exit(main())
