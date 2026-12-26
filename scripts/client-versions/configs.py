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

SENSITIVE_FLAGS = {
    "--token",
    "--bearer",
    "--password",
    "--passwd",
    "--secret",
    "--api-key",
    "--apikey",
    "--auth",
    "--authorization",
}

# env(1) flags that consume a following argument
ENV_FLAGS_WITH_ARG = {"-u", "--unset", "-C", "--chdir", "-S", "--split-string"}
# env(1) flags that take no separate argument
ENV_FLAGS_NO_ARG = {"-i", "--ignore-environment", "-0", "--null", "-v", "--debug"}

TOKEN_PATTERN = re.compile(
    r"(?i)\b(?:exg_[A-Za-z0-9_-]{4,}|exgui_[A-Za-z0-9_-]{4,}|sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{10,})\b"
)
BEARER_PATTERN = re.compile(r"(?i)\bBearer\s+\S+")
VERSION_PATTERN = re.compile(r"\bexograph\s+([0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9._-]+)?)\b")
STRICT_VERSION_PATTERN = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9._-]+)?$")
STRICT_SERVER_NAME_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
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
    if norm and STRICT_VERSION_PATTERN.fullmatch(norm):
        return norm
    return None


def validate_server_name_field(raw: Any) -> str | None:
    """Validate an untrusted serverInfo.name string against a strict allowlist."""
    if isinstance(raw, str) and STRICT_SERVER_NAME_PATTERN.fullmatch(raw.strip()):
        return raw.strip()
    return None


def validate_chain_field(raw: Any) -> list[str] | None:
    """Validate an untrusted server.chain list against Exograph's identity grammar."""
    if not isinstance(raw, list) or not raw:
        return None
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not STRICT_IDENTITY_PATTERN.fullmatch(item):
            return None
        out.append(item)
    return out


def redact_secret_text(text: str) -> str:
    """Remove obvious credential/token shapes from text before reporting."""
    out = BEARER_PATTERN.sub("Bearer [redacted]", text)
    out = TOKEN_PATTERN.sub("[redacted]", out)
    return out


def sanitize_url(raw: str) -> tuple[str, bool]:
    """Strip userinfo, query parameters, fragments and token-shaped path segments."""
    redacted = False
    try:
        parts = urlsplit(raw)
        # Access port inside try so out-of-range / nonnumeric ports don't raise uncaught ValueError
        _ = parts.port
    except ValueError:
        return ("[invalid-url]", True)
    if not parts.scheme or not parts.netloc:
        cleaned = redact_secret_text(raw)
        return (cleaned, cleaned != raw)
    netloc = parts.netloc
    if "@" in netloc:
        _, hostport = netloc.rsplit("@", 1)
        netloc = f"[redacted]@{hostport}"
        redacted = True
    clean_path = redact_secret_text(parts.path)
    if clean_path != parts.path:
        redacted = True
    query = "[redacted]" if parts.query else ""
    if parts.query:
        redacted = True
    fragment = "[redacted]" if parts.fragment else ""
    if parts.fragment:
        redacted = True
    clean = urlunsplit((parts.scheme, netloc, clean_path, query, fragment))
    return (clean, redacted)


def redact_path_text(
    path_text: str, home: pathlib.Path | None, redact_paths: bool, *, opaque_label: str | None = None
) -> str:
    """Optionally abbreviate home or local paths for shareable reports."""
    if not redact_paths or not path_text:
        return path_text
    if opaque_label:
        return opaque_label
    if home is not None:
        home_str = str(home)
        real_home = os.path.realpath(home_str)
        for prefix in (home_str, real_home):
            if path_text == prefix:
                return "~"
            if path_text.startswith(prefix + os.sep):
                return "~" + path_text[len(prefix) :]
    if os.path.isabs(path_text):
        return f"<path>/{pathlib.Path(path_text).name}"
    return path_text


def sanitize_arg(
    arg: str,
    *,
    home: pathlib.Path | None = None,
    redact_paths: bool = False,
    root_opaque_label: str | None = None,
) -> str:
    """Sanitize a single command-line argument so credentials never leak."""
    # Split `--flag=value` BEFORE checking for `://`, so `--url=https://user:pass@...` is redacted.
    if "=" in arg and arg.startswith("-"):
        flag, val = arg.split("=", 1)
        lower_flag = flag.lower()
        if lower_flag in SENSITIVE_FLAGS or lower_flag == "--header" or flag == "-H":
            return f"{flag}=[redacted]"
        if flag == "--root" and redact_paths:
            return f"{flag}={redact_path_text(val, home, True, opaque_label=root_opaque_label)}"
        if "://" in val:
            cleaned, _ = sanitize_url(val)
            return f"{flag}={redact_secret_text(cleaned)}"
        return f"{flag}={redact_secret_text(val)}"
    if "://" in arg:
        cleaned, _ = sanitize_url(arg)
        return redact_secret_text(cleaned)
    return redact_secret_text(arg)


