"""Read-only destination vault identification and reader-policy resolution.

Python 3.11 or later on POSIX, standard library only. Mirrors Exograph's schema-2 config
rules (`exo_config`) and reach rules (`exo_access`, Contract 7.1-7.4). Unknown, missing,
malformed, or unrecognized reader policies are always reported as unresolved, never as
private.

When authorized, the destination vault file descriptor is opened directly relative to
the same `root_fd` from which `exograph.toml` was read (using `O_DIRECTORY | O_NOFOLLOW`
and descriptor-based exact spelling checks), so policy and vault contents are bound to
the exact same root directory object.

A root that lies in the `vaults/` of another root is read by that root's readers too. Its
vaults are reported as unresolved, and a caller named with `--as` is refused, because one
root's `exograph.toml` cannot say who the other lets in. With `--as`, the collection is
opened here as well, and only where the caller's reach covers it: it is reached folder by
folder from the top, and the walk stops before the first folder that is not the caller's.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat
import tomllib
import unicodedata

from titles import (
    ancestry,
    enters_managed_vaults,
    holds_config,
    open_plain_directory,
    reject_parent_traversal,
    rust_strip,
    served_folder_name,
)

MAX_CHAIN_LEN = 8
MAX_U64 = (1 << 64) - 1

_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)

_NAME_RE = re.compile(r"^[a-z0-9][A-Za-z0-9-]*$")
_VAULT_KINDS = ("org", "team", "person", "agent")
_TOP_LEVEL_KEYS = frozenset(
    {"schema", "organisation", "index", "fetch", "hosted", "repo", "people", "agents", "legacy"}
)
_AGENT_KEYS = frozenset({"kind", "owner", "teams", "ceiling", "model", "harness"})
_PERSON_KEYS = frozenset({"teams"})
_INDEX_KEYS = frozenset({"max_text_bytes"})
_FETCH_KEYS = frozenset({"poll_seconds"})
_HOSTED_KEYS = frozenset({"commit_seconds"})
_REPO_KEYS = frozenset({"url", "refs", "id"})
_LEGACY_KINDS = frozenset({"human", "ai", "mixed", "unknown"})


def is_name(name: str) -> bool:
    """Contract 4.2 identity/team name rule (`exo_access::identity::is_name`)."""
    return isinstance(name, str) and bool(_NAME_RE.fullmatch(name))


def parse_identity(text: str) -> tuple[str, str] | None:
    """Parse `person:<name>`, `agent:<name>`, or `team:<name>`."""
    if not isinstance(text, str) or ":" not in text:
        return None
    kind, name = text.split(":", 1)
    if kind not in ("person", "agent", "team") or not is_name(name):
        return None
    return kind, name


def format_identity(identity: tuple[str, str]) -> str:
    return f"{identity[0]}:{identity[1]}"


def parse_chain(as_flag: str, for_flags: list[str]) -> list[tuple[str, str]]:
    """Parse `--as` and repeatable `--for` flags into an identity chain (Contract 7.4).

    Uses Rust whitespace trimming (`rust_strip`) and enforces `Chain::MAX_LEN = 8`.
    """
    parts: list[str] = []
    for item in for_flags:
        segments = [rust_strip(seg) for seg in item.split(">")]
        if not segments or any(not seg for seg in segments):
            raise ValueError("empty identity in --for chain")
        parts.extend(segments)
    actor_text = rust_strip(as_flag)
    if not actor_text:
        raise ValueError("--as identity cannot be empty")
    parts.append(actor_text)

    if len(parts) > MAX_CHAIN_LEN:
        raise ValueError(f"caller chain has {len(parts)} identities; maximum is {MAX_CHAIN_LEN}")

    chain: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for part in parts:
        ident = parse_identity(part)
        if ident is None:
            raise ValueError(f"invalid identity {part!r}; expected person:<name> or agent:<name>")
        if ident[0] == "team":
            raise ValueError(f"{part} is a team, and a team never acts")
        if ident in seen:
            raise ValueError(f"identity {part} appears twice in the caller chain")
        seen.add(ident)
        chain.append(ident)
    for delegate in chain[1:]:
        if delegate[0] != "agent":
            raise ValueError(
                f"only an agent may act after the first identity, not {format_identity(delegate)}"
            )
    return chain


@dataclass(frozen=True)
class AgentEntry:
    name: str
    kind: str
    owner: tuple[str, str]
    teams: tuple[str, ...]
    ceiling: frozenset[str]


@dataclass(frozen=True)
class OrgConfig:
    organisation: str
    people: dict[str, tuple[str, ...]]
    agents: dict[str, AgentEntry]
    teams: frozenset[str]
    hosted_configured: bool

    def owner_of(self, agent_name: str) -> tuple[str, str] | None:
        """Current owner of `agent_name`, or None if unknown or suspended (Contract 7.1)."""
        entry = self.agents.get(agent_name)
        if entry is None:
            return None
        owner_kind, owner_name = entry.owner
        if owner_kind == "person" and owner_name not in self.people:
            if entry.teams:
                return ("team", entry.teams[0])
            return None
        return entry.owner

    def teams_of(self, identity: tuple[str, str]) -> tuple[str, ...]:
        kind, name = identity
        if kind == "person":
            return self.people.get(name, ())
        if kind == "agent":
            entry = self.agents.get(name)
            return entry.teams if entry is not None else ()
        return ()

    def is_member(self, team: str, identity: tuple[str, str]) -> bool:
        return team in self.teams_of(identity)

    def may_act_for(self, agent_name: str, first: tuple[str, str]) -> bool:
        """Contract 7.1 and 7.3: whether `agent_name` may act after `first`."""
        owner = self.owner_of(agent_name)
        if owner is None:
            return False
        if owner[0] == "team":
            return self.is_member(owner[1], first)
        return first[0] == "person" and owner == first

    def reach(self, chain: list[tuple[str, str]]) -> tuple[frozenset[str], frozenset[str]] | None:
        """Return `(read_vaults, write_vaults)` for `chain`, or None if refused (Contract 7.3)."""
        if not chain or len(chain) > MAX_CHAIN_LEN:
            return None
        if len(set(chain)) != len(chain):
            return None
        for kind, name in chain:
            if kind == "person":
                if name not in self.people:
                    return None
            elif kind == "agent":
                if self.owner_of(name) is None:
                    return None
            else:
                return None

        first = chain[0]
        read: set[str] = {"org"}
        write: set[str] = {"org"}
        for team in self.teams_of(first):
            vid = f"team/{team}"
            read.add(vid)
            write.add(vid)
        if first[0] == "person":
            vid = f"person/{first[1]}"
            read.add(vid)
            write.add(vid)
            for agent in self.agents.values():
                owner = self.owner_of(agent.name)
                if owner is None:
                    continue
                if owner == first or (owner[0] == "team" and self.is_member(owner[1], first)):
                    read.add(f"agent/{agent.name}")
        elif first[0] == "agent":
            vid = f"agent/{first[1]}"
            read.add(vid)
            write.add(vid)
        else:
            return None

        for delegate in chain[1:]:
            if delegate[0] != "agent" or not self.may_act_for(delegate[1], first):
                return None
            entry = self.agents.get(delegate[1])
            if entry is None:
                return None
            ceiling = entry.ceiling
            read = {v for v in read if _vault_kind_of(v) in ceiling}
            write = {v for v in write if _vault_kind_of(v) in ceiling}

        return frozenset(read), frozenset(write)


def _vault_kind_of(vault_id: str) -> str:
    if vault_id == "org":
        return "org"
    return vault_id.split("/", 1)[0]


def _is_u64(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_U64


def _is_nonempty_trimmed_single_line(value: object) -> bool:
    """Match `exo_config::config::single_line` (for `organisation`)."""
    return isinstance(value, str) and bool(rust_strip(value)) and "\n" not in value


def _is_nonempty_raw_single_line(value: object) -> bool:
    """Match `exo_config::config::bad_line` (for `model` and `harness`: non-empty, no LF)."""
    return isinstance(value, str) and bool(value) and "\n" not in value


def _is_local_path(url: str) -> bool:
    """Match `exo_config::config::is_local_path`."""
    if "://" in url:
        return False
    colon = url.find(":")
    slash = url.find("/")
    if colon >= 0 and slash >= 0:
        return colon > slash
    if colon >= 0:
        return False
    return True


def _unusable_repo_id(repo_id: str) -> str | None:
    """Match `exo_config::config::unusable_id`."""
    if not repo_id:
        return "it is empty"
    for ch in repo_id:
        if unicodedata.category(ch) == "Cc" or ch == "\\":
            return "it holds a control character or a backslash"
    for seg in repo_id.split("/"):
        if seg in ("", ".", ".."):
            return "it has an empty, '.' or '..' segment"
        if seg.startswith("-"):
            return "a segment starts with '-'"
    return None


def _ascii_lower(text: str) -> str:
    """ASCII-only lowercasing matching Rust's `str::to_ascii_lowercase()`."""
    return "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in text)


