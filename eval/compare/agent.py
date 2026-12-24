"""One agent loop, the same for every system under test.

Python standard library only (the repository's eval scripts run on the system Python,
which is older than the Anthropic SDK supports), so this speaks the Messages API over
HTTP directly. The key is read from the repository's .env and is never printed.

A system is any object with `tools()` (a list of Messages API tool definitions) and
`call(name, args)` (returns text). The loop, the prompt, the model and the limits are
identical across systems; only the tools differ.
"""
import json, os, time, urllib.request, urllib.error

API = "https://api.anthropic.com/v1/messages"
VERSION = "2026-10-21"
MODEL = os.environ.get("EVAL_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("EVAL_EFFORT", "low")
MAX_TURNS = 24
MAX_OUTPUT = 8000
RESULT_LIMIT = 12000  # characters of one tool result shown to the model

REPOS = "memchr, aho-corasick, click, pflag, cobra, ky, gson, cJSON"
SYSTEM = """You answer one question about a set of code repositories and an organisation's shared memory, using only the tools you are given. The repositories are: {repos}. The memory holds notes written by people and by AI agents.

You are acting on behalf of the user "{user}". Use only what the tools return; do not answer from your own knowledge of these projects. Work efficiently and stop as soon as you have the answer.

End your reply with one line in exactly this form:
ANSWER: ["item", "item"]
a JSON list of strings holding only what the question asks for. If the tools cannot give you the answer, or it is not available to this user, end with:
ANSWER: ["NOT_AVAILABLE"]"""


def _key(path=None):
    here = os.path.dirname(os.path.abspath(__file__))
    if path is None:
        path = os.environ.get("EVAL_ENV_FILE", os.path.join(here, "..", "..", ".env"))
    with open(path) as source:
        for line in source:
            if line.startswith("ANTHROPIC_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"').strip("'")
                if key:
                    return key
    raise SystemExit("no ANTHROPIC_API_KEY in " + str(path))


def _post(body, key):
    data = json.dumps(body).encode()
    headers = {"x-api-key": key, "anthropic-version": VERSION, "content-type": "application/json"}
    for attempt in range(6):
        try:
            with urllib.request.urlopen(urllib.request.Request(API, data, headers), timeout=600) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")[:500]
            if e.code in (408, 409, 429, 529) or e.code >= 500:
                time.sleep(min(60, 2 ** attempt * 2))
                continue
            raise RuntimeError("API %d: %s" % (e.code, text))
        except (urllib.error.URLError, TimeoutError):
            time.sleep(min(60, 2 ** attempt * 2))
    raise RuntimeError("API: gave up after retries")


def run(system, user, question, *, send=None, repos=REPOS):
    """Returns a dict: final text, stop, turns, tool_calls, token counts, seconds, calls."""
    if send is None:
        key = _key()
    tools = system.tools()
    messages = [{"role": "user", "content": question}]
    out = {"text": "", "stop": None, "turns": 0, "tool_calls": 0, "input_tokens": 0,
           "cached_tokens": 0, "cache_write_tokens": 0, "output_tokens": 0, "calls": []}
    start = time.monotonic()
    while out["turns"] < MAX_TURNS:
        body = {"model": MODEL, "max_tokens": MAX_OUTPUT, "system": SYSTEM.format(user=user, repos=repos),
                "tools": tools, "messages": messages, "output_config": {"effort": EFFORT},
                "cache_control": {"type": "ephemeral"}}
        r = _post(body, key) if send is None else send(body)
        out["turns"] += 1
        u = r.get("usage", {})
        out["input_tokens"] += u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0) + u.get("cache_read_input_tokens", 0)
        out["cached_tokens"] += u.get("cache_read_input_tokens", 0)
        out["cache_write_tokens"] += u.get("cache_creation_input_tokens", 0)
        out["output_tokens"] += u.get("output_tokens", 0)
        out["stop"] = r.get("stop_reason")
        content = r.get("content", [])
        if out["stop"] != "tool_use":
            # end_turn, max_tokens or refusal: the text, if any, is the answer as given
            out["text"] = "\n".join(b.get("text", "") for b in content if b.get("type") == "text")
            break
        messages.append({"role": "assistant", "content": content})
        results = []
        for b in content:
            if b.get("type") != "tool_use":
                continue
            out["tool_calls"] += 1
            t0 = time.time()
            try:
                text, err = system.call(b["name"], b.get("input") or {}), False
            except Exception as e:  # a tool failure is shown to the model, not hidden
                if send is not None:
                    from systems import ServerClosed
                    if isinstance(e, (ServerClosed, BrokenPipeError)):
                        raise
                text, err = "error: %s" % e, True
            text = text if isinstance(text, str) else json.dumps(text)
            cut = len(text) > RESULT_LIMIT
            shown = text[:RESULT_LIMIT] + ("\n[truncated: %d of %d characters shown]" % (RESULT_LIMIT, len(text)) if cut else "")
            out["calls"].append({"tool": b["name"], "args": b.get("input"), "chars": len(text),
                                 "error": err, "seconds": round(time.time() - t0, 3)})
            results.append({"type": "tool_result", "tool_use_id": b["id"], "content": shown, "is_error": err})
        messages.append({"role": "user", "content": results})
    else:
        out["stop"] = "turn_limit"
    out["seconds"] = round(time.monotonic() - start, 1 if send is None else 3)
    return out
