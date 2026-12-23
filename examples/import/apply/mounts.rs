//! Whether a write to the vault could land in the collection through a mount. A bind mount
//! gives a directory or a file a second path that no look at the files reveals. Two rules
//! keep them apart, and Linux can answer for both:
//!
//! - All that an import writes to or takes for a copy is on the mount of the vault itself.
//!   The kernel says which mount an open file is on, so no path is compared.
//! - The vault is not to be seen in the collection through another mount, nor the other
//!   way round. The table of mounts says where on its file system each one starts. A file
//!   system can hold several spellings to be one name, so the names in the table are only
//!   compared to pick the mounts to look at, and roughly, as [`rough`] has it.

use std::collections::HashSet;
#[cfg(target_os = "linux")]
use std::fs;
use std::fs::File;
use std::path::{Component, Path, PathBuf};

use super::copy::{fold, is_or_holds};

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

/// The path of the collection, or of a mount in it, through which it and the vault are one
/// place or one is in the other. An error when it cannot be told. The caller has compared
/// the two directories themselves by [`is_or_holds`], which is enough on one mount.
pub fn meeting(
    mounts: &dyn Mounts,
    collection: &Path,
    vault: &Path,
) -> Result<Option<PathBuf>, String> {
    let Some(table) = mounts.table()? else {
        return Ok(None);
    };
    let (ours, theirs) = (mounts.id_of(collection)?, mounts.id_of(vault)?);
    let odd = || format!("{TABLE} could not be understood");
    let table = parse(&table).ok_or_else(odd)?;
    let their_place = place(&table, vault, &theirs).ok_or_else(odd)?;
    let our_place = place(&table, collection, &ours).ok_or_else(odd)?;
    if ours != theirs && our_place.meets(&their_place) {
        return Ok(Some(collection.to_path_buf()));
    }
    let others = table.into_iter().filter(|m| m.id != ours && m.id != theirs);
    let mut suspects = others.filter(|mount| mount.place(&[]).meets(&their_place));
    // One that cannot be looked at, such as one that another hides, may be in it.
    let inside = suspects.find(|mount| is_or_holds(collection, &mount.point).unwrap_or(true));
    Ok(inside.map(|mount| mount.point))
}

/// A line of the table: `root`, a directory or file of the file system `device`, is seen
/// at `point`.
struct Mount {
    id: String,
    device: String,
    root: PathBuf,
    point: PathBuf,
}

impl Mount {
    /// The place of a path on this mount, from its names below the mount point.
    fn place(&self, inside: &[Component<'_>]) -> Place {
        let path = inside
            .iter()
            .fold(self.root.clone(), |place, part| place.join(part));
        Place {
            device: self.device.clone(),
            path: rough(&path),
        }
    }
}

/// A path on a file system, wherever that is mounted, as [`rough`] has it.
#[derive(Debug, PartialEq, Eq)]
struct Place {
    device: String,
    path: Vec<String>,
}

impl Place {
    fn meets(&self, other: &Place) -> bool {
        self.device == other.device
            && (self.path.starts_with(&other.path) || other.path.starts_with(&self.path))
    }
}

/// The names of a path, the same for all spellings that a file system may hold to be one,
/// and for more: only what is left in ASCII of the folded names. Some file systems ignore
/// characters that cannot be seen, and none of those is in ASCII. A name with nothing left
/// is still a name.
fn rough(path: &Path) -> Vec<String> {
    let names = path.components().map(|name| {
        let mut name = fold(&name.as_os_str().to_string_lossy());
        name.retain(|c| c.is_ascii());
        name
    });
    names.collect()
}

/// `None` when a line has another form than it should, or two mounts have one number.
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
        let mut filled = fields.iter().enumerate().filter(|(i, _)| *i != source);
        let number = |field: &[u8]| !field.is_empty() && field.iter().all(u8::is_ascii_digit);
        let point = unescaped(point);
        let sound = rest.len() == dash + 4
            && filled.all(|(_, field)| !field.is_empty())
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
    let mounts: Vec<Mount> = mounts.collect::<Option<_>>()?;
    let ids: HashSet<&str> = mounts.iter().map(|mount| &*mount.id).collect();
    (ids.len() == mounts.len()).then_some(mounts)
}

/// Where a path on the mount `id` is on its file system. `None` when that makes no sense.
fn place(table: &[Mount], path: &Path, id: &str) -> Option<Place> {
    let mount = table.iter().find(|mount| mount.id == id)?;
    let parts: Vec<Component<'_>> = path.components().collect();
    // By number and not by name: the table can spell the names on the way another way.
    let inside = parts.get(mount.point.components().count()..)?;
    Some(mount.place(inside))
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
    path_of(bytes)
}

/// The path is one to look at, so a name that is not UTF-8 stays as it is.
#[cfg(unix)]
fn path_of(bytes: Vec<u8>) -> PathBuf {
    use std::os::unix::ffi::OsStringExt;
    std::ffi::OsString::from_vec(bytes).into()
}

