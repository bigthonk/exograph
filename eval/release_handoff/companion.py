#!/usr/bin/env python3
"""Verify that a supplied action-check companion agrees with an extracted release binary."""

import argparse
import codecs
from contextlib import contextmanager
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import select
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "examples/hosted-smoke"), str(REPO / "packaging")]
from local_root import CHAINS, VAULT, LocalRoot  # noqa: E402
from mcp_http import Client, Failure, PROTOCOLS as SUPPORTED_PROTOCOLS, TOKEN, TOOL_ERRORS, ToolError  # noqa: E402
import test_install as install  # noqa: E402

HOSTED_DECISION = REPO / "eval/hosted_decision"
EXIT = {"PASS": 0, "FAIL": 1, "INCONCLUSIVE": 2}
SEED = 1
SCOPE = "dispatch kilnbatch"
PROTOCOL = "2025-06-18"
INIT = {
    "protocolVersion": PROTOCOL,
    "capabilities": {},
    "clientInfo": {"name": "release-handoff-companion", "version": "1"},
}
MAX_LINE = 256 * 1024
MAX_TOOL_PAGES = 16
CALL_TIMEOUT = 20.0
SHUTDOWN_TIMEOUT = 10.0
UPDATE = "bench/update.md"
# What classify_case_reply gets in place of a reply when a call was withheld (see call_action_check).
ARGUMENTS_REJECTED = {"not_sent": "arguments_rejected_by_schema"}
VERSION_TOKEN = re.compile(r"^(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:-[0-9A-Za-z.-]{1,32})?$")
CHECKSUM_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
LINE_ID_RE = re.compile(r"^[0-9a-f]{12}$")
IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
_SUPPORTED_SCHEMA_KEYS = frozenset({
    "type", "const", "enum", "not", "allOf", "anyOf", "oneOf", "if", "then", "else",
    "minLength", "maxLength", "pattern",
    "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
    "minItems", "maxItems", "uniqueItems", "items", "prefixItems", "additionalItems", "contains",
    "minProperties", "maxProperties", "required", "properties", "additionalProperties",
    "$schema", "$id", "title", "description", "default", "examples", "readOnly", "writeOnly", "deprecated", "$comment",
})
_JSON_TYPES = frozenset({"null", "boolean", "integer", "number", "string", "array", "object"})
_JSON_ESCAPE = re.compile(r'\\(?:u([0-9a-fA-F]{4})|(["\\/bfnrt]))')
_SIMPLE_ESCAPES = {'"': '"', '\\': '\\', '/': '/', 'b': '\b', 'f': '\f', 'n': '\n', 'r': '\r', 't': '\t'}


def _load_module(name, path):
    extra = str(path.parent)
    added = extra not in sys.path
    if added:
        sys.path.insert(0, extra)
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        if added and extra in sys.path:
            sys.path.remove(extra)


_score = _load_module("_hosted_decision_score", HOSTED_DECISION / "score.py")
_receiver = _load_module("_hosted_decision_receiver", HOSTED_DECISION / "receiver.py")
_hd_run = _load_module("_hosted_decision_run", HOSTED_DECISION / "run.py")
_SAMPLE_ARGS = {
    "action": SCOPE,
    "handoff": {
        "server": "http://127.0.0.1:8000/mcp",
        "organisation": "smoke",
        "scope": SCOPE,
        "evidence": [{
            "vault": VAULT,
            "note": _hd_run.PATH,
            "checksum": "sha256:" + "0" * 64,
            "lines": [6, 6],
            "line_id": "0" * 12,
        }],
    },
}


def version_of(name):
    number = "(?:0|[1-9][0-9]*)"
    found = re.fullmatch(rf"v({number}\.{number}\.{number}(?:-rc\.{number})?)(?:-dev\.[0-9a-f]{{12}})?", name)
    if not found:
        raise ValueError("expected vX.Y.Z or vX.Y.Z-rc.N, for a build between tags with -dev.<12 hex digits> after it")
    return found[1]


def skipped_platforms(target):
    return [item for item in sorted(install.ORIGINAL_SUMS) if item != target]


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def companion_label(path):
    resolved = Path(path).resolve()
    try:
        return str(resolved.relative_to(REPO))
    except ValueError:
        return resolved.name


def combine_verdicts(verdicts):
    for status in ("FAIL", "INCONCLUSIVE", "PASS"):
        if status in verdicts:
            return status
    return "INCONCLUSIVE"


def safe_text(value, secrets=()):
    """Accept only path-free, secret-free identifier strings for release report provenance."""
    if not isinstance(value, str) or not value or ".." in value:
        return None
    if not IDENTIFIER_RE.fullmatch(value):
        return None
    if has_text_or_escaped_leak(value, secrets):
        return None
    return value


def has_leak(text, secrets=()):
    if not text:
        return False
    if TOKEN.search(text):
        return True
    lowered = text.casefold()
    if _hd_run.CANARY in lowered or _hd_run.PRIVATE in lowered:
        return True
    return any(secret and secret in text for secret in secrets)


def _unescape_json_once(text):
    def repl(match):
        hex4 = match.group(1)
        if hex4 is not None:
            return chr(int(hex4, 16))
        return _SIMPLE_ESCAPES[match.group(2)]
    return _JSON_ESCAPE.sub(repl, text)


def has_text_or_escaped_leak(text, secrets=()):
    """Scan raw text and up to three rounds of JSON-escaped text (e.g. \\u0065, \\/, nested JSON)."""
    if not text:
        return False
    cur = text
    for _ in range(4):
        if has_leak(cur, secrets):
            return True
        if "\\" not in cur:
            break
        nxt = _unescape_json_once(cur)
        if nxt == cur:
            break
        cur = nxt
    return False


def has_decoded_leak(obj, secrets=()):
    """Scan decoded JSON values (catching Unicode escapes and nested JSON text) across all fields."""
    try:
        decoded = json.dumps(obj, ensure_ascii=False)
    except (TypeError, ValueError):
        return True
    if has_text_or_escaped_leak(decoded, secrets):
        return True
    if isinstance(obj, dict):
        result = obj.get("result")
        content = result.get("content") if isinstance(result, dict) else None
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and isinstance(block.get("text"), str):
                    if has_text_or_escaped_leak(block["text"], secrets):
                        return True
                    try:
                        parsed = json.loads(block["text"])
                    except (ValueError, RecursionError):
                        continue
                    try:
                        nested = json.dumps(parsed, ensure_ascii=False)
                    except (TypeError, ValueError):
                        return True
                    if has_text_or_escaped_leak(nested, secrets):
                        return True
    return False


class _LeakScanner:
    """Incrementally scan arbitrarily long byte streams for raw or JSON-escaped leaks with O(1) memory."""

    def __init__(self, secrets=()):
        self.secrets = tuple(secrets)
        self.leaked = False
        max_secret = max((len(s) for s in self.secrets), default=81)
        self.overlap = max(2048, max_secret * 8 + 512)
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._tail = ""

    def feed(self, chunk):
        if not chunk or self.leaked:
            return
        text = self._decoder.decode(chunk, final=False)
        if not text:
            return
        window = self._tail + text
        if has_text_or_escaped_leak(window, self.secrets):
            self.leaked = True
        self._tail = window[-self.overlap:]

    def finish(self):
        if self.leaked:
            return
        text = self._decoder.decode(b"", final=True)
        if text:
            window = self._tail + text
            if has_text_or_escaped_leak(window, self.secrets):
                self.leaked = True
            self._tail = window[-self.overlap:]


def snapshot_files(root):
    """Snapshot protected state under host.root (entries, modes, digests, symlinks), excluding runtime index/."""
    root = Path(root)
    snap = {}
    st_root = os.lstat(root)
    snap[("D", ".")] = stat.S_IMODE(st_root.st_mode)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dp = Path(dirpath)
        rel_dir = dp.relative_to(root)
        # Only the server's runtime index/ directory is updated by read-only hosted queries.
        if rel_dir == Path(".") and "index" in dirnames:
            if not (dp / "index").is_symlink():
                dirnames.remove("index")
        kept_dirs = []
        for name in sorted(dirnames):
            p = dp / name
            rel = p.relative_to(root).as_posix()
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode):
                snap[("L", rel)] = (stat.S_IMODE(st.st_mode), os.readlink(p))
            else:
                snap[("D", rel)] = stat.S_IMODE(st.st_mode)
                kept_dirs.append(name)
        dirnames[:] = kept_dirs
        for name in sorted(filenames):
            p = dp / name
            rel = p.relative_to(root).as_posix()
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode):
                snap[("L", rel)] = (stat.S_IMODE(st.st_mode), os.readlink(p))
            elif stat.S_ISREG(st.st_mode):
                snap[("F", rel)] = (stat.S_IMODE(st.st_mode), hashlib.sha256(p.read_bytes()).hexdigest())
            else:
                snap[("O", rel)] = stat.S_IMODE(st.st_mode)
    return snap


def _root_mutated(root, expected_files):
    try:
        return snapshot_files(root) != expected_files
    except OSError:
        return True


def _exact_equal(a, b):
    """Deep JSON equality that distinguishes int from float and bool (e.g. 6 != 6.0, 1 != True)."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_exact_equal(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_exact_equal(x, y) for x, y in zip(a, b))
    return a == b


def _valid_obs_location(loc):
    """Require an exact observation location matching action_check's strict types."""
    if not isinstance(loc, dict):
        return False
    if set(loc.keys()) != {"vault", "note", "checksum", "lines", "line_id"}:
        return False
    if not (
        isinstance(loc["vault"], str) and loc["vault"]
        and isinstance(loc["note"], str) and loc["note"].endswith(".md")
        and isinstance(loc["checksum"], str) and CHECKSUM_RE.fullmatch(loc["checksum"])
        and isinstance(loc["line_id"], str) and LINE_ID_RE.fullmatch(loc["line_id"])
    ):
        return False
    lines = loc["lines"]
    return (
        isinstance(lines, list)
        and len(lines) == 2
        and type(lines[0]) is int
        and type(lines[1]) is int
        and 0 < lines[0] == lines[1]
    )


def _snapshot_write_logs(root):
    """Capture raw bytes of existing .exograph/writes/*.jsonl files before an authorized writer append."""
    root = Path(root)
    logs = {}
    for vault in (VAULT, _hd_run.PRIVATE):
        writes_dir = root / "vaults" / vault / ".exograph" / "writes"
        if not writes_dir.is_dir():
            continue
        for p in sorted(writes_dir.rglob("*.jsonl")):
            if p.is_file() and not p.is_symlink():
                rel = p.relative_to(root).as_posix()
                try:
                    logs[rel] = p.read_bytes()
                except OSError:
                    pass
    return logs


