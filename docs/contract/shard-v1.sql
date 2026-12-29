-- Exograph contract, version 1: the shard, one SQLite file per repository
-- (index/shards/<repository id>-v1.sqlite).
--
-- Reference for the original Rust package only. The portable release uses
-- index/rattle-v1/ (docs/decisions/2026-12-29-portable-index-reference.md).
--
-- Normative. This file is part of the contract described in docs/CONTRACT.md
-- (section 2.1) and is frozen with it: changing it needs a decision note in
-- docs/decisions/. The original binary and its tests execute this file as it is.
--
-- [name] is the module that fills a table. `state` marks a column outside the
-- rebuild-equality rule. A RESERVED table has its shape fixed for a later
-- stage: it exists from the start and stays empty until then. The indexes are
-- a minimum; adding or dropping one is not a contract change.

CREATE TABLE meta (                    -- repo_id, object_format (sha1 | sha256), parser_set, text_index
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
) STRICT, WITHOUT ROWID;

CREATE TABLE head (                    -- [git] tracked refs; updated last in every ingest transaction
  ref_id     INTEGER PRIMARY KEY,
  ref_name   TEXT    NOT NULL UNIQUE,  -- 'refs/heads/main'
  commit_oid BLOB    NOT NULL,         -- the indexed head: tree, edge and chain rows of this ref describe exactly this commit
  indexed_at INTEGER NOT NULL          -- state
) STRICT;

CREATE TABLE blob (                    -- [text] immutable facts about one file content
  id    INTEGER PRIMARY KEY,           -- also the rowid in blob_text
  oid   BLOB    NOT NULL UNIQUE,
  lang  TEXT,                          -- parser name such as 'rust'; NULL when no language was recognised
  bytes INTEGER NOT NULL,
  lines INTEGER NOT NULL,
  text  INTEGER NOT NULL,              -- 1: in blob_text. 0: skipped (binary, over max_text_bytes or not UTF-8)
  parse TEXT    NOT NULL               -- 'ok' | 'partial' (syntax errors) | 'failed' | 'none' (no parser, or skipped)
) STRICT;

CREATE VIRTUAL TABLE blob_text USING fts5(  -- [text] trigram postings per blob, case-folded; the text itself stays in git
  body, content='', contentless_delete=1, detail=none, tokenize='trigram'
);

