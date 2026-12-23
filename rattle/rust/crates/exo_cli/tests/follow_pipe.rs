//! A named pipe in place of `exograph.toml` under a running server's `Follow`: the
//! reference's `a_config_that_is_a_pipe_is_refused_and_the_file_after_it_read`. Only
//! cargo runs this: it starts `mkfifo`, and Rattle's rules read only `src/`.

#![cfg(unix)]

use std::time::Duration;

use exo_cli::{Follow, RepoChanges};
use exo_config::Config;

/// Opening a pipe would wait for a writer, and with it every session and the indexer.
/// It is refused at once, the last good list stays, and the file put back is read.
#[test]
fn a_config_that_is_a_pipe_is_refused_and_the_file_after_it_read() {
    let dir = std::env::temp_dir().join(format!("exo_cli-follow-pipe-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join("exograph.toml");
    let text = "schema = 2\norganisation = \"o\"\n[[repo]]\nurl = \"/srv/a\"\nid = \"a\"\n";
    std::fs::write(&path, text).unwrap();
    let config = Config::load(&dir).unwrap();
    let follow = Follow::new(&dir, &config);
    let mut repos = config.repos.clone();
    assert!(follow.refresh(&mut repos).current);

    let aside = dir.join("aside");
    std::fs::rename(&path, &aside).unwrap();
    let made = std::process::Command::new("mkfifo").arg(&path).status();
    assert!(made.unwrap().success());

    // On a thread, so that a read that waits fails the test instead of hanging it.
    let (said, heard) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let looked = follow.refresh(&mut repos);
        let _ = said.send((follow, repos, looked));
    });
    let (follow, mut repos, looked) = heard
        .recv_timeout(Duration::from_secs(30))
        .expect("the look does not wait for a writer");
    assert_eq!(looked.changes, RepoChanges::default());
    assert!(!looked.current);
    assert_eq!(
        looked.refused.as_deref(),
        Some("read <root>/exograph.toml: it is not a regular file")
    );
    assert_eq!(repos, config.repos, "the last good list stays in force");

    std::fs::remove_file(&path).unwrap();
    std::fs::rename(&aside, &path).unwrap();
    let looked = follow.refresh(&mut repos);
    assert_eq!(looked.refused, None);
    assert!(looked.current && looked.changes.is_empty());
    let _ = std::fs::remove_dir_all(&dir);
}
