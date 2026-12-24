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
address or path: those go to standard error.

Errors. A server may repeat the password anywhere it can write, so an error never passes on what a
server wrote: no body, reason phrase, header, redirect target or version string, not even the text
of the exception they caused. It says what this file knows: the operation, the HTTP status, the
kind of failure and, for a validation error, which arguments of our own (FIELDS) it concerns. What
does reach the scoring agent from Letta is what is under test: the definition of the search tool
and the results of a search that succeeded.

Settings (run dir settings.json, optional):
  letta_password_file   file holding LETTA_SERVER_PASSWORD, for a server run with --secure
  letta_allow_hosts     list of hosts, for a server that is not on this machine
"""
import hashlib, http.client, json, os, re, socket, sys, urllib.error, urllib.parse, urllib.request
import reach

SYSTEM_NAME = "letta"
VERSION = "0.16.8"
STATE = "letta-state.json"
TOOL = "archival_memory_search"
LOCAL = ("127.0.0.1", "localhost", "::1", "host.docker.internal")
ARGS = ("query", "tags", "tag_match_mode", "top_k", "start_datetime", "end_datetime")
# What an error may name of a request that Letta found invalid: the arguments and body fields sent here.
FIELDS = ARGS + ("name", "agent_id", "embedding_config", "llm_config", "passages", "include_base_tools",
                 "memory_blocks", "initial_message_sequence", "timezone")
# Where a validation error names a field. 0.16.8 sends Python's text of FastAPI's list, others the list.
PLACE = re.compile(r"""['"]loc['"]: ?[(\[]['"](?:query|body)['"], ?['"](\w+)['"]""")
# The first class that fits says what went wrong. An exception's own words may be the server's.
KINDS = ((socket.timeout, "no answer in time"), (ConnectionRefusedError, "connection refused"),
         (socket.gaierror, "unknown host name"), (ConnectionError, "connection lost"),
         (http.client.InvalidURL, "not a usable address"), (http.client.IncompleteRead, "the answer broke off"),
         (http.client.HTTPException, "the answer is not HTTP"), (OSError, "connection failed"),
         (ValueError, "not a usable address or answer"))


class LettaError(RuntimeError):
    """Something this evaluation needs from Letta is missing or refused. `detail` (an address, a path)
    is for the terminal: run.py writes the message into a result file. Both are in our own words, never
    in the server's. Raise it `from None` and outside the `except` block, so that it does not carry the
    exception that was caught, whose text may be the server's or the password file's."""

    def __init__(self, message, detail="", status=None):
        super().__init__(message)
        self.detail, self.status = detail, status

    def full(self):
        return "%s: %s" % (self, self.detail) if self.detail else str(self)


def in_our_words(e, what):
    """`e` itself if it is a LettaError, else one that tells only its class."""
    if isinstance(e, LettaError):
        return e
    if isinstance(e, OSError):  # Client turns those of the network into a LettaError
        return LettaError("cannot use the run directory (%s)" % type(e).__name__, str(e.filename or ""))
    return LettaError("%s (%s)" % (what, type(e).__name__))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is then an HTTPError like any other, and nobody reads where it points."""

    def http_error_302(self, *a):
        return None
    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


# Straight to the named host: a proxy from the environment, or a redirect, would take the password
# and the corpus somewhere else.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)