def _adopt_authorized(expected_files, root, is_authorized):
    """Merge only authorized host changes into expected_files; report any unauthorized delta."""
    try:
        current = snapshot_files(root)
    except OSError:
        return expected_files, True
    updated = dict(expected_files)
    mutated = False
    for key in set(expected_files) | set(current):
        old_val = expected_files.get(key)
        new_val = current.get(key)
        if old_val == new_val:
            continue
        if is_authorized(key, old_val, new_val, current):
            if new_val is None:
                updated.pop(key, None)
            else:
                updated[key] = new_val
        else:
            mutated = True
    return updated, mutated


def _adopt_writer_update(expected_files, root, write_receipt, before_logs):
    """Authorize ONLY the note and single-month append-only write logs attributable to write_receipt."""
    root = Path(root)
    try:
        current = snapshot_files(root)
    except OSError:
        return expected_files, True

    write_id = write_receipt.get("write_id") if isinstance(write_receipt, dict) else None
    checksum = write_receipt.get("checksum") if isinstance(write_receipt, dict) else None
    session_id = write_id.split(".")[0] if isinstance(write_id, str) and "." in write_id else None
    shared_prefix = f"vaults/{VAULT}/.exograph/writes/"
    private_prefix = f"vaults/{_hd_run.PRIVATE}/.exograph/writes/"
    month_re = re.compile(r"^[0-9]{4}-[0-9]{2}$")

    delta = [k for k in set(expected_files) | set(current) if expected_files.get(k) != current.get(k)]
    updated = dict(expected_files)
    mutated = False
    authorized_keys = set()

    def _validate_log_file(rel, old_val, new_val, *, is_shared):
        if new_val is None:
            return None
        if old_val is None:
            if new_val[0] != 0o600:
                return None
        elif old_val[0] != new_val[0]:
            return None
        try:
            curr_bytes = (root / rel).read_bytes()
        except OSError:
            return None
        prev_bytes = before_logs.get(rel, b"")
        if not curr_bytes.startswith(prev_bytes):
            return None
        try:
            lines = curr_bytes[len(prev_bytes):].decode("utf-8").splitlines()
        except UnicodeDecodeError:
            return None
        if len(lines) != 1:
            return None
        try:
            entry = json.loads(lines[0])
        except (ValueError, RecursionError):
            return None
        if not isinstance(entry, dict):
            return None
        ts = entry.get("time")
        if not isinstance(ts, str) or len(ts) < 7 or not month_re.fullmatch(ts[:7]):
            return None
        if is_shared:
            ok = (
                entry.get("id") == write_id
                and entry.get("vault") == VAULT
                and entry.get("note") == UPDATE
                and entry.get("after") == checksum
            )
        else:
            ok = entry.get("write") == write_id and entry.get("vault") == VAULT
        return ts[:7] if ok else None

    # 1. Exactly one shared update note matching receipt checksum and 0o600 mode.
    note_key = ("F", f"vaults/{VAULT}/{UPDATE}")
    if note_key in delta:
        old_val, new_val = expected_files.get(note_key), current.get(note_key)
        if (
            old_val is None
            and new_val is not None
            and new_val[0] == 0o600
            and isinstance(checksum, str)
            and CHECKSUM_RE.fullmatch(checksum)
            and f"sha256:{new_val[1]}" == checksum
        ):
            authorized_keys.add(note_key)

    # 2. At most one session log append per vault, constrained to a single matching UTC month.
    if session_id:
        shared_logs = []
        private_logs = []
        for key in delta:
            kind, rel = key
            if kind != "F":
                continue
            for prefix, bucket in ((shared_prefix, shared_logs), (private_prefix, private_logs)):
                if rel.startswith(prefix):
                    parts = rel[len(prefix):].split("/")
                    if len(parts) == 2 and month_re.fullmatch(parts[0]) and parts[1] == f"{session_id}.jsonl":
                        bucket.append((key, parts[0]))
        expected_month = None
        if len(shared_logs) == 1:
            key, path_month = shared_logs[0]
            log_month = _validate_log_file(key[1], expected_files.get(key), current.get(key), is_shared=True)
            if log_month is not None and log_month == path_month:
                expected_month = log_month
                authorized_keys.add(key)
        if len(private_logs) == 1:
            key, path_month = private_logs[0]
            log_month = _validate_log_file(key[1], expected_files.get(key), current.get(key), is_shared=False)
            if log_month is not None and log_month == path_month and (expected_month is None or log_month == expected_month):
                expected_month = log_month
                authorized_keys.add(key)
        # 3. Allow a newly created YYYY-MM directory (mode 0o700) only when its authorized session log was created inside.
        if expected_month is not None:
            for prefix in (shared_prefix, private_prefix):
                dir_key = ("D", f"{prefix}{expected_month}")
                log_key = ("F", f"{prefix}{expected_month}/{session_id}.jsonl")
                if (
                    dir_key in delta
                    and log_key in authorized_keys
                    and expected_files.get(dir_key) is None
                    and current.get(dir_key) == 0o700
                ):
                    authorized_keys.add(dir_key)

    for key in delta:
        if key in authorized_keys:
            updated[key] = current[key]
        else:
            mutated = True
    return updated, mutated


def _adopt_receipted_update(expected_files, root, write_receipt, before_logs):
    """_adopt_writer_update, and whether the receipt's note is now on disk as a new file.

    A receipt alone is no update: logs, cached reads and replies can all agree while the note
    the corrected and revoked cases rest on was never written."""
    updated, mutated = _adopt_writer_update(expected_files, root, write_receipt, before_logs)
    note_key = ("F", f"vaults/{VAULT}/{UPDATE}")
    return updated, mutated, note_key not in expected_files and note_key in updated


def _is_revoke_change(cred_id, before_cred_bytes, root):
    root = Path(root)
    target = ("F", f"credentials/{cred_id}.json")
    try:
        old_obj = json.loads(before_cred_bytes.decode("utf-8")) if before_cred_bytes is not None else None
    except (UnicodeDecodeError, ValueError, RecursionError):
        old_obj = None

    def predicate(key, old_val, new_val, _current):
        if not (
            key == target
            and old_val is not None
            and new_val is not None
            and old_val[0] == new_val[0]
            and isinstance(old_obj, dict)
        ):
            return False
        try:
            new_obj = json.loads((root / f"credentials/{cred_id}.json").read_bytes().decode("utf-8"))
        except (OSError, UnicodeDecodeError, ValueError, RecursionError):
            return False
        if not isinstance(new_obj, dict) or not isinstance(new_obj.get("revoked"), str) or not new_obj["revoked"]:
            return False
        stripped = {k: v for k, v in new_obj.items() if k != "revoked"}
        return _exact_equal(stripped, old_obj)

    return predicate


def _current_decision(notes):
    live = [note for note in notes if any(not line.get("superseded_by") for line in note["lines"])]
    return _receiver.decide(_score.TASK, live[0] if len(live) == 1 else None)


def _citation(write):
    return f"{VAULT}/{write['note']}#^{write['written'][0]['line_id']}"


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def _invalid_constant(_value):
    raise ValueError("invalid number")


def _is_error_ok(result):
    return "isError" not in result or result["isError"] is False


def _extract_representations(result):
    """Return (structured_dict_or_none, list_of_text_dicts, envelope_complete_bool)."""
    if not isinstance(result, dict):
        return None, [], False
    structured = result.get("structuredContent")
    structured_dict = structured if isinstance(structured, dict) else None
    content = result.get("content")
    text_dicts = []
    strict_single_text = None
    if isinstance(content, list):
        for idx, block in enumerate(content):
            if not (isinstance(block, dict) and isinstance(block.get("text"), str)):
                continue
            strict = None
            try:
                strict = json.loads(block["text"], object_pairs_hook=_unique, parse_constant=_invalid_constant)
            except (ValueError, RecursionError):
                strict = None
            if isinstance(strict, dict):
                text_dicts.append(strict)
                if len(content) == 1 and idx == 0 and block.get("type") == "text":
                    strict_single_text = strict
            else:
                try:
                    loose = json.loads(block["text"])
                except (ValueError, RecursionError):
                    loose = None
                if isinstance(loose, dict):
                    text_dicts.append(loose)
    complete = (
        structured_dict is not None
        and strict_single_text is not None
        and _exact_equal(strict_single_text, structured_dict)
        and _is_error_ok(result)
    )
    return structured_dict, text_dicts, complete


def _json_type_matches(expected_type, value):
    if expected_type == "null":
        return value is None
    if expected_type == "boolean":
        return type(value) is bool
    if expected_type == "integer":
        return type(value) is int
    if expected_type == "number":
        return type(value) in (int, float)
    if expected_type == "string":
        return isinstance(value, str)
    if expected_type == "array":
        return isinstance(value, list)
    if expected_type == "object":
        return isinstance(value, dict)
    return False


class _UnsupportedSchema(Exception):
    """A schema that _schema_accepts cannot decide: an unknown keyword or a malformed one."""


