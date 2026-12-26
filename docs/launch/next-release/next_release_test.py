"""The drafts must agree with the evidence, the checkout and each other. No network.

    python3 docs/launch/next-release/next_release_test.py
"""

import hashlib
import io
import json
import os
import pathlib
import re
import subprocess
import tarfile
import tempfile
import textwrap
import unittest
import urllib.error

import compare
import post_publish
import reachable

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
STABLE, RC = "v0.2.0", "v0.2.0-rc.1"
# The commit of the tag v0.2.0. Its README has the patch; the one in the checkout has moved on.
RELEASED = "8f98e09245db7552a2be5c3d8576f72434e62238"
NOTES = {tag: post_publish.notes_for(tag).read_text() for tag in (STABLE, RC)}
GUIDE = (HERE / "README.md").read_text()
PATCH = (HERE / "readme.patch").read_text()
EVIDENCE = json.loads((HERE / "evidence.json").read_text())


def applied(text, *options):
    """A README with the patch applied, or taken out with -R, and what git said if that fails."""
    with tempfile.TemporaryDirectory() as tmp:
        copy = pathlib.Path(tmp) / "README.md"
        copy.write_text(text)
        r = subprocess.run(["git", "apply", *options, str(HERE / "readme.patch")], cwd=tmp, capture_output=True, text=True)
        return (None if r.returncode else copy.read_text()), r.stderr


def released(*paths):
    """These files as v0.2.0 has them, as a tar archive. git fails if one is not there."""
    return subprocess.run(["git", "archive", RELEASED, "--", *paths], cwd=REPO, check=True, stdout=subprocess.PIPE).stdout


def readmes(text):
    """The README without the patch and with it, made from whichever of the two this is."""
    patched, why = applied(text)
    original, why_not_back = applied(text, "-R")
    if (patched is None) == (original is None):
        raise AssertionError("README.md has changed since the patch was made:\n" + why + why_not_back)
    pair = (text, patched) if original is None else (original, text)
    if applied(pair[0])[0] != pair[1] or applied(pair[1], "-R")[0] != pair[0] or pair[0] == pair[1]:
        raise AssertionError("The patch does not lead from one README to the other and back")
    return pair


with tarfile.open(fileobj=io.BytesIO(released("README.md"))) as _tar:
    ORIGINAL, PATCHED = readmes(_tar.extractfile("README.md").read().decode())


def anchors(text):
    """The anchors GitHub gives the headings of a page."""
    text = re.sub(r"^(`{3,}).*?^\1[ \t]*$", "", text, flags=re.M | re.S)
    return {re.sub(r"[^\w\- ]", "", h.lower()).strip().replace(" ", "-")
            for h in re.findall(r"^#+ (.*)$", text, re.M)}


def broken(text, base):
    """The links of a page to files of this repository that lead nowhere."""
    bad = []
    for target in re.findall(r"\]\(([^)\s]+)\)", text):
        path, _, anchor = target.partition("#")
        own = re.match(r"https://github\.com/bigthonk/exograph/(?:blob|tree)/v0\.2\.0(?:-rc\.1)?/(.*)", path)
        if own:
            file = REPO / own[1]
        elif re.match(r"\w+:", path):
            continue
        else:
            file = (base / path).resolve() if path else None
        page = text if file is None else file.read_text() if file.is_file() and file.suffix == ".md" else None
        if (file and not file.exists()) or (anchor and page is not None and anchor not in anchors(page)):
            bad.append(target)
    return bad


