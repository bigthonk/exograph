"""Letta V1 API server 0.16.8 (formerly MemGPT), its archival memory, over its REST API.

Letta is an agent platform: its server runs agents that manage their own memory. Here only
the memory is under test, so that the scoring agent, its model and its limits stay the same as
for every other system: the agent loop of eval/compare/agent.py gets the one Letta tool that
reads archival memory, `archival_memory_search`, with the name, description and schema the
server lists for it, and each call goes to
`GET /v1/agents/<id>/archival-memory/search`, which Letta documents as the same function as
the agent's own tool. No Letta agent is ever sent a message, so no model runs inside Letta
(the agents name a model on a closed local port). The insert tool and the core-memory tools
are not offered: the questions only read.

0.16.8 (2026-05-14) is the last release of that server; Letta now develops Letta Code, an agent
harness, which is not this adapter's subject. docs/landscape/tools/letta-eligibility.md says
why, and how to start the pinned server.

Access. One server password opens everything, and an agent can hold one archive only (the
database enforces it), so an agent cannot be given several shared vaults. Access is therefore
given the way Basic Memory's is: seed_letta.py builds one agent with one archive per distinct
set of vaults that an asking chain may read (reach.py), holding only those vaults' entries. The
adapter picks the agent for the asker; the scoring agent cannot name another.

State. Everything a run needs is in <run dir>/letta-state.json, written by the seeder: the
server, the run's id and its agents. Searching changes nothing in Letta, so one question leaves
nothing behind for the next. `seed_letta.py <run dir> --reset` deletes the run's agents and
archives, and no others.

Python standard library only: the letta-client SDK is not needed, and importing this module
needs no server. A missing server, another version, a refused password, an unseeded run
directory, or an agent that is gone or holds another archive raises LettaError when run.py opens
the system for a question. run.py then asks the model nothing, records that question as a
`harness_error` with the reason, and goes on. Results get committed, so the reason holds no
address, path or words of the server: those go to standard error.

Settings (run dir settings.json, optional):
  letta_password_file   file holding LETTA_SERVER_PASSWORD, for a server run with --secure
  letta_allow_hosts     list of hosts, for a server that is not on this machine
"""
import base64, hashlib, html, http.client, json, os, re, sys, urllib.error, urllib.parse, urllib.request
import reach

SYSTEM_NAME = "letta"
VERSION = "0.16.8"
STATE = "letta-state.json"
TOOL = "archival_memory_search"
LOCAL = ("127.0.0.1", "localhost", "::1", "host.docker.internal")
ARGS = ("query", "tags", "tag_match_mode", "top_k", "start_datetime", "end_datetime")


REMOVED, DETAIL_LIMIT = "[password removed]", 700
_secrets = set()  # a pattern for each password a Client has read


def _spelled(text):
    """A pattern for `text` with any of its characters escaped as JSON, a URL, HTML or Python would."""
    def one(c):
        h, amp = "%02x" % ord(c), "&(?:amp;){0,4}"
        ways = [r"\\{1,8}(?:u00|x)" + h, "%(?:25){0,4}" + h, amp + "#(?:0*%d|x0*%s);" % (ord(c), h)]
        if html.escape(c) != c:
            ways.append(amp + html.escape(c)[1:])
        if c == "'":
            ways.append(amp + "apos;")
        if c == " ":
            ways.append(r"\+")
        return "(?:%s)" % "|".join(ways + [r"\\{0,8}" + re.escape(c)])
    return "".join(map(one, text))


def _keep_secret(password):
    """From now on no LettaError shows `password`, plain, escaped, in hex or in base64."""
    raw = password.encode()
    forms = [password, raw.hex()]
    for before in range(3):  # base64 of a longer text that holds it, at each alignment
        code = base64.b64encode(b"\0" * before + raw).decode().rstrip("=")
        code = code[(0, 2, 3)[before]:len(code) - ((before + len(raw)) % 3 > 0)]
        if len(code) >= 4:
            forms += [code, code.replace("+", "-").replace("/", "_")]
    _secrets.add(re.compile("|".join(map(_spelled, forms)), re.IGNORECASE))