def _strip_env_wrapper(
    cmd: str, args: list[str]
) -> tuple[str, list[str], str | None, bool]:
    """Unwrap `/usr/bin/env [flags...] [KEY=VAL...] <program> [args...]` safely."""
    if pathlib.Path(cmd).name != "env" or not args:
        return cmd, args, None, False
    pos = 0
    wrapper_env_root: str | None = None
    redacted_any = False
    while pos < len(args):
        tok = args[pos]
        if tok == "--":
            pos += 1
            break
        if tok in ENV_FLAGS_WITH_ARG:
            pos += 2
            continue
        if tok in ENV_FLAGS_NO_ARG or (
            tok.startswith("--")
            and any(tok.startswith(f + "=") for f in ("--unset", "--chdir", "--split-string"))
        ):
            pos += 1
            continue
        if tok.startswith("-") and len(tok) > 1 and "=" not in tok:
            # Short combined flags like `-i0`
            pos += 1
            continue
        if "=" in tok:
            key, val = tok.split("=", 1)
            if key == "EXOGRAPH_ROOT":
                wrapper_env_root = val
            else:
                redacted_any = True
            pos += 1
            continue
        break
    if pos < len(args):
        return args[pos], args[pos + 1 :], wrapper_env_root, redacted_any
    return cmd, args, wrapper_env_root, redacted_any


def sanitize_command_line(
    command: str,
    args: list[str],
    *,
    home: pathlib.Path | None = None,
    redact_paths: bool = False,
    root_opaque_label: str | None = None,
) -> str:
    """Render a command and args safely without leaking credentials or secrets."""
    shown_cmd = redact_path_text(redact_secret_text(command), home, redact_paths)
    parts = [shown_cmd]
    hide_next = False
    redact_next_root = False
    skip_env_flag_arg = False
    in_env_prefix = pathlib.Path(command).name == "env"
    for arg in args:
        if hide_next:
            parts.append("[redacted]")
            hide_next = False
            continue
        if skip_env_flag_arg:
            parts.append(redact_path_text(redact_secret_text(arg), home, redact_paths))
            skip_env_flag_arg = False
            continue
        if redact_next_root:
            parts.append(
                redact_path_text(
                    redact_secret_text(arg), home, redact_paths, opaque_label=root_opaque_label
                )
            )
            redact_next_root = False
            continue
        if in_env_prefix:
            if arg == "--":
                parts.append(arg)
                in_env_prefix = False
                continue
            if arg in ENV_FLAGS_WITH_ARG:
                parts.append(arg)
                skip_env_flag_arg = True
                continue
            if arg in ENV_FLAGS_NO_ARG or (
                arg.startswith("--")
                and any(arg.startswith(f + "=") for f in ("--unset", "--chdir", "--split-string"))
            ):
                parts.append(redact_secret_text(arg))
                continue
            if arg.startswith("-") and len(arg) > 1 and "=" not in arg:
                parts.append(arg)
                continue
            if "=" in arg:
                key, val = arg.split("=", 1)
                if key == "EXOGRAPH_ROOT":
                    parts.append(
                        f"{key}={redact_path_text(redact_secret_text(val), home, redact_paths, opaque_label=root_opaque_label)}"
                    )
                else:
                    parts.append(f"{key}=[redacted]")
                continue
            in_env_prefix = False
            parts.append(redact_path_text(redact_secret_text(arg), home, redact_paths))
            continue
        lower = arg.lower()
        if lower in SENSITIVE_FLAGS:
            parts.append(arg)
            hide_next = True
            continue
        if arg == "-H" or lower == "--header":
            parts.append(arg)
            hide_next = True
            continue
        if arg == "--root" and redact_paths:
            parts.append(arg)
            redact_next_root = True
            continue
        parts.append(
            sanitize_arg(
                arg,
                home=home,
                redact_paths=redact_paths,
                root_opaque_label=root_opaque_label,
            )
        )
    return " ".join(shlex.quote(p) for p in parts)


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
        "as_identity": None,
        "for_identities": [],
        "agent_name": None,
    }
    if not args:
        return info

    idx = 0
    if args[0] in ("serve", "ui", "sync", "call", "init", "demo", "repo", "credential"):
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
            return None

        if flag == "--root":
            info["root"] = take_value()
        elif flag == "--http":
            info["is_http"] = True
            info["http_addr"] = take_value()
        elif flag == "--ui":
            info["ui_flag"] = True
        elif flag == "--as":
            info["as_identity"] = take_value()
        elif flag == "--for":
            val = take_value()
            if val is not None:
                info["for_identities"].append(val)
        elif flag == "--agent":
            info["agent_name"] = take_value()

    return info