def _repo_id_from_url(url: str) -> str | None:
    """Match `exo_config::config::repo_id_from_url`."""
    trimmed = rust_strip(url)
    if not trimmed:
        return None
    if trimmed.startswith("file://"):
        rest = trimmed[len("file://") :]
        path = rest[len("localhost") :] if rest.startswith("localhost") else rest
        host = "localhost"
    elif "://" in trimmed:
        _, rest = trimmed.split("://", 1)
        if "/" in rest:
            authority, path = rest.split("/", 1)
        else:
            authority, path = rest, ""
        host_port = authority.rsplit("@", 1)[-1]
        if host_port.startswith("["):
            host = host_port[1:].split("]", 1)[0]
        else:
            host = host_port.split(":", 1)[0]
        host = _ascii_lower(host)
    elif _is_local_path(trimmed):
        host = "localhost"
        path = trimmed
    else:
        if ":" in trimmed:
            authority, path = trimmed.split(":", 1)
        else:
            authority, path = trimmed, ""
        host = _ascii_lower(authority.rsplit("@", 1)[-1])
    if not host:
        return None
    segments = [seg for seg in path.split("/") if seg not in ("", ".", "..")]
    joined = "/".join(segments)
    if joined.endswith(".git"):
        joined = joined[: -len(".git")]
    if not joined:
        return None
    return f"{host}/{joined}"


