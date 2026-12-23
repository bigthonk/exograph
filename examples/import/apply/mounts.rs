//! Whether the collection and the vault meet through a mount. A bind mount gives a
//! directory a second path that no look at the files reveals: the paths differ, and
//! nothing says that a write to one lands in the other. Linux lists all mounts, so there
//! the places on the file systems themselves are compared.

#[cfg(target_os = "linux")]
use std::collections::HashSet;
use std::path::{Path, PathBuf};

/// Two paths, one in each directory or the directory itself, that are one place or one in
/// the other. An error when it cannot be told.
#[cfg(target_os = "linux")]
pub fn meeting(collection: &Path, vault: &Path) -> Result<Option<(PathBuf, PathBuf)>, String> {
    let table = Table::read()?;
    table.meeting(collection, vault).ok_or_else(odd)
}

/// Something mounted below a directory, but not on it.
#[cfg(target_os = "linux")]
pub fn below(dir: &Path) -> Result<Option<PathBuf>, String> {
    Ok(Table::read()?.points_below(dir).next().cloned())
}

/// Other systems, such as macOS, have no bind mounts.
#[cfg(not(target_os = "linux"))]
pub fn meeting(_: &Path, _: &Path) -> Result<Option<(PathBuf, PathBuf)>, String> {
    Ok(None)
}

#[cfg(not(target_os = "linux"))]
pub fn below(_: &Path) -> Result<Option<PathBuf>, String> {
    Ok(None)
}

#[cfg(target_os = "linux")]
const TABLE: &str = "/proc/self/mountinfo";

#[cfg(target_os = "linux")]
fn odd() -> String {
    format!("{TABLE} could not be understood")
}

/// A line of the mount table: `root`, a directory or file of the file system `device`, is
/// seen at `point`.
#[cfg(target_os = "linux")]
struct Mount {
    id: Vec<u8>,
    /// The mount that `point` is a path of.
    parent: Vec<u8>,
    device: Vec<u8>,
    root: PathBuf,
    point: PathBuf,
}

/// A path on a file system, whatever it is mounted as.
#[cfg(target_os = "linux")]
type Place<'a> = (&'a [u8], PathBuf);

#[cfg(target_os = "linux")]
struct Table(Vec<Mount>);

#[cfg(target_os = "linux")]
impl Table {
    fn read() -> Result<Table, String> {
        let table = std::fs::read(TABLE).map_err(|e| {
            format!("{TABLE}: {e}; without it a mount could join the two directories")
        })?;
        Table::parse(&table).ok_or_else(odd)
    }

    /// `None` when a line has another form than proc_pid_mountinfo(5) gives, or hangs from
    /// a mount that is not there. Only the mount at `/` may, as its parent is out of sight.
    fn parse(table: &[u8]) -> Option<Table> {
        let lines = table.split(|b| *b == b'\n').filter(|line| !line.is_empty());
        let mounts = lines.map(|line| {
            let fields: Vec<&[u8]> = line.split(|b| *b == b' ').collect();
            // Six fields, any number of optional ones, a dash, and three more.
            let [id, parent, device, root, point, _, rest @ ..] = &fields[..] else {
                return None;
            };
            let dash = rest.iter().position(|field| *field == b"-")?;
            let number = |field: &[u8]| !field.is_empty() && field.iter().all(u8::is_ascii_digit);
            let point = unescaped(point);
            let sound = rest.len() == dash + 4
                && number(id)
                && number(parent)
                && device.split(|b| *b == b':').map(number).eq([true, true])
                && point.is_absolute();
            sound.then(|| Mount {
                id: id.to_vec(),
                parent: parent.to_vec(),
                device: device.to_vec(),
                root: unescaped(root),
                point,
            })
        });
        let mounts = mounts.collect::<Option<Vec<Mount>>>()?;
        let ids: HashSet<&[u8]> = mounts.iter().map(|m| &m.id[..]).collect();
        let sound = ids.len() == mounts.len()
            && mounts
                .iter()
                .all(|m| m.point == Path::new("/") || ids.contains(&m.parent[..]));
        sound.then_some(Table(mounts))
    }

    fn points_below<'a>(&'a self, dir: &'a Path) -> impl Iterator<Item = &'a PathBuf> {
        let points = self.0.iter().map(|mount| &mount.point);
        points.filter(move |point| *point != dir && point.starts_with(dir))
    }

