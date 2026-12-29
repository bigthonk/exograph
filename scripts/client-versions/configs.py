#!/usr/bin/env python3
"""Read-only inspection of explicit client configs, binaries and opaque root identities.

Standard library only (Python 3.9+). Never scans directories, never modifies files,
and never returns or prints credential values.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import shlex
import stat
import subprocess
from typing import Any
from urllib.parse import urlsplit, urlunsplit

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover - Python 3.9/3.10 fallback
    tomllib = None

CLIENTS = ("claude-code", "claude-desktop", "cursor", "codex")
ALL_TARGETS = ("claude-code", "claude-desktop", "cursor", "codex", "ui", "http")
CLIENT_LABELS = {
    "claude-code": "Claude Code",
    "claude-desktop": "Claude Desktop",
    "cursor": "Cursor",
    "codex": "Codex",
    "ui": "UI",
    "http": "HTTP",
}

DEFAULT_EXEC_PATH = "/usr/bin:/bin"
VALUE_FLAGS_REQUIRED = ("--root", "--as", "--for", "--agent")
# The whole of what `parse_exograph_args` reads from an Exograph command line. A printed
# command line shows these and nothing else of the arguments (see `sanitize_command_line`).
EXOGRAPH_SUBCOMMANDS = ("serve", "ui", "sync", "call", "init", "demo", "repo", "credential")
EXOGRAPH_VALUE_FLAGS = ("--root", "--http", "--port", "--as", "--for", "--agent")
EXOGRAPH_BARE_FLAGS = ("--ui",)

ENV_FLAGS_NO_ARG = {"-i", "--ignore-environment", "-0", "--null", "-v", "--debug"}

TOKEN_PATTERN = re.compile(
    r"(?i)\b(?:exg_[A-Za-z0-9_-]{4,}|exgui_[A-Za-z0-9_-]{4,}|sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{10,})\b"
)
BEARER_PATTERN = re.compile(r"(?i)\bBearer\s+\S+")
VERSION_PATTERN = re.compile(
    r"(?:^|\s)exograph\s+([0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.]{1,24})?(?:\+[A-Za-z0-9._-]{1,24})?)(?=$|\s)"
)
STRICT_VERSION_PATTERN = re.compile(
    r"^[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.]{1,24})?(?:\+[A-Za-z0-9._-]{1,24})?$"
)
STRICT_IDENTITY_PATTERN = re.compile(r"^(?:person|agent|team):[a-z0-9][a-z0-9_-]{0,63}$")
SCHEMA_LINE_PATTERN = re.compile(r"^\s*schema\s*=\s*([0-9]+)\s*(?:#.*)?$")
TRIPLE_PATTERN = re.compile(r"^[a-z0-9_]+-[a-z0-9_]+-[a-z0-9_]+(?:-[a-z0-9_]+)?$")


def normalize_release(version: str | None) -> str | None:
    """Normalize a release string such as 'v0.2.0' or 'exograph 0.2.0' to '0.2.0'."""
    if version is None:
        return None
    text = version.strip()
    if not text:
        return None
    if text.lower().startswith("exograph "):
        text = text.split(None, 1)[1].strip()
    if len(text) > 1 and text[0] in ("v", "V") and text[1].isdigit():
        text = text[1:]
    return text


def validate_version_field(raw: Any) -> str | None:
    """Validate an untrusted version string against a strict semver allowlist."""
    if not isinstance(raw, str):
        return None
    norm = normalize_release(raw)
    if (
        norm
        and len(norm) <= 48
        and STRICT_VERSION_PATTERN.fullmatch(norm)
        and not TOKEN_PATTERN.search(norm)
    ):
        return norm
    return None


def validate_server_name_field(raw: Any) -> str | None:
    """Validate an untrusted serverInfo.name string (Exograph always reports 'exograph')."""
    if isinstance(raw, str) and raw.strip() == "exograph":
        return "exograph"
    return None


def validate_chain_field(raw: Any) -> list[str] | None:
    """Validate an untrusted server.chain list against Exograph's identity grammar."""
    if not isinstance(raw, list) or not raw:
        return None
    out: list[str] = []
    for item in raw:
        if (
            not isinstance(item, str)
            or not STRICT_IDENTITY_PATTERN.fullmatch(item)
            or TOKEN_PATTERN.search(item)
        ):
            return None
        out.append(item)
    return out


def redact_secret_text(text: str) -> str:
    """Remove obvious credential/token shapes from text before reporting."""
    out = BEARER_PATTERN.sub("Bearer [redacted]", text)
    out = TOKEN_PATTERN.sub("[redacted]", out)
    return out


INVALID_URL = "[invalid-url]"
_URL_SCHEME_PATTERN = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*):(?=[/\\])")
_URL_HOSTPORT_PATTERN = re.compile(
    r"^(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9._-]+)(?::([0-9]{1,5}))?$"
)
OMITTED = "[omitted]"
# the environment variables `_strip_env_wrapper` and `_extract_server_entry` read
ENV_NAMES_READ = ("EXOGRAPH_ROOT", "PATH", "HOME")
_ENV_BARE_CLUSTER_PATTERN = re.compile(r"^-[i0v]+$")
_PORT_PATTERN = re.compile(r"[0-9]{1,5}")
_PATH_PUNCTUATION = "._-+~/"


def _split_at_first(text: str, chars: str) -> tuple[str, str]:
    for i, ch in enumerate(text):
        if ch in chars:
            return text[:i], text[i:]
    return text, ""


def sanitize_url(raw: str) -> tuple[str, bool]:
    """Return a URL that is safe to print, and whether anything was left out.

    Only what is known to be harmless is kept: the scheme, a host name or address made of host
    characters, a numeric port and the path. Userinfo, the query and the fragment are replaced,
    and token-shaped text is removed from the host and the path. A value whose authority cannot
    be told apart from credentials (`https:/user:pass@host`, backslashes, percent-encoded or
    empty authorities, white space) is not repaired: it is omitted as `[invalid-url]`.
    """
    text = raw.strip()
    if not text:
        return ("", False)
    if any(ch.isspace() or ord(ch) < 0x20 or ch == "\\" for ch in text):
        return (INVALID_URL, True)

    redacted = False
    scheme = ""
    authority: str | None = None
    authority_prefix = ""
    match = _URL_SCHEME_PATTERN.match(text)
    if match:
        scheme = match.group(1)
        rest = text[match.end() :]
        if not rest.startswith("//") or (rest.startswith("///") and scheme.lower() != "file"):
            return (INVALID_URL, True)
        authority, rest = _split_at_first(rest[2:], "/?#")
        authority_prefix = "//"
    elif text.startswith("//"):
        authority, rest = _split_at_first(text[2:], "/?#")
        authority_prefix = "//"
    else:
        head, tail = _split_at_first(text, "/?#")
        if "@" in head:
            # `user:pass@host/mcp` and `https:user:pass@host/mcp`: userinfo without `//`
            authority, rest = head, tail
        else:
            rest = text

    netloc = ""
    if authority is not None:
        if "@" in authority:
            authority = authority.rsplit("@", 1)[1]
            netloc = "[redacted]@"
            redacted = True
        if authority or scheme.lower() != "file":
            host_match = _URL_HOSTPORT_PATTERN.match(authority)
            if host_match is None:
                return (INVALID_URL, True)
            port_text = host_match.group(2)
            if port_text is not None and int(port_text) > 65535:
                return (INVALID_URL, True)
            clean_host = redact_secret_text(host_match.group(1))
            if clean_host != host_match.group(1):
                redacted = True
            netloc += clean_host + (f":{port_text}" if port_text is not None else "")

    before_fragment, hash_mark, fragment = rest.partition("#")
    path, question_mark, query = before_fragment.partition("?")
    clean_path = redact_secret_text(path)
    if clean_path != path:
        redacted = True
    out = (f"{scheme}:" if scheme else "") + authority_prefix + netloc + clean_path
    if question_mark and query:
        out += "?[redacted]"
        redacted = True
    if hash_mark and fragment:
        out += "#[redacted]"
        redacted = True
    return (out, redacted)