def _check_team_list(value: object, table: str) -> tuple[tuple[str, ...] | None, str | None, str | None]:
    if not isinstance(value, list):
        return None, "invalid_config", f"{table}: teams must be a list of strings"
    seen: list[str] = []
    for item in value:
        if not isinstance(item, str) or not is_name(item):
            return None, "invalid_config", f"{table}: invalid team name"
        if item in seen:
            return None, "invalid_config", f"{table}: duplicate team name"
        seen.append(item)
    return tuple(seen), None, None


def _read_config_from_root_fd(root_fd: int) -> tuple[str | None, str | None, str | None]:
    """Read `exograph.toml` relative to an open `root_fd` without following symlinks.

    Matches `exo_config::Config::read()` by reading the complete regular file without an
    artificial 1 MiB size cap.
    """
    flags = os.O_RDONLY | _O_NOFOLLOW | _O_NONBLOCK
    try:
        fd = os.open("exograph.toml", flags, dir_fd=root_fd)
    except FileNotFoundError:
        return None, "missing_config", "exograph.toml is missing"
    except OSError:
        return None, "unreadable_config", "exograph.toml cannot be opened as a plain regular file"
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            return None, "unreadable_config", "exograph.toml is not a readable regular file"
        chunks: list[bytes] = []
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks).decode("utf-8"), None, None
    except (OSError, UnicodeDecodeError):
        return None, "unreadable_config", "exograph.toml cannot be read as UTF-8"
    finally:
        os.close(fd)


