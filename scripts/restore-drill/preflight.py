#!/usr/bin/env python3
"""Preflight an extracted Exograph backup before running a restore rehearsal."""

import argparse
from collections import deque
from contextlib import contextmanager
from datetime import datetime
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

INTERRUPTS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
MAX_NOTE_BYTES = 8 * 1024 * 1024
MAX_LOG_FILE_BYTES = 64 * 1024 * 1024
MAX_ORDER = 1 << 53

PERSON_RE = re.compile(r"person:[a-z0-9][A-Za-z0-9-]*")
IDENTITY_RE = re.compile(r"(person|agent):[a-z0-9][A-Za-z0-9-]*")
VAULT_RE = re.compile(r"org|(team|person|agent)/[a-z0-9][A-Za-z0-9-]*")
CHECKSUM_RE = re.compile(r"sha256:[a-f0-9]{64}")
OID_RE = re.compile(r"[a-f0-9]{40}")
VAULT_HEAD_RE = re.compile(r"[a-f0-9]{40}(?:[a-f0-9]{24})?")
AUTHOR_ID_RE = re.compile(r"[a-f0-9]{8}")
SESSION_RE = re.compile(r"[a-f0-9]{12}")
WRITE_ID_RE = re.compile(r"([a-f0-9]{12})\.([1-9][0-9]*)")
EXO_TEMP_RE = re.compile(r"^\..+\.(?:[a-f0-9]{12}|author)-[a-f0-9]{16}\.tmp$")
STAMP_RE = re.compile(
    r"\(by:[^\s@()]+@([a-f0-9]{8}) [0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?\)"
)
RFC3339_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d:(?:[0-5]\d|60)"
    r"(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$",
    re.ASCII | re.IGNORECASE,
)

CAPTURE_REQUIRED = {"version", "mode", "writer_stopped", "captured_at", "config_sha256"}
CAPTURE_ALLOWED = CAPTURE_REQUIRED | {"vault_heads", "mirror_heads"}

GIT_SAFE_FLAGS = (
    "-c", "core.hooksPath=/dev/null",
    "-c", "core.fsmonitor=false",
    "-c", "core.fileMode=false",
    "-c", "core.pager=cat",
    "-c", "diff.external=",
    "-c", "core.alternateRefsCommand=",
    "-c", "safe.directory=*",
)

MAX_GIT_CONFIG_BYTES = 1 << 20
FORBIDDEN_GIT_SECTIONS = {
    "include", "includeif", "filter", "diff", "merge", "credential",
    "ssh", "http", "https", "uploadpack", "receivepack", "alias",
    "protocol", "gpg", "sequence", "sendemail", "imap", "difftool",
    "mergetool", "submodule", "worktree",
}
FORBIDDEN_GIT_KEYS = {
    "path", "worktree", "gitdir", "hookspath", "fsmonitor", "sshcommand",
    "askpass", "pager", "editor", "alternaterefscommand", "external",
    "textconv", "clean", "smudge", "process", "driver", "excludesfile",
    "attributesfile", "command", "program", "tool", "cmd", "proxy",
    "sslcainfo", "sslcapath", "sslcert", "sslkey", "extcmd", "config",
}
SAFE_EXT_VALUE_RE = re.compile(r"[A-Za-z0-9_-]+")


