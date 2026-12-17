"""Zoekt (ghcr.io/sourcegraph/zoekt, `zoekt-webserver -rpc`), through its JSON search API.

Zoekt has no MCP server. This adapter is ours, not Zoekt's: a thin MCP-style wrapper
that exposes the webserver's `POST /api/search` as one tool, `search`. It is kept
minimal and faithful to the API: the query string goes to Zoekt unchanged (its own query
language), the options are a direct subset of Zoekt's SearchOptions (NumContextLines,
MaxDocDisplayCount, Whole), and the reply is Zoekt's result with its base64 lines
decoded and laid out as `<repo>/<path>:<line>: text`, in Zoekt's ranking order. Nothing
is added: no reranking, no extra index, no git access.

The index (one shard per repository, default branch HEAD, ctags symbols) is built once
before the run with `zoekt-git-index` over the read-only corpus. Zoekt has no users, so
every question asks the same index.

Settings (run dir settings.json): `zoekt_url` (default http://127.0.0.1:16070).
"""
import base64, json, urllib.request, urllib.error

SYSTEM_NAME = "zoekt"

DESCRIPTION = """Search the code of the indexed repositories with Zoekt (trigram index of each repository's default branch at its head; no history).
The query uses Zoekt's query language:
- bare words or "quoted phrases" match file content; content is a regular expression when written as a regex (e.g. func\\s+Execute)
- file:REGEX restricts to file paths, repo:REGEX to repositories (names: memchr, aho-corasick, click, pflag, cobra, ky, gson, cJSON), lang:go etc. to a language
- sym:NAME matches symbol definitions found by ctags
- case:yes makes it case sensitive; content:X searches content only; -term negates; "a or b" for alternatives; terms are ANDed
Results: <repo>/<path>:<line>: text, ranked by Zoekt. Set context_lines to see lines around each match, or whole=true to get the whole content of the matching files (use with a narrow query such as repo:cobra file:^command\\.go$)."""


class Zoekt:
    def __init__(self, user, cfg):
        self.url = cfg.get("zoekt_url", "http://127.0.0.1:16070").rstrip("/") + "/api/search"

    def tools(self):
        return [{"name": "search", "description": DESCRIPTION, "input_schema": {
            "type": "object", "required": ["query"], "properties": {
                "query": {"type": "string", "description": "Zoekt query"},
                "context_lines": {"type": "integer", "description": "lines of context before and after each match (NumContextLines), default 0"},
                "max_files": {"type": "integer", "description": "most files to return (MaxDocDisplayCount), default 50"},
                "whole": {"type": "boolean", "description": "return the whole content of each matching file (Whole)"}}}}]

    def call(self, name, a):
        if name != "search":
            raise ValueError("no such tool")
        opts = {"NumContextLines": int(a.get("context_lines") or 0), "MaxDocDisplayCount": int(a.get("max_files") or 50),
                "Whole": bool(a.get("whole"))}
        body = json.dumps({"Q": a["query"], "Opts": opts}).encode()
        try:
            r = json.loads(urllib.request.urlopen(urllib.request.Request(self.url, body, {"Content-Type": "application/json"}), timeout=60).read())
        except urllib.error.HTTPError as e:
            raise RuntimeError("zoekt HTTP %d: %s" % (e.code, e.read().decode(errors="replace")[:500]))
        if r.get("Error"):
            raise RuntimeError(str(r["Error"]))
        res = r.get("Result") or {}
        files = res.get("Files") or []
        d = lambda s: base64.b64decode(s or "").decode(errors="replace")
        out = ["%d matches in %d files (showing %d files)" % (res.get("MatchCount", 0), res.get("FileCount", 0), len(files))]
        for f in files:
            where = "%s/%s" % (f.get("Repository"), f.get("FileName"))
            if opts["Whole"] and f.get("Content"):
                out.append("== %s ==" % where)
                out += ["%d\t%s" % (i, l) for i, l in enumerate(d(f["Content"]).split("\n"), 1)]
                continue
            for m in f.get("LineMatches") or []:
                if m.get("FileName"):
                    out.append("%s (file name matches)" % where)
                    continue
                n = m.get("LineNumber", 0)
                before = d(m.get("Before")).split("\n")[:-1] if m.get("Before") else []
                after = d(m.get("After")).split("\n")[:-1] if m.get("After") else []
                for i, l in enumerate(before):
                    out.append("%s:%d- %s" % (where, n - len(before) + i, l))
                out.append("%s:%d: %s" % (where, n, d(m.get("Line")).rstrip("\n")))
                for i, l in enumerate(after):
                    out.append("%s:%d- %s" % (where, n + 1 + i, l))
        return "\n".join(out) if files else "no matches"

    def close(self):
        pass


SYSTEM_CLASS = Zoekt