def parse_org_config(text: str) -> tuple[OrgConfig | None, str | None, str | None]:
    """Parse and validate schema-2 `exograph.toml`, matching `exo_config::Config::parse`."""
    try:
        data = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, ValueError, TypeError, RecursionError):
        return None, "invalid_config", "exograph.toml is not valid TOML"

    if not isinstance(data, dict):
        return None, "invalid_config", "exograph.toml root must be a table"

    schema = data.get("schema")
    if not isinstance(schema, int) or isinstance(schema, bool) or not (0 <= schema <= (1 << 32) - 1):
        return None, "invalid_config", "exograph.toml is missing integer schema = 2"
    if schema != 2:
        return None, "unsupported_schema", f"exograph.toml declares schema = {schema}; only schema = 2 is supported"

    if "principal" in data or "vault" in data:
        return None, "invalid_config", "principal and [vault] are schema-1 keys, not valid in schema = 2"

    unknown_top = sorted(set(data.keys()) - _TOP_LEVEL_KEYS)
    if unknown_top:
        return (
            None,
            "unknown_policy_key",
            f"exograph.toml contains unrecognized top-level keys: {', '.join(unknown_top)}",
        )

    org_name = data.get("organisation")
    if not _is_nonempty_trimmed_single_line(org_name):
        return None, "invalid_config", "organisation must be a non-empty single line"

    if "index" in data:
        idx = data["index"]
        if not isinstance(idx, dict):
            return None, "invalid_config", "[index] must be a table"
        extra = sorted(set(idx.keys()) - _INDEX_KEYS)
        if extra:
            return None, "unknown_policy_key", f"[index] contains unrecognized keys: {', '.join(extra)}"
        if "max_text_bytes" in idx and not _is_u64(idx["max_text_bytes"]):
            return None, "invalid_config", "[index].max_text_bytes must be a u64 integer"

    if "fetch" in data:
        fetch = data["fetch"]
        if not isinstance(fetch, dict):
            return None, "invalid_config", "[fetch] must be a table"
        extra = sorted(set(fetch.keys()) - _FETCH_KEYS)
        if extra:
            return None, "unknown_policy_key", f"[fetch] contains unrecognized keys: {', '.join(extra)}"
        if "poll_seconds" in fetch and not _is_u64(fetch["poll_seconds"]):
            return None, "invalid_config", "[fetch].poll_seconds must be a u64 integer"

    hosted_configured = False
    if "hosted" in data:
        hosted = data["hosted"]
        if not isinstance(hosted, dict):
            return None, "invalid_config", "[hosted] must be a table"
        extra = sorted(set(hosted.keys()) - _HOSTED_KEYS)
        if extra:
            return None, "unknown_policy_key", f"[hosted] contains unrecognized keys: {', '.join(extra)}"
        if "commit_seconds" in hosted and (not _is_u64(hosted["commit_seconds"]) or hosted["commit_seconds"] < 1):
            return None, "invalid_config", "[hosted].commit_seconds must be a u64 integer >= 1"
        hosted_configured = True

    if "repo" in data:
        repos = data["repo"]
        if not isinstance(repos, list):
            return None, "invalid_config", "[[repo]] must be an array of tables"
        seen_repo_ids: set[str] = set()
        for repo in repos:
            if not isinstance(repo, dict):
                return None, "invalid_config", "[[repo]] entries must be tables"
            extra = sorted(set(repo.keys()) - _REPO_KEYS)
            if extra:
                return None, "unknown_policy_key", f"[[repo]] contains unrecognized keys: {', '.join(extra)}"
            url = repo.get("url")
            if not isinstance(url, str):
                return None, "invalid_config", "[[repo]].url must be a string"
            if "id" in repo:
                repo_id = repo["id"]
                if not isinstance(repo_id, str) or _unusable_repo_id(repo_id) is not None:
                    return None, "invalid_config", "[[repo]].id is not a valid repository id"
            else:
                repo_id = _repo_id_from_url(url)
                if repo_id is None or _unusable_repo_id(repo_id) is not None:
                    return None, "invalid_config", "[[repo]].url does not yield a valid repository id"
            if repo_id in seen_repo_ids:
                return None, "invalid_config", "[[repo]] configures duplicate repository id"
            seen_repo_ids.add(repo_id)
            if "refs" in repo:
                refs = repo["refs"]
                if (
                    not isinstance(refs, list)
                    or not refs
                    or not all(isinstance(r, str) and bool(rust_strip(r)) for r in refs)
                ):
                    return None, "invalid_config", "[[repo]].refs must be a non-empty list of non-blank strings"
                if len(set(refs)) != len(refs):
                    return None, "invalid_config", "[[repo]].refs lists a ref twice"

    if "legacy" in data:
        legacy = data["legacy"]
        if not isinstance(legacy, dict):
            return None, "invalid_config", "[legacy] must be a table"
        for legacy_name, legacy_kind in legacy.items():
            if not isinstance(legacy_name, str) or not isinstance(legacy_kind, str) or legacy_kind not in _LEGACY_KINDS:
                return None, "invalid_config", "[legacy] entries must map names to human, ai, mixed, or unknown"

    people: dict[str, tuple[str, ...]] = {}
    if "people" in data:
        raw_people = data["people"]
        if not isinstance(raw_people, dict):
            return None, "invalid_config", "[people] must be a table"
        for pname, pval in raw_people.items():
            if not is_name(pname):
                return None, "invalid_config", f"[people.{pname}]: invalid identity name"
            if not isinstance(pval, dict):
                return None, "invalid_config", f"[people.{pname}] must be a table"
            extra = sorted(set(pval.keys()) - _PERSON_KEYS)
            if extra:
                return None, "unknown_policy_key", f"[people.{pname}] contains unrecognized keys: {', '.join(extra)}"
            if "teams" in pval:
                teams, err_code, err_detail = _check_team_list(pval["teams"], f"[people.{pname}]")
                if err_code is not None:
                    return None, err_code, err_detail
                assert teams is not None
            else:
                teams = ()
            people[pname] = teams

    agents: dict[str, AgentEntry] = {}
    if "agents" in data:
        raw_agents = data["agents"]
        if not isinstance(raw_agents, dict):
            return None, "invalid_config", "[agents] must be a table"
        for aname, aval in raw_agents.items():
            table = f"[agents.{aname}]"
            if not is_name(aname):
                return None, "invalid_config", f"{table}: invalid identity name"
            if not isinstance(aval, dict):
                return None, "invalid_config", f"{table} must be a table"
            extra = sorted(set(aval.keys()) - _AGENT_KEYS)
            if extra:
                return None, "unknown_policy_key", f"{table} contains unrecognized keys: {', '.join(extra)}"
            kind = aval.get("kind", "ai")
            if not isinstance(kind, str) or kind not in ("human", "ai"):
                return None, "invalid_config", f"{table}: kind must be human or ai"
            if "model" in aval and not _is_nonempty_raw_single_line(aval["model"]):
                return None, "invalid_config", f"{table}: model must be a non-empty single line"
            if "harness" in aval and not _is_nonempty_raw_single_line(aval["harness"]):
                return None, "invalid_config", f"{table}: harness must be a non-empty single line"
            raw_owner = aval.get("owner")
            owner = parse_identity(raw_owner) if isinstance(raw_owner, str) else None
            if owner is None or owner[0] == "agent":
                return None, "invalid_config", f"{table}: owner must be person:<name> or team:<name>"
            if "teams" in aval:
                teams, err_code, err_detail = _check_team_list(aval["teams"], table)
                if err_code is not None:
                    return None, err_code, err_detail
                assert teams is not None
            else:
                teams = ()
            if "ceiling" in aval:
                raw_ceiling = aval["ceiling"]
                if not isinstance(raw_ceiling, list):
                    return None, "invalid_config", f"{table}: ceiling must be a list"
                seen_ceiling: set[str] = set()
                for item in raw_ceiling:
                    if not isinstance(item, str) or item not in _VAULT_KINDS:
                        return None, "unknown_policy_key", f"{table}: ceiling contains unrecognized vault kind"
                    if item in seen_ceiling:
                        return None, "invalid_config", f"{table}: ceiling lists duplicate vault kind"
                    seen_ceiling.add(item)
                ceiling = frozenset(seen_ceiling)
            else:
                ceiling = frozenset(_VAULT_KINDS)
            agents[aname] = AgentEntry(
                name=aname,
                kind=kind,
                owner=owner,
                teams=teams,
                ceiling=ceiling,
            )

    all_teams: set[str] = set()
    for pteams in people.values():
        all_teams.update(pteams)
    for agent in agents.values():
        all_teams.update(agent.teams)

    folded: dict[str, str] = {}
    for kind, names in (("person", sorted(people)), ("agent", sorted(agents)), ("team", sorted(all_teams))):
        for name in names:
            key = _ascii_lower(name)
            if key in folded:
                return (
                    None,
                    "invalid_config",
                    f"identity names must be unique across people, agents, and teams (case-insensitive): {folded[key]} vs {kind}:{name}",
                )
            folded[key] = f"{kind}:{name}"

    for agent in agents.values():
        okind, oname = agent.owner
        if okind == "team" and oname not in all_teams:
            return None, "invalid_config", f"[agents.{agent.name}]: owner team:{oname} is not named by any person or agent"
        if okind == "person" and (oname in agents or oname in all_teams):
            return None, "invalid_config", f"[agents.{agent.name}]: owner person:{oname} collides with an agent or team"

    return (
        OrgConfig(
            organisation=org_name,
            people=people,
            agents=agents,
            teams=frozenset(all_teams),
            hosted_configured=hosted_configured,
        ),
        None,
        None,
    )