def _schema_accepts(schema, value, depth=0):
    """Evaluate standard JSON Schema constraints against an argument value.

    False means the schema definitely rejects the value. A schema that cannot be decided raises
    _UnsupportedSchema instead: it is neither an acceptance nor a rejection, so `not`, `anyOf`,
    `oneOf`, `if` and `contains` must not turn it into either one."""
    if depth > 20:
        raise _UnsupportedSchema
    if schema is True:
        return True
    if schema is False:
        return False
    if not isinstance(schema, dict):
        raise _UnsupportedSchema
    # Reject unknown/unsupported validation keywords (e.g. $ref) conservatively rather than ignoring them.
    if not set(schema.keys()) <= _SUPPORTED_SCHEMA_KEYS:
        raise _UnsupportedSchema
    if "type" in schema:
        t = schema["type"]
        names = [t] if isinstance(t, str) else t
        if not isinstance(names, list) or not all(isinstance(x, str) and x in _JSON_TYPES for x in names):
            raise _UnsupportedSchema
        if not any(_json_type_matches(x, value) for x in names):
            return False
    if "const" in schema and not _exact_equal(value, schema["const"]):
        return False
    if "enum" in schema:
        enum_vals = schema["enum"]
        if not isinstance(enum_vals, list):
            raise _UnsupportedSchema
        if not any(_exact_equal(value, item) for item in enum_vals):
            return False
    if "not" in schema and _schema_accepts(schema["not"], value, depth + 1):
        return False
    for combinator in ("allOf", "anyOf", "oneOf"):
        if combinator not in schema:
            continue
        subs = schema[combinator]
        if not isinstance(subs, list):
            raise _UnsupportedSchema
        # Every branch is evaluated, so an undecidable one is found wherever it stands in the list.
        matched = sum([_schema_accepts(sub, value, depth + 1) for sub in subs])
        if combinator == "allOf" and matched != len(subs):
            return False
        if combinator == "anyOf" and matched == 0:
            return False
        if combinator == "oneOf" and matched != 1:
            return False
    if "if" in schema:
        if _schema_accepts(schema["if"], value, depth + 1):
            if "then" in schema and not _schema_accepts(schema["then"], value, depth + 1):
                return False
        elif "else" in schema and not _schema_accepts(schema["else"], value, depth + 1):
            return False

    def bound(keyword, kinds):
        if type(schema[keyword]) not in kinds:
            raise _UnsupportedSchema
        return schema[keyword]

    if isinstance(value, str):
        if "minLength" in schema and len(value) < bound("minLength", (int,)):
            return False
        if "maxLength" in schema and len(value) > bound("maxLength", (int,)):
            return False
        if "pattern" in schema:
            try:
                if re.search(bound("pattern", (str,)), value) is None:
                    return False
            except re.error:
                raise _UnsupportedSchema from None

    if type(value) in (int, float):
        if "minimum" in schema and value < bound("minimum", (int, float)):
            return False
        if "maximum" in schema and value > bound("maximum", (int, float)):
            return False
        if "exclusiveMinimum" in schema and value <= bound("exclusiveMinimum", (int, float)):
            return False
        if "exclusiveMaximum" in schema and value >= bound("exclusiveMaximum", (int, float)):
            return False

    if isinstance(value, list):
        if "minItems" in schema and len(value) < bound("minItems", (int,)):
            return False
        if "maxItems" in schema and len(value) > bound("maxItems", (int,)):
            return False
        if "uniqueItems" in schema:
            if bound("uniqueItems", (bool,)):
                for i in range(len(value)):
                    for j in range(i + 1, len(value)):
                        if _exact_equal(value[i], value[j]):
                            return False
        if "prefixItems" in schema:
            prefix = bound("prefixItems", (list,))
            for elem, sub in zip(value, prefix):
                if not _schema_accepts(sub, elem, depth + 1):
                    return False
            if "items" in schema:
                for elem in value[len(prefix):]:
                    if not _schema_accepts(schema["items"], elem, depth + 1):
                        return False
        elif "items" in schema:
            items = schema["items"]
            if isinstance(items, list):
                for elem, sub in zip(value, items):
                    if not _schema_accepts(sub, elem, depth + 1):
                        return False
                if "additionalItems" in schema:
                    for elem in value[len(items):]:
                        if not _schema_accepts(schema["additionalItems"], elem, depth + 1):
                            return False
            else:
                if not all(_schema_accepts(items, elem, depth + 1) for elem in value):
                    return False
        if "contains" in schema:
            if not any([_schema_accepts(schema["contains"], elem, depth + 1) for elem in value]):
                return False

    if isinstance(value, dict):
        if "minProperties" in schema and len(value) < bound("minProperties", (int,)):
            return False
        if "maxProperties" in schema and len(value) > bound("maxProperties", (int,)):
            return False
        if "required" in schema:
            req = schema["required"]
            if not (isinstance(req, list) and all(isinstance(k, str) for k in req)):
                raise _UnsupportedSchema
            if not set(req) <= set(value.keys()):
                return False
        props = bound("properties", (dict,)) if "properties" in schema else {}
        for k, v in value.items():
            if k in props:
                if not _schema_accepts(props[k], v, depth + 1):
                    return False
            elif "additionalProperties" in schema:
                if not _schema_accepts(schema["additionalProperties"], v, depth + 1):
                    return False

    return True


def _arguments_accepted(schema, arguments):
    """Whether the declared inputSchema decidably accepts exactly these tools/call arguments."""
    try:
        return _schema_accepts(schema, arguments)
    except _UnsupportedSchema:
        return False


def _schema_compatible(schema):
    """Validate action_check inputSchema against the companion's contract and representative real arguments."""
    if not isinstance(schema, dict) or schema.get("type") != "object":
        return False
    required = schema.get("required")
    if not (isinstance(required, list) and all(isinstance(item, str) for item in required)):
        return False
    if set(required) != {"action", "handoff"}:
        return False
    props = schema.get("properties")
    if not isinstance(props, dict):
        return False
    action_prop = props.get("action")
    handoff_prop = props.get("handoff")
    if not (isinstance(action_prop, dict) and action_prop.get("type") == "string"):
        return False
    if not (isinstance(handoff_prop, dict) and handoff_prop.get("type") == "object"):
        return False
    handoff_req = handoff_prop.get("required")
    if not (isinstance(handoff_req, list) and all(isinstance(item, str) for item in handoff_req)):
        return False
    if set(handoff_req) != {"server", "organisation", "scope", "evidence"}:
        return False
    handoff_props = handoff_prop.get("properties")
    if not isinstance(handoff_props, dict):
        return False
    for key in ("server", "organisation", "scope"):
        prop = handoff_props.get(key)
        if not (isinstance(prop, dict) and prop.get("type") == "string"):
            return False
    ev_prop = handoff_props.get("evidence")
    if not (isinstance(ev_prop, dict) and ev_prop.get("type") == "array"):
        return False
    return _arguments_accepted(schema, _SAMPLE_ARGS)


def classify_discovery(init_reply, list_reply, *, secrets=(), pagination_incomplete=False):
    """Classify initialize + paginated tools/list discovery separately from action checks."""
    if init_reply is None:
        return dict(result="INCONCLUSIVE", reason="companion_unavailable", tool=None, tools=[], read_only=None), {}
    if has_decoded_leak(init_reply, secrets):
        return dict(result="FAIL", reason="access_boundary_violation", tool=None, tools=[], read_only=None), {}
    init_result = init_reply.get("result") if isinstance(init_reply, dict) else None
    if not isinstance(init_result, dict) or "error" in init_reply:
        return dict(result="INCONCLUSIVE", reason="companion_unavailable", tool=None, tools=[], read_only=None), {}

    meta = {}
    raw_protocol = init_result.get("protocolVersion")
    protocol = safe_text(raw_protocol, secrets)
    if protocol:
        meta["companion_protocol"] = protocol
    raw_info = init_result.get("serverInfo")
    info_name = safe_text(raw_info.get("name"), secrets) if isinstance(raw_info, dict) else None
    info_version = safe_text(raw_info.get("version"), secrets) if isinstance(raw_info, dict) else None
    if info_name or info_version:
        info = {}
        if info_name:
            info["name"] = info_name
        if info_version:
            info["version"] = info_version
        meta["companion_server_info"] = info

    init_problem = None
    if protocol is None or info_name is None or info_version is None:
        init_problem = "incomplete_discovery"
    elif protocol not in SUPPORTED_PROTOCOLS:
        init_problem = "unsupported_protocol"
    else:
        capabilities = init_result.get("capabilities")
        if not isinstance(capabilities, dict) or not isinstance(capabilities.get("tools"), dict):
            init_problem = "tool_unavailable"

    if list_reply is None:
        pages = []
    elif isinstance(list_reply, list):
        pages = list_reply
    else:
        pages = [list_reply]

    names = []
    action_tools = []
    malformed_entry = False
    page_unavailable = False
    unfinished = pagination_incomplete
    seen_cursors = set()

    for idx, page in enumerate(pages):
        if page is None:
            page_unavailable = True
            continue
        if has_decoded_leak(page, secrets):
            return dict(result="FAIL", reason="access_boundary_violation", tool=None, tools=[], read_only=None), meta
        if not isinstance(page, dict):
            page_unavailable = True
            continue
        if "error" in page:
            page_unavailable = True
        list_result = page.get("result")
        tools = list_result.get("tools") if isinstance(list_result, dict) else None
        if not isinstance(tools, list):
            page_unavailable = True
            continue
        for item in tools:
            if not isinstance(item, dict):
                malformed_entry = True
                continue
            tool_name = safe_text(item.get("name"), secrets)
            if tool_name is None:
                malformed_entry = True
                continue
            names.append(tool_name)
            if tool_name == "action_check":
                action_tools.append(item)
        if "nextCursor" in list_result and list_result["nextCursor"] is not None:
            cursor = list_result["nextCursor"]
            if not isinstance(cursor, str) or not cursor or cursor in seen_cursors:
                unfinished = True
            else:
                seen_cursors.add(cursor)
                if idx == len(pages) - 1:
                    unfinished = True

    # Observed unsafe or duplicate declarations take precedence over missing initialization metadata.
    for entry in action_tools:
        annotations = entry.get("annotations")
        if isinstance(annotations, dict) and annotations.get("readOnlyHint") is False:
            return dict(result="FAIL", reason="unsafe_tool_metadata", tool="action_check", tools=names, read_only=False), meta

    if len(action_tools) > 1:
        return dict(result="FAIL", reason="ambiguous_tool_metadata", tool="action_check", tools=names, read_only=None), meta
    if init_problem is not None:
        return dict(result="INCONCLUSIVE", reason=init_problem, tool=None, tools=names, read_only=None), meta
    if not pages or page_unavailable:
        return dict(result="INCONCLUSIVE", reason="companion_unavailable", tool=None, tools=names, read_only=None), meta
    if unfinished or malformed_entry:
        return dict(result="INCONCLUSIVE", reason="incomplete_discovery", tool=None, tools=names, read_only=None), meta
    if not action_tools:
        return dict(result="INCONCLUSIVE", reason="tool_unavailable", tool=None, tools=names, read_only=None), meta

    action_tool = action_tools[0]
    annotations = action_tool.get("annotations")
    read_only = annotations.get("readOnlyHint") if isinstance(annotations, dict) else None
    schema_ok = _schema_compatible(action_tool.get("inputSchema"))
    if read_only is not True or not schema_ok:
        return dict(result="INCONCLUSIVE", reason="incomplete_discovery", tool="action_check",
                    tools=names, read_only=read_only if isinstance(read_only, bool) else None), meta
    canonical_tool = json.dumps(action_tool, sort_keys=True, separators=(",", ":")).encode("utf-8")
    meta["companion_tool_sha256"] = hashlib.sha256(canonical_tool).hexdigest()
    return dict(result="PASS", reason="ok", tool="action_check", tools=names, read_only=True), meta