def safe_path_text(text: str) -> str | None:
    """Return `text` if it is safe to print as a path, else None.

    A path is letters, digits and `._-+~/`. Whatever needs another character is not printed
    at all: `:`, `@`, `?`, `#`, `=`, `%`, quotes, white space and control characters are how a
    URL, an assignment or a whole command in one string carries a credential. Token-shaped
    parts are replaced first.
    """
    if not text:
        return None
    shown = redact_secret_text(text)
    plain = shown.replace("[redacted]", "")
    if all(ch.isalnum() or ch in _PATH_PUNCTUATION for ch in plain):
        return shown
    return None


def redact_path_text(
    path_text: str, home: pathlib.Path | None, redact_paths: bool, *, opaque_label: str | None = None
) -> str:
    """Always strip token-shaped secrets from paths, and optionally abbreviate local paths."""
    if not path_text:
        return path_text
    safe_text = redact_secret_text(path_text)
    if not redact_paths:
        return safe_text
    if opaque_label:
        return opaque_label
    if home is not None:
        home_str = redact_secret_text(str(home))
        real_home = redact_secret_text(os.path.realpath(str(home)))
        for prefix in (home_str, real_home):
            if safe_text == prefix:
                return "~"
            if safe_text.startswith(prefix + os.sep):
                return "~" + safe_text[len(prefix) :]
    if os.path.isabs(safe_text):
        return f"<path>/{pathlib.Path(safe_text).name}"
    return safe_text


def _strip_env_wrapper(
    cmd: str,
    args: list[str],
    *,
    base_env_root: str | None,
    base_env_path: str | None,
    base_env_home: str | None,
) -> dict[str, Any]:
    """Unwrap `/usr/bin/env [flags...] [--] [KEY=VAL...] <program> [args...]` safely.

    Honors `-`/`-i`/`--ignore-environment`, `-u`/`--unset`, and `--` (which ends env options
    while still allowing subsequent `KEY=VAL` assignments). Marks `-S`/`--split-string` or
    `-C`/`--chdir` as opaque because they cannot be resolved safely without executing env.
    """
    if pathlib.Path(cmd).name != "env" or not args:
        return {
            "command": cmd,
            "args": args,
            "env_root": base_env_root,
            "env_path": base_env_path,
            "env_home": base_env_home,
            "path_unset": False,
            "home_unset": False,
            "cleared_env": False,
            "opaque_wrapper": False,
            "redacted_any": False,
        }

    pos = 0
    end_of_options = False
    env_root = base_env_root
    env_path = base_env_path
    env_home = base_env_home
    path_unset = False
    home_unset = False
    cleared_env = False
    opaque_wrapper = False
    redacted_any = False

    while pos < len(args):
        tok = args[pos]
        if not end_of_options:
            if tok == "--":
                end_of_options = True
                pos += 1
                continue
            if tok in ("-", "-i", "--ignore-environment"):
                cleared_env = True
                env_root = None
                env_path = None
                env_home = None
                path_unset = True
                home_unset = True
                pos += 1
                continue
            if tok in ("-u", "--unset"):
                var_name = args[pos + 1] if pos + 1 < len(args) else ""
                if var_name == "EXOGRAPH_ROOT":
                    env_root = None
                elif var_name == "PATH":
                    env_path = None
                    path_unset = True
                elif var_name == "HOME":
                    env_home = None
                    home_unset = True
                pos += 2
                continue
            if tok.startswith("--unset="):
                var_name = tok.split("=", 1)[1]
                if var_name == "EXOGRAPH_ROOT":
                    env_root = None
                elif var_name == "PATH":
                    env_path = None
                    path_unset = True
                elif var_name == "HOME":
                    env_home = None
                    home_unset = True
                pos += 1
                continue
            if tok in ("-S", "--split-string", "-C", "--chdir"):
                opaque_wrapper = True
                redacted_any = True
                pos += 2
                continue
            if tok.startswith("--split-string=") or tok.startswith("--chdir="):
                opaque_wrapper = True
                redacted_any = True
                pos += 1
                continue
            if tok in ENV_FLAGS_NO_ARG:
                pos += 1
                continue
            if tok.startswith("-") and len(tok) > 1 and "=" not in tok:
                if "i" in tok[1:]:
                    cleared_env = True
                    env_root = None
                    env_path = None
                    env_home = None
                    path_unset = True
                    home_unset = True
                if "S" in tok[1:] or "C" in tok[1:]:
                    opaque_wrapper = True
                    redacted_any = True
                pos += 1
                continue

        if "=" in tok:
            key, val = tok.split("=", 1)
            if key == "EXOGRAPH_ROOT":
                env_root = val.strip() if val.strip() else None
            elif key == "PATH":
                env_path = val
                path_unset = False
            elif key == "HOME":
                env_home = val.strip() if val.strip() else None
                home_unset = env_home is None
            else:
                redacted_any = True
            pos += 1
            continue
        break

    if opaque_wrapper or pos >= len(args):
        return {
            "command": None if opaque_wrapper else cmd,
            "args": [] if opaque_wrapper else args,
            "env_root": None if opaque_wrapper else env_root,
            "env_path": env_path,
            "env_home": env_home,
            "path_unset": path_unset,
            "home_unset": home_unset,
            "cleared_env": cleared_env,
            "opaque_wrapper": True,
            "redacted_any": redacted_any,
        }

    return {
        "command": args[pos],
        "args": args[pos + 1 :],
        "env_root": env_root,
        "env_path": env_path,
        "env_home": env_home,
        "path_unset": path_unset,
        "home_unset": home_unset,
        "cleared_env": cleared_env,
        "opaque_wrapper": False,
        "redacted_any": redacted_any,
    }


def _checked_flag_value(flag: str, val: str) -> str | None:
    """Return the value of one of `EXOGRAPH_VALUE_FLAGS` if it has the form that flag takes.

    `--root` is left to the caller, which knows about path redaction.
    """
    if TOKEN_PATTERN.search(val):
        return None
    if flag == "--http":
        match = _URL_HOSTPORT_PATTERN.fullmatch(val)
        if match is None or (match.group(2) is not None and int(match.group(2)) > 65535):
            return None
        return val
    if flag == "--port":
        return val if _PORT_PATTERN.fullmatch(val) and int(val) <= 65535 else None
    if flag == "--as":
        return val if STRICT_IDENTITY_PATTERN.fullmatch(val) else None
    if flag == "--agent":
        return val if STRICT_IDENTITY_PATTERN.fullmatch(f"agent:{val}") else None
    if flag == "--for":
        pieces = [piece.strip(" ") for piece in val.split(">")]
        return val if all(STRICT_IDENTITY_PATTERN.fullmatch(p) for p in pieces) else None
    return None