def _abs_no_parent_traversal(path: Path) -> Path:
    reject_parent_traversal(path)
    if path.is_absolute():
        return path
    return Path(os.getcwd()) / path


def _locate_vault_lexical(
    vault_path: Path,
    explicit_root: Path | None,
) -> tuple[Path | None, str | None, str, str | None, str | None]:
    """Derive `(root_dir, vault_id, vault_kind, unresolved_code, unresolved_detail)` without stat'ing `vault_path`."""
    lex_vault = _abs_no_parent_traversal(vault_path)
    if explicit_root is not None:
        lex_root = _abs_no_parent_traversal(explicit_root)
        vaults_dir = lex_root / "vaults"
        try:
            rel = lex_vault.relative_to(vaults_dir)
        except ValueError:
            return lex_root, None, "unknown", "vault_outside_root", "destination vault is outside <root>/vaults/"
        parts = rel.parts
        if parts == ("org",):
            return lex_root, "org", "org", None, None
        if len(parts) == 2 and parts[0] in ("team", "person", "agent") and is_name(parts[1]):
            return lex_root, f"{parts[0]}/{parts[1]}", parts[0], None, None
        return (
            lex_root,
            None,
            "unknown",
            "invalid_vault_layout",
            "destination under <root>/vaults/ is not org, team/<name>, person/<name>, or agent/<name>",
        )

    parent = lex_vault.parent
    grandparent = parent.parent
    if lex_vault.name == "org" and parent.name == "vaults":
        return grandparent, "org", "org", None, None
    if parent.name in ("team", "person", "agent") and is_name(lex_vault.name) and grandparent.name == "vaults":
        return grandparent.parent, f"{parent.name}/{lex_vault.name}", parent.name, None, None
    return None, None, "unknown", "missing_config", "destination vault is not inside an Exograph root with exograph.toml"


def _open_vault_relative_to_root(root_fd: int, vault_id: str) -> tuple[int | None, str | None, str | None]:
    """Open `vaults/<vault_id>` step-by-step from `root_fd` with `O_DIRECTORY | O_NOFOLLOW`
    and descriptor-based exact spelling checks (Contract 7.2).
    """
    segments = ["vaults", *vault_id.split("/")]
    cur_fd = root_fd
    owned_fd: int | None = None
    try:
        for idx, seg in enumerate(segments):
            try:
                names = os.listdir(cur_fd)
            except OSError:
                return None, "invalid_directory", "cannot list root vault directory"
            if seg not in names:
                if any(existing.lower() == seg.lower() for existing in names):
                    return None, "vault_case_mismatch", "destination vault path does not match exact on-disk spelling"
                return None, "missing_vault_dir", "destination vault directory does not exist"
            try:
                nxt = os.open(seg, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW, dir_fd=cur_fd)
            except OSError:
                return None, "invalid_directory", "expected a plain directory, without symlinks"
            if owned_fd is not None:
                os.close(owned_fd)
            owned_fd = nxt
            cur_fd = nxt
            if idx == len(segments) - 1:
                result_fd = owned_fd
                owned_fd = None
                return result_fd, None, None
        return None, "invalid_directory", "cannot open destination vault"
    finally:
        if owned_fd is not None:
            os.close(owned_fd)


def _vault_spelled(below_root: list[str]) -> tuple[str, int] | None:
    """The vault id that the folder names below a root spell, and how many names it takes."""
    if below_root[:2] == ["vaults", "org"]:
        return "org", 2
    if len(below_root) >= 3 and below_root[0] == "vaults" and below_root[1] in ("team", "person", "agent"):
        return f"{below_root[1]}/{below_root[2]}", 3
    return None


