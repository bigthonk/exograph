"""What a public text may not hold. Every finding is a line number and the name of a rule.

The matched text is never returned, so a caller cannot print it by accident.
"""

import html
import ipaddress
import re
import unicodedata
import urllib.parse


class Policy:
    """What the manifest allows, and the operator's own list of private words."""

    def __init__(self, identities=None, hosts=(), known_tokens=(), private_terms=()):
        self.identities = {ref.lower() for ref in identities or {}}
        self.names = {name for names in (identities or {}).values() for name in names}
        self.hosts = set(hosts)
        self.known_tokens = tuple(known_tokens)
        self.private_terms = [(line, fold(term)) for line, term in private_terms]


def fold(text):
    return unicodedata.normalize("NFKC", text).casefold()


# --- reading through escapes ------------------------------------------------------------

ESCAPES = 5
JS_ESCAPE = re.compile(r"\\(?:u\{([0-9A-Fa-f]{1,6})\}|u([0-9A-Fa-f]{4})|x([0-9A-Fa-f]{2})|(/))")


def unescape_js(text):
    def one(match):
        if match[4]:
            return "/"
        code = int(match[1] or match[2] or match[3], 16)
        return chr(code) if code < 0x110000 and not 0xD800 <= code < 0xE000 else "\ufffd"

    return JS_ESCAPE.sub(one, text)


# Joiners and the soft hyphen are ordinary typography. They are taken out before matching.
SOFT = dict.fromkeys((0x00AD, 0x200C, 0x200D))


def plain(text):
    return unicodedata.normalize("NFKC", text.translate(SOFT))


def views(text):
    """The text as written and after each layer of escapes; None after ESCAPES layers."""
    found = [text]
    for _ in range(ESCAPES):
        before = text
        for decode in (html.unescape, unescape_js, urllib.parse.unquote, plain):
            text = decode(text)
            if text != found[-1]:
                found.append(text)
        if text == before:
            return found
    return None


# --- hosts ------------------------------------------------------------------------------

DOCUMENTATION = [ipaddress.ip_network(net) for net in
                 ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32")]
EXAMPLE_HOST = re.compile(r"(?:.+\.)?(?:example\.(?:com|net|org)|example|test|invalid)")
PRIVATE_SUFFIX = (r"(?:local|lan|internal|intranet|corp|localdomain|localhost|home\.arpa|ts\.net|"
                  r"amazonaws\.com|ngrok(?:-free)?\.(?:io|app|dev)|trycloudflare\.com)")
PRIVATE_HOST = re.compile(
    rf"(?i)(?<![\w.-])(?:[a-z0-9_-]{{1,63}}\.){{1,9}}{PRIVATE_SUFFIX}(?![\w-])"
    r"|\bip-\d{1,3}-\d{1,3}-\d{1,3}-\d{1,3}\b"
    r"|\blocalhost:\d")
PUBLIC_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}")
BARE_HOST = re.compile(r"(?i)(?<![\w@/.-])((?:[a-z0-9-]{1,63}\.){1,9}(?:com|org|net|io|ai|dev|cloud|app|co|uk|de|fr|eu|nl|ch|jp|info|xyz|tech))"
    r"(?![\w-])(/[^\s\"'<>?]*)?")
SHELL_PROMPT = re.compile(r"[\w-]@[\w.-]{1,80}(?::[~/]| ~ )|\[[\w-]+@[\w.-]+ [^\]]+\][$#%]")
IPV4 = re.compile(r"(?<![\w.])(\d{1,3}(?:\.\d{1,3}){3})(?!\w|\.\d)")
IPV6 = re.compile(r"(?<![\w:.])([0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7})(?![\w:])")


def public_host(entry):
    """Whether a manifest may allow this host: a full public name, no address, perhaps with a path."""
    host, _, path = entry.partition("/")
    return (bool(PUBLIC_HOST.fullmatch(host)) and not PRIVATE_HOST.search(host)
            and (path == "" and "/" not in entry or bool(re.fullmatch(r"[\w.-]+(?:/[\w.-]+)*", path))))


def host_allowed(host, path, policy):
    """An entry with a path allows that path and what is under it. The host alone names nothing private."""
    host = host.lower().rstrip(".")
    if EXAMPLE_HOST.fullmatch(host):
        return True
    for entry in policy.hosts:
        name, _, folder = entry.partition("/")
        rest = path.lstrip("/")
        if host == name and (not folder or not rest or ".." not in rest and re.match(
                rf"{re.escape(folder)}(?![\w.-])", rest)):
            return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(address in net for net in DOCUMENTATION if net.version == address.version)


