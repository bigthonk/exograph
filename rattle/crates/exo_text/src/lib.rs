//! exo_text: text search without SQLite. See rattle/CONVENTIONS.md and NOTES.md.
//!
//! A query becomes a requirement on trigrams ([`plan`]), the trigram index ([`index`])
//! gives the documents that meet it, each candidate's text is checked line by line with
//! a matcher the caller supplies ([`verify`]), and the verified lines are ordered
//! ([`rank`]). The index never decides a match on its own.
//!
//! | Module | Holds | Uses |
//! |---|---|---|
//! | [`run`] | The sorted-run file format: pure encoding, decoding, merging | nothing |
//! | [`store`] | Runs in files: positioned reads, stacks with tombstones, directories | `run` |
//! | [`fold`] | The case fold the index and the queries share | nothing |
//! | [`trigram`] | Trigram keys and [`trigram::TrigramQuery`] | `fold` |
//! | [`plan`] | From a pattern to the trigrams a match must contain | `trigram` |
//! | [`index`] | The trigram index: one user of `run` and `store`; the stated properties | all above |
//! | [`verify`] | Which lines of a text match: the definition of a hit | nothing |
//! | [`rank`] | Scores, order, paging, group counts | nothing |

pub mod fold;
pub mod index;
pub mod plan;
pub mod rank;
pub mod run;
pub mod store;
pub mod trigram;
pub mod verify;