def sanitize_command_line(
    command: str,
    args: list[str],
    *,
    home: pathlib.Path | None = None,
    redact_paths: bool = False,
    root_opaque_label: str | None = None,
) -> str:
    """Render a command line from what is known to be safe, and leave the rest out.

    Printed are: the program (and the program an `env` wrapper starts), the options of `env`
    and the variable names that `_strip_env_wrapper` reads, the subcommand and the flags that
    `parse_exograph_args` reads, and a value of such an option or flag when it has the form
    it takes. Every other argument is replaced by `[omitted]`, whatever it looks like: a flag
    this tool does not know, its value, a positional word, an assignment. An unsafe form does
    not have to be recognized to stay out of a report.

    The word after an unknown flag may be that flag's value, so it is left out even when it
    reads like a known flag. After an `env` option that cannot be followed (`-S`, or one that
    is not known) nothing more is printed, since the program word can no longer be told.
    """

    def program(word: str) -> str:
        safe = safe_path_text(word)
        return OMITTED if safe is None else redact_path_text(safe, home, redact_paths)

    def root_value(val: str) -> str:
        if redact_paths and root_opaque_label:
            return root_opaque_label
        safe = safe_path_text(val)
        return OMITTED if safe is None else redact_path_text(safe, home, redact_paths)

    def flag_value(flag: str, val: str) -> str:
        if flag == "--root":
            return root_value(val)
        checked = _checked_flag_value(flag, val)
        return OMITTED if checked is None else checked

    def starts_env_prefix(word: str, shown: str) -> bool:
        # a word that was not printed is not read as `env` either
        return shown != OMITTED and pathlib.Path(word).name == "env"

    parts = [program(command)]
    pos = 0

    # `env [options] [NAME=value...] program`, possibly several times over
    in_env_prefix = starts_env_prefix(command, parts[0])
    env_end_of_options = False
    while in_env_prefix and pos < len(args):
        tok = args[pos]
        pos += 1
        if not env_end_of_options and tok.startswith("-"):
            if tok == "--":
                parts.append(tok)
                env_end_of_options = True
            elif tok == "-" or tok in ENV_FLAGS_NO_ARG or _ENV_BARE_CLUSTER_PATTERN.match(tok):
                parts.append(tok)
            elif tok in ("-u", "--unset", "-C", "--chdir"):
                parts.append(tok)
                if pos < len(args):
                    val = args[pos]
                    pos += 1
                    if tok in ("-u", "--unset"):
                        parts.append(val if val in ENV_NAMES_READ else OMITTED)
                    else:
                        parts.append(program(val))
            elif tok.startswith("--unset="):
                val = tok.split("=", 1)[1]
                parts.append("--unset=" + (val if val in ENV_NAMES_READ else OMITTED))
            elif tok.startswith("--chdir="):
                parts.append("--chdir=" + program(tok.split("=", 1)[1]))
            else:
                if tok in ("-S", "--split-string"):
                    parts.append(tok)
                elif tok.startswith("--split-string="):
                    parts.append(f"--split-string={OMITTED}")
                else:
                    parts.append(OMITTED)
                parts.extend(OMITTED for _ in args[pos:])
                pos = len(args)
            continue
        if "=" in tok:
            key, val = tok.split("=", 1)
            if key == "EXOGRAPH_ROOT":
                parts.append(f"{key}={root_value(val)}")
            elif key in ("PATH", "HOME"):
                parts.append(f"{key}={OMITTED}")
            else:
                parts.append(OMITTED)
            continue
        # The program word ends this env prefix. If it is `env` again, a new prefix begins.
        parts.append(program(tok))
        in_env_prefix = starts_env_prefix(tok, parts[-1])
        env_end_of_options = False

    rest = args[pos:]
    pending_flag: str | None = None
    skip_next = False
    after_double_dash = False
    for idx, arg in enumerate(rest):
        if pending_flag is not None:
            parts.append(flag_value(pending_flag, arg))
            pending_flag = None
            continue
        if skip_next or after_double_dash:
            parts.append(OMITTED)
            skip_next = False
            continue
        if idx == 0 and arg in EXOGRAPH_SUBCOMMANDS:
            parts.append(arg)
            continue
        if arg == "--":
            parts.append(arg)
            after_double_dash = True
            continue
        flag, equals, inline = arg.partition("=")
        if flag in EXOGRAPH_VALUE_FLAGS:
            if equals:
                parts.append(f"{flag}={flag_value(flag, inline)}")
            else:
                parts.append(flag)
                pending_flag = flag
            continue
        if arg in EXOGRAPH_BARE_FLAGS:
            parts.append(arg)
            continue
        parts.append(OMITTED)
        skip_next = arg.startswith("-") and not equals
    return " ".join(_quote_shown(part) for part in parts)


def _quote_shown(part: str) -> str:
    """Quote one printed word for a shell, and leave the placeholder as it is.

    No argument is ever printed as `[omitted]` on its own account: brackets pass none of the
    checks above, so the bare placeholder cannot be mistaken for one.
    """
    if part.endswith(OMITTED):
        head = part[: -len(OMITTED)]
        return (shlex.quote(head) if head else "") + OMITTED
    return shlex.quote(part)


def find_on_path(path_env: str | None, name: str) -> pathlib.Path | None:
    """Return the first executable file named `name` in absolute directories of `path_env`."""
    if not path_env:
        return None
    for entry in path_env.split(os.pathsep):
        if not entry or not os.path.isabs(entry):
            continue
        candidate = pathlib.Path(entry) / name
        try:
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return candidate
        except OSError:
            continue
    return None


def parse_exograph_args(args: list[str]) -> dict[str, Any]:
    """Parse relevant non-secret flags from an exograph command line."""
    info: dict[str, Any] = {
        "subcommand": None,
        "root": None,
        "is_http": False,
        "http_addr": None,
        "ui_flag": False,
        "port": None,
        "as_identity": None,
        "for_identities": [],
        "agent_name": None,
        "missing_values": [],
    }
    if not args:
        return info

    idx = 0
    if args[0] in EXOGRAPH_SUBCOMMANDS:
        info["subcommand"] = args[0]
        idx = 1

    while idx < len(args):
        arg = args[idx]
        idx += 1
        if arg == "--":
            break
        flag = arg
        inline: str | None = None
        if arg.startswith("--") and "=" in arg:
            flag, inline = arg.split("=", 1)

        def take_value() -> str | None:
            nonlocal idx
            if inline is not None:
                return inline
            if idx < len(args):
                val = args[idx]
                idx += 1
                return val
            # A root or identity flag with nothing after it has no value. Exograph refuses
            # such a command line (`--root needs a value`); reading it as "flag absent" would
            # report the default root or no identity for a server that cannot start.
            if flag in VALUE_FLAGS_REQUIRED and flag not in info["missing_values"]:
                info["missing_values"].append(flag)
            return None

        if flag == "--root":
            info["root"] = take_value()
        elif flag == "--http":
            info["is_http"] = True
            info["http_addr"] = take_value()
        elif flag == "--ui":
            info["ui_flag"] = True
        elif flag == "--port":
            val = take_value()
            if val is not None:
                try:
                    info["port"] = int(val)
                except ValueError:
                    pass
        elif flag == "--as":
            info["as_identity"] = take_value()
        elif flag == "--for":
            val = take_value()
            if val is not None:
                info["for_identities"].append(val)
        elif flag == "--agent":
            info["agent_name"] = take_value()

    return info