def _redact(text):
    for pattern in _secrets:
        text = pattern.sub(REMOVED, text)
    return text


class LettaError(RuntimeError):
    """Something this evaluation needs from Letta is missing or refused. `detail` (an address, the
    server's words) is for the terminal: run.py writes the message into a result file.

    A server may echo the password, so it is removed here, where every error text passes, and
    before a long detail is cut: a cut could leave a part of it that no longer matches."""

    def __init__(self, message, detail="", status=None):
        super().__init__(_redact(message))
        self.detail, self.status = _redact(detail)[:DETAIL_LIMIT], status

    def full(self):
        return "%s: %s" % (self, self.detail) if self.detail else str(self)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None  # the redirect is then an HTTPError


# Straight to the named host: a proxy from the environment, or a redirect, would take the password
# and the corpus somewhere else.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)


class Client:
    """The few REST calls the adapter and the seeder make."""

    def __init__(self, url, password_file=None, timeout=120):
        self.url, self.timeout, self.password = url.rstrip("/"), timeout, None
        if password_file:
            try:
                with open(password_file) as f:
                    self.password = f.read().strip()
            except OSError as e:
                raise LettaError("cannot read the Letta password file: %s" % e.strerror)
            except ValueError:
                raise LettaError("the Letta password file is not text") from None
            if not (self.password.isascii() and self.password.isprintable()):
                raise LettaError("the Letta password file must hold one line of plain ASCII")
            if self.password:
                _keep_secret(self.password)

    def request(self, method, path, body=None, query=None):
        url = self.url + path + ("?" + urllib.parse.urlencode(query, doseq=True) if query else "")
        headers = {"Content-Type": "application/json"}
        if self.password:
            headers["Authorization"] = "Bearer " + self.password
        data = None if body is None else json.dumps(body).encode()
        try:
            with OPENER.open(urllib.request.Request(url, data, headers, method=method), timeout=self.timeout) as r:
                raw = r.read().decode(errors="replace")
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")
            if e.code == 401:
                raise LettaError("Letta refused the password (HTTP 401); set letta_password_file or --password-file")
            if not 400 <= e.code < 500:  # may quote the server's own files; a 4xx says what to change
                text = "see the Letta server's log"
            raise LettaError("Letta answered HTTP %d" % e.code, "%s %s: %s" % (method, path, text), e.code) from None
        except (OSError, http.client.HTTPException, ValueError) as e:  # not there, not HTTP, or no usable address
            raise LettaError("no Letta server answers; docs/landscape/tools/letta-eligibility.md says how to start one",
                             "%s: %s" % (self.url, getattr(e, "reason", e))) from None
        try:
            return json.loads(raw) if raw.strip() else None
        except ValueError:
            raise LettaError("the server did not answer with JSON; is it Letta %s?" % VERSION, self.url)

    def check(self):
        """The server is there, is the pinned version and accepts our password."""
        health = self.request("GET", "/v1/health/")
        version = health.get("version") if isinstance(health, dict) else None
        if version != VERSION:
            raise LettaError("the server is not Letta %s, which this adapter is pinned to" % VERSION,
                             "%s reports version %s" % (self.url, version))
        self.tool()

    def tool(self):
        """Letta's own definition of the search tool."""
        for t in self.request("GET", "/v1/tools/", query={"name": TOOL}):
            if t.get("name") == TOOL and t.get("json_schema"):
                return t["json_schema"]
        raise LettaError("the Letta server does not list the tool %s" % TOOL)


def local_only(url, what, allowed=()):
    if isinstance(allowed, str):  # `in` would accept any part of the name
        raise LettaError("letta_allow_hosts must be a list of host names")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise LettaError("%s has no http address" % what, url)
    if parts.hostname not in LOCAL and parts.hostname not in allowed:
        raise LettaError("%s is not on this machine, and may cost money or publish the corpus; name its host with "
                         "--allow-host (seed_letta.py) or letta_allow_hosts (settings.json) to use it" % what, parts.hostname)