def sanitize_git_config(raw):
    """Reject unsafe repo-local Git config directives and emit a minimal allowlisted config."""
    require(len(raw) <= MAX_GIT_CONFIG_BYTES and b"\0" not in raw)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError from exc

    section = None
    repo_format_ver = "0"
    bare = "false"
    extensions = {}

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", ";")):
            continue
        # Reject backslash line continuations that could smuggle values across lines.
        require(not line.endswith("\\"))
        if line.startswith("["):
            require(line.endswith("]"))
            header = line[1:-1].strip()
            require(header)
            sec_name = re.split(r"[\s\".]", header, maxsplit=1)[0].lower()
            require(sec_name and sec_name not in FORBIDDEN_GIT_SECTIONS)
            section = sec_name
            continue
        require(section is not None)
        if "=" in line:
            key_raw, val_raw = line.split("=", 1)
            key = key_raw.strip().lower()
            # Strip unquoted trailing comments.
            val = val_raw.strip()
            if not (val.startswith('"') and val.endswith('"')):
                for comment_ch in ("#", ";"):
                    if comment_ch in val:
                        val = val.split(comment_ch, 1)[0].strip()
            val = val.strip('"')
        else:
            key = line.strip().lower()
            val = "true"
        require(key and key not in FORBIDDEN_GIT_KEYS)
        if section == "core":
            if key == "repositoryformatversion":
                require(val in ("0", "1"))
                repo_format_ver = val
            elif key == "bare":
                low = val.lower()
                require(low in ("true", "false"))
                bare = low
        elif section == "extensions" and key in ("objectformat", "refstorage"):
            low = val.lower()
            require(SAFE_EXT_VALUE_RE.fullmatch(low))
            extensions[key] = low

    lines = [
        "[core]",
        f"\trepositoryformatversion = {repo_format_ver}",
        "\tfilemode = false",
        f"\tbare = {bare}",
    ]
    if extensions:
        lines.append("[extensions]")
        for key in sorted(extensions):
            lines.append(f"\t{key} = {extensions[key]}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def parse_porcelain_status(raw):
    """Return (dirty, missing_tracked_count) from NUL-delimited `git status --porcelain=v1 -z`."""
    if not raw:
        return False, 0
    parts = raw.split(b"\0")
    if parts and parts[-1] == b"":
        parts.pop()
    dirty = False
    missing_tracked = 0
    i = 0
    while i < len(parts):
        rec = parts[i]
        if len(rec) >= 3:
            dirty = True
            x, y = rec[0:1], rec[1:2]
            if x == b"D" or y == b"D":
                missing_tracked += 1
            if x in (b"R", b"C") or y in (b"R", b"C"):
                i += 2
                continue
        i += 1
    return dirty, missing_tracked


def require(condition):
    if not condition:
        raise ValueError


def checked_path(path):
    """Reject aliases before following any component."""
    path = path.absolute()
    require(".." not in path.parts and path.anchor == "/")
    for component in reversed(path.parents):
        require(stat.S_ISDIR(component.lstat().st_mode))
    require(not stat.S_ISLNK(path.lstat().st_mode))
    return path


def regular(info):
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def relative(name):
    require(isinstance(name, str) and name)
    require("\\" not in name and "\0" not in name)
    require(all(part not in ("", ".", "..") for part in name.split("/")))


def note_path(name):
    # exo_vault::path allows dot files, but never dot directories.
    relative(name)
    require(name.endswith(".md"))
    require(all(not part.startswith(".") for part in name.split("/")[:-1]))


def unique_object(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result


def seconds(value):
    # Like exo_access::parse_rfc3339, drop the fraction before comparing.
    stamp = re.sub(r"\.\d+", "", value.upper()).replace("Z", "+00:00")
    leap = stamp[17:19] == "60"
    if leap:
        stamp = stamp[:17] + "59" + stamp[19:]
    return int(datetime.fromisoformat(stamp).timestamp()) + leap


def valid_time(value):
    if not isinstance(value, str) or not RFC3339_RE.fullmatch(value):
        return False
    try:
        seconds(value)
    except ValueError:
        return False
    return True


def stage(source, dest, device):
    # Copy bytes only. Never reproduce links, permissions or xattrs.
    info = source.lstat()
    require(info.st_dev == device)
    if stat.S_ISDIR(info.st_mode):
        if source.parent.name.endswith(".git"):
            require(source.name != "worktrees")
        dest.mkdir(mode=0o700)
        for child in sorted(source.iterdir(), key=lambda p: p.name):
            stage(child, dest / child.name, device)
    else:
        require(regular(info))
        # Git can refer to another directory even without a filesystem symlink.
        require(source.name != ".git")
        if source.parent.name.endswith(".git"):
            require(source.name not in {"commondir", "config.worktree"})
            if source.name == "config":
                dest.write_bytes(sanitize_git_config(source.read_bytes()))
                return
        if source.parent.parts[-2:] == ("objects", "info"):
            require(source.name not in {"alternates", "http-alternates"})
        shutil.copyfile(source, dest)


def stage_visible_vault(vaults_root, dest_vaults, vault_id, device):
    """Stage only a vault in the caller's read reach, using case-exact names."""
    parts = vault_id.split("/")
    cur = vaults_root
    for part in parts:
        entries = os.listdir(cur)
        if part not in entries:
            return False
        nxt = cur / part
        info = nxt.lstat()
        require(info.st_dev == device and stat.S_ISDIR(info.st_mode))
        cur = nxt
    target = dest_vaults / vault_id
    cur_dest = dest_vaults
    for part in parts[:-1]:
        cur_dest = cur_dest / part
        cur_dest.mkdir(mode=0o700, exist_ok=True)
    stage(cur, target, device)
    return True


def validate_capture(meta):
    require(isinstance(meta, dict))
    keys = set(meta.keys())
    require(CAPTURE_REQUIRED <= keys <= CAPTURE_ALLOWED)
    require(type(meta["version"]) is int and meta["version"] == 1)
    require(meta["mode"] in ("hosted", "local"))
    require(type(meta["writer_stopped"]) is bool)
    require(valid_time(meta["captured_at"]))
    require(isinstance(meta["config_sha256"], str) and CHECKSUM_RE.fullmatch(meta["config_sha256"]))
    if "vault_heads" in meta:
        vh = meta["vault_heads"]
        require(isinstance(vh, dict))
        for vault_id, head in vh.items():
            require(isinstance(vault_id, str) and VAULT_RE.fullmatch(vault_id))
            require(head is None or (isinstance(head, str) and VAULT_HEAD_RE.fullmatch(head)))
    if "mirror_heads" in meta:
        mh = meta["mirror_heads"]
        require(isinstance(mh, dict))
        for repo_id, refs in mh.items():
            relative(repo_id)
            require(isinstance(refs, dict) and refs)
            for ref_name, oid in refs.items():
                require(isinstance(ref_name, str) and ref_name and "\0" not in ref_name)
                require(isinstance(oid, str) and OID_RE.fullmatch(oid))


def parse_author_frontmatter(raw):
    """Extract key-value scalars from an author record's YAML frontmatter."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if "\0" in text:
        return None
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    fields = {}
    closed = False
    for line in lines[1:]:
        if line.strip() == "---":
            closed = True
            break
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        fields[key.strip()] = value.strip().strip('"').strip("'")
    return fields if closed else None


def parse_anchor_repo_commit(anchor, repo_ids):
    """Extract (repo_id, 40-hex commit) from a code:// anchor using longest repo prefix."""
    if not isinstance(anchor, str) or not anchor.startswith("code://"):
        return None
    rest = anchor[len("code://"):]
    at = rest.rfind("@")
    if at < 0:
        return None
    commit = rest[at + 1:]
    if not OID_RE.fullmatch(commit):
        return None
    location = rest[:at]
    # Strip optional #fragment before matching repo prefix.
    hash_pos = location.find("#")
    if hash_pos >= 0:
        location = location[:hash_pos]
    best = None
    for repo_id in repo_ids:
        if location == repo_id or location.startswith(repo_id + "/"):
            if best is None or len(repo_id) > len(best):
                best = repo_id
    return (best, commit) if best is not None else None


def validate_write_entry(obj, vault_id):
    if type(obj.get("v")) is not int or obj["v"] != 1 or "write" in obj:
        return False
    wid = obj.get("id")
    session = obj.get("session")
    if not isinstance(wid, str) or not isinstance(session, str):
        return False
    m = WRITE_ID_RE.fullmatch(wid)
    if (not m or m.group(1) != session or not SESSION_RE.fullmatch(session)
            or len(m.group(2)) > 20 or int(m.group(2)) >= 2**64):
        return False
    if "order" in obj:
        order = obj["order"]
        if type(order) is not int or not (1 <= order <= MAX_ORDER):
            return False
    if not valid_time(obj.get("time")):
        return False
    author = obj.get("author")
    if not isinstance(author, str) or not AUTHOR_ID_RE.fullmatch(author):
        return False
    if "vault" in obj and obj["vault"] != vault_id:
        return False
    note = obj.get("note")
    try:
        note_path(note)
    except ValueError:
        return False
    if "before" not in obj:
        return False
    before = obj["before"]
    if before is not None and (not isinstance(before, str) or not CHECKSUM_RE.fullmatch(before)):
        return False
    after = obj.get("after")
    if not isinstance(after, str) or not CHECKSUM_RE.fullmatch(after):
        return False
    lines = obj.get("lines")
    if not isinstance(lines, list) or not lines or not all(isinstance(x, str) for x in lines):
        return False
    if "served" in obj and "read_set" in obj:
        return False
    served = obj.get("served", obj.get("read_set"))
    if not isinstance(served, dict):
        return False
    for key in ("code", "commits", "notes"):
        if not isinstance(served.get(key), list):
            return False
    for item in served["notes"]:
        if not isinstance(item, dict):
            return False
        try:
            note_path(item.get("path"))
        except ValueError:
            return False
        checksum = item.get("checksum")
        if not isinstance(checksum, str) or not CHECKSUM_RE.fullmatch(checksum):
            return False
        source = item.get("vault", vault_id)
        if not isinstance(source, str) or not VAULT_RE.fullmatch(source):
            return False
    if not isinstance(served.get("tools"), dict):
        return False
    if any(type(n) is not int or n < 0 for n in served["tools"].values()):
        return False
    if "redacted" in served:
        red = served["redacted"]
        if type(red) is not int or red < 0:
            return False
    if "credential" in obj and (not isinstance(obj["credential"], str) or not obj["credential"]):
        return False
    return True


def validate_read_line(obj):
    if type(obj.get("v")) is not int or obj["v"] != 1:
        return False
    if "id" in obj or "note" in obj:
        return False
    write = obj.get("write")
    vault = obj.get("vault")
    notes = obj.get("notes")
    if not isinstance(write, str) or not WRITE_ID_RE.fullmatch(write):
        return False
    if not valid_time(obj.get("time")):
        return False
    if not isinstance(vault, str) or not VAULT_RE.fullmatch(vault):
        return False
    if not isinstance(notes, list) or not notes:
        return False
    for item in notes:
        if not isinstance(item, dict):
            return False
        try:
            note_path(item.get("path"))
        except ValueError:
            return False
        cs = item.get("checksum")
        at = item.get("at")
        if not isinstance(cs, str) or not CHECKSUM_RE.fullmatch(cs):
            return False
        if type(at) is not int or at < 0:
            return False
    return True


def in_write_order(entries):
    """Merge legacy and numbered runs like exo_write::logline::in_write_order."""
    def tie(entry):
        return entry["session"], int(entry["id"].split(".")[1]), entry["note"]

    def time(entry):
        return seconds(entry["time"])

    legacy = deque(sorted(
        (e for e in entries if "order" not in e), key=lambda e: (time(e), tie(e))
    ))
    numbered = sorted(
        (e for e in entries if "order" in e), key=lambda e: (e["order"], tie(e))
    )
    for entry in numbered:
        # Numbered entries keep their order even when the clock moved back.
        while legacy and time(legacy[0]) <= time(entry):
            yield legacy.popleft()
        yield entry
    yield from legacy


def superseded_attempts(entries, current):
    """Apply exo_notes::build::possible_writes to one note in write order."""
    witnessed = {current, *(e["before"] for e in entries)}
    landed_from = {e["before"] for e in entries if e["after"] in witnessed}
    later = set()
    for entry in reversed(entries):
        attempt = entry["before"], entry["after"], tuple(entry["lines"])
        # An identical retry gets credit. For differing outcomes from the
        # same starting point only discard an outcome when another landed.
        if attempt in later or (
            entry["before"] in landed_from and entry["after"] not in witnessed
        ):
            yield entry["id"]
        later.add(attempt)


def is_git_temp_name(name):
    return name.startswith(("tmp_obj_", "tmp_pack_", "incoming-"))


def find_git_binary():
    raw = shutil.which("git") or shutil.which("git", path=os.defpath)
    require(raw is not None)
    git_path = checked_path(Path(raw).resolve())
    require(git_path.is_file())
    return git_path


def ignore_interrupts():
    for sig in INTERRUPTS:
        signal.signal(sig, signal.SIG_IGN)


@contextmanager
def private_workspace(scratch):
    with tempfile.TemporaryDirectory(dir=scratch, prefix="restore-preflight-") as work:
        try:
            yield Path(work)
        finally:
            ignore_interrupts()


def inspect_backup(binary, git_bin, backup, device, person, mode_arg, capture_meta):
    scratch = checked_path(Path("/tmp"))
    require(backup != scratch and backup not in scratch.parents)

    # Check disposable index without following links.
    try:
        idx_info = (backup / "index").lstat()
    except FileNotFoundError:
        disposable_index = "absent"
    else:
        require(idx_info.st_dev == device and stat.S_ISDIR(idx_info.st_mode))
        disposable_index = "present"

    with private_workspace(scratch) as work:
        root = work / "root"
        config_only = work / "config"
        home = str(work)
        root.mkdir(mode=0o700)
        config_only.mkdir(mode=0o700)

        stage(backup / "exograph.toml", root / "exograph.toml", device)
        shutil.copyfile(root / "exograph.toml", config_only / "exograph.toml")
        config_sha256 = "sha256:" + hashlib.sha256(
            (root / "exograph.toml").read_bytes()
        ).hexdigest()

        base_env = dict(
            HOME=home,
            XDG_CONFIG_HOME=home,
            TMPDIR=home,
            PATH=home,
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL="/dev/null",
            GIT_TERMINAL_PROMPT="0",
            GIT_ALLOW_PROTOCOL="",
            GIT_LITERAL_PATHSPECS="1",
            GIT_NO_REPLACE_OBJECTS="1",
        )

        def invoke_exo(target_root, command, *args):
            proc = subprocess.run(
                [binary, command, "--root", target_root, *args],
                cwd=home,
                env=base_env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=600,
            )
            require(proc.returncode in (0, 1))
            return proc.returncode, json.loads(proc.stdout)

        def call_exo(target_root, caller_flags, tool, args):
            code, body = invoke_exo(target_root, "call", *caller_flags, tool, json.dumps(args))
            require((code == 0) == ("error" not in body))
            return body

        def run_git(git_dir, work_tree, *args, index=None, data=None):
            cmd = [git_bin, "--no-optional-locks", *GIT_SAFE_FLAGS, "--git-dir", git_dir]
            if work_tree is not None:
                cmd.extend(["--work-tree", work_tree])
            cmd.extend(args)
            env = dict(base_env, GIT_CEILING_DIRECTORIES=str(git_dir.parent))
            if index is not None:
                env["GIT_INDEX_FILE"] = str(index)
            return subprocess.run(
                cmd,
                cwd=home,
                env=env,
                stdin=subprocess.DEVNULL if data is None else None,
                input=data,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=600,
            )

        # 1. Resolve caller reach strictly through Exograph's own config/access engine.
        init_status = call_exo(config_only, ("--as", person), "status", {})
        require("error" not in init_status)
        server = init_status["server"]
        require(server["chain"] == [person] and server["identity_trust"] == "local")
        visible = list(server["vaults"])
        visible_set = set(visible)

        # 2. Stage only vaults within the caller's read reach and mirrors.
        vaults_dir_missing = False
        present_vaults = []
        try:
            v_info = (backup / "vaults").lstat()
        except FileNotFoundError:
            vaults_dir_missing = True
        else:
            require(v_info.st_dev == device and stat.S_ISDIR(v_info.st_mode))
            dest_vaults = root / "vaults"
            dest_vaults.mkdir(mode=0o700)
            for vault_id in visible:
                if stage_visible_vault(backup / "vaults", dest_vaults, vault_id, device):
                    present_vaults.append(vault_id)

        try:
            m_info = (backup / "mirrors").lstat()
        except FileNotFoundError:
            pass
        else:
            require(m_info.st_dev == device and stat.S_ISDIR(m_info.st_mode))
            stage(backup / "mirrors", root / "mirrors", device)

        # 3. Run Exograph's offline rebuild and scoped status checks.
        sync_code, sync = invoke_exo(root, "sync", "--no-fetch")
        require(all(r["cloned"] is False and r["fetched"] is False for r in sync["repos"]))
        status = call_exo(root, ("--as", person), "status", {})
        require("error" not in status)

        repo_ids = [r["repo"] for r in sync["repos"]]
        ready_repos = {
            r["repo"] for r in sync["repos"] if not r["error"] and not r["missing_refs"]
        }
        missing_refs = sum(len(r["missing_refs"]) for r in sync["repos"])
        vault_error = bool(sync["vault"].get("error")) or bool(sync.get("catalog_error"))
        skipped_oversize = max(
            sync["vault"]["skipped"]["oversize"],
            status["vault"]["skipped"]["oversize"],
        )
        skipped_unreadable = max(
            sync["vault"]["skipped"]["unreadable"],
            status["vault"]["skipped"]["unreadable"],
        )
        rejected_authors = status["vault"]["rejected_authors"]

        # Counters for findings.
        counts = {
            "vaults_visible": len(visible),
            "vaults_present": len(present_vaults),
            "repos_configured": len(repo_ids),
            "repos_ready": len(ready_repos),
            "missing_refs": missing_refs,
            "skipped_oversize": skipped_oversize,
            "skipped_unreadable": skipped_unreadable,
            "rejected_authors": rejected_authors,
            "missing_authors": 0,
            "unlogged_stamped_lines": 0,
            "missing_redacted_reads": 0,
            "uncorroborated_redacted_reads": 0,
            "unverifiable_redacted_reads": 0,
            "uncorroborated_served_notes": 0,
            "unverifiable_served_notes": 0,
            "abandoned_retries": 0,
            "orphan_read_lines": 0,
            "unlanded_writes": 0,
            "missing_logged_notes": 0,
            "checksum_mismatches": 0,
            "order_anomalies": 0,
            "missing_mirror_pins": 0,
            "unreachable_mirror_pins": 0,
            "temp_files": 0,
            "git_locks": 0,
            "damaged_log_lines": 0,
            "empty_log_files": 0,
            "corrupt_git_repos": 0,
            "git_inspection_errors": 0,
            "staged_git_vaults": 0,
            "missing_tracked_files": 0,
            "uncommitted_hosted_vaults": 0,
            "missing_committed_writes": 0,
            "missing_write_trailers": 0,
            "unclosed_frontmatter": 0,
            "invalid_utf8_notes": 0,
            "capture_mismatches": 0,
            "capture_unverifiable": 0,
        }

        author_files = {}
        author_meta = {}
        vault_entries = {}
        vault_read_lines = {}
        vault_note_checksums = {}
        vault_oversize_notes = {}
        committed_writes = {}
        abandoned = set()
        actual_vault_heads = {}
        vault_dirty = {}
        hosted_signals = set()
        missing_author_pairs = set()
        unverifiable_notes = 0
        unverifiable_mirror_pins = 0
        corrupt_mirrors = set()
        corrupt_internal_structure = False

        # 4. Inspect each staged visible vault.
        for vault_id in present_vaults:
            vdir = root / "vaults" / vault_id
            author_files[vault_id] = set()
            author_meta[vault_id] = {}
            vault_entries[vault_id] = []
            vault_read_lines[vault_id] = []
            committed_writes[vault_id] = set()
            trailers_known = False
            vault_dirty[vault_id] = False

            # Scan for Exograph atomic-write temp files outside .git/.
            for dirpath, dirnames, filenames in os.walk(vdir):
                rel_dir = Path(dirpath).relative_to(vdir)
                if ".git" in dirnames and rel_dir == Path("."):
                    dirnames.remove(".git")
                for fname in filenames:
                    if EXO_TEMP_RE.fullmatch(fname):
                        counts["temp_files"] += 1

            # Git repository checks on the vault.
            git_dir = vdir / ".git"
            if git_dir.is_dir():
                for dirpath, _, filenames in os.walk(git_dir):
                    rel_git = Path(dirpath).relative_to(git_dir)
                    in_objects = rel_git.parts[:1] == ("objects",)
                    for fname in filenames:
                        if fname.endswith(".lock"):
                            counts["git_locks"] += 1
                        if in_objects and is_git_temp_name(fname):
                            counts["temp_files"] += 1
                fsck = run_git(git_dir, vdir, "fsck", "--full", "--no-dangling")
                if fsck.returncode != 0:
                    counts["corrupt_git_repos"] += 1
                    actual_vault_heads[vault_id] = "corrupt"
                else:
                    head_proc = run_git(git_dir, vdir, "rev-parse", "--verify", "HEAD")
                    head_txt = head_proc.stdout.decode("utf-8", errors="replace").strip()
                    if head_proc.returncode == 0 and VAULT_HEAD_RE.fullmatch(head_txt):
                        actual_vault_heads[vault_id] = head_txt
                    else:
                        sym = run_git(git_dir, vdir, "symbolic-ref", "--quiet", "HEAD")
                        if head_proc.returncode != 0 and sym.returncode == 0:
                            actual_vault_heads[vault_id] = None
                        else:
                            counts["corrupt_git_repos"] += 1
                            actual_vault_heads[vault_id] = "corrupt"

                    if actual_vault_heads[vault_id] not in ("corrupt", None):
                        diff_cached = run_git(
                            git_dir, vdir, "diff", "--cached", "--name-only", "-z"
                        )
                        if diff_cached.returncode != 0:
                            counts["corrupt_git_repos"] += 1
                        elif diff_cached.stdout:
                            counts["staged_git_vaults"] += 1
                        log_proc = run_git(
                            git_dir,
                            vdir,
                            "log",
                            "--format=%(trailers:key=Exograph-Write,valueonly=true)",
                        )
                        if log_proc.returncode != 0:
                            counts["git_inspection_errors"] += 1
                        else:
                            trailers_known = True
                            for line in log_proc.stdout.decode("utf-8", errors="replace").splitlines():
                                wid = line.strip()
                                if wid:
                                    committed_writes[vault_id].add(wid)
                                    hosted_signals.add(vault_id)
                    elif actual_vault_heads[vault_id] is None:
                        trailers_known = True
                        ls_cached = run_git(git_dir, vdir, "ls-files", "--cached", "-z")
                        if ls_cached.returncode != 0:
                            counts["corrupt_git_repos"] += 1
                        elif ls_cached.stdout:
                            counts["staged_git_vaults"] += 1
                            # With no HEAD, only the copied index names tracked files.
                            for raw_path in ls_cached.stdout.rstrip(b"\0").split(b"\0"):
                                path = os.fsdecode(raw_path)
                                relative(path)
                                if not (vdir / path).is_file():
                                    counts["missing_tracked_files"] += 1

                    # The copied index can hide missing or truncated files via
                    # skip-worktree or assume-unchanged. Check it separately
                    # above, then compare the files to a fresh index from HEAD.
                    index = work / ("index-" + vault_id.replace("/", "-"))
                    if actual_vault_heads[vault_id] not in (None, "corrupt"):
                        if run_git(git_dir, vdir, "read-tree", "HEAD", index=index).returncode:
                            counts["git_inspection_errors"] += 1
                    st_proc = run_git(
                        git_dir,
                        vdir,
                        "status",
                        "--porcelain=v1",
                        "-z",
                        "--untracked-files=all",
                        index=index,
                    )
                    if st_proc.returncode != 0:
                        counts["corrupt_git_repos"] += 1
                    else:
                        dirty, missing_tracked = parse_porcelain_status(st_proc.stdout)
                        vault_dirty[vault_id] = dirty
                        counts["missing_tracked_files"] += missing_tracked
            else:
                counts["corrupt_git_repos"] += 1
                actual_vault_heads[vault_id] = "corrupt"

            # Check .exograph structure, author records, and write logs.
            exo_dir = vdir / ".exograph"
            if exo_dir.exists() and not exo_dir.is_dir():
                corrupt_internal_structure = True
            authors_dir = exo_dir / "authors"
            if authors_dir.exists():
                if not authors_dir.is_dir():
                    corrupt_internal_structure = True
                else:
                    for item in sorted(authors_dir.iterdir(), key=lambda p: p.name):
                        if item.is_file() and item.suffix == ".md":
                            stem = item.stem
                            author_files[vault_id].add(stem)
                            if item.stat().st_size <= MAX_NOTE_BYTES:
                                fields = parse_author_frontmatter(item.read_bytes())
                                if fields is not None:
                                    author_meta[vault_id][stem] = fields
                                    if fields.get("identity_trust") == "credential":
                                        hosted_signals.add(vault_id)

            writes_dir = exo_dir / "writes"
            seen_ids = set()
            if writes_dir.exists():
                if not writes_dir.is_dir():
                    corrupt_internal_structure = True
                else:
                    for month in sorted(writes_dir.iterdir(), key=lambda p: p.name):
                        if not month.is_dir():
                            continue
                        for jfile in sorted(month.iterdir(), key=lambda p: p.name):
                            if not jfile.is_file() or jfile.suffix != ".jsonl":
                                continue
                            size = jfile.stat().st_size
                            if size == 0:
                                counts["empty_log_files"] += 1
                                continue
                            if size > MAX_LOG_FILE_BYTES:
                                counts["damaged_log_lines"] += 1
                                continue
                            raw = jfile.read_bytes()
                            if not raw.endswith(b"\n"):
                                counts["damaged_log_lines"] += 1
                            for raw_line in raw.splitlines():
                                if not raw_line.strip():
                                    continue
                                try:
                                    obj = json.loads(raw_line.decode("utf-8"), object_pairs_hook=unique_object)
                                except (ValueError, RecursionError):
                                    counts["damaged_log_lines"] += 1
                                    continue
                                if not isinstance(obj, dict):
                                    counts["damaged_log_lines"] += 1
                                    continue
                                if "id" in obj or "note" in obj:
                                    if not validate_write_entry(obj, vault_id):
                                        counts["damaged_log_lines"] += 1
                                        continue
                                    if obj["id"] in seen_ids:
                                        counts["order_anomalies"] += 1
                                        continue
                                    seen_ids.add(obj["id"])
                                    # Merged clones may repeat order numbers, but not IDs.
                                    if "credential" in obj:
                                        hosted_signals.add(vault_id)
                                    vault_entries[vault_id].append(obj)
                                elif "write" in obj:
                                    if not validate_read_line(obj):
                                        counts["damaged_log_lines"] += 1
                                        continue
                                    vault_read_lines[vault_id].append(obj)
                                else:
                                    counts["damaged_log_lines"] += 1

            # Sort entries in write order and index their claimed note lines.
            vault_entries[vault_id] = list(in_write_order(vault_entries[vault_id]))
            logged_lines_by_note = {}
            for entry in vault_entries[vault_id]:
                if entry["author"] not in author_files[vault_id]:
                    missing_author_pairs.add((vault_id, entry["author"]))
                bucket = logged_lines_by_note.setdefault(entry["note"], set())
                for line in entry["lines"]:
                    bucket.add(line.rstrip())

            # Scan all markdown files in the vault (excluding .git and .exograph).
            note_checksums = {}
            note_line_sets = {}
            oversize_notes = set()
            for dirpath, dirnames, filenames in os.walk(vdir):
                dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
                for fname in sorted(filenames):
                    if not fname.endswith(".md"):
                        continue
                    fpath = Path(dirpath) / fname
                    rel_note = fpath.relative_to(vdir).as_posix()
                    if fpath.stat().st_size > MAX_NOTE_BYTES:
                        oversize_notes.add(rel_note)
                        unverifiable_notes += 1
                        continue
                    raw = fpath.read_bytes()
                    note_checksums[rel_note] = "sha256:" + hashlib.sha256(raw).hexdigest()
                    if b"\0" in raw:
                        counts["invalid_utf8_notes"] += 1
                        continue
                    try:
                        text = raw.decode("utf-8")
                    except UnicodeDecodeError:
                        counts["invalid_utf8_notes"] += 1
                        continue
                    raw_lines = text.splitlines()
                    note_line_sets[rel_note] = {line.rstrip() for line in raw_lines}
                    if raw_lines and raw_lines[0].strip() == "---":
                        if not any(line.strip() == "---" for line in raw_lines[1:]):
                            counts["unclosed_frontmatter"] += 1

                    # Derived notes: verify stamped observations via Exograph's own `read`.
                    if rel_note.split("/", 1)[0] == "sources":
                        continue
                    if vault_error:
                        unverifiable_notes += 1
                        continue
                    total_lines = len(raw_lines)
                    if total_lines == 0:
                        continue
                    start = 1
                    while start <= total_lines:
                        end = min(start + 1999, total_lines)
                        body = call_exo(
                            root,
                            ("--as", person),
                            "read",
                            {
                                "vault": vault_id,
                                "note": rel_note,
                                "lines": [start, end],
                                "max_lines": 2000,
                                "verbosity": "detailed",
                            },
                        )
                        if "error" in body or body.get("cut"):
                            unverifiable_notes += 1
                            break
                        while body.get("truncated") and start < end:
                            # A single response exceeded the JSON byte cap; narrow the slice.
                            end = (start + end) // 2
                            body = call_exo(
                                root,
                                ("--as", person),
                                "read",
                                {
                                    "vault": vault_id,
                                    "note": rel_note,
                                    "lines": [start, end],
                                    "max_lines": 2000,
                                    "verbosity": "detailed",
                                },
                            )
                            if "error" in body or body.get("cut"):
                                break
                        if "error" in body or body.get("cut") or body.get("truncated"):
                            unverifiable_notes += 1
                            if start == end:
                                start += 1
                                continue
                            break
                        for obs in body.get("lines", []):
                            if obs.get("cut"):
                                unverifiable_notes += 1
                                continue
                            line_num = obs["loc"]["lines"][0]
                            if not (1 <= line_num <= total_lines):
                                continue
                            src_line = raw_lines[line_num - 1]
                            m = STAMP_RE.search(src_line)
                            if not m:
                                continue
                            aid = m.group(1)
                            if aid not in author_files[vault_id]:
                                missing_author_pairs.add((vault_id, aid))
                            if "write_id" not in obs:
                                if src_line.rstrip() not in logged_lines_by_note.get(rel_note, set()):
                                    counts["unlogged_stamped_lines"] += 1
                        start = end + 1

            vault_note_checksums[vault_id] = note_checksums
            vault_oversize_notes[vault_id] = oversize_notes

            # Verify write-log checksum chains against notes on disk.
            entries_by_note = {}
            entry_ids = set()
            for entry in vault_entries[vault_id]:
                entry_ids.add(entry["id"])
                entries_by_note.setdefault(entry["note"], []).append(entry)
            for note_rel, entries in entries_by_note.items():
                if note_rel in oversize_notes:
                    unverifiable_notes += 1
                    continue
                actual_sum = note_checksums.get(note_rel)
                if actual_sum is None:
                    counts["missing_logged_notes"] += 1
                actual_lines = note_line_sets.get(note_rel, set())
                ignored = set(superseded_attempts(entries, actual_sum))
                abandoned.update((vault_id, wid) for wid in ignored)
                entries = [e for e in entries if e["id"] not in ignored]
                befores = {e["before"] for e in entries if e["before"] is not None}
                for idx, entry in enumerate(entries):
                    if idx > 0 and entry["before"] != entries[idx - 1]["after"]:
                        counts["checksum_mismatches"] += 1
                    witnessed = (entry["after"] == actual_sum) or (entry["after"] in befores)
                    if not witnessed:
                        if actual_sum is None or actual_sum == entry["before"]:
                            counts["unlanded_writes"] += 1
                        else:
                            counts["checksum_mismatches"] += 1
                    elif (idx == len(entries) - 1 and entry["after"] != actual_sum) or not all(
                        line.rstrip() in actual_lines for line in entry["lines"]
                    ):
                        counts["checksum_mismatches"] += 1

            # Check committed Exograph-Write trailers against write logs.
            for wid in committed_writes[vault_id]:
                if wid not in entry_ids:
                    counts["missing_committed_writes"] += 1
            if trailers_known:
                # Local entries can predate hosting. Credential-backed writes
                # must have been attributed by the hosted committer.
                counts["missing_write_trailers"] += sum(
                    "credential" in entry and entry["id"] not in committed_writes[vault_id]
                    for entry in vault_entries[vault_id]
                )

        counts["missing_authors"] = len(missing_author_pairs)
        counts["abandoned_retries"] = len(abandoned)

        # 5. Hosted commit discipline check.
        if mode_arg != "auto":
            is_hosted = mode_arg == "hosted"
        elif capture_meta:
            is_hosted = capture_meta["mode"] == "hosted"
        else:
            is_hosted = bool(hosted_signals)

        if is_hosted:
            for vault_id in present_vaults:
                if actual_vault_heads.get(vault_id) == "corrupt":
                    continue
                if vault_dirty.get(vault_id):
                    counts["uncommitted_hosted_vaults"] += 1
                elif actual_vault_heads.get(vault_id) is None:
                    vdir = root / "vaults" / vault_id
                    if any(child.name != ".git" for child in vdir.iterdir()):
                        counts["uncommitted_hosted_vaults"] += 1

        # 6. Check visible and redacted read evidence for possible writes only.
        all_write_entries = {}
        for vault_id, entries in vault_entries.items():
            vault_entries[vault_id] = [
                e for e in entries if (vault_id, e["id"]) not in abandoned
            ]
            for entry in vault_entries[vault_id]:
                all_write_entries[(vault_id, entry["id"])] = entry

        found_reads = {}
        redacted_inconsistent = False
        for src_vault, rlines in vault_read_lines.items():
            for rl in rlines:
                key = (rl["vault"], rl["write"])
                if key in abandoned:
                    continue
                if rl["vault"] not in visible_set:
                    counts["unverifiable_redacted_reads"] += len(rl["notes"])
                    continue
                if rl["vault"] == src_vault or key not in all_write_entries:
                    counts["orphan_read_lines"] += 1
                    continue
                for note_item in rl["notes"]:
                    found_reads.setdefault(key, []).append((src_vault, note_item))

        reach_cache = {}

        def writer_reach(vault_id, aid):
            fields = author_meta.get(vault_id, {}).get(aid)
            if not fields:
                return None
            if "chain" in fields:
                chain = [part.strip() for part in fields["chain"].split(">") if part.strip()]
            else:
                return None
            if not chain or not all(IDENTITY_RE.fullmatch(part) for part in chain):
                return None
            key = tuple(chain)
            if key in reach_cache:
                return reach_cache[key]
            flags = ["--as", chain[-1]]
            for earlier in chain[:-1]:
                flags.extend(["--for", earlier])
            code, body = invoke_exo(config_only, "call", *flags, "status", "{}")
            if code != 0 or "error" in body:
                reach_cache[key] = None
            else:
                reach_cache[key] = set(body["server"]["vaults"])
            return reach_cache[key]

        # Corroborate redacted read-line targets against disk, write logs and git history.
        git_blob_history_cache = {}

        def corroborate_read_target(src_vault, rel_path, expected_checksum):
            if src_vault not in visible_set:
                return "unverifiable"
            if rel_path in vault_oversize_notes.get(src_vault, set()):
                return "unverifiable"
            # 1. Exact match on disk now.
            current = vault_note_checksums.get(src_vault, {}).get(rel_path)
            if current == expected_checksum:
                return "ok"
            # 2. Match in src_vault's write-log checksum chain.
            for entry in vault_entries.get(src_vault, []):
                if entry["note"] == rel_path and (
                    entry["before"] == expected_checksum or entry["after"] == expected_checksum
                ):
                    return "ok"
            # 3. Match in src_vault's Git history (handles notes edited after being read).
            head = actual_vault_heads.get(src_vault)
            seen_in_git = False
            git_err = False
            if head not in (None, "corrupt"):
                cache_key = (src_vault, rel_path)
                if cache_key not in git_blob_history_cache:
                    vdir = root / "vaults" / src_vault
                    gdir = vdir / ".git"
                    # Inspect only revisions that should contain a blob. A
                    # deletion is expected to lack one, a failed read is not.
                    hist = run_git(
                        gdir, vdir, "log", "--format=%H", "--no-renames",
                        "--diff-filter=AMT", "HEAD", "--", rel_path,
                    )
                    if hist.returncode != 0:
                        git_blob_history_cache[cache_key] = None
                    else:
                        sums = set()
                        commits = [
                            c.strip()
                            for c in hist.stdout.decode("utf-8", errors="replace").splitlines()
                            if c.strip()
                        ]
                        for cid in commits:
                            blob = run_git(gdir, vdir, "cat-file", "blob", f"{cid}:{rel_path}")
                            if blob.returncode != 0:
                                sums = None
                                break
                            sums.add("sha256:" + hashlib.sha256(blob.stdout).hexdigest())
                        git_blob_history_cache[cache_key] = sums
                hist_sums = git_blob_history_cache[cache_key]
                if hist_sums is None:
                    git_err = True
                else:
                    if expected_checksum in hist_sums:
                        return "ok"
                    seen_in_git = bool(hist_sums)
            if git_err or head == "corrupt":
                return "unverifiable"
            # If the file exists on disk (or in history) with a different checksum, an
            # unrecorded edit could have replaced an untracked version: unverifiable.
            if current is not None or seen_in_git:
                return "unverifiable"
            # Absent from disk, write logs, and Git history: uncorroborated/inconsistent.
            return "inconsistent"

        for (vault_id, wid), entry in all_write_entries.items():
            served = entry.get("served", entry.get("read_set"))
            for item in served["notes"]:
                verdict = corroborate_read_target(
                    item.get("vault", vault_id), item["path"], item["checksum"]
                )
                if verdict == "inconsistent":
                    counts["uncorroborated_served_notes"] += 1
                elif verdict == "unverifiable":
                    counts["unverifiable_served_notes"] += 1
            redacted = served.get("redacted", 0)
            total_notes = len(served["notes"]) + redacted
            matched = found_reads.get((vault_id, wid), [])
            if not redacted and not matched:
                continue
            ats = [item["at"] for _, item in matched]
            w_reach = (
                writer_reach(vault_id, entry["author"])
                if rejected_authors == 0
                else None
            )
            if (
                len(ats) != len(set(ats))
                or len(matched) > redacted
                or any(at >= total_notes for at in ats)
            ):
                redacted_inconsistent = True
            for src_vault, item in matched:
                if w_reach is None:
                    counts["unverifiable_redacted_reads"] += 1
                    continue
                if src_vault not in w_reach:
                    redacted_inconsistent = True
                    continue
                verdict = corroborate_read_target(src_vault, item["path"], item["checksum"])
                if verdict == "inconsistent":
                    counts["uncorroborated_redacted_reads"] += 1
                    redacted_inconsistent = True
                elif verdict == "unverifiable":
                    counts["unverifiable_redacted_reads"] += 1
            if len(matched) < redacted:
                deficit = redacted - len(matched)
                if w_reach is not None and w_reach.issubset(visible_set):
                    counts["missing_redacted_reads"] += deficit
                else:
                    counts["unverifiable_redacted_reads"] += deficit

        # 7. Mirror git integrity and served mirror pins.
        sync_repo_heads = {
            r["repo"]: [ref["new_head"] for ref in r["refs"]]
            for r in sync["repos"]
            if not r["error"]
        }
        for repo_id in repo_ids:
            mdir = root / "mirrors" / (repo_id + ".git")
            if not mdir.is_dir():
                continue
            for dirpath, _, filenames in os.walk(mdir):
                rel_git = Path(dirpath).relative_to(mdir)
                in_objects = rel_git.parts[:1] == ("objects",)
                for fname in filenames:
                    if fname.endswith(".lock"):
                        counts["git_locks"] += 1
                    if in_objects and is_git_temp_name(fname):
                        counts["temp_files"] += 1
            fsck = run_git(mdir, None, "fsck", "--full", "--no-dangling")
            if fsck.returncode != 0:
                counts["corrupt_git_repos"] += 1
                corrupt_mirrors.add(repo_id)

        checked_pins = set()
        for entries in vault_entries.values():
            for entry in entries:
                served = entry.get("served", entry.get("read_set"))
                for anchor in (*served.get("code", []), *served.get("commits", [])):
                    parsed = parse_anchor_repo_commit(anchor, repo_ids)
                    if parsed is None:
                        unverifiable_mirror_pins += 1
                        continue
                    checked_pins.add(parsed)
        for repo_id, commit in sorted(checked_pins):
            if repo_id not in ready_repos or repo_id in corrupt_mirrors:
                unverifiable_mirror_pins += 1
                continue
            mdir = root / "mirrors" / (repo_id + ".git")
            # Batch mode reports an absent object separately from a Git failure.
            cat = run_git(mdir, None, "cat-file", "--batch-check", data=(commit + "\n").encode())
            if cat.returncode != 0:
                unverifiable_mirror_pins += 1
                continue
            if not cat.stdout.startswith((commit + " commit ").encode()):
                counts["missing_mirror_pins"] += 1
                continue
            # Also verify reachability from at least one configured tracked ref.
            ref_heads = sync_repo_heads.get(repo_id, [])
            reachable = False
            reach_err = False
            for head in ref_heads:
                mb = run_git(mdir, None, "merge-base", "--is-ancestor", commit, head)
                if mb.returncode == 0:
                    reachable = True
                    break
                if mb.returncode != 1:
                    reach_err = True
            if not reachable:
                if reach_err or not ref_heads:
                    unverifiable_mirror_pins += 1
                else:
                    counts["unreachable_mirror_pins"] += 1

        # 8. Capture metadata verification.
        capture_missing_items = 0
        vault_inventory_attested = False
        if capture_meta is None:
            capture_status = "absent"
        else:
            if capture_meta["config_sha256"] != config_sha256:
                counts["capture_mismatches"] += 1
            if mode_arg != "auto" and capture_meta["mode"] != mode_arg:
                counts["capture_mismatches"] += 1
            if "vault_heads" in capture_meta:
                vault_inventory_attested = True
                present_set = set(present_vaults)
                for vid, expected_head in capture_meta["vault_heads"].items():
                    if vid not in visible_set:
                        counts["capture_unverifiable"] += 1
                        continue
                    if vid not in present_set:
                        counts["capture_mismatches"] += 1
                        capture_missing_items += 1
                    elif actual_vault_heads.get(vid) != expected_head:
                        counts["capture_mismatches"] += 1
                for vid in present_vaults:
                    if vid not in capture_meta["vault_heads"]:
                        counts["capture_mismatches"] += 1
            else:
                # Without vault_heads, capture metadata cannot attest the expected vault inventory.
                counts["capture_unverifiable"] += 1
            if "mirror_heads" in capture_meta:
                actual_mirrors = {
                    r["repo"]: {ref["ref"]: ref["new_head"] for ref in r["refs"]}
                    for r in sync["repos"]
                    if not r["error"]
                }
                for repo_id, refs in capture_meta["mirror_heads"].items():
                    if repo_id not in actual_mirrors:
                        counts["capture_mismatches"] += 1
                        capture_missing_items += 1
                        continue
                    for ref_name, expected_oid in refs.items():
                        actual_oid = actual_mirrors[repo_id].get(ref_name)
                        if (
                            actual_oid is None
                            and ref_name == "HEAD"
                            and repo_id in ready_repos
                            and repo_id not in corrupt_mirrors
                        ):
                            mdir = root / "mirrors" / (repo_id + ".git")
                            hp = run_git(mdir, None, "rev-parse", "--verify", "HEAD")
                            txt = hp.stdout.decode("utf-8", errors="replace").strip()
                            if hp.returncode == 0 and OID_RE.fullmatch(txt):
                                actual_oid = txt
                        if actual_oid is None:
                            counts["capture_mismatches"] += 1
                            capture_missing_items += 1
                        elif actual_oid != expected_oid:
                            counts["capture_mismatches"] += 1

            if counts["capture_mismatches"] > 0:
                capture_status = "mismatch"
            elif not capture_meta["writer_stopped"]:
                capture_status = "unstopped"
            elif counts["capture_unverifiable"] > 0:
                capture_status = "unverifiable"
            else:
                capture_status = "attested"

        # 9. Classify individual checks.
        if sync_code != 0 or not sync["ok"] or vault_error or skipped_unreadable > 0 or len(ready_repos) < len(repo_ids):
            rebuild_status = "incomplete"
        elif skipped_oversize > 0:
            rebuild_status = "unverifiable"
        else:
            rebuild_status = "ok"

        if rejected_authors > 0 or corrupt_internal_structure:
            author_status = "incomplete"
        elif counts["missing_authors"] > 0:
            author_status = "missing"
        elif unverifiable_notes > 0 or rebuild_status != "ok":
            author_status = "unverifiable"
        else:
            author_status = "ok"

        if corrupt_internal_structure or counts["damaged_log_lines"] > 0 or counts["empty_log_files"] > 0:
            write_log_status = "incomplete"
        elif counts["unlogged_stamped_lines"] > 0 or counts["missing_committed_writes"] > 0:
            write_log_status = "missing"
        elif unverifiable_notes > 0 or rebuild_status != "ok":
            write_log_status = "unverifiable"
        else:
            write_log_status = "ok"

        if redacted_inconsistent or counts["orphan_read_lines"] > 0:
            redacted_status = "inconsistent"
        elif counts["missing_redacted_reads"] > 0:
            redacted_status = "missing"
        elif counts["unverifiable_redacted_reads"] > 0:
            redacted_status = "unverifiable"
        else:
            redacted_status = "ok"

        if counts["uncorroborated_served_notes"]:
            served_status = "inconsistent"
        elif counts["unverifiable_served_notes"]:
            served_status = "unverifiable"
        else:
            served_status = "ok"

        if counts["unlanded_writes"] > 0 or counts["checksum_mismatches"] > 0 or counts["order_anomalies"] > 0:
            write_checksums_status = "inconsistent"
        elif unverifiable_notes > 0 or rebuild_status != "ok":
            write_checksums_status = "unverifiable"
        else:
            write_checksums_status = "ok"

        if counts["corrupt_git_repos"] > 0 or counts["missing_tracked_files"] > 0:
            git_status = "incomplete"
        elif counts["staged_git_vaults"] > 0:
            git_status = "inconsistent"
        elif counts["git_inspection_errors"] > 0:
            git_status = "unverifiable"
        else:
            git_status = "ok"

        if (counts["uncommitted_hosted_vaults"] or counts["missing_committed_writes"]
                or counts["missing_write_trailers"]):
            hosted_status = "inconsistent"
        elif counts["corrupt_git_repos"] > 0 or counts["git_inspection_errors"] > 0:
            hosted_status = "unverifiable"
        else:
            hosted_status = "ok"

        if counts["missing_mirror_pins"] > 0 or counts["unreachable_mirror_pins"] > 0:
            mirror_pins_status = "inconsistent"
        elif unverifiable_mirror_pins > 0:
            mirror_pins_status = "unverifiable"
        else:
            mirror_pins_status = "ok"

        temp_status = "incomplete" if counts["temp_files"] > 0 else "ok"
        git_locks_status = "incomplete" if counts["git_locks"] > 0 else "ok"
        log_framing_status = (
            "incomplete"
            if (counts["damaged_log_lines"] > 0 or counts["empty_log_files"] > 0 or corrupt_internal_structure)
            else "ok"
        )
        if counts["invalid_utf8_notes"] > 0 or counts["unclosed_frontmatter"] > 0:
            note_encoding_status = "incomplete"
        elif unverifiable_notes > 0:
            note_encoding_status = "unverifiable"
        else:
            note_encoding_status = "ok"

        checks = {
            "rebuild": rebuild_status,
            "authority_logs": {
                "author_records": author_status,
                "write_logs": write_log_status,
                "redacted_read_logs": redacted_status,
            },
            "revisions": {
                "served_notes": served_status,
                "write_checksums": write_checksums_status,
                "git_integrity": git_status,
                "hosted_commits": hosted_status,
                "mirror_pins": mirror_pins_status,
            },
            "file_copies": {
                "temp_files": temp_status,
                "git_locks": git_locks_status,
                "log_framing": log_framing_status,
                "note_encoding": note_encoding_status,
            },
        }

        # 10. Report completeness and consistency separately.
        # Vaults are created on first write. Without a trusted inventory an
        # absent reachable vault could be either lost or never created.
        unknown_inventory = not vault_inventory_attested and len(present_vaults) < len(visible)
        if (
            vaults_dir_missing
            or counts["missing_logged_notes"] > 0
            or counts["missing_tracked_files"] > 0
            or rebuild_status == "incomplete"
            or author_status in ("missing", "incomplete")
            or write_log_status in ("missing", "incomplete")
            or counts["missing_redacted_reads"] > 0
            or temp_status == "incomplete"
            or git_locks_status == "incomplete"
            or log_framing_status == "incomplete"
            or note_encoding_status == "incomplete"
            or git_status == "incomplete"
            or capture_missing_items > 0
        ):
            completeness = "incomplete"
        elif (
            unknown_inventory
            or rebuild_status == "unverifiable"
            or author_status == "unverifiable"
            or write_log_status == "unverifiable"
            or counts["unverifiable_redacted_reads"] > 0
            or counts["unverifiable_served_notes"] > 0
            or git_status == "unverifiable"
            or note_encoding_status == "unverifiable"
            or capture_status == "unverifiable"
        ):
            completeness = "unverifiable"
        else:
            completeness = "complete"

        if (
            write_checksums_status == "inconsistent"
            or served_status == "inconsistent"
            or git_status in ("inconsistent", "incomplete")
            or hosted_status == "inconsistent"
            or mirror_pins_status == "inconsistent"
            or redacted_status in ("missing", "inconsistent")
            or author_status in ("missing", "incomplete")
            or write_log_status in ("missing", "incomplete")
            or temp_status == "incomplete"
            or git_locks_status == "incomplete"
            or log_framing_status == "incomplete"
            or note_encoding_status == "incomplete"
            or capture_status == "mismatch"
        ):
            consistency = "inconsistent"
        elif (
            vaults_dir_missing
            or unknown_inventory
            or served_status == "unverifiable"
            or capture_status in ("absent", "unstopped", "unverifiable")
            or rebuild_status != "ok"
            or author_status == "unverifiable"
            or write_log_status == "unverifiable"
            or redacted_status == "unverifiable"
            or write_checksums_status == "unverifiable"
            or git_status == "unverifiable"
            or hosted_status == "unverifiable"
            or mirror_pins_status == "unverifiable"
            or note_encoding_status == "unverifiable"
        ):
            consistency = "unverifiable"
        else:
            consistency = "consistent"

        rehearsal_ready = (
            completeness == "complete"
            and consistency == "consistent"
            and capture_status == "attested"
        )

        return {
            "consistency": consistency,
            "completeness": completeness,
            "capture_metadata": capture_status,
            "disposable_index": disposable_index,
            "rehearsal_ready": rehearsal_ready,
            "checks": checks,
            "counts": counts,
        }


def run(args):
    backup = checked_path(args.backup)
    binary = checked_path(args.binary)
    git_bin = find_git_binary()
    require(backup.is_dir())
    require(backup not in binary.parents and binary.is_file())
    require(backup not in git_bin.parents)
    require(PERSON_RE.fullmatch(args.person))

    capture_meta = None
    if args.capture is not None:
        capture = checked_path(args.capture)
        require(backup not in capture.parents and regular(capture.lstat()))
        capture_meta = json.loads(capture.read_bytes(), object_pairs_hook=unique_object)
        validate_capture(capture_meta)

    device = backup.stat().st_dev
    require(regular((backup / "exograph.toml").lstat()))
    return inspect_backup(binary, git_bin, backup, device, args.person, args.mode, capture_meta)


def interrupt(signum, frame):
    ignore_interrupts()
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", type=Path)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--as", dest="person", required=True)
    parser.add_argument("--capture", type=Path, default=None)
    parser.add_argument("--mode", choices=("auto", "hosted", "local"), default="auto")
    args = parser.parse_args()
    for sig in INTERRUPTS:
        if signal.getsignal(sig) != signal.SIG_IGN:
            signal.signal(sig, interrupt)
    try:
        report = run(args)
    except KeyboardInterrupt:
        print("Preflight interrupted.", file=sys.stderr)
        return 130
    except (
        OSError,
        ValueError,
        TypeError,
        LookupError,
        AttributeError,
        RecursionError,
        subprocess.TimeoutExpired,
    ):
        print(
            "Cannot verify. Check paths, backup, capture metadata, binary and local identity.",
            file=sys.stderr,
        )
        return 2
    print(json.dumps(report, indent=2))
    return 0 if report["rehearsal_ready"] else 1


if __name__ == "__main__":
    sys.exit(main())