def extract_explicit_port(parsed: dict[str, Any]) -> int | None:
    """Return an explicit non-zero bind port from parsed serve --http or ui args, else None."""
    sub = parsed.get("subcommand")
    if sub == "ui":
        port = parsed.get("port")
        if isinstance(port, int) and port > 0:
            return port
        return None
    if sub == "serve" and parsed.get("is_http"):
        addr = parsed.get("http_addr")
        if isinstance(addr, str) and ":" in addr:
            _, port_s = addr.rsplit(":", 1)
            try:
                p = int(port_s)
                return p if p > 0 else None
            except ValueError:
                return None
    return None


def expected_chain_from_args(parsed: dict[str, Any] | None) -> tuple[list[str] | None, str | None]:
    """Derive the expected delegation chain from configured --as/--for/--agent flags.

    Returns `(chain, error)`: `(None, None)` when no identity flags are present, `(chain, None)`
    when valid, and `(None, reason)` when identity flags are malformed or contradictory.
    """
    if not isinstance(parsed, dict):
        return None, None
    for flag in parsed.get("missing_values") or []:
        if flag in ("--as", "--for", "--agent"):
            return None, f"{flag} has no value"
    agent_name = parsed.get("agent_name")
    as_id = parsed.get("as_identity")
    for_ids = parsed.get("for_identities") or []
    if agent_name is not None and as_id is not None:
        return None, "cannot pass both --as and --agent"
    if for_ids and as_id is None:
        return None, "--for requires --as"
    if agent_name is not None:
        actor = f"agent:{agent_name}"
        if not STRICT_IDENTITY_PATTERN.fullmatch(actor) or TOKEN_PATTERN.search(actor):
            return None, "invalid --agent identity syntax"
        return [actor], None
    if as_id is None:
        return None, None
    chain: list[str] = []
    for raw_for in for_ids:
        for piece in str(raw_for).split(">"):
            ident = piece.strip()
            if not STRICT_IDENTITY_PATTERN.fullmatch(ident) or TOKEN_PATTERN.search(ident):
                return None, "invalid --for identity syntax"
            chain.append(ident)
    actor = str(as_id).strip()
    if not STRICT_IDENTITY_PATTERN.fullmatch(actor) or TOKEN_PATTERN.search(actor):
        return None, "invalid --as identity syntax"
    chain.append(actor)
    return chain, None


def detect_binary_origin(
    path_text: str | None,
    realpath_text: str | None,
    version_str: str | None,
) -> tuple[str, bool]:
    """Heuristic path/version classification of a binary (not cryptographic provenance)."""
    candidates = [p for p in (path_text, realpath_text) if p]
    for candidate in candidates:
        parts = pathlib.Path(candidate).parts
        lower_parts = tuple(p.lower() for p in parts)
        if any(p.startswith("bazel-bin") or p == "bazel-out" for p in lower_parts):
            return ("source_build", True)
        for i, part in enumerate(lower_parts):
            if part == "target":
                if i + 1 < len(lower_parts) and lower_parts[i + 1] in ("debug", "release"):
                    return ("source_build", True)
                if (
                    i + 2 < len(lower_parts)
                    and TRIPLE_PATTERN.match(lower_parts[i + 1])
                    and lower_parts[i + 2] in ("debug", "release")
                ):
                    return ("source_build", True)
    for candidate in candidates:
        parts = pathlib.Path(candidate).parts
        if len(parts) >= 3 and parts[-3] == ".cargo" and parts[-2] == "bin":
            return ("cargo_install", True)
    if version_str and any(tag in version_str.lower() for tag in ("-dev", "+git", "dirty")):
        return ("source_build", True)
    for candidate in candidates:
        parts = pathlib.Path(candidate).parts
        if (
            (len(parts) >= 3 and parts[-3] == ".local" and parts[-2] == "bin")
            or candidate.startswith("/opt/homebrew/")
            or candidate.startswith("/usr/local/bin/")
            or candidate.startswith("/usr/bin/")
            or candidate.startswith("/home/linuxbrew/")
        ):
            return ("heuristic_release_path", False)
    return ("custom_path", False)


def _is_exograph_executable_name(path: pathlib.Path) -> bool:
    name = path.name.lower()
    return name == "exograph" or name.startswith("exograph-") or name.startswith("exograph_")


def file_sha256(path: str) -> str | None:
    hasher = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            while True:
                chunk = handle.read(65536)
                if not chunk:
                    break
                hasher.update(chunk)
    except OSError:
        return None
    return hasher.hexdigest()


def _hash_fd(fd: int) -> str | None:
    hasher = hashlib.sha256()
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            hasher.update(chunk)
        os.lseek(fd, 0, os.SEEK_SET)
    except OSError:
        return None
    return hasher.hexdigest()


