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
import sys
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

TOKEN_PATTERN = re.compile(
    r"(?i)\b(?:exg_[A-Za-z0-9_-]{4,}|exgui_[A-Za-z0-9_-]{4,}|sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{10,})\b"
)
BEARER_PATTERN = re.compile(r"(?i)\bBearer\s+\S+")
VERSION_PATTERN = re.compile(r"\bexograph\s+([0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9._-]+)?)\b")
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


def sanitize_url(raw: str) -> tuple[str, bool]:
    """Strip userinfo, query parameters and fragments from a URL before display."""
    redacted = False
    try:
        parts = urlsplit(raw)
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
    query = "[redacted]" if parts.query else ""
    if parts.query:
        redacted = True
    fragment = "[redacted]" if parts.fragment else ""
    if parts.fragment:
        redacted = True
    clean = urlunsplit((parts.scheme, netloc, parts.path, query, fragment))
    return (clean, redacted)


def redact_secret_text(text: str) -> str:
    """Remove obvious credential/token shapes from text before reporting."""
    out = BEARER_PATTERN.sub("Bearer [redacted]", text)
    out = TOKEN_PATTERN.sub("[redacted]", out)
    return out


def redact_path_text(path_text: str, home: pathlib.Path | None, redact_paths: bool) -> str:
    """Optionally abbreviate home or local paths for shareable reports."""
    if not redact_paths or not path_text:
        return path_text
    if home is not None:
        home_str = str(home)
        real_home = os.path.realpath(home_str)
        for prefix in (home_str, real_home):
            if path_text == prefix:
                return "~"
            if path_text.startswith(prefix + os.sep):
                return "~" + path_text[len(prefix) :]
    return path_text


def sanitize_arg(arg: str, *, home: pathlib.Path | None = None, redact_paths: bool = False) -> str:
    """Sanitize a single command-line argument so credentials never leak."""
    if "://" in arg:
        cleaned, _ = sanitize_url(arg)
        return redact_secret_text(cleaned)
    if "=" in arg and arg.startswith("-"):
        flag, val = arg.split("=", 1)
        if flag.lower() in SENSITIVE_FLAGS:
            return f"{flag}=[redacted]"
        if flag == "--root" and redact_paths:
            return f"{flag}={redact_path_text(val, home, True)}"
        if "://" in val:
            cleaned, _ = sanitize_url(val)
            return f"{flag}={redact_secret_text(cleaned)}"
        return f"{flag}={redact_secret_text(val)}"
    return redact_secret_text(arg)


def sanitize_command_line(
    command: str,
    args: list[str],
    *,
    home: pathlib.Path | None = None,
    redact_paths: bool = False,
) -> str:
    """Render a command and args safely without leaking credentials or secrets."""
    shown_cmd = redact_path_text(redact_secret_text(command), home, redact_paths)
    parts = [shown_cmd]
    hide_next = False
    redact_next_root = False
    is_env_wrapper = pathlib.Path(command).name == "env"
    in_env_prefix = is_env_wrapper
    for arg in args:
        if hide_next:
            parts.append("[redacted]")
            hide_next = False
            continue
        if redact_next_root:
            parts.append(redact_path_text(redact_secret_text(arg), home, redact_paths))
            redact_next_root = False
            continue
        if in_env_prefix:
            if "=" in arg and not arg.startswith("-"):
                key, val = arg.split("=", 1)
                if key == "EXOGRAPH_ROOT":
                    parts.append(f"{key}={redact_path_text(redact_secret_text(val), home, redact_paths)}")
                else:
                    parts.append(f"{key}=[redacted]")
                continue
            in_env_prefix = False
        lower = arg.lower()
        if lower in SENSITIVE_FLAGS:
            parts.append(arg)
            hide_next = True
            continue
        if arg == "-H" or lower == "--header":
            parts.append(arg)
            hide_next = True
            continue
        if lower.startswith("--header=") or arg.startswith("-H="):
            flag = arg.split("=", 1)[0]
            parts.append(f"{flag}=[redacted]")
            continue
        if arg == "--root" and redact_paths:
            parts.append(arg)
            redact_next_root = True
            continue
        parts.append(sanitize_arg(arg, home=home, redact_paths=redact_paths))
    return " ".join(shlex.quote(p) for p in parts)


