-- Exograph contract, version 1: the catalog, one SQLite file per root
-- (index/catalog-v1.sqlite).
--
-- Reference for the original Rust package only. The portable release uses
-- index/rattle-v1/ (docs/decisions/2026-12-29-portable-index-reference.md).
--
-- Normative. This file is part of the contract described in docs/CONTRACT.md
-- (section 2.2) and is frozen with it: changing it needs a decision note in
-- docs/decisions/. The original binary and its tests execute this file as it is.
--
-- [name] is the module that fills a table. `state` marks a column outside the
-- rebuild-equality rule. A RESERVED table has its shape fixed for a later
-- stage: it exists from the start and stays empty until then. The indexes are
-- a minimum; adding or dropping one is not a contract change.

CREATE TABLE meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
) STRICT, WITHOUT ROWID;

CREATE TABLE repo (                    -- [git]
  id           INTEGER PRIMARY KEY,
  name         TEXT NOT NULL UNIQUE,   -- repository id
  url          TEXT NOT NULL,
  derived_head BLOB                    -- head of the first tracked ref that xedge, identity and owner rows were derived from
) STRICT;

CREATE TABLE repo_ref (                -- [git] copy of each shard's head table, plus what the poller last saw
  repo_id      INTEGER NOT NULL REFERENCES repo(id),
  ref_name     TEXT    NOT NULL,
  indexed_head BLOB,                   -- the shard's head table is authoritative
  indexed_at   INTEGER,                -- state
  remote_head  BLOB,                   -- state: last ls-remote answer
  checked_at   INTEGER,                -- state
  behind_since INTEGER,                -- state: when remote_head first differed from indexed_head; NULL while equal
  PRIMARY KEY (repo_id, ref_name)
) STRICT, WITHOUT ROWID;

CREATE TABLE xedge (                   -- [syntax] cross-repository edges, derived from dep, api and ref rows
  src_repo INTEGER NOT NULL REFERENCES repo(id),  -- the consumer
  dst_repo INTEGER NOT NULL REFERENCES repo(id),  -- the provider
  kind     TEXT    NOT NULL,           -- package | schema | route
  name     TEXT    NOT NULL,           -- package, service or route name
  src_path TEXT    NOT NULL,           -- manifest or call site in the consumer
  src_line INTEGER NOT NULL,           -- 0 when the edge is not tied to a line
  dst_path TEXT,                       -- declaring file in the provider
  dst_line INTEGER,
  resolver TEXT    NOT NULL,           -- see the tier table above
  tier     INTEGER NOT NULL,
  PRIMARY KEY (src_repo, dst_repo, kind, name, src_path, src_line)
) STRICT, WITHOUT ROWID;
CREATE INDEX xedge_dst ON xedge(dst_repo, kind, name);

CREATE TABLE identity (                -- [history] person resolution from each repository's .mailmap
  repo_id         INTEGER NOT NULL REFERENCES repo(id),
  email           TEXT    NOT NULL,    -- as written in commits, lowercased
  canonical_name  TEXT    NOT NULL,
  canonical_email TEXT    NOT NULL,
  PRIMARY KEY (repo_id, email)
) STRICT, WITHOUT ROWID;

CREATE TABLE owner (                   -- [history] CODEOWNERS; the last matching pattern wins
  repo_id INTEGER NOT NULL REFERENCES repo(id),
  ord     INTEGER NOT NULL,            -- line order in the file
  pattern TEXT    NOT NULL,
  owner   TEXT    NOT NULL,            -- '@org/team', '@user' or an email; one row per owner
  PRIMARY KEY (repo_id, ord, owner)
) STRICT, WITHOUT ROWID;

-- Version 2 (section 7.2): a root holds several vaults, and every vault table is
-- keyed by the vault as well. A note row names its vault; obs, rel and link rows
-- reach it through note_id; author, write and write_read rows carry it themselves.
-- A schema-1 root has one vault, 'person/<principal>'.
CREATE TABLE note (                    -- [vault] every Markdown file in every vault, outside directories whose name starts with '.'
  id       INTEGER PRIMARY KEY,        -- also the rowid in note_text; given in (vault, path) order
  vault    TEXT    NOT NULL,           -- vault id: 'org', 'team/<name>', 'person/<name>', 'agent/<name>'
  path     TEXT    NOT NULL,           -- relative to the vault
  title    TEXT    NOT NULL,           -- frontmatter title, else the first heading, else the file name
  type     TEXT,                       -- frontmatter type
  layer    TEXT    NOT NULL,           -- 'source' (under sources/) | 'derived'
  author   TEXT,                       -- frontmatter author, a legacy name
  checksum BLOB    NOT NULL,           -- SHA-256 of the file's bytes
  lines    INTEGER NOT NULL,
  UNIQUE (vault, path)
) STRICT;

CREATE VIRTUAL TABLE note_text USING fts5(  -- [vault] words of notes; the text itself stays in the vault
  title, body, content='', contentless_delete=1, tokenize='unicode61'
);