    /// The mount a path leads to. The way there starts at `/` and changes to another mount
    /// at the first point it meets, so what a later mount hides is not reached.
    fn mount_of(&self, path: &Path) -> Option<&Mount> {
        let is_child = |m: &Mount, id: &[u8]| m.parent == id && m.id != id;
        let known = |id: &[u8]| self.0.iter().any(|m| m.id == id);
        let mut mount = self
            .0
            .iter()
            .find(|m| m.point == Path::new("/") && (m.parent == m.id || !known(&m.parent)))?;
        // A mount is entered once, so the steps are bounded even if the table is odd.
        for _ in 0..self.0.len() {
            let children = self.0.iter().filter(|m| is_child(m, &mount.id));
            let first = children
                .filter(|m| path.starts_with(&m.point))
                .min_by_key(|m| m.point.components().count());
            match first {
                Some(child) => mount = child,
                None => return Some(mount),
            }
        }
        None
    }

    fn place(&self, path: &Path) -> Option<Place<'_>> {
        let mount = self.mount_of(path)?;
        let inside = path.strip_prefix(&mount.point).ok()?;
        // Joining nothing would leave a slash after a file.
        let place = if inside.as_os_str().is_empty() {
            mount.root.clone()
        } else {
            mount.root.join(inside)
        };
        Some((&mount.device, place))
    }

    /// A directory and every mount point in it, with their places.
    fn places<'a>(&'a self, dir: &'a Path) -> Option<Vec<(&'a Path, Place<'a>)>> {
        let mut places = vec![(dir, self.place(dir)?)];
        // A mount that another hides gives the place that is seen there instead.
        for point in self.points_below(dir) {
            places.push((point, self.place(point)?));
        }
        Some(places)
    }

    /// The outer `None` is for a table that makes no sense.
    #[expect(clippy::option_option, reason = "the two mean different things")]
    fn meeting(&self, collection: &Path, vault: &Path) -> Option<Option<(PathBuf, PathBuf)>> {
        let vault = self.places(vault)?;
        for (ours, (device, place)) in self.places(collection)? {
            for (theirs, (other_device, other)) in &vault {
                if device == *other_device
                    && (place.starts_with(other) || other.starts_with(&place))
                {
                    return Some(Some((ours.to_path_buf(), theirs.to_path_buf())));
                }
            }
        }
        Some(None)
    }
}

/// The table writes a space, tab, newline or backslash as `\` and three octal digits.
#[cfg(target_os = "linux")]
fn unescaped(field: &[u8]) -> PathBuf {
    use std::os::unix::ffi::OsStringExt;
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
    std::ffi::OsString::from_vec(bytes).into()
}

#[cfg(all(test, target_os = "linux"))]
mod tests {
    use super::*;

    /// Whether `/home/notes` and `/vault` meet, with these mounts besides `/`.
    fn meet(mounts: &str) -> Option<(String, String)> {
        let table = format!("1 0 8:1 / / rw - ext4 /dev/sda rw\n{mounts}");
        let table = Table::parse(table.as_bytes()).unwrap();
        let (collection, vault) = (Path::new("/home/notes"), Path::new("/vault"));
        let (ours, theirs) = table.meeting(collection, vault).unwrap()?;
        let text = |path: PathBuf| path.to_str().unwrap().to_string();
        Some((text(ours), text(theirs)))
    }

    fn both(ours: &str, theirs: &str) -> Option<(String, String)> {
        Some((ours.to_string(), theirs.to_string()))
    }

    #[test]
    fn directories_that_only_look_alike_do_not_meet() {
        assert_eq!(meet(""), None);
        // Another file system, a neighbour whose name starts alike, a mount elsewhere.
        for mount in [
            "2 1 8:2 / /home rw - ext4 /dev/sdb rw",
            "2 1 8:2 /home/notes /vault/sources rw - ext4 /dev/sdb rw",
            "2 1 8:1 /home/notes2 /vault/sources rw - ext4 /dev/sda rw",
            "2 1 8:1 /home/notes /mnt rw - ext4 /dev/sda rw",
        ] {
            assert_eq!(meet(mount), None, "{mount}");
        }
    }