CREATE TABLE sym (                     -- [syntax] definitions in one blob
  blob_id    INTEGER NOT NULL REFERENCES blob(id),
  local_id   INTEGER NOT NULL,         -- position in file order, from 0
  parent     INTEGER,                  -- local_id of the enclosing symbol
  kind       TEXT    NOT NULL,         -- function, method, class, struct, enum, interface, trait, module, type, const, var, field, macro
  name       TEXT    NOT NULL,
  qname      TEXT    NOT NULL,         -- names of the enclosing symbols in this blob, outermost first, joined with '.'
  start_line INTEGER NOT NULL,
  end_line   INTEGER NOT NULL,
  start_byte INTEGER NOT NULL,
  end_byte   INTEGER NOT NULL,
  signature  TEXT,                     -- the declaration, whitespace collapsed
  doc_start  INTEGER,                  -- byte span of the doc comment; its text stays in git
  doc_end    INTEGER,
  PRIMARY KEY (blob_id, local_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX sym_name ON sym(name, kind);

CREATE TABLE ref (                     -- [syntax] unresolved references in one blob
  blob_id    INTEGER NOT NULL REFERENCES blob(id),
  local_id   INTEGER NOT NULL,
  kind       TEXT    NOT NULL,         -- call | import | type | route (route literal) | client_url (client URL literal)
  name       TEXT    NOT NULL,         -- the name or literal as written
  enclosing  INTEGER,                  -- sym.local_id that contains it
  line       INTEGER NOT NULL,
  start_byte INTEGER NOT NULL,
  end_byte   INTEGER NOT NULL,
  PRIMARY KEY (blob_id, local_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX ref_name ON ref(name, kind);

CREATE TABLE dep (                     -- [syntax] packages named by a manifest blob
  blob_id   INTEGER NOT NULL REFERENCES blob(id),
  local_id  INTEGER NOT NULL,
  ecosystem TEXT    NOT NULL,          -- cargo, npm, pypi, go, maven, nuget, gem, ...
  role      TEXT    NOT NULL,          -- 'provides' (the manifest declares this package) | 'requires'
  package   TEXT    NOT NULL,
  version   TEXT,                      -- version or constraint as written
  scope     TEXT,                      -- runtime | dev | build | optional
  line      INTEGER,
  PRIMARY KEY (blob_id, local_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX dep_package ON dep(ecosystem, package, role);

CREATE TABLE api (                     -- [syntax] interfaces declared in OpenAPI, proto or framework annotations
  blob_id  INTEGER NOT NULL REFERENCES blob(id),
  local_id INTEGER NOT NULL,
  kind     TEXT    NOT NULL,           -- route | rpc | topic
  role     TEXT    NOT NULL,           -- 'provides' | 'consumes'
  name     TEXT    NOT NULL,           -- '/v1/claims/{}', 'pricing.Pricing/Quote', or a topic name
  method   TEXT,                       -- HTTP method for a route
  source   TEXT    NOT NULL,           -- openapi | proto | annotation
  sym      INTEGER,                    -- sym.local_id of the handler, when known
  line     INTEGER,
  PRIMARY KEY (blob_id, local_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX api_name ON api(kind, name, role);

CREATE TABLE tree (                    -- [git] the files at the head of each tracked ref
  id      INTEGER PRIMARY KEY,
  ref_id  INTEGER NOT NULL REFERENCES head(ref_id),
  path    TEXT    NOT NULL,
  blob_id INTEGER NOT NULL REFERENCES blob(id),
  mode    INTEGER NOT NULL,            -- git file mode, e.g. 33188 (0100644)
  UNIQUE (ref_id, path)
) STRICT;
CREATE INDEX tree_blob ON tree(blob_id);

CREATE TABLE edge (                    -- [syntax] references resolved to definitions at one tracked head
  ref_id   INTEGER NOT NULL REFERENCES head(ref_id),
  src_tree INTEGER NOT NULL REFERENCES tree(id),  -- file holding the reference
  src_ref  INTEGER NOT NULL,                      -- ref.local_id in that file's blob
  dst_tree INTEGER NOT NULL REFERENCES tree(id),  -- file holding the definition
  dst_sym  INTEGER NOT NULL,                      -- sym.local_id in that file's blob
  kind     TEXT    NOT NULL,           -- call | import | type
  resolver TEXT    NOT NULL,           -- scip | import | unique-name | fuzzy
  tier     INTEGER NOT NULL,           -- 1..4, see the table below
  PRIMARY KEY (ref_id, src_tree, src_ref, dst_tree, dst_sym)
) STRICT, WITHOUT ROWID;
CREATE INDEX edge_dst ON edge(ref_id, dst_tree, dst_sym);

CREATE TABLE commits (                 -- [history] one row per commit. Named 'commits' because COMMIT is an SQL keyword
  id              INTEGER PRIMARY KEY, -- also the rowid in commit_text
  oid             BLOB    NOT NULL UNIQUE,
  parents         BLOB    NOT NULL,    -- parent ids concatenated, first parent first; empty for a root commit
  author_name     TEXT    NOT NULL,
  author_email    TEXT    NOT NULL,
  author_time     INTEGER NOT NULL,
  committer_name  TEXT    NOT NULL,
  committer_email TEXT    NOT NULL,
  commit_time     INTEGER NOT NULL,
  subject         TEXT    NOT NULL     -- first line of the message; the body stays in git
) STRICT;
CREATE INDEX commits_time ON commits(commit_time);

CREATE VIRTUAL TABLE commit_text USING fts5(  -- [history] words of commit messages
  subject, body, content='', contentless_delete=1, tokenize='unicode61'
);

CREATE TABLE chain (                   -- [history] first-parent history of each tracked ref
  ref_id    INTEGER NOT NULL REFERENCES head(ref_id),
  ord       INTEGER NOT NULL,          -- 0 at the oldest commit, rising to the head
  commit_id INTEGER NOT NULL REFERENCES commits(id),
  PRIMARY KEY (ref_id, ord)
) STRICT, WITHOUT ROWID;
CREATE UNIQUE INDEX chain_commit ON chain(ref_id, commit_id);

CREATE TABLE change (                  -- [history] tree diff of each commit against its first parent (a root commit against the empty tree), no rename detection
  commit_id INTEGER NOT NULL REFERENCES commits(id),
  path      TEXT    NOT NULL,
  status    TEXT    NOT NULL,          -- A | M | D | T (type change)
  old_blob  BLOB,                      -- git object id of the old content; NULL when added
  new_blob  BLOB,                      -- git object id of the new content; NULL when deleted
  added     INTEGER,                   -- lines; NULL for binary files
  deleted   INTEGER,
  PRIMARY KEY (commit_id, path)
) STRICT, WITHOUT ROWID;
CREATE INDEX change_path ON change(path, commit_id);

CREATE TABLE symkey (                  -- [history] identity of a symbol across commits
  id    INTEGER PRIMARY KEY,
  path  TEXT NOT NULL,
  qname TEXT NOT NULL,
  kind  TEXT NOT NULL,
  UNIQUE (path, qname, kind)
) STRICT;

CREATE TABLE sym_touch (               -- [history] written when a changed hunk overlaps a symbol's span
  commit_id INTEGER NOT NULL REFERENCES commits(id),
  key_id    INTEGER NOT NULL REFERENCES symkey(id),
  touch     TEXT    NOT NULL,          -- A | M | D
  PRIMARY KEY (commit_id, key_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX sym_touch_key ON sym_touch(key_id, commit_id);

CREATE TABLE contrib (                 -- [history] attribution signals found on a commit. No rows means unknown.
  commit_id INTEGER NOT NULL REFERENCES commits(id),
  ord       INTEGER NOT NULL,
  kind      TEXT    NOT NULL,          -- human | ai | mixed | unknown
  name      TEXT,
  email     TEXT,
  tool      TEXT,                      -- agent or tool name as written
  model     TEXT,                      -- 'provider/model' when the signal states one
  signal    TEXT    NOT NULL,          -- co-authored-by | assisted-by | ai-assisted-by | git-ai-note
  tier      INTEGER NOT NULL,          -- 1 line-level record | 2 trailer naming agent and model | 3 free-text trailer
  PRIMARY KEY (commit_id, ord)
) STRICT, WITHOUT ROWID;

CREATE TABLE attr (                    -- [history] line-level attribution, where the repository carries it
  commit_id   INTEGER NOT NULL REFERENCES commits(id),
  path        TEXT    NOT NULL,
  start_line  INTEGER NOT NULL,        -- in the file as of this commit
  end_line    INTEGER NOT NULL,
  contrib_ord INTEGER NOT NULL,        -- contrib(commit_id, ord)
  PRIMARY KEY (commit_id, path, start_line)
) STRICT, WITHOUT ROWID;

CREATE TABLE lineage (                 -- RESERVED [history, later] renames and moves found by the matcher
  commit_id INTEGER NOT NULL REFERENCES commits(id),
  old_key   INTEGER NOT NULL REFERENCES symkey(id),
  new_key   INTEGER NOT NULL REFERENCES symkey(id),
  method    TEXT    NOT NULL,          -- name-kind | body-in-file | body-cross-file
  score     REAL    NOT NULL,          -- 0..1
  PRIMARY KEY (commit_id, old_key, new_key)
) STRICT, WITHOUT ROWID;

CREATE TABLE validity (                -- RESERVED [history, later] when each symbol existed, along the first-parent chain
  key_id    INTEGER NOT NULL REFERENCES symkey(id),
  ref_id    INTEGER NOT NULL REFERENCES head(ref_id),
  from_ord  INTEGER NOT NULL,          -- chain.ord of the commit that introduced it
  to_ord    INTEGER,                   -- chain.ord of the commit that removed it; NULL while present
  from_time INTEGER NOT NULL,
  to_time   INTEGER,
  PRIMARY KEY (key_id, ref_id, from_ord)
) STRICT, WITHOUT ROWID;
