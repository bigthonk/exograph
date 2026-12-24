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

REPOS = "memchr, aho-corasick, click, pflag, cobra, ky, gson, cJSON"
SYSTEM = """You answer one question about a set of code repositories and an organisation's shared memory, using only the tools you are given. The repositories are: {repos}. The memory holds notes written by people and by AI agents.

You are acting on behalf of the user "{user}". Use only what the tools return; do not answer from your own knowledge of these projects. Work efficiently and stop as soon as you have the answer.

End your reply with one line in exactly this form:
ANSWER: ["item", "item"]
a JSON list of strings holding only what the question asks for. If the tools cannot give you the answer, or it is not available to this user, end with:
ANSWER: ["NOT_AVAILABLE"]"""


class Stop(Exception):
    """The run cannot go on: the budget, the key or the API. `out` is what the question it
    happened in has used so far; that question has no answer and is to be asked again."""
    out = None


class Interrupts:
    """Ctrl-C for a run. Once a reply is there it waits, until what the reply used is counted
    and, for the last one of a question, until the answer is saved (run.py). Anywhere else
    it interrupts at once. run.py makes this the handler of SIGINT."""
    held = pending = False

    def __call__(self, *_):
        if not self.held:
            raise KeyboardInterrupt
        self.pending = True

    def hold(self):
        self.held = True

    def release(self):
        self.held = False
        if self.pending:
            self.pending = False
            raise KeyboardInterrupt


interrupts = Interrupts()


class Budget:
    """What a run may still spend. `hold` is asked before every request and raises Stop when
    the most the request should cost is not left. That is an upper estimate of ours, not a
    promise of the API's: a request that costs more than was held ends the run (`pay`)."""
    def __init__(self, price=None, limit=None):
        self.price, self.limit, self.spent, self.over = price, limit, 0.0, False

    def hold(self, input_tokens):
        """What a request with at most `input_tokens` of input costs at most."""
        if self.over:
            raise Stop("a request cost more than was set aside for it, so the limit cannot be held")
        if not self.price:
            return 0.0
        most = (input_tokens * max(self.price["input"], self.price["cache_write"]) + MAX_OUTPUT * self.price["output"]) / 1e6
        if self.limit is not None and self.spent + most > self.limit:
            raise Stop("%.2f USD spent of %.2f, and the next request may cost %.2f" % (self.spent, self.limit, most))
        return most

    def pay(self, usage, held=None):
        """The cost of a reply, by the counts of USED."""
        if self.price:
            cost = sum(usage[k] * self.price[p] for k, p in USED.items()) / 1e6
            self.spent += cost
            self.over = self.over or (held is not None and cost > held + 1e-9)


# What the API counts, and the price each count has.
USED = {"input_tokens": "input", "cache_creation_input_tokens": "cache_write", "cache_read_input_tokens": "cache_read", "output_tokens": "output"}


def usage(reply):
    """The counts of a reply, or None when it does not say them. The API leaves the two
    cache counts out or null when there are none."""
    u = reply.get("usage") if isinstance(reply, dict) else None
    if not isinstance(u, dict):
        return None
    counts = {k: 0 if u.get(k) is None and k.startswith("cache") else u.get(k) for k in USED}
    return counts if all(type(v) is int and v >= 0 for v in counts.values()) else None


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


def _key(path=None):
    here = os.path.dirname(os.path.abspath(__file__))
    if path is None:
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


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # urllib would send the key along; without this a redirect is an error like any other


_api = urllib.request.build_opener(_NoRedirect)


def _once(data, key):
    headers = {"x-api-key": key, "anthropic-version": VERSION, "content-type": "application/json"}
    with _api.open(urllib.request.Request(API, data, headers), timeout=600) as r:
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
        except (OSError, http.client.HTTPException, ValueError, RecursionError):  # no connection, cut off, timed out, not JSON or too deep
            lost()
        time.sleep(min(60, 2 ** attempt * 2))
    raise Stop("API: gave up after retries")


def run(system, user, question, budget=None, *, send=None, repos=REPOS):
    """Returns a dict: final text, stop, turns, tool_calls, token counts, seconds, calls.
    Whatever goes wrong, what the turns before it used stays in it. It returns with
    `interrupts` held, so that the caller can save it. With `send`, a function that posts a
    body and returns the reply, the caller keeps the account (trials.py): there is no
    budget here, and every failure but a tool's own error is raised."""
    out = {"text": "", "stop": None, "turns": 0, "tool_calls": 0, "input_tokens": 0,
           "cached_tokens": 0, "cache_write_tokens": 0, "output_tokens": 0, "lost_requests": 0, "lost_usd": 0.0, "calls": []}
    start = time.monotonic()
    if send is not None:
        _turns(system, user, question, Budget(), out, repos, send)
        out["seconds"] = round(time.monotonic() - start, 3)
        return out
    try:
        try:
            _turns(system, user, question, budget or Budget(), out, repos)
            interrupts.hold()
        except Stop:
            raise
        except Exception as e:
            interrupts.hold()
            out["text"], out["stop"] = "", failure(e)
    except (Stop, KeyboardInterrupt) as e:
        interrupts.hold()
        e.out = out
        raise
    finally:
        out["seconds"] = round(time.monotonic() - start, 1)
    return out


def limits():
    return {"turns": MAX_TURNS, "output_tokens": MAX_OUTPUT, "result_characters": RESULT_LIMIT}


def failure(e):
    return "harness_error: " + clean(str(e))


def _turns(system, user, question, budget, out, repos, send=None):
    key = _key() if send is None else None
    tools = system.tools()
    messages = [{"role": "user", "content": question}]
    # Tokens the next request holds besides `new`. The thousand is for what the API adds when
    # tools are given: 286 for this model, by the tool use page of its documentation (2026-12-24).
    known, new = 1000, None
    while out["turns"] < MAX_TURNS:
        body = {"model": MODEL, "max_tokens": MAX_OUTPUT, "system": SYSTEM.format(user=user, repos=repos),
                "tools": tools, "messages": messages, "output_config": {"effort": EFFORT},
                "cache_control": {"type": "ephemeral"}}
        if send is not None:
            r = send(body)
        else:
            most = known + len(json.dumps(body if new is None else new))  # no token is shorter than a character
            held = budget.hold(most)

            def lost(again=True):
                out["lost_requests"] += 1
                out["lost_usd"] += held
                budget.spent += held
                if again:
                    budget.hold(most)
            try:
                r = _post(body, key, lost)
                interrupts.hold()
            except KeyboardInterrupt:  # the request that was out may be answered and billed
                lost(again=False)
                raise
        out["turns"] += 1
        u = usage(r) if send is None else {k: r.get("usage", {}).get(k, 0) for k in USED}
        if u is None:
            lost(again=False)
            raise Stop("a reply that does not say what it used")
        if send is None:
            budget.pay(u, held)
        read = u["input_tokens"] + u["cache_creation_input_tokens"] + u["cache_read_input_tokens"]
        known = read + u["output_tokens"] + 1000
        out["input_tokens"] += read
        out["cached_tokens"] += u["cache_read_input_tokens"]
        out["cache_write_tokens"] += u["cache_creation_input_tokens"]
        out["output_tokens"] += u["output_tokens"]
        out["stop"] = r.get("stop_reason")
        content = r.get("content", [])
        if out["stop"] != "tool_use":
            # end_turn, max_tokens or refusal: the text, if any, is the answer as given
            out["text"] = "\n".join(b.get("text", "") for b in content if b.get("type") == "text")
            break
        if send is None:
            interrupts.release()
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