def expand_path_with_home(raw: str, home: pathlib.Path) -> pathlib.Path:
    """Expand leading '~' against an explicit home directory (never real $HOME)."""
    if raw == "~":
        return home
    if raw.startswith("~/"):
        return home / raw[2:]
    return pathlib.Path(raw)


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

    # Skip leading wrapper tokens if someone invoked `env exograph ...`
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


def detect_binary_origin(
    path_text: str | None,
    realpath_text: str | None,
    version_str: str | None,
) -> tuple[str, bool]:
    """Classify a binary as release_install, cargo_install, source_build, or custom_path."""
    candidates = [p for p in (path_text, realpath_text) if p]
    for candidate in candidates:
        parts = pathlib.Path(candidate).parts
        lower_parts = tuple(p.lower() for p in parts)
        # Bazel output
        if any(p.startswith("bazel-bin") or p == "bazel-out" for p in lower_parts):
            return ("source_build", True)
        # Cargo checkout target directories: target/debug, target/release, target/<triple>/debug|release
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
        p = pathlib.Path(candidate)
        parts = p.parts
        if (
            (len(parts) >= 3 and parts[-3] == ".local" and parts[-2] == "bin")
            or candidate.startswith("/opt/homebrew/")
            or candidate.startswith("/usr/local/bin/")
            or candidate.startswith("/usr/bin/")
            or candidate.startswith("/home/linuxbrew/")
        ):
            return ("release_install", False)
    return ("custom_path", False)


def _is_exograph_executable_name(path: pathlib.Path) -> bool:
    name = path.name.lower()
    return name == "exograph" or name.startswith("exograph-") or name.startswith("exograph_")


def _file_sha256_prefix(path: str, length: int = 16) -> str | None:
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
    return hasher.hexdigest()[:length]


def inspect_binary(
    raw_command: str | None,
    *,
    home: pathlib.Path,
    path_env: str | None = None,
    allow_exec: bool = True,
    timeout: float = 5.0,
    redact_paths: bool = False,
) -> dict[str, Any]:
    """Inspect a local executable on disk without assuming it is a running server."""
    result: dict[str, Any] = {
        "configured_path": redact_path_text(raw_command, home, redact_paths)
        if raw_command
        else None,
        "resolved_path": None,
        "exists": False,
        "executable": False,
        "version": None,
        "version_raw": None,
        "version_note": None,
        "binary_origin": None,
        "is_source_build": False,
        "binary_digest": None,
        "stat_key": None,  # (st_dev, st_ino) for internal comparison, stripped in JSON if needed
    }
    if not raw_command:
        return result

    if os.sep in raw_command or raw_command.startswith("~"):
        candidate = expand_path_with_home(raw_command, home)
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
    try:
        st = os.stat(realpath)
        result["stat_key"] = (st.st_dev, st.st_ino)
    except OSError:
        pass
    result["executable"] = os.access(realpath, os.X_OK)
    result["binary_digest"] = _file_sha256_prefix(realpath)

    if not result["executable"]:
        result["version_note"] = "file is not executable"
        origin, is_src = detect_binary_origin(str(candidate), realpath, None)
        result["binary_origin"] = origin
        result["is_source_build"] = is_src
        return result

    is_exo_name = _is_exograph_executable_name(candidate) or _is_exograph_executable_name(
        pathlib.Path(realpath)
    )
    if not is_exo_name:
        result["version_note"] = "non-exograph wrapper or command; --version not executed"
        origin, is_src = detect_binary_origin(str(candidate), realpath, None)
        result["binary_origin"] = origin
        result["is_source_build"] = is_src
        return result

    if allow_exec:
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
                result["version_raw"] = redact_secret_text(first_line)
                match = VERSION_PATTERN.search(first_line)
                if match:
                    result["version"] = match.group(1)
                else:
                    result["version_note"] = "unexpected --version output format"
            else:
                result["version_note"] = f"--version exited with status {proc.returncode}"
        except subprocess.TimeoutExpired:
            result["version_note"] = "--version timed out"
        except OSError as exc:
            result["version_note"] = f"could not execute binary: {exc.strerror or type(exc).__name__}"
    else:
        result["version_note"] = "execution disabled (--no-exec)"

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
    home: pathlib.Path,
    default_root: pathlib.Path | None = None,
    intended_root_id: str | None = None,
    cwd: pathlib.Path | None = None,
    source: str = "explicit",
) -> dict[str, Any]:
    """Inspect a local root directory and return its opaque identity and safe metadata."""
    if raw_root is None:
        resolved = default_root if default_root is not None else (home / "exograph")
        basis = f"default_{source}"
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
        expanded = expand_path_with_home(raw_root, home)
        if not expanded.is_absolute():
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
            resolved = cwd / expanded
            basis = f"resolved_from_cwd_{source}"
        else:
            resolved = expanded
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


