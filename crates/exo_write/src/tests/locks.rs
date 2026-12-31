//! The write lock and the write gate, with more than one thread.

use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::mpsc;
use std::time::{Duration, Instant};

use exo_hash::note_checksum;

use crate::fsio::WriteLock;
use crate::testkit::*;
use crate::types::ReadSet;
use crate::writelog::{ReadBudget, read_log};

const VAULT: &str = "person/alex";

#[test]
fn the_lock_is_held_by_one_at_a_time() {
    let kit = Kit::new();
    let held = WriteLock::acquire(&kit.root()).unwrap();
    let (tell, told) = mpsc::channel();
    std::thread::scope(|scope| {
        scope.spawn(|| {
            // While another holds it: refused after the wait, with the reference's
            // message.
            let started = Instant::now();
            let error =
                WriteLock::acquire_within(&kit.root(), Duration::from_millis(60)).unwrap_err();
            assert!(started.elapsed() >= Duration::from_millis(60));
            assert_eq!(error.code(), "internal");
            assert_eq!(
                error.to_string(),
                format!(
                    "internal: another write has held {} for 0 seconds",
                    kit.dir().join(".lock").display()
                )
            );
            tell.send(()).unwrap();
            // Once it is released: taken, well within the wait.
            let lock = WriteLock::acquire_within(&kit.root(), Duration::from_secs(20)).unwrap();
            drop(lock);
        });
        told.recv().unwrap();
        drop(held);
    });
    // And free again afterwards, in this thread.
    drop(WriteLock::acquire_within(&kit.root(), Duration::from_millis(0)).unwrap());
}

#[test]
fn a_write_that_cannot_take_the_lock_writes_nothing() {
    let kit = Kit::new();
    let who = caller(&kit.config, "claude-code");
    let held = WriteLock::acquire(&kit.root()).unwrap();
    let before = kit.files();
    std::thread::scope(|scope| {
        scope.spawn(|| {
            let error = crate::append_within(
                &kit.root(),
                &writer(who.as_ref(), 1),
                &create("a.md", "A"),
                &ReadSet::default(),
                false,
                &mut crate::NoGit,
                &mut SeqRandom(1),
                Duration::from_millis(30),
            )
            .unwrap_err();
            assert_eq!(error.code(), "internal");
            assert!(
                error.to_string().contains("another write has held"),
                "{error}"
            );
        });
    });
    assert_eq!(kit.files(), before);
    drop(held);
    kit.append(&writer(who.as_ref(), 1), &create("a.md", "A"))
        .unwrap();
}

#[test]
fn of_concurrent_writers_with_one_checksum_exactly_one_succeeds() {
    let kit = Kit::new();
    let who = caller(&kit.config, "claude-code");
    let first = kit
        .append(&writer(who.as_ref(), 1), &create("a.md", "A"))
        .unwrap();
    let won = AtomicU32::new(0);
    let stale = AtomicU32::new(0);
    let threads = 8u32;
    std::thread::scope(|scope| {
        for i in 0..threads {
            let (kit, who, first, won, stale) = (&kit, &who, &first, &won, &stale);
            scope.spawn(move || {
                let request = add("a.md", &first.checksum, &format!("From thread {i}"));
                match kit.append(&writer(who.as_ref(), 2 + i), &request) {
                    Ok(_) => won.fetch_add(1, Ordering::SeqCst),
                    Err(error) => {
                        assert_eq!(error.code(), "stale_checksum", "{error}");
                        stale.fetch_add(1, Ordering::SeqCst)
                    }
                };
            });
        }
    });
    assert_eq!(
        (won.load(Ordering::SeqCst), stale.load(Ordering::SeqCst)),
        (1, threads - 1)
    );
    let text = kit.read(VAULT, "a.md");
    assert_eq!(text.matches("From thread").count(), 1);
    let log = read_log(&kit.vault(VAULT), &mut ReadBudget::default()).unwrap();
    assert_eq!(log.entries.len(), 2);
    assert_eq!(
        log.entries[1].before.as_deref(),
        Some(first.checksum.as_str())
    );
    assert_eq!(log.entries[1].after, Some(note_checksum(text.as_bytes())));
}