class Drafts(unittest.TestCase):
    def test_the_guide_shows_the_evidence(self):
        shown = re.search(r"<!-- compare\.py.*?-->\n(.*?)<!-- end -->", GUIDE, re.S)[1]
        self.assertEqual(shown, compare.table(EVIDENCE))

    def test_the_evidence_is_of_the_pinned_builds(self):
        self.assertEqual(set(EVIDENCE["answers"]), set(compare.QUESTIONS))
        for which, pin in compare.BUILDS.items():
            build = EVIDENCE["builds"][which]
            self.assertEqual(build["name"], pin["name"])
            self.assertEqual(set(build["stamps"]), set(compare.TARGETS))
        self.assertEqual(set(EVIDENCE["builds"]["candidate"]["stamps"].values()), {compare.BUILDS["candidate"]["revision"]})

    def test_the_evidence_has_the_files_of_the_pinned_builds(self):
        for which, pin in compare.BUILDS.items():
            sums = "".join("%s  %s\n" % (d, n) for n, d in EVIDENCE["builds"][which]["files"].items())
            self.assertEqual(hashlib.sha256(sums.encode()).hexdigest(), pin["sums"], which)

    def test_the_guide_names_the_pinned_candidate(self):
        pin = compare.BUILDS["candidate"]
        self.assertIn("`%s`" % pin["name"], GUIDE)
        self.assertIn("reachable.py %s origin/main" % pin["revision"][:9], GUIDE)

    def test_the_journeys_that_the_guide_names_are_there(self):
        cited = re.findall(r"\]\(\.\./\.\./\.\./(ui/e2e/[^)]+\.e2e\.ts)\): ([^|]+) \|", GUIDE)
        self.assertEqual({pathlib.Path(path).name.split(".")[0] for path, _ in cited},
                         {"briefing", "first-five-minutes", "graph-growth", "motion-a11y", "welcome"})
        for path, titles in cited:
            source = (REPO / path).read_text()
            for title in re.findall(r'"([^"]+)"', titles) or self.fail(path):
                self.assertTrue(re.search(r"\btest\(\s*'" + re.escape(title) + "'", source), "%s: %s" % (path, title))

    def test_both_notes_say_the_same_of_the_program(self):
        def shared(tag):
            self.assertEqual(set(re.findall(r"v0\.2\.0(?:-\w+(?:\.\w+)*)?", NOTES[tag])), {tag})
            text = NOTES[tag].replace(tag, "TAG")
            parts = dict(re.findall(r"^## ([^\n]*)\n(.*?)(?=^## |\Z)", text, re.M | re.S))
            return {h: p for h, p in parts.items() if h not in ("Install", "Upgrade from 0.1.0", "Try this prerelease")}
        self.assertEqual(shared(STABLE), shared(RC))
        self.assertEqual(len(shared(RC)), 4)
        opening = NOTES[RC].replace(RC, STABLE).split("\n\n")
        self.assertTrue(opening.pop(1).startswith("**This is a prerelease of 0.2.0"))
        opening[0] = opening[0].replace("the first one built", "the first full release built")
        self.assertEqual(opening[:2], NOTES[STABLE].split("\n\n")[:2])

    def test_the_installers_are_those_of_the_right_version(self):
        def commands(tag):
            return [line.strip() for line in NOTES[tag].splitlines() if "/releases/" in line]
        at = "https://github.com/bigthonk/exograph/releases/download/%s/%s"
        self.assertEqual(commands(RC), ['curl -fsSL -o "$trial/install.sh" ' + at % (RC, "install.sh")])
        # The install command, the two files to check by hand, and the way back.
        self.assertEqual(commands(STABLE), [
            "curl -fsSL %s | sh" % at % (STABLE, "install.sh"),
            "curl -fsSL -O %s -O %s" % (at % (STABLE, "install.sh"), at % (STABLE, "SHA256SUMS")),
            "curl -fsSL %s | sh" % at % ("v0.1.0", "install.sh")])

    def test_the_prerelease_does_not_send_anyone_to_the_usual_install(self):
        self.assertIn("still give you 0.1.0", NOTES[RC])
        for usual in ("releases/latest", "brew install", "brew upgrade", "~/.local/bin"):
            self.assertNotIn(usual, NOTES[RC])

    def test_upgrade_and_way_back(self):
        self.assertEqual(EVIDENCE["returning"], {
            "notes at once": True,
            "code before sync": False,
            "code after sync": True,
            "config and note unchanged": True,
            "after going back, the old line": True,
            "after going back, the new line": True,
            "after going back, code": True,
            "restored backup, the old line": True,
            "restored backup, the later line": False,
        })

    def test_the_patch_applies_and_its_links_work(self):
        linked = {path for path in re.findall(r"\]\(([^)\s#]+)", PATCHED) if not re.match(r"\w+:", path)}
        self.assertIn("docs/GUIDE.md", linked)
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["tar", "-x", "-C", tmp], input=released(*sorted(linked)), check=True)
            self.assertEqual(broken(PATCHED, pathlib.Path(tmp)), [])

    def test_the_patch_is_known_before_and_after_it_is_applied(self):
        self.assertNotEqual(ORIGINAL, PATCHED)
        for text in (ORIGINAL, PATCHED):
            self.assertEqual(readmes(text), (ORIGINAL, PATCHED))

    def test_a_readme_that_the_patch_no_longer_fits_is_refused(self):
        old, new = (post_publish.changed(PATCH, sign) for sign in "-+")
        both = [line for line in ORIGINAL.splitlines() if line.startswith("You need macOS or Linux on")]
        self.assertEqual(len(both), 1)
        for text, touched in ((ORIGINAL, old + both), (PATCHED, new + both)):
            for line in touched:
                self.assertIn(line + "\n", text)
                for other in ("", line + " Changed.\n"):
                    with self.assertRaisesRegex(AssertionError, "has changed since", msg=line):
                        readmes(text.replace(line + "\n", other))
        # A patch that went in by half.
        first = PATCHED[:PATCHED.index("### Your first prompt\n")]
        with self.assertRaisesRegex(AssertionError, "has changed since"):
            readmes(first + ORIGINAL[ORIGINAL.index("### Your first prompt\n"):])

    def test_the_guide_has_the_digest_that_the_essays_need(self):
        readme = PATCHED
        start = readme.index("## Limits\n")
        limits = readme[start:readme.index("## Does it work?\n", start)]
        self.assertIn("`%s`" % hashlib.sha256(limits.encode()).hexdigest(), GUIDE)
        # The other passages that the essays hold are as they were.
        for first, last in (("## The mission\n", "## For AI agents\n"),
                            ("## The handoff\n", "## What is on your disk\n")):
            self.assertEqual(*(t[t.index(first):t.index(last)] for t in (ORIGINAL, readme)))

    def test_links(self):
        for page in ("README.md", "release-notes.md", "prerelease-notes.md", "social-preview.md"):
            self.assertEqual(broken((HERE / page).read_text(), HERE), [], page)

    def test_a_broken_link_is_seen(self):
        for link in ("nowhere.md", "README.md#nowhere", "#nowhere",
                     "https://github.com/bigthonk/exograph/blob/v0.2.0/docs/GUIDE.md#nowhere",
                     "https://github.com/bigthonk/exograph/blob/v0.2.0-rc.1/docs/GUIDE.md#nowhere"):
            self.assertEqual(broken("# Page\n[x](%s)" % link, HERE), [link])