def inspect_binary(
    raw_command: str | None,
    *,
    home: pathlib.Path,
    path_env: str | None = None,
    exec_path_env: str | None = None,
    allow_exec: bool = True,
    authorized_stat_keys: set[tuple[int, int]] | None = None,
    expected_sha256: str | None = None,
    timeout: float = 5.0,
    redact_paths: bool = False,
) -> dict[str, Any]:
    """Inspect a local executable on disk without assuming it is a running server.

    On Linux, opens a single file descriptor for fstat, SHA-256 hashing, authorization, and
    `/proc/self/fd/<fd>` execution so an atomic binary replacement cannot race verification.

    `path_env` is only searched for a bare command name. It may come from a client's config, so
    it never reaches the child: `--version` runs with `exec_path_env`, the checker's own `PATH`.
    Otherwise a digest-matched wrapper (`#!/usr/bin/env sh`) would run whichever interpreter
    the config put first.
    """
    result: dict[str, Any] = {
        "configured_path": (
            redact_path_text(safe_path_text(raw_command) or OMITTED, home, redact_paths)
            if raw_command
            else None
        ),
        "resolved_path": None,
        "exists": False,
        "executable": False,
        "version": None,
        "version_raw": None,
        "version_state": "missing",
        "version_note": None,
        "binary_origin": None,
        "binary_origin_note": "path-based heuristic; pass --expected-sha256 to verify release digest",
        "is_source_build": False,
        "binary_digest": None,
        "sha256_matches_expected": None,
        "sha256_unreadable": False,
        "stat_key": None,
    }
    if not raw_command:
        return result

    if os.sep in raw_command:
        candidate = pathlib.Path(raw_command)
    else:
        found = find_on_path(path_env, raw_command)
        if found is None:
            result["version_note"] = "command not found on PATH"
            return result
        candidate = found

    if not candidate.exists() or not candidate.is_file():
        result["version_note"] = "binary file does not exist"
        return result

    result["exists"] = True
    realpath = os.path.realpath(str(candidate))
    result["resolved_path"] = redact_path_text(realpath, home, redact_paths)

    fd: int | None = None
    stat_key: tuple[int, int] | None = None
    full_sha: str | None = None
    try:
        try:
            fd = os.open(realpath, os.O_RDONLY | getattr(os, "O_CLOEXEC", 0))
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                result["exists"] = False
                result["version_note"] = "binary path is not a regular file"
                return result
            stat_key = (st.st_dev, st.st_ino)
            full_sha = _hash_fd(fd)
        except OSError:
            fd = None
            try:
                st = os.stat(realpath)
                stat_key = (st.st_dev, st.st_ino)
            except OSError:
                pass
            full_sha = None

        result["stat_key"] = stat_key
        use_fd_exec = fd is not None and os.path.isdir("/proc/self/fd")
        result["executable"] = (
            os.access(f"/proc/self/fd/{fd}", os.X_OK)
            if use_fd_exec
            else os.access(realpath, os.X_OK)
        )
        result["binary_digest"] = full_sha[:16] if full_sha else None
        if expected_sha256 is not None:
            if full_sha is None:
                result["sha256_unreadable"] = True
                result["sha256_matches_expected"] = False
                result["binary_origin_note"] = (
                    "could not read binary to compute requested --expected-sha256"
                )
            else:
                result["sha256_matches_expected"] = (
                    full_sha.lower() == expected_sha256.strip().lower()
                )
                result["binary_origin_note"] = (
                    "SHA-256 matches --expected-sha256"
                    if result["sha256_matches_expected"]
                    else "SHA-256 does NOT match --expected-sha256"
                )

        if not result["executable"]:
            result["version_state"] = "not_executable"
            result["version_note"] = "file is not executable"
            origin, is_src = detect_binary_origin(str(candidate), realpath, None)
            result["binary_origin"] = origin
            result["is_source_build"] = is_src
            return result

        is_exo_name = _is_exograph_executable_name(candidate) or _is_exograph_executable_name(
            pathlib.Path(realpath)
        )
        if not is_exo_name:
            result["version_state"] = "unexecuted"
            result["version_note"] = "non-exograph wrapper or command; --version not executed"
            origin, is_src = detect_binary_origin(str(candidate), realpath, None)
            result["binary_origin"] = origin
            result["is_source_build"] = is_src
            return result

        if expected_sha256 is not None and result["sha256_matches_expected"] is not True:
            result["version_state"] = "unexecuted"
            result["version_note"] = (
                "not executed because --expected-sha256 verification failed or could not be computed"
            )
        elif not allow_exec:
            result["version_state"] = "unexecuted"
            result["version_note"] = "execution disabled (--no-exec)"
        elif authorized_stat_keys is not None and stat_key not in authorized_stat_keys:
            result["version_state"] = "unexecuted"
            result["version_note"] = (
                "different executable not run for --version without --allow-exec-configured"
            )
        else:
            if not use_fd_exec and expected_sha256 is not None:
                result["version_state"] = "unexecuted"
                result["version_note"] = (
                    "fd-pinned execution unavailable on this platform; refusing raced execution with --expected-sha256"
                )
            else:
                exec_target = f"/proc/self/fd/{fd}" if use_fd_exec else realpath
                pass_fds = (fd,) if use_fd_exec and fd is not None else ()
                try:
                    proc = subprocess.run(
                        [exec_target, "--version"],
                        capture_output=True,
                        text=True,
                        timeout=timeout,
                        check=False,
                        pass_fds=pass_fds,
                        env={"PATH": exec_path_env or DEFAULT_EXEC_PATH, "HOME": str(home)},
                    )
                    combined = (proc.stdout or proc.stderr or "").strip()
                    first_line = combined.splitlines()[0].strip() if combined else ""
                    if proc.returncode == 0 and first_line:
                        match = VERSION_PATTERN.search(first_line)
                        if match and validate_version_field(match.group(1)):
                            result["version"] = match.group(1)
                            result["version_raw"] = f"exograph {match.group(1)}"
                            result["version_state"] = "ok"
                        else:
                            result["version_state"] = "exec_error"
                            result["version_note"] = "unexpected --version output format"
                    else:
                        result["version_state"] = "exec_error"
                        result["version_note"] = f"--version exited with status {proc.returncode}"
                except subprocess.TimeoutExpired:
                    result["version_state"] = "exec_error"
                    result["version_note"] = "--version timed out"
                except OSError as exc:
                    result["version_state"] = "exec_error"
                    result["version_note"] = (
                        f"could not execute binary: {exc.strerror or type(exc).__name__}"
                    )

        origin, is_src = detect_binary_origin(str(candidate), realpath, result["version"])
        result["binary_origin"] = origin
        result["is_source_build"] = is_src
        return result
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


def compute_opaque_root_id(canonical_path: str) -> str:
    """Compute a deterministic, non-reversible opaque identifier for a canonical local root."""
    digest = hashlib.sha256(f"exograph-root-v1:{canonical_path}".encode("utf-8")).hexdigest()[:16]
    return f"root:{digest}"


def _read_root_schema(config_path: pathlib.Path) -> int | None:
    try:
        text = config_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        match = SCHEMA_LINE_PATTERN.match(line)
        if match:
            try:
                return int(match.group(1))
            except ValueError:
                return None
    return None


def inspect_root(
    raw_root: str | None,
    *,
    home: pathlib.Path | None,
    default_root: pathlib.Path | None = None,
    intended_root_id: str | None = None,
    cwd: pathlib.Path | None = None,
    source: str = "explicit",
) -> dict[str, Any]:
    """Inspect a local root directory and return its opaque identity and safe metadata.

    Literal `~` is NOT expanded: MCP JSON/TOML args and env values pass `~` verbatim to execve.
    A relative `home` or `default_root` is resolved against `cwd` (the working directory of the
    process the value belongs to) and is reported as unknown when `cwd` is not given.
    """
    unknown = {
        "opaque_id": None,
        "basis": "unknown_launch_environment",
        "relative": False,
        "exists": None,
        "has_config": None,
        "config_schema": None,
        "has_legacy_index": None,
        "has_rewrite_index": None,
        "matches_intended": None,
    }
    if raw_root is None:
        if default_root is not None:
            resolved = default_root
        elif home is not None:
            resolved = home / "exograph"
        else:
            return unknown
        basis = f"default_{source}"
        if not resolved.is_absolute():
            # A relative HOME names a directory below the working directory of the process that
            # has it, never below the checker's own. Without that directory the root is unknown.
            if cwd is None or not cwd.is_absolute():
                return {**unknown, "basis": "relative_home_unknown_cwd"}
            resolved = cwd / resolved
            basis = f"resolved_from_cwd_{source}"
    elif not raw_root.strip():
        return {
            "opaque_id": None,
            "basis": "empty_root_path",
            "relative": False,
            "exists": False,
            "has_config": False,
            "config_schema": None,
            "has_legacy_index": False,
            "has_rewrite_index": False,
            "matches_intended": False if intended_root_id is not None else None,
        }
    else:
        path_obj = pathlib.Path(raw_root)
        if not path_obj.is_absolute():
            if cwd is None:
                return {
                    "opaque_id": None,
                    "basis": "relative_path_unknown_cwd",
                    "relative": True,
                    "exists": None,
                    "has_config": None,
                    "config_schema": None,
                    "has_legacy_index": None,
                    "has_rewrite_index": None,
                    "matches_intended": None,
                }
            resolved = cwd / path_obj
            basis = f"resolved_from_cwd_{source}"
        else:
            resolved = path_obj
            basis = f"local_path_{source}"

    canonical = os.path.realpath(str(resolved))
    opaque_id = compute_opaque_root_id(canonical)
    root_dir = pathlib.Path(canonical)
    exists = root_dir.is_dir()
    config_path = root_dir / "exograph.toml"
    has_config = exists and config_path.is_file()
    schema = _read_root_schema(config_path) if has_config else None
    index_dir = root_dir / "index"
    has_legacy_index = exists and (
        (index_dir / "index.db").exists() or (index_dir / "lease.lock").exists()
    )
    has_rewrite_index = exists and (index_dir / "rattle-v1").is_dir()

    matches = None
    if intended_root_id is not None:
        matches = opaque_id == intended_root_id

    return {
        "opaque_id": opaque_id,
        "basis": basis,
        "relative": False,
        "exists": exists,
        "has_config": has_config,
        "config_schema": schema,
        "has_legacy_index": has_legacy_index,
        "has_rewrite_index": has_rewrite_index,
        "matches_intended": matches,
    }