def expected_chain_from_args(parsed: dict[str, Any] | None) -> list[str] | None:
    """Derive the expected delegation chain from configured --as/--for/--agent flags."""
    if not isinstance(parsed, dict):
        return None
    agent_name = parsed.get("agent_name")
    as_id = parsed.get("as_identity")
    for_ids = parsed.get("for_identities") or []
    if agent_name and not as_id:
        actor = f"agent:{agent_name}"
        return [actor] if STRICT_IDENTITY_PATTERN.fullmatch(actor) else None
    if not as_id:
        return None
    chain: list[str] = []
    for raw_for in for_ids:
        for piece in str(raw_for).split(">"):
            ident = piece.strip()
            if not STRICT_IDENTITY_PATTERN.fullmatch(ident):
                return None
            chain.append(ident)
    actor = str(as_id).strip()
    if not STRICT_IDENTITY_PATTERN.fullmatch(actor):
        return None
    chain.append(actor)
    return chain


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


def inspect_binary(
    raw_command: str | None,
    *,
    home: pathlib.Path,
    path_env: str | None = None,
    allow_exec: bool = True,
    authorized_stat_keys: set[tuple[int, int]] | None = None,
    expected_sha256: str | None = None,
    timeout: float = 5.0,
    redact_paths: bool = False,
) -> dict[str, Any]:
    """Inspect a local executable on disk without assuming it is a running server.

    If `authorized_stat_keys` is provided, only binaries whose `(st_dev, st_ino)` is in that
    set are executed for `--version` (preventing untrusted client config entries from running).
    """
    result: dict[str, Any] = {
        "configured_path": redact_path_text(raw_command, home, redact_paths)
        if raw_command
        else None,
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
    stat_key: tuple[int, int] | None = None
    try:
        st = os.stat(realpath)
        stat_key = (st.st_dev, st.st_ino)
        result["stat_key"] = stat_key
    except OSError:
        pass
    result["executable"] = os.access(realpath, os.X_OK)
    full_sha = file_sha256(realpath)
    result["binary_digest"] = full_sha[:16] if full_sha else None
    if expected_sha256 is not None and full_sha is not None:
        result["sha256_matches_expected"] = full_sha.lower() == expected_sha256.strip().lower()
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

    if not allow_exec:
        result["version_state"] = "unexecuted"
        result["version_note"] = "execution disabled (--no-exec)"
    elif authorized_stat_keys is not None and stat_key not in authorized_stat_keys:
        result["version_state"] = "unexecuted"
        result["version_note"] = (
            "different executable not run for --version without --allow-exec-configured"
        )
    else:
        try:
            proc = subprocess.run(
                [realpath, "--version"],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                env={"PATH": path_env or "/usr/bin:/bin", "HOME": str(home)},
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
    """
    if raw_root is None:
        if default_root is not None:
            resolved = default_root
            basis = f"default_{source}"
        elif home is not None:
            resolved = home / "exograph"
            basis = f"default_{source}"
        else:
            return {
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


def _parse_toml_string_literal(token: str) -> str:
    if token.startswith('"') and token.endswith('"') and len(token) >= 2:
        val = json.loads(token)
        if not isinstance(val, str):
            raise ValueError("invalid TOML basic string")
        return val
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
                    if piece:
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
            if "=" not in pair:
                raise ValueError("invalid inline table entry")
            k, v = pair.split("=", 1)
            out[k.strip().strip('"').strip("'")] = _parse_toml_value(v)
        return out
    try:
        return int(val_raw)
    except ValueError:
        pass
    try:
        return float(val_raw)
    except ValueError:
        raise ValueError(f"unsupported TOML value syntax: {val_raw[:24]!r}") from None


def _parse_toml_minimal(text: str) -> dict[str, Any]:
    """Strict fallback TOML parser for Python 3.9/3.10 covering Codex mcp_servers tables."""
    root: dict[str, Any] = {}
    current = root
    lines = text.splitlines()
    idx = 0
    while idx < len(lines):
        line = lines[idx].strip()
        idx += 1
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and not line.startswith("[["):
            end = line.find("]")
            if end == -1:
                raise ValueError("unclosed TOML table header")
            header = line[1:end].strip()
            parts = [p.strip().strip('"').strip("'") for p in header.split(".") if p.strip()]
            if not parts:
                raise ValueError("empty TOML table header")
            node = root
            for part in parts:
                nxt = node.get(part)
                if not isinstance(nxt, dict):
                    nxt = {}
                    node[part] = nxt
                node = nxt
            current = node
            continue
        if "=" not in line:
            raise ValueError("expected key = value in TOML")
        key, val_raw = line.split("=", 1)
        key = key.strip().strip('"').strip("'")
        val_raw = _strip_toml_comment(val_raw.strip())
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
        current[key] = _parse_toml_value(val_raw)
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
    env_redacted = False
    if isinstance(env_block, dict):
        raw_env_root = env_block.get("EXOGRAPH_ROOT")
        if isinstance(raw_env_root, str) and raw_env_root.strip():
            env_root = raw_env_root.strip()
        if any(k != "EXOGRAPH_ROOT" for k in env_block):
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
        effective_cmd, effective_args, wrapper_env_root, wrapper_redacted = _strip_env_wrapper(
            cmd, args
        )
        # Wrapper `env EXOGRAPH_ROOT=...` overrides config-level `env.EXOGRAPH_ROOT`
        if wrapper_env_root is not None:
            env_root = wrapper_env_root
        if wrapper_redacted:
            env_redacted = True
        parsed = parse_exograph_args(effective_args)
        transport = "streamable-http" if parsed["is_http"] else "stdio"
        return {
            "enabled": enabled,
            "args_valid": args_valid,
            "transport": transport,
            "command": effective_cmd,
            "raw_command": cmd,
            "args": effective_args,
            "raw_args": args,
            "parsed_args": parsed,
            "expected_chain": expected_chain_from_args(parsed),
            "env_root": env_root,
            "remote_url": None,
            "remote_url_raw": None,
            "bearer_token_env_var": bearer_env_var,
            "credentials_redacted": env_redacted or headers_redacted or (bearer_env_var is not None),
        }

    if raw_url is not None:
        clean_url, url_redacted = sanitize_url(raw_url)
        declared_type = str(entry.get("type") or entry.get("transport") or "").lower()
        transport = "sse" if declared_type == "sse" else "streamable-http"
        return {
            "enabled": enabled,
            "args_valid": True,
            "transport": transport,
            "command": None,
            "raw_command": None,
            "args": [],
            "raw_args": [],
            "parsed_args": None,
            "expected_chain": None,
            "env_root": env_root,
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
        "transport": "unknown",
        "command": None,
        "raw_command": None,
        "args": [],
        "raw_args": [],
        "parsed_args": None,
        "expected_chain": None,
        "env_root": env_root,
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
    except OSError as exc:
        return {
            "client": client,
            "state": "config_parse_error",
            "config_path": shown_path,
            "config_exists": True,
            "cli_present": cli_found is not None,
            "entry": None,
            "error": f"could not read config: {exc.strerror or type(exc).__name__}",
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
    servers = doc.get(section_key)
    if servers is None:
        return {
            "client": client,
            "state": "not_configured",
            "config_path": shown_path,
            "config_exists": True,
            "cli_present": cli_found is not None,
            "entry": None,
            "error": None,
        }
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

    raw_entry = servers.get(server_name)
    if raw_entry is None:
        return {
            "client": client,
            "state": "not_configured",
            "config_path": shown_path,
            "config_exists": True,
            "cli_present": cli_found is not None,
            "entry": None,
            "error": None,
        }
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
    path_env: str | None = None,
    install_dir: pathlib.Path | None = None,
) -> pathlib.Path | None:
    """Resolve the explicit default installed binary location without scanning."""
    if install_dir is not None:
        candidate = install_dir / "exograph"
        if candidate.exists():
            return candidate
    local_bin = home / ".local" / "bin" / "exograph"
    if local_bin.exists():
        return local_bin
    return find_on_path(path_env, "exograph")