/// Only Linux has a table.
#[cfg(not(unix))]
fn path_of(bytes: Vec<u8>) -> PathBuf {
    String::from_utf8_lossy(&bytes).into_owned().into()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn at(path: &str) -> Place {
        let (device, path) = path.split_once(' ').unwrap();
        let path = rough(Path::new(path));
        let device = device.to_string();
        Place { device, path }
    }

    #[test]
    fn places_meet_when_one_holds_the_other() {
        for (one, other, meet) in [
            ("8:1 /a", "8:1 /a", true),
            ("8:1 /a", "8:1 /a/b/c", true),
            ("8:1 /", "8:1 /a", true),
            ("8:1 /a", "8:1 /ab", false),
            ("8:1 /a/b", "8:1 /a/c", false),
            ("8:1 /a", "8:2 /a", false),
            // Spellings that a file system can hold to be one.
            ("8:1 /Vault/x", "8:1 /vAULT", true),
            ("8:1 /va\u{200d}ult", "8:1 /vault/x", true),
            ("8:1 /stra\u{df}e", "8:1 /STRASSE", true),
            ("8:1 /caf\u{e9}", "8:1 /cafe\u{301}", true),
            // It looks no closer than this at names, but a name is not nothing.
            ("8:1 /\u{6771}", "8:1 /\u{4eac}/x", true),
            ("8:1 /data/\u{6771}", "8:1 /data/vault", false),
            ("8:1 /data/\u{6771}", "8:1 /data", true),
        ] {
            assert_eq!(at(one).meets(&at(other)), meet, "{one} {other}");
            assert_eq!(at(other).meets(&at(one)), meet, "{other} {one}");
        }
    }

    #[test]
    fn a_path_below_a_mount_is_followed_to_its_place() {
        let mounts = br"1 0 8:1 / / rw - ext4 /dev/sda rw
2 1 8:2 /data\040x /mnt/a rw - tmpfs  rw";
        let table = parse(mounts).unwrap();
        let of = |path: &str, id: &str| place(&table, Path::new(path), id);
        assert_eq!(of("/mnt/A/b/c", "2"), Some(at("8:2 /data x/b/c")));
        assert_eq!(of("/mnt/a", "2"), Some(at("8:2 /data x")));
        assert_eq!(of("/mnt", "1"), Some(at("8:1 /mnt")));
        // Above its own mount, or on one that is not in the table.
        assert_eq!(of("/mnt", "2"), None);
        assert_eq!(of("/mnt", "3"), None);
    }

    #[test]
    fn a_table_that_makes_no_sense_is_not_used() {
        const ROOT: &str = "1 0 8:1 / / rw - ext4 /dev/sda rw\n";
        let good = |line: &str| parse(format!("{ROOT}{line}").as_bytes()).is_some();
        assert!(good("2 1 0:4 net:[1] /run/n rw shared:1 - nsfs nsfs rw"));
        for line in [
            "2 1 8:1 /collection /vau",
            "2 1 8:1 /collection /vault rw",
            "2 1 8:1 /collection /vault rw - ext4 /dev/sda",
            "2 1 8:1 /collection /vault rw - ext4 /dev/sda ",
            "2 1 8:1 /collection /vault rw - ext4  ",
            "2 1 8:1 /collection /vault rw -  /dev/sda rw",
            "2 1 8:1 /collection /vault  - ext4 /dev/sda rw",
            "2 1 8:1  /vault rw - ext4 /dev/sda rw",
            "2 1 8:1 /collection /vault rw - ext4 /dev/sda rw more",
            "x 1 8:1 /collection /vault rw - ext4 /dev/sda rw",
            "2  8:1 /collection /vault rw - ext4 /dev/sda rw",
            "2 1 8 /collection /vault rw - ext4 /dev/sda rw",
            "2 1 8:1:1 /collection /vault rw - ext4 /dev/sda rw",
            "2 1 8:1 /collection vault rw - ext4 /dev/sda rw",
            // The number is taken.
            "1 1 8:1 /collection /vault rw - ext4 /dev/sda rw",
        ] {
            assert!(!good(line), "{line}");
        }
    }

    #[test]
    fn names_in_the_table_are_read_as_they_are_escaped() {
        let field = br"/a\040b\134040\011c\9";
        assert_eq!(unescaped(field), Path::new("/a b\\040\tc\\9"));
        #[cfg(unix)]
        {
            use std::os::unix::ffi::OsStrExt;
            let path = unescaped(b"/c\xff");
            assert_eq!(path.as_os_str().as_bytes(), b"/c\xff");
        }
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn the_mounts_of_this_machine_are_understood() {
        let dir = tempfile::tempdir().unwrap();
        // `rough` leaves nothing of these names, which must not matter on one mount.
        let [a, b] = ["\u{6771}", "\u{4eac}"].map(|name| dir.path().join(name));
        for dir in [&a, &b] {
            fs::create_dir(dir).unwrap();
        }
        assert_eq!(meeting(&System, &a, &b), Ok(None));
        // /proc is always a mount of its own.
        let id = |path: &Path| System.id_of(path).unwrap();
        assert_eq!(id(&a), id(&b));
        assert_ne!(id(&a), id(Path::new("/proc")));
        assert!(System.id_of(&dir.path().join("gone")).is_err());
    }
}