def _strip_toml_comment(val_raw: str) -> str:
    in_str = None
    escaped = False
    for i, ch in enumerate(val_raw):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_str == '"':
            escaped = True
            continue
        if ch in ('"', "'"):
            if in_str is None:
                in_str = ch
            elif in_str == ch:
                in_str = None
        elif ch == "#" and in_str is None:
            return val_raw[:i].strip()
    return val_raw.strip()


def _split_toml_dotted_key(key_raw: str) -> list[str]:
    """Split a TOML bare/quoted/dotted key like `mcp_servers."exograph".args`."""
    parts: list[str] = []
    buf: list[str] = []
    in_str: str | None = None
    escaped = False
    for ch in key_raw.strip():
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\" and in_str == '"':
            buf.append(ch)
            escaped = True
            continue
        if ch in ('"', "'"):
            if in_str is None:
                in_str = ch
            elif in_str == ch:
                in_str = None
            buf.append(ch)
            continue
        if ch == "." and in_str is None:
            piece = "".join(buf).strip()
            if not piece:
                raise ValueError("empty segment in dotted TOML key")
            parts.append(_unquote_toml_key_part(piece))
            buf = []
            continue
        buf.append(ch)
    if in_str is not None:
        raise ValueError("unclosed quote in TOML key")
    tail = "".join(buf).strip()
    if not tail:
        raise ValueError("empty TOML key")
    parts.append(_unquote_toml_key_part(tail))
    return parts


def _unquote_toml_key_part(part: str) -> str:
    if (part.startswith('"') and part.endswith('"')) or (
        part.startswith("'") and part.endswith("'")
    ):
        return _parse_toml_string_literal(part)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", part):
        raise ValueError(f"invalid bare TOML key: {part!r}")
    return part


def _split_toml_key_value(line: str) -> tuple[str, str]:
    """Split `key = value` at the first `=` outside quotes."""
    in_str: str | None = None
    escaped = False
    for i, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_str == '"':
            escaped = True
            continue
        if ch in ('"', "'"):
            if in_str is None:
                in_str = ch
            elif in_str == ch:
                in_str = None
        elif ch == "=" and in_str is None:
            return line[:i].strip(), line[i + 1 :].strip()
    raise ValueError("expected key = value in TOML")


