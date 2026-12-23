//! Whether a write to the vault could land in the collection through a mount. A bind mount
//! gives a directory or a file a second path that no look at the files reveals. Two rules
//! keep them apart, and Linux can answer for both:
//!
//! - All that an import touches in the vault is on the mount the vault itself is on. The
//!   kernel says which mount an open file is on, so no path is compared.
//! - The place of the vault on its file system, and the places of the collection and of all
//!   that is mounted in it, do not contain one another. These are compared without regard
//!   to letter case, as [`fold`] has it: at worst two directories are held to be one.

use std::fs::{self, File};
use std::path::{Path, PathBuf};

use super::copy::fold;

/// What the system knows of its mounts; the tests have others.
pub trait Mounts {
    /// The table in the form of proc_pid_mountinfo(5), or `None` where a directory cannot
    /// be mounted a second time.
    fn table(&self) -> Result<Option<Vec<u8>>, String>;

    /// The number in the table of the mount that a file or directory is on.
    fn id_of(&self, path: &Path) -> Result<String, String>;
}

pub struct System;

const TABLE: &str = "/proc/self/mountinfo";

#[cfg(target_os = "linux")]
impl Mounts for System {
    fn table(&self) -> Result<Option<Vec<u8>>, String> {
        let table = fs::read(TABLE);
        table
            .map(Some)
            .map_err(|e| format!("{TABLE}: {e}; it is needed to keep the originals safe"))
    }

    fn id_of(&self, path: &Path) -> Result<String, String> {
        use std::os::fd::AsRawFd;
        let at = |e| format!("{}: {e}", path.display());
        let file = File::open(path).map_err(at)?;
        let info = fs::read_to_string(format!("/proc/self/fdinfo/{}", file.as_raw_fd()));
        let info = info.map_err(at)?;
        let id = info.lines().find_map(|line| line.strip_prefix("mnt_id:"));
        id.map(|id| id.trim().to_string())
            .ok_or_else(|| format!("{}: the system does not say its mount", path.display()))
    }
}

/// macOS has no bind mounts.
#[cfg(not(target_os = "linux"))]
impl Mounts for System {
    fn table(&self) -> Result<Option<Vec<u8>>, String> {
        Ok(None)
    }

    fn id_of(&self, path: &Path) -> Result<String, String> {
        File::open(path)
            .map(|_| String::new())
            .map_err(|e| format!("{}: {e}", path.display()))
    }
}

/// The path of the collection, or of a mount in it, whose place is the vault's, in it, or
/// around it. An error when it cannot be told.
pub fn meeting(
    mounts: &dyn Mounts,
    collection: &Path,
    vault: &Path,
) -> Result<Option<PathBuf>, String> {
    let Some(table) = mounts.table()? else {
        return Ok(None);
    };
    let ids = [mounts.id_of(collection)?, mounts.id_of(vault)?];
    parse(&table)
        .and_then(|table| met(&table, (collection, &ids[0]), (vault, &ids[1])))
        .ok_or_else(|| format!("{TABLE} could not be understood"))
        .map(|met| met.first().cloned())
}

/// A line of the table: `root`, a directory or file of the file system `device`, is seen
/// at `point`.
struct Mount {
    id: String,
    device: String,
    root: PathBuf,
    point: PathBuf,
}

/// `None` when a line has another form than it should.
fn parse(table: &[u8]) -> Option<Vec<Mount>> {
    let lines = table.split(|b| *b == b'\n').filter(|line| !line.is_empty());
    let mounts = lines.map(|line| {
        let fields: Vec<&[u8]> = line.split(|b| *b == b' ').collect();
        // Six fields, any number of optional ones, a dash, and three more. The source, the
        // last but one, is what the person who mounted it wrote, and can be empty.
        let [id, parent, device, root, point, _, rest @ ..] = &fields[..] else {
            return None;
        };
        let dash = rest.iter().position(|field| *field == b"-")?;
        let source = fields.len() - 2;
        let empty = fields.iter().position(|field| field.is_empty());
        let number = |field: &[u8]| !field.is_empty() && field.iter().all(u8::is_ascii_digit);
        let point = unescaped(point);
        let sound = rest.len() == dash + 4
            && empty.is_none_or(|field| field == source)
            && number(id)
            && number(parent)
            && device.split(|b| *b == b':').map(number).eq([true, true])
            && point.is_absolute();
        sound.then(|| Mount {
            id: String::from_utf8_lossy(id).into_owned(),
            device: String::from_utf8_lossy(device).into_owned(),
            root: unescaped(root),
            point,
        })
    });
    mounts.collect()
}