class Pins(unittest.TestCase):
    """compare.py must refuse files other than the pinned ones."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)
        names = ["exograph-v9-%s.tar.gz" % t for t in compare.TARGETS] + ["install.sh"]
        for name in names:
            (self.dir / name).write_text(name)
        self.write_sums(names)

    def write_sums(self, names):
        sums = "".join("%s  %s\n" % (compare.sha256(self.dir / n), n) for n in names)
        (self.dir / "SHA256SUMS").write_text(sums)
        self.pin = {"name": "v9", "sums": hashlib.sha256(sums.encode()).hexdigest()}

    def test_the_pinned_files_pass(self):
        self.assertEqual(len(compare.verify(self.dir, self.pin)), 5)

    def test_others_do_not(self):
        with self.assertRaisesRegex(ValueError, "is not the SHA256SUMS"):
            compare.verify(self.dir, {**self.pin, "sums": "0" * 64})
        (self.dir / "install.sh").write_text("other")
        with self.assertRaisesRegex(ValueError, "install.sh is not the file"):
            compare.verify(self.dir, self.pin)
        self.write_sums(["install.sh"])
        with self.assertRaisesRegex(ValueError, "names"):
            compare.verify(self.dir, self.pin)


class Reachable(unittest.TestCase):
    def test_only_folders_that_nothing_opens(self):
        before = {"ui/src/main.tsx": "import { App } from './app';", "ui/src/app/index.ts": ""}
        after = {
            "ui/src/main.tsx": "import { App } from './app';\nimport './look.css?inline';",
            "ui/src/look.css": "",
            "ui/src/app/index.ts": "export * from '../atlas/open/view';\nconst late = import('../late');",
            "ui/src/atlas/open/view.tsx": "",
            "ui/src/late/index.tsx": "",
            "ui/src/atlas/shut/index.ts": "import '../open/view';",
            "ui/src/atlas/shut/deep/more.ts": "",
            "ui/src/recap/day.ts": "",
            "ui/src/recap/player/index.ts": "",
        }
        self.assertEqual(reachable.unopened(before, after), ["ui/src/atlas/shut", "ui/src/recap"])
        self.assertEqual(reachable.reached({
            "ui/src/main.tsx": "import(`./a/view`); import(`./b/${name}`); import raw from './c.txt?raw';",
            "ui/src/a/view.tsx": "", "ui/src/b/view.tsx": "", "ui/src/c.txt": ""}),
            {"ui/src/main.tsx", "ui/src/a/view.tsx", "ui/src/c.txt"})
        with self.assertRaisesRegex(ValueError, "not there"):
            reachable.reached({"ui/src/main.tsx": "import './gone';"})


def archive(tag, target, revision):
    stem, out = "exograph-%s-%s" % (tag, target), io.BytesIO()
    binary = b"\0exograph-revision=%s;\0" % revision.encode()
    with tarfile.open(fileobj=out, mode="w:gz") as t:
        info = tarfile.TarInfo(stem + "/exograph")
        info.size = len(binary)
        t.addfile(info, io.BytesIO(binary))
    return out.getvalue()


class Install(unittest.TestCase):
    """The patched README's install commands, run in a made-up home that has 0.1.0 and a Codex server."""

    # Stand-ins: curl hands out an installer, whose program connects Codex as 0.1.0 does.
    PROGRAM = """#!/bin/sh
case "$*" in
--version) echo "exograph %s" ;;
init) echo "server of %s" > "$HOME/.codex/config.toml" ;;
*) exit 2 ;;
esac
"""
    INSTALLER = """#!/bin/sh
[ "$*" = "-fsSL https://github.com/bigthonk/exograph/releases/latest/download/install.sh" ] || exit 22
cat <<'INSTALLER'
mkdir -p "$HOME/.local/bin"
cat > "$HOME/.local/bin/exograph" <<'PROGRAM'
%sPROGRAM
chmod +x "$HOME/.local/bin/exograph"
INSTALLER
"""

    def installed(self, before, curl):
        """What Codex has after the commands, pasted one block after the other."""
        section = PATCHED[PATCHED.index("## Install\n"):PATCHED.index("### Your first prompt\n")]
        blocks = re.findall(r"^```sh\n(.*?)^```", section, re.M | re.S)
        self.assertEqual([("install.sh" in b, "exograph init" in b) for b in blocks], [(True, False), (False, True)])
        with tempfile.TemporaryDirectory() as tmp:
            home, tools = pathlib.Path(tmp) / "home", pathlib.Path(tmp) / "tools"
            for d in (home / ".local/bin", home / ".codex", tools):
                d.mkdir(parents=True)
            (home / ".codex/config.toml").write_text("mine\n")
            (tools / "curl").write_text(curl)
            (tools / "curl").chmod(0o755)
            if before:
                (home / ".local/bin/exograph").write_text(self.PROGRAM % (before, before))
                (home / ".local/bin/exograph").chmod(0o755)
            for block in blocks:
                subprocess.run(["bash", "-c", block], capture_output=True, text=True, env={
                    **os.environ, "HOME": str(home), "PATH": "%s:%s" % (tools, os.environ["PATH"])})
            return (home / ".codex/config.toml").read_text()

    def latest(self, version):
        return self.INSTALLER % (self.PROGRAM % (version, version))

    def test_init_runs_for_0_2_0_alone(self):
        for before in (None, "0.1.0"):
            self.assertEqual(self.installed(before, self.latest("0.2.0")), "server of 0.2.0\n")
            for other in ("0.1.0", "0.2.0-rc.1", "0.12.0"):
                self.assertEqual(self.installed(before, self.latest(other)), "mine\n", other)

    def test_a_failed_download_leaves_codex_alone(self):
        for before in (None, "0.1.0"):
            self.assertEqual(self.installed(before, "#!/bin/sh\nexit 22\n"), "mine\n")


