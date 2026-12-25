"""Codex, read against 0.179.0. See README.md in this folder."""
import json
import re

EXECUTABLE = "codex"
WIRE_NAME = "codex-mcp-client"  # how it names itself to an MCP server
KEYS = ("CODEX_API_KEY",)
PROBE = ["debug", "prompt-input", "probe"]  # connects the servers and prints the tools, asks no model
# The ways Codex reaches a server's tools and passes the time. They touch no file and no record.
PLUMBING = {"exec", "wait", "tool_search", "sleep", "clock__curr_time", "send_message_to_user_async",
            "list_mcp_resources", "list_mcp_resource_templates"}
# Its own tools for a server's resources are shown as calls to the server, or to one named `codex`.
RESOURCES = ("_mcp_resources", "_mcp_resource_templates", "_mcp_resource")
SETTINGS = """model = %s
model_reasoning_effort = %s
approval_policy = "never"
sandbox_mode = "read-only"
web_search = "disabled"
project_doc_max_bytes = 0

[features]
shell_tool = false
apps = false
plugins = false
memories = false
multi_agent = false
"""
SERVER = """
[mcp_servers.%s]
command = %s
args = %s
required = true
default_tools_approval_mode = "approve"
startup_timeout_sec = 60
tool_timeout_sec = 120
"""


def files(home, setup, servers):
    # A JSON string or list of strings is also one in TOML.
    text = SETTINGS % (json.dumps(setup["model"]), json.dumps(setup["effort"]))
    text += "".join(SERVER % (name, json.dumps(s["command"]), json.dumps(s["args"])) for name, s in servers.items())
    return {home / "config.toml": text}


def command(home, setup, servers, prompt):
    return ["exec", "--json", "--strict-config", "--ephemeral", "--skip-git-repo-check", "--no-subagents", prompt]


def environment(home):
    return {"HOME": str(home), "CODEX_HOME": str(home)}


def own_tools(printed):
    """The tools a model would see that are not of a server, from what PROBE prints."""
    found = set()
    for item in json.loads(printed):
        if item.get("type") == "additional_tools":
            for space in item["tools"]:
                found |= {t["name"] for t in space.get("tools") or [space]}
            # Those it can call from inside `exec`.
            found |= set(re.findall(r"declare const tools: \{ (\w+)\(", json.dumps(item)))
    return sorted(t for t in found if not t.startswith("mcp__"))


def read(events):
    """What the client says of its session, from the lines of `exec --json`."""
    # It names neither the model that answered nor its own tools, and gives no price.
    out = {"session_id": None, "spoke": False, "models": [], "own_tools": None, "calls": [], "own_calls": [], "answer": "",
           "stop": "no_result", "usage": {"input": None, "cached": None, "output": None, "usd": None}}
    items = {}
    for event in events:
        kind = event.get("type")
        if kind == "thread.started":
            out["session_id"] = event.get("thread_id")
        elif kind in ("item.started", "item.updated", "item.completed"):
            items[event["item"]["id"]] = event["item"]      # keeps its place, takes the last state
        elif kind == "turn.completed":
            usage = event["usage"]
            out["usage"] = {"input": usage["input_tokens"], "cached": usage["cached_input_tokens"],
                            "output": usage["output_tokens"], "usd": None}
            out["stop"] = "finished"
        elif kind == "turn.failed":
            out["stop"] = "error"
        # An `error` event can be a lost connection that is tried again, so by itself it ends nothing.
    for item in items.values():
        kind = item.get("type")
        out["spoke"] = out["spoke"] or kind not in ("error", "hook_prompt")
        if kind == "mcp_tool_call" and not item["tool"].endswith(RESOURCES):
            failed = None if item.get("status") == "in_progress" else item.get("status") == "failed" or bool(item.get("error"))
            out["calls"].append({"server": item["server"], "tool": item["tool"], "args": item.get("arguments") or {}, "error": failed})
        elif kind == "agent_message":
            out["answer"] = item["text"]
        elif kind not in ("reasoning", "todo_list", "error", "hook_prompt", "function_call_output"):
            name = str(item.get("tool") or kind)
            if name not in PLUMBING:
                out["own_calls"].append(name)
    return out
