# exo_http_rt

Native Rattle rewrite of `//rust/crates/exo_http`. The crate name is `exo_http_rt` so the
differential tests can link the Rust-dialect twin beside it.

## What is proved

`bazel build //rt/crates/exo_http:exo_http_rt` proves the crate, and the same build proves
the `#[test]` functions.

- Every function in `parse`, `response` and `policy` is `#[total]`: it does not panic, it
  ends, and it does no IO. `#![total(derives)]` makes the standard derives total.
- The parser is bounded. `Parser` has the ghost invariant `pos ≤ length buf`. `rest` and
  `buffered` say how that cursor relates to the buffer. A finished line advances `pos`,
  and `parse_request` promises that a whole request uses at most `length input` bytes.
- `ParseError::status` promises that the status is one of 400, 413, 414 and 431.
- Loop invariants and measures are in `proofs/Invariants.antt`. The head loop decreases
  `length buf - pos`. The body loop decreases `(length buf - pos) * 8` plus a rank of the
  body state, because some body steps change state without consuming a byte.
- The server does IO. Its IO functions are `#[partial]` and `#[unconfined]`. `Server` is
  `#[partial]` because dropping a `TcpListener` may block. `Stopper` has no `Debug`,
  because `Atomic::fmt` may panic.

## Agreement with the twin

`src/differential.rt` compares this crate with `//rust/crates/exo_http` on the same
inputs: whole requests, unfinished requests, the refusal cases, request-line and header
pieces, response bytes, dates, allowed hosts, the bearer token, and sources.
`bazel test //rt/crates/exo_http:exo_http_rt_test` passed.

## Open goals

- There is no AnTT grammar of HTTP. Totality, the cursor bound, and the status set are
  proved. That a parse equals the twin is checked by the differential tests, not by a
  functional contract.
- The unit tests cover the twin's cases in a shorter form. The twin's loopback server
  tests are not ported: they start threads and speak on a socket, and this crate's proved
  tests so far cover admission (`has_room`, `forget_closed`) and the pure modules.
- `scan_line` clamps a `scanned` count that is past the end of the slice. The twin indexes
  from `scanned` and relies on the parser never passing a larger count. The answer is the
  same for every call the parser makes.

## Library gaps

Searched `/home/ubuntu/rattle/rattle/library` for the std APIs this port uses
(`TcpListener`, `TcpStream`, `to_ascii_lowercase`, `eq_ignore_ascii_case`,
`extend_from_slice`, `drain`, `from_utf8`). Those APIs are present. The gaps that changed
the port are proof gaps, not missing functions:

- A caller sees only a callee's contract, so `take_line`, `take_head_line`, `take_data`,
  `consume`, `rest` and `buffered` state how `pos` and `buf` change. Without those
  clauses the head and body loop measures do not prove.
- `IpAddr` implements `Display`, which `Source::name` uses.
- Derived `Debug` on `TcpListener` and `AtomicBool` is not total, so `Server` and
  `Stopper` do not derive it.