def _walk_to_source(root_fd: int, read_vaults: frozenset[str], source_dir: Path) -> tuple[int, bool] | None:
    """Walk down to the collection one folder at a time, for a caller with `read_vaults` in
    the root at `root_fd`. Returns its descriptor and whether it lies in that root, or None
    at the first folder that is not the caller's to enter. Nothing in that folder has then
    been opened or listed. Raises `OSError` or `ValueError` where a folder cannot be opened.

    Above the root, and beside it, a folder is the caller's own business unless it is the
    `vaults/` of some root: the caller's identity means nothing there. From the root down,
    the names must spell a vault that the caller reads, as the root holds it on disk. No
    folder below the root may be a root of its own, whatever the vault around it says, and
    below the vault each must be one the server reads. So an outer vault never answers for a
    root or a hidden folder inside it. The root is known by device and inode, and the place
    reached is checked against its ancestors the same way.
    """
    reject_parent_traversal(source_dir)
    path = source_dir if source_dir.is_absolute() else Path(os.getcwd()) / source_dir
    names = list(path.parts[1:])
    root_st = os.fstat(root_fd)
    root_place = (root_st.st_dev, root_st.st_ino)
    flags = os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW

    fd = os.open(path.parts[0], flags)

    def place() -> tuple[int, int]:
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode):
            raise ValueError("expected a plain directory, without symlinks")
        return st.st_dev, st.st_ino

    def enter(name: str) -> None:
        nonlocal fd
        entered = os.open(name, flags, dir_fd=fd)
        left, fd = fd, entered
        os.close(left)

    try:
        inside = place() == root_place
        while names and not inside:
            name = names.pop(0)
            if enters_managed_vaults(fd, name):
                return None
            enter(name)
            inside = place() == root_place

        if inside:
            spelled = _vault_spelled(names)
            if spelled is None or spelled[0] not in read_vaults:
                return None
            vault_id, vault_depth = spelled
            vault_fd, _, _ = _open_vault_relative_to_root(root_fd, vault_id)
            if vault_fd is None:
                return None
            try:
                vault_st = os.fstat(vault_fd)
            finally:
                os.close(vault_fd)
            for depth, name in enumerate(names, start=1):
                if depth > vault_depth and not served_folder_name(name):
                    return None
                enter(name)
                if holds_config(fd):
                    return None
                if depth == vault_depth and place() != (vault_st.st_dev, vault_st.st_ino):
                    return None

        placed = ancestry(fd)
        if placed is None:
            return None
        chain, managing_roots = placed
        if inside:
            if managing_roots != [root_place]:
                return None
        elif managing_roots or root_place in chain:
            return None
        source_fd, fd = fd, -1
        return source_fd, inside
    finally:
        if fd >= 0:
            os.close(fd)


def _open_source_within_reach(
    root_fd: int, read_vaults: frozenset[str], source_dir: Path
) -> tuple[int, bool] | None:
    """Open the collection for a caller. Returns its descriptor, which the caller owns, and
    whether it lies in a vault of the root.

    None when the caller's reach does not cover it, and also when it cannot be opened or
    placed. One answer for all of these: a refusal must not say whether a folder exists.
    """
    try:
        return _walk_to_source(root_fd, read_vaults, source_dir)
    except (OSError, ValueError):
        return None


@dataclass(frozen=True)
class DelegatedReader:
    agent: str
    owner: str
    acting_for: list[str]


@dataclass(frozen=True)
class KnownReaders:
    people: list[str]
    agents: list[str]
    delegated_agents: list[DelegatedReader]


@dataclass(frozen=True)
class AudienceResult:
    vault_id: str | None
    vault_kind: str
    audience_status: str  # "resolved" | "unresolved"
    audience_kind: str  # "personal" | "shared" | "unresolved"
    known_readers: KnownReaders | None
    unresolved_reasons: list[str]
    unresolved_details: list[str]
    policy_source: str  # "exograph.toml" | "missing" | "invalid" | "unrecognized" | "denied"
    vault_access_allowed: bool
    hosted_mode_configured: bool
    credentials_present: bool
    caller_chain: list[str] | None
    vault_fd: int | None = None
    source_fd: int | None = None
    source_managed: bool = False  # the collection lies in a vault of the root


def _compute_known_readers(org: OrgConfig, vault_id: str) -> KnownReaders:
    """Compute direct and delegated readers for `vault_id` under Contract 7.3."""
    vault_kind = _vault_kind_of(vault_id)
    direct_people: list[str] = []
    direct_agents: list[str] = []
    direct_identities: list[tuple[str, str]] = []

    for pname in sorted(org.people):
        ident = ("person", pname)
        reach = org.reach([ident])
        if reach is not None and vault_id in reach[0]:
            direct_people.append(format_identity(ident))
            direct_identities.append(ident)

    for aname in sorted(org.agents):
        ident = ("agent", aname)
        reach = org.reach([ident])
        if reach is not None and vault_id in reach[0]:
            direct_agents.append(format_identity(ident))
            direct_identities.append(ident)

    delegated: list[DelegatedReader] = []
    for aname in sorted(org.agents):
        entry = org.agents[aname]
        owner = org.owner_of(aname)
        if owner is None or vault_kind not in entry.ceiling:
            continue
        acting_for: list[str] = []
        for first in direct_identities:
            if first == ("agent", aname):
                continue
            if org.may_act_for(aname, first):
                acting_for.append(format_identity(first))
        if acting_for:
            delegated.append(
                DelegatedReader(
                    agent=f"agent:{aname}",
                    owner=format_identity(owner),
                    acting_for=sorted(acting_for),
                )
            )

    return KnownReaders(
        people=direct_people,
        agents=direct_agents,
        delegated_agents=delegated,
    )


