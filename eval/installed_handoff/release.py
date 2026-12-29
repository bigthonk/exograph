"""Stage published Exograph releases and verify host/binary architecture."""
from dataclasses import dataclass
import gzip
import hashlib
import hmac
import io
import os
from pathlib import Path
import platform
import re
import struct
import subprocess
import tarfile
import tempfile
import urllib.parse
import urllib.request

DEFAULT_RELEASE = "v0.2.0"
RELEASE_BASE_URL = "https://github.com/bigthonk/exograph/releases"
TARGETS = {
    "aarch64-apple-darwin": ("Darwin", "aarch64"),
    "x86_64-apple-darwin": ("Darwin", "x86_64"),
    "x86_64-unknown-linux-musl": ("Linux", "x86_64"),
    "aarch64-unknown-linux-musl": ("Linux", "aarch64"),
}
VERSION_RE = re.compile(r"^v?[0-9]+\.[0-9]+\.[0-9]+(?:[.-][0-9A-Za-z.-]+)?$")
HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")

MAX_MANIFEST_BYTES = 1 * 1024 * 1024
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_TAR_BYTES = 80 * 1024 * 1024
MAX_MEMBERS = 128
MAX_BINARY_BYTES = 64 * 1024 * 1024
_CHUNK_BYTES = 64 * 1024

ELF_MACHINES = {
    3: "i386",
    40: "arm",
    62: "x86_64",
    183: "aarch64",
}
MACHO_CPUTYPES = {
    0x00000007: "i386",
    0x0000000C: "arm",
    0x01000007: "x86_64",
    0x0100000C: "aarch64",
}


class ArchitectureError(RuntimeError):
    """Raised when an executable cannot run natively on the target host."""


class ChecksumError(RuntimeError):
    """Raised when a release archive fails SHA-256 verification."""


@dataclass(frozen=True)
class BinaryInfo:
    format: str
    os: str | None
    arches: tuple[str, ...]

    def describe(self):
        if self.os:
            arches = "/".join(self.arches) if self.arches else "unknown"
            return f"{self.format} ({self.os} {arches})"
        return self.format


def normalize_version(version):
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        raise ValueError(f"invalid release version: {version!r}")
    return version if version.startswith("v") else f"v{version}"