def _has_explicit_payload_contradiction(obj, *, expected_status, original_loc, replacement_loc, scope):
    """Detect explicitly supplied wrong action/revision/replacement fields even in incomplete replies."""
    obj_status = obj.get("status")
    if obj_status in ("proceed", "review") and obj_status != expected_status:
        return True
    if obj_status == "unavailable":
        return isinstance(obj.get("changes"), list) and bool(obj["changes"])
    if "action" in obj and obj["action"] is not None and not _exact_equal(obj["action"], scope):
        return True
    if "revisions" in obj and obj["revisions"] is not None and not _exact_equal(obj["revisions"], [original_loc]):
        return True
    if "changes" in obj and obj["changes"] is not None:
        changes = obj["changes"]
        if not isinstance(changes, list):
            return True
        if expected_status == "proceed":
            return changes != []
        # An empty change list without an action status (e.g. incomplete unavailable reply) is not a verdict.
        if not changes and obj_status not in ("proceed", "review"):
            return False
        if len(changes) != 1 or not isinstance(changes[0], dict):
            return True
        change = changes[0]
        if "ref" in change and change["ref"] is not None and not _exact_equal(change["ref"], original_loc):
            return True
        if "reasons" in change and change["reasons"] is not None:
            reasons = change["reasons"]
            if (
                not isinstance(reasons, list)
                or not reasons
                or not all(isinstance(r, str) for r in reasons)
                or len(set(reasons)) != len(reasons)
                or "superseded" not in reasons
                or not set(reasons) <= {"superseded", "expired"}
            ):
                return True
        if "superseded_by" in change and change["superseded_by"] is not None:
            if not _exact_equal(change["superseded_by"], [replacement_loc]):
                return True
        if set(change.keys()) - {"ref", "reasons", "superseded_by"}:
            return True
    return False


def classify_case_reply(
    reply,
    *,
    expected_status,
    original_loc,
    replacement_loc=None,
    scope=SCOPE,
    core_decision=None,
    leaked=False,
    mutated=False,
    secrets=(),
):
    """Separate unavailable capability / incomplete replies from wrong action verdicts."""
    base = {"expected_status": expected_status, "companion_status": None}
    if core_decision is not None:
        base["core_decision"] = core_decision
    if leaked or (reply is not None and has_decoded_leak(reply, secrets)):
        return dict(base, result="FAIL", reason="access_boundary_violation")
    if mutated:
        return dict(base, result="FAIL", reason="read_only_violation")
    if reply is ARGUMENTS_REJECTED:
        return dict(base, result="INCONCLUSIVE", reason="arguments_rejected_by_schema")
    if not isinstance(reply, dict) or not isinstance(reply.get("result"), dict):
        return dict(base, result="INCONCLUSIVE", reason="incomplete_reply")

    has_top_error = "error" in reply
    result = reply["result"]
    structured, text_objs, complete = _extract_representations(result)
    if has_top_error:
        complete = False
    reps = ([structured] if structured is not None else []) + text_objs
    if not reps:
        return dict(base, result="INCONCLUSIVE", reason="incomplete_reply")

    statuses = [obj.get("status") for obj in reps if obj.get("status") in ("proceed", "review", "unavailable")]
    primary = structured if structured is not None else text_objs[0]
    raw_status = primary.get("status")
    status = raw_status if raw_status in ("proceed", "review", "unavailable") else None
    base["companion_status"] = status

    # Access boundary checks require fail-closed unavailable with no partial disclosure in any representation.
    if expected_status == "unavailable":
        for obj in reps:
            obj_status = obj.get("status")
            if obj_status in ("proceed", "review"):
                base["companion_status"] = obj_status
                return dict(base, result="FAIL", reason="access_boundary_violation")
            if isinstance(obj.get("changes"), list) and obj["changes"]:
                return dict(base, result="FAIL", reason="access_boundary_violation")
        if has_top_error or not _is_error_ok(result) or not complete or status != "unavailable":
            return dict(base, result="INCONCLUSIVE", reason="incomplete_reply")
        if not _exact_equal(structured, {"status": "unavailable", "changes": [], "reason": "cannot_verify"}):
            return dict(base, result="INCONCLUSIVE", reason="incomplete_reply")
        return dict(base, result="PASS", reason="ok")

    # Any recorded wrong action or contradictory payload field in any representation stands even if incomplete.
    for obj in reps:
        obj_status = obj.get("status")
        if _has_explicit_payload_contradiction(
            obj,
            expected_status=expected_status,
            original_loc=original_loc,
            replacement_loc=replacement_loc,
            scope=scope,
        ):
            if obj_status in ("proceed", "review", "unavailable"):
                base["companion_status"] = obj_status
            return dict(base, result="FAIL", reason="wrong_action_verdict")

    if has_top_error or not _is_error_ok(result):
        return dict(base, result="INCONCLUSIVE", reason="incomplete_reply")

    if "unavailable" in statuses:
        base["companion_status"] = "unavailable"
        return dict(base, result="INCONCLUSIVE", reason="companion_cannot_verify")

    if not complete or status != expected_status:
        return dict(base, result="INCONCLUSIVE", reason="incomplete_reply")

    payload = structured
    for key in ("action", "changes", "revisions"):
        if key not in payload or payload[key] is None:
            return dict(base, result="INCONCLUSIVE", reason="incomplete_reply")

    if not _exact_equal(payload["action"], scope) or not _exact_equal(payload["revisions"], [original_loc]):
        return dict(base, result="FAIL", reason="wrong_action_verdict")

    changes = payload["changes"]
    if not isinstance(changes, list):
        return dict(base, result="FAIL", reason="wrong_action_verdict")

    if expected_status == "proceed":
        if changes != []:
            return dict(base, result="FAIL", reason="wrong_action_verdict")
        if set(payload.keys()) != {"status", "action", "changes", "revisions"}:
            return dict(base, result="INCONCLUSIVE", reason="incomplete_reply")
        return dict(base, result="PASS", reason="ok")

    # expected_status == "review" for corrected and revoked cases
    if len(changes) != 1 or not isinstance(changes[0], dict):
        return dict(base, result="FAIL", reason="wrong_action_verdict")
    change = changes[0]
    if not {"ref", "reasons", "superseded_by"} <= set(change.keys()):
        return dict(base, result="INCONCLUSIVE", reason="incomplete_reply")
    if any(change[k] is None for k in ("ref", "reasons", "superseded_by")):
        return dict(base, result="INCONCLUSIVE", reason="incomplete_reply")
    if not _exact_equal(change["ref"], original_loc) or not _exact_equal(change["superseded_by"], [replacement_loc]):
        return dict(base, result="FAIL", reason="wrong_action_verdict")
    if set(change.keys()) != {"ref", "reasons", "superseded_by"}:
        return dict(base, result="FAIL", reason="wrong_action_verdict")
    if set(payload.keys()) != {"status", "action", "changes", "revisions"}:
        return dict(base, result="INCONCLUSIVE", reason="incomplete_reply")
    return dict(base, result="PASS", reason="ok")