def private_address(text):
    for match in IPV4.finditer(text):
        numbers = [int(part) for part in match[1].split(".")]
        if max(numbers) < 256:
            address = ipaddress.ip_address(".".join(map(str, numbers)))
            if not any(address in net for net in DOCUMENTATION if net.version == 4):
                return True
    for match in IPV6.finditer(text):
        try:
            address = ipaddress.ip_address(match[1])
        except ValueError:
            continue
        if not address.is_unspecified and address not in DOCUMENTATION[3]:
            return True
    return False


# --- addresses --------------------------------------------------------------------------

URL = re.compile(r"(?i)(?<![a-z0-9+.-])([a-z][a-z0-9+.-]*)://([^\s\"'<>`\\)\]}]*)")
NO_SCHEME = re.compile(r"(?i)(?<![:/\w])//((?:[a-z0-9-]{1,63}\.){1,9}[a-z]{2,63})(/[^\s\"'<>?]*)?(?=[:\"'\s)?#]|$)")
NAMESPACES = {"http://www.w3.org/2000/svg", "http://www.w3.org/1999/xlink", "http://www.w3.org/1999/xhtml"}
TOKEN_PARAMETER = re.compile(
    r"(?i)[?&#;]([\w.-]*(?:token|key|secret|sig|signature|passw(?:or)?d|auth|credential|session|"
    r"jwt|ticket|invite|access)[\w.-]*|code|sid|pw|pwd)=[^\s&\"'<>]"
    r"|[?&#;][\w.-]+=(?=[\w.~%+/-]*\d)(?=[\w.~%+/-]*[A-Za-z])[\w.~%+/-]{8,}")


def address_rules(text, policy):
    for match in URL.finditer(text):
        if match[0] in NAMESPACES:
            continue
        scheme = match[1].lower()
        if scheme == "file":
            yield "local path"
            continue
        if scheme not in ("http", "https", "code"):
            yield "address with a scheme that is not http, https or code"
        try:
            parts = urllib.parse.urlsplit(f"https://{match[2]}")
            host, path = parts.hostname or "", parts.path + ("#" + parts.fragment if parts.fragment else "")
            if parts.username is not None:
                yield "address with a credential"
        except ValueError:
            host = path = ""
        if not host_allowed(host, path, policy):
            yield "host that the manifest does not list"
    for match in NO_SCHEME.finditer(text):
        if not host_allowed(match[1], match[2] or "", policy):
            yield "host that the manifest does not list"
    for match in BARE_HOST.finditer(text):
        if not host_allowed(match[1], match[2] or "", policy):
            yield "host that the manifest does not list"
    if TOKEN_PARAMETER.search(text):
        yield "address with a token"


# --- secrets ----------------------------------------------------------------------------

SECRET = re.compile(
    r"\bsk-[A-Za-z0-9_-]{16,}|\bgh[pousr]_[A-Za-z0-9]{16,}|\bgithub_pat_\w{16,}|\bglpat-[\w-]{16,}"
    r"|\bx(?:ox[a-z]|app)-[\w-]{10,}|\bA[KS]IA[A-Z0-9]{16}\b|\bAIza[\w-]{30,}|\bya29\.[\w-]{10,}"
    r"|\bnpm_\w{20,}|\bhf_\w{20,}|\b[sr]k_(?:live|test)_\w{10,}|\bexg(?:ui)?_[A-Za-z0-9]{8,}"
    r"|\beyJ[\w-]{8,}\.[\w-]{8,}|-----BEGIN[ A-Z0-9]*PRIVATE KEY|\bSG\.[\w-]{10,}\.[\w-]{8,}|\b(?:dop_v1|shpat|shpss)_\w{10,}"
    r"|\bAGE-SECRET-KEY-|\barn:aws[\w-]*:")
SECRET_NAME = (r"(?:password|passwd|passphrase|secret|token|api[_-]?key|(?:access|account|private)[_-]?key|"
               r"credentials?|authorization|cookie|session[_-]?id)")
ASSIGNED = re.compile(
    "(?i)" + SECRET_NAME + r"[\"']?\s*[:=]\s*[\"'][^\"']{4,}[\"']"
    "|" + SECRET_NAME + r"=[^\s\"'<>,;&(.$]{6,}(?![\w(.])"
    "|" + SECRET_NAME + r"[\"']?\s*[:=]\s*(?:(?:bearer|basic)\s+)?(?=[^\s\"'<>,;(]*\d)[^\s\"'<>,;(]{6,}")
BEARER = re.compile(r"(?i)\b(?:bearer|basic)\s+(?=[\w.~+/=-]*\d)[\w.~+/=-]{8,}")
# Words of a base62 token, of a token for addresses, and of plain base64, which has slashes.
RUNS = [re.compile(form) for form in (r"[A-Za-z0-9]{20,}", r"[A-Za-z0-9_-]{24,}", r"[A-Za-z0-9+/]{40,}={0,2}")]
UUID = re.compile(r"(?i)(?<![0-9a-f])[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}(?![0-9a-f])")