/// Where a path of the mount `id` is on its file system. `None` when that makes no sense.
fn place<'a>(table: &'a [Mount], path: &Path, id: &str) -> Option<(&'a str, String)> {
    let mut with_id = table.iter().filter(|mount| mount.id == id);
    let (mount, None) = (with_id.next()?, with_id.next()) else {
        return None;
    };
    // By number and not by name: the table can spell the names on the way another way.
    let above = mount.point.components().count();
    let inside = path.components().skip(above);
    if path.components().count() < above {
        return None;
    }
    let place = inside.fold(mount.root.clone(), |place, part| place.join(part));
    Some((&mount.device, folded(&place)))
}

/// The collection and the mounts in it, those that meet the vault. Both directories come
/// with the number of the mount they are on.
fn met(table: &[Mount], collection: (&Path, &str), vault: (&Path, &str)) -> Option<Vec<PathBuf>> {
    let theirs = place(table, vault.0, vault.1)?;
    let ours = place(table, collection.0, collection.1)?;
    let top = folded(collection.0);
    // A mount that another hides is here too, which is the safe mistake.
    let inside = table
        .iter()
        .filter(|mount| holds(&top, &folded(&mount.point)))
        .map(|mount| (&mount.point, (&*mount.device, folded(&mount.root))));
    let meets = |(device, place): &(&str, String)| {
        *device == theirs.0 && (holds(place, &theirs.1) || holds(&theirs.1, place))
    };
    let own = collection.0.to_path_buf();
    let all = [(&own, ours)].into_iter().chain(inside);
    Some(
        all.filter(|(_, place)| meets(place))
            .map(|(path, _)| path.clone())
            .collect(),
    )
}

fn folded(path: &Path) -> String {
    fold(&path.to_string_lossy())
}

/// Whether the path `inner` is `outer` or below it.
fn holds(outer: &str, inner: &str) -> bool {
    let rest = inner.strip_prefix(outer.trim_end_matches('/'));
    rest.is_some_and(|rest| rest.is_empty() || rest.starts_with('/'))
}

/// The table writes a space, tab, newline or backslash as `\` and three octal digits.
fn unescaped(field: &[u8]) -> PathBuf {
    let mut bytes = Vec::with_capacity(field.len());
    let mut rest = field;
    while let Some((&first, tail)) = rest.split_first() {
        let digits = tail.get(..3).filter(|_| first == b'\\');
        let code = digits
            .and_then(|digits| std::str::from_utf8(digits).ok())
            .and_then(|digits| u8::from_str_radix(digits, 8).ok());
        if let Some(code) = code {
            bytes.push(code);
            rest = &tail[3..];
        } else {
            bytes.push(first);
            rest = tail;
        }
    }
    // Paths are only compared, so what is not UTF-8 may be replaced.
    String::from_utf8_lossy(&bytes).into_owned().into()
}

#[cfg(test)]
mod tests {
    use super::*;

    const ROOT: &str = "1 0 8:1 / / rw - ext4 /dev/sda rw\n";

    /// Where `/collection` meets `/vault`, with these mounts besides `/`, when they are on
    /// the mounts of these numbers.
    fn meet(mounts: &str, on: [&str; 2]) -> Vec<PathBuf> {
        let table = parse(format!("{ROOT}{mounts}").as_bytes()).unwrap();
        let [collection, vault] = [Path::new("/collection"), Path::new("/vault")];
        met(&table, (collection, on[0]), (vault, on[1])).unwrap()
    }

    #[test]
    fn directories_that_only_look_alike_do_not_meet() {
        assert!(meet("", ["1", "1"]).is_empty());
        for (mount, on) in [
            // Another file system, a neighbour whose name starts alike, a mount elsewhere.
            ("8:2 /vault /collection/x", ["1", "1"]),
            ("8:1 /vault2 /collection/x", ["1", "1"]),
            ("8:1 /vault /mnt", ["1", "1"]),
            ("8:2 /collection /vault", ["1", "2"]),
            ("8:1 /collection2 /vault", ["1", "2"]),
        ] {
            let line = format!("2 1 {mount} rw - ext4 /dev/sda rw");
            assert!(meet(&line, on).is_empty(), "{mount}");
        }
    }