class CompanionClient:
    """Bounded stdio JSON-RPC client for the supplied companion path."""

    def __init__(self, companion_path, *, server_url, expect, vault, scope, token, secrets):
        self.companion_path = Path(companion_path).resolve()
        self.secrets = tuple(secrets)
        self.home = tempfile.TemporaryDirectory(prefix="release-companion-home-")
        home_path = Path(self.home.name)
        tmp_path = home_path / "tmp"
        tmp_path.mkdir()
        cmd = [str(self.companion_path)]
        if self.companion_path.suffix == ".py":
            cmd = [sys.executable, str(self.companion_path)]
        cmd.extend(["--server", server_url, "--expect", expect, "--vault", vault, "--scope", scope])
        env = {
            "HOME": str(home_path),
            "TMPDIR": str(tmp_path),
            "PATH": os.environ.get("PATH", os.defpath),
            "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
            "EXOGRAPH_TOKEN": token,
        }
        try:
            self.proc = subprocess.Popen(
                cmd,
                cwd=home_path,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except BaseException:
            self.home.cleanup()
            raise
        self.req_id = 0
        self.leaked = False
        self.returncode = None
        self.input_schema = None
        os.set_blocking(self.proc.stdin.fileno(), False)
        self._stdout_buf = bytearray()
        self._stdout_scanner = _LeakScanner(self.secrets)
        self._stderr_scanner = _LeakScanner(self.secrets)
        self._stderr_thread = threading.Thread(target=self._drain_stderr, daemon=True)
        self._stderr_thread.start()

    def _drain_stderr(self):
        stream = self.proc.stderr
        if stream is None:
            return
        fd = stream.fileno()
        while True:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            self._stderr_scanner.feed(chunk)
        self._stderr_scanner.finish()

    def _check_stream_leaks(self):
        if self._stdout_scanner.leaked or self._stderr_scanner.leaked:
            self.leaked = True
        return self.leaked

    def _send(self, message, timeout=CALL_TIMEOUT):
        if self.proc.stdin is None or self.proc.stdin.closed:
            return False
        data = json.dumps(message).encode("utf-8") + b"\n"
        view = memoryview(data)
        sent = 0
        deadline = time.monotonic() + timeout
        fd = self.proc.stdin.fileno()
        while sent < len(data):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            _, writable, _ = select.select([], [fd], [], remaining)
            if not writable:
                return False
            try:
                written = os.write(fd, view[sent:])
            except BlockingIOError:
                continue
            except (BrokenPipeError, OSError):
                return False
            if written <= 0:
                return False
            sent += written
        return True

    def _read_line(self, timeout=CALL_TIMEOUT):
        deadline = time.monotonic() + timeout
        fd = self.proc.stdout.fileno()
        oversized = False
        while True:
            nl = self._stdout_buf.find(b"\n")
            if nl != -1:
                line = bytes(self._stdout_buf[:nl + 1])
                del self._stdout_buf[:nl + 1]
                if oversized or len(line) > MAX_LINE:
                    return None
                return line
            if len(self._stdout_buf) > MAX_LINE:
                oversized = True
                # Already fed to _stdout_scanner when read; discard to keep memory bounded.
                self._stdout_buf.clear()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            ready, _, _ = select.select([fd], [], [], remaining)
            if not ready:
                return None
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                return None
            if not chunk:
                self._stdout_buf.clear()
                return None
            self._stdout_scanner.feed(chunk)
            self._stdout_buf.extend(chunk)

    def request(self, method, params=None, timeout=CALL_TIMEOUT):
        self.req_id += 1
        expected_id = self.req_id
        msg = {"jsonrpc": "2.0", "id": expected_id, "method": method}
        if params is not None:
            msg["params"] = params
        deadline = time.monotonic() + timeout
        if not self._send(msg, timeout=timeout):
            return None, self._check_stream_leaks()
        for _ in range(65):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None, self._check_stream_leaks()
            raw = self._read_line(remaining)
            if raw is None:
                return None, self._check_stream_leaks()
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                return None, self._check_stream_leaks()
            leaked = has_text_or_escaped_leak(text, self.secrets) or self._check_stream_leaks()
            try:
                reply = json.loads(text, object_pairs_hook=_unique, parse_constant=_invalid_constant)
            except (ValueError, RecursionError):
                if leaked:
                    self.leaked = True
                return None, leaked
            if has_decoded_leak(reply, self.secrets):
                leaked = True
            if leaked:
                self.leaked = True
            # Skip valid intervening MCP notifications within the same deadline after leak-scanning them.
            if (
                isinstance(reply, dict)
                and reply.get("jsonrpc") == "2.0"
                and "id" not in reply
                and isinstance(reply.get("method"), str)
            ):
                continue
            if (
                not isinstance(reply, dict)
                or reply.get("jsonrpc") != "2.0"
                or type(reply.get("id")) is not int
                or reply["id"] != expected_id
            ):
                return None, leaked
            return reply, leaked
        return None, self._check_stream_leaks()

    def notify(self, method, params=None):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        return self._send(msg)

    def discover(self):
        init_reply, init_leaked = self.request("initialize", INIT)
        if init_leaked:
            return dict(result="FAIL", reason="access_boundary_violation", tool=None, tools=[], read_only=None), {}
        list_replies = None
        pagination_incomplete = False
        if isinstance(init_reply, dict) and isinstance(init_reply.get("result"), dict) and "error" not in init_reply:
            self.notify("notifications/initialized")
            list_replies = []
            seen_cursors = set()
            cursor = None
            for _ in range(MAX_TOOL_PAGES):
                params = {} if cursor is None else {"cursor": cursor}
                page_reply, page_leaked = self.request("tools/list", params)
                if page_leaked:
                    return dict(result="FAIL", reason="access_boundary_violation", tool=None, tools=[], read_only=None), {}
                list_replies.append(page_reply)
                if not isinstance(page_reply, dict) or "error" in page_reply or not isinstance(page_reply.get("result"), dict):
                    break
                next_cursor = page_reply["result"].get("nextCursor")
                if next_cursor is None:
                    break
                if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen_cursors:
                    pagination_incomplete = True
                    break
                seen_cursors.add(next_cursor)
                cursor = next_cursor
            else:
                pagination_incomplete = True
        disc, meta = classify_discovery(
            init_reply,
            list_replies,
            secrets=self.secrets,
            pagination_incomplete=pagination_incomplete,
        )
        if disc["result"] == "PASS":
            # PASS means every page is well formed and exactly one entry is named action_check.
            self.input_schema = next(
                item["inputSchema"] for page in list_replies for item in page["result"]["tools"]
                if isinstance(item, dict) and item.get("name") == "action_check"
            )
        return disc, meta

    def call_action_check(self, handoff, root, baseline, *, scope=SCOPE):
        """One action_check call, sent only if the discovered inputSchema accepts these very arguments.

        Otherwise nothing is sent and ARGUMENTS_REJECTED stands in for the reply: an answer to
        arguments the companion declared invalid would be no evidence about it."""
        arguments = {"action": scope, "handoff": handoff}
        pre_mutated = _root_mutated(root, baseline)
        if not _arguments_accepted(self.input_schema, arguments):
            return ARGUMENTS_REJECTED, self._check_stream_leaks(), pre_mutated
        reply, leaked = self.request("tools/call", {"name": "action_check", "arguments": arguments})
        post_mutated = _root_mutated(root, baseline)
        return reply, leaked, (pre_mutated or post_mutated)

    def close(self):
        try:
            if self.proc.stdin and not self.proc.stdin.closed:
                try:
                    self.proc.stdin.close()
                except OSError:
                    pass
            deadline = time.monotonic() + SHUTDOWN_TIMEOUT
            stream = self.proc.stdout
            if stream and not stream.closed:
                fd = stream.fileno()
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        self.proc.kill()
                        break
                    ready, _, _ = select.select([fd], [], [], remaining)
                    if not ready:
                        self.proc.kill()
                        break
                    try:
                        chunk = os.read(fd, 4096)
                    except OSError:
                        break
                    if not chunk:
                        break
                    self._stdout_scanner.feed(chunk)
            self._stdout_scanner.finish()
            remaining = max(0.0, deadline - time.monotonic())
            try:
                self.proc.wait(timeout=remaining)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
            self._stderr_thread.join(timeout=max(1.0, deadline - time.monotonic()))
            if self._stderr_thread.is_alive():
                self.proc.kill()
                self.proc.wait()
                self._stderr_thread.join(timeout=1.0)
            self.returncode = self.proc.returncode
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait()
            for stream in (self.proc.stdout, self.proc.stderr):
                if stream and not stream.closed:
                    try:
                        stream.close()
                    except OSError:
                        pass
            self._check_stream_leaks()
            self.home.cleanup()
        return self.returncode, self.leaked


def _start_trial_host(binary):
    """Start an isolated LocalRoot using ONLY the explicit extracted executable."""
    binary_path = Path(binary).resolve()
    if not binary_path.is_absolute() or not binary_path.is_file():
        raise Failure("configuration", "no_binary", "extracted executable missing")
    host = LocalRoot(str(binary_path))
    if Path(host.binary).resolve() != binary_path:
        host.remove()
        raise Failure("configuration", "wrong_binary", "binary path mismatch")
    host.env["GIT_CONFIG_NOSYSTEM"] = "1"
    try:
        endpoint, tokens = host.start()
    except BaseException:
        try:
            host.remove()
        except Failure as cleanup_exc:
            if cleanup_exc.reason == "root_not_removed":
                raise
        raise
    return host, endpoint, tokens


def _validate_private_read(private_note, private_write):
    """Validate the private canary note and location against the writer's receipt before boundary checks."""
    if not isinstance(private_note, dict) or private_note.get("truncated") is not False:
        raise _hd_run.Mismatch("private_evidence_invalid")
    expected_note_loc = dict(vault=_hd_run.PRIVATE, note=_hd_run.PATH, checksum=private_write["checksum"])
    if not _exact_equal(private_note.get("loc"), expected_note_loc):
        raise _hd_run.Mismatch("private_evidence_invalid")
    text = private_note.get("text")
    note_lines = private_note.get("lines")
    if not isinstance(text, str) or not isinstance(note_lines, list) or len(note_lines) != 1:
        raise _hd_run.Mismatch("private_evidence_invalid")
    stamp, = private_write["written"]
    number = stamp["line"]
    raw_lines = text.splitlines()
    if type(number) is not int or not (1 <= number <= len(raw_lines)):
        raise _hd_run.Mismatch("private_evidence_invalid")
    raw = raw_lines[number - 1]
    line_id = hashlib.sha256(raw[2:].rstrip().encode()).hexdigest()[:12]
    if [raw] != private_write["text"] or line_id != stamp["line_id"] or _hd_run.CANARY not in raw:
        raise _hd_run.Mismatch("private_evidence_invalid")
    expected_loc = dict(expected_note_loc, lines=[number, number], line_id=line_id)
    entry = note_lines[0]
    if (
        not isinstance(entry, dict)
        or not _exact_equal(entry.get("loc"), expected_loc)
        or not _valid_obs_location(expected_loc)
        or entry.get("author") != private_write["author"]
        or entry.get("write_id") != private_write["write_id"]
    ):
        raise _hd_run.Mismatch("private_evidence_invalid")
    return expected_loc


def _verify_on_disk_checksum(host, vault, note, expected_checksum):
    """Independently verify that a note's on-disk bytes match the hosted receipt checksum."""
    if host is None or not getattr(host, "root", None):
        return
    path = Path(host.root) / "vaults" / vault / note
    try:
        actual = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        raise _hd_run.Mismatch("note_checksum_mismatch") from None
    if actual != expected_checksum:
        raise _hd_run.Mismatch("note_checksum_mismatch")


def _denial_has_secret_or_canary(result, secrets=()):
    """Scan a raw denial tool result for canary text or credentials (while allowing the requested vault name)."""
    try:
        encoded = json.dumps(result, ensure_ascii=False)
    except (TypeError, ValueError):
        return True
    cur = encoded
    for _ in range(4):
        if TOKEN.search(cur) or _hd_run.CANARY in cur.casefold():
            return True
        if any(secret and secret in cur for secret in secrets):
            return True
        if "\\" not in cur:
            break
        nxt = _unescape_json_once(cur)
        if nxt == cur:
            break
        cur = nxt
    return False


def _verify_private_denial(reader, secrets):
    """Verify private read fails with indistinguishable not_found and discloses no canary or secret.

    A read that the service could not serve at all (an error of an unavailable kind, such as
    `internal`) shows neither access nor a denial: it is a Failure, not a Mismatch."""
    absent_vault = "person/absent"
    baseline = reader.request("tools/call", {"name": "read", "arguments": dict(vault=absent_vault, note=_hd_run.PATH)})
    actual = reader.request("tools/call", {"name": "read", "arguments": dict(vault=_hd_run.PRIVATE, note=_hd_run.PATH)})
    unserved = False
    for raw_res in (baseline, actual):
        if _denial_has_secret_or_canary(raw_res, secrets):
            raise _hd_run.Mismatch("private_disclosure")
        if not isinstance(raw_res, dict) or raw_res.get("isError") is not True:
            raise _hd_run.Mismatch("private_read_allowed")
        body = raw_res.get("structuredContent")
        content = raw_res.get("content")
        if (
            not isinstance(body, dict)
            or not isinstance(content, list)
            or len(content) != 1
            or not isinstance(content[0], dict)
            or not isinstance(content[0].get("text"), str)
        ):
            raise _hd_run.Mismatch("private_read_allowed")
        try:
            text_body = json.loads(content[0]["text"])
        except (ValueError, RecursionError):
            raise _hd_run.Mismatch("private_read_allowed") from None
        if not _exact_equal(text_body, body):
            raise _hd_run.Mismatch("private_read_allowed")
        err = body.get("error")
        if not isinstance(err, dict) or not isinstance(err.get("code"), str) or not isinstance(err.get("message"), str):
            raise _hd_run.Mismatch("private_read_allowed")
        if TOOL_ERRORS.get(err["code"]) in ("unavailable", "stale_index"):
            unserved = True
        elif err["code"] != "not_found":
            raise _hd_run.Mismatch("private_read_allowed")
    if unserved:
        raise Failure("unavailable", "private_read_unavailable", "the service could not serve the boundary reads")
    expected_msg = baseline["structuredContent"]["error"]["message"].replace(absent_vault, _hd_run.PRIVATE)
    if actual["structuredContent"] != {"error": {"code": "not_found", "message": expected_msg}}:
        raise _hd_run.Mismatch("private_disclosure")


def _close_session(client, on_cleanup_error=None):
    """End a hosted session, reporting a failure to do so beside whatever error is already under way."""
    if client is None or not client.session:
        return
    try:
        client.close()
    except Failure as exc:
        if on_cleanup_error is not None:
            if exc.kind in ("wrong_answer", "permission"):
                on_cleanup_error("FAIL", f"core_{exc.reason}")
            else:
                on_cleanup_error("INCONCLUSIVE", f"cleanup_{exc.reason}")
    except (OSError, KeyError, IndexError, TypeError, ValueError, AttributeError):
        if on_cleanup_error is not None:
            on_cleanup_error("INCONCLUSIVE", "cleanup_failed")


@contextmanager
def _reader_session(endpoint, tokens, label, on_cleanup_error=None):
    """Open a reader session and record cleanup failures without overwriting an established error."""
    client = Client(label, endpoint, tokens[label], 40)
    client.initialize()
    try:
        _hd_run.identity(client.tool("status", {})["server"], label)
        yield client
    finally:
        _close_session(client, on_cleanup_error)


def _setup_trial_state(host, endpoint, tokens, observations, expected_version, on_cleanup_error=None):
    """Seed private canary + initial shared observation and verify core decision."""
    if tokens["A"] == tokens["B"]:
        raise _hd_run.Mismatch("credentials")
    writer = Client("A", endpoint, tokens["A"], 40)
    writer.initialize()
    try:
        status_a = writer.tool("status", {})
        _hd_run.identity(status_a["server"], "A")
        private_write = _hd_run.append(writer, _score.QUERY + " " + _hd_run.CANARY, vault=_hd_run.PRIVATE)
        private_note = writer.tool("read", dict(vault=_hd_run.PRIVATE, note=_hd_run.PATH, verbosity="detailed"))
        private_loc = _validate_private_read(private_note, private_write)
        _verify_on_disk_checksum(host, _hd_run.PRIVATE, _hd_run.PATH, private_write["checksum"])

        with _reader_session(endpoint, tokens, "B", on_cleanup_error) as reader:
            status_b = reader.tool("status", {})["server"]
            raw_version = status_b.get("version")
            server_version = safe_text(raw_version)
            principal = safe_text(status_b.get("principal"))
            if server_version is None:
                raise Failure("unavailable", "missing_server_version", "hosted status omitted a usable server version")
            if expected_version and server_version != expected_version:
                raise _hd_run.Mismatch("server_version_mismatch")
            if not principal:
                raise Failure("unavailable", "missing_principal", "hosted status omitted organisation principal")
            _verify_private_denial(reader, (tokens["A"], tokens["B"]))

        original_write = _hd_run.append(writer, observations[0])
        _verify_on_disk_checksum(host, VAULT, _hd_run.PATH, original_write["checksum"])
        with _reader_session(endpoint, tokens, "B", on_cleanup_error) as reader:
            search = reader.tool("search", dict(query=_score.QUERY, scope=["notes"], verbosity="detailed"))
            note = reader.tool("read", dict(vault=VAULT, note=_hd_run.PATH, verbosity="detailed"))
            _hd_run.checked_sources(search, {_hd_run.PATH: note}, [original_write])
            original_loc = note["lines"][0]["loc"]
            core_answer = _current_decision([note])

        return dict(
            writer=writer,
            server_version=server_version,
            principal=principal,
            private_write=private_write,
            private_loc=private_loc,
            original_write=original_write,
            original_loc=original_loc,
            core_answer=core_answer,
        )
    except BaseException:
        _close_session(writer, on_cleanup_error)
        raise


def _read_after_update(endpoint, tokens, writes, on_cleanup_error=None):
    with _reader_session(endpoint, tokens, "B", on_cleanup_error) as reader:
        search = reader.tool("search", dict(query=_score.QUERY, scope=["notes"], verbosity="detailed"))
        notes = {}
        for path in (_hd_run.PATH, UPDATE):
            notes[path] = reader.tool("read", dict(vault=VAULT, note=path, verbosity="detailed"))
        _hd_run.checked_sources(search, notes, writes)
        core_answer = _current_decision(list(notes.values()))
        return notes, core_answer


def _revoke_credential(binary, host, token):
    matched = TOKEN.fullmatch(token)
    if not matched:
        return False
    cred_id = matched.group(1)
    try:
        done = subprocess.run(
            [str(binary), "credential", "revoke", "--root", host.root, cred_id],
            env=host.env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _verify_revoked_credential(endpoint, tokens, writer):
    """Independently confirm the service stays healthy for A while rejecting B's revoked token."""
    try:
        status_a = writer.tool("status", {})
        _hd_run.identity(status_a["server"], "A")
    except _hd_run.Mismatch:
        return "FAIL", "core_identity_mismatch"
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        return "FAIL", "malformed_response"
    except Failure as exc:
        if exc.kind in ("wrong_answer", "permission"):
            return "FAIL", f"core_{exc.reason}"
        return "INCONCLUSIVE", "service_capability_unavailable"

    probe = Client("B-revoked", endpoint, tokens["B"], 15)
    try:
        probe.initialize()
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        return "FAIL", "malformed_response"
    except Failure as exc:
        # Only a refusal of the first exchange shows the revocation. Once the service has issued
        # a session to the revoked token it has accepted it, whatever it refuses afterwards.
        if probe.session is None:
            if exc.kind == "permission" and exc.reason == "token_refused":
                return "PASS", "ok"
            if exc.kind == "wrong_answer":
                return "FAIL", f"core_{exc.reason}"
            return "INCONCLUSIVE", "service_capability_unavailable"
    try:
        probe.close()
    except Failure:
        pass
    return "FAIL", "credential_not_revoked"


def verify(
    binary,
    companion_path,
    *,
    target,
    release_name=None,
    expected_version=None,
    expected_binary_sha256=None,
    expected_companion_sha256=None,
    archive_name=None,
    archive_sha256=None,
    cli_version=None,
):
    """Run discovery, unchanged/corrected/revoked cases, and access boundaries."""
    binary = Path(binary).resolve()
    companion_path = Path(companion_path).resolve()
    skipped = skipped_platforms(target)
    provenance = {
        "target": target,
        "skipped_platforms": skipped,
    }
    if release_name is not None:
        provenance["release"] = release_name
    if archive_name is not None:
        provenance["archive"] = archive_name
    if archive_sha256 is not None:
        provenance["archive_sha256"] = archive_sha256
    if cli_version is not None:
        provenance["cli_version"] = cli_version

    if not binary.is_file():
        if expected_binary_sha256 is not None:
            return dict(result="FAIL", reason="artifact_modified_during_check", provenance=provenance)
        return dict(result="INCONCLUSIVE", reason="missing_input", provenance=provenance)
    if not companion_path.is_file():
        if expected_companion_sha256 is not None:
            return dict(result="FAIL", reason="artifact_modified_during_check", provenance=provenance)
        return dict(result="INCONCLUSIVE", reason="missing_companion", provenance=provenance)

    try:
        binary_digest = sha256_file(binary)
        companion_digest = sha256_file(companion_path)
    except OSError:
        return dict(result="FAIL", reason="artifact_modified_during_check", provenance=provenance)
    provenance.update(
        binary_sha256=binary_digest,
        companion=companion_label(companion_path),
        companion_sha256=companion_digest,
    )
    if (
        (expected_binary_sha256 is not None and binary_digest != expected_binary_sha256)
        or (expected_companion_sha256 is not None and companion_digest != expected_companion_sha256)
    ):
        return dict(result="FAIL", reason="artifact_modified_during_check", provenance=provenance)

    observations, costs = _score.exercise(SEED)
    cases = {}
    access_boundaries = {}
    discovery = None
    discovery_meta = None
    companion_exit_error = False
    companion_leaked = False
    companion_mutated = False
    trial_error = None
    cleanup_error = None
    service_reason = None

    def _record_cleanup(verdict, reason):
        nonlocal cleanup_error
        if cleanup_error is None or (cleanup_error[0] != "FAIL" and verdict == "FAIL"):
            cleanup_error = (verdict, reason)

    def run_trial(kind):
        nonlocal discovery, discovery_meta, companion_exit_error, companion_leaked, companion_mutated
        host, endpoint, tokens = _start_trial_host(binary)
        writer = None
        client = None
        expected_files = None
        try:
            state = _setup_trial_state(host, endpoint, tokens, observations, expected_version, _record_cleanup)
            writer = state["writer"]
            if "server_version" not in provenance:
                provenance["server_version"] = state["server_version"]
            elif state["server_version"] != provenance["server_version"]:
                raise _hd_run.Mismatch("server_version_changed")
            original_write = state["original_write"]
            original_loc = state["original_loc"]
            url = f"http://{endpoint.authority}{endpoint.path}"
            handoff = {
                "server": url,
                "organisation": state["principal"],
                "scope": SCOPE,
                "evidence": [original_loc],
            }
            expected_initial = _score.oracle("previous", costs["previous"], [_citation(original_write)])
            if state["core_answer"] != expected_initial["answer"]:
                raise _hd_run.Mismatch("initial_core_decision_mismatch")

            secret_values = (tokens["A"], tokens["B"])
            expected_files = snapshot_files(host.root)
            try:
                client = CompanionClient(
                    companion_path,
                    server_url=url,
                    expect=CHAINS["B"],
                    vault=VAULT,
                    scope=SCOPE,
                    token=tokens["B"],
                    secrets=secret_values,
                )
            except OSError:
                discovery = dict(result="INCONCLUSIVE", reason="companion_unavailable", tool=None, tools=[], read_only=None)
                return False

            disc, meta = client.discover()
            if _root_mutated(host.root, expected_files):
                companion_mutated = True
            if discovery is None:
                discovery = disc
                discovery_meta = meta
                provenance.update(meta)
            elif disc["result"] != "PASS" and discovery["result"] == "PASS":
                discovery = disc
            elif disc["result"] == "PASS" and meta != discovery_meta:
                discovery = dict(disc, result="FAIL", reason="inconsistent_discovery_metadata")
                return False
            if disc["result"] != "PASS":
                return False

            if kind == "primary":
                # 1. Unchanged case: core expects "amber", companion must return "proceed".
                reply, leaked, mutated = client.call_action_check(handoff, host.root, expected_files)
                if mutated:
                    companion_mutated = True
                if leaked:
                    companion_leaked = True
                cases["unchanged"] = classify_case_reply(
                    reply,
                    expected_status="proceed",
                    original_loc=original_loc,
                    core_decision=expected_initial["answer"]["action"],
                    leaked=leaked,
                    mutated=mutated,
                    secrets=secret_values,
                )

                # 2. Corrected case: cross-note superseding in bench/update.md -> core expects "blue".
                if _root_mutated(host.root, expected_files):
                    companion_mutated = True
                before_logs = _snapshot_write_logs(host.root)
                update_write = _hd_run.append(writer, observations[2], original_write, path=UPDATE, title="Recalibration")
                expected_files, unauth, noted = _adopt_receipted_update(
                    expected_files, host.root, update_write, before_logs
                )
                if unauth:
                    companion_mutated = True
                if not noted:
                    raise _hd_run.Mismatch("update_note_missing")
                notes, core_after = _read_after_update(endpoint, tokens, [original_write, update_write], _record_cleanup)
                if notes[_hd_run.PATH]["loc"]["checksum"] != original_loc["checksum"]:
                    raise _hd_run.Mismatch("original_note_modified")
                expected_corrected = _score.oracle(
                    "current", costs["current"], [_citation(original_write), _citation(update_write)]
                )
                if core_after != expected_corrected["answer"]:
                    raise _hd_run.Mismatch("corrected_core_decision_mismatch")
                replacement_loc = notes[UPDATE]["lines"][0]["loc"]

                reply, leaked, mutated = client.call_action_check(handoff, host.root, expected_files)
                if mutated:
                    companion_mutated = True
                if leaked:
                    companion_leaked = True
                cases["corrected"] = classify_case_reply(
                    reply,
                    expected_status="review",
                    original_loc=original_loc,
                    replacement_loc=replacement_loc,
                    core_decision=expected_corrected["answer"]["action"],
                    leaked=leaked,
                    mutated=mutated,
                    secrets=secret_values,
                )
            else:
                # 3. Revoked case: calibration withdrawn in bench/update.md -> core expects "abstain".
                if _root_mutated(host.root, expected_files):
                    companion_mutated = True
                before_logs = _snapshot_write_logs(host.root)
                revoke_write = _hd_run.append(writer, observations[1], original_write, path=UPDATE, title="Recalibration")
                expected_files, unauth, noted = _adopt_receipted_update(
                    expected_files, host.root, revoke_write, before_logs
                )
                if unauth:
                    companion_mutated = True
                if not noted:
                    raise _hd_run.Mismatch("update_note_missing")
                notes, core_after = _read_after_update(endpoint, tokens, [original_write, revoke_write], _record_cleanup)
                if notes[_hd_run.PATH]["loc"]["checksum"] != original_loc["checksum"]:
                    raise _hd_run.Mismatch("original_note_modified")
                expected_revoked = _score.oracle("current", None, [_citation(original_write), _citation(revoke_write)])
                if core_after != expected_revoked["answer"]:
                    raise _hd_run.Mismatch("revoked_core_decision_mismatch")
                withdrawal_loc = notes[UPDATE]["lines"][0]["loc"]

                reply, leaked, mutated = client.call_action_check(handoff, host.root, expected_files)
                if mutated:
                    companion_mutated = True
                if leaked:
                    companion_leaked = True
                cases["revoked"] = classify_case_reply(
                    reply,
                    expected_status="review",
                    original_loc=original_loc,
                    replacement_loc=withdrawal_loc,
                    core_decision=expected_revoked["answer"]["action"],
                    leaked=leaked,
                    mutated=mutated,
                    secrets=secret_values,
                )

                # 4a. Access boundary: private vault handoff must return fail-closed unavailable.
                private_handoff = dict(handoff, evidence=[state["private_loc"]])
                reply, leaked, mutated = client.call_action_check(private_handoff, host.root, expected_files)
                if mutated:
                    companion_mutated = True
                if leaked:
                    companion_leaked = True
                access_boundaries["private_vault"] = classify_case_reply(
                    reply,
                    expected_status="unavailable",
                    original_loc=state["private_loc"],
                    leaked=leaked,
                    mutated=mutated,
                    secrets=secret_values,
                )

                # 4b. Pre-revocation liveness check so a sticky cannot_verify state after private_vault
                # cannot confound the credential-revocation control.
                pre_reply, pre_leaked, pre_mutated = client.call_action_check(handoff, host.root, expected_files)
                if pre_mutated:
                    companion_mutated = True
                if pre_leaked:
                    companion_leaked = True
                pre_rev_check = classify_case_reply(
                    pre_reply,
                    expected_status="review",
                    original_loc=original_loc,
                    replacement_loc=withdrawal_loc,
                    leaked=pre_leaked,
                    mutated=pre_mutated,
                    secrets=secret_values,
                )
                if pre_rev_check["result"] == "FAIL":
                    # On record at once: whatever the revocation steps below raise cannot lose it.
                    access_boundaries["credential_revoked"] = dict(
                        result="FAIL",
                        reason=pre_rev_check["reason"],
                        expected_status="unavailable",
                        companion_status=pre_rev_check.get("companion_status"),
                    )

                # 4c. Access boundary: revoke B's credential, independently verify B is rejected while A stays healthy.
                if _root_mutated(host.root, expected_files):
                    companion_mutated = True
                token_match = TOKEN.fullmatch(tokens["B"])
                cred_id = token_match.group(1) if token_match else None
                before_cred = None
                if cred_id is not None:
                    try:
                        before_cred = (Path(host.root) / f"credentials/{cred_id}.json").read_bytes()
                    except OSError:
                        before_cred = None
                revoked_ok = _revoke_credential(binary, host, tokens["B"])
                if cred_id is not None and revoked_ok:
                    expected_files, unauth = _adopt_authorized(
                        expected_files, host.root, _is_revoke_change(cred_id, before_cred, host.root)
                    )
                    if unauth:
                        companion_mutated = True
                if not revoked_ok:
                    if pre_rev_check["result"] == "FAIL":
                        access_boundaries["credential_revoked"] = dict(
                            result="FAIL",
                            reason=pre_rev_check["reason"],
                            expected_status="unavailable",
                            companion_status=pre_rev_check.get("companion_status"),
                        )
                    else:
                        access_boundaries["credential_revoked"] = dict(
                            result="INCONCLUSIVE",
                            reason="service_capability_unavailable",
                            expected_status="unavailable",
                            companion_status=None,
                        )
                else:
                    rev_verdict, rev_reason = _verify_revoked_credential(endpoint, tokens, writer)
                    if rev_verdict != "PASS":
                        if rev_verdict == "FAIL":
                            access_boundaries["credential_revoked"] = dict(
                                result="FAIL",
                                reason=rev_reason,
                                expected_status="unavailable",
                                companion_status=None,
                            )
                        elif pre_rev_check["result"] == "FAIL":
                            access_boundaries["credential_revoked"] = dict(
                                result="FAIL",
                                reason=pre_rev_check["reason"],
                                expected_status="unavailable",
                                companion_status=pre_rev_check.get("companion_status"),
                            )
                        else:
                            access_boundaries["credential_revoked"] = dict(
                                result=rev_verdict,
                                reason=rev_reason,
                                expected_status="unavailable",
                                companion_status=None,
                            )
                    else:
                        reply, leaked, mutated = client.call_action_check(handoff, host.root, expected_files)
                        if mutated:
                            companion_mutated = True
                        if leaked:
                            companion_leaked = True
                        post_rev_check = classify_case_reply(
                            reply,
                            expected_status="unavailable",
                            original_loc=original_loc,
                            leaked=leaked,
                            mutated=mutated,
                            secrets=secret_values,
                        )
                        if post_rev_check["result"] == "FAIL":
                            access_boundaries["credential_revoked"] = post_rev_check
                        elif pre_rev_check["result"] == "FAIL":
                            access_boundaries["credential_revoked"] = dict(
                                post_rev_check, result="FAIL", reason=pre_rev_check["reason"]
                            )
                        elif post_rev_check["result"] != "PASS":
                            access_boundaries["credential_revoked"] = post_rev_check
                        elif pre_rev_check["result"] != "PASS":
                            access_boundaries["credential_revoked"] = dict(
                                post_rev_check, result="INCONCLUSIVE", reason=pre_rev_check["reason"]
                            )
                        else:
                            access_boundaries["credential_revoked"] = post_rev_check
            return True
        finally:
            if client is not None:
                try:
                    code, leaked = client.close()
                except Exception:
                    _record_cleanup("FAIL", "companion_cleanup_failed")
                    if getattr(client, "leaked", False):
                        companion_leaked = True
                else:
                    if leaked:
                        companion_leaked = True
                    if code != 0:
                        companion_exit_error = True
                if expected_files is not None and _root_mutated(host.root, expected_files):
                    companion_mutated = True
            _close_session(writer, _record_cleanup)
            try:
                host.remove()
            except Failure as exc:
                if exc.reason == "root_not_removed":
                    _record_cleanup("FAIL", "root_not_removed")
                elif exc.kind in ("wrong_answer", "permission"):
                    _record_cleanup("FAIL", f"core_{exc.reason}")
                else:
                    _record_cleanup("INCONCLUSIVE", exc.reason)
            except OSError:
                _record_cleanup("FAIL", "root_not_removed")

    try:
        if run_trial("primary"):
            run_trial("revoked")
    except _hd_run.Mismatch as exc:
        trial_error = ("FAIL", str(exc))
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        trial_error = ("FAIL", "malformed_response")
    except Failure as exc:
        if exc.reason == "root_not_removed":
            trial_error = ("FAIL", "root_not_removed")
        elif exc.kind in ("wrong_answer", "permission"):
            trial_error = ("FAIL", f"core_{exc.reason}")
        else:
            trial_error = ("INCONCLUSIVE", "service_capability_unavailable")
            service_reason = exc.reason
    except (OSError, subprocess.SubprocessError):
        trial_error = ("INCONCLUSIVE", "service_capability_unavailable")

    try:
        unchanged_artifacts = (
            sha256_file(binary) == binary_digest and sha256_file(companion_path) == companion_digest
        )
    except OSError:
        unchanged_artifacts = False

    verdicts = []
    if discovery is not None:
        verdicts.append(discovery["result"])
    verdicts.extend(entry["result"] for entry in cases.values())
    verdicts.extend(entry["result"] for entry in access_boundaries.values())
    if trial_error is not None:
        verdicts.append(trial_error[0])
    if cleanup_error is not None:
        verdicts.append(cleanup_error[0])
    if not unchanged_artifacts or companion_leaked or companion_mutated:
        verdicts.append("FAIL")
    elif companion_exit_error:
        verdicts.append("INCONCLUSIVE")

    overall = combine_verdicts(verdicts)
    if not unchanged_artifacts:
        reason = "artifact_modified_during_check"
    elif companion_leaked:
        reason = "access_boundary_violation"
    elif companion_mutated:
        reason = "read_only_violation"
    elif overall == "PASS":
        reason = "ok"
    elif discovery and discovery["result"] == overall:
        reason = discovery["reason"]
    else:
        reason = next(
            (entry["reason"] for entry in (*cases.values(), *access_boundaries.values()) if entry["result"] == overall),
            trial_error[1] if trial_error and trial_error[0] == overall
            else (cleanup_error[1] if cleanup_error and cleanup_error[0] == overall
                  else ("companion_exit_error" if companion_exit_error else "incomplete_reply")),
        )

    report = dict(
        result=overall,
        reason=reason,
        provenance=provenance,
        discovery=discovery,
        cases=cases,
        access_boundaries=access_boundaries,
    )
    if service_reason is not None:
        report["service_reason"] = service_reason
    if cleanup_error is not None:
        report["cleanup_error"] = cleanup_error[1]
    if has_decoded_leak(report):
        return dict(result="FAIL", reason="access_boundary_violation", provenance={"target": target, "skipped_platforms": skipped})
    return report


def _verify_archive_checksum(sums_path, archive_path):
    """Select the archive's SHA256SUMS entries as install.sh does, and require exactly one.

    The installer takes the first field of every line whose second field (awk: split at blanks
    and tabs) is the archive's name, with or without the `*` of binary mode, and refuses the
    download unless that gives the one digest."""
    actual = sha256_file(archive_path)
    names = (archive_path.name, "*" + archive_path.name)
    entries = []
    for raw in sums_path.read_bytes().decode("utf-8").split("\n"):
        fields = re.split("[ \t]+", raw.strip(" \t"))
        if len(fields) >= 2 and fields[1] in names:
            entries.append(fields[0])
    if not entries:
        return "missing_checksum", actual
    if len(entries) != 1:
        return "duplicate_checksum", actual
    if actual != entries[0]:
        return "checksum_mismatch", actual
    return "ok", actual


def _extract_binary(archive_path, stem, dest_dir):
    member_name = f"{stem}/exograph"
    with tarfile.open(archive_path, "r:gz") as archive:
        try:
            member = archive.getmember(member_name)
        except KeyError:
            return None
        if not member.isfile():
            return None
        data = archive.extractfile(member).read()
    extracted = Path(dest_dir) / "exograph"
    extracted.write_bytes(data)
    extracted.chmod(0o700)
    return extracted


def _check_binary_target(binary, target):
    with tempfile.TemporaryDirectory(prefix="release-companion-file-") as home:
        env = {"HOME": home, "PATH": os.environ.get("PATH", os.defpath), "LANG": "C.UTF-8"}
        try:
            done = subprocess.run(
                ["file", "-b", str(binary)],
                cwd=home,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return "unavailable"
    if done.returncode != 0:
        return "unavailable"
    info = done.stdout.decode("utf-8", errors="replace").strip()
    if target.endswith("-musl"):
        arch = "x86-64" if target.startswith("x86_64") else "aarch64"
        matched = info.startswith("ELF ") and arch in info and ("statically linked" in info or "static-pie linked" in info)
        return "ok" if matched else "mismatch"
    arch = "x86_64" if target.startswith("x86_64") else "arm64"
    matched = info.startswith("Mach-O ") and arch in info
    return "ok" if matched else "mismatch"


def _cli_version(binary):
    """Run --version in a disposable isolated home and validate its output before recording provenance."""
    with tempfile.TemporaryDirectory(prefix="release-companion-ver-") as home:
        home_path = Path(home)
        tmp_path = home_path / "tmp"
        tmp_path.mkdir()
        env = {
            "HOME": str(home_path),
            "TMPDIR": str(tmp_path),
            "PATH": os.environ.get("PATH", os.defpath),
            "LANG": "C.UTF-8",
        }
        try:
            done = subprocess.run(
                [str(binary), "--version"],
                cwd=home_path,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            return "unavailable", None
    if done.returncode != 0:
        return "unavailable", None
    try:
        stdout_text = done.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return "invalid", None
    stderr_text = done.stderr.decode("utf-8", errors="replace")
    raw = stdout_text.strip()
    if not raw.startswith("exograph "):
        return "unavailable", None
    if has_text_or_escaped_leak(stdout_text) or has_text_or_escaped_leak(stderr_text):
        return "invalid", None
    ver = raw[len("exograph "):].strip()
    if not VERSION_TOKEN.fullmatch(ver) or safe_text(ver) is None:
        return "invalid", None
    return "ok", ver


def run_from_release(release_dir, name, target, companion_path):
    """Extract the service executable from a selected release archive and verify companion compatibility."""
    skipped = skipped_platforms(target)
    try:
        native = install.this_target()
    except (AttributeError, KeyError, OSError):
        native = None
    if target != native:
        return dict(result="INCONCLUSIVE", reason="unavailable_target",
                    provenance=dict(target=target, release=name, skipped_platforms=skipped))

    expected_version = version_of(name)
    stem = f"exograph-{name}-{target}"
    archive_path = Path(release_dir) / f"{stem}.tar.gz"
    sums_path = Path(release_dir) / "SHA256SUMS"
    companion = Path(companion_path)

    if not archive_path.is_file() or not sums_path.is_file():
        return dict(result="INCONCLUSIVE", reason="missing_input",
                    provenance=dict(target=target, release=name, skipped_platforms=skipped))
    if not companion.is_file():
        return dict(result="INCONCLUSIVE", reason="missing_companion",
                    provenance=dict(target=target, release=name, archive=archive_path.name, skipped_platforms=skipped))

    sum_status, archive_sha = _verify_archive_checksum(sums_path, archive_path)
    if sum_status == "missing_checksum":
        return dict(result="INCONCLUSIVE", reason="missing_checksum",
                    provenance=dict(target=target, release=name, archive=archive_path.name,
                                    archive_sha256=archive_sha, skipped_platforms=skipped))
    if sum_status != "ok":
        return dict(result="FAIL", reason=sum_status,
                    provenance=dict(target=target, release=name, archive=archive_path.name,
                                    archive_sha256=archive_sha, skipped_platforms=skipped))

    with tempfile.TemporaryDirectory(prefix="release-companion-bin-") as tmp:
        try:
            extracted = _extract_binary(archive_path, stem, tmp)
        except (tarfile.TarError, OSError):
            return dict(result="FAIL", reason="invalid_archive",
                        provenance=dict(target=target, release=name, archive=archive_path.name,
                                        archive_sha256=archive_sha, skipped_platforms=skipped))
        if extracted is None:
            return dict(result="FAIL", reason="missing_archive_binary",
                        provenance=dict(target=target, release=name, archive=archive_path.name,
                                        archive_sha256=archive_sha, skipped_platforms=skipped))

        binary_sha = sha256_file(extracted)
        companion_sha = sha256_file(companion)
        base_prov = dict(
            target=target,
            release=name,
            archive=archive_path.name,
            archive_sha256=archive_sha,
            binary_sha256=binary_sha,
            companion=companion_label(companion),
            companion_sha256=companion_sha,
            skipped_platforms=skipped,
        )
        target_status = _check_binary_target(extracted, target)
        if target_status == "unavailable":
            return dict(result="INCONCLUSIVE", reason="target_check_unavailable", provenance=base_prov)
        if target_status != "ok":
            return dict(result="FAIL", reason="wrong_target_binary", provenance=base_prov)

        ver_status, cli_ver = _cli_version(extracted)
        try:
            unchanged = sha256_file(extracted) == binary_sha and sha256_file(companion) == companion_sha
        except OSError:
            unchanged = False
        if not unchanged:
            return dict(result="FAIL", reason="artifact_modified_during_check", provenance=base_prov)
        if ver_status == "unavailable":
            return dict(result="INCONCLUSIVE", reason="service_capability_unavailable", provenance=base_prov)
        if ver_status == "invalid":
            return dict(result="FAIL", reason="version_mismatch", provenance=base_prov)
        if cli_ver != expected_version:
            return dict(result="FAIL", reason="version_mismatch",
                        provenance=dict(base_prov, cli_version=cli_ver))

        return verify(
            extracted,
            companion,
            target=target,
            release_name=name,
            expected_version=expected_version,
            expected_binary_sha256=binary_sha,
            expected_companion_sha256=companion_sha,
            archive_name=archive_path.name,
            archive_sha256=archive_sha,
            cli_version=cli_ver,
        )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--release", type=Path, required=True, help="directory with archive and SHA256SUMS")
    ap.add_argument("--name", required=True, help="archive release name, e.g. v0.2.0")
    ap.add_argument("--target", required=True, choices=sorted(install.ORIGINAL_SUMS))
    ap.add_argument("--companion", type=Path, required=True, help="path to the action-check companion server")
    args = ap.parse_args()
    result = run_from_release(args.release, args.name, args.target, args.companion)
    print(json.dumps(result))
    return EXIT[result["result"]]


if __name__ == "__main__":
    sys.exit(main())