def _decode_toml_basic_string(inner: str) -> str:
    """Decode a TOML basic string including \\UXXXXXXXX 8-hex Unicode escapes."""
    out: list[str] = []
    i = 0
    n = len(inner)
    simple = {'"': '"', "\\": "\\", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
    while i < n:
        ch = inner[i]
        if ch != "\\":
            if ord(ch) < 0x20 and ch != "\t":
                raise ValueError("unescaped control character in TOML string")
            out.append(ch)
            i += 1
            continue
        i += 1
        if i >= n:
            raise ValueError("trailing backslash in TOML string")
        esc = inner[i]
        if esc in simple:
            out.append(simple[esc])
            i += 1
        elif esc == "u":
            hex_part = inner[i + 1 : i + 5]
            if len(hex_part) != 4 or not re.fullmatch(r"[0-9A-Fa-f]{4}", hex_part):
                raise ValueError("invalid \\u escape in TOML string")
            codepoint = int(hex_part, 16)
            if 0xD800 <= codepoint <= 0xDFFF:
                raise ValueError("surrogate codepoint in TOML string")
            out.append(chr(codepoint))
            i += 5
        elif esc == "U":
            hex_part = inner[i + 1 : i + 9]
            if len(hex_part) != 8 or not re.fullmatch(r"[0-9A-Fa-f]{8}", hex_part):
                raise ValueError("invalid \\U escape in TOML string")
            codepoint = int(hex_part, 16)
            if codepoint > 0x10FFFF or (0xD800 <= codepoint <= 0xDFFF):
                raise ValueError("invalid Unicode scalar value in TOML string")
            out.append(chr(codepoint))
            i += 9
        else:
            raise ValueError(f"invalid escape \\{esc} in TOML string")
    return "".join(out)


def _parse_toml_string_literal(token: str) -> str:
    if token.startswith('"') and token.endswith('"') and len(token) >= 2:
        return _decode_toml_basic_string(token[1:-1])
    if token.startswith("'") and token.endswith("'") and len(token) >= 2:
        inner = token[1:-1]
        if "'" in inner:
            raise ValueError("invalid TOML literal string")
        return inner
    raise ValueError("invalid TOML string")


def _parse_toml_value(val_raw: str) -> Any:
    val_raw = val_raw.strip()
    if val_raw == "true":
        return True
    if val_raw == "false":
        return False
    if val_raw.startswith('"') or val_raw.startswith("'"):
        return _parse_toml_string_literal(val_raw)
    if val_raw.startswith("["):
        if not val_raw.endswith("]"):
            raise ValueError("unclosed TOML array")
        inner = val_raw[1:-1].strip()
        if not inner:
            return []
        items: list[Any] = []
        buf: list[str] = []
        in_str: str | None = None
        escaped = False
        depth = 0
        for ch in inner:
            if escaped:
                buf.append(ch)
                escaped = False
                continue
            if ch == "\\" and in_str == '"':
                buf.append(ch)
                escaped = True
                continue
            if ch in ('"', "'"):
                if in_str is None:
                    in_str = ch
                elif in_str == ch:
                    in_str = None
                buf.append(ch)
                continue
            if in_str is None:
                if ch in ("[", "{"):
                    depth += 1
                elif ch in ("]", "}"):
                    depth -= 1
                elif ch == "," and depth == 0:
                    piece = "".join(buf).strip()
                    if not piece:
                        raise ValueError("empty element in TOML array")
                    items.append(_parse_toml_value(piece))
                    buf = []
                    continue
            buf.append(ch)
        if in_str is not None or depth != 0:
            raise ValueError("malformed TOML array")
        tail = "".join(buf).strip()
        if tail:
            items.append(_parse_toml_value(tail))
        return items
    if val_raw.startswith("{"):
        if not val_raw.endswith("}"):
            raise ValueError("unclosed TOML inline table")
        inner = val_raw[1:-1].strip()
        out: dict[str, Any] = {}
        if not inner:
            return out
        buf = []
        in_str = None
        escaped = False
        depth = 0
        pairs: list[str] = []
        for ch in inner:
            if escaped:
                buf.append(ch)
                escaped = False
                continue
            if ch == "\\" and in_str == '"':
                buf.append(ch)
                escaped = True
                continue
            if ch in ('"', "'"):
                if in_str is None:
                    in_str = ch
                elif in_str == ch:
                    in_str = None
                buf.append(ch)
                continue
            if in_str is None:
                if ch in ("[", "{"):
                    depth += 1
                elif ch in ("]", "}"):
                    depth -= 1
                elif ch == "," and depth == 0:
                    pairs.append("".join(buf).strip())
                    buf = []
                    continue
            buf.append(ch)
        if in_str is not None or depth != 0:
            raise ValueError("malformed TOML inline table")
        tail = "".join(buf).strip()
        if tail:
            pairs.append(tail)
        for pair in pairs:
            k_raw, v_raw = _split_toml_key_value(pair)
            _set_dotted_key(out, _split_toml_dotted_key(k_raw), _parse_toml_value(v_raw))
        return out
    try:
        return int(val_raw)
    except ValueError:
        pass
    try:
        return float(val_raw)
    except ValueError:
        raise ValueError(f"unsupported TOML value syntax: {val_raw[:24]!r}") from None


def _set_dotted_key(
    target: dict[str, Any],
    parts: list[str],
    value: Any,
    *,
    prefix: tuple[str, ...] = (),
    dotted_tables: set[tuple[str, ...]] | None = None,
    inline_tables: set[tuple[str, ...]] | None = None,
) -> None:
    node = target
    path = prefix
    for part in parts[:-1]:
        path = path + (part,)
        if inline_tables is not None and path in inline_tables:
            raise ValueError(f"cannot extend TOML inline table at {part!r}")
        existing = node.get(part)
        if existing is None:
            nxt: dict[str, Any] = {}
            node[part] = nxt
            node = nxt
            if dotted_tables is not None:
                dotted_tables.add(path)
        elif isinstance(existing, dict):
            node = existing
        else:
            raise ValueError(f"TOML key conflict at {part!r}")
    leaf_path = path + (parts[-1],)
    if parts[-1] in node:
        raise ValueError(f"duplicate TOML key {parts[-1]!r}")
    node[parts[-1]] = value
    if isinstance(value, dict) and inline_tables is not None:
        inline_tables.add(leaf_path)


def _parse_toml_minimal(text: str) -> dict[str, Any]:
    """Strict fallback TOML parser for Python 3.9/3.10 covering Codex mcp_servers tables."""
    root: dict[str, Any] = {}
    current = root
    current_prefix: tuple[str, ...] = ()
    explicit_tables: set[tuple[str, ...]] = set()
    dotted_tables: set[tuple[str, ...]] = set()
    inline_tables: set[tuple[str, ...]] = set()
    lines = text.splitlines()
    idx = 0
    while idx < len(lines):
        line = lines[idx].strip()
        idx += 1
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and not line.startswith("[["):
            stripped = _strip_toml_comment(line)
            if not stripped.endswith("]"):
                raise ValueError("unclosed TOML table header")
            header = stripped[1:-1].strip()
            parts = _split_toml_dotted_key(header)
            table_key = tuple(parts)
            if (
                table_key in explicit_tables
                or table_key in dotted_tables
                or table_key in inline_tables
            ):
                raise ValueError(f"duplicate or frozen TOML table header: {header!r}")
            for i in range(1, len(parts)):
                if tuple(parts[:i]) in inline_tables:
                    raise ValueError(f"cannot define subtable under inline table: {header!r}")
            explicit_tables.add(table_key)
            node = root
            for part in parts:
                nxt = node.get(part)
                if nxt is None:
                    nxt = {}
                    node[part] = nxt
                elif not isinstance(nxt, dict):
                    raise ValueError(f"TOML table conflict at {part!r}")
                node = nxt
            current = node
            current_prefix = table_key
            continue
        if line.startswith("[["):
            raise ValueError("TOML array-of-tables not supported in minimal fallback")
        key_raw, val_raw = _split_toml_key_value(line)
        key_parts = _split_toml_dotted_key(key_raw)
        val_raw = _strip_toml_comment(val_raw)
        if val_raw.startswith("[") and not val_raw.endswith("]"):
            buf = [val_raw]
            closed = False
            while idx < len(lines):
                nxt_line = _strip_toml_comment(lines[idx].strip())
                idx += 1
                if not nxt_line:
                    continue
                buf.append(nxt_line)
                if nxt_line.endswith("]"):
                    closed = True
                    break
            if not closed:
                raise ValueError("unclosed multiline TOML array")
            val_raw = " ".join(buf)
        _set_dotted_key(
            current,
            key_parts,
            _parse_toml_value(val_raw),
            prefix=current_prefix,
            dotted_tables=dotted_tables,
            inline_tables=inline_tables,
        )
    return root


def parse_toml(text: str) -> dict[str, Any]:
    """Parse TOML using stdlib tomllib on Python 3.11+ or strict fallback on 3.9/3.10."""
    if tomllib is not None:
        return tomllib.loads(text)
    return _parse_toml_minimal(text)


def default_config_path(
    client: str,
    *,
    home: pathlib.Path,
    os_name: str,
    claude_config_dir: pathlib.Path | None = None,
    codex_home: pathlib.Path | None = None,
) -> pathlib.Path:
    """Return the single explicit config file path for a client (no scanning)."""
    if client == "claude-code":
        base = claude_config_dir if claude_config_dir is not None else home
        return base / ".claude.json"
    if client == "claude-desktop":
        if os_name == "darwin":
            return home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
        return home / ".config" / "Claude" / "claude_desktop_config.json"
    if client == "cursor":
        return home / ".cursor" / "mcp.json"
    if client == "codex":
        base = codex_home if codex_home is not None else (home / ".codex")
        return base / "config.toml"
    raise ValueError(f"unknown client: {client}")


def _extract_server_entry(
    client: str,
    entry: dict[str, Any],
    *,
    home: pathlib.Path,
    redact_paths: bool,
) -> dict[str, Any]:
    """Normalize a client's MCP server entry without retaining any credentials."""
    enabled = True
    if entry.get("enabled") is False or entry.get("disabled") is True:
        enabled = False

    env_block = entry.get("env")
    env_root = None
    env_path = None
    env_home = None
    env_redacted = False
    if isinstance(env_block, dict):
        raw_env_root = env_block.get("EXOGRAPH_ROOT")
        if isinstance(raw_env_root, str) and raw_env_root.strip():
            env_root = raw_env_root.strip()
        raw_env_path = env_block.get("PATH")
        if isinstance(raw_env_path, str):
            env_path = raw_env_path
        raw_env_home = env_block.get("HOME")
        if isinstance(raw_env_home, str) and raw_env_home.strip():
            env_home = raw_env_home.strip()
        if any(k not in ("EXOGRAPH_ROOT", "PATH", "HOME") for k in env_block):
            env_redacted = True

    headers_block = entry.get("headers") or entry.get("http_headers")
    headers_redacted = isinstance(headers_block, dict) and bool(headers_block)

    bearer_env_var = entry.get("bearer_token_env_var")
    if not isinstance(bearer_env_var, str) or not bearer_env_var.strip():
        bearer_env_var = None

    raw_url = None
    for key in ("url", "serverUrl", "httpUrl"):
        val = entry.get(key)
        if isinstance(val, str) and val.strip():
            raw_url = val.strip()
            break

    raw_command = entry.get("command")
    raw_args = entry.get("args")
    args: list[str] = []
    args_valid = True
    if raw_args is not None:
        if isinstance(raw_args, list) and all(isinstance(a, str) for a in raw_args):
            args = list(raw_args)
        else:
            args_valid = False

    if isinstance(raw_command, str) and raw_command.strip():
        cmd = raw_command.strip()
        unwrapped = _strip_env_wrapper(
            cmd,
            args,
            base_env_root=env_root,
            base_env_path=env_path,
            base_env_home=env_home,
        )
        effective_cmd = unwrapped["command"]
        effective_args = unwrapped["args"]
        parsed = parse_exograph_args(effective_args) if effective_cmd else None
        exp_chain, chain_err = expected_chain_from_args(parsed)
        transport = "unknown"
        if parsed is not None:
            transport = "streamable-http" if parsed["is_http"] else "stdio"
        return {
            "enabled": enabled,
            "args_valid": args_valid,
            "opaque_wrapper": unwrapped["opaque_wrapper"],
            "cleared_env": unwrapped["cleared_env"],
            "path_unset": unwrapped["path_unset"],
            "home_unset": unwrapped["home_unset"],
            "transport": transport,
            "command": effective_cmd,
            "raw_command": cmd,
            "args": effective_args,
            "raw_args": args,
            "parsed_args": parsed,
            "expected_chain": exp_chain,
            "chain_error": chain_err,
            "env_root": unwrapped["env_root"],
            "env_path": unwrapped["env_path"],
            "env_home": unwrapped["env_home"],
            "remote_url": None,
            "remote_url_raw": None,
            "bearer_token_env_var": bearer_env_var,
            "credentials_redacted": (
                env_redacted
                or unwrapped["redacted_any"]
                or headers_redacted
                or (bearer_env_var is not None)
            ),
        }

    if raw_url is not None:
        clean_url, url_redacted = sanitize_url(raw_url)
        declared_type = str(entry.get("type") or entry.get("transport") or "").lower()
        transport = "sse" if declared_type == "sse" else "streamable-http"
        return {
            "enabled": enabled,
            "args_valid": True,
            "opaque_wrapper": False,
            "cleared_env": False,
            "transport": transport,
            "command": None,
            "raw_command": None,
            "args": [],
            "raw_args": [],
            "parsed_args": None,
            "expected_chain": None,
            "env_root": env_root,
            "env_path": env_path,
            "remote_url": clean_url,
            "remote_url_raw": raw_url,
            "bearer_token_env_var": bearer_env_var,
            "credentials_redacted": (
                url_redacted or env_redacted or headers_redacted or (bearer_env_var is not None)
            ),
        }

    return {
        "enabled": enabled,
        "args_valid": args_valid,
        "opaque_wrapper": False,
        "cleared_env": False,
        "transport": "unknown",
        "command": None,
        "raw_command": None,
        "args": [],
        "raw_args": [],
        "parsed_args": None,
        "expected_chain": None,
        "env_root": env_root,
        "env_path": env_path,
        "remote_url": None,
        "remote_url_raw": None,
        "bearer_token_env_var": bearer_env_var,
        "credentials_redacted": env_redacted or headers_redacted or (bearer_env_var is not None),
    }


def read_client_config(
    client: str,
    *,
    home: pathlib.Path,
    os_name: str,
    path_env: str | None = None,
    claude_config_dir: pathlib.Path | None = None,
    codex_home: pathlib.Path | None = None,
    config_override: pathlib.Path | None = None,
    server_name: str = "exograph",
    redact_paths: bool = False,
) -> dict[str, Any]:
    """Read a single client's explicit configuration file without scanning."""
    config_path = (
        config_override
        if config_override is not None
        else default_config_path(
            client,
            home=home,
            os_name=os_name,
            claude_config_dir=claude_config_dir,
            codex_home=codex_home,
        )
    )
    shown_path = redact_path_text(str(config_path), home, redact_paths)

    cli_name = {"claude-code": "claude", "codex": "codex"}.get(client)
    cli_found = find_on_path(path_env, cli_name) if cli_name else None

    if not config_path.exists():
        if client in ("claude-desktop", "cursor"):
            parent_exists = config_path.parent.is_dir()
            state = "not_configured" if parent_exists else "client_missing"
        else:
            parent_exists = (
                config_path.parent.is_dir()
                if client == "codex"
                else (claude_config_dir.is_dir() if claude_config_dir is not None else False)
            )
            state = "not_configured" if (cli_found is not None or parent_exists) else "client_missing"
        return {
            "client": client,
            "state": state,
            "config_path": shown_path,
            "config_exists": False,
            "cli_present": cli_found is not None,
            "entry": None,
            "error": None,
        }

    try:
        raw_text = config_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        desc = "config file is not valid UTF-8" if isinstance(exc, UnicodeDecodeError) else (
            f"could not read config: {exc.strerror or type(exc).__name__}"
        )
        return {
            "client": client,
            "state": "config_parse_error",
            "config_path": shown_path,
            "config_exists": True,
            "cli_present": cli_found is not None,
            "entry": None,
            "error": desc,
        }

    try:
        if client == "codex":
            doc = parse_toml(raw_text)
        else:
            doc = json.loads(raw_text) if raw_text.strip() else {}
    except Exception:
        return {
            "client": client,
            "state": "config_parse_error",
            "config_path": shown_path,
            "config_exists": True,
            "cli_present": cli_found is not None,
            "entry": None,
            "error": "config file is not valid TOML" if client == "codex" else "config file is not valid JSON",
        }

    if not isinstance(doc, dict):
        return {
            "client": client,
            "state": "config_parse_error",
            "config_path": shown_path,
            "config_exists": True,
            "cli_present": cli_found is not None,
            "entry": None,
            "error": "config root is not an object/table",
        }

    section_key = "mcp_servers" if client == "codex" else "mcpServers"
    if section_key not in doc:
        return {
            "client": client,
            "state": "not_configured",
            "config_path": shown_path,
            "config_exists": True,
            "cli_present": cli_found is not None,
            "entry": None,
            "error": None,
        }
    servers = doc[section_key]
    if not isinstance(servers, dict):
        return {
            "client": client,
            "state": "config_parse_error",
            "config_path": shown_path,
            "config_exists": True,
            "cli_present": cli_found is not None,
            "entry": None,
            "error": f"`{section_key}` is not an object/table",
        }

    if server_name not in servers:
        return {
            "client": client,
            "state": "not_configured",
            "config_path": shown_path,
            "config_exists": True,
            "cli_present": cli_found is not None,
            "entry": None,
            "error": None,
        }
    raw_entry = servers[server_name]
    if not isinstance(raw_entry, dict):
        return {
            "client": client,
            "state": "config_parse_error",
            "config_path": shown_path,
            "config_exists": True,
            "cli_present": cli_found is not None,
            "entry": None,
            "error": f"`{section_key}.{server_name}` is not an object/table",
        }

    entry = _extract_server_entry(client, raw_entry, home=home, redact_paths=redact_paths)
    if not entry.get("args_valid", True):
        return {
            "client": client,
            "state": "config_parse_error",
            "config_path": shown_path,
            "config_exists": True,
            "cli_present": cli_found is not None,
            "entry": None,
            "error": f"`{section_key}.{server_name}.args` is not a list of strings",
        }
    return {
        "client": client,
        "state": "configured",
        "config_path": shown_path,
        "config_exists": True,
        "cli_present": cli_found is not None,
        "entry": entry,
        "error": None,
    }


def default_installed_binary(
    *,
    home: pathlib.Path,
    install_dir: pathlib.Path | None = None,
) -> pathlib.Path | None:
    """Resolve ONLY the explicit release install path (`$EXOGRAPH_INSTALL_DIR` or `~/.local/bin`).

    Always returns an absolute path so relative directories (such as `.`) never fall back to PATH.
    """
    if install_dir is not None:
        candidate = pathlib.Path(os.path.abspath(str(install_dir / "exograph")))
        if candidate.exists():
            return candidate
    local_bin = pathlib.Path(os.path.abspath(str(home / ".local" / "bin" / "exograph")))
    if local_bin.exists():
        return local_bin
    return None