#[test]
fn concurrent_writers_each_get_an_order_of_their_own_and_whole_lines() {
    let kit = Kit::new();
    kit.make_vault("org");
    let agent = caller(&kit.config, "claude-code");
    let alex = caller(&kit.config, "alex");
    let threads = 6u32;
    let each = 8u32;
    std::thread::scope(|scope| {
        for t in 0..threads {
            let (kit, agent, alex) = (&kit, &agent, &alex);
            scope.spawn(move || {
                // Each thread is a server of its own: its own session and its own
                // opening of the root, sharing nothing but the files.
                let state = crate::RootState::new();
                let root = crate::Root::open(&kit.dir(), &kit.config, &state).unwrap();
                let session = format!("{:012x}", 0xabc0_0000_0000u64 + u64::from(t));
                let note = format!("notes/t{t}.md");
                let who = if t % 2 == 0 {
                    agent.as_ref()
                } else {
                    alex.as_ref()
                };
                let mut checksum: Option<String> = None;
                for n in 1..=each {
                    let mut w = writer(who, n);
                    w.session = &session;
                    let mut request = match &checksum {
                        Some(sum) => add(&note, sum, &format!("Line {n} of thread {t}")),
                        None => create(&note, &format!("Thread {t}")),
                    };
                    // Half the threads write to the shared vault.
                    if t % 3 == 0 {
                        request.vault = Some("org".into());
                        request.observations[0].sources.clear();
                        request.observations[0].unsourced = Some("standup".into());
                    }
                    let result = crate::append(
                        &root,
                        &w,
                        &request,
                        &ReadSet::default(),
                        false,
                        &mut crate::NoGit,
                        &mut SeqRandom(u64::from(t * 1000 + n)),
                    )
                    .unwrap();
                    checksum = Some(result.checksum);
                }
            });
        }
    });
    let mut total = 0;
    for vault in [VAULT, "org"] {
        let log = read_log(&kit.vault(vault), &mut ReadBudget::default()).unwrap();
        assert_eq!((log.damaged, log.unreadable), (0, 0));
        // One sequence per vault: 1..n with none repeated or left out.
        let orders: Vec<u64> = log.entries.iter().map(|e| e.order.unwrap()).collect();
        let expected: Vec<u64> = (1..=log.entries.len() as u64).collect();
        assert_eq!(orders, expected, "{vault}");
        // Within a session the writes are in the order they were made, and each found
        // what the one before it left.
        for t in 0..threads {
            let session = format!("{:012x}", 0xabc0_0000_0000u64 + u64::from(t));
            let mut last: Option<String> = None;
            let mut n = 0;
            for e in &log.entries {
                if e.session == session {
                    n += 1;
                    assert_eq!(e.n, n);
                    assert_eq!(e.before, last);
                    last = e.after.clone();
                }
            }
            if n > 0 {
                assert_eq!(n, u64::from(each));
                let note = format!("notes/t{t}.md");
                assert_eq!(last, Some(kit.checksum(vault, &note)));
            }
        }
        total += log.entries.len();
    }
    assert_eq!(total, (threads * each) as usize);
    // No temporary file is left anywhere.
    for name in kit.files().keys() {
        assert!(!name.ends_with(".tmp"), "{name}");
    }
}

#[test]
fn closing_the_gate_waits_for_the_write_under_way() {
    let kit = Kit::new();
    let root = kit.root();
    let gate = root.writes();
    let turn = gate.enter().unwrap();
    let second = gate.enter().unwrap();
    // Two under way: closing waits its whole time and reports them.
    let started = Instant::now();
    assert_eq!(gate.close(Duration::from_millis(40)), 2);
    assert!(started.elapsed() >= Duration::from_millis(40));
    assert!(gate.is_closed());
    assert!(
        gate.enter().is_none(),
        "no write starts once the gate is closed"
    );
    drop(second);
    std::thread::scope(|scope| {
        let waiter = scope.spawn(|| {
            let started = Instant::now();
            let left = gate.close(Duration::from_secs(20));
            (left, started.elapsed())
        });
        std::thread::sleep(Duration::from_millis(30));
        drop(turn);
        let (left, waited) = waiter.join().unwrap();
        assert_eq!(left, 0);
        assert!(
            waited < Duration::from_secs(10),
            "woken by the end of the write, not by the clock"
        );
    });
}
