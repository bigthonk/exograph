#!/usr/bin/env python3
"""Tests of preflight.py: the clean example passes, and every planted fault is refused.

    python3 scripts/launch-privacy/preflight_test.py

The planted values are made here at run time, so that no file of the repository holds
anything that looks like a secret. No network.
"""

import contextlib
import hashlib
import io
import json
import os
import pathlib
import random
import shutil
import string
import struct
import sys
import tempfile
import unittest
import unittest.mock
import zlib

import preflight
import readers
import text_rules

HERE = pathlib.Path(__file__).resolve().parent
REPOSITORY = HERE.parents[1]


def sample(name):
    return (HERE / "example/sample" / name).read_text()


# --- media made here --------------------------------------------------------------------


def chunk(kind, body=b""):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png(extra=(), color=2, rows=None, after=b"", hidden=b"", header=None):
    """A picture of 4 by 3 pixels. `extra` chunks go before the picture data."""
    step = {2: 3, 3: 1, 6: 4}[color]
    rows = rows or [b"\0" + b"\xff" * (4 * step)] * 3
    header = header or struct.pack(">IIBBBBB", 4, 3, 8, color, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + b"".join(chunk(*one) for one in extra)
            + chunk(b"IDAT", zlib.compress(b"".join(rows) + hidden)) + chunk(b"IEND") + after)


def box(kind, *content):
    body = b"".join(content)
    return struct.pack(">I", 8 + len(body)) + kind + body


def words(*numbers):
    return struct.pack(f">{len(numbers)}I", *numbers)


def nal(kind, body=b"\x88\x84\0"):
    return struct.pack(">I", 1 + len(body)) + bytes([kind]) + body


def note(kind, body):
    return nal(6, bytes([kind, len(body)]) + body + b"\x80")


SETTINGS = (b"x264 - core 164 r3191 4613ac3 - H.264/MPEG-4 AVC codec - Copyleft 2003-2024 - "
            b"http://www.videolan.org/x264.html - options: cabac=1 me=hex crf=16.0\0")