-- Version 2 (section 7.5) replaced `principal` with `actor`, `chain`, `owners` and
-- `identity_trust`, and `agent` now holds the actor's name. Version 1 records are stored
-- as they are presented: a chain of one (section 7.5, `authors::present_v1` in the code).
CREATE TABLE author (                  -- [vault] author records, plus implicit ones for legacy names and for unknown, per vault
  vault          TEXT NOT NULL,        -- the vault whose .exograph/authors holds the record, or whose lines name the implicit author
  id             TEXT NOT NULL,        -- 8 hex digits (sections 5.1 and 7.5)
  kind           TEXT NOT NULL,        -- human | ai | mixed | unknown
  agent          TEXT NOT NULL,        -- the actor's name, as a line's stamp writes it
  actor          TEXT NOT NULL,        -- 'person:<name>' or 'agent:<name>'
  chain          TEXT NOT NULL,        -- 'person:alice > agent:alice-assistant'
  owners         TEXT NOT NULL,        -- 'agent:alice-assistant=person:alice; ...', '' when none
  identity_trust TEXT NOT NULL,        -- credential | local
  model         TEXT,
  model_trust   TEXT,                  -- configured | client-reported
  harness       TEXT,
  harness_trust TEXT,
  origin        TEXT NOT NULL,         -- 'record' (a file under authors/) | 'implicit'
  PRIMARY KEY (vault, id)
) STRICT, WITHOUT ROWID;

CREATE TABLE write (                   -- [vault] one row per note_append call, from the write log of each vault
  vault     TEXT    NOT NULL,          -- the vault written: the one whose log holds the entry
  id        TEXT    NOT NULL,          -- '<session>.<n>'
  author_id TEXT    NOT NULL,          -- author(vault, id)
  session   TEXT    NOT NULL,
  time      INTEGER NOT NULL,
  note_path TEXT    NOT NULL,
  n_lines   INTEGER NOT NULL,
  PRIMARY KEY (vault, id)
) STRICT, WITHOUT ROWID;

CREATE TABLE write_read (              -- [vault] the read-set of each write
  vault      TEXT    NOT NULL,         -- the vault of the write
  write_id   TEXT    NOT NULL,         -- write(vault, id)
  ord        INTEGER NOT NULL,
  kind       TEXT    NOT NULL,         -- code | commit | note | tool
  target     TEXT    NOT NULL,         -- code:// anchor; note path; or tool name
  pin        TEXT,                     -- note: checksum when served. tool: number of calls
  note_vault TEXT,                     -- note: the vault of the note served; NULL for the other kinds
  PRIMARY KEY (vault, write_id, ord)
) STRICT, WITHOUT ROWID;
CREATE INDEX write_read_target ON write_read(kind, target);

CREATE TABLE obs (                     -- [vault] one row per observation line in a derived note
  note_id    INTEGER NOT NULL REFERENCES note(id),
  line       INTEGER NOT NULL,
  line_id    TEXT    NOT NULL,         -- 12 hex digits (section 4.4)
  category   TEXT    NOT NULL,
  provenance TEXT,                     -- stated | inferred | hunch; NULL when the line has no tag (a defect)
  author_id  TEXT    NOT NULL,         -- author(vault of the note, id)
  by_date    TEXT,                     -- date in the stamp: when it was written
  obs_date   TEXT,                     -- date at the end of the line: when it was true or said
  valid_from TEXT,                     -- YYYY-MM-DD, inclusive: from @effective, else from obs_date
  valid_to   TEXT,                     -- YYYY-MM-DD, exclusive: from @effective, else from a superseding line; NULL when open
  write_id   TEXT,                     -- write(vault of the note, id); NULL when the line was not written through note_append
  PRIMARY KEY (note_id, line)
) STRICT, WITHOUT ROWID;
CREATE INDEX obs_line_id ON obs(line_id);
CREATE INDEX obs_author ON obs(author_id);

CREATE TABLE rel (                     -- [vault] every pointer from a note to a note
  note_id    INTEGER NOT NULL REFERENCES note(id),
  line       INTEGER NOT NULL,
  ord        INTEGER NOT NULL,         -- position within the line
  type       TEXT    NOT NULL,         -- relation type as written | src | mentions | endorses | supersedes | contradicts
  target     TEXT    NOT NULL,         -- link target as written
  to_note    INTEGER REFERENCES note(id),  -- NULL when the target does not resolve
  to_line_id TEXT,                     -- for [[Title#^line-id]] pointers
  at         TEXT,                     -- src only: 'm12', a date, or 'p.41'
  PRIMARY KEY (note_id, line, ord)
) STRICT, WITHOUT ROWID;
CREATE INDEX rel_to ON rel(to_note, type);

CREATE TABLE link (                    -- [vault] every code:// anchor in a note
  note_id    INTEGER NOT NULL REFERENCES note(id),
  line       INTEGER NOT NULL,
  ord        INTEGER NOT NULL,
  repo       TEXT    NOT NULL,         -- repository id as written
  repo_id    INTEGER REFERENCES repo(id),  -- NULL when that repository is not mirrored
  path       TEXT    NOT NULL,         -- '' for a whole-commit anchor
  fragment   TEXT,                     -- symbol qname or 'L10-L42'; NULL for a whole file
  commit_oid BLOB    NOT NULL,         -- the pinned commit
  drift      TEXT    NOT NULL,         -- none | changed | gone | unresolved (section 4.3)
  basis      TEXT    NOT NULL,         -- what was compared: symbol | lines | blob
  drift_head BLOB,                     -- the head commit the flag was computed against
  PRIMARY KEY (note_id, line, ord)
) STRICT, WITHOUT ROWID;
CREATE INDEX link_target ON link(repo_id, path);

CREATE TABLE vec (                     -- RESERVED [embed] a ranking signal only; empty until the embeddings stage
  owner_kind TEXT    NOT NULL,         -- 'sym' | 'obs'
  owner_key  BLOB    NOT NULL,         -- sym: blob object id and local_id. obs: note checksum and line_id
  model      TEXT    NOT NULL,
  dim        INTEGER NOT NULL,
  embedding  BLOB    NOT NULL,         -- dim little-endian 32-bit floats
  PRIMARY KEY (owner_kind, owner_key, model)
) STRICT, WITHOUT ROWID;
