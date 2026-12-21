//! `docs/contract/tools-v2.json`, copied as it was when this crate was written (contract
//! 7.6). Rattle's `include_str!` reads only literal paths inside the crate, so the text
//! is here as a constant; `tests::contract::the_copy_is_the_file` compares it byte for
//! byte with the file in the repository when the file is there.
//!
//! To refresh it: replace everything between the two `r##"` and `"##` marks with the
//! file's bytes.

/// The eight tools of contract version 2, as the file has them.
pub const TOOLS_V2_JSON: &str = r##"{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$comment": "Exograph contract, version 2: input schemas of the eight MCP tools for a root of config schema 2 (docs/CONTRACT.md section 7.6). Version 1 (tools-v1.json) plus vault arguments on search, read, links and note_append. Normative. The server inlines $defs before serving a schema.",
  "$defs": {
    "Verbosity": { "type": "string", "enum": ["concise", "detailed"], "default": "concise" },
    "When": { "type": "string", "minLength": 1,
      "description": "Commit, ref or date." },
    "Ref": { "type": "string", "minLength": 1 },
    "Repos": { "type": "array", "items": { "type": "string", "minLength": 1 }, "minItems": 1, "uniqueItems": true },
    "Vault": { "type": "string", "pattern": "^(org|(team|person|agent)/[a-z0-9][a-z0-9-]*)$" },
    "Vaults": { "type": "array", "items": { "type": "string", "minLength": 1 }, "minItems": 1, "uniqueItems": true,
      "description": "Vault ids such as 'team/platform' or 'team/*'. Default: every vault the caller may read." },
    "PathGlob": { "type": "string", "minLength": 1, "maxLength": 1024 },
    "Lines": { "type": "array", "items": { "type": "integer", "minimum": 1 }, "minItems": 2, "maxItems": 2,
      "description": "[first, last], 1-based, inclusive." },
    "AuthorFilter": { "type": "object", "additionalProperties": false, "minProperties": 1,
      "properties": {
        "id":        { "type": "string", "pattern": "^[0-9a-f]{8}$" },
        "kind":      { "type": "string", "enum": ["human", "ai", "mixed", "unknown"] },
        "principal": { "type": "string", "minLength": 1 },
        "agent":     { "type": "string", "minLength": 1 },
        "model":     { "type": "string", "minLength": 1 },
        "person":    { "type": "string", "minLength": 1 }
      } },
    "Limit":  { "type": "integer", "minimum": 1, "maximum": 200, "default": 20 },
    "Cursor": { "type": "string", "minLength": 1 }
  },
  "tools": {
    "search": {
      "description": "Ranked hits over code, notes, commit messages and diffs. Parameters other tools share mean the same there. repo: repository ids such as 'github.com/acme/payments'; default all. ref: a tracked ref; default the repository's first. path: path or glob, relative to the repository or, for notes, the vault; '*' matches inside a segment, '**' across; a directory matches everything under it. as_of, since, until: a commit id, a ref ('main', 'refs/tags/v3.2') or a UTC date ('2026-09-30' or RFC 3339); a bare date includes its whole day as either bound; the response states the commit it resolved to. cursor: from the previous page of the same call. verbosity: concise gives locations and typed fields; detailed adds source text.",
      "annotations": { "readOnlyHint": true, "openWorldHint": false },
      "inputSchema": { "type": "object", "additionalProperties": false, "required": ["query"],
        "properties": {
          "query": { "type": "string", "minLength": 1 },
          "mode":  { "type": "string", "enum": ["words", "literal", "regex"], "default": "words",
            "description": "words: hits holding every word; if none, the notes lines holding the most, marked match: partial. literal: exact substring. regex: matched line by line." },
          "scope": { "type": "array", "items": { "type": "string", "enum": ["code", "notes", "commits", "diffs"] }, "minItems": 1, "uniqueItems": true,
            "default": ["code", "notes"] },
          "case_sensitive": { "type": "boolean", "default": false },
          "repo":   { "$ref": "#/$defs/Repos" },
          "vault":  { "$ref": "#/$defs/Vaults" },
          "ref":    { "$ref": "#/$defs/Ref" },
          "path":   { "$ref": "#/$defs/PathGlob" },
          "lang":   { "type": "array", "items": { "type": "string", "minLength": 1 }, "minItems": 1 },
          "kind":   { "type": "array", "items": { "type": "string", "minLength": 1 }, "minItems": 1,
            "description": "Symbol kinds (code) or line categories (notes)." },
          "author": { "$ref": "#/$defs/AuthorFilter",
            "description": "agent: anywhere in a note line's author chain, or a commit's tool. model: 'provider/model', a trailing '*' for a prefix. person: commit author name or email." },
          "since":  { "$ref": "#/$defs/When" },
          "until":  { "$ref": "#/$defs/When" },
          "as_of":  { "$ref": "#/$defs/When" },
          "group_by": { "type": "string", "enum": ["repo", "path", "lang", "kind", "author"],
            "description": "Counts per group instead of hits." },
          "limit":  { "$ref": "#/$defs/Limit" },
          "cursor": { "$ref": "#/$defs/Cursor" },
          "verbosity": { "$ref": "#/$defs/Verbosity" }
        } }
    },
    "read": {
      "description": "Verbatim text: a file span at any commit, a symbol, a note, or a commit's diff. For a note, superseded lists replaced lines with the lines that replace them (by).",
      "annotations": { "readOnlyHint": true, "openWorldHint": false },
      "inputSchema": { "type": "object", "additionalProperties": false,
        "description": "Exactly one target: anchor; repo with path; repo with commit; or note, with vault or found in the one readable vault that holds it.",
        "properties": {
          "anchor": { "type": "string", "pattern": "^code://" },
          "repo":   { "type": "string", "minLength": 1 },
          "path":   { "type": "string", "minLength": 1,
            "description": "With repo: the file to read. With repo and commit: limit the diff to this path." },
          "symbol": { "type": "string", "minLength": 1, "description": "With repo and path: read this symbol's span." },
          "commit": { "type": "string", "minLength": 1,
            "description": "With repo: commit id or ref; its diff against its first parent." },
          "note":   { "type": "string", "minLength": 1, "description": "Vault path, or note title." },
          "vault":  { "$ref": "#/$defs/Vault" },
          "lines":  { "$ref": "#/$defs/Lines" },
          "ref":    { "$ref": "#/$defs/Ref" },
          "as_of":  { "$ref": "#/$defs/When" },
          "max_lines": { "type": "integer", "minimum": 1, "maximum": 2000, "default": 400 },
          "verbosity": { "$ref": "#/$defs/Verbosity" }
        } }
    },
    "symbol": {
      "description": "Definitions, references, callers, callees, or the outline of a file.",
      "annotations": { "readOnlyHint": true, "openWorldHint": false },
      "inputSchema": { "type": "object", "additionalProperties": false, "required": ["op"],
        "properties": {
          "op":    { "type": "string", "enum": ["definitions", "references", "callers", "callees", "outline"],
            "description": "outline: the symbols of one file, given by one repo and its path." },
          "name":  { "type": "string", "minLength": 1,
            "description": "Name or qualified name ('PricingClient.price'). Required unless op is outline." },
          "repo":  { "$ref": "#/$defs/Repos" },
          "ref":   { "$ref": "#/$defs/Ref" },
          "path":  { "$ref": "#/$defs/PathGlob" },
          "kind":  { "type": "array", "items": { "type": "string", "minLength": 1 }, "minItems": 1 },
          "depth": { "type": "integer", "minimum": 1, "maximum": 5, "default": 1,
            "description": "callers and callees: how many hops to follow." },
          "limit":  { "$ref": "#/$defs/Limit" },
          "cursor": { "$ref": "#/$defs/Cursor" },
          "verbosity": { "$ref": "#/$defs/Verbosity" }
        } }
    },
    "map": {
      "description": "The whole root, an organisation, a repository or a directory: its children and the notes anchored there.",
      "annotations": { "readOnlyHint": true, "openWorldHint": false },
      "inputSchema": { "type": "object", "additionalProperties": false,
        "properties": {
          "node": { "type": "string", "default": "",
            "description": "'' for the whole root; a host or organisation ('github.com/acme'); a repository id; or a repository id followed by a directory path." },
          "ref":  { "$ref": "#/$defs/Ref" },
          "budget_tokens": { "type": "integer", "minimum": 200, "maximum": 20000, "default": 2000,
            "description": "Response size cap: JSON bytes / 4." },
          "verbosity": { "$ref": "#/$defs/Verbosity" }
        } }
    },
    "history": {
      "description": "Commit log for a path, symbol or range; blame for a line span; pickaxe; activity counts.",
      "annotations": { "readOnlyHint": true, "openWorldHint": false },
      "inputSchema": { "type": "object", "additionalProperties": false, "required": ["op"],
        "properties": {
          "op": { "type": "string", "enum": ["log", "blame", "pickaxe", "activity"],
            "description": "log: commits that changed path or symbol. blame: the last commit to change each line of one file. pickaxe: commits adding or removing a line matching query. activity: counts per group." },
          "repo":   { "$ref": "#/$defs/Repos" },
          "ref":    { "$ref": "#/$defs/Ref" },
          "path":   { "$ref": "#/$defs/PathGlob" },
          "symbol": { "type": "string", "minLength": 1, "description": "log only: qualified name inside path." },
          "lines":  { "$ref": "#/$defs/Lines", "description": "blame only. Default: the whole file." },
          "query":  { "type": "string", "minLength": 1, "description": "pickaxe only." },
          "mode":   { "type": "string", "enum": ["literal", "regex"], "default": "literal", "description": "pickaxe only." },
          "since":  { "$ref": "#/$defs/When", "description": "Exclusive lower bound." },
          "until":  { "$ref": "#/$defs/When", "description": "Inclusive upper bound, and what blame reads. Default: the indexed head." },
          "first_parent": { "type": "boolean",
            "description": "true: first-parent commits only, a merge standing for all it brought in. false: every commit that made a change, with its own author, as git log -- <path>. Default: false for log and pickaxe given path, true otherwise." },
          "author": { "$ref": "#/$defs/AuthorFilter", "description": "As search.author." },
          "group_by": { "type": "string", "enum": ["repo", "path", "author", "month", "kind"],
            "description": "activity only, and required there." },
          "limit":  { "$ref": "#/$defs/Limit" },
          "cursor": { "$ref": "#/$defs/Cursor" },
          "verbosity": { "$ref": "#/$defs/Verbosity" }
        } }
    },
    "links": {
      "description": "Edges that are not symbol references: between repositories, from notes to code, between notes, and from a note line to what its author was served. Both directions.",
      "annotations": { "readOnlyHint": true, "openWorldHint": false },
      "inputSchema": { "type": "object", "additionalProperties": false,
        "description": "Exactly one subject: repo (path and symbol optional) or note (vault and line_id optional; without vault, as in read).",
        "properties": {
          "repo":    { "type": "string", "minLength": 1 },
          "path":    { "type": "string", "minLength": 1 },
          "symbol":  { "type": "string", "minLength": 1 },
          "note":    { "type": "string", "minLength": 1, "description": "Vault path, or note title." },
          "vault":   { "$ref": "#/$defs/Vault" },
          "line_id": { "type": "string", "pattern": "^[0-9a-f]{12}$", "description": "With note: one observation line." },
          "direction": { "type": "string", "enum": ["out", "in", "both"], "default": "both" },
          "kind": { "type": "array", "minItems": 1, "uniqueItems": true,
            "items": { "type": "string", "enum": ["package", "schema", "route", "anchor", "relation", "evidence"] },
            "description": "package, schema, route: repository to repository. anchor: note line to code. relation: note to note, src citations included. evidence: note line to what its author was served." },
          "depth": { "type": "integer", "minimum": 1, "maximum": 5, "default": 1 },
          "group_by": { "type": "string", "enum": ["kind", "repo", "tier", "drift", "author"],
            "description": "Counts per group instead of edges." },
          "limit":  { "$ref": "#/$defs/Limit" },
          "cursor": { "$ref": "#/$defs/Cursor" },
          "verbosity": { "$ref": "#/$defs/Verbosity" }
        } }
    },
    "note_append": {
      "description": "The only write: appends observation and relation lines to a note. The server stamps the author and records what this session was served. Existing lines are never edited.",
      "annotations": { "readOnlyHint": false, "destructiveHint": false, "idempotentHint": false, "openWorldHint": false },
      "inputSchema": { "type": "object", "additionalProperties": false, "required": ["note"],
        "description": "At least one observation or relation. vault defaults to the caller's private vault: person/<name>, or agent/<name> for an agent acting as itself.",
        "properties": {
          "vault": { "$ref": "#/$defs/Vault" },
          "note": { "type": "string", "pattern": "\\.md$",
            "description": "Path in the vault; not under sources/ or a dot directory, and no name starting with '-'." },
          "expected_checksum": { "type": "string", "pattern": "^sha256:[0-9a-f]{64}$",
            "description": "The note's checksum when last read. Omit only to create a note." },
          "title": { "type": "string", "minLength": 1, "description": "Required to create a note; refused otherwise." },
          "type":  { "type": "string", "minLength": 1, "description": "Frontmatter type of a new note. Default: note." },
          "observations": { "type": "array", "maxItems": 50, "items": {
            "type": "object", "additionalProperties": false, "required": ["category", "text", "provenance"],
            "properties": {
              "category":   { "type": "string", "pattern": "^[a-z][a-z0-9_-]*$",
                              "description": "fact, decision, rule and so on. supersedes (replaces), endorsed and contradiction name their line in text as [[Note Title#^<line id>]]." },
              "text":       { "type": "string", "minLength": 1, "maxLength": 2000,
                "description": "One line; may hold code:// anchors and [[wiki links]]. No provenance tag, (by:...) stamp, src: citation or closing (date): the server writes those." },
              "provenance": { "type": "string", "enum": ["stated", "inferred", "hunch"] },
              "sources":    { "type": "array", "maxItems": 20, "uniqueItems": true,
                "items": {
                "type": "object", "additionalProperties": false, "required": ["title"],
                "properties": {
                  "title": { "type": "string", "minLength": 1, "description": "Title or path of a note under sources/." },
                  "at":    { "type": "string", "pattern": "^(m[0-9]+|[0-9]{4}-[0-9]{2}-[0-9]{2}|p\\.[0-9]+)$",
                    "description": "Message number 'm12', a date, or a page 'p.41'." }
                } } },
              "unsourced":  { "type": "string", "minLength": 1,
                "description": "Only for a rule or decision the owner states directly, with no source: where it was said." },
              "date":       { "type": "string", "pattern": "^[0-9]{4}(-[0-9]{2}(-[0-9]{2})?)?$",
                "description": "When the observation was true or said. Default: today." },
              "effective_from": { "type": "string", "pattern": "^[0-9]{4}(-[0-9]{2}(-[0-9]{2})?)?$" },
              "effective_to":   { "type": "string", "pattern": "^[0-9]{4}(-[0-9]{2}(-[0-9]{2})?)?$",
                "description": "Exclusive. Needs effective_from." }
            } } },
          "relations": { "type": "array", "maxItems": 50, "items": {
            "type": "object", "additionalProperties": false, "required": ["type", "target"],
            "properties": {
              "type":   { "type": "string", "pattern": "^[a-z][a-z0-9_]*$" },
              "target": { "type": "string", "minLength": 1, "description": "Title of the target note." }
            } } },
          "model": { "type": "string", "maxLength": 200, "pattern": "^[a-z0-9._-]+/[A-Za-z0-9._:-]+$",
            "description": "Your model as 'provider/model', recorded as client-reported." },
          "verbosity": { "$ref": "#/$defs/Verbosity" }
        } }
    },
    "status": {
      "description": "Indexed commit and lag for each repository, the state of the vault index, and who the caller is: its chain, trust and the vaults it reaches.",
      "annotations": { "readOnlyHint": true, "openWorldHint": false },
      "inputSchema": { "type": "object", "additionalProperties": false,
        "properties": {
          "repo": { "$ref": "#/$defs/Repos" },
          "verbosity": { "$ref": "#/$defs/Verbosity" }
        } }
    }
  }
}
"##;