def mp4(frames=None, made=0, handler=b"VideoHandler", encoder=b"Lavc61.3.100 libx264", tool=b"Lavf61.1.100",
        edit=(300, 0), shift=0, enabled=3, reference=words(0, 1) + box(b"url ", words(1)), more_top=b"",
        more_moov=b"", more_trak=b"", more_stbl=b"", more_entry=b"", loose=b"", after_settings=b"",
        format=b"avc1", kind=b"vide", gap=b"", brand=b"isom", runs=None, sizes=(), steps=None, edits=None,
        owner=b"mdirappl"):
    """A movie of three frames of 100 ms in two chunks, in the shape FFmpeg gives it."""
    frames = frames or [note(5, readers.X264 + SETTINGS) + nal(5), nal(1), nal(1)]
    content = frames[0] + gap + b"".join(frames[1:]) + loose
    settings = (b"\x01\x64\x00\x1f\xff\xe1" + struct.pack(">H", 4) + b"\x67\x64\x00\x1f"
                + b"\x01" + struct.pack(">H", 3) + b"\x68\xeb\xe0" + after_settings)
    entry = box(format, bytes(6), b"\0\1", bytes(16), struct.pack(">HH", 4, 3), words(0x480000, 0x480000, 0),
                b"\0\1", bytes([len(encoder)]), encoder.ljust(31, b"\0"), b"\0\x18\xff\xff",
                box(b"avcC", settings), more_entry)
    count = len(frames)
    second = len(frames[0]) + len(gap)
    runs = runs or (1, 1, 1, 2, count - 1, 1)

    def moov(start):
        table = box(b"stbl", box(b"stsd", words(0, 1), entry), box(b"stts", words(0, 1, *(steps or (count, 100)))),
                    box(b"ctts", words(0, 1, count, shift)), box(b"stsc", words(0, len(runs) // 3, *runs)),
                    box(b"stsz", words(0, 0, count, *map(len, frames), *sizes)), box(b"stco", words(0, 2, start, start + second)), more_stbl)
        media = box(b"mdia", box(b"mdhd", words(0, made, made, 1000, 100 * count, 0)),
                    box(b"hdlr", words(0, 0), kind, bytes(12), handler, b"\0"),
                    box(b"minf", box(b"vmhd", bytes(12)), box(b"dinf", box(b"dref", reference)), table))
        cut = b"" if edit is None else box(b"edts", box(b"elst", words(0, len(edits or [1]), *(edits and sum(edits, ()) or (*edit, 0x10000)))))
        track = box(b"trak", box(b"tkhd", words(enabled, made, made), bytes(72)), cut, media, more_trak)
        about = b"" if tool is None else box(b"udta", box(
            b"meta", bytes(4), box(b"hdlr", bytes(8), owner, bytes(9)),
            box(b"ilst", box(b"\xa9too", box(b"data", words(1, 0), tool)))))
        return box(b"moov", box(b"mvhd", words(0, made, made, 1000, 100 * count), bytes(80)), track, about, more_moov)

    head = box(b"ftyp", b"isom", words(512), brand + b"avc1mp41")
    start = len(head) + len(moov(0)) + 8
    return head + moov(start) + box(b"mdat", content) + more_top


CAPTIONS = """WEBVTT

1
00:00.000 --> 00:01.500
<v Mina>The launch is Friday.

00:01.500 --> 00:03.000 line:90%
Scout <i>reads</i> the change.
"""


# --- the bundle under test --------------------------------------------------------------


class Bundle(unittest.TestCase):
    """A copy of the example with a recording beside it, in a folder of its own."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.folder = self.root / "public"
        shutil.copytree(HERE / "example/sample", self.folder)
        self.manifest = json.loads((HERE / "example/manifest.json").read_text())
        self.manifest["assets"].update({
            "poster.png": {}, "teaser.vtt": {}, "transcript.txt": {}, "atlas.js": {}, "notes.md": {},
            "teaser.mp4": {"captions": ["teaser.vtt"], "thumbnails": ["poster.png"]}})
        for name, content in {
            "poster.png": png(), "teaser.vtt": CAPTIONS, "teaser.mp4": mp4(), "transcript.txt": "Mina: Friday.\n",
            "atlas.js": "const nodes = await (await fetch('atlas.json')).json()\n", "notes.md": "# How it was made\n",
        }.items():
            self.write(name, content)

    def write(self, name, content):
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())

    @contextlib.contextmanager
    def changed(self, name, content):
        """The asset with this content, and as it was afterwards, also when a test fails."""
        good = (self.folder / name).read_bytes()
        self.write(name, content)
        try:
            yield
        finally:
            self.write(name, good)

    def read(self, name):
        return (self.folder / name).read_text()

    def run_it(self, command="check", *more):
        manifest = self.root / "manifest.json"
        text = self.manifest if isinstance(self.manifest, str) else json.dumps(self.manifest)
        manifest.write_text(text)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                status = preflight.main([command, str(manifest), str(self.folder), *map(str, more)])
            except SystemExit as stop:
                status = stop.code
        self.assertNotIn(str(self.root), out.getvalue() + err.getvalue())
        self.output = out.getvalue()
        self.everything = out.getvalue() + err.getvalue()
        return status

    def refused(self, name, what, *planted):
        """The run fails, for this asset, for this reason, and says nothing of the value."""
        status = self.run_it()
        self.assertEqual(status, preflight.FAILED, self.output)
        self.found(name, what)
        for value in planted:
            self.assertNotIn(value.lower(), self.everything.lower())

    def found(self, name, what):
        lines = [line for line in self.output.splitlines() if line.startswith(f"FAILED   {name}:")]
        self.assertTrue(any(what in line for line in lines), f"{name}: {what!r} is not in:\n{self.output}")
        self.assertNotRegex(self.output, rf"(?m)^(ok|reviewed|LOOK) +{name}\b")

    def signed(self):
        """A review record in which a person confirmed everything."""
        self.assertEqual(self.run_it("record"), preflight.GOOD, self.everything)
        record = json.loads(self.output)
        for entry in record["reviews"].values():
            entry.update(reviewer="A Person", date="2026-12-24", checks=dict.fromkeys(entry["checks"], True))
        return record

    def reviewed(self, record):
        path = self.root / "review.json"
        path.write_text(json.dumps(record))
        return self.run_it("check", "--review", path)


# --- values that must not get out -------------------------------------------------------

LETTERS = "Zq7Rk2Vn9Xw4Tb6Yc1Hd8Mf3"
PLANTED = [
    ("secret", "ghp_" + LETTERS),
    ("secret", "sk-" + "ant-api03-" + LETTERS),
    ("secret", "exg" + "ui_" + LETTERS),
    ("secret", "AKIA" + "Q2W3E4R5T6Y7U8I9"),
    ("secret", "-----BEGIN OPENSSH " + "PRIVATE KEY-----"),
    ("secret", "password=" + "horsebattery"),
    ("secret", "api_key: " + "tangerine7"),
    ("secret", "Authorization: Bearer " + "abc123def456"),
    ("secret", "bearer " + "tangerine7"),
    ("secret", "Authorization: Basic " + "dXNlcjpwYXNz"),
    ("secret", "Authorization: Bearer " + "a_plain_word"),
    ("secret", "passphrase: 'correct horse battery'"),
    ("random-looking value", "Zq7/Rk2Vn+9Xw4Tb/6Yc1Hd8/Mf3Zq7+Rk2Vn/9Xw4T"),
    ("random-looking value", LETTERS),
    ("random-looking value", "ZqRkVnXwTbYcHdMfZqRkVnXw"),
    ("random-looking value", "3fa9c1e5b7d4e809a61c2d4e6f80b13a"),
    ("random-looking value", "Zq7-Rk2_Vn9-Xw4_Tb6-Yc1_Hd8"),
    ("random-looking value", hashlib.sha256(b"a").hexdigest()),
    ("random-looking value", "3f2a9c1e-5b7d-4e80-9a61-c2d4e6f80b13"),
    ("local path", "/home/zorblax/notes"),
    ("local path", "/Users/zorblax/Desktop"),
    ("local path", "C:\\Users\\zorblax"),
    ("local path", "~/zorblax/plans"),
    ("local path", "file:///zorblax/plans.md"),
    ("address with a token", "https://exograph.ai/#token=" + "zorblax"),
    ("address with a token", "https://github.com/a?X-Amz-Signature=" + "zorblax"),
    ("address with a token", "https://exograph.ai/?t=" + "zorblax7"),
    ("address with a credential", "https://exograph.ai/?u=https://zorblax:hunter@example.com/"),
    ("address with a scheme that is not http, https or code", "https://exograph.ai/?u=ssh://example.com/zorblax"),
    ("address with a credential", "https://zorblax:hunter@github.com/a"),
    ("host that the manifest does not list", "https://zorblax.com/a"),
    ("host that the manifest does not list", "http://zorblax/a"),
    ("host that the manifest does not list", "'//zorblax.com/a'"),
    ("host that the manifest does not list", "'//localhost/api'"),
    ("host that the manifest does not list", "//zorblax.com./a"),
    ("host that the manifest does not list", "//zorblax.com:81"),
    ("host that the manifest does not list", "http://10.0.0.7/zorblax"),
    ("host that the manifest does not list", "https://github.com/zorblax/plans"),
    ("host that the manifest does not list", "https://github.com/bigthonk/exograph-zorblax"),
    ("host that the manifest does not list", "https://github.com/bigthonk/exograph/../../zorblax"),
    ("host that the manifest does not list", "github.com/zorblax/plans"),
    ("host that the manifest does not list", "https://github.com/?q=org:zorblax"),
    ("host that the manifest does not list", "https://github.com/#zorblax"),
    ("host that the manifest does not list", "https://github.com:443/zorblax"),
    ("host that the manifest does not list", "github.com:443/zorblax/plans"),
    ("host that the manifest does not list", "github.com./zorblax/plans"),
    ("host that the manifest does not list", "github.com?q=zorblax"),
    ("host that the manifest does not list", "https://exograph.ai/?next=https://zorblax.com/a"),
    ("host that the manifest does not list", "https://exograph.ai/?next=https%3A%2F%2Fzorblax.com%2Fa"),
    ("host that the manifest does not list", "https://github.com/bigthonk/exograph?to=https://github.com/zorblax"),
    ("host that the manifest does not list", "https://exograph.ai/a,https://zorblax.com/b"),
    ("host that the manifest does not list", "'//exograph.ai/a,//zorblax.com/b'"),
    ("host that the manifest does not list", "exograph.ai/demo?next=zorblax.com"),
    ("host that the manifest does not list", "github.com/bigthonk/exograph,zorblax.com"),
    ("host that the manifest does not list", "https://example.com,zorblax.com"),
    ("host that the manifest does not list", "//github.com./zorblax/plans"),
    ("host that the manifest does not list", "wiki.zorblax.co.uk"),
    ("host that the manifest does not list", "see wiki.zorblax.com for more"),
    ("address with a scheme that is not http, https or code", "ssh://github.com/zorblax"),
    ("private host name", "zorblax.internal"),
    ("private host name", "zorblax.tail1234.ts.net"),
    ("private host name", "ip-10-1-2-3"),
    ("private host name", "zorblax@builder:~$ ls"),
    ("private host name", "zorblax@builder ~ % ls"),
    ("private host name", "[zorblax@builder plans]$ ls"),
    ("private host name", "localhost:4747"),
    ("network address", "10.11.12.13"),
    ("network address", "fd12:3456:789a::7"),
    ("network address", "address:fd12:3456:789a::7"),
    ("network address", "3c:22:fb:10:9a:7e"),
    ("email address", "zorblax@gmail.com"),
    ("identity that the manifest does not list", "person:zorblax"),
    ("identity that the manifest does not list", "agent/zorblax"),
    ("invisible character", "zor\u200bblax"),
    ("inline data, which is not checked", "data:text/plain;base64,em9yYmxheA"),
]
FINE = [
    "https://exograph.ai/demo/", "https://github.com/bigthonk/exograph/pull/757#issuecomment", "mina@example.com",
    "http://192.0.2.7/", "2001:db8::7 and ::", "999.1.1.1", "on github.com", "'//exograph.ai/demo'", "See github.com/bigthonk/exograph.",
    "https://github.com/bigthonk/exograph?tab=readme", "(github.com:443/bigthonk/exograph) on GitHub.com.", "Mix::Up and a::before",
    "code://github.com/bigthonk/exograph@v1.0.0/README.md#start", "https://exograph.ai./", "Ratio 3/4 at ~5/10, version 1.2.3, 12:30:45", "person:mina and team/kestrel",
    "a password is never asked for", "The token: a small coin", "projects/launch.md", "and/or, person/agent/team",
    "getElementByIdentifierForNodes toHaveBeenLastCalledWith", "2026-11-26-launch-notes-for-kestrel", "caf\u00e9 \u201cFriday\u201d",
]


class Text(Bundle):
    def carriers(self, value):
        """The value in every kind of text asset, as an author would write it there."""
        text = value.replace("&", "&amp;").replace("<", "&lt;")
        graph, page, drawing = json.loads(sample("atlas.json")), sample("index.html"), sample("card.svg")
        graph["nodes"][2]["label"] = f"Said: {value} ."
        yield "atlas.json", json.dumps(graph)
        yield "atlas.json", json.dumps(graph, ensure_ascii=False, indent=1)
        yield "index.html", page.replace("Mina,", f"{text} Mina,")
        yield "index.html", page.replace('alt="', f'alt="{text} ')
        yield "index.html", page.replace("<body>", f"<body><!-- {value} -->")
        yield "card.svg", drawing.replace("Friday</text>", f"{text}</text>")
        yield "style.css", f"/* {value} */"
        yield "atlas.js", f"// {value}"
        yield "teaser.vtt", CAPTIONS.replace("Scout <i>", f"{text} Scout <i>")
        yield "transcript.txt", f"Mina: {value}"
        yield "notes.md", f"See {value} here"

    def test_a_value_after_an_escaped_line_break_is_found(self):
        for what, value in PLANTED:
            if "\\" in value:
                continue  # A backslash is written twice in these files. The next test has one.
            for number, name in enumerate(("atlas.json", "atlas.js", "atlas.json")):
                escape = ("\\n", "\\t", "\\u000a")[number]
                before, after = {"atlas.json": ('"Mina moves', "Mina moves"), "atlas.js": ("'atlas", "atlas")}[name]
                planted = value.replace('"', "'") if name == "atlas.json" else value.replace("'", '"')
                content = self.read(name).replace(before, f"{before[0]}Notes:{escape}{planted}\\n{after}")
                with self.subTest(value=value, escape=escape), self.changed(name, content):
                    self.refused(name, what, value, "zorblax")

    def rounds(self, value):
        """The value in all these assets at once, in as many rounds as it takes to try every place."""
        places = {}
        for name, content in self.carriers(value):
            places.setdefault(name, []).append(content)
        for number in range(max(map(len, places.values()))):
            yield {name: contents[number % len(contents)] for name, contents in places.items()}

    def test_each_value_is_refused_in_each_kind_of_asset_and_never_printed(self):
        for what, value in PLANTED:
            for contents in self.rounds(value):
                with self.subTest(value=value):
                    for name, content in contents.items():
                        self.write(name, content)
                    self.assertEqual(self.run_it(), preflight.FAILED)
                    for name in contents:
                        if name != "style.css" or not what.startswith("identity"):  # agent:hover is a selector.
                            self.found(name, what)
                    for hidden in (value, "zorblax"):
                        self.assertNotIn(hidden.lower(), self.everything.lower())

    def test_ordinary_words_pass(self):
        for value in FINE:
            for contents in self.rounds(value):
                with self.subTest(value=value):
                    if "//" in value:
                        del contents["style.css"]  # A style has no use for an address.
                        self.write("style.css", sample("style.css"))
                    for name, content in contents.items():
                        self.write(name, content)
                    self.assertEqual(self.run_it(), preflight.NEEDS_REVIEW, self.everything)

    def test_escapes_are_read(self):
        for name, before, planted in (
            ("index.html", "Mina,", "&#47;home&#x2f;zorblax/a"),
            ("index.html", "Mina,", "%2Fhome%2Fzorblax%2Fa"),
            ("index.html", "Mina,", "%252Fhome%252Fzorblax"),
            ("index.html", "Mina,", "&#37;2Fhome&#37;2Fzorblax"),
            ("index.html", "Mina,", "/ho<b>me/zor</b>blax"),
            ("teaser.vtt", "Scout", "/ho<i>me/zorblax</i> Scout"),
            ("card.svg", "Friday</text>", "/ho<tspan>me/zorblax</tspan></text>"),
            ("card.svg", "Friday</text>", "/h&#111;me/zorblax</text>"),
            ("atlas.json", "projects/launch.md", "\\u002fhome\\/zorblax"),
            ("atlas.json", "projects/launch.md", "Notes:\\nC:\\\\Users\\\\zorblax"),
            ("atlas.json", "projects/launch.md", "Notes:\\r\\n\\\\\\\\zorblax\\\\plans"),
            ("atlas.js", "atlas.json", "\\x2fhome\\u{2f}zorblax"),
            ("index.html", "Mina,", "\uff0fhome\uff0fzorblax"),
            ("index.html", "Mina,", "/ho\u00adme/zorblax"),
        ):
            good = self.read(name)
            self.assertIn(before, good)
            with self.subTest(planted=planted), self.changed(name, good.replace(before, planted)):
                self.refused(name, "local path", "zorblax")
        self.write("notes.md", "%" + "25" * 9 + "41")
        self.refused("notes.md", "escaped more than 5 times")

    def test_a_line_is_named(self):
        self.write("notes.md", "one\ntwo\n/home/zorblax/x\n")
        self.refused("notes.md", "line 3: local path")
        page = self.read("card.svg").replace('d="M80 80h160"', 'd="M80 80\nh160"')
        self.write("card.svg", page.replace("Friday</text>", "/home/zorblax/x</text>"))
        self.refused("card.svg", "line 6: local path")

    def test_a_value_is_found_whatever_stands_beside_it(self):
        policy = text_rules.Policy({"person:mina": ["Mina"]}, ["exograph.ai", "github.com/bigthonk/exograph"])
        for what, value in PLANTED:
            sides = [(before, "") for before in "\"'([{<>,;:=|`*_#&!\u8a73\u00e9\u2026"]
            sides += [("", after) for after in "\"')]}<>,;:|`*_!?\u8a73\u00e9\u2026"] + [("", ". Then"), ("", "...")]
            for before, after in sides:
                if (before, value[:2]) == (":", "//"):
                    continue  # An address without a name before the colon is no address.
                with self.subTest(value=value, before=before, after=after):
                    self.assertIn((1, what), text_rules.check(f"a {before}{value}{after}", policy))

    def test_random_tokens_of_the_usual_forms_are_found(self):
        chance, letters = random.Random(757), string.ascii_letters + string.digits
        for form in (lambda: chance.randbytes(16).hex(), lambda: "".join(chance.choices(letters, k=24)),
                     lambda: "".join(chance.choices(letters + "-_", k=43)),
                     lambda: "".join(chance.choices(letters + "+/", k=44)),
                     lambda: "".join(chance.choices(string.ascii_lowercase + string.digits, k=30))):
            found = sum(text_rules.random_token(form(), text_rules.Policy()) for _ in range(500))
            self.assertGreaterEqual(found, 480)

    def test_a_secret_in_the_next_line_is_found(self):
        for name, content in (("atlas.js", "const password =\n  '" + "horsebattery';"),
                              ("notes.md", "Authorization:\n  Basic " + "dXNlcjpwYXNz")):
            with self.changed(name, content):
                self.refused(name, "the whole text: secret", "horsebattery", "dXNlcjpwYXNz")

    def test_a_known_token_is_allowed_whole_and_only_as_a_token(self):
        commit = hashlib.sha1(b"a").hexdigest()
        self.write("notes.md", f"https://github.com/bigthonk/exograph/commit/{commit}")
        self.refused("notes.md", "random-looking value", commit)
        self.manifest["known_tokens"] = {commit: "A public commit"}
        self.assertEqual(self.run_it(), preflight.NEEDS_REVIEW, self.everything)
        secret = "ghp_" + LETTERS
        self.manifest["known_tokens"] = {secret: "Not a reason"}
        self.assertEqual(self.run_it(), preflight.CANNOT_RUN)
        self.assertNotIn(secret, self.everything)

    def test_the_operators_own_words(self):
        words = self.root / "words.txt"
        words.write_text("\nZorblax Industries\n")
        self.write("notes.md", "Made for ZORBLAX industries")
        self.assertEqual(self.run_it("check", "--private-words", words), preflight.FAILED)
        self.assertIn("notes.md: line 1: private word (line 2 of your list)", self.output)
        self.assertNotIn("zorblax", self.everything.lower())
        self.assertEqual(self.run_it(), preflight.NEEDS_REVIEW)
        self.assertIn("no list of private words", self.everything)
        graph = sample("atlas.json")
        for name, content, line in (
            ("notes.md", "Made for Zorblax\nIndustries", "the whole text"),
            ("atlas.js", "/* Made for Zorblax\n * Industries */", "the whole text"),
            ("teaser.vtt", CAPTIONS.replace("Scout", "Zorblax\nIndustries. Scout"), "the whole text"),
            ("teaser.vtt", CAPTIONS.replace("Scout", "<i>Zorb</i>lax <b>Industries</b>. Scout"), "the text as shown"),
            ("teaser.vtt", CAPTIONS.replace("is Friday.", "is Zorblax").replace("Scout", "Industries."), "the text as shown"),
            ("index.html", sample("index.html").replace("Mina,", "<b>Zorb</b>lax\n<i>Industries</i>"), "the text as shown"),
            ("index.html", sample("index.html").replace("Mina,", "<b>Zorblax</b><i>Industries</i>"), "the text as shown"),
            ("transcript.txt", "ZorblaxIndustries", "line 1"),
            ("atlas.json", graph.replace("Mina moves", "Zorblax\\nIndustries moves"), "line 3"),
            ("transcript.txt", "Zorblax \t Industries, zorblax-industries", "line 1"),
        ):
            with self.subTest(name=name), self.changed(name, content):
                self.assertEqual(self.run_it("check", "--private-words", words), preflight.FAILED)
                self.found(name, f"{line}: private word (line 2 of your list)")
        for content in ("", "\n\n", "ab\n", "...\n"):
            words.write_text(content)
            self.assertEqual(self.run_it("check", "--private-words", words), preflight.CANNOT_RUN)

    def test_not_text(self):
        for content, what in ((b"\xff\xfeM\0", "not UTF-8"), (b"", "empty"), (b"a\0b", "control character"),
                              (b"a\x1b[2Jb", "control character")):
            self.write("notes.md", content)
            self.refused("notes.md", what)


class Pages(Bundle):
    def test_what_a_page_says_and_loads_by_itself(self):
        for tag, what in (
            ('<meta name="author" content="Mina">', "a meta tag that is not on the list"),
            ('<meta name="generator" content="Pagemaker">', "a meta tag that is not on the list"),
            ('<meta http-equiv="refresh" content="1">', "a meta tag that is not on the list"),
            ('<meta name="description" http-equiv="refresh" content="0">', "a meta tag that is not on the list"),
            ('<meta name="description" content="a" lang="en">', "a meta tag that is not on the list"),
            ('<iframe srcdoc="&lt;img src=a.png>"></iframe>', "a page inside the page"),
            ('<script src="https://github.com/a.js"></script>', "another host"),
            ('<script src="//github.com/a.js"></script>', "another host"),
            ('<img srcset="a.png 1x, https://github.com/a.png 2x">', "another host"),
            ('<link rel="preconnect" href="https://github.com">', "another host"),
            ('<form action="https://github.com/"></form>', "another host"),
            ('<a href="a" ping="https://github.com/">a</a>', "another host"),
            ('<meta charset="utf-8" name="author" content="Mina">', "a meta tag that is not on the list"),
            ('<meta name="author" name="description" content="Mina">', "an attribute twice"),
            ("<a href=//zorblax.com>a</a>", "host that the manifest does not list"),
            ('<svg><path fill="url(https://github.com/a.svg#g)"/></svg>', "another host"),
            ('<p style="background: url(https://github.com/a)">', "another host"),
            ("<style>@import '//github.com/a';</style>", "another host"),
            ("<?note a?>", "a declaration that is not on the list"),
        ):
            page = self.read("index.html").replace("</head>", f"{tag}</head>")
            with self.subTest(tag=tag), self.changed("index.html", page):
                self.refused("index.html", what)
        for style in ("url( 'https://github.com/a.png' )", 'image-set("a.png" 1x, "https://github.com/a.png" 2x)',
                      "'/*' url(//github.com/a.png) '*/'"):
            self.write("style.css", f"a {{\nbackground: {style} }}")
            self.refused("style.css", "line 2: loads from or sends to another host")

    def test_what_a_page_may_hold(self):
        for tag in ('<link rel="canonical" href="https://exograph.ai/atlas/">', '<meta name="description" content="a">',
                    '<meta http-equiv="Content-Security-Policy" content="default-src \'self\'">',
                    "<style>a { fill: url(#a); background: url(a.png) }</style>",
                    '<svg><path d="M1.5.5.5 10.11.12.13"/></svg>'):
            with self.subTest(tag=tag), self.changed("index.html", sample("index.html").replace("</head>", f"{tag}</head>")):
                self.assertEqual(self.run_it(), preflight.NEEDS_REVIEW, self.output)
        self.write("style.css", "/* from the design */ a { background: url(a.png) }")
        self.assertEqual(self.run_it(), preflight.NEEDS_REVIEW, self.output)

    def test_what_a_drawing_holds(self):
        for change, what in (
            (("<title>", "<metadata>x</metadata><title>"), "an SVG element that is not on the list"),
            (("<title>", "<image href='a.png'/><title>"), "an SVG element that is not on the list"),
            (("<title>", "<script>1</script><title>"), "an SVG element that is not on the list"),
            (("<title>", "<!-- by Mina --><title>"), "a comment"),
            (("<title>", "<use href='other.svg#a'/><title>"), "outside the file"),
            (("<title>", "<style>a{fill:url(other.svg)}</style><title>"), "outside the file"),
            (("<title>", "<path fill='url(other.svg#a)'/><title>"), "outside the file"),
            (("<title>", "<title xmlns='http://www.w3.org/1999/xhtml'/><title>"), "an SVG element that is not on the list"),
            (("<title>", "<path fill='url(&quot;https://github.com/&quot;)'/><title>"), "outside the file"),
            (('r="8"', 'onclick="a()" r="8"'), "an SVG attribute that is not on the list"),
            (("<svg ", "<svg xmlns:i='http://www.w3.org/1999/xhtml' i:export='a' "), "an SVG attribute"),
            (("<svg ", "<!DOCTYPE svg><svg "), "cannot be checked"),
            (("<svg ", "<?note a?><svg "), "cannot be checked"),
            (("<svg ", "<svg xml:base='https://github.com/' "), "an SVG attribute"),
            (("</svg>", ""), "cannot be checked"),
        ):
            drawing = self.read("card.svg").replace(*change)
            with self.subTest(change=change), self.changed("card.svg", drawing):
                self.refused("card.svg", what)


class Graph(Bundle):
    def planted(self, change):
        graph = json.loads(sample("atlas.json"))
        change(graph)
        self.write("atlas.json", json.dumps(graph))

    def test_fields_and_people(self):
        listed, value = "a field that the manifest does not list", "a value that is not what the manifest says"
        for change, what in (
            (lambda g: g.update(exportedBy="Zorblax"), f"field number 6 of the top: {listed}"),
            (lambda g: g.update(Zorblax=1), listed),
            (lambda g: g["nodes"][1].update(path="Zorblax"), f"field number 4 of nodes[2]: {listed}"),
            (lambda g: g["events"][0].update({"nodeIds[]": "Zorblax"}), listed),
            (lambda g: g["nodes"][0].update(label="Zorblax"), f"field nodes[1].label: {value}"),
            (lambda g: g["nodes"][0].update(label={"a": "Zorblax"}), f"field nodes[1].label: {value}"),
            (lambda g: g["nodes"][2].update(kind="Zorblax"), f"field nodes[3].kind: {value}"),
            (lambda g: g["nodes"][2].pop("kind"), f"field nodes[3].label: {value}"),
            (lambda g: g["nodes"][2].update(id="Zorblax here"), f"field nodes[3].id: {value}"),
            (lambda g: g["events"][0].update(date="Zorblax"), f"field events[1].date: {value}"),
            (lambda g: g["events"][0].update(date="2026-02-30"), f"field events[1].date: {value}"),
            (lambda g: g["events"][0].update(nodeIds="Zorblax"), f"field events[1].nodeIds: {value}"),
            (lambda g: g.update(nodes={"a": "Zorblax"}), f"field nodes: {value}"),
            (lambda g: g.update(nodes={}), f"field nodes: {value}"),
            (lambda g: g["nodes"].append([]), f"field nodes[5]: {value}"),
            (lambda g: g.update(version=True), f"field version: {value}"),
            (lambda g: g.update(version="Zorblax"), f"field version: {value}"),
            (lambda g: g.update(summary="Ask @Zorblax"), "identity that the manifest does not list"),
        ):
            with self.subTest(what=what):
                self.planted(change)
                self.refused("atlas.json", what, "zorblax")

    def test_the_other_types(self):
        fields = self.manifest["assets"]["atlas.json"]["fields"]
        fields.update({"by": "identity", "live": "boolean", "groups[][].size": "number"})
        good = {"by": "person:mina", "live": False, "groups": [[{"size": 1.5}], []]}
        self.planted(lambda g: g.update(good))
        self.assertEqual(self.run_it(), preflight.NEEDS_REVIEW, self.output)
        for field, value in (("by", "Zorblax"), ("by", 7), ("live", 1), ("live", "Zorblax"), ("groups", ["Zorblax"]),
                             ("groups", [[{"size": True}]]), ("groups", [[{"size": "Zorblax"}]]), ("by", ["Mina"])):
            with self.subTest(field=field, value=value):
                self.planted(lambda g: g.update(good, **{field: value}))
                self.refused("atlas.json", f"field {field}", "zorblax")

    def test_json_that_says_more_than_a_reader_sees(self):
        good = self.read("atlas.json")
        for content in (good.replace('"version": 1,', '"version": 1, "version": 1,'), good.replace(": 1,", ": NaN,", 1),
                        good[:-3], good + "{}", "[" * 100000):
            with self.subTest(content=content[:40]):
                self.write("atlas.json", content)
                self.refused("atlas.json", "cannot be checked")
        self.write("atlas.json", "[]")
        self.refused("atlas.json", "the top: a value that is not what the manifest says")


class Media(Bundle):
    def test_pictures(self):
        opaque, clear = b"\0" + b"\xff" * 16, b"\0" + b"\1\2\3\0" * 4
        self.write("poster.png", png(color=6, rows=[opaque, b"\2" + bytes(16), b"\1" + b"\xff" * 4 + bytes(12)]))
        self.assertEqual(self.run_it(), preflight.NEEDS_REVIEW, self.output)
        palette = {"color": 3, "rows": [b"\0" * 5] * 3}
        for content in (png([(b"PLTE", b"\0" * 6)], **palette), png([(b"pHYs", b"\0" * 9), (b"gAMA", b"\0" * 4)])):
            self.write("poster.png", content)
            self.assertEqual(self.run_it(), preflight.NEEDS_REVIEW, self.output)
        for content, what in (
            (png(**palette), "the PNG palette is missing"),
            (png([(b"PLTE", b"Zorblax")], **palette), "a PNG palette this check does not read"),
            (png([(b"PLTE", b"\0" * 771)], **palette), "a PNG palette this check does not read"),
            (png([(b"PLTE", b"\0" * 6)]), "a PNG palette this check does not read"),
            (png([(b"pHYs", b"\0" * 9)] * 2), "a PNG chunk comes twice"),
            (png([(b"IDAT", b""), (b"pHYs", b"\0" * 9)]), "the PNG picture data is in pieces"),
            (png([(b"IHDR", b"\0" * 13)]), "the PNG header is not where it belongs"),
            (png(header=struct.pack(">IIBBBBB", 4, 3, 7, 2, 0, 0, 0)), "a PNG format this check does not read"),
            (png(header=struct.pack(">IIBBBBB", 4, 3, 8, 2, 1, 0, 0)), "a PNG format this check does not read"),
            (png([(b"tEXt", b"Author\0Zorblax")]), "chunk tEXt: embedded metadata"),
            (png([(b"zTXt", b"a\0\0" + zlib.compress(b"Zorblax"))]), "chunk zTXt: embedded metadata"),
            (png([(b"iTXt", b"XML:com.adobe.xmp\0\0\0\0\0Zorblax")]), "chunk iTXt: embedded metadata"),
            (png([(b"eXIf", b"MM\0*Zorblax")]), "chunk eXIf: embedded metadata"),
            (png([(b"tIME", b"\x07\xea\x0c\x18\1\2\3")]), "chunk tIME: embedded metadata"),
            (png([(b"iCCP", b"Zorblax\0\0")]), "chunk iCCP: embedded metadata"),
            (png([(b"zoRb", b"Zorblax")]), "a chunk this check does not know"),
            (png([(b"pHYs", b"\0" * 9 + b"Zorblax")]), "a chunk this check does not know"),
            (png([(b"tRNS", b"\0" * 6)]), "flatten"),
            (png(after=b"Zorblax"), "after the picture: data that no viewer shows"),
            (png(hidden=b"Zorblax"), "in the picture data: data that no viewer shows"),
            (png(color=6, rows=[opaque, clear, opaque]), "flatten"),
            (png(color=6, rows=[opaque, opaque, b"\4" + bytes(15) + b"\1"]), "flatten"),
            (png(rows=[b"\0" * 13] * 2), "cut off"),
            (png(rows=[b"\x09" + b"\0" * 12] * 3), "a PNG row this check does not read"),
            (png(header=struct.pack(">IIBBBBB", 4, 3, 8, 2, 0, 0, 1)), "interlaced"),
            (png(header=struct.pack(">IIBBBBB", 2**31, 2**31, 8, 2, 0, 0, 0)), "cannot be checked"),
            (png().replace(b"IDAT", b"IDAt"), "damaged"),
            (b"GIF89a", "not a PNG file"),
        ):
            with self.subTest(what=what):
                self.write("poster.png", content)
                self.refused("poster.png", what, "zorblax")

    def test_a_clear_pixel_is_found_behind_every_filter(self):
        """Pictures with random pixels and row filters, opaque but for at most one pixel."""
        chance = random.Random(757)

        def picture(samples, bytes_each, clear):
            step, width, height = samples * bytes_each, 5, 6
            above, raw = bytes(step * (width + 1)), b""
            for y in range(height):
                row = bytearray(step)
                for x in range(width):
                    alpha = b"\xff" * bytes_each
                    if clear == (x, y):
                        alpha = bytes([chance.randrange(255)]).rjust(bytes_each, b"\xff")
                    row += chance.randbytes(step - bytes_each) + alpha
                kind, line = chance.randrange(5), b""
                for i in range(step, len(row)):
                    left, up, corner = row[i - step], above[i], above[i - step]
                    paeth = min((left, up, corner), key=lambda one: abs(left + up - corner - one))
                    line += bytes([(row[i] - (0, left, up, (left + up) // 2, paeth)[kind]) & 255])
                raw, above = raw + bytes([kind]) + line, row
            header = struct.pack(">IIBBBBB", width, height, 8 * bytes_each, {2: 4, 4: 6}[samples], 0, 0, 0)
            return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND"))

        for number in range(200):
            samples, bytes_each = chance.choice((2, 4)), chance.choice((1, 2))
            self.assertEqual(readers.png(picture(samples, bytes_each, None)), [], number)
            clear = chance.randrange(5), chance.randrange(6)
            self.assertIn("flatten", str(readers.png(picture(samples, bytes_each, clear))), number)

    def test_recordings(self):
        for more in ({"tool": None, "encoder": b""}, {"edit": None}, {"shift": 40, "edit": (300, 40)},
                     {"more_top": box(b"free", bytes(9))}, {"frames": [nal(5)] * 3, "runs": (1, 1, 1, 2, 2, 1)},
                     {"more_entry": box(b"colr", b"nclx", bytes(7)) + box(b"pasp", words(1, 1))}):
            self.write("teaser.mp4", mp4(**more))
            self.assertEqual(self.run_it(), preflight.NEEDS_REVIEW, self.output)
        text = box(b"\xa9nam", b"Zorblax")
        for more, what in (
            ({"made": 3_900_000_000}, "the time of the recording"),
            ({"handler": b"Zorblax"}, "a track name"),
            ({"encoder": b"Zorblax"}, "an encoder name"),
            ({"tool": b"Zorblax"}, "udta: embedded metadata"),
            ({"more_moov": box(b"uuid", b"Zorblax")}, "in moov: a box that is not on the list"),
            ({"more_moov": text}, "in moov: a box that is not on the list"),
            ({"more_trak": box(b"udta", text)}, "in trak: a box that is not on the list"),
            ({"more_stbl": box(b"sbgp", b"Zorblax")}, "in stbl: a box that is not on the list"),
            ({"more_entry": box(b"colr", b"prof", b"Zorblax")}, "an embedded colour profile"),
            ({"more_top": box(b"meta", b"Zorblax")}, "in file: a box that is not on the list"),
            ({"more_top": box(b"free", b"Zorblax")}, "free: data that no viewer shows"),
            ({"more_top": b"Zorblax"}, "cannot be checked"),
            ({"more_moov": box(b"trak")}, "more than one track"),
            ({"gap": b"Zorblax"}, "mdat: data that belongs to no frame"),
            ({"brand": b"Zorb"}, "an MP4 brand this check does not read"),
            ({"runs": (1, 1, 1)}, "a table of the MP4 file has the wrong length"),
            ({"runs": (1, 1, 1, 2, 3, 1)}, "a table of the MP4 file has the wrong length"),
            ({"runs": (1, 1, 1, 2, 2, 2)}, "a table of the MP4 file is out of order"),
            ({"runs": (2, 1, 1, 1, 2, 1)}, "a table of the MP4 file is out of order"),
            ({"sizes": (1,)}, "a table of the MP4 file has the wrong length"),
            ({"steps": (2, 100)}, "a table of the MP4 file has the wrong length"),
            ({"edits": [(300, 0, 0)]}, "an edit that can hide frames"),
            ({"edits": [(100, 0, 0x10000), (200, 100, 0x10000)]}, "an edit that can hide frames"),
            ({"encoder": b"\0Zorblax"}, "an encoder name"),
            ({"more_entry": box(b"colr", b"nclx", b"Zorblax" * 2)}, "an embedded colour profile"),
            ({"more_entry": box(b"pasp", b"Zorblax")}, "cannot be checked"),
            ({"more_stbl": box(b"stss", words(0, 1, 1), b"Zorblax")}, "a table of the MP4 file has the wrong length"),
            ({"loose": b"Zorblax"}, "mdat: data that belongs to no frame"),
            ({"owner": b"mdirapplZorblax"}, "udta: embedded metadata"),
            ({"owner": b"Zorblax "}, "udta: embedded metadata"),
            ({"after_settings": b"\xfd\xf8\xf8\1"}, "avcC: data that no viewer shows"),
            ({"frames": [note(5, bytes(16) + SETTINGS), nal(1), nal(1)]}, "a note inside a frame"),
            ({"frames": [note(1, b"Zorblax" * 5), nal(1), nal(1)]}, "a note inside a frame"),
            ({"after_settings": b"Zorblax"}, "avcC: data that no viewer shows"),
            ({"frames": [note(5, bytes(16) + b"Zorblax"), nal(1), nal(1)]}, "a note inside a frame"),
            ({"frames": [note(5, readers.X264 + SETTINGS + b"Zorblax"), nal(1), nal(1)]}, "a note inside a frame"),
            ({"frames": [note(5, readers.X264 + SETTINGS.replace(b"cabac", b"Zorblax")), nal(1), nal(1)]},
             "a note inside a frame"),
            ({"frames": [note(4, b"Zorblax"), nal(1), nal(1)]}, "a note inside a frame"),
            ({"frames": [nal(5), nal(12, b"Zorblax"), nal(1)]}, "a part of a frame that this check does not know"),
            ({"frames": [nal(5), b"Zorblax", nal(1)]}, "a frame is damaged"),
            ({"edit": (200, 100)}, "an edit that hides frames"),
            ({"edit": (200, 0)}, "an edit that hides frames"),
            ({"enabled": 2}, "a track that no viewer shows"),
            ({"reference": words(0, 1) + box(b"url ", words(0), b"file:///Zorblax\0")}, "points to another file"),
            ({"kind": b"soun"}, "not a picture"),
            ({"format": b"hvc1"}, "the only kind this check reads"),
        ):
            with self.subTest(what=what):
                self.write("teaser.mp4", mp4(**more))
                self.refused("teaser.mp4", what, "zorblax")

    def test_a_short_handler_is_refused(self):
        whole = box(b"hdlr", words(0, 0), b"vide", bytes(12), b"VideoHandler", b"\0")
        movie = mp4()
        self.assertIn(whole, movie)
        # The rest of the box goes into one that is all zeros, so that every length still adds up.
        short = box(b"hdlr", words(0, 0), b"vide")
        self.write("teaser.mp4", movie.replace(whole, short + box(b"free", bytes(len(whole) - len(short) - 8))))
        self.refused("teaser.mp4", "the MP4 track is not a picture")

    def test_a_frame_lies_in_the_picture_data(self):
        movie = mp4()
        place = movie.index(b"stco") + 16
        for start in (0, len(movie) - 3):
            self.write("teaser.mp4", movie[:place] + words(start) + movie[place + 4:])
            self.refused("teaser.mp4", "a frame lies outside the picture data")

    def test_captions(self):
        for change, what in (
            (("WEBVTT\n", "WEBVTT by Zorblax\n"), "cannot be checked"),
            (("1\n00", "NOTE Zorblax said so\n\n1\n00"), "line 3: not a caption"),
            (("1\n00", "STYLE\n::cue(Zorblax) {}\n\n1\n00"), "line 3: not a caption"),
            (("1\n00", "Zorblax\n00"), "line 3: not a caption"),
            (("<v Mina>", "<v Zorblax>"), "line 5: identity that the manifest does not list"),
            (("<v Mina>", "<v.Zorblax Mina>"), "line 5: a caption tag that is not on the list"),
            (("Friday.\n", "Friday.\r\rNOTE Zorblax said so\r\r"), "line 7: not a caption"),
            (("<v Mina>", "<c.Zorblax>"), "line 5: a caption tag that is not on the list"),
            ((" line:90%", " Zorblax:1"), "not a caption"),
        ):
            with self.subTest(what=what, change=change):
                self.assertIn(change[0], CAPTIONS)
                self.write("teaser.vtt", CAPTIONS.replace(*change))
                self.refused("teaser.vtt", what, "zorblax")
        self.write("teaser.vtt", "WEBVTT\n\n")
        self.refused("teaser.vtt", "no captions")

    def test_no_part_of_a_file_passes_for_the_whole(self):
        for read, whole in ((readers.png, png()), (readers.mp4, mp4())):
            self.assertEqual(read(whole), [])
            for end in range(len(whole)):
                with self.subTest(read=read.__name__, end=end):
                    try:
                        found = read(whole[:end])
                    except Exception:
                        continue
                    self.assertTrue(found, "a part passed")

    def test_the_launch_film_in_this_repository(self):
        """A real recording made with FFmpeg and x264, with its real stills and captions."""
        film = REPOSITORY / "demo/launch"
        stills = sorted(path.name for path in film.glob("*.png"))
        self.assertTrue(stills)
        shutil.rmtree(self.folder)
        self.folder.mkdir()
        for name in ["launch.mp4", "launch.vtt", *stills]:
            shutil.copy(film / name, self.folder)
        self.manifest = {"version": 1, "identities": {"person:alice": ["Alice"], "agent:scout": ["Scout"]},
                         "assets": {"launch.mp4": {"captions": ["launch.vtt"], "thumbnails": stills},
                                    "launch.vtt": {}, **{name: {} for name in stills}}}
        self.assertEqual(self.run_it(), preflight.NEEDS_REVIEW, self.output)
        self.assertEqual(self.reviewed(self.signed()), preflight.GOOD, self.output)


class Folder(Bundle):
    def test_every_file_is_listed_and_every_listed_file_is_there(self):
        self.write("more/extra.txt", "Mina")
        self.refused("more/extra.txt", "not in the manifest")
        (self.folder / "more/extra.txt").rename(self.folder / ".DS_Store")
        self.refused(".DS_Store", "not in the manifest")
        (self.folder / ".DS_Store").rename(self.folder / "zorblax@gmail.com")
        self.refused("file 1 (name withheld)", "not in the manifest", "zorblax")
        (self.folder / "zorblax@gmail.com").unlink()
        (self.folder / "notes.md").unlink()
        self.refused("notes.md", "in the manifest but not in the folder")

    def test_only_regular_files_are_read(self):
        outside = self.root / "outside.md"
        outside.write_text("Mina")
        (self.folder / "notes.md").unlink()
        (self.folder / "notes.md").symlink_to(outside)
        self.refused("notes.md", "not a regular file")
        (self.folder / "notes.md").unlink()
        os.mkfifo(self.folder / "notes.md")
        self.refused("notes.md", "not a regular file")
        (self.folder / "notes.md").unlink()
        self.write("notes.md", "Mina")
        (self.folder / "linked").symlink_to(self.root, target_is_directory=True)
        self.refused("linked", "not in the manifest")

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, "the owner can read everything")
    def test_what_cannot_be_read_does_not_pass(self):
        os.chmod(self.folder / "notes.md", 0)
        self.refused("notes.md", "cannot be checked")
        (self.folder / "closed").mkdir(mode=0)
        self.addCleanup(os.chmod, self.folder / "closed", 0o700)
        self.assertEqual(self.run_it(), preflight.CANNOT_RUN)

    def test_too_much_to_read_does_not_pass(self):
        with unittest.mock.patch.object(preflight, "MAX_TEXT", 3):
            self.refused("notes.md", "too large")
        with unittest.mock.patch.object(preflight, "MAX_BYTES", 3):
            self.refused("teaser.mp4", "too large")
        shutil.rmtree(self.folder)
        self.assertEqual(self.run_it(), preflight.CANNOT_RUN)

    def test_a_kind_that_nobody_can_read_does_not_pass(self):
        for name in ("tour.gif", "photo.jpg", "clip.webm", "bundle.zip", "README", "card.PNG"):
            with self.subTest(name=name):
                self.write(name, "Mina")
                self.manifest["assets"][name] = {}
                self.refused(name, "a kind of file that this check does not read")
                (self.folder / name).unlink()
                del self.manifest["assets"][name]

    def test_the_reason_a_reader_stops_is_not_repeated(self):
        with unittest.mock.patch.object(readers, "png", side_effect=ValueError("/home/zorblax")):
            self.refused("poster.png", "unreadable or damaged", "zorblax")
        with unittest.mock.patch.object(preflight, "examine", side_effect=ValueError("/home/zorblax")):
            self.assertEqual(self.run_it(), preflight.CANNOT_RUN)
            self.assertNotIn("zorblax", self.everything)

    def test_arguments_are_not_repeated(self):
        self.assertEqual(self.run_it("check", "--zorblax", "/home/zorblax"), preflight.CANNOT_RUN)
        self.assertNotIn("zorblax", self.everything)
        self.assertEqual(self.run_it("check", "--review", "/home/zorblax"), preflight.CANNOT_RUN)
        self.assertNotIn("zorblax", self.everything)


class Manifest(Bundle):
    def test_a_manifest_that_is_not_right_stops_the_run(self):
        good = json.dumps(self.manifest)
        for change in (
            lambda m: m.update(version=2), lambda m: m.update(version=True), lambda m: m.update(zorblax=1),
            lambda m: m.update(version=1.0),
            lambda m: m.update(hosts=["localhost"]), lambda m: m.update(hosts=["github.com/"]), lambda m: m.update(hosts=["zorblax.internal"]),
            lambda m: m.update(hosts=["zorblax.ts.net"]), lambda m: m.update(assets=["zorblax"]),
            lambda m: m.update(hosts=["10.0.0.7"]), lambda m: m.update(hosts="github.com"),
            lambda m: m.update(identities=["Zorblax"]), lambda m: m.update(identities={"zorblax": []}),
            lambda m: m.update(identities={"person:mina": "Mina"}),
            lambda m: m.update(identities={"person:mina": ["zorblax@gmail.com"]}),
            lambda m: m.update(known_tokens={"short": "why"}), lambda m: m.update(known_tokens={"a" * 20: ""}),
            lambda m: m.update(assets={}), lambda m: m["assets"].update({"../zorblax.txt": {}}),
            lambda m: m["assets"].update({"/zorblax.txt": {}}), lambda m: m["assets"].update({"a\nb.txt": {}}),
            lambda m: m["assets"].update({"a\\zorblax.txt": {}}),
            lambda m: m["assets"].update({"notes.md": {"skip": True}}),
            lambda m: m["assets"].update({"atlas.json": {}}),
            lambda m: m["assets"]["atlas.json"].update(fields={}),
            lambda m: m["assets"]["atlas.json"]["fields"].update({"*": "text"}),
            lambda m: m["assets"]["atlas.json"]["fields"].update(summary="anything"),
            lambda m: m["assets"].update({"teaser.mp4": {}}),
            lambda m: m["assets"]["teaser.mp4"].update(captions=["zorblax.vtt"]),
            lambda m: m["assets"]["teaser.mp4"].update(thumbnails=["notes.md"]),
        ):
            with self.subTest(change=change.__code__.co_firstlineno):
                self.manifest = json.loads(good)
                change(self.manifest)
                self.assertEqual(self.run_it(), preflight.CANNOT_RUN, self.everything)
                self.assertNotIn("zorblax", self.everything.lower())
        for text in ("", "{", good.replace('"version": 1,', '"version": 1, "version": 1,')):
            self.manifest = text
            self.assertEqual(self.run_it(), preflight.CANNOT_RUN)


class Review(Bundle):
    def test_the_check_alone_never_clears_a_recording_or_a_picture(self):
        self.assertEqual(self.run_it(), preflight.NEEDS_REVIEW)
        self.assertIn("LOOK     teaser.mp4", self.output)
        self.assertIn("LOOK     card.svg", self.output)
        self.assertNotIn("poster.png", self.output)  # looked at with the recording
        self.assertEqual(self.run_it("record"), preflight.GOOD)
        blank = json.loads(self.output)
        self.assertEqual(set(blank["reviews"]), {"teaser.mp4", "card.svg"})
        self.assertEqual(set(blank["reviews"]["teaser.mp4"]["files"]), {"teaser.mp4", "teaser.vtt", "poster.png"})
        self.assertEqual(self.reviewed(blank), preflight.NEEDS_REVIEW)

    def test_a_person_clears_these_very_files(self):
        record = self.signed()
        self.assertEqual(self.reviewed(record), preflight.GOOD, self.output)
        self.assertIn("reviewed teaser.mp4", self.output)
        self.assertNotIn("A Person", self.everything)
        for name, content in (("teaser.mp4", mp4(tool=None)), ("teaser.vtt", CAPTIONS.replace("Friday", "Monday")),
                              ("poster.png", png(rows=[b"\0" * 13] * 3))):
            with self.changed(name, content):
                self.assertEqual(self.reviewed(record), preflight.NEEDS_REVIEW)
                self.assertIn("teaser.mp4: a person has to look at it (the files are not the ones", self.output)

    def test_each_item_is_confirmed(self):
        good = json.dumps(self.signed())
        for item in preflight.RECORDING_CHECKS:
            for value in (False, None, "yes", 1):
                record = json.loads(good)
                record["reviews"]["teaser.mp4"]["checks"][item] = value
                self.assertEqual(self.reviewed(record), preflight.NEEDS_REVIEW)
                self.assertIn(f"not confirmed: {item}", self.output)
        for field, value in (("reviewer", " "), ("reviewer", 7), ("date", "today"), ("checks", {}), ("files", {})):
            record = json.loads(good)
            record["reviews"]["teaser.mp4"][field] = value
            self.assertEqual(self.reviewed(record), preflight.NEEDS_REVIEW)
        record = json.loads(good)
        del record["reviews"]["card.svg"]
        self.assertEqual(self.reviewed(record), preflight.NEEDS_REVIEW)
        for change in (lambda r: r.update(version=2), lambda r: r.update(version=True), lambda r: r.update(version=1.0), lambda r: r["reviews"].update(zorblax=r["reviews"]["card.svg"]),
                       lambda r: r["reviews"]["card.svg"].update(note="Zorblax"), lambda r: r.pop("reviews")):
            record = json.loads(good)
            change(record)
            self.assertEqual(self.reviewed(record), preflight.CANNOT_RUN)
            self.assertNotIn("zorblax", self.everything.lower())

    def test_a_review_does_not_outweigh_a_failure(self):
        record = self.signed()
        self.write("teaser.mp4", mp4(tool=b"Zorblax"))
        self.assertEqual(self.reviewed(record), preflight.FAILED)
        self.assertNotIn("reviewed teaser.mp4", self.output)
        self.write("teaser.mp4", mp4())
        self.write("poster.png", png([(b"tEXt", b"a\0b")]))
        self.assertEqual(self.reviewed(record), preflight.FAILED)
        self.assertIn("teaser.mp4: a person has to look at it (a file that belongs to it failed)", self.output)
        self.assertEqual(self.run_it("record"), preflight.FAILED)
        self.assertEqual(self.output, "")


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    unittest.main()
