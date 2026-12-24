use std::time::{Duration, Instant};

use crate::limits::{Attempts, Lines, NoRoom, SessionCaps, no_room, whole_seconds};

fn after(start: Instant, seconds: u64) -> Instant {
    start.checked_add(Duration::from_secs(seconds)).unwrap()
}

#[test]
fn ten_failures_lock_a_key_for_the_rest_of_its_window() {
    let start = Instant::now();
    let mut attempts = Attempts::new(10);
    for i in 0..9 {
        assert!(!attempts.failed("k", after(start, i)));
        assert_eq!(attempts.blocked("k", after(start, i)), None);
    }
    assert!(
        attempts.failed("k", after(start, 9)),
        "the tenth says so, once"
    );
    assert_eq!(
        attempts.blocked("k", after(start, 10)),
        Some(Duration::from_secs(50))
    );
    assert!(!attempts.failed("k", after(start, 11)));
    assert_eq!(attempts.blocked("other", after(start, 10)), None);
    assert_eq!(
        attempts.blocked("k", after(start, 60)),
        None,
        "the window is over"
    );
    assert!(
        !attempts.failed("k", after(start, 61)),
        "and a new one starts at one"
    );
    assert_eq!(attempts.blocked("k", after(start, 62)), None);
}

#[test]
fn a_success_clears_the_count() {
    let start = Instant::now();
    let mut attempts = Attempts::new(2);
    assert!(!attempts.failed("k", start));
    attempts.succeeded("k");
    attempts.succeeded("never seen");
    assert!(!attempts.failed("k", start));
    assert!(attempts.failed("k", start));
    assert!(attempts.blocked("k", start).is_some());
}

#[test]
fn a_full_counter_evicts_the_oldest_key_that_is_not_locked() {
    let start = Instant::now();
    let mut attempts = Attempts::with(2, Duration::from_secs(60), 3);
    attempts.failed("locked", start);
    attempts.failed("locked", start);
    attempts.failed("old", after(start, 1));
    attempts.failed("new", after(start, 2));
    assert_eq!(attempts.len(), 3);
    attempts.failed("fourth", after(start, 3));
    assert_eq!(attempts.len(), 3);
    assert!(
        attempts.blocked("locked", after(start, 3)).is_some(),
        "a flood does not unlock"
    );
    // "old" gave way: its next failure is a first one again.
    attempts.failed("new", after(start, 4));
    assert!(attempts.blocked("new", after(start, 4)).is_some());
    // When every key is locked, a new key is not counted at all.
    let mut full = Attempts::with(1, Duration::from_secs(60), 2);
    assert!(full.failed("a", start));
    assert!(full.failed("b", start));
    assert!(!full.failed("c", after(start, 1)));
    assert_eq!(full.len(), 2);
    assert!(full.blocked("c", after(start, 1)).is_none());
    // Windows that are over go first.
    assert!(full.failed("c", after(start, 61)));
    assert_eq!(full.len(), 1);
}

#[test]
fn waits_round_up_to_whole_seconds() {
    assert_eq!(whole_seconds(Duration::ZERO), 0);
    assert_eq!(whole_seconds(Duration::from_millis(1)), 1);
    assert_eq!(whole_seconds(Duration::from_secs(59)), 59);
    assert_eq!(whole_seconds(Duration::from_millis(59_001)), 60);
}

#[test]
fn a_line_holds_so_many_live_exchanged_credentials() {
    let mut lines = Lines::with_limit(2);
    assert_eq!(lines.reserve("top", 100, 3700), Ok(()));
    assert_eq!(lines.reserve("top", 100, 3700), Ok(()));
    assert_eq!(lines.reserve("top", 101, 3701), Err(3599));
    assert_eq!(lines.reserve("other", 101, 3701), Ok(()));
    // One was not made after all: its place is free again.
    lines.settle("top", 3700, None);
    assert_eq!(lines.count("top"), 1);
    assert_eq!(lines.reserve("top", 102, 3702), Ok(()));
    // One was made and expires sooner than reserved.
    lines.settle("top", 3702, Some(200));
    assert_eq!(lines.reserve("top", 150, 3750), Err(50));
    assert_eq!(
        lines.reserve("top", 200, 3800),
        Ok(()),
        "expired ones are dropped"
    );
    lines.settle("nobody", 1, None);
    lines.settle("other", 3701, None);
    assert_eq!(lines.count("other"), 0);
    // The wait is never zero, even when the clock went back.
    let mut one = Lines::with_limit(1);
    one.note("t", 50);
    assert_eq!(one.reserve("t", 49, 9), Err(1));
    one.clear();
    assert_eq!(one.count("t"), 0);
    assert_eq!(
        Lines::with_limit(0).reserve("t", i64::MAX, i64::MIN),
        Err(1)
    );
}

#[test]
fn session_caps_follow_the_free_descriptors() {
    assert_eq!(
        SessionCaps::for_free_descriptors(0),
        SessionCaps {
            total: 2,
            per_line: 1
        }
    );
    assert_eq!(
        SessionCaps::for_free_descriptors(40),
        SessionCaps {
            total: 10,
            per_line: 5
        }
    );
    assert_eq!(
        SessionCaps::for_free_descriptors(512),
        SessionCaps {
            total: 128,
            per_line: 32
        }
    );
    assert_eq!(
        SessionCaps::for_free_descriptors(usize::MAX),
        SessionCaps::contract()
    );
    let caps = SessionCaps {
        total: 4,
        per_line: 2,
    };
    assert_eq!(no_room(0, 0, caps), None);
    assert_eq!(no_room(1, 3, caps), None);
    assert_eq!(no_room(2, 2, caps), Some(NoRoom::Line(2)));
    assert_eq!(no_room(1, 4, caps), Some(NoRoom::Server(4)));
    assert_eq!(
        no_room(2, 4, caps),
        Some(NoRoom::Line(2)),
        "the line's cap is said first"
    );
    assert_eq!(NoRoom::Line(2).status(), 429);
    assert_eq!(NoRoom::Server(4).status(), 503);
    assert_eq!(
        NoRoom::Server(4).message(),
        "the server has 4 sessions open (MCP sessions and the web UI's write sessions together), the most it serves at once; try again later"
    );
    assert!(NoRoom::Line(32).message().starts_with("this credential, and those exchanged from the same issued credential, have 32 sessions open (MCP sessions and the web UI's write sessions together)"));
}
