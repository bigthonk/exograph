#!/usr/bin/env python3
"""Serve one read-only MCP tool over stdio to suggest the next missing Kestrel fact."""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import followup_suggest as engine  # noqa: E402

MAX_FRAME = 64 * 1024

LOCATION_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["vault", "note", "lines"],
    "properties": {
        "vault": {
            "type": "string",
            "pattern": r"^(org|(team|person|agent)/[a-z0-9][a-z0-9-]*)$",
            "description": "Exact vault ID, e.g. org.",
        },
        "note": {
            "type": "string",
            "minLength": 1,
            "maxLength": engine.MAX_NOTE_PATH_BYTES,
            "description": "Vault-relative Markdown path ending in .md (1-256 UTF-8 bytes, single line).",
        },
        "lines": {
            "type": "array",
            "minItems": 2,
            "maxItems": 2,
            "items": {
                "type": "integer",
                "minimum": 1,
                "maximum": engine.MAX_LINE_NUMBER,
            },
            "description": "Single 1-based observation line span [n, n].",
        },
        "line_id": {
            "type": "string",
            "pattern": r"^[0-9a-f]{12}$",
            "description": "Optional 12-hex line ID from search/read for staleness verification.",
        },
        "checksum": {
            "type": "string",
            "pattern": r"^sha256:[0-9a-f]{64}$",
            "description": "Optional note checksum from search/read for staleness verification.",
        },
    },
}

TOOL = {
    "name": "suggest_followup",
    "description": (
        "Suggest at most one deterministic missing Kestrel prerequisite (Dispatch or Safety) "
        "whose answer could change the crossing choice, or report no useful question when "
        "settled. Read-only: never answers the decision, writes memory, runs a language model, "
        "or assigns an experiment. Rechecks access live and omits unavailable alternatives."
    ),
    "annotations": {
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "choice": {
                "type": "string",
                "minLength": 1,
                "maxLength": engine.MAX_CHOICE_BYTES,
                "description": (
                    "Optional decision question label (1-512 UTF-8 bytes, single line; "
                    "defaults to the Kestrel crossing choice)."
                ),
            },
            "query": {
                "type": "string",
                "minLength": 1,
                "maxLength": engine.MAX_QUERY_BYTES,
                "description": (
                    "Search words for read-only Exograph note retrieval (1-256 UTF-8 bytes, "
                    "single line). Mutually exclusive with evidence."
                ),
            },
            "vault": {
                "type": "string",
                "pattern": r"^(org|(team|person|agent)/[a-z0-9][a-z0-9-]*)$",
                "description": "Optional exact vault filter (allowed only with query).",
            },
            "evidence": {
                "type": "array",
                "minItems": 1,
                "maxItems": engine.MAX_EVIDENCE,
                "items": LOCATION_SCHEMA,
                "description": "Explicit note-line locations from search/read to recheck and evaluate. Mutually exclusive with query.",
            },
        },
        "oneOf": [
            {"required": ["query"], "not": {"required": ["evidence"]}},
            {
                "required": ["evidence"],
                "not": {"anyOf": [{"required": ["query"]}, {"required": ["vault"]}]},
            },
        ],
    },
}


def error(code, message):
    return {"error": {"code": code, "message": message}}


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON field")
    return obj


def reject_constant(value):
    raise ValueError(f"invalid JSON constant: {value}")


def dispatch(method, params, phase, launch):
    if not isinstance(params, dict):
        return error(-32602, "Expected an object")
    if method == "initialize":
        if phase != "new":
            return error(-32600, "Already initialized")
        version = params.get("protocolVersion")
        info = params.get("clientInfo")
        if (not isinstance(version, str) or not version
                or not isinstance(params.get("capabilities"), dict)
                or not isinstance(info, dict)
                or not all(isinstance(info.get(k), str) for k in ("name", "version"))):
            return error(-32602, "Expected protocolVersion, capabilities and clientInfo")
        return {
            "result": {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "followup-mcp", "version": "1"},
            }
        }
    if method == "ping":
        return {"result": {}}
    if phase != "ready":
        return error(-32002, "Initialize first")
    if method == "tools/list":
        return {"result": {"tools": [TOOL]}}
    if method != "tools/call":
        return error(-32601, "Method not found")
    if (params.get("name") != TOOL["name"]
            or params.keys() - {"name", "arguments", "_meta"}
            or not engine.validate_args(params.get("arguments"))):
        return error(
            -32602,
            "Expected suggest_followup with either query (and optional vault) or evidence, plus optional choice",
        )
    answer = engine.suggest(launch, params["arguments"])
    return {
        "result": {
            "structuredContent": answer,
            "content": [{"type": "text", "text": json.dumps(answer)}],
        }
    }


def serve(launch):
    phase = "new"
    stream = sys.stdin.buffer
    out = sys.stdout.buffer
    while line := stream.readline(MAX_FRAME + 1):
        reply = {"jsonrpc": "2.0", "id": None}
        try:
            if len(line) > MAX_FRAME:
                while line and not line.endswith(b"\n"):
                    line = stream.readline(MAX_FRAME + 1)
                raise ValueError("oversize frame")
            request = json.loads(
                line.decode("utf-8"),
                object_pairs_hook=unique_fields,
                parse_constant=reject_constant,
            )
        except (ValueError, UnicodeDecodeError, RecursionError):
            reply.update(error(-32700, "Parse error"))
        else:
            if (not isinstance(request, dict)
                    or request.get("jsonrpc") != "2.0"
                    or not isinstance(request.get("method"), str)
                    or type(request.get("id", 0)) not in (str, int)):
                reply.update(error(-32600, "Invalid request"))
            elif "id" not in request:
                if (phase == "starting"
                        and request["method"] == "notifications/initialized"
                        and isinstance(request.get("params", {}), dict)):
                    phase = "ready"
                continue
            else:
                reply["id"] = request["id"]
                try:
                    response = dispatch(
                        request["method"],
                        request.get("params", {}),
                        phase,
                        launch,
                    )
                except Exception:
                    response = error(-32603, "Internal error")
                reply.update(response)
                if request["method"] == "initialize" and "result" in reply:
                    phase = "starting"
        out.write(json.dumps(reply).encode("utf-8") + b"\n")
        out.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="chain", action="append", default=[])
    args = parser.parse_args()
    if not all(
        isinstance(value, str) and value and value.strip() == value and "\0" not in value
        for value in (args.binary, args.root, args.actor, *args.chain)
    ):
        parser.error("binary, root and identities must be nonempty without surrounding whitespace")
    who = ["--as", args.actor]
    for identity in args.chain:
        who.extend(["--for", identity])
    serve((args.binary, args.root, who))


if __name__ == "__main__":
    main()
