"""Offer one read-only pre-action check over MCP stdio for a hosted receiver."""

import json
import os
import sys

import action_check
import hosted_check

TEXT = {"type": "string", "minLength": 1}
LOCATION = {
    "vault": TEXT, "note": TEXT,
    "checksum": {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"},
    "lines": {"type": "array", "minItems": 2, "maxItems": 2,
              "description": "One observation line, with the same number twice, e.g. [4, 4].",
              "items": {"type": "integer", "minimum": 1}},
    "line_id": {"type": "string", "pattern": "^[0-9a-f]{12}$"},
}
HANDOFF = {
    "type": "object", "additionalProperties": False,
    "required": ["server", "organisation", "scope", "evidence"],
    "properties": {
        "server": {**TEXT, "description": "Original MCP URL for comparison only."},
        "organisation": TEXT, "scope": TEXT, "expires": TEXT,
        "evidence": {
            "type": "array", "minItems": 1, "maxItems": action_check.MAX_REFS,
            "description": "Saved loc objects from detailed reads. Include at least one "
                           "observation (lines and line_id) and any whole sources (omit both).",
            "contains": {"type": "object", "required": ["line_id"]},
            "items": {
                "type": "object", "additionalProperties": False,
                "required": ["vault", "note", "checksum"], "properties": LOCATION,
                "if": {"properties": {"note": {"pattern": "^sources/"}}},
                "then": {"properties": {"lines": False, "line_id": False}},
                "else": {"required": ["lines", "line_id"]},
            },
        },
    },
}
TOOL = {
    "name": "action_check",
    "description": "Immediately before acting, recheck the original hosted handoff against "
                   "the intended action. Stop on review, unavailable or error. Even proceed "
                   "only confirms the supplied evidence. It never authorizes or runs anything.",
    "annotations": {"readOnlyHint": True},
    "inputSchema": {"type": "object", "additionalProperties": False,
                    "required": ["action", "handoff"],
                    "properties": {"action": TEXT, "handoff": HANDOFF}},
}
MAX_FRAME = 2 * action_check.MAX_INPUT


def check(args, settings):
    stop = dict(action_check.unavailable(), reason="cannot_verify")
    if (not isinstance(args, dict) or set(args) != {"action", "handoff"}
            or args["action"] != settings["scope"] or hosted_check.TOKEN.search(json.dumps(args))):
        return stop
    handoff = args["handoff"]
    result = hosted_check.check(handoff, **settings)
    if result["status"] not in ("proceed", "review"):
        return stop

    # The checker reports a checksum only for changed pins. The old line
    # may no longer exist there, so name only the file at its new revision.
    changed = {c["ref"]["note"]: c["checksum"] for c in result["changes"] if "checksum" in c}
    revisions = []
    for ref in handoff["evidence"]:
        note = ref["note"]
        if note in changed:
            revisions.append(dict(vault=ref["vault"], note=note, checksum=changed[note]))
        else:
            revisions.append(ref)
    return dict(result, action=args["action"], revisions=revisions)


def error(code, message):
    return {"error": {"code": code, "message": message}}


def dispatch(method, params, phase, settings):
    if not isinstance(params, dict):
        return error(-32602, "Expected an object")
    if method == "initialize":
        if phase != "new":
            return error(-32600, "Already initialized")
        version = params.get("protocolVersion")
        info = params.get("clientInfo")
        if (not isinstance(version, str) or not version or not isinstance(params.get("capabilities"), dict)
                or not isinstance(info, dict) or not all(isinstance(info.get(k), str) for k in ("name", "version"))):
            return error(-32602, "Invalid initialization")
        return {"result": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                           "serverInfo": {"name": "action-check", "version": "1"}}}
    if method == "ping":
        return {"result": {}}
    if phase != "ready":
        return error(-32002, "Initialize first")
    if method == "tools/list":
        return {"result": {"tools": [TOOL]}}
    if method != "tools/call":
        return error(-32601, "Method not found")
    if params.get("name") != TOOL["name"] or params.keys() - {"name", "arguments", "_meta"}:
        return error(-32602, "Expected action_check")
    answer = check(params.get("arguments"), settings)
    return {"result": {"structuredContent": answer,
                       "content": [{"type": "text", "text": json.dumps(answer)}]}}


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def invalid_constant(value):
    raise ValueError("invalid number")


def serve(settings):
    phase = "new"
    stream = sys.stdin.buffer
    while line := stream.readline(MAX_FRAME + 1):
        reply = {"jsonrpc": "2.0", "id": None}
        try:
            if len(line) > MAX_FRAME:
                while line and not line.endswith(b"\n"):
                    line = stream.readline(MAX_FRAME + 1)
                raise ValueError("oversize frame")
            request = json.loads(line.decode("utf-8"), object_pairs_hook=unique,
                                 parse_constant=invalid_constant)
        except (ValueError, RecursionError):
            reply.update(error(-32700, "Parse error"))
        else:
            if (not isinstance(request, dict) or request.get("jsonrpc") != "2.0"
                    or not isinstance(request.get("method"), str)
                    or type(request.get("id", 0)) not in (str, int)
                    or hosted_check.TOKEN.search(str(request.get("id")))):
                reply.update(error(-32600, "Invalid request"))
            elif "id" not in request:
                if (phase == "starting" and request["method"] == "notifications/initialized"
                        and isinstance(request.get("params", {}), dict)):
                    phase = "ready"
                continue  # Never run a check or reply to a notification.
            else:
                reply["id"] = request["id"]
                try:
                    reply.update(dispatch(request["method"], request.get("params", {}), phase, settings))
                except (ValueError, RecursionError, OverflowError):
                    reply.update(error(-32602, "Invalid parameters"))
                if request["method"] == "initialize" and "result" in reply:
                    phase = "starting"
        print(json.dumps(reply), flush=True)


def main():
    parser = hosted_check.Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--server", required=True)
    parser.add_argument("--expect", required=True)
    parser.add_argument("--vault", required=True)
    parser.add_argument("--scope", required=True)
    try:
        args = parser.parse_args()
    except hosted_check.Failure:
        sys.exit("Invalid launch arguments. See --help.")
    serve(dict(vars(args), token=os.environ.get("EXOGRAPH_TOKEN", "")))


if __name__ == "__main__":
    main()