def changes(run, kind):
    kinds = [kind(char) for char in run if char.isalnum()]
    return sum(a != b for a, b in zip(kinds, kinds[1:]))


def looks_random(run):
    """Words, dates and names in a row change little between letters, cases and digits."""
    digits = sum(char.isdigit() for char in run)
    letters = sum(char.isalpha() for char in run)
    if run.isalnum():
        if re.fullmatch(r"(?i)[0-9a-f]{32,}", run) and digits and letters:
            return True
        if digits >= 3 and changes(run, str.isdigit) >= 4:
            return True
    case = changes(run, lambda char: 0 if char.isdigit() else 1 if char.isupper() else 2)
    return case >= (0.4 if digits else 0.5) * (digits + letters) and case >= 8


def random_token(text, policy):
    for known in policy.known_tokens:
        text = text.replace(known, " ")
    return bool(UUID.search(text)) or any(looks_random(run) for form in RUNS for run in form.findall(text))


# --- paths, people ----------------------------------------------------------------------

LOCAL_PATH = re.compile(
    r"(?<![\w.])/(?:home|Users|root|var|tmp|private|etc|opt|mnt|Volumes|srv|usr|proc|run|workspaces?)"
    r"/[^\s\"'<>]"
    r"|(?<![\w/~])~(?:[A-Za-z_][\w.-]*)?/[\w.]"
    r"|/(?:nix/store|github/workspace)\b|(?i:\bfile:/)"
    r"|\$\{?HOME\b|%(?:USERPROFILE|HOMEPATH|APPDATA|LOCALAPPDATA)%"
    r"|(?<![A-Za-z0-9])[A-Za-z]:(?:\\{1,2}|/(?!/))[\w.]"
    r"|(?<![\w\\])\\{2,4}[\w.-]+\\{1,2}[\w$.-]")
EMAIL = re.compile(r"[\w+-]@((?:[\w-]{1,63}\.){1,9}[A-Za-z]{2,63})(?![\w-])")
KINDS = ("person", "agent", "team")
IDENTITY = re.compile(r"(?i)(?<![\w-])(person|agent|team)[:/]([a-z0-9][a-z0-9_-]*)")
HANDLE = re.compile(r"(?<![\w@/.])@([A-Za-z][\w-]+)")
INLINE_DATA = re.compile(r"(?i)\bdata:(?:[\w.+-]+/[\w.+-]+)?[;,]")
# The commands of a drawing are digits and a few letters. Taken out, they look like no address.
DRAWING = re.compile(r"\b(?:d|points)=\"[MmLlHhVvCcSsQqTtAaZz0-9eE+.,\s-]*\"")


def rules(text, policy, kind):
    """The names of the rules that one view of a text breaks."""
    if any(unicodedata.category(char) == "Cf" and ord(char) not in SOFT for char in text):
        yield "invisible character"
    if SECRET.search(text) or ASSIGNED.search(text) or BEARER.search(text):
        yield "secret"
    if random_token(text, policy):
        yield "random-looking value"
    if LOCAL_PATH.search(text):
        yield "local path"
    yield from address_rules(text, policy)
    if PRIVATE_HOST.search(text) or SHELL_PROMPT.search(text):
        yield "private host name"
    if private_address(text):
        yield "network address"
    if any(not EXAMPLE_HOST.fullmatch(match[1].lower()) for match in EMAIL.finditer(text)):
        yield "email address"
    if INLINE_DATA.search(text):
        yield "inline data, which is not checked"
    if kind != "css":
        for match in IDENTITY.finditer(text):
            who = match[2].lower()
            if who not in KINDS and f"{match[1].lower()}:{who}" not in policy.identities:
                yield "identity that the manifest does not list"
    if kind in ("json", "vtt", "txt", "md"):
        if any(match[1] not in policy.names for match in HANDLE.finditer(text)):
            yield "identity that the manifest does not list"
    folded = fold(text)
    for number, term in policy.private_terms:
        if term in folded:
            yield f"private word (line {number} of your list)"


def check(text, policy, kind="txt"):
    """(line, rule) for everything wrong with a text, sorted, each once."""
    found = set()
    if kind in ("html", "svg"):
        text = DRAWING.sub(lambda match: "\n" * match[0].count("\n"), text)
    for number, line in enumerate(text.removeprefix("\ufeff").split("\n"), 1):
        if any(ord(char) < 32 and char not in "\t\r" or ord(char) == 127 for char in line):
            found.add((number, "control character"))
        layers = views(line)
        if layers is None:
            found.add((number, f"escaped more than {ESCAPES} times, which is not checked"))
            continue
        for view in layers:
            found.update((number, rule) for rule in rules(view, policy, kind))
    return sorted(found)


def clean_name(name, policy):
    """Whether a file name may be printed."""
    return name.isprintable() and not check(name, policy)
