"""Claude Code, read against 2.1.354. See README.md in this folder."""
import json

EXECUTABLE = "claude"
WIRE_NAME = "claude-code"       # how it names itself to an MCP server
KEYS = ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN")
PROBE = None                    # it names its tools when a session starts, not before
# The ways it reaches a server's tools. They touch no file and no record.
PLUMBING = {"ToolSearch", "ListMcpResourcesTool"}
# One client has this guard and the other has none. Reaching it spoils the trial.
MAX_USD = "2"


def files(home, setup, servers):
    return {home / "mcp.json": json.dumps({"mcpServers": servers}, indent=1)}


def command(home, setup, servers, prompt):
    return ["-p", prompt, "--model", setup["model"], "--effort", setup["effort"],
            "--output-format", "stream-json", "--verbose", "--no-session-persistence",
            "--setting-sources", "", "--tools", "", "--strict-mcp-config", "--mcp-config", str(home / "mcp.json"),
            "--allowedTools", ",".join("mcp__" + name for name in servers), "--max-budget-usd", MAX_USD]


def environment(home):
    return {"HOME": str(home), "CLAUDE_CONFIG_DIR": str(home), "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "CLAUDE_CODE_DISABLE_CURRENT_DATE": "1",
            "CLAUDE_CODE_DISABLE_ENVIRONMENT_INFO": "1"}


def read(events):
    """What the client says of its session, from the lines of `--output-format stream-json`."""
    out = {"session_id": None, "spoke": False, "models": [], "own_tools": None, "calls": [], "own_calls": [], "answer": "",
           "stop": "no_result", "usage": {"input": None, "cached": None, "output": None, "usd": None}}
    calls = {}
    for event in events:
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            out["session_id"] = event.get("session_id")
            out["own_tools"] = sorted(t for t in event.get("tools") or [] if not t.startswith("mcp__"))
        elif kind == "assistant":
            model = event["message"].get("model")
            if model and model != "<synthetic>":        # which is the client speaking for itself
                out["spoke"] = True
                out["models"] += [model] if model not in out["models"] else []
            for part in event["message"].get("content") or []:
                if part.get("type") != "tool_use":
                    continue
                if part["name"].startswith("mcp__") and part["name"].count("__") > 1:
                    server, tool = part["name"].split("__", 2)[1:]
                    calls[part["id"]] = {"server": server, "tool": tool, "args": part.get("input") or {}, "error": None}
                    out["calls"].append(calls[part["id"]])
                # A tool it was not given is a mistake of the model, and the client refuses it.
                elif part["name"] not in PLUMBING and (out["own_tools"] is None or part["name"] in out["own_tools"]):
                    out["own_calls"].append(part["name"])
        elif kind == "user" and isinstance(event["message"].get("content"), list):
            for part in event["message"]["content"]:
                if part.get("type") == "tool_result" and part.get("tool_use_id") in calls:
                    calls[part["tool_use_id"]]["error"] = bool(part.get("is_error"))
        elif kind == "result":
            usage = event.get("usage")
            if usage:
                cached = usage.get("cache_read_input_tokens") or 0
                out["usage"].update(input=(usage.get("input_tokens") or 0) + (usage.get("cache_creation_input_tokens") or 0) + cached,
                                    cached=cached, output=usage.get("output_tokens") or 0)
            out["usage"]["usd"] = event.get("total_cost_usd")
            out["answer"] = event.get("result") or ""
            if event.get("subtype") == "success":
                out["stop"] = "error" if event.get("is_error") else "finished"
            else:
                out["stop"] = "client_limit" if str(event.get("subtype")).startswith("error_max") else "error"
    return out