def _rosetta_translated():
    try:
        with tempfile.TemporaryDirectory(prefix="exograph-rosetta-") as tmp:
            done = subprocess.run(
                ["/usr/sbin/sysctl", "-n", "sysctl.proc_translated"],
                env={"HOME": tmp, "TMPDIR": tmp, "PATH": "/usr/bin:/bin"},
                cwd=tmp,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0 and done.stdout.strip() == "1"


def host_target(system=None, machine=None, rosetta=None):
    """Return (target_triple, translated_under_rosetta) for this machine."""
    sys_name = system if system is not None else platform.system()
    mach = machine if machine is not None else platform.machine()
    translated = False
    if sys_name == "Darwin":
        if mach == "x86_64":
            translated = _rosetta_translated() if rosetta is None else bool(rosetta)
            if translated:
                mach = "arm64"
        arch_map = {"arm64": "aarch64", "aarch64": "aarch64", "x86_64": "x86_64"}
        if mach not in arch_map:
            raise ValueError(f"unsupported host platform: {sys_name} {mach}")
        return f"{arch_map[mach]}-apple-darwin", translated
    if sys_name == "Linux":
        arch_map = {
            "x86_64": "x86_64",
            "amd64": "x86_64",
            "aarch64": "aarch64",
            "arm64": "aarch64",
        }
        if mach not in arch_map:
            raise ValueError(f"unsupported host platform: {sys_name} {mach}")
        return f"{arch_map[mach]}-unknown-linux-musl", False
    raise ValueError(f"unsupported host platform: {sys_name} {mach}")


def _parse_macho_cputype(cputype):
    return MACHO_CPUTYPES.get(cputype, f"unknown-macho-0x{cputype:x}")


def inspect_binary(path):
    """Inspect ELF, Mach-O, Universal Mach-O, or script header bytes."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"binary not found: {path}")
    if not path.is_file():
        raise ValueError(f"binary is not a regular file: {path}")
    with path.open("rb") as handle:
        head = handle.read(4096)
    if head.startswith(b"#!"):
        return BinaryInfo(format="script", os=None, arches=())
    if len(head) >= 20 and head[:4] == b"\x7fELF":
        endian = "<" if head[5] == 1 else ">" if head[5] == 2 else None
        if endian:
            machine = struct.unpack_from(endian + "H", head, 18)[0]
            arch = ELF_MACHINES.get(machine, f"unknown-elf-{machine}")
            return BinaryInfo(format="elf", os="Linux", arches=(arch,))
        return BinaryInfo(format="elf", os="Linux", arches=())
    if len(head) >= 8:
        magic = head[:4]
        if magic in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe"):
            cputype = struct.unpack_from("<I", head, 4)[0]
            return BinaryInfo(format="mach-o", os="Darwin", arches=(_parse_macho_cputype(cputype),))
        if magic in (b"\xfe\xed\xfa\xcf", b"\xfe\xed\xfa\xce"):
            cputype = struct.unpack_from(">I", head, 4)[0]
            return BinaryInfo(format="mach-o", os="Darwin", arches=(_parse_macho_cputype(cputype),))
        if magic in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):
            nfat = struct.unpack_from(">I", head, 4)[0]
            stride = 20 if magic == b"\xca\xfe\xba\xbe" else 32
            # Java class files also start with CAFEBABE (minor/major version >= 45).
            if 1 <= nfat <= 32 and len(head) >= 8 + nfat * stride:
                arches = []
                for idx in range(nfat):
                    cputype = struct.unpack_from(">I", head, 8 + idx * stride)[0]
                    arches.append(_parse_macho_cputype(cputype))
                return BinaryInfo(format="mach-o-universal", os="Darwin", arches=tuple(arches))
    return BinaryInfo(format="unknown", os=None, arches=())


def check_binary_for_host(path, target=None, require_native=False, allow_rosetta_x86_64=False):
    """Verify that `path` is executable and matches the host OS and architecture."""
    path = Path(path)
    info = inspect_binary(path)
    if not os.access(path, os.X_OK):
        raise PermissionError(f"binary is not executable: {path}")
    expected_target = target if target is not None else host_target()[0]
    if expected_target not in TARGETS:
        raise ValueError(f"unsupported target: {expected_target}")
    expected_os, expected_arch = TARGETS[expected_target]
    if info.os is None:
        if require_native:
            raise ArchitectureError(
                f"wrong architecture: {path} is {info.describe()}, expected native "
                f"{expected_os} {expected_arch} executable ({expected_target})"
            )
        return info
    accepted_arches = {expected_arch}
    if allow_rosetta_x86_64 and expected_target == "aarch64-apple-darwin":
        accepted_arches.add("x86_64")
    if info.os != expected_os or not (accepted_arches & set(info.arches)):
        raise ArchitectureError(
            f"wrong architecture: {path} is {info.describe()}, cannot run on "
            f"{expected_os} {expected_arch} (expected {expected_target})"
        )
    return info


def parse_checksums(text, filename):
    """Extract the expected SHA-256 hex digest for `filename` from SHA256SUMS."""
    found = set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        digest, name = parts[0], parts[1].lstrip("*")
        if name == filename:
            if not HEX64_RE.fullmatch(digest):
                raise ChecksumError(f"malformed SHA-256 entry for {filename}")
            found.add(digest.lower())
    if not found:
        raise ChecksumError(f"SHA256SUMS has no entry for {filename}")
    if len(found) > 1:
        raise ChecksumError(f"SHA256SUMS has conflicting entries for {filename}")
    return next(iter(found))


def _read_bounded(stream, max_bytes, label):
    buf = bytearray()
    while True:
        chunk = stream.read(_CHUNK_BYTES)
        if not chunk:
            return bytes(buf)
        buf.extend(chunk)
        if len(buf) > max_bytes:
            raise ValueError(f"{label} exceeds size limit of {max_bytes} bytes")


class _HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlparse(newurl)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ValueError(f"refusing non-HTTPS redirect target: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download_https(url, max_bytes, label):
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError(f"refusing non-HTTPS release URL: {url}")
    opener = urllib.request.build_opener(_HttpsOnlyRedirect)
    with opener.open(url, timeout=120) as response:
        return _read_bounded(response, max_bytes, label)


def _read_local_bounded(path, max_bytes, label):
    size = path.stat().st_size
    if size > max_bytes:
        raise ValueError(f"{label} exceeds size limit of {max_bytes} bytes")
    with path.open("rb") as handle:
        return _read_bounded(handle, max_bytes, label)


def stage_release(dest, version=DEFAULT_RELEASE, target=None, release_dir=None,
                  download_url=RELEASE_BASE_URL, max_manifest_bytes=MAX_MANIFEST_BYTES,
                  max_archive_bytes=MAX_ARCHIVE_BYTES, max_binary_bytes=MAX_BINARY_BYTES):
    """Verify SHA256SUMS and extract only the native `exograph` executable into `dest`."""
    version = normalize_version(version)
    target = target if target is not None else host_target()[0]
    if target not in TARGETS:
        raise ValueError(f"unsupported release target: {target}")
    stem = f"exograph-{version}-{target}"
    archive_name = f"{stem}.tar.gz"
    if release_dir is not None:
        base_dir = Path(release_dir)
        sums_path = base_dir / "SHA256SUMS"
        archive_path = base_dir / archive_name
        if not sums_path.is_file():
            raise FileNotFoundError(f"SHA256SUMS not found in {base_dir}")
        if not archive_path.is_file():
            raise FileNotFoundError(f"{archive_name} not found in {base_dir}")
        sums_text = _read_local_bounded(sums_path, max_manifest_bytes, "SHA256SUMS").decode("utf-8")
        archive_bytes = _read_local_bounded(archive_path, max_archive_bytes, archive_name)
        source = "release-dir"
    else:
        base_url = download_url.rstrip("/") + f"/download/{version}"
        sums_text = _download_https(
            f"{base_url}/SHA256SUMS", max_manifest_bytes, "SHA256SUMS"
        ).decode("utf-8")
        archive_bytes = _download_https(
            f"{base_url}/{archive_name}", max_archive_bytes, archive_name
        )
        source = "github-release" if download_url.rstrip("/") == RELEASE_BASE_URL else "custom-mirror"

    expected = parse_checksums(sums_text, archive_name)
    actual = hashlib.sha256(archive_bytes).hexdigest()
    if not hmac.compare_digest(actual, expected):
        raise ChecksumError(
            f"checksum mismatch for {archive_name}: got {actual}, expected {expected}"
        )

    member_name = f"{stem}/exograph"
    out_dir = Path(dest) / stem
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "exograph"

    # Bound the whole inflated stream, including unrelated entries and tar metadata.
    # Reading through EOF also checks the gzip trailer before any executable is staged.
    with gzip.GzipFile(fileobj=io.BytesIO(archive_bytes), mode="rb") as stream:
        tar_bytes = _read_bounded(stream, MAX_TAR_BYTES, "decompressed archive")
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as archive:
        member = None
        for index, candidate in enumerate(archive, 1):
            if index > MAX_MEMBERS:
                raise ValueError("too many archive members")
            if candidate.name == member_name:
                if member is not None:
                    raise ValueError(f"duplicate archive member {member_name}")
                member = candidate
        if member is None:
            raise ValueError(f"archive {archive_name} does not contain {member_name}")
        if not member.isfile() or member.issparse():
            raise ValueError(f"{member_name} in {archive_name} is not a regular file")
        if not 0 < member.size <= max_binary_bytes:
            raise ValueError(f"{member_name} exceeds size limit or has invalid size")
        with archive.extractfile(member) as extracted:
            with tempfile.NamedTemporaryFile(dir=out_dir, delete=False) as tmp:
                tmp_path = Path(tmp.name)
                try:
                    tmp.write(_read_bounded(extracted, max_binary_bytes, member_name))
                    tmp.close()
                    os.chmod(tmp_path, 0o755)
                    check_binary_for_host(tmp_path, target=target, require_native=True)
                    os.replace(tmp_path, out_path)
                finally:
                    tmp_path.unlink(missing_ok=True)

    return {
        "binary": out_path,
        "version": version,
        "target": target,
        "archive": archive_name,
        "sha256": actual,
        "source": source,
    }