class Trial(unittest.TestCase):
    """The commands that touch somebody's memory, run in a made-up home."""

    # Stand-ins: curl hands out an installer, which installs a program that writes in its memory.
    CURL = """#!/bin/sh
[ "$1 $2" = "-fsSL -o" ] && [ "$4" = "https://github.com/bigthonk/exograph/releases/download/%s/install.sh" ] || exit 22
cat > "$3" <<'INSTALLER'
[ "$EXOGRAPH_VERSION" = "%s" ] || exit 1
mkdir -p "${EXOGRAPH_INSTALL_DIR:-$HOME/.local/bin}"
cat > "${EXOGRAPH_INSTALL_DIR:-$HOME/.local/bin}/exograph" <<'PROGRAM'
#!/bin/sh
[ "$2" = --root ] || exit 2
case "$#: $1 $4" in
"4: init --no-clients") exec mkdir -p "$3/vaults" ;;
"4: ui --open") ;;
*) exit 2 ;;
esac
cat "$3/vaults/note.md" 2>/dev/null
echo changed | tee "$3/exograph.toml" "$3/vaults/note.md" > /dev/null
PROGRAM
chmod +x "${EXOGRAPH_INSTALL_DIR:-$HOME/.local/bin}/exograph"
INSTALLER
""" % (RC, RC)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name) / "home"
        self.tools = pathlib.Path(tmp.name) / "tools"
        self.real = pathlib.Path(tmp.name) / "elsewhere"
        for d in (self.home / ".local/bin", self.tools, self.real / "notes"):
            d.mkdir(parents=True)
        (self.home / ".local/bin/exograph").write_text("0.1.0")
        (self.tools / "curl").write_text(self.CURL)
        (self.tools / "curl").chmod(0o755)
        (self.real / "exograph.toml").write_text("mine")
        (self.real / "notes/note.md").write_text("my note\n")
        (self.real / "vaults").symlink_to(self.real / "notes")

    def files(self):
        return {p: p.read_bytes() for d in (self.home, self.real) for p in d.rglob("*") if p.is_file()}

    def tried(self, change=lambda block: block):
        """The run, and the one folder that it made. Nothing else may change."""
        block = re.search(r"^```sh\n(.*?)^```", NOTES[RC].split("## Try this prerelease")[1], re.M | re.S)[1]
        before = self.files()
        folders = set(self.home.iterdir())
        r = subprocess.run(["bash", "-c", change(block)], capture_output=True, text=True, env={
            **os.environ, "HOME": str(self.home), "PATH": "%s:%s" % (self.tools, os.environ["PATH"]),
            "EXOGRAPH_VERSION": "v0.1.0"})
        (trial,) = set(self.home.iterdir()) - folders
        self.assertEqual({p: d for p, d in self.files().items() if trial not in p.parents}, before)
        self.assertEqual(r.stdout.splitlines()[0], "Trial folder: %s" % trial)
        return r, trial

    def backup(self):
        (block,) = re.findall(r"^   ```sh\n(.*?)^   ```", NOTES[STABLE], re.M | re.S)
        return textwrap.dedent(block)

    def test_the_backup_is_whole_private_and_new_each_time(self):
        command = self.backup()
        (self.home / "exograph").symlink_to(self.real)
        before = self.files()
        for _ in range(2):
            r = subprocess.run(["bash", "-c", "umask 022; " + command], capture_output=True, text=True,
                               env={**os.environ, "HOME": str(self.home)})
            copy = pathlib.Path(r.stdout.strip().removeprefix("Copied to "))
            self.assertEqual((copy / "vaults/note.md").read_text(), "my note\n", r.stderr)
            self.assertEqual(copy.parent.stat().st_mode & 0o777, 0o700)
            self.assertFalse(any(p.is_symlink() for p in copy.rglob("*")))
        self.assertEqual(len(self.files()), len(before) + 2 * 3)      # one note is in two folders
        self.real.rename(self.real.with_name("gone"))
        r = subprocess.run(["bash", "-c", command], capture_output=True, text=True, env={**os.environ, "HOME": str(self.home)})
        self.assertEqual(r.stdout, "")

    def test_it_works_on_a_copy_even_of_linked_folders(self):
        (self.home / "exograph").symlink_to(self.real)
        (self.home / "exograph-rc").mkdir()
        (self.home / "exograph-rc/kept.txt").write_text("kept")
        trials = set()
        for _ in range(2):
            r, trial = self.tried()
            self.assertEqual((r.returncode, r.stdout.splitlines()[1:]), (0, ["my note"]), r.stderr)
            self.assertEqual((trial / "memory/vaults/note.md").read_text(), "changed\n")
            trials.add(trial)
        self.assertEqual(len(trials), 2)

    def test_it_stops_at_a_failure(self):
        r, trial = self.tried()             # no memory to copy
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((trial / "memory").exists())
        (self.home / "exograph").symlink_to(self.real)
        (self.tools / "curl").write_text("#!/bin/sh\nexit 22\n")
        r, trial = self.tried()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(list(trial.iterdir()), [])

    def both_copies(self, change=lambda block: block):
        """Runs the backup and the trial. Yields each run and the copy it made, or None."""
        folders = set(self.home.iterdir())
        r = subprocess.run(["bash", "-c", change(self.backup())], capture_output=True, text=True,
                           env={**os.environ, "HOME": str(self.home)})
        made = [d / "memory" for d in set(self.home.iterdir()) - folders]
        yield r, made[0] if made else None
        r, trial = self.tried(change)
        yield r, trial / "memory" if (trial / "memory").exists() else None

    def test_no_copy_follows_a_link_out_of_the_memory(self):
        outside = self.home / "private"
        outside.mkdir()
        (outside / "marker.txt").write_text("not for a copy")
        (self.home / "exograph").symlink_to(self.real)
        # What may be a link is one here, so the search has to go on behind each.
        vaults, people = self.home / "my-vaults", self.home / "people"
        (self.real / "vaults").unlink()
        (self.real / "notes").rename(vaults)
        (self.real / "vaults").symlink_to(vaults)
        (people / "alice/deep").mkdir(parents=True)
        (vaults / "person").symlink_to(people)
        others = {self.real: ("credentials", "index", "mirrors"), vaults: ("team", "agent")}
        for parent, names in others.items():
            for name in names:
                (self.home / name).mkdir()
                (parent / name).symlink_to(self.home / name)
        places = [self.real / name for name in ("private", "with space", ".hidden", "exograph.toml.old")]
        places += [vaults / name for name in ("private", "org", "exograph.toml", "mirrors")]
        places += [people / name for name in ("bob", "person", "alice/deep/private")]
        places += [self.home / name / "private" for names in others.values() for name in names]
        for link in places:
            for target in (outside, outside / "marker.txt", outside / "gone"):
                link.symlink_to(target)
                before = self.files()
                for r, copy in self.both_copies():
                    self.assertNotEqual(r.returncode, 0, link)
                    self.assertIsNone(copy, link)
                    self.assertIn("Nothing was copied", r.stdout)
                    self.assertIn(link.name, r.stdout)
                self.assertEqual(self.files(), before)
                link.unlink()
        for r, copy in self.both_copies():
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue((copy / "vaults/person/alice/deep").is_dir())

    def assert_no_copy(self, named, change=lambda block: block):
        for r, copy in self.both_copies(change):
            self.assertNotEqual(r.returncode, 0, named)
            self.assertIsNone(copy, named)
            self.assertIn("Nothing was copied", r.stdout)
            self.assertIn(named, r.stdout.splitlines())

    def test_the_folder_searched_is_the_folder_copied(self):
        # `cd` alone takes `current/..` for the folder with `current` in it, and `cp` for that of its target.
        here, there = self.home / "exograph", self.home / "moved/exograph"
        for memory in (here, there):
            (memory / "vaults/person/alice").mkdir(parents=True)
            (memory / "exograph.toml").write_text(str(memory))
        (self.home / "moved/child").mkdir()
        (self.home / "current").symlink_to(self.home / "moved/child")
        (self.home / "private").mkdir()
        for given in ("memory=~/current/../exograph", "cd ~; memory=./current/../exograph"):
            def change(block):
                self.assertEqual(block.count("memory=~/exograph\n"), 1)
                return block.replace("memory=~/exograph\n", given + "\n")
            for r, copy in self.both_copies(change):
                self.assertEqual((r.returncode, (copy / "exograph.toml").read_text().strip()),
                                 (0, "changed" if "Trial folder" in r.stdout else str(there)), r.stderr)
            link = there / "vaults/person/alice/private"
            link.symlink_to(self.home / "private")
            self.assert_no_copy("./vaults/person/alice/private", change)
            link.unlink()

    def test_a_memory_that_is_no_folder_is_not_copied(self):
        (self.home / "private.txt").write_text("not for a copy")
        (self.home / "exograph").symlink_to(self.home / "private.txt")
        for r, copy in self.both_copies():
            self.assertNotEqual(r.returncode, 0)
            self.assertIsNone(copy)

    def test_what_may_be_a_link_leads_to_its_own_kind(self):
        (self.home / "exograph").symlink_to(self.real)
        (self.real / "vaults").unlink()
        (self.real / "vaults").mkdir()
        outside = self.home / "private"
        (outside / "deep").mkdir(parents=True)
        (outside / "marker.txt").write_text("not for a copy")
        (outside / "deep/link").symlink_to(outside)
        (self.real / "exograph.toml").unlink()
        cases = [("exograph.toml", target) for target in (outside, outside / "deep", outside / "gone")]
        cases += [(name, target) for target in (outside / "marker.txt", outside / "gone") for name in (
            "credentials", "index", "mirrors", "vaults", "vaults/person", "vaults/team", "vaults/agent")]
        for name, target in cases:
            if name == "vaults":
                (self.real / name).rmdir()
            (self.real / name).symlink_to(target)
            self.assert_no_copy("./" + name)
            (self.real / name).unlink()
            (self.real / "vaults").mkdir(exist_ok=True)

    def test_what_may_be_a_link_is_copied_whole(self):
        (self.real / "vaults").unlink()
        moved, own = self.home / "moved", {}
        (self.real / "vaults").mkdir()
        (self.real / "vaults/note.md").write_text("my note\n")
        for name in ("credentials", "index", "mirrors", "vaults/person", "vaults/team", "vaults/agent"):
            folder = moved / name.replace("/", "-")
            folder.mkdir(parents=True)
            (folder / "kept.txt").write_text(name)
            (self.real / name).symlink_to(folder)
            own[name + "/kept.txt"] = name
        (self.real / "exograph.toml").rename(moved / "dotfile.toml")
        (self.real / "exograph.toml").symlink_to(moved / "dotfile.toml")
        (self.home / "exograph").symlink_to(self.real)
        for r, copy in self.both_copies():
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual({n: (copy / n).read_text() for n in own}, own)
            self.assertTrue((copy / "exograph.toml").is_file())
            self.assertFalse(any(p.is_symlink() for p in copy.rglob("*")))
        self.assertEqual((moved / "dotfile.toml").read_text(), "mine")

    def test_it_can_start_without_a_memory(self):
        (init,) = re.findall(r"replace the `cp` line with `([^`]+)`", NOTES[RC])
        r, trial = self.tried(lambda block: re.sub(r"^cp .*$", lambda _: init, block, flags=re.M))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((trial / "memory/exograph.toml").read_text(), "changed\n")