    #[test]
    fn a_mount_of_one_in_the_other_is_found() {
        for (mount, ours, theirs) in [
            // The collection, a directory of it and a file of it, in the vault.
            (
                "8:1 /home/notes /vault/sources/n",
                "/home/notes",
                "/vault/sources/n",
            ),
            (
                "8:1 /home/notes/.private/old /vault/x",
                "/home/notes",
                "/vault/x",
            ),
            (
                "8:1 /home/notes/a.md /vault/a.md",
                "/home/notes",
                "/vault/a.md",
            ),
            // A directory the collection is in, and the vault as such.
            ("8:1 /home /vault", "/home/notes", "/vault"),
            ("8:1 /home/notes/sub /vault", "/home/notes", "/vault"),
            // The other way round.
            (
                "8:1 /vault/sources /home/notes/v",
                "/home/notes/v",
                "/vault",
            ),
            ("8:1 /vault /home/notes", "/home/notes", "/vault"),
        ] {
            let line = format!("2 1 {mount} rw shared:1 - ext4 /dev/sda rw");
            assert_eq!(meet(&line), both(ours, theirs), "{mount}");
        }
    }

    #[test]
    fn a_third_place_mounted_in_both_is_found() {
        // The collection holds a second view of itself, with the third place in it.
        let mounts = "2 1 8:1 /home/notes /home/notes/.view rw - ext4 /dev/sda rw
3 2 8:2 /x /home/notes/.view/slot rw - ext4 /dev/sdb rw
4 1 8:2 /x/y /vault/sources/n rw - ext4 /dev/sdb rw";
        let found = both("/home/notes/.view/slot", "/vault/sources/n");
        assert_eq!(meet(mounts), found);
    }

    #[test]
    fn a_mount_that_another_hides_does_not_count() {
        let hidden = "2 1 8:1 /home/notes /vault/n rw - ext4 /dev/sda rw";
        assert!(meet(hidden).is_some());
        for over in ["/vault/n", "/vault"] {
            // On top of the first, it hangs from it; over a directory above, from `/`.
            let parent = if over == "/vault/n" { 2 } else { 1 };
            let table = format!("{hidden}\n3 {parent} 8:2 / {over} rw - ext4 /dev/sdb rw");
            assert_eq!(meet(&table), None, "{over}");
        }
    }

    #[test]
    fn names_in_the_table_are_read_as_they_are_escaped() {
        let field = br"/a\040b\134040\011c\9";
        assert_eq!(unescaped(field), Path::new("/a b\\040\tc\\9"));
    }

    #[test]
    fn a_table_that_makes_no_sense_is_not_used() {
        let good = "1 0 8:1 / / rw - ext4 /dev/sda rw\n";
        let parse = |line: &str| Table::parse(format!("{good}{line}").as_bytes());
        assert!(parse("2 1 0:4 net:[1] /run/n rw shared:1 master:2 - nsfs nsfs rw").is_some());
        for line in [
            "2 1 8:1 /home/notes /vau",
            "2 1 8:1 /home/notes /vault rw",
            "2 1 8:1 /home/notes /vault rw - ext4 /dev/sda",
            "2 1 8:1 /home/notes /vault rw - ext4 /dev/sda rw more",
            "x 1 8:1 /home/notes /vault rw - ext4 /dev/sda rw",
            "2  8:1 /home/notes /vault rw - ext4 /dev/sda rw",
            "2 1 8 /home/notes /vault rw - ext4 /dev/sda rw",
            "2 1 8:1:1 /home/notes /vault rw - ext4 /dev/sda rw",
            "2 1 8:1 /home/notes vault rw - ext4 /dev/sda rw",
            // Its parent is not there; its number is taken.
            "2 9 8:1 /home/notes /vault rw - ext4 /dev/sda rw",
            "1 1 8:1 /home/notes /vault rw - ext4 /dev/sda rw",
        ] {
            assert!(parse(line).is_none(), "{line}");
        }
        let empty = Table::parse(b"").unwrap();
        assert!(empty.meeting(Path::new("/a"), Path::new("/b")).is_none());
    }

    #[test]
    fn a_mount_below_a_directory_is_found() {
        let table = "1 0 8:1 / / rw - ext4 /dev/sda rw
2 1 8:1 /v/n/a.md /v/n/.import-0123456789abcdef.tmp rw - ext4 /dev/sda rw";
        let table = Table::parse(table.as_bytes()).unwrap();
        let below = |dir: &str| table.points_below(Path::new(dir)).count();
        assert_eq!([below("/v"), below("/v/n"), below("/v/other")], [1, 1, 0]);
        assert_eq!(below("/v/n/.import-0123456789abcdef.tmp"), 0);
    }

    #[test]
    fn the_table_of_this_machine_is_understood() {
        let dir = tempfile::tempdir().unwrap();
        let dir = dir.path().canonicalize().unwrap();
        let [a, b] = ["a", "b"].map(|name| dir.join(name));
        assert_eq!(meeting(&a, &b), Ok(None));
        assert_eq!(meeting(&dir, &b), Ok(Some((dir, b))));
    }
}
