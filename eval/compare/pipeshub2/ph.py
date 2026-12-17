"""Small PipesHub REST helpers for the stage 3 seeding (standard library only).

Tokens and passwords live in secrets/ beside this file; nothing here prints them.
"""
import json, os, urllib.request, urllib.error

RUN = os.path.dirname(os.path.abspath(__file__))
SECRETS = os.path.join(RUN, "secrets")
BASE = os.environ.get("PIPESHUB_URL", "http://127.0.0.1:13000")


def secret(name, value=None):
    p = os.path.join(SECRETS, name)
    if value is None:
        return open(p).read().strip()
    os.makedirs(SECRETS, exist_ok=True)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(value)
    return value


def req(method, path, body=None, token=None, headers=None, raw=False, timeout=300):
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
    h.update(headers or {})
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
    try:
        resp = urllib.request.urlopen(r, timeout=timeout)
        code, text, hdrs = resp.status, resp.read().decode(errors="replace"), resp.headers
    except urllib.error.HTTPError as e:
        code, text, hdrs = e.code, e.read().decode(errors="replace"), e.headers
    if raw:
        return code, text, hdrs
    try:
        return code, json.loads(text)
    except ValueError:
        return code, text[:500]


def login(email, password):
    code, _, hdrs = req("POST", "/api/v1/userAccount/initAuth", {"email": email}, raw=True)
    st = hdrs.get("x-session-token")
    code, body = req("POST", "/api/v1/userAccount/authenticate",
                     {"method": "password", "email": email, "credentials": {"password": password}},
                     headers={"x-session-token": st or ""})
    if not isinstance(body, dict) or not body.get("accessToken"):
        raise RuntimeError("login failed for %s: %s %s" % (email, code, str(body)[:300]))
    return body["accessToken"]


def redact(obj, *secrets_):
    s = json.dumps(obj) if not isinstance(obj, str) else obj
    for x in secrets_:
        if x:
            s = s.replace(x, "REDACTED")
    return s


class Mcp:
    """Minimal Streamable HTTP MCP client for PipesHub's built-in /mcp endpoint."""
    def __init__(self, token):
        self.token, self.sid, self.n = token, None, 0
        self.rq("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "stage3-seed", "version": "0"}})
        self.rq("notifications/initialized", notify=True)

    def rq(self, method, params=None, notify=False):
        body = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        if not notify:
            self.n += 1; body["id"] = self.n
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "Authorization": "Bearer " + self.token}
        if self.sid:
            h["Mcp-Session-Id"] = self.sid
        r = urllib.request.urlopen(urllib.request.Request(BASE + "/mcp", data=json.dumps(body).encode(), headers=h, method="POST"), timeout=600)
        self.sid = r.headers.get("Mcp-Session-Id") or self.sid
        raw = r.read().decode(errors="replace")
        if notify or not raw.strip():
            return None
        if raw.lstrip().startswith("{"):
            return json.loads(raw)
        out = None
        for line in raw.splitlines():
            if line.startswith("data:"):
                try: out = json.loads(line[5:].strip())
                except ValueError: pass
        return out

    def call(self, name, args):
        f = self.rq("tools/call", {"name": name, "arguments": args})
        res = f.get("result") or {}
        text = "\n".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
        return bool(res.get("isError")), text