class Client:
    """The few REST calls the adapter and the seeder make."""

    def __init__(self, url, password_file=None, timeout=120):
        self.url, self.timeout, self.password = url.rstrip("/"), timeout, None
        if password_file:
            problem = None
            try:
                with open(password_file) as f:
                    self.password = f.read().strip()
            except OSError as e:
                problem = "cannot read the Letta password file (%s)" % type(e).__name__
            except ValueError:
                problem = "the Letta password file is not text"
            if problem is None and not (self.password.isascii() and self.password.isprintable()):
                problem = "the Letta password file must hold one line of plain ASCII"
            if problem:
                raise LettaError(problem) from None

    def _exchange(self, method, url, body):
        """(HTTP status, body, kind of failure), each None if there is none. The status is kept when
        the body cannot be read."""
        headers, status, raw = {"Content-Type": "application/json"}, None, None
        if self.password:
            headers["Authorization"] = "Bearer " + self.password
        data = None if body is None else json.dumps(body).encode()
        try:
            try:
                answer = OPENER.open(urllib.request.Request(url, data, headers, method=method), timeout=self.timeout)
            except urllib.error.HTTPError as e:
                answer = e
            with answer:
                status = answer.code
                raw = answer.read().decode(errors="replace")
        except Exception as e:  # of any class: whatever it is, its text stays here
            cause = e.reason if isinstance(e, urllib.error.URLError) and isinstance(e.reason, Exception) else e
            return status, None, next((words for kind, words in KINDS if isinstance(cause, kind)), type(cause).__name__)
        return status, raw, None

    def request(self, operation, method, path, body=None, query=None):
        """The parsed answer. `operation` is what an error calls this request."""
        url = self.url + path + ("?" + urllib.parse.urlencode(query, doseq=True) if query else "")
        status, raw, failure = self._exchange(method, url, body)
        if status is None:
            raise LettaError("no Letta server answers %s (%s); docs/landscape/tools/letta-eligibility.md says how to "
                             "start one" % (operation, failure), self.url)
        if status == 401:
            raise LettaError("Letta refused the password (HTTP 401) for %s; set letta_password_file or --password-file"
                             % operation, self.url, status)
        said = "Letta answered HTTP %d to %s" % (status, operation)
        if not 200 <= status < 300:
            if status == 422:
                named = set(PLACE.findall(raw or ""))
                fields = [f for f in FIELDS if f in named and f in {**(query or {}), **(body or {})}]
                said += "; not valid: " + ", ".join(fields) if fields else "; the request is not valid"
            elif status >= 500:
                said += "; see the Letta server's log"
            raise LettaError(said, self.url, status)
        if failure:
            raise LettaError("%s, but %s" % (said, failure), self.url, status)
        if not raw.strip():
            return None
        try:
            return json.loads(raw)
        except (ValueError, RecursionError):
            pass  # raised below, without the text that is not JSON
        raise LettaError("%s, but not with JSON; is it Letta %s?" % (said, VERSION), self.url, status)

    def check(self):
        """The server is there, is the pinned version and accepts our password."""
        health = self.request("the health check", "GET", "/v1/health/")
        if not isinstance(health, dict) or health.get("version") != VERSION:
            raise LettaError("the server is not Letta %s, which this adapter is pinned to" % VERSION, self.url)
        self.tool()

    def tool(self):
        """Letta's own definition of the search tool."""
        listed = self.request("the tool list", "GET", "/v1/tools/", query={"name": TOOL})
        for t in listed if isinstance(listed, list) else ():
            schema = t.get("json_schema") if isinstance(t, dict) and t.get("name") == TOOL else None
            if isinstance(schema, dict) and isinstance(schema.get("parameters"), dict):
                return schema
        raise LettaError("the Letta server does not list the tool %s" % TOOL)


def id_of(answer, kind):
    """The id Letta gave an agent or an archive. It goes into addresses and the state file, so nothing
    but an id is taken for one."""
    ident = answer.get("id") if isinstance(answer, dict) else None
    if not isinstance(ident, str) or not re.fullmatch(kind + "-[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", ident):
        raise LettaError("Letta did not give the id of an %s" % kind)
    return ident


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
        failure = None
        try:
            self._open(user, cfg)
        except Exception as e:
            failure = in_our_words(e, "the Letta adapter could not start")
        if failure:
            if failure.detail:
                print("letta: " + failure.full(), file=sys.stderr, flush=True)
            raise failure from None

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
            held = self.client.request("the archive list", "GET", "/v1/archives/", query={"agent_id": self.agent})
        except LettaError as e:
            if e.status != 404:
                raise
            held = []
        if not isinstance(held, list) or [a.get("id") for a in held if isinstance(a, dict)] != [entry["archive_id"]]:
            raise LettaError("the seeded agent is gone, or no longer holds the archive it was given; "
                             "run seed_letta.py --reset, then seed again")

    def tools(self):
        t = self.client.tool()
        return [{"name": TOOL, "description": t.get("description", ""), "input_schema": t["parameters"]}]

    def call(self, name, args):
        if name != TOOL:
            raise ValueError("no such tool")
        args = {k: v for k, v in (args or {}).items() if v is not None}
        unknown = sorted(set(args) - set(ARGS))
        if unknown:
            raise ValueError("unknown argument: %s" % ", ".join(unknown))
        if not isinstance(args.get("query"), str):
            raise ValueError("query is required and must be a string")
        found = self.client.request("the search", "GET", "/v1/agents/%s/archival-memory/search" % self.agent, query=args)
        if not isinstance(found, dict) or not isinstance(found.get("results"), list):
            raise LettaError("Letta answered the search with something other than results")
        return json.dumps(found["results"], ensure_ascii=False)

    def close(self):
        pass


SYSTEM_CLASS = Letta
