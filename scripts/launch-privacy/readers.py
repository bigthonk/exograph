"""Read pages, pictures, movies and captions far enough to account for every byte of metadata.

Each reader lists the parts it knows. Anything else is a problem, because nobody looked at
it. The readers do not look at pixels: a person does that.

A reader returns a list of (place, problem). It raises Unreadable, or any other exception
on bytes it does not expect. The caller turns both into a failure of the asset.
"""

import datetime
import html.parser
import re
import struct
import xml.parsers.expat
import zlib


class Unreadable(Exception):
    """The asset is not what its name says, or uses something these readers do not know.

    The message is fixed text. It never holds a part of the asset.
    """


# --- PNG --------------------------------------------------------------------------------

PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
PNG_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
# How to show the pixels, with the length of each. No other chunk may be present.
PNG_PLAIN = {b"gAMA": (4,), b"cHRM": (32,), b"sRGB": (1,), b"sBIT": (1, 2, 3, 4),
             b"bKGD": (1, 2, 6), b"pHYs": (9,)}
PNG_METADATA = {b"tEXt", b"zTXt", b"iTXt", b"eXIf", b"tIME", b"iCCP"}
MAX_PIXELS = 40_000_000


def png(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise Unreadable("not a PNG file")
    problems, seen, pixels, position = [], [], [], 8
    while True:
        if len(data) - position < 12:
            raise Unreadable("the PNG file is cut off")
        length, kind = struct.unpack(">I4s", data[position:position + 8])
        end = position + 12 + length
        if end > len(data):
            raise Unreadable("the PNG file is cut off")
        body = data[position + 8:end - 4]
        if zlib.crc32(kind + body) != struct.unpack(">I", data[end - 4:end])[0]:
            raise Unreadable("a PNG chunk is damaged")
        if (kind == b"IHDR") != (not seen):
            raise Unreadable("the PNG header is not where it belongs")
        if kind == b"IDAT":
            if b"IDAT" in seen and seen[-1] != b"IDAT":
                raise Unreadable("the PNG picture data is in pieces")
            pixels.append(body)
        elif kind in seen:
            raise Unreadable("a PNG chunk comes twice")
        elif kind == b"IHDR":
            width, height, depth, color, packing, filtering, interlace = struct.unpack(">IIBBBBB", body)
            if (depth not in PNG_DEPTHS.get(color, ()) or packing or filtering
                    or not 0 < width * height <= MAX_PIXELS):
                raise Unreadable("a PNG format this check does not read")
            if interlace:
                raise Unreadable("an interlaced PNG; save it without interlacing")
        elif kind == b"PLTE":
            if color != 3 or length % 3 or not 0 < length <= 768:
                raise Unreadable("a PNG palette this check does not read")
        elif kind == b"IEND":
            if length or end != len(data):
                problems.append(("after the picture", "data that no viewer shows"))
            break
        elif kind == b"tRNS":
            problems.append(("chunk tRNS", "transparent pixels can hide a picture; flatten it"))
        elif kind in PNG_METADATA:
            problems.append((f"chunk {kind.decode()}", "embedded metadata"))
        elif length not in PNG_PLAIN.get(kind, ()):
            problems.append(("a chunk this check does not know", "embedded metadata"))
        seen.append(kind)
        position = end
    if color == 3 and b"PLTE" not in seen:
        raise Unreadable("the PNG palette is missing")
    step = PNG_CHANNELS[color] * depth
    row = (width * step + 7) // 8
    size = height * (row + 1)
    inflate = zlib.decompressobj()
    raw = inflate.decompress(b"".join(pixels), size + 1)
    if len(raw) < size:
        raise Unreadable("the PNG picture is cut off")
    if len(raw) > size or not inflate.eof or inflate.unused_data:
        problems.append(("in the picture data", "data that no viewer shows"))
    if any(raw[start] > 4 for start in range(0, size, row + 1)):
        raise Unreadable("a PNG row this check does not read")
    if color in (4, 6) and not opaque(raw, row, step // 8, depth // 8):
        problems.append(("pixels", "transparent pixels can hide a picture; flatten it"))
    return problems


def opaque(raw, row, step, alpha):
    """Whether every pixel's last sample, `alpha` bytes of each `step`, is at its maximum."""
    above = bytearray(row)
    for start in range(0, len(raw) // (row + 1) * (row + 1), row + 1):
        kind, line = raw[start], bytearray(raw[start + 1:start + 1 + row])
        # Each byte is predicted from the same sample of its neighbours, so the bytes of the
        # alpha sample can be worked out without the colours.
        for offset in range(step - alpha, step):
            left = corner = 0
            for i in range(offset, row, step):
                up = above[i]
                if kind == 0:
                    guess = 0
                elif kind == 1:
                    guess = left
                elif kind == 2:
                    guess = up
                elif kind == 3:
                    guess = (left + up) // 2
                else:
                    base = left + up - corner
                    a, b, c = abs(base - left), abs(base - up), abs(base - corner)
                    guess = left if a <= b and a <= c else up if b <= c else corner
                left = line[i] = (line[i] + guess) & 255
                corner = up
                if left != 255:
                    return False
        above = line
    return True


# --- SVG --------------------------------------------------------------------------------

SVG_NAMESPACE = "http://www.w3.org/2000/svg"
SVG_ELEMENTS = set(
    "svg g defs symbol use title desc path rect circle ellipse line polyline polygon text tspan "
    "textPath style linearGradient radialGradient stop pattern clipPath mask marker filter "
    "feGaussianBlur feOffset feMerge feMergeNode feColorMatrix feBlend feFlood feComposite".split())
STYLE_LOAD = re.compile(r"(?i)@import|url\(\s*[\"']?(?!\s*#)|image-set\(")
INLINE = {"tspan", "textPath", "a", "b", "i", "em", "strong", "span", "code", "wbr", "small", "sub",
          "sup", "mark", "kbd", "time", "abbr", "var", "samp", "cite", "q", "u", "s", "del", "ins",
          "font", "bdi", "bdo", "data", "label"}


def svg(data):
    """(problems, the text a viewer shows, joined across inline elements)"""
    problems, shown = [], []
    parser = xml.parsers.expat.ParserCreate(namespace_separator=" ")

    def at(what):
        problems.append((f"line {parser.CurrentLineNumber}", what))

    def start(tag, attributes):
        space, _, name = tag.rpartition(" ")
        if space != SVG_NAMESPACE or name not in SVG_ELEMENTS:
            at("an SVG element that is not on the list")
        if name not in INLINE:
            shown.append("\n")
        for key, value in attributes.items():
            space, _, name = key.rpartition(" ")
            if (space not in ("", "http://www.w3.org/1999/xlink")
                    and key not in ("http://www.w3.org/XML/1998/namespace space",
                                    "http://www.w3.org/XML/1998/namespace lang")
                    or name.startswith(("on", "data-"))):
                at("an SVG attribute that is not on the list")
            if name == "href" and not value.startswith("#") or STYLE_LOAD.search(value):
                at("loads something from outside the file")

    def end(tag):
        if tag.rpartition(" ")[2] not in INLINE:
            shown.append("\n")

    def refuse(*_):
        raise Unreadable("an SVG with a document type or a processing instruction")

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = shown.append
    parser.CommentHandler = lambda text: at("a comment, which no viewer shows")
    parser.StartDoctypeDeclHandler = parser.ProcessingInstructionHandler = refuse
    try:
        parser.Parse(data, True)
    except xml.parsers.expat.ExpatError:
        raise Unreadable("not a well-formed SVG file") from None
    text = "".join(shown)
    if STYLE_LOAD.search(text):
        problems.append(("style", "loads something from outside the file"))
    return problems, text


# --- HTML and CSS -----------------------------------------------------------------------

META = {"viewport", "description", "color-scheme", "theme-color", "robots", "referrer",
        "content-security-policy"}
META_PREFIXES = ("og:", "twitter:")
ELSEWHERE = re.compile(r"(?i)(?:^|[\s,=])(?:[a-z][a-z0-9+.-]*:)?//")
LINKS = {"src", "srcset", "href", "xlink:href", "poster", "data", "action", "formaction", "background",
         "manifest", "ping", "imagesrcset", "archive", "codebase"}


class Page(html.parser.HTMLParser):
    """What a page says of itself in its head, and what it asks other hosts for by itself."""

    def __init__(self, text):
        super().__init__()
        self.problems, self.shown = [], []
        self.feed(text)
        self.close()

    def wrong(self, what):
        self.problems.append((f"line {self.getpos()[0]}", what))

    def handle_starttag(self, tag, attributes):
        if tag not in INLINE:
            self.shown.append("\n")
        attributes = [(name, value or "") for name, value in attributes]
        given = dict(attributes)
        if len(given) != len(attributes):
            self.wrong("a tag that has an attribute twice")
        if tag == "meta" and set(given) != {"charset"}:
            names = [given[key].lower() for key in ("name", "property", "http-equiv") if key in given]
            if (len(names) != 1 or len(given) != 2 or "content" not in given
                    or names[0] not in META and not names[0].startswith(META_PREFIXES)):
                self.wrong("a meta tag that is not on the list")
        if "srcdoc" in given:
            self.wrong("a page inside the page, which is not checked")
        # A link that a person follows may lead away. Its host is on the manifest's list.
        followed = tag in ("a", "area") or tag == "link" and given.get("rel", "").lower() == "canonical"
        for name, value in attributes:
            if (name in LINKS and not (followed and name == "href") and ELSEWHERE.search(value)
                    or (name == "style" or "url(" in value.lower()) and loads(value)):
                self.wrong("loads from or sends to another host")

    def handle_endtag(self, tag):
        if tag not in INLINE:
            self.shown.append("\n")

    def handle_data(self, data):
        self.shown.append(data)
        if self.cdata_elem == "style" and loads(data):
            self.wrong("loads from or sends to another host")

    def handle_decl(self, declaration):
        if declaration.lower().strip() != "doctype html":
            self.wrong("a declaration that is not on the list")

    def handle_pi(self, data):
        self.wrong("a declaration that is not on the list")

    unknown_decl = handle_pi


def page(text):
    """(problems, the text a viewer shows, joined across inline elements)"""
    read = Page(text)
    return read.problems, "".join(read.shown)


def loads(style):
    """Whether a style names an address on another host, which it has no other use for."""
    return bool(re.search(r"(?i)(?:\b[a-z][a-z0-9+.-]*:)?//[\w\[]", style))


# --- WebVTT -----------------------------------------------------------------------------

TIMING = re.compile(r"((?:\d\d+:)?[0-5]\d:[0-5]\d\.\d{3}) --> ((?:\d\d+:)?[0-5]\d:[0-5]\d\.\d{3})"
                    r"((?: (?:align|line|position|size|vertical):[\w%.,-]+)*)")


def vtt(text, names):
    """(problems, the words a viewer is shown). Anything else in the file is a problem."""
    lines = text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines[0] != "WEBVTT" or len(lines) < 2 or lines[1]:
        raise Unreadable("not a WebVTT file with a bare WEBVTT header")
    problems, shown, cues, number = [], [], 0, 1
    while number < len(lines):
        if not lines[number]:
            number += 1
            continue
        if re.fullmatch(r"\d{1,6}", lines[number]) and number + 1 < len(lines):
            number += 1
        if not TIMING.fullmatch(lines[number]):
            problems.append((f"line {number + 1}", "not a caption: a note, a style or a name that no viewer shows"))
            while number < len(lines) and lines[number]:
                number += 1
            continue
        cues += 1
        number += 1
        while number < len(lines) and lines[number]:
            for tag in re.findall(r"<([^>]*)(?:>|$)", lines[number]):
                voice = re.fullmatch(r"v (.+)", tag)
                if voice and voice[1].strip() not in names:
                    problems.append((f"line {number + 1}", "identity that the manifest does not list"))
                elif not voice and not re.fullmatch(r"/?[biu]|/v", tag):
                    problems.append((f"line {number + 1}", "a caption tag that is not on the list"))
            shown.append(re.sub(r"<[^>]*(?:>|$)", "", lines[number]))
            number += 1
    if not cues:
        raise Unreadable("no captions in the file")
    return problems, "\n".join(shown)


# --- MP4 --------------------------------------------------------------------------------

# The boxes each box may hold, each of them once. "!" marks the ones that must be there.
MP4_BOXES = {
    "file": "ftyp! moov! mdat! free skip",
    "moov": "mvhd! trak! udta",
    "trak": "tkhd! edts mdia!",
    "edts": "elst!",
    "mdia": "mdhd! hdlr! minf!",
    "minf": "vmhd! dinf! stbl!",
    "dinf": "dref!",
    "stbl": "stsd! stts! ctts stss stsc! stsz! stco co64",
    "udta": "meta!",
    "meta": "hdlr! ilst!",
    "ilst": "\xa9too!",
    "avc1": "avcC! pasp colr btrt",
}
# The length of a box; for the first three, by its version.
MP4_SIZES = {"mvhd": (100, 112), "tkhd": (84, 96), "mdhd": (24, 36), "vmhd": (12,), "pasp": (8,), "btrt": (12,)}
BRANDS = {b"isom", b"iso2", b"iso3", b"iso4", b"iso5", b"iso6", b"avc1", b"mp41", b"mp42"}
HANDLERS = {b"", b"VideoHandler", b"Core Media Video"}
ENCODER = re.compile(rb"(?:Lavc\d+(?:\.\d+)* )?(?:libx264)?")
MUXER = re.compile(rb"Lavf\d+(?:\.\d+)*")
X264 = bytes.fromhex("dc45e9bde6d948b7962cd820d923eeef")
# x264 writes its settings into the first frame. These are the names it uses for them.
X264_SETTINGS = (
    "cabac ref deblock analyse me subme psy fade_compensate psy_rd mixed_ref me_range chroma_me trellis "
    "8x8dct cqm deadzone fast_pskip chroma_qp_offset threads lookahead_threads sliced_threads slices "
    "slice_max_size slice_max_mbs slice_min_mbs nr decimate interlaced tff bff bluray_compat stitchable "
    "constrained_intra bframes b_pyramid b_adapt b_bias direct weightb open_gop weightp keyint keyint_min "
    "scenecut intra_refresh rc_lookahead rc mbtree bitrate ratetol crf crf_max qp qcomp qpmin qpmax qpstep "
    "cplxblur qblur vbv_maxrate vbv_bufsize nal_hrd filler ip_ratio pb_ratio aq").split()
X264_NOTE = re.compile((
    r"x264 - core \d+(?: r\d+M? [0-9a-f]{7,12}M?)? - H\.264/MPEG-4 AVC codec - Copyleft 2003-\d{4}"
    r" - http://www\.videolan\.org/x264\.html - options:"
    rf"(?: (?:{'|'.join(X264_SETTINGS)})=(?:[\dx.:,-]{{1,24}}|dia|hex|umh|esa|tesa|crf|abr|cbr|cqp|2pass|none|vbr))*"
    r"\0?").encode())


def boxes(data, start, end):
    """(kind, start of the content, end) of the boxes between two positions."""
    while start < end:
        if end - start < 8:
            raise Unreadable("the MP4 file is cut off")
        size, kind = struct.unpack(">I4s", data[start:start + 8])
        head = 8
        if size == 1:
            size, head = struct.unpack(">Q", data[start + 8:start + 16])[0], 16
        if size < head or start + size > end:
            raise Unreadable("the MP4 file is cut off")
        yield kind.decode("latin-1"), start + head, start + size
        start += size


class Mp4:
    def __init__(self, data):
        self.data, self.problems, self.parts, self.places = data, [], {}, {}
        self.read("file", 0, len(data))
        if list(self.parts)[0] != "ftyp":
            raise Unreadable("not an MP4 file")
        self.plain_boxes()
        samples = self.samples()
        self.edit(len(samples))
        self.frames(samples)

    def read(self, parent, start, end):
        allowed = MP4_BOXES[parent].replace("!", "").split()
        found = set()
        for kind, first, last in boxes(self.data, start, end):
            if kind not in allowed:
                if parent == "file" and not self.parts:
                    raise Unreadable("not an MP4 file")
                self.problems.append((f"in {parent.replace(chr(0xa9), '')}", "a box that is not on the list: "
                                      "embedded metadata, or a track beside the picture"))
                continue
            if kind in found:
                raise Unreadable("more than one track, or a part of the MP4 file twice")
            found.add(kind)
            name = "name" if parent == "meta" and kind == "hdlr" else kind
            self.parts[name] = self.data[first:last] if kind != "mdat" else b""
            self.places[name] = (first, last)
            if kind in MP4_BOXES:
                self.read(kind, first + 4 if kind == "meta" else first, last)
        for kind in MP4_BOXES[parent].split():
            if kind.endswith("!") and kind[:-1] not in found:
                raise Unreadable("a part of the MP4 file is missing")

    def wrong(self, part, what):
        self.problems.append((part, what))

    def plain_boxes(self):
        parts = self.parts
        brands = parts["ftyp"]
        if len(brands) < 8 or len(brands) % 4 or {brands[i:i + 4] for i in range(0, len(brands), 4) if i != 4} - BRANDS:
            raise Unreadable("an MP4 brand this check does not read")
        for kind in ("free", "skip"):
            if parts.get(kind, b"").strip(b"\0"):
                self.wrong(kind, "data that no viewer shows")
        first, last = self.places["stsd"]
        entry = parts["stsd"]
        if struct.unpack(">II", entry[:8]) != (0, 1) or entry[12:16] != b"avc1":
            raise Unreadable("not one H.264 picture track, the only kind this check reads")
        if struct.unpack(">I", entry[8:12])[0] != len(entry) - 8:
            raise Unreadable("the MP4 file is cut off")
        self.read("avc1", first + 94, last)
        for kind, sizes in MP4_SIZES.items():
            if kind in parts and (len(parts[kind]) not in sizes
                                  or len(sizes) > 1 and parts[kind][0] != sizes.index(len(parts[kind]))):
                raise Unreadable("a part of the MP4 file has the wrong length")
        for kind in ("mvhd", "tkhd", "mdhd"):
            if any(parts[kind][4:20 if parts[kind][0] else 12]):
                self.wrong(kind, "the time of the recording")
        if parts["hdlr"][8:12] != b"vide" or len(parts["hdlr"]) < 24:
            raise Unreadable("the MP4 track is not a picture")
        if parts["hdlr"][24:].strip(b"\0") not in HANDLERS:
            self.wrong("hdlr", "a track name that is not on the list")
        if parts["dref"] != bytes.fromhex("0000000000000001" "0000000c75726c20" "00000001"):
            self.wrong("dref", "points to another file")
        if "udta" in parts:
            tool = parts["\xa9too"]
            size, kind = struct.unpack(">I4s", tool[:8])
            if size != len(tool) or kind != b"data" or not MUXER.fullmatch(tool[16:]):
                self.wrong("udta", "embedded metadata")
            if parts["name"][8:24].strip(b"\0") != b"mdirappl" or parts["name"][24:].strip(b"\0"):
                self.wrong("udta", "embedded metadata")
        name = entry[58:90]
        if name[0] > 31 or not ENCODER.fullmatch(name[1:1 + name[0]]) or name[1 + name[0]:].strip(b"\0"):
            self.wrong("stsd", "an encoder name that is not on the list")
        if "colr" in parts and (parts["colr"][:4] != b"nclx" or len(parts["colr"]) != 11):
            self.wrong("colr", "an embedded colour profile")

    def table(self, kind, form):
        """The rows of a table box; its version is left to the caller."""
        body, size = self.parts[kind], struct.calcsize(form)
        count = struct.unpack(">I", body[4:8])[0]
        if len(body) != 8 + count * size:
            raise Unreadable("a table of the MP4 file has the wrong length")
        return [struct.unpack_from(form, body, 8 + i * size) for i in range(count)]

    def samples(self):
        """(start, end) of every frame. Together they must be the whole of mdat."""
        body = self.parts["stsz"]
        fixed, count = struct.unpack(">II", body[4:12])
        first, last = self.places["mdat"]
        if not 0 < count <= last - first:
            raise Unreadable("a table of the MP4 file has the wrong length")
        if fixed and len(body) == 12:
            sizes = [fixed] * count
        elif not fixed and len(body) == 12 + 4 * count:
            sizes = struct.unpack(f">{count}I", body[12:])
        else:
            raise Unreadable("a table of the MP4 file has the wrong length")
        if ("stco" in self.parts) == ("co64" in self.parts):
            raise Unreadable("a part of the MP4 file is missing")
        chunks = self.table("stco", ">I") if "stco" in self.parts else self.table("co64", ">Q")
        runs = self.table("stsc", ">III")
        if not runs or runs[0][0] != 1 or any(a[0] >= b[0] for a, b in zip(runs, runs[1:])):
            raise Unreadable("a table of the MP4 file is out of order")
        found, sizes, run = [], iter(sizes), 0
        for number, (position,) in enumerate(chunks, 1):
            if run + 1 < len(runs) and runs[run + 1][0] == number:
                run += 1
            if runs[run][2] != 1 or runs[run][1] > count:
                raise Unreadable("a table of the MP4 file is out of order")
            for _ in range(runs[run][1]):
                size = next(sizes, None)
                if size is None:
                    raise Unreadable("a table of the MP4 file has the wrong length")
                found.append((position, position + size))
                position += size
        if next(sizes, None) is not None:
            raise Unreadable("a table of the MP4 file has the wrong length")
        position = first
        for start, end in sorted(found):
            if start != position:
                self.wrong("mdat", "data that belongs to no frame")
                break
            position = end
        else:
            if position != last:
                self.wrong("mdat", "data that belongs to no frame")
        if any(start < first or end > last for start, end in found):
            raise Unreadable("a frame lies outside the picture data")
        return found

    def edit(self, count):
        """An edit list may not cut frames off: they would still be in the file."""
        times, clock = [], 0
        steps = self.table("stts", ">II")
        shifts = self.table("ctts", ">Ii" if self.parts["ctts"][0] else ">II") if "ctts" in self.parts else [(count, 0)]
        if sum(n for n, _ in steps) != count or sum(n for n, _ in shifts) != count:
            raise Unreadable("a table of the MP4 file has the wrong length")
        shifted = [shift for n, shift in shifts for _ in range(n)]
        lengths = [step for n, step in steps for _ in range(n)]
        for step, shift in zip(lengths, shifted):
            times.append((clock + shift, clock + shift + step))
            clock += step
        if "stss" in self.parts:
            self.table("stss", ">I")
        if not self.parts["tkhd"][3] & 1:
            self.wrong("tkhd", "a track that no viewer shows")
        if "elst" not in self.parts:
            return
        wide = self.parts["elst"][0] == 1
        edits = self.table("elst", ">QqI" if wide else ">IiI")
        if len(edits) != 1 or edits[0][2] != 0x10000:
            self.wrong("elst", "an edit that can hide frames")
            return
        scales = [struct.unpack_from(">I", self.parts[kind], 20 if self.parts[kind][0] else 12)[0]
                  for kind in ("mvhd", "mdhd")]
        shown, start = edits[0][0] * scales[1], edits[0][1]
        # The movie's clock is coarser than the frames', so the end may be one tick short.
        whole = (max(end for _, end in times) - start - scales[1] / scales[0]) * scales[0]
        if start != min(first for first, _ in times) or shown < whole:
            self.wrong("elst", "an edit that hides frames, which are still in the file")

    def frames(self, samples):
        """Each frame holds picture data and x264's own settings, and no other note."""
        config = self.parts["avcC"]
        width = (config[4] & 3) + 1
        position = 6
        for kind in (7, 8):
            count = config[position - 1] & 31 if kind == 7 else config[position]
            position += kind == 8
            for _ in range(count):
                if config[position + 2] & 31 != kind:
                    raise Unreadable("the settings of the MP4 track are damaged")
                position += 2 + struct.unpack(">H", config[position:position + 2])[0]
        if position > len(config) or len(config) - position not in (0, 4) or config[position + 3:].strip(b"\0"):
            self.wrong("avcC", "data that no viewer shows")
        for start, end in samples:
            while start < end:
                size = int.from_bytes(self.data[start:start + width], "big")
                start += width
                if not 0 < size <= end - start:
                    raise Unreadable("a frame is damaged")
                kind = self.data[start] & 31
                if kind == 6:
                    if not known_note(self.data[start + 1:start + size]):
                        self.wrong("mdat", "a note inside a frame")
                elif kind not in (1, 5, 7, 8, 9):
                    self.wrong("mdat", "a part of a frame that this check does not know")
                start += size


def known_note(body):
    """Whether supplemental information is timing, or x264's list of its settings."""
    body = body.replace(b"\0\0\3", b"\0\0")
    position = 0
    while body[position:] != b"\x80":
        fields = []
        for _ in range(2):
            value = 0
            while body[position] == 255:
                value, position = value + 255, position + 1
            fields.append(value + body[position])
            position += 1
        kind, size = fields
        content = body[position:position + size]
        position += size
        if position >= len(body):
            return False
        if kind == 5:
            if content[:16] != X264 or not X264_NOTE.fullmatch(content[16:]):
                return False
        elif kind not in (0, 1, 6) or size > 32:
            return False
    return True


def mp4(data):
    return list(dict.fromkeys(Mp4(data).problems))


def date(text):
    """Whether a text is a calendar date, written like 2026-12-24."""
    try:
        return bool(re.fullmatch(r"\d{4}-\d\d-\d\d", text)) and bool(datetime.date.fromisoformat(text))
    except ValueError:
        return False