def resolve_audience(
    vault_path: Path,
    explicit_root: Path | None = None,
    caller_chain: list[tuple[str, str]] | None = None,
    source_dir: Path | None = None,
) -> AudienceResult:
    """Resolve destination vault identity, known readers, and access boundaries.

    When authorized under a root, opens `vault_fd` directly relative to the same `root_fd`
    that provided `exograph.toml` so policy and vault scan refer to the same directory tree.
    Caller owns `AudienceResult.vault_fd` (when not None) and must close it.

    With `caller_chain` and `source_dir`, also opens the collection, once the destination is
    within reach: `AudienceResult.source_fd` is then the caller's to read and to close. A
    collection outside the caller's reach is a refusal with nothing opened for reading.
    """
    caller_names = [format_identity(i) for i in caller_chain] if caller_chain else None
    source_managed = False
    candidate_root, vault_id, vault_kind, loc_code, loc_detail = _locate_vault_lexical(vault_path, explicit_root)

    def unresolved(
        *,
        code: str,
        detail: str,
        policy_source: str,
        access_allowed: bool,
        hosted: bool = False,
        creds: bool = False,
        out_vault_id: str | None = vault_id,
        out_vault_kind: str = vault_kind,
        bound_vault_fd: int | None = None,
        bound_source_fd: int | None = None,
    ) -> AudienceResult:
        return AudienceResult(
            vault_id=out_vault_id,
            vault_kind=out_vault_kind,
            audience_status="unresolved",
            audience_kind="unresolved",
            known_readers=None,
            unresolved_reasons=[code],
            unresolved_details=[detail],
            policy_source=policy_source,
            vault_access_allowed=access_allowed,
            hosted_mode_configured=hosted,
            credentials_present=creds,
            caller_chain=caller_names,
            vault_fd=bound_vault_fd,
            source_fd=bound_source_fd,
            source_managed=source_managed and bound_source_fd is not None,
        )

    root_fd: int | None = None
    if candidate_root is not None:
        try:
            root_fd = open_plain_directory(candidate_root)
        except ValueError:
            root_fd = None

    try:
        credentials_present = False
        if root_fd is not None:
            try:
                os.lstat("credentials", dir_fd=root_fd)
                credentials_present = True
            except OSError:
                credentials_present = False

        if loc_code is not None or root_fd is None or vault_id is None:
            if caller_chain is not None:
                if root_fd is not None:
                    raw_text, read_code, _ = _read_config_from_root_fd(root_fd)
                    if read_code is None and raw_text is not None:
                        org, cfg_code, _ = parse_org_config(raw_text)
                        if cfg_code is None and org is not None:
                            if org.reach(caller_chain) is None:
                                return unresolved(
                                    code="caller_refused",
                                    detail="caller identity chain is not permitted by exograph.toml",
                                    policy_source="denied",
                                    access_allowed=False,
                                    hosted=org.hosted_configured,
                                    creds=credentials_present,
                                    out_vault_id=None,
                                    out_vault_kind="unknown",
                                )
                            return unresolved(
                                code="vault_not_in_caller_reach",
                                detail="destination vault is outside the caller's read reach or does not exist in exograph.toml",
                                policy_source="denied",
                                access_allowed=False,
                                hosted=org.hosted_configured,
                                creds=credentials_present,
                                out_vault_id=None,
                                out_vault_kind="unknown",
                            )
                return unresolved(
                    code=loc_code or "missing_config",
                    detail="destination vault audience and caller authorization cannot be established",
                    policy_source="missing" if (loc_code in (None, "missing_config")) else "invalid",
                    access_allowed=False,
                    creds=credentials_present,
                    out_vault_id=None,
                    out_vault_kind="unknown",
                )
            code = loc_code or "missing_config"
            return unresolved(
                code=code,
                detail=loc_detail or "no exograph.toml found for destination vault",
                policy_source="missing" if code == "missing_config" else "invalid",
                access_allowed=True,
                creds=credentials_present,
            )

        raw_text, read_code, read_detail = _read_config_from_root_fd(root_fd)
        if read_code is not None:
            detail = (
                "exograph.toml could not be read; caller authorization cannot be established"
                if caller_chain is not None
                else (read_detail or "exograph.toml could not be read")
            )
            return unresolved(
                code=read_code,
                detail=detail,
                policy_source="missing" if read_code == "missing_config" else "invalid",
                access_allowed=caller_chain is None,
                creds=credentials_present,
                out_vault_id=None if caller_chain is not None else vault_id,
                out_vault_kind="unknown" if caller_chain is not None else vault_kind,
            )

        assert raw_text is not None
        org, cfg_code, cfg_detail = parse_org_config(raw_text)
        if cfg_code is not None:
            policy_src = "unrecognized" if cfg_code in ("unknown_policy_key", "unsupported_schema") else "invalid"
            detail = (
                "exograph.toml cannot be validated; caller authorization cannot be established"
                if caller_chain is not None
                else (cfg_detail or "exograph.toml could not be validated")
            )
            return unresolved(
                code=cfg_code,
                detail=detail,
                policy_source=policy_src,
                access_allowed=caller_chain is None,
                creds=credentials_present,
                out_vault_id=None if caller_chain is not None else vault_id,
                out_vault_kind="unknown" if caller_chain is not None else vault_kind,
            )

        assert org is not None

        if caller_chain is not None:
            caller_reach = org.reach(caller_chain)
            if caller_reach is None:
                return unresolved(
                    code="caller_refused",
                    detail="caller identity chain is not permitted by exograph.toml",
                    policy_source="denied",
                    access_allowed=False,
                    hosted=org.hosted_configured,
                    creds=credentials_present,
                    out_vault_id=None,
                    out_vault_kind="unknown",
                )
            if vault_id not in caller_reach[0]:
                return unresolved(
                    code="vault_not_in_caller_reach",
                    detail="destination vault is outside the caller's read reach or does not exist in exograph.toml",
                    policy_source="denied",
                    access_allowed=False,
                    hosted=org.hosted_configured,
                    creds=credentials_present,
                    out_vault_id=None,
                    out_vault_kind="unknown",
                )

        # A root in or under the `vaults/` of another root: that root's readers read this
        # vault too, and its `exograph.toml` is not ours to judge a caller by. Unknown
        # ancestry counts the same.
        placed = ancestry(root_fd)
        enclosed = placed is None or bool(placed[1])
        if enclosed and caller_chain is not None:
            return unresolved(
                code="enclosing_root",
                detail="the root lies in the vaults of another Exograph root; caller authorization cannot be established",
                policy_source="denied",
                access_allowed=False,
                hosted=org.hosted_configured,
                creds=credentials_present,
                out_vault_id=None,
                out_vault_kind="unknown",
            )

        bound_vault_fd, open_code, open_detail = _open_vault_relative_to_root(root_fd, vault_id)
        if open_code == "vault_case_mismatch":
            # Contract 7.2: a case-folded alias belongs to another name; never open or scan it.
            return unresolved(
                code="vault_case_mismatch",
                detail=open_detail or "destination vault spelling does not match disk",
                policy_source="denied" if caller_chain is not None else "invalid",
                access_allowed=False,
                hosted=org.hosted_configured,
                creds=credentials_present,
                out_vault_id=None,
                out_vault_kind="unknown",
            )
        if open_code is not None or bound_vault_fd is None:
            raise ValueError(open_detail or "expected a plain directory, without symlinks")

        source_fd: int | None = None
        try:
            if caller_chain is not None and source_dir is not None:
                opened = _open_source_within_reach(root_fd, caller_reach[0], source_dir)
                if opened is not None:
                    source_fd, source_managed = opened
                if source_fd is None:
                    os.close(bound_vault_fd)
                    return unresolved(
                        code="source_not_in_caller_reach",
                        detail="source collection is outside the caller's read reach or cannot be opened",
                        policy_source="denied",
                        access_allowed=False,
                        hosted=org.hosted_configured,
                        creds=credentials_present,
                        out_vault_id=None,
                        out_vault_kind="unknown",
                    )

            if enclosed:
                return unresolved(
                    code="enclosing_root",
                    detail="the root lies in the vaults of another Exograph root, whose readers can read this vault too",
                    policy_source="exograph.toml",
                    access_allowed=True,
                    hosted=org.hosted_configured,
                    creds=credentials_present,
                    bound_vault_fd=bound_vault_fd,
                )

            if vault_kind == "team":
                team_name = vault_id.split("/", 1)[1]
                if team_name not in org.teams:
                    return unresolved(
                        code="unconfigured_team",
                        detail=f"team {team_name!r} is not configured by any person or agent in exograph.toml",
                        policy_source="exograph.toml",
                        access_allowed=True,
                        hosted=org.hosted_configured,
                        creds=credentials_present,
                        bound_vault_fd=bound_vault_fd,
                        bound_source_fd=source_fd,
                    )
            elif vault_kind == "person":
                person_name = vault_id.split("/", 1)[1]
                if person_name not in org.people:
                    return unresolved(
                        code="unconfigured_person",
                        detail=f"person {person_name!r} is not under [people] in exograph.toml",
                        policy_source="exograph.toml",
                        access_allowed=True,
                        hosted=org.hosted_configured,
                        creds=credentials_present,
                        bound_vault_fd=bound_vault_fd,
                        bound_source_fd=source_fd,
                    )
            elif vault_kind == "agent":
                agent_name = vault_id.split("/", 1)[1]
                if agent_name not in org.agents:
                    return unresolved(
                        code="unconfigured_agent",
                        detail=f"agent {agent_name!r} is not under [agents] in exograph.toml",
                        policy_source="exograph.toml",
                        access_allowed=True,
                        hosted=org.hosted_configured,
                        creds=credentials_present,
                        bound_vault_fd=bound_vault_fd,
                        bound_source_fd=source_fd,
                    )
                if org.owner_of(agent_name) is None:
                    return unresolved(
                        code="suspended_agent",
                        detail=f"agent:{agent_name} is suspended (owner departed and no team); vault is sealed until reassigned",
                        policy_source="exograph.toml",
                        access_allowed=True,
                        hosted=org.hosted_configured,
                        creds=credentials_present,
                        bound_vault_fd=bound_vault_fd,
                        bound_source_fd=source_fd,
                    )

            readers = _compute_known_readers(org, vault_id)
            audience_kind = "personal" if vault_kind == "person" else "shared"
            return AudienceResult(
                vault_id=vault_id,
                vault_kind=vault_kind,
                audience_status="resolved",
                audience_kind=audience_kind,
                known_readers=readers,
                unresolved_reasons=[],
                unresolved_details=[],
                policy_source="exograph.toml",
                vault_access_allowed=True,
                hosted_mode_configured=org.hosted_configured,
                credentials_present=credentials_present,
                caller_chain=caller_names,
                vault_fd=bound_vault_fd,
                source_fd=source_fd,
                source_managed=source_managed,
            )
        except BaseException:
            os.close(bound_vault_fd)
            if source_fd is not None:
                os.close(source_fd)
            raise
    finally:
        if root_fd is not None:
            os.close(root_fd)