def chain_of(q):
    """The asking chain, first the identity the work is for, last the caller."""
    return [x for x in (q.get("for") or "").split(" > ") if x] + [q["as"]]


def reach_key(vaults):
    return "r-" + hashlib.sha1(",".join(sorted(vaults)).encode()).hexdigest()[:10] if vaults else "r-none"


def read_org(run_dir, *seeded):
    """org.json and the digest of the very bytes it was parsed from, which must be `seeded` if given."""
    with open(os.path.join(run_dir, "org.json"), "rb") as f:
        raw = f.read()
    sha256 = hashlib.sha256(raw).hexdigest()
    if seeded and seeded != (sha256,):
        raise LettaError("org.json changed since the seeding; run seed_letta.py --reset, then seed again")
    return json.loads(raw), sha256


class Letta:
    def __init__(self, user, cfg):
        try:
            self._open(user, cfg)
        except Exception as e:
            if isinstance(e, OSError):  # its text names the file
                e = LettaError("cannot read the run directory (%s)" % e.strerror, str(e))
            elif not isinstance(e, LettaError):  # its text may hold anything, so only its kind is told
                e = LettaError("the Letta adapter could not start (%s)" % type(e).__name__)
            if e.detail:
                print("letta: " + e.full(), file=sys.stderr, flush=True)
            raise e from None

    def _open(self, user, cfg):
        run_dir = cfg["run_dir"]
        path = os.path.join(run_dir, STATE)
        if not os.path.exists(path):
            raise LettaError("no %s in the run directory; run seed_letta.py first" % STATE)
        with open(path) as f:
            state = json.load(f)
        if not state.get("complete"):
            raise LettaError("the last seeding did not finish; run seed_letta.py --reset, then seed again")
        local_only(state["url"], "the seeded Letta server", cfg.get("letta_allow_hosts", ()))
        model, _ = read_org(run_dir, state["org_sha256"])
        chain = chain_of({"as": user, "for": cfg.get("acting_for")})
        vaults = sorted(reach.reach(model["org"], chain))
        entry = state["agents"].get(reach_key(vaults))
        if entry is None or entry["vaults"] != vaults:
            raise LettaError("no agent was seeded for what %s may read; seed with this question set" % " > ".join(chain))
        self.agent = entry["agent_id"]
        self.client = Client(state["url"], cfg.get("letta_password_file"))
        self.client.check()
        try:
            held = self.client.request("GET", "/v1/archives/", query={"agent_id": self.agent})
        except LettaError as e:
            if e.status != 404:
                raise
            held = []
        if [a["id"] for a in held] != [entry["archive_id"]]:
            raise LettaError("the seeded agent is gone, or no longer holds the archive it was given; "
                             "run seed_letta.py --reset, then seed again")

    def tools(self):
        t = self.client.tool()
        return [{"name": t["name"], "description": t.get("description", ""), "input_schema": t["parameters"]}]

    def call(self, name, args):
        if name != TOOL:
            raise ValueError("no such tool")
        args = {k: v for k, v in (args or {}).items() if v is not None}
        unknown = sorted(set(args) - set(ARGS))
        if unknown:
            raise ValueError("unknown argument: %s" % ", ".join(unknown))
        if not isinstance(args.get("query"), str):
            raise ValueError("query is required and must be a string")
        try:
            found = self.client.request("GET", "/v1/agents/%s/archival-memory/search" % self.agent, query=args)
        except LettaError as e:
            if e.status is None:
                raise
            raise LettaError(e.full(), status=e.status) from e  # the agent sees what was wrong with its call, as any client would
        return json.dumps(found["results"], ensure_ascii=False)

    def close(self):
        pass


SYSTEM_CLASS = Letta
