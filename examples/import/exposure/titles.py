"""Read-only note title parser and vault scanner matching Exograph's loader rules.

Python 3.11 or later, standard library only. Mirrors `exo_vault::frontmatter`,
`exo_vault::parse::title_of`, and `examples/import/main.rs` scanning rules without
modifying or following symlinks in any directory.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat

# Matches `examples/import/main.rs` and Exograph's vault loader.
MAX_NOTE_BYTES = 8 * 1024 * 1024

_SIMPLE_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "0": "\0",
    "a": "\u0007",
    "b": "\u0008",
    "e": "\u001b",
    "f": "\u000c",
    "v": "\u000b",
    "N": "\u0085",
    "_": "\u00a0",
    "L": "\u2028",
    "P": "\u2029",
}


def split_lines(text: str) -> list[str]:
    """Split text at LF, stripping a preceding CR, matching `exo_vault::text::split_lines`."""
    if not text:
        return []
    body = text[:-1] if text.endswith("\n") else text
    return [line[:-1] if line.endswith("\r") else line for line in body.split("\n")]


def _is_blank(line: str) -> bool:
    return not line.strip()


def _starts_with_space_or_tab(line: str) -> bool:
    return line.startswith(" ") or line.startswith("\t")


def _closes_frontmatter(line: str) -> bool:
    stripped = line.rstrip()
    return stripped == "---" or stripped == "..."


def _split_frontmatter_key(line: str) -> tuple[str, str] | None:
    if _is_blank(line):
        return None
    first = line[0]
    if first in (" ", "\t", "#", "-"):
        return None
    if first in ('"', "'"):
        close = line.find(first, 1)
        if close < 0:
            return None
        after = line[close + 1 :].lstrip()
        if not after.startswith(":"):
            return None
        raw_key = line[1:close]
        rest = after[1:]
    else:
        pos = -1
        for idx, ch in enumerate(line):
            if ch == ":" and (idx + 1 == len(line) or line[idx + 1] in (" ", "\t")):
                pos = idx
                break
        if pos < 0:
            return None
        raw_key = line[:pos]
        rest = line[pos + 1 :]
    key = raw_key.strip()
    if not key:
        return None
    return key, rest.strip()


def _strip_comment(text: str) -> str:
    if text.startswith("#"):
        return ""
    pos = text.find(" #")
    if pos < 0:
        pos = text.find("\t#")
    return text[:pos] if pos >= 0 else text


def _plain_scalar(rest: str, continuation: list[str]) -> str | None:
    out = _strip_comment(rest).strip()
    pending_break = False
    for line in continuation:
        trimmed = _strip_comment(line.strip()).strip()
        if not trimmed:
            pending_break = bool(out)
            continue
        if out:
            out += "\n" if pending_break else " "
        pending_break = False
        out += trimmed
    if out in ("", "~", "null", "Null", "NULL"):
        return None
    return out


def _trailing_backslashes(text: str) -> int:
    count = 0
    for ch in reversed(text):
        if ch == "\\":
            count += 1
        else:
            break
    return count


def _join_folded(rest: str, continuation: list[str]) -> str:
    out = rest
    after_blank = False
    for line in continuation:
        trimmed = line.strip()
        if not trimmed:
            out += "\n"
            after_blank = True
            continue
        if _trailing_backslashes(out) % 2 == 1:
            out = out[:-1]
        elif not after_blank:
            out = out.rstrip(" \t") + " "
        after_blank = False
        out += trimmed
    return out


def _double_quoted(text: str) -> str:
    out: list[str] = []
    pos = 1
    length = len(text)
    while pos < length:
        ch = text[pos]
        pos += 1
        if ch == '"':
            return "".join(out)
        if ch != "\\":
            out.append(ch)
            continue
        if pos >= length:
            break
        esc = text[pos]
        pos += 1
        if esc in ("x", "u", "U"):
            want = 2 if esc == "x" else (4 if esc == "u" else 8)
            hex_digits: list[str] = []
            while len(hex_digits) < want and pos < length and text[pos] in "0123456789abcdefABCDEF":
                hex_digits.append(text[pos])
                pos += 1
            decoded = None
            if len(hex_digits) == want:
                code = int("".join(hex_digits), 16)
                if 0 <= code <= 0x10FFFF and not (0xD800 <= code <= 0xDFFF):
                    decoded = chr(code)
            if decoded is not None:
                out.append(decoded)
            else:
                out.append("\\" + esc + "".join(hex_digits))
        else:
            out.append(_SIMPLE_ESCAPES.get(esc, esc))
    return "".join(out)


def _single_quoted(text: str) -> str:
    out: list[str] = []
    pos = 1
    length = len(text)
    while pos < length:
        ch = text[pos]
        pos += 1
        if ch != "'":
            out.append(ch)
        elif pos < length and text[pos] == "'":
            pos += 1
            out.append("'")
        else:
            return "".join(out)
    return "".join(out)


def _is_block_header(rest: str) -> bool:
    hash_pos = rest.find("#")
    header = (rest[:hash_pos] if hash_pos >= 0 else rest).strip()
    if not header or header[0] not in ("|", ">"):
        return False
    return all(ch in "+-" or ch.isascii() and ch.isdigit() for ch in header[1:])


def _block_scalar(rest: str, continuation: list[str]) -> str | None:
    folded = rest.startswith(">")
    indent: int | None = None
    for line in continuation:
        if _is_blank(line):
            continue
        this_indent = len(line) - len(line.lstrip())
        if indent is None or this_indent < indent:
            indent = this_indent
    indent = indent or 0
    out = ""
    pending_break = False
    for line in continuation:
        if _is_blank(line):
            if folded:
                pending_break = bool(out)
            else:
                out += "\n"
            continue
        # Match Rust's byte-offset slice `line.get(indent..)`: fall back if line is shorter.
        text = line[indent:] if indent <= len(line) else line.lstrip()
        text = text.rstrip()
        if folded:
            if out:
                out += "\n" if pending_break else " "
            pending_break = False
            out += text
        else:
            if out and not out.endswith("\n"):
                out += "\n"
            out += text
    out = out.rstrip()
    return out or None


def _is_list_item(line: str) -> bool:
    trimmed = line.strip()
    return trimmed == "-" or trimmed.startswith("- ")


def _looks_like_nested_key(line: str) -> bool:
    trimmed = line.strip()
    if trimmed.startswith(('"', "'")):
        return False
    return trimmed.endswith(":") or ": " in trimmed


def _read_continued(continuation: list[str]) -> str | None:
    for line in continuation:
        if _is_blank(line):
            continue
        if _is_list_item(line) or _looks_like_nested_key(line):
            return None
        return _plain_scalar("", continuation)
    return None


def _read_scalar_value(rest: str, continuation: list[str]) -> str | None:
    if not rest:
        return _read_continued(continuation)
    first = rest[0]
    if first == "#":
        return _read_continued(continuation)
    if first in ("[", "{", "&", "*", "!"):
        return None
    if first in ("|", ">"):
        if _is_block_header(rest):
            return _block_scalar(rest, continuation)
        return _plain_scalar(rest, continuation)
    if first == '"':
        return _double_quoted(_join_folded(rest, continuation))
    if first == "'":
        return _single_quoted(_join_folded(rest, continuation))
    return _plain_scalar(rest, continuation)


def _collapse_whitespace(text: str) -> str | None:
    parts = text.split()
    return " ".join(parts) if parts else None


def parse_frontmatter_title(lines: list[str]) -> tuple[str | None, int]:
    """Return `(title_or_none, frontmatter_line_count)` matching `exo_vault::frontmatter`."""
    if not lines or lines[0].lstrip("\ufeff").rstrip() != "---":
        return None, 0
    end = 0
    for idx in range(1, len(lines)):
        if _closes_frontmatter(lines[idx]):
            end = idx
            break
    if end == 0:
        return None, 0
    content = lines[1:end]
    values: dict[str, str | None] = {}
    idx = 0
    while idx < len(content):
        parsed = _split_frontmatter_key(content[idx])
        if parsed is None:
            idx += 1
            continue
        key, rest = parsed
        end_idx = idx + 1
        list_at_margin = not rest
        while end_idx < len(content):
            nxt = content[end_idx]
            is_item = list_at_margin and (nxt.startswith("- ") or nxt.rstrip() == "-")
            if _is_blank(nxt) or _starts_with_space_or_tab(nxt) or is_item:
                end_idx += 1
            else:
                break
        continuation = content[idx + 1 : end_idx]
        values[key] = _read_scalar_value(rest, continuation)
        idx = end_idx
    raw_title = values.get("title")
    title = _collapse_whitespace(raw_title) if raw_title is not None else None
    return title, end + 1


def _fence_of(line: str) -> tuple[str, int, bool] | None:
    trimmed = line.lstrip()
    if not trimmed:
        return None
    ch = trimmed[0]
    if ch not in ("`", "~"):
        return None
    length = 0
    while length < len(trimmed) and trimmed[length] == ch:
        length += 1
    if length < 3:
        return None
    rest = trimmed[length:]
    if ch == "`" and "`" in rest:
        return None
    return ch, length, bool(rest.strip())


def _heading_of(line: str) -> str | None:
    trimmed = line.lstrip()
    if len(line.encode("utf-8")) - len(trimmed.encode("utf-8")) > 3:
        return None
    level = 0
    while level < len(trimmed) and trimmed[level] == "#":
        level += 1
    if not 1 <= level <= 6:
        return None
    rest = trimmed[level:]
    if rest and rest[0] not in (" ", "\t"):
        return None
    text = rest.strip()
    without = text.rstrip("#")
    if len(without) < len(text) and (not without or without.endswith(" ")):
        text = without.rstrip()
    return text


def file_stem(path: str) -> str:
    """File name of a `/`-separated path without its trailing `.md`."""
    name = path.rsplit("/", 1)[-1]
    return name[:-3] if name.endswith(".md") else name


def parse_title(path: str, raw_bytes: bytes) -> tuple[str, str]:
    """Extract `(title, title_source)` matching `exo_vault::parse::title_of`.

    `title_source` is one of `"frontmatter"`, `"heading"`, or `"filename"`.
    """
    text = raw_bytes.decode("utf-8", errors="replace")
    lines = split_lines(text)
    fm_title, fm_lines = parse_frontmatter_title(lines)
    if fm_title is not None:
        return fm_title, "frontmatter"

    open_fence: tuple[str, int] | None = None
    for idx, line in enumerate(lines):
        if idx < fm_lines:
            continue
        fence = _fence_of(line)
        if open_fence is None:
            if fence is not None:
                open_fence = (fence[0], fence[1])
                continue
            heading = _heading_of(line)
            if heading:
                return heading, "heading"
        else:
            if fence is not None and fence[0] == open_fence[0] and fence[1] >= open_fence[1] and not fence[2]:
                open_fence = None
    return file_stem(path), "filename"


def validate_plain_directory(path: Path) -> Path:
    """Verify `path` is an existing plain directory with no symlink components."""
    if not str(path):
        raise ValueError("directory path is empty")
    parts = path.parts
    if not parts:
        # Path(".") has empty `.parts` in pathlib.
        try:
            st = path.lstat()
        except OSError as exc:
            raise ValueError(f"cannot inspect directory: {exc.strerror or exc}") from exc
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise ValueError("expected a plain directory, without symlinks")
        current = path
    else:
        current = Path(parts[0])
        try:
            st = current.lstat()
        except OSError as exc:
            raise ValueError(f"cannot inspect directory: {exc.strerror or exc}") from exc
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise ValueError("expected a plain directory, without symlinks")
        for part in parts[1:]:
            current = current / part
            try:
                st = current.lstat()
            except OSError as exc:
                raise ValueError(f"cannot inspect directory: {exc.strerror or exc}") from exc
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
                raise ValueError("expected a plain directory, without symlinks")
    try:
        resolved = current.resolve(strict=True)
    except OSError as exc:
        raise ValueError(f"cannot resolve directory: {exc.strerror or exc}") from exc
    if not resolved.is_dir():
        raise ValueError("expected a plain directory, without symlinks")
    return resolved


def read_regular_file_bounded(
    root: Path,
    rel: str,
    max_bytes: int = MAX_NOTE_BYTES,
) -> tuple[bytes | None, str | None]:
    """Read a regular file under `root` at `/`-separated `rel` without following symlinks.

    Returns `(bytes, None)` on success, or `(None, fixed_reason_code)` on failure.
    """
    if not rel or rel.startswith("/") or "\0" in rel:
        return None, "invalid_source_path"
    segments = rel.split("/")
    current = root
    for idx, seg in enumerate(segments):
        if seg in ("", ".", ".."):
            return None, "invalid_source_path"
        current = current / seg
        try:
            st = current.lstat()
        except FileNotFoundError:
            return None, "missing_source_file"
        except PermissionError:
            return None, "unreadable_source_file"
        except OSError:
            return None, "unreadable_source_file"
        if stat.S_ISLNK(st.st_mode):
            return None, "symlink_in_source"
        if idx < len(segments) - 1:
            if not stat.S_ISDIR(st.st_mode):
                return None, "missing_source_file"
        else:
            if not stat.S_ISREG(st.st_mode):
                return None, "non_regular_source_file"
            if st.st_size > max_bytes:
                return None, "oversize_source_file"

    flags = os.O_RDONLY
    for flag_name in ("O_NOFOLLOW", "O_NONBLOCK"):
        flags |= getattr(os, flag_name, 0)
    try:
        fd = os.open(current, flags)
    except FileNotFoundError:
        return None, "missing_source_file"
    except OSError:
        return None, "unreadable_source_file"
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, "non_regular_source_file"
        if st.st_size > max_bytes:
            return None, "oversize_source_file"
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(65536, max_bytes - total + 1))
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                return None, "oversize_source_file"
            chunks.append(chunk)
        return b"".join(chunks), None
    except OSError:
        return None, "unreadable_source_file"
    finally:
        os.close(fd)


@dataclass(frozen=True)
class VaultNote:
    vault_path: str
    filename: str
    title: str
    title_source: str
    size: int
    sha256: str


@dataclass(frozen=True)
class VaultScan:
    notes: list[VaultNote]
    complete: bool
    missing_data_reasons: list[str]
    unreadable_count: int


def scan_vault_notes(vault_root: Path) -> VaultScan:
    """Scan existing `.md` notes in `vault_root` using Exograph's loader rules.

    Read-only: skips hidden directories, symlinks, non-regular files, non-`.md` files,
    oversize files, and non-UTF-8 filenames. Records any unreadable directory or file as
    incomplete scan data so missing data is never reported as an empty vault.
    """
    notes: list[VaultNote] = []
    reasons: set[str] = set()
    unreadable_count = 0

    pending: list[str] = [""]
    while pending:
        rel_dir = pending.pop()
        disk_dir = vault_root / rel_dir if rel_dir else vault_root
        try:
            with os.scandir(disk_dir) as entries:
                items = list(entries)
        except OSError:
            reasons.add("incomplete_vault_scan")
            unreadable_count += 1
            continue

        for entry in items:
            name = entry.name
            try:
                name.encode("utf-8", errors="strict")
            except UnicodeEncodeError:
                # Loader skips non-UTF-8 paths (Contract 0).
                continue
            rel = f"{rel_dir}/{name}" if rel_dir else name
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                reasons.add("incomplete_vault_scan")
                unreadable_count += 1
                continue

            if stat.S_ISLNK(st.st_mode):
                continue
            if stat.S_ISDIR(st.st_mode):
                if name.startswith("."):
                    continue
                pending.append(rel)
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if not name.endswith(".md"):
                continue
            if st.st_size > MAX_NOTE_BYTES:
                continue

            raw, err = read_regular_file_bounded(vault_root, rel, MAX_NOTE_BYTES)
            if raw is None:
                if err != "oversize_source_file":
                    reasons.add("incomplete_vault_scan")
                    unreadable_count += 1
                continue
            title, title_source = parse_title(rel, raw)
            notes.append(
                VaultNote(
                    vault_path=rel,
                    filename=name,
                    title=title,
                    title_source=title_source,
                    size=len(raw),
                    sha256=hashlib.sha256(raw).hexdigest(),
                )
            )

    notes.sort(key=lambda item: item.vault_path)
    return VaultScan(
        notes=notes,
        complete=not reasons,
        missing_data_reasons=sorted(reasons),
        unreadable_count=unreadable_count,
    )
