"""PipesHub on comparison set 2 (orggen.py's organisation), as a system under test.

The same adapter as system_pipeshub.py (its built-in MCP endpoint, the asking identity's
own token, write tools hidden, `pipeshub_chat` kept), with settings from the run dir's
settings.json. The seeding scripts (setup2.py, seed2_pipeshub.py, push_corpus.py, ...) are
kept in eval/compare/pipeshub2/; they work on the directory they sit in (org.json,
state.json, secrets/, logs/), so copy them into the run dir and run them there. Since
stage 5 each document carries the event's date as its file last-modified time (shown by
PipesHub as the record's date) and "Date:", "Chain:" and "Supersedes:" header lines.

Identities: a person asks with their personal access token, an agent with its service
account's service token. PipesHub has no way for an agent to act for a person, so a
question asked by an agent for someone (`acting_for`) runs as the agent alone, as
ExographV2 would without `--for`.

Settings (run dir settings.json):
  pipeshub_url          e.g. http://127.0.0.1:13000
  pipeshub_tokens       {"<identity>": "<path to token file>", ...}
  pipeshub_call_log     optional JSONL file: one line per tool call (user, tool, seconds)
"""
from system_pipeshub import PipesHub

SYSTEM_NAME = "pipeshub2"


class PipesHub2(PipesHub):
    pass


SYSTEM_CLASS = PipesHub2
