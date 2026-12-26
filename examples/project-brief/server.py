#!/usr/bin/env python3
"""Serve the project brief as one opt-in, read-only MCP tool over stdio."""

import argparse
import datetime
import json
import sys

from brief import GUIDANCE, Refused, add_scope, caller_of, project_brief
from client import Session

TEXT = {"type": "string", "minLength": 1}
FIELDS = {
    "since": {**TEXT, "description": "YYYY-MM-DD, that day included: when the reader last knew the project."},
    "vault": {**TEXT, "description": "The project, e.g. team/guide. Default: the one set at launch."},
    "folder": {**TEXT, "description": "Only this folder of the vault."},
    "on": {**TEXT, "description": "Evidence cutoff, YYYY-MM-DD. Default: today."},
    "expand": {**TEXT, "description": "An id from the page: that item in full, with its sources."},
}
TOOL = {
    "name": "project_brief",
    "description": "Start here on a project you have no history of. What people decided since a day, "
                   "the change that bears on the next step first, with its source, what held before "
                   "and what is still open. " + GUIDANCE,
    "inputSchema": {"type": "object", "properties": FIELDS, "required": ["since"],
                    "additionalProperties": False},
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
}


def error(code, message):
    return {"error": {"code": code, "message": message}}


def answer(launch, args):
    """One new server process for each question, so access and answers are never kept."""
    given = args if isinstance(args, dict) else {"": None}
    if (given.keys() - FIELDS.keys() or "since" not in given
            or not all(isinstance(v, str) and v.strip() for v in given.values())):
        return error(-32602, "Expected since, and optional vault, folder, on and expand, all text")
    vault = given.get("vault", launch.vault)
    try:
        if not vault:
            raise Refused("Name a vault. None was set at launch.")
        with Session(launch.binary, launch.root, caller_of(launch), quiet=True) as client:
            body = project_brief(client, vault, given["since"],
                                 given.get("on", datetime.date.today().isoformat()),
                                 given.get("folder", launch.folder), launch.repo, given.get("expand"))
        failed = False
    except Refused as refusal:
        body, failed = {"error": str(refusal)}, True
    except Exception:   # a diagnostic can hold a path or the text of a note
        body, failed = {"error": "The project could not be read. Check the launch settings."}, True
    text = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
    return {"result": {"structuredContent": body, "content": [{"type": "text", "text": text}],
                       "isError": failed}}


def reply_to(request, launch):
    method, params = request["method"], request.get("params", {})
    if not isinstance(params, dict):
        return error(-32602, "Expected an object")
    if method == "initialize":
        return {"result": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                           "serverInfo": {"name": "project-brief", "version": "1"}}}
    if method == "ping":
        return {"result": {}}
    if method == "tools/list":
        return {"result": {"tools": [TOOL]}}
    if method != "tools/call":
        return error(-32601, "Method not found")
    if params.get("name") != TOOL["name"]:
        return error(-32602, "The only tool is " + TOOL["name"])
    return answer(launch, params.get("arguments"))


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    add_scope(parser)
    parser.add_argument("--vault", help="the project when a call names none")
    launch = parser.parse_args()
    for line in sys.stdin.buffer:
        reply = {"jsonrpc": "2.0", "id": None}
        try:
            request = json.loads(line)
        except (ValueError, RecursionError):
            reply.update(error(-32700, "Parse error"))
        else:
            if (not isinstance(request, dict) or request.get("jsonrpc") != "2.0"
                    or not isinstance(request.get("method"), str)
                    or type(request.get("id", 0)) not in (str, int)):
                reply.update(error(-32600, "Invalid request"))
            elif "id" not in request:
                continue   # a notification gets no reply
            else:
                reply["id"] = request["id"]
                reply.update(reply_to(request, launch))
        sys.stdout.buffer.write(json.dumps(reply, ensure_ascii=False).encode("utf-8", "replace") + b"\n")
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
