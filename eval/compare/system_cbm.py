"""codebase-memory-mcp 0.12.1 (the checksum-verified Linux arm64 release binary) over stdio.

One persistent container (settings `cbm_container`, default `stage4-cbm-main`) holds a
copy of the eight corpus repositories at /repos/<name> and the index of all eight, built
once before the run with `index_repository` (mode full, project names = repository
names). For each question a fresh MCP server process is started in that container with
`docker exec -i`; the index on disk is the same for every question. The container runs
with no network, the HTTP UI, the watcher and auto-watch are turned off in its config, so
nothing reindexes between questions.

Its advertised tools go to the agent unchanged, except:
- `index_repository`, `delete_project` and `ingest_traces` are hidden (they change the
  index);
- `manage_adr` stays, but only its read modes (`outline`, `get`, `sections`) are let
  through; `update` and `set_sections` are refused. Nothing was written to any ADR: the
  tool keeps one overwritable document per project with no author, so the organisation's
  writes were not seeded.
"""
import subprocess
from systems import McpStdio

SYSTEM_NAME = "cbm"


class Cbm(McpStdio):
    HIDE = ("index_repository", "delete_project", "ingest_traces")
    ADR_READ = ("outline", "get", "sections")

    def __init__(self, user, cfg):
        argv = ["docker", "exec", "-i", cfg.get("cbm_container", "stage4-cbm-main"), "codebase-memory-mcp"]
        McpStdio.__init__(self, argv)

    def call(self, name, args):
        if name in self.HIDE:
            raise ValueError("no such tool")
        if name == "manage_adr" and (args or {}).get("mode", "outline") not in self.ADR_READ:
            raise ValueError("manage_adr is read-only in this evaluation (modes outline, get, sections)")
        return McpStdio.call(self, name, args)


SYSTEM_CLASS = Cbm