def formula(tag, files):
    """The lines of packaging/homebrew/formula.sh's text that name a version or a download."""
    def machine(cpu, target):
        name = "exograph-%s-%s.tar.gz" % (tag, target)
        return ('    on_%s do\n      url "https://github.com/bigthonk/exograph/releases/download/%s/%s"\n'
                '      sha256 "%s"\n    end\n' % (cpu, tag, name, post_publish.sha256(files[name])))
    return '  version "%s"\n\n' % tag[1:] + "\n".join(
        "  on_%s do\n%s  end\n" % (os_, machine("arm", "aarch64-" + rest) + machine("intel", "x86_64-" + rest))
        for os_, rest in (("macos", "apple-darwin"), ("linux", "unknown-linux-musl")))


class Published:
    """A made-up release as the public addresses give it, in `pages`."""

    REVISION = "ab" * 20

    def __init__(self, tag="v0.2.0"):
        self.tag, stable = tag, "-" not in tag
        self.files = {"exograph-%s-%s.tar.gz" % (tag, t): archive(tag, t, self.REVISION) for t in post_publish.TARGETS}
        self.files["install.sh"] = b'#!/bin/sh\nSCRIPT_VERSION="%s"\n' % tag.encode()
        self.sums = "".join("%s  %s\n" % (post_publish.sha256(d), n) for n, d in self.files.items()).encode()
        self.files["SHA256SUMS"] = self.sums
        self.release = {"draft": False, "prerelease": not stable, "tag_name": tag,
                        "body": NOTES[tag].replace("\n", "\r\n"), "assets": [{"name": n} for n in self.files]}
        self.commit = {"sha": self.REVISION}
        old = b'#!/bin/sh\nSCRIPT_VERSION="v0.1.0"\n'
        self.old_files = {"exograph-v0.1.0-%s.tar.gz" % t: t.encode() for t in post_publish.TARGETS}
        self.old_files["install.sh"] = old
        self.public = {"name": "v0.1.0",
                       "files": {n: post_publish.sha256(d) for n, d in self.old_files.items()}}
        self.old_files["SHA256SUMS"] = "".join("%s  %s\n" % (d, n) for n, d in self.public["files"].items()).encode()
        self.latest = {"tag_name": tag if stable else "v0.1.0"}
        self.latest_script = self.files["install.sh"] if stable else old
        self.readme = (PATCHED if stable else ORIGINAL).encode()
        self.formula = formula(*((tag, self.files) if stable else ("v0.1.0", self.old_files)))
        self.crate = {"crate": {"max_version": "0.1.0"}}

    def get(self, url):
        pages = {
            post_publish.API + "/releases/tags/" + self.tag: self.release,
            post_publish.API + "/commits/" + self.tag: self.commit,
            post_publish.API + "/releases/latest": self.latest,
            post_publish.CRATE: self.crate,
            post_publish.RAW + "bigthonk/exograph/%s/README.md" % self.tag: self.readme,
            post_publish.FORMULA: self.formula.encode(),
            post_publish.DOWNLOAD + "latest/download/install.sh": self.latest_script,
        }
        pages.update({post_publish.DOWNLOAD + "download/%s/%s" % (self.tag, n): d for n, d in self.files.items()})
        pages.update({post_publish.DOWNLOAD + "download/v0.1.0/" + n: d for n, d in self.old_files.items()})
        page = pages[url]
        if page is None:
            raise urllib.error.HTTPError(url, 404, "Not Found", None, None)
        return page if isinstance(page, bytes) else json.dumps(page).encode()

    def failures(self):
        return [what for what, holds, _ in post_publish.checks(
            self.tag, self.REVISION, self.sums, NOTES[self.tag], PATCH, "0.1.0", self.get, self.public) if not holds]