def _parse_toml_minimal(text: str) -> dict[str, Any]:
    """Fallback TOML parser for Python 3.9/3.10 covering Codex mcp_servers tables."""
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
            continue
        key, val_raw = line.split("=", 1)
        key = key.strip().strip('"').strip("'")
        val_raw = _strip_toml_comment(val_raw.strip())
        # Support multiline arrays like args = [\n  "serve",\n]
        if val_raw.startswith("[") and not val_raw.endswith("]"):
            buf = [val_raw]
            while idx < len(lines):
                nxt_line = _strip_toml_comment(lines[idx].strip())
                idx += 1
                if not nxt_line:
                    continue
                buf.append(nxt_line)
                if nxt_line.endswith("]"):
                    break
            val_raw = " ".join(buf)
            # Remove trailing comma before ']' which TOML allows but JSON rejects
            val_raw = re.sub(r",\s*\]", "]", val_raw)
        if val_raw == "true":
            val: Any = True
        elif val_raw == "false":
            val = False
        elif val_raw.startswith('"') or val_raw.startswith("["):
            try:
                val = json.loads(val_raw)
            except ValueError:
                val = val_raw.strip('"')
        elif val_raw.startswith("'") and val_raw.endswith("'"):
            val = val_raw[1:-1]
        else:
            try:
                val = int(val_raw)
            except ValueError:
                val = val_raw
        current[key] = val
    return root


def parse_toml(text: str) -> dict[str, Any]:
    """Parse TOML using stdlib tomllib on Python 3.11+ or minimal fallback on 3.9/3.10."""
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
    if isinstance(raw_args, list) and all(isinstance(a, str) for a in raw_args):
        args = list(raw_args)

    if isinstance(raw_command, str) and raw_command.strip():
        cmd = raw_command.strip()
        # Handle `/usr/bin/env exograph serve ...` style wrapper gently for root/transport parsing
        effective_cmd = cmd
        effective_args = args
        if pathlib.Path(cmd).name == "env" and args:
            # Skip KEY=VAL env prefixes, capturing EXOGRAPH_ROOT while redacting others
            pos = 0
            while pos < len(args) and "=" in args[pos] and not args[pos].startswith("-"):
                k, v = args[pos].split("=", 1)
                if k == "EXOGRAPH_ROOT" and env_root is None and v.strip():
                    env_root = v.strip()
                elif k != "EXOGRAPH_ROOT":
                    env_redacted = True
                pos += 1
            if pos < len(args):
                effective_cmd = args[pos]
                effective_args = args[pos + 1 :]
        parsed = parse_exograph_args(effective_args)
        transport = "streamable-http" if parsed["is_http"] else "stdio"
        return {
            "enabled": enabled,
            "transport": transport,
            "command": effective_cmd,
            "raw_command": cmd,
            "args": effective_args,
            "configured_command": sanitize_command_line(
                cmd, args, home=home, redact_paths=redact_paths
            ),
            "parsed_args": parsed,
            "env_root": env_root,
            "remote_url": None,
            "remote_url_raw": None,
            "bearer_token_env_var": bearer_env_var,
            "credentials_redacted": env_redacted or headers_redacted or (bearer_env_var is not None),
        }

    if raw_url is not None:
        clean_url, url_redacted = sanitize_url(raw_url)
        declared_type = str(entry.get("type") or entry.get("transport") or "").lower()
        if declared_type == "sse":
            transport = "sse"
        else:
            transport = "streamable-http"
        return {
            "enabled": enabled,
            "transport": transport,
            "command": None,
            "raw_command": None,
            "args": [],
            "configured_command": clean_url,
            "parsed_args": None,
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
        "transport": "unknown",
        "command": None,
        "raw_command": None,
        "args": [],
        "configured_command": None,
        "parsed_args": None,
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