    #[test]
    fn a_mount_of_one_in_the_other_is_found() {
        for (mount, on, at) in [
            // The vault is the collection, a directory of it, or one that it is in.
            ("8:1 /collection /vault", ["1", "2"], "/collection"),
            (
                "8:1 /collection/.private/old /vault",
                ["1", "2"],
                "/collection",
            ),
            ("8:1 / /vault", ["1", "2"], "/collection"),
            ("8:1 /vault /collection", ["2", "1"], "/collection"),
            // The vault, a directory or a file of it, or one that it is in, is mounted in
            // the collection.
            ("8:1 /vault /collection/x", ["1", "1"], "/collection/x"),
            (
                "8:1 /vault/sources/n /collection/.x/y",
                ["1", "1"],
                "/collection/.x/y",
            ),
            (
                "8:1 /vault/a.md /collection/a.md",
                ["1", "1"],
                "/collection/a.md",
            ),
            ("8:1 / /collection/x", ["1", "1"], "/collection/x"),
            // Spelled another way.
            (
                "8:1 /VAULT/Sources /Collection/x",
                ["1", "1"],
                "/Collection/x",
            ),
            ("8:1 /Collection /Vault", ["1", "2"], "/collection"),
        ] {
            let line = format!("2 1 {mount} rw shared:1 master:2 - ext4 /dev/sda rw");
            assert_eq!(meet(&line, on)[0], Path::new(at), "{mount}");
        }
    }

    #[test]
    fn a_path_below_a_mount_is_followed_to_its_place() {
        let mounts = br"1 0 8:1 / / rw - ext4 /dev/sda rw
2 1 8:2 /data\040x /mnt/a rw - tmpfs  rw";
        let table = parse(mounts).unwrap();
        let of = |path: &str, id: &str| place(&table, Path::new(path), id);
        assert_eq!(
            of("/mnt/A/b/c", "2"),
            Some(("8:2", "/data x/b/c".to_string()))
        );
        assert_eq!(of("/mnt/a", "2"), Some(("8:2", "/data x".to_string())));
        assert_eq!(of("/mnt", "1"), Some(("8:1", "/mnt".to_string())));
        // Above its own mount, or on one that is not in the table.
        assert_eq!(of("/mnt", "2"), None);
        assert_eq!(of("/mnt", "3"), None);
    }

    #[test]
    fn a_table_that_makes_no_sense_is_not_used() {
        let good = |line: &str| parse(format!("{ROOT}{line}").as_bytes()).is_some();
        assert!(good("2 1 0:4 net:[1] /run/n rw shared:1 - nsfs nsfs rw"));
        for line in [
            "2 1 8:1 /collection /vau",
            "2 1 8:1 /collection /vault rw",
            "2 1 8:1 /collection /vault rw - ext4 /dev/sda",
            "2 1 8:1 /collection /vault rw - ext4 /dev/sda ",
            "2 1 8:1 /collection /vault rw -  /dev/sda rw",
            "2 1 8:1 /collection /vault  - ext4 /dev/sda rw",
            "2 1 8:1  /vault rw - ext4 /dev/sda rw",
            "2 1 8:1 /collection /vault rw - ext4 /dev/sda rw more",
            "x 1 8:1 /collection /vault rw - ext4 /dev/sda rw",
            "2  8:1 /collection /vault rw - ext4 /dev/sda rw",
            "2 1 8 /collection /vault rw - ext4 /dev/sda rw",
            "2 1 8:1:1 /collection /vault rw - ext4 /dev/sda rw",
            "2 1 8:1 /collection vault rw - ext4 /dev/sda rw",
        ] {
            assert!(!good(line), "{line}");
        }
        // Two mounts of one number.
        let table = parse(format!("{ROOT}{ROOT}").as_bytes()).unwrap();
        assert_eq!(place(&table, Path::new("/x"), "1"), None);
    }

    #[test]
    fn names_in_the_table_are_read_as_they_are_escaped() {
        let field = br"/a\040b\134040\011c\9";
        assert_eq!(unescaped(field), Path::new("/a b\\040\tc\\9"));
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn the_mounts_of_this_machine_are_understood() {
        let dir = tempfile::tempdir().unwrap();
        let dir = dir.path().canonicalize().unwrap();
        let [a, b] = ["a", "b"].map(|name| dir.join(name));
        for dir in [&a, &b] {
            fs::create_dir(dir).unwrap();
        }
        assert_eq!(meeting(&System, &a, &b), Ok(None));
        assert_eq!(meeting(&System, &dir, &b), Ok(Some(dir.clone())));
        // /proc is always a mount of its own.
        let id = |path: &Path| System.id_of(path).unwrap();
        assert_eq!(id(&a), id(&b));
        assert_ne!(id(&a), id(Path::new("/proc")));
        assert!(System.id_of(&dir.join("gone")).is_err());
    }
}
