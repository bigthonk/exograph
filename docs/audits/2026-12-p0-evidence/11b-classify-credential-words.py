r"""Audit P0, check 0.11, run B (tag 11b): classifies every line of the credential-word grep.

    python3 docs/audits/tools/src_grep.py -i 'credential|token|bearer|secret|authorization|constant_time|ct_eq|subtle|0o600|set_permissions|mode\(' \
        | python3 docs/audits/2026-12-p0-evidence/11b-classify-credential-words.py > docs/audits/2026-12-p0-evidence/11b-credential-words.tsv

One row per line of the grep; it stops with an error on a line it has no rule for, so a
changed source cannot be classified by a stale rule without notice. Line numbers are
those of commit 82c8c3f.
"""
import sys, re
NA, INV = "not applicable", "internal invariant"
def rng(a, b): return set(range(a, b + 1))
def code(file, line, text):
    f = file
    if f in ("src/syntax/iface.rs", "src/syntax/lang_rust.rs"):
        return NA, "false match: 'token' here is a lexer token of indexed source code, not a credential"
    if f == "src/history/trailers.rs":
        return NA, "false match: 'tokens' here are the words of a commit trailer or author name"
    if f == "src/vault/anchor.rs":
        return NA, "false match: 'token' here is one whitespace-delimited piece of a note line"
    if f == "src/vault/query.rs":
        return NA, "false match: 'tokens' here are the words of a note's text"
    if f in ("src/mcp/tools/map.rs", "src/mcp/support.rs"):
        return NA, "false match: budget_tokens and json_tokens measure the size of an answer"
    if f == "src/git/mirror.rs":
        return NA, "false match: mode( is the mode of a git tree entry"
    if f == "src/git/mod.rs":
        return NA, "a different concern (check 0.3): the option turns off git's own interactive credential prompt for fetches"
    if f == "src/util.rs":
        return NA, "a different concern: helpers that create index and vault state files 0600 and directories 0700; the credential store sets its own modes at src/access/credential.rs:226 and :265"
    if f == "src/access/mod.rs":
        return NA, "module declaration"
    if f == "src/vault/authors.rs":
        return NA, "message text naming the identity_trust value 'credential'"
    if f == "src/access/identity.rs":
        if line in (307, 316):
            return INV, "Caller.credential holds the credential reference, 16 hex digits of a SHA-256 over the stored digest; it is set only by Credential::caller (src/access/credential.rs:94-100) from log_ref (:108-114), never from a token"
        return NA, "the identity_trust label 'credential'; no token value"
    if f in ("src/vault/append.rs", "src/vault/writelog.rs"):
        return INV, "the write log's credential field is Caller.credential, the reference made at src/access/credential.rs:108-114; the canary run finds the reference in the write logs and the token in none"
    if f == "src/main.rs":
        if line == 20: return NA, "import"
        if 35 <= line <= 45: return NA, "help text"
        if 128 <= line <= 289: return NA, "command-line parsing of the credential subcommands; no option or argument takes a token"
        if line == 359: return INV, "credential_json prints id, reference, chain, state and times of a Credential, which has no token field and whose digest field is private (src/access/credential.rs:51-64)"
        if line in (404, 409): return NA, "handling of --expires; no token value"
        if line == 419: return INV, "the token exists only in the returned Issued (src/access/credential.rs:344-368) and is used on line 421 only"
        if line == 420: return INV, "credential_json has no access to a token or a digest (src/main.rs:359-370)"
        if line == 421: return INV, "the one place a newly issued token is written: standard output of the issuing process, once (contract 7.4); the canary run finds the token there and nowhere else"
        if line == 423: return NA, "message text on standard error; no token value"
        if 426 <= line <= 442: return INV, "revoke and list print through credential_json (src/main.rs:359-370), which cannot reach a token or a digest"
    if f == "src/mcp/http.rs":
        if line == 60: return NA, "import"
        if line == 69: return NA, "the path of the exchange endpoint"
        if line in (307, 564): return NA, "message text of a 429; no token value"
        if line == 363: return NA, "the constant WWW-Authenticate value"
        if 370 <= line <= 379: return INV, "bearer() returns the token as a borrowed piece of the Authorization header; its one caller is src/mcp/http.rs:388"
        if 388 <= line <= 410: return INV, "the token is passed only to credential::token_id (:393) and credential::authenticate (:408); no log line or answer is built from it, and every refusal is the constant body of :356-366"
        if 427 <= line <= 445: return INV, "works on the Credential read from the store, which has no token field (src/access/credential.rs:51-64)"
        if line in (468, 476): return INV, "the limiter's log line names the source address and the credential id, built from token_id at src/mcp/http.rs:391-394; the id is not secret (contract decision 82)"
        if line in (494, 503, 527, 548): return INV, "a session is bound to the credential id (src/mcp/http.rs:501-506, :527), not to the token"
        if line in (573, 575, 576, 782, 784, 785): return NA, "removal of expired exchanged credentials; logs a count or a file error"
        if line == 604: return INV, "the exchanged token exists only in the returned Issued and is used on line 614 only"
        if line in (607, 608, 625): return INV, "the log line names credential ids and the chain, never a token (src/mcp/http.rs:606-609, :625)"
        if 613 <= line <= 616: return INV, "the one place an exchanged token is written: the 200 body sent to the caller whose token was just verified (contract 7.4); the canary run finds it there and nowhere else"
    if f == "src/access/credential.rs":
        if line in (36, 40): return NA, "constant: the token prefix, the number of secret bytes"
        if line in (51, 90, 135, 144): return NA, "the stored credential type and its conversions; it has no token field"
        if line in (63, 87, 131, 137, 157): return INV, "token_sha256 is a fixed 32-byte SHA-256, set from token_hash (:178-183, :364) or from the file (:137); the file's shape (:74-88) has no field for a token"
        if line in (69, 70): return INV, "Issued is the only value that carries a token after issue; its token is read at src/main.rs:421 and src/mcp/http.rs:614 only. It derives Debug (:67), so formatting it with {:?} would print the token: no call site does"
        if line in (97, 98, 110, 111): return INV, "the credential reference: 16 hex digits of a SHA-256 over the hex digest (:108-114); not reversible to the token"
        if line in (163, 164): return INV, "the store is <root>/credentials; vaults live under <root>/vaults, and ensure_dir (:214-222) refuses a root whose vault would contain it (a lexical check)"
        if line in (178, 179): return INV, "token_hash hashes the whole token; its result is a fixed 32 bytes"
        if 197 <= line <= 209: return INV, "reads only the shape of the token and returns the id part, which is not secret"
        if line in (215, 219): return INV, "ensure_dir places the store beside the vaults and refuses a store inside the vault (:214-222)"
        if line in (226, 243, 244): return INV, "credentials/ is created 0700 and tightened to 0700 when looser (:223-247); tested under umask 000 by tests/audit_p0_11b.rs"
        if 253 <= line <= 265: return INV, "the file is written 0600 through a create_new temporary file and a rename (:253-273), from to_stored (:122-133), which has no token; tested under umask 000 by tests/audit_p0_11b.rs"
        if 276 <= line <= 297: return INV, "load reads the digest and public fields; its errors name the path and the id (:287-295) and reach only the operator's command, since authenticate discards them (:422)"
        if 304 <= line <= 339: return NA, "the listing of stored credentials; no token exists in it"
        if line == 344: return NA, "function signature"
        if 353 <= line <= 367: return INV, "the token is made from 32 bytes of the system's random source (:353-356), hashed (:364) and returned in Issued (:367); write (:366) stores to_stored, which has no token"
        if line in (379, 388, 491): return NA, "message text; no token value"
        if line in (391, 493): return INV, "new_credential (:344-368) is the only maker of tokens"
        if 396 <= line <= 410: return INV, "revoke rewrites the file through write (:253-273), mode 0600; its not_found message repeats the id argument the operator typed (:403)"
        if line == 423: return INV, "FINDING: two fixed 32-byte digests are compared by a hand-written fold with no early exit (same_hash, :187-193), not by subtle or constant_time_eq as the Pass column asks; neither crate is a dependency. No timing difference was measured (11b-timing-http.tsv; tests/audit_p0_11b.rs), and what is compared is a SHA-256 of a 256-bit secret"
        if 418 <= line <= 430: return INV, "authenticate hashes the presented token first (:420) and compares two fixed 32-byte digests with a fold that has no early exit (same_hash, :187-193); every failure returns None"
        if line in (444, 445, 476): return NA, "function signature or a credential read from the store; no token value"
        if 502 <= line <= 510: return NA, "removal of expired exchanged credential files; no token value"
    return None, None
rows = []
for raw in sys.stdin:
    raw = raw.rstrip("\n")
    tag, rest = raw.split("\t", 1)
    m = re.match(r"([^:]+):(\d+):(.*)$", rest)
    file, line, text = m.group(1), int(m.group(2)), m.group(3)
    if tag == "test":
        if file.endswith("testkit.rs"):
            cls, why = NA, "test support (tagged test by name, compiled into the library): sets the mode of a fixture file in a test repository; no credential"
        else:
            cls, why = NA, "test code: inside a #[cfg(test)] module or a test file"
    else:
        cls, why = code(file, line, text)
        if cls is None:
            sys.exit("unclassified: " + raw)
    fid = ""
    if why.startswith("FINDING: "):
        why = why[len("FINDING: "):]; fid = "P0-11b-1"
    rows.append((file, str(line), "0.11 credential-word grep", cls, why, fid))
print("file\tline\tpattern_or_lint\tclass\treason\tfinding_id")
for r in rows: print("\t".join(r))
