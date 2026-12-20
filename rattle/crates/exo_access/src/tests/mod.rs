//! Tests. `access` ports the reference's `src/access/tests.rs`; `credentials` and
//! `disk` port the unit tests of `src/access/credential.rs`, the first over any store
//! and the second over files; `hostile` is input no honest caller sends.

mod access;
mod credentials;
mod disk;
mod hostile;
mod properties;
mod support;
