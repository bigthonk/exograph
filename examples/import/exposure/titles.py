"""Read-only note title parser and descriptor-relative vault scanner.

Python 3.11 or later, standard library only. Mirrors `exo_vault::frontmatter`,
`exo_vault::parse::title_of`, and `examples/import/main.rs` scanning rules using
descriptor-relative (`dir_fd`) no-follow opens on POSIX so symlink replacement
cannot escape the validated tree.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat

# Matches `examples/import/main.rs` and Exograph's vault loader.
MAX_NOTE_BYTES = 8 * 1024 * 1024

_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)

# Exact Unicode White_Space set matching Rust's `char::is_whitespace()`.
# Unlike Python's `str.isspace()`, this excludes U+001C..U+001F.
_RUST_WHITESPACE = frozenset(
    "\t\n\x0b\x0c\r \u0085\u00a0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000"
)
_RUST_WS_CHARS = "".join(_RUST_WHITESPACE)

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


def rust_strip(text: str) -> str:
    return text.strip(_RUST_WS_CHARS)


def _r_strip(text: str) -> str:
    return rust_strip(text)


def _r_lstrip(text: str) -> str:
    return text.lstrip(_RUST_WS_CHARS)


def _r_rstrip(text: str) -> str:
    return text.rstrip(_RUST_WS_CHARS)


def _collapse_rust_whitespace(text: str) -> str | None:
    """Match `exo_vault::frontmatter::Frontmatter::text` whitespace collapsing."""
    out: list[str] = []
    gap = False
    for ch in text:
        if ch in _RUST_WHITESPACE:
            gap = True
        else:
            if gap and out:
                out.append(" ")
            gap = False
            out.append(ch)
    result = "".join(out)
    return result if result else None


def split_lines(text: str) -> list[str]:
    """Split text at LF, stripping a preceding CR, matching `exo_vault::text::split_lines`."""
    if not text:
        return []
    body = text[:-1] if text.endswith("\n") else text
    return [line[:-1] if line.endswith("\r") else line for line in body.split("\n")]


def _is_blank(line: str) -> bool:
    return not _r_strip(line)


def _starts_with_space_or_tab(line: str) -> bool:
    return line.startswith(" ") or line.startswith("\t")


def _closes_frontmatter(line: str) -> bool:
    stripped = _r_rstrip(line)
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
        after = _r_lstrip(line[close + 1 :])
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
    key = _r_strip(raw_key)
    if not key:
        return None
    return key, _r_strip(rest)


def _strip_comment(text: str) -> str:
    """Match `exo_vault::frontmatter::strip_comment` (`" #"` checked before `"\\t#"`)."""
    if text.startswith("#"):
        return ""
    pos = text.find(" #")
    if pos < 0:
        pos = text.find("\t#")
    return text[:pos] if pos >= 0 else text


def _plain_scalar(rest: str, continuation: list[str]) -> str | None:
    out = _r_strip(_strip_comment(rest))
    pending_break = False
    for line in continuation:
        trimmed = _r_strip(_strip_comment(_r_strip(line)))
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
        trimmed = _r_strip(line)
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
    header = _r_strip(rest[:hash_pos] if hash_pos >= 0 else rest)
    if not header or header[0] not in ("|", ">"):
        return False
    return all(ch in "+-" or (ch.isascii() and ch.isdigit()) for ch in header[1:])


def _block_scalar(rest: str, continuation: list[str]) -> str | None:
    folded = rest.startswith(">")
    indent: int | None = None
    for line in continuation:
        if _is_blank(line):
            continue
        this_indent = len(line.encode("utf-8")) - len(_r_lstrip(line).encode("utf-8"))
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
        encoded = line.encode("utf-8")
        try:
            text = encoded[indent:].decode("utf-8") if indent <= len(encoded) else _r_lstrip(line)
        except UnicodeDecodeError:
            text = _r_lstrip(line)
        text = _r_rstrip(text)
        if folded:
            if out:
                out += "\n" if pending_break else " "
            pending_break = False
            out += text
        else:
            if out and not out.endswith("\n"):
                out += "\n"
            out += text
    out = _r_rstrip(out)
    return out or None


def _is_list_item(line: str) -> bool:
    trimmed = _r_strip(line)
    return trimmed == "-" or trimmed.startswith("- ")


def _looks_like_nested_key(line: str) -> bool:
    trimmed = _r_strip(line)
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


def parse_frontmatter_title(lines: list[str]) -> tuple[str | None, int]:
    """Return `(title_or_none, frontmatter_line_count)` matching `exo_vault::frontmatter`."""
    if not lines or _r_rstrip(lines[0].lstrip("\ufeff")) != "---":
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
            is_item = list_at_margin and (nxt.startswith("- ") or _r_rstrip(nxt) == "-")
            if _is_blank(nxt) or _starts_with_space_or_tab(nxt) or is_item:
                end_idx += 1
            else:
                break
        continuation = content[idx + 1 : end_idx]
        values[key] = _read_scalar_value(rest, continuation)
        idx = end_idx
    raw_title = values.get("title")
    title = _collapse_rust_whitespace(raw_title) if raw_title is not None else None
    return title, end + 1


def _fence_of(line: str) -> tuple[str, int, bool] | None:
    trimmed = _r_lstrip(line)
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
    return ch, length, bool(_r_strip(rest))


def _heading_of(line: str) -> str | None:
    trimmed = _r_lstrip(line)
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
    text = _r_strip(rest)
    without = text.rstrip("#")
    if len(without) < len(text) and (not without or without.endswith(" ")):
        text = _r_rstrip(without)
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


def _open_dir_step(name: str, dir_fd: int | None = None) -> int:
    if os.open not in os.supports_dir_fd:
        raise ValueError("POSIX descriptor-relative filesystem support is required")
    flags = os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW
    if dir_fd is None:
        fd = os.open(name, flags)
    else:
        fd = os.open(name, flags, dir_fd=dir_fd)
    try:
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode):
            os.close(fd)
            raise ValueError("expected a plain directory, without symlinks")
    except OSError:
        os.close(fd)
        raise
    return fd


def reject_parent_traversal(path: Path) -> None:
    """Reject empty paths or any `..` segment so lexical normalization cannot probe paths."""
    raw = str(path)
    if not raw or ".." in path.parts:
        raise ValueError("parent traversal ('..') is not allowed in directory paths")


def open_plain_directory(path: Path) -> int:
    """Open `path` step-by-step with `O_DIRECTORY | O_NOFOLLOW`, returning an owned `dir_fd`.

    Rejects `..` segments and never calls `Path.resolve()`, avoiding symlink resolution.
    """
    reject_parent_traversal(path)
    parts = path.parts
    cur_fd: int | None = None
    try:
        if not parts:
            cur_fd = _open_dir_step(".")
        else:
            cur_fd = _open_dir_step(parts[0])
            for part in parts[1:]:
                nxt = _open_dir_step(part, dir_fd=cur_fd)
                os.close(cur_fd)
                cur_fd = nxt
        return cur_fd
    except ValueError:
        if cur_fd is not None:
            os.close(cur_fd)
        raise
    except OSError as exc:
        if cur_fd is not None:
            os.close(cur_fd)
        raise ValueError("expected a plain directory, without symlinks") from exc


def _ancestor_inodes(dir_fd: int) -> set[tuple[int, int]]:
    """Collect `(st_dev, st_ino)` for `dir_fd` and every ancestor directory up to `/`."""
    seen: set[tuple[int, int]] = set()
    cur_fd = os.dup(dir_fd)
    try:
        while True:
            st = os.fstat(cur_fd)
            ident = (st.st_dev, st.st_ino)
            if ident in seen:
                break
            seen.add(ident)
            nxt = os.open("..", os.O_RDONLY | _O_DIRECTORY, dir_fd=cur_fd)
            os.close(cur_fd)
            cur_fd = nxt
    except OSError:
        pass
    finally:
        os.close(cur_fd)
    return seen


def directories_overlap_fd(fd_a: int, fd_b: int) -> bool:
    """Return True if `fd_a` and `fd_b` are the same directory or one contains the other."""
    st_a = os.fstat(fd_a)
    st_b = os.fstat(fd_b)
    id_a = (st_a.st_dev, st_a.st_ino)
    id_b = (st_b.st_dev, st_b.st_ino)
    if id_a == id_b:
        return True
    return id_a in _ancestor_inodes(fd_b) or id_b in _ancestor_inodes(fd_a)


def ancestry(dir_fd: int) -> tuple[list[tuple[int, int]], list[tuple[int, int]]] | None:
    """Place `dir_fd` among its ancestors, each named by `(st_dev, st_ino)`, nearest first.

    Returns `(chain, roots)`: `chain` starts with `dir_fd` itself and ends at the top of the
    file system, and `roots` holds every ancestor that has an `exograph.toml` and whose
    `vaults` entry is the directory below it on the chain. Such an ancestor is an Exograph
    root with `dir_fd` in or under its `vaults/`, whatever the directories are called. Looks
    up `..` from `dir_fd` and opens nothing. None when a step cannot be looked at: the place
    is then unknown, which callers must not read as "outside every root".
    """
    chain: list[tuple[int, int]] = []
    roots: list[tuple[int, int]] = []
    try:
        st = os.fstat(dir_fd)
        below = (st.st_dev, st.st_ino)
        chain.append(below)
        up = ".."
        while True:
            st = os.stat(up, dir_fd=dir_fd)
            here = (st.st_dev, st.st_ino)
            if here == below:
                return chain, roots
            if here in chain or len(chain) > 4096:
                return None
            chain.append(here)
            try:
                os.lstat(f"{up}/exograph.toml", dir_fd=dir_fd)
                vaults = os.lstat(f"{up}/vaults", dir_fd=dir_fd)
            except FileNotFoundError:
                pass
            else:
                if (vaults.st_dev, vaults.st_ino) == below:
                    roots.append(here)
            below = here
            up += "/.."
    except OSError:
        return None


def enters_managed_vaults(dir_fd: int, name: str) -> bool:
    """Whether the entry `name` of `dir_fd` is the `vaults` directory of an Exograph root:
    `dir_fd` holds an `exograph.toml`, and `name` and `vaults` are one entry there. An entry
    that cannot be looked at counts as one.
    """
    try:
        os.lstat("exograph.toml", dir_fd=dir_fd)
        target = os.lstat(name, dir_fd=dir_fd)
        vaults = os.lstat("vaults", dir_fd=dir_fd)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return (target.st_dev, target.st_ino) == (vaults.st_dev, vaults.st_ino)


def served_folder_name(name: str) -> bool:
    """Whether the server reads the notes of a folder called `name` inside a vault
    (`exo_vault::path::is_folder_name`): UTF-8, not empty, no leading dot, and no `/`, `\\`
    or NUL. What lies in any other folder is served to nobody.
    """
    if not name or name.startswith(".") or any(ch in name for ch in "/\\\0"):
        return False
    try:
        name.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        return False
    return True


def holds_config(dir_fd: int) -> bool:
    """Whether the directory at `dir_fd` is an Exograph root of its own: it has an entry
    `exograph.toml`. One that cannot be looked at counts as one. Opens and lists nothing.
    """
    try:
        os.lstat("exograph.toml", dir_fd=dir_fd)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return True


def _read_fd_bounded(fd: int, max_bytes: int) -> tuple[bytes | None, str | None]:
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


def read_regular_file_at(
    root_fd: int,
    rel: str,
    max_bytes: int = MAX_NOTE_BYTES,
    *,
    refuse_managed: bool = False,
    served_only: bool = False,
) -> tuple[bytes | None, str | None]:
    """Read a regular file at `/`-separated `rel` relative to `root_fd` without following symlinks.

    With `refuse_managed`, a path that goes into the `vaults/` of an Exograph root below
    `root_fd` is not opened: a caller's reach in one root says nothing about another's vaults.

    With `served_only`, `root_fd` lies in a vault and is read for a caller of its root. Each
    folder on the way down is then held to the rule that led to `root_fd`: one the server
    does not read, or one that is a root of its own, is not entered.
    """
    if not rel or rel.startswith("/") or "\0" in rel:
        return None, "invalid_source_path"
    segments = rel.split("/")
    for seg in segments:
        if seg in ("", ".", ".."):
            return None, "invalid_source_path"

    cur_fd = root_fd
    owned_fd: int | None = None
    try:
        for seg in segments[:-1]:
            if refuse_managed and enters_managed_vaults(cur_fd, seg):
                return None, "source_not_in_caller_reach"
            if served_only and not served_folder_name(seg):
                return None, "source_not_in_caller_reach"
            try:
                nxt = os.open(seg, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW, dir_fd=cur_fd)
            except FileNotFoundError:
                return None, "missing_source_file"
            except OSError as exc:
                if exc.errno == getattr(os, "ELOOP", 40):
                    return None, "symlink_in_source"
                try:
                    st = os.lstat(seg, dir_fd=cur_fd)
                    if stat.S_ISLNK(st.st_mode):
                        return None, "symlink_in_source"
                    if not stat.S_ISDIR(st.st_mode):
                        return None, "missing_source_file"
                except FileNotFoundError:
                    return None, "missing_source_file"
                except OSError:
                    pass
                return None, "unreadable_source_file"
            if owned_fd is not None:
                os.close(owned_fd)
            owned_fd = nxt
            cur_fd = nxt
            if served_only and holds_config(cur_fd):
                return None, "source_not_in_caller_reach"

        leaf = segments[-1]
        try:
            file_fd = os.open(leaf, os.O_RDONLY | _O_NOFOLLOW | _O_NONBLOCK, dir_fd=cur_fd)
        except FileNotFoundError:
            return None, "missing_source_file"
        except OSError as exc:
            if exc.errno == getattr(os, "ELOOP", 40):
                return None, "symlink_in_source"
            try:
                st = os.lstat(leaf, dir_fd=cur_fd)
                if stat.S_ISLNK(st.st_mode):
                    return None, "symlink_in_source"
                if not stat.S_ISREG(st.st_mode):
                    return None, "non_regular_source_file"
            except FileNotFoundError:
                return None, "missing_source_file"
            except OSError:
                pass
            return None, "unreadable_source_file"
        try:
            return _read_fd_bounded(file_fd, max_bytes)
        finally:
            os.close(file_fd)
    finally:
        if owned_fd is not None:
            os.close(owned_fd)


def stat_entry_at(root_fd: int, rel: str) -> tuple[os.stat_result | None, str | None]:
    """Descriptor-relative `lstat` for `/`-separated `rel` without following any symlink."""
    if not rel or rel.startswith("/") or "\0" in rel:
        return None, "invalid_path"
    segments = rel.split("/")
    if any(seg in ("", ".", "..") for seg in segments):
        return None, "invalid_path"

    cur_fd = root_fd
    owned_fd: int | None = None
    try:
        for seg in segments[:-1]:
            try:
                nxt = os.open(seg, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW, dir_fd=cur_fd)
            except FileNotFoundError:
                return None, "missing"
            except OSError:
                return None, "unreadable"
            if owned_fd is not None:
                os.close(owned_fd)
            owned_fd = nxt
            cur_fd = nxt
        try:
            return os.lstat(segments[-1], dir_fd=cur_fd), None
        except FileNotFoundError:
            return None, "missing"
        except OSError:
            return None, "unreadable"
    finally:
        if owned_fd is not None:
            os.close(owned_fd)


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
    entries: dict[str, str]
    incomplete_dirs: frozenset[str]
    complete: bool
    missing_data_reasons: list[str]
    unreadable_count: int


def scan_vault_notes_fd(
    vault_fd: int,
    scandir_fn=os.scandir,
    *,
    abs_len: int | None = None,
    path_max: int | None = None,
) -> VaultScan:
    """Scan a vault relative to an open `vault_fd` matching `examples/import/main.rs::scan`.

    Uses `os.scandir(dir_fd)` directly (which does not take ownership of or close `dir_fd`),
    iterating entries incrementally so a mid-listing I/O error preserves already-yielded
    readable siblings and marks the parent directory in `incomplete_dirs` (matching Rust's
    `unreadable_entry`), distinct from an unreadable directory open (`entries[rel] = "unreadable"`).

    Like the planner, refuses a vault whose own listing cannot be opened or gives no entry
    but an error (`ValueError`): nothing can be compared with such an inventory.

    `abs_len` is the byte length of the vault's absolute path and `path_max` the system's
    limit. The planner names every entry by its whole path, so with both given an entry at
    or past the limit is `unreadable` here as it is there, although a descriptor reaches it.
    """
    notes: list[VaultNote] = []
    entries_map: dict[str, str] = {}
    incomplete_dirs: set[str] = set()
    reasons: set[str] = set()
    unreadable_count = 0

    def past_limit(rel: str, extra: int = 0) -> bool:
        if abs_len is None or path_max is None:
            return False
        return abs_len + 1 + len(rel.encode("utf-8")) + extra >= path_max

    if abs_len is not None and path_max is not None and abs_len + 2 >= path_max:
        raise ValueError("cannot list the vault directory: its path is too long")

    def walk(dir_fd: int, rel_dir: str) -> None:
        nonlocal unreadable_count
        try:
            scanner = scandir_fn(dir_fd)
        except OSError:
            if not rel_dir:
                raise ValueError("cannot list the vault directory") from None
            reasons.add("incomplete_vault_scan")
            entries_map[rel_dir or "."] = "unreadable"
            unreadable_count += 1
            return

        items = []
        with scanner as it:
            while True:
                try:
                    entry = next(it)
                except StopIteration:
                    break
                except OSError:
                    reasons.add("incomplete_vault_scan")
                    incomplete_dirs.add(rel_dir or ".")
                    unreadable_count += 1
                    break
                items.append(entry)
        if not rel_dir and not items and "." in incomplete_dirs:
            raise ValueError("cannot list any entry of the vault directory")

        for entry in items:
            name = entry.name
            try:
                name.encode("utf-8", errors="strict")
            except UnicodeEncodeError:
                continue
            rel = f"{rel_dir}/{name}" if rel_dir else name
            if past_limit(rel):
                reasons.add("incomplete_vault_scan")
                entries_map[rel] = "unreadable"
                unreadable_count += 1
                continue
            try:
                st = os.lstat(name, dir_fd=dir_fd)
            except OSError:
                reasons.add("incomplete_vault_scan")
                entries_map[rel] = "unreadable"
                unreadable_count += 1
                continue

            if stat.S_ISLNK(st.st_mode):
                entries_map[rel] = "symlink"
                continue
            if stat.S_ISDIR(st.st_mode):
                if name.startswith("."):
                    entries_map[rel] = "hidden_directory"
                    continue
                if past_limit(rel, extra=2):
                    # The planner lists `<directory>/.` before it trusts a listing.
                    reasons.add("incomplete_vault_scan")
                    entries_map[rel] = "unreadable"
                    unreadable_count += 1
                    continue
                try:
                    child_fd = os.open(name, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW, dir_fd=dir_fd)
                except OSError as exc:
                    if exc.errno == getattr(os, "ELOOP", 40):
                        entries_map[rel] = "symlink"
                        continue
                    reasons.add("incomplete_vault_scan")
                    entries_map[rel] = "unreadable"
                    unreadable_count += 1
                    continue
                entries_map[rel] = "directory"
                try:
                    walk(child_fd, rel)
                finally:
                    os.close(child_fd)
                continue

            if not stat.S_ISREG(st.st_mode):
                entries_map[rel] = "not_regular"
                continue
            if not name.endswith(".md"):
                entries_map[rel] = "not_markdown"
                continue
            if st.st_size > MAX_NOTE_BYTES:
                entries_map[rel] = "oversize"
                continue

            try:
                file_fd = os.open(name, os.O_RDONLY | _O_NOFOLLOW | _O_NONBLOCK, dir_fd=dir_fd)
            except OSError as exc:
                if exc.errno == getattr(os, "ELOOP", 40):
                    entries_map[rel] = "symlink"
                    continue
                reasons.add("incomplete_vault_scan")
                entries_map[rel] = "unreadable"
                unreadable_count += 1
                continue
            try:
                raw, err = _read_fd_bounded(file_fd, MAX_NOTE_BYTES)
            finally:
                os.close(file_fd)
            if raw is None:
                if err == "oversize_source_file":
                    entries_map[rel] = "oversize"
                else:
                    reasons.add("incomplete_vault_scan")
                    entries_map[rel] = "unreadable"
                    unreadable_count += 1
                continue
            entries_map[rel] = "note"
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

    walk(vault_fd, "")
    notes.sort(key=lambda item: item.vault_path)
    return VaultScan(
        notes=notes,
        entries=entries_map,
        incomplete_dirs=frozenset(incomplete_dirs),
        complete=not reasons,
        missing_data_reasons=sorted(reasons),
        unreadable_count=unreadable_count,
    )


def scan_vault_notes(vault_root: Path) -> VaultScan:
    """Convenience wrapper that opens `vault_root` with `O_DIRECTORY | O_NOFOLLOW` and scans it."""
    vault_fd = open_plain_directory(vault_root)
    try:
        return scan_vault_notes_fd(vault_fd)
    finally:
        os.close(vault_fd)
