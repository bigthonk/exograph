"""One agent loop, the same for every system under test.

Python standard library only (the repository's eval scripts run on the system Python,
which is older than the Anthropic SDK supports), so this speaks the Messages API over
HTTP directly. The key is read from the repository's .env and is never printed.

A system is any object with `tools()` (a list of Messages API tool definitions) and
`call(name, args)` (returns text). The loop, the prompt, the model and the limits are
identical across systems; only the tools differ.
"""
import http.client, json, os, sys, time, urllib.request, urllib.error

API = "https://api.anthropic.com/v1/messages"
VERSION = "2026-10-21"
MODEL = os.environ.get("EVAL_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("EVAL_EFFORT", "low")
MAX_TURNS = 24
MAX_OUTPUT = 8000  # tokens of one reply
RESULT_LIMIT = 12000  # characters of one tool result shown to the model

SYSTEM = """You answer one question about a set of code repositories and an organisation's shared memory, using only the tools you are given. The repositories are: memchr, aho-corasick, click, pflag, cobra, ky, gson, cJSON. The memory holds notes written by people and by AI agents.

You are acting on behalf of the user "{user}". Use only what the tools return; do not answer from your own knowledge of these projects. Work efficiently and stop as soon as you have the answer.

End your reply with one line in exactly this form:
ANSWER: ["item", "item"]
a JSON list of strings holding only what the question asks for. If the tools cannot give you the answer, or it is not available to this user, end with:
ANSWER: ["NOT_AVAILABLE"]"""


class Stop(Exception):
    """The run cannot go on: the budget, the key or the API. `out` is what the question it
    happened in has used so far; that question has no answer and is to be asked again."""
    out = None


class Budget:
    """What a run may still spend. `hold` is asked before every request and raises Stop when
    the most the request can cost is not left, so the limit is never crossed."""
    def __init__(self, price=None, limit=None):
        self.price, self.limit, self.spent = price, limit, 0.0

    def hold(self, input_tokens):
        """The most a request with at most `input_tokens` of input can cost."""
        if not self.price:
            return 0.0
        most = (input_tokens * max(self.price["input"], self.price["cache_write"]) + MAX_OUTPUT * self.price["output"]) / 1e6
        if self.limit is not None and self.spent + most > self.limit:
            raise Stop("%.2f USD spent of %.2f, and the next request may cost %.2f" % (self.spent, self.limit, most))
        return most

    def pay(self, usage):
        if self.price:
            self.spent += (usage.get("input_tokens", 0) * self.price["input"] + usage.get("cache_creation_input_tokens", 0) * self.price["cache_write"]
                           + usage.get("cache_read_input_tokens", 0) * self.price["cache_read"] + usage.get("output_tokens", 0) * self.price["output"]) / 1e6


_hidden = {}  # what no text may hold -> what stands for it; the key is added when it is read
for _path, _name in ((sys.executable or "", "python"), (os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")), "<repository>"),
                     (os.path.expanduser("~"), "~")):
    if len(_path) > 1:
        _hidden[_path] = _name


def clean(text):
    """An error as it may be shown, stored or sent to the model: without the key and without
    the paths of this machine that name its user."""
    for secret, name in sorted(_hidden.items(), key=lambda kv: -len(kv[0])):
        text = text.replace(secret, name)
    return text


def _key():
    here = os.path.dirname(os.path.abspath(__file__))
    path = os.environ.get("EVAL_ENV_FILE", os.path.join(here, "..", "..", ".env"))
    try:
        with open(path) as f:
            lines = f.read().splitlines()
    except OSError as e:
        raise SystemExit("cannot read the env file with the key (EVAL_ENV_FILE, or .env of the repository): %s" % e.strerror)
    for line in lines:
        if line.startswith("ANTHROPIC_API_KEY=") and line.split("=", 1)[1].strip(" \"'"):
            key = line.split("=", 1)[1].strip().strip('"').strip("'")
            _hidden[key] = "<key>"
            return key
    raise SystemExit("no ANTHROPIC_API_KEY in the env file (EVAL_ENV_FILE, or .env of the repository)")


def _once(data, key):
    headers = {"x-api-key": key, "anthropic-version": VERSION, "content-type": "application/json"}
    with urllib.request.urlopen(urllib.request.Request(API, data, headers), timeout=600) as r:
        return json.loads(r.read())


def _post(body, key, lost):
    """The reply. `lost` is called for each attempt that got none and may have been billed:
    any but those the API itself turned away (429, 409, 529). An error that would come back
    for every question stops the run; a prompt that is too long is this question's own."""
    data = json.dumps(body).encode()
    for attempt in range(6):
        try:
            return _once(data, key)
        except urllib.error.HTTPError as e:
            try:
                text = clean(e.read().decode(errors="replace"))[:500]
            except (OSError, http.client.HTTPException) as cut:
                text = "no text: %s" % type(cut).__name__
            if e.code == 413 or (e.code == 400 and "prompt is too long" in text):
                raise RuntimeError("API %d: %s" % (e.code, text))
            if e.code == 408 or (e.code >= 500 and e.code != 529):
                lost()
            elif e.code not in (409, 429, 529):
                raise Stop("API %d: %s" % (e.code, text))
        except (OSError, http.client.HTTPException, ValueError):  # no connection, cut off, timed out, not JSON
            lost()
        time.sleep(min(60, 2 ** attempt * 2))
    raise Stop("API: gave up after retries")


def run(system, user, question, budget=None):
    """Returns a dict: final text, stop, turns, tool_calls, token counts, seconds, calls.
    Whatever goes wrong, what the turns before it used stays in it."""
    out = {"text": "", "stop": None, "turns": 0, "tool_calls": 0, "input_tokens": 0,
           "cached_tokens": 0, "cache_write_tokens": 0, "output_tokens": 0, "lost_requests": 0, "lost_usd": 0.0, "calls": []}
    start = time.time()
    try:
        _turns(system, user, question, budget or Budget(), out)
    except (Stop, KeyboardInterrupt) as e:
        e.out = out
        raise
    except Exception as e:
        out["text"], out["stop"] = "", failure(e)
    finally:
        out["seconds"] = round(time.time() - start, 1)
    return out


def limits():
    return {"turns": MAX_TURNS, "output_tokens": MAX_OUTPUT, "result_characters": RESULT_LIMIT}


def failure(e):
    return "harness_error: " + clean(str(e))


def _turns(system, user, question, budget, out):
    key = _key()
    tools = system.tools()
    messages = [{"role": "user", "content": question}]
    known, new = 1000, None  # tokens the next request is known to hold; a thousand for what the API adds for tools
    while out["turns"] < MAX_TURNS:
        body = {"model": MODEL, "max_tokens": MAX_OUTPUT, "system": SYSTEM.format(user=user),
                "tools": tools, "messages": messages, "output_config": {"effort": EFFORT},
                "cache_control": {"type": "ephemeral"}}
        most = known + len(json.dumps(body if new is None else new))  # no token is shorter than a character
        held = budget.hold(most)

        def lost():
            out["lost_requests"] += 1
            out["lost_usd"] += held
            budget.spent += held
            budget.hold(most)
        r = _post(body, key, lost)
        out["turns"] += 1
        u = r.get("usage") if isinstance(r, dict) else None
        if not isinstance(u, dict) or not all(isinstance(u.get(k), int) for k in ("input_tokens", "output_tokens")):
            lost()
            raise Stop("a reply that does not say what it used")
        u = {k: v or 0 for k, v in u.items()}
        budget.pay(u)
        read = u["input_tokens"] + u.get("cache_creation_input_tokens", 0) + u.get("cache_read_input_tokens", 0)
        known = read + u.get("output_tokens", 0) + 1000
        out["input_tokens"] += read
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
                text, err = "error: " + clean(str(e)), True
            text = text if isinstance(text, str) else json.dumps(text)
            cut = len(text) > RESULT_LIMIT
            shown = text[:RESULT_LIMIT] + ("\n[truncated: %d of %d characters shown]" % (RESULT_LIMIT, len(text)) if cut else "")
            out["calls"].append({"tool": b["name"], "args": b.get("input"), "chars": len(text),
                                 "error": err, "seconds": round(time.time() - t0, 3)})
            results.append({"type": "tool_result", "tool_use_id": b["id"], "content": shown, "is_error": err})
        messages.append({"role": "user", "content": results})
        new = results
    else:
        out["stop"] = "turn_limit"
