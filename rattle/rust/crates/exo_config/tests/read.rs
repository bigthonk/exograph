//! `Config::read` and a named pipe in place of `exograph.toml`. Only cargo runs this: it
//! starts `mkfifo`, and Rattle's rules read only `src/`.

#![cfg(unix)]

use std::path::PathBuf;
use std::time::Duration;

use exo_config::Config;

struct TempDir(PathBuf);

impl TempDir {
    fn new(name: &str) -> TempDir {
        let dir =
            std::env::temp_dir().join(format!("exo_config-read-{}-{name}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        TempDir(dir)
    }
}

impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

/// A named pipe in place of the config is an error at once: opening it would wait for a
/// writer, and with it every session of a server that reads the file again. The file
/// that is put back is read.
#[test]
fn a_config_that_is_a_pipe_is_refused_at_once_and_the_file_after_it_read() {
    let dir = TempDir::new("pipe");
    let path = dir.0.join("exograph.toml");
    let text = "schema = 2\norganisation = \"o\"\n";
    std::fs::write(&path, text).unwrap();
    let aside = dir.0.join("aside");
    std::fs::rename(&path, &aside).unwrap();
    let made = std::process::Command::new("mkfifo").arg(&path).status();
    assert!(made.unwrap().success());

    for load in [false, true] {
        // On a thread, so that a read that waits fails the test instead of hanging it.
        let (said, heard) = std::sync::mpsc::channel();
        let root = dir.0.clone();
        std::thread::spawn(move || {
            let answer = if load {
                Config::load(&root).map(|_| ())
            } else {
                Config::read(&root).map(|_| ())
            };
            let _ = said.send(answer.map_err(|e| e.to_string()));
        });
        let answer = heard
            .recv_timeout(Duration::from_secs(30))
            .expect("the read does not wait for a writer");
        assert_eq!(
            answer,
            Err(format!("read {}: it is not a regular file", path.display()))
        );
    }

    std::fs::remove_file(&path).unwrap();
    std::fs::rename(&aside, &path).unwrap();
    assert_eq!(Config::read(&dir.0).unwrap(), text);
    assert_eq!(Config::load(&dir.0).unwrap().principal, "o");
}
