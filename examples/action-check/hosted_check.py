"""Recheck a handoff over MCP using the receiver's EXOGRAPH_TOKEN."""

import ipaddress
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit

import action_check as local
from action_check import require, unavailable

# Use the existing bounded, redirect-free MCP transport from this checkout.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hosted-smoke"))
from mcp_http import Client, Endpoint, Failure, TOKEN  # noqa: E402
from smoke import Parser, endpoint  # noqa: E402
sys.path.pop(0)


def destination(server):
    require(re.fullmatch(r"https?://(?:[a-zA-Z0-9.-]+|\[[0-9a-fA-F:]+\])(?::[0-9]+)?/mcp", server))
    url = urlsplit(server)
    if url.scheme == "https":
        return endpoint(server, None)
    # Cleartext is only for a literal loopback address. Never resolve a name for it.
    address = ipaddress.ip_address(url.hostname)
    require(address.is_loopback and url.port)
    return Endpoint(str(address), url.port, url.path, None)


def consistent(locations):
    """Two spans of one note must describe one revision, including incoming links."""
    revisions = {}
    for loc in locations:
        require(revisions.setdefault(loc["note"], loc["checksum"]) == loc["checksum"])


class Session(Client):
    """Share the deadline across both initialization messages and every tool call."""

    def __init__(self, target, token, deadline):
        super().__init__("action-check", target, token, local.SECONDS)
        self.deadline = deadline

    def post(self, message, seconds=None):
        remaining = self.deadline - time.monotonic()
        require(remaining > 0)
        return super().post(message, remaining)


def fetch(client, refs, organisation, expect, vault):
    def call(name, args):
        body = client.tool(name, args)
        require(not any(body.get(k) for k in ("partial", "unindexed", "more", "truncated")))
        require("error" not in body and "next" not in body and "cursor" not in body)
        # Apply the local cut check even to nested objects in structuredContent.
        return json.loads(json.dumps(body), object_hook=local.complete)

    def access():
        status = call("status", {})
        server = status["server"]
        require(server["identity_trust"] == "credential" and server["chain"] == expect.split(" > "))
        require(server["principal"] == organisation and "config_error" not in server)
        for key in ("vaults", "write_vaults"):
            require(isinstance(server[key], list) and all(isinstance(v, str) for v in server[key]))
        require(vault in server["vaults"])
        # status has no vault argument. Its counts cover every readable vault.
        require(status["vault"]["skipped"] == {"unreadable": 0, "oversize": 0})
        return (server["vaults"], server["write_vaults"]), status

    def read(ref):
        body = call("read", local.arguments(ref))
        local.validate_read(ref, body)
        require(isinstance(body["text"], str))
        if "line_id" in ref:
            require(isinstance(body["lines"], list) and len(body["lines"]) <= 1)
            drift = []
            for line in body["lines"]:
                require(body["text"] and line["loc"] == dict(body["loc"], line_id=line["loc"]["line_id"]))
                for key in ("anchors", "sources", "pointers"):
                    require(isinstance(line[key], list))
                drift.extend(a for a in line["anchors"] if a["drift"] != "none")
            if "drift" in body:
                require(body["drift"] == drift)
        return body

    before, first = access()
    bodies = [read(ref) for ref in refs]
    current = [body["loc"] for body in bodies]
    for body in bodies:
        for edge in body.get("superseded", []):
            current.extend(edge["by"])
    consistent(current)
    # A second pass also catches links changing while the pinned bytes stay put.
    for ref, body in zip(refs, bodies):
        require(read(ref) == body)
    after, last = access()
    require(after == before)
    # Drift compares against the indexed head. Repository sync failures can
    # leave that head stale even when both reads report identical anchors.
    if any(line["anchors"] for body in bodies for line in body.get("lines", [])):
        for status in (first, last):
            require(status["totals"]["behind"] == 0)
            require(isinstance(status["repos"], list))
            require(all(isinstance(repo, dict) and "sync_error" not in repo for repo in status["repos"]))
    return bodies


def check(handoff, *, server, token, expect, vault, scope):
    """The receiver supplies trusted settings. The handoff can only confirm them."""
    try:
        require(TOKEN.fullmatch(token) and expect.strip() and isinstance(handoff, dict))
        require(len(json.dumps(handoff)) <= local.MAX_INPUT)
        packet = handoff.copy()
        require(packet.pop("server") == server)
        organisation = packet.pop("organisation")
        require(organisation.strip())
        target = destination(server)

        def hosted(refs, deadline):
            consistent(refs)
            client = Session(target, token, deadline)
            try:
                client.initialize()
                return fetch(client, refs, organisation, expect, vault)
            finally:
                if client.session:
                    client.seconds = max(0.1, deadline - time.monotonic())
                    client.close()

        result = local.evaluate(packet, vault, scope, hosted)
        # Even location strings can contain a credential. Never print one.
        require(not TOKEN.search(json.dumps(result)))
        return result
    except (Failure, OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return unavailable()


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--server", required=True)
    parser.add_argument("--expect", required=True, help="expected credential chain, in status order")
    parser.add_argument("--vault", required=True)
    parser.add_argument("--scope", required=True)
    try:
        args = parser.parse_args()
        data = sys.stdin.buffer.read(local.MAX_INPUT + 1)
        require(len(data) <= local.MAX_INPUT)
        result = check(json.loads(data), token=os.environ["EXOGRAPH_TOKEN"], **vars(args))
    except (Failure, OSError, ValueError, KeyError, RecursionError):
        result = unavailable()
    print(json.dumps(result))
    return {"proceed": 0, "review": 1, "unavailable": 2}[result["status"]]


if __name__ == "__main__":
    sys.exit(main())