class PostPublish(unittest.TestCase):
    def test_a_good_release_passes(self):
        self.assertEqual(Published().failures(), [])
        self.assertEqual(Published("v0.2.0-rc.1").failures(), [])

    def damaged(self, expected, tag="v0.2.0", **change):
        p = Published(tag)
        for name, value in change.items():
            old = getattr(p, name)
            setattr(p, name, {**old, **value} if isinstance(value, dict) else value)
        self.assertEqual(p.failures(), expected)

    def test_each_fault_is_seen(self):
        self.damaged(["the release is published"], release={"draft": True})
        self.damaged(["it is a full release"], release={"prerelease": True})
        self.damaged(["the tag is at the reviewed commit"], commit={"sha": "cd" * 20})
        self.damaged(["the notes are the reviewed ones"], release={"body": NOTES[STABLE].replace("pre-alpha", "stable")})
        self.damaged(["the notes are the reviewed ones"], release={"body": None})
        self.damaged(["the tag's README has the patch"], readme=ORIGINAL.encode())
        old = post_publish.changed(PATCH, "-")[0]
        self.damaged(["the tag's README has the patch"], readme=(PATCHED + old + "\n").encode())
        self.damaged(["it is the latest release"], latest={"tag_name": "v0.1.0"})
        self.damaged(["the README's command gets this installer"], latest_script=b"another")
        good = Published()
        a, b = (post_publish.sha256(good.files["exograph-v0.2.0-%s.tar.gz" % t]) for t in post_publish.TARGETS[:2])
        for text in ("", formula("v0.1.0", good.old_files), good.formula.replace('"0.2.0"', '"0.1.0"'),
                     good.formula.replace(a, "@").replace(b, a).replace("@", b),
                     re.sub(r"on_(arm|intel)", lambda m: "on_intel" if m[1] == "arm" else "on_arm", good.formula)):
            self.damaged(["the Homebrew tap has it"], formula=text)
        self.damaged(["crates.io has 0.1.0, as the notes say"], crate={"crate": {"max_version": "0.2.0"}})

    def test_a_prerelease_must_not_reach_everyone(self):
        tag = "v0.2.0-rc.1"
        self.damaged(["it is a prerelease"], tag, release={"prerelease": False})
        for other in (tag, "v0.0.9"):
            self.damaged(["latest is still v0.1.0"], tag, latest={"tag_name": other})
        good = Published(tag)
        usual, direct = "releases/latest/download/", "releases/download/%s/" % tag
        self.damaged(["the tag's README has the usual install command and no other",
                      "the tag's README does not have the patch"], tag,
                     readme=good.readme.decode().replace(usual, direct).encode())
        self.damaged(["the tag's README has the usual install command and no other"], tag,
                     readme=good.readme.replace(b"bigthonk/exograph/releases/latest", b"other/exograph/releases/latest"))
        self.damaged(["the tag's README does not have the patch"], tag, readme=PATCHED.encode())
        for script in (good.files["install.sh"], good.latest_script + b"exit 1\n"):
            self.damaged(["the README's command still gets the installer of v0.1.0"], tag, latest_script=script)
        self.damaged(["the notes are the reviewed ones"], tag, release={"body": NOTES[STABLE]})
        for name in good.old_files:
            for page in (None, b"another"):
                self.damaged(["every file of v0.1.0 is as it was"], tag, old_files={name: page})
        a, b = (good.public["files"]["exograph-v0.1.0-%s.tar.gz" % t] for t in post_publish.TARGETS[:2])
        for text in ("", good.formula.replace('"0.1.0"', '"0.0.9"'), good.formula.replace(a, "00"),
                     good.formula.replace(a, "@").replace(b, a).replace("@", b),
                     good.formula + formula(tag, good.files), formula(tag, good.files),
                     re.sub(r"on_(arm|intel)", lambda m: "on_intel" if m[1] == "arm" else "on_arm", good.formula)):
            self.damaged(["the Homebrew tap still has v0.1.0"], tag, formula=text)

    def test_other_files_are_seen(self):
        target = post_publish.TARGETS[0]
        name = "exograph-v0.2.0-%s.tar.gz" % target
        self.damaged(["every file has its reviewed checksum", "each executable is stamped with the commit"],
                     files={name: archive("v0.2.0", target, "cd" * 20)})
        whole = archive("v0.2.0", target, Published.REVISION)
        for other in (b"", b"not an archive", whole[:60], archive("v0.1.0", target, Published.REVISION)):
            self.damaged(["every file has its reviewed checksum", "each executable is stamped with the commit"],
                         files={name: other})
        self.damaged(["SHA256SUMS is the reviewed one"], files={"SHA256SUMS": b"0  install.sh\n"})
        self.damaged(["every file has its reviewed checksum", "install.sh installs this release",
                      "the README's command gets this installer"], files={"install.sh": b"another"})

    def test_a_missing_or_extra_file_is_seen(self):
        p = Published()
        p.release["assets"].append({"name": "notes.txt"})
        self.assertEqual(p.failures(), ["it has the six files"])
        p = Published()
        p.release["assets"] = [a for a in p.release["assets"] if a["name"] != "SHA256SUMS"]
        self.assertEqual(p.failures(), ["it has the six files", "SHA256SUMS is the reviewed one"])


if __name__ == "__main__":
    unittest.main()
