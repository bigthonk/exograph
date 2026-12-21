"""Writes src/tests/rfc8448.rs from the text of RFC 8448 (https://www.rfc-editor.org/rfc/
rfc8448.txt), section 3, the simple 1-RTT handshake: each value is copied from the RFC
by its label, so none is typed by hand.
Run: python3 gen/rfc8448.py rfc8448.txt > src/tests/rfc8448.rs"""
import re, sys

text = open(sys.argv[1]).read()
section = text[text.index('3.  Simple 1-RTT Handshake\n\n   In this'):text.index('4.  Resumed 0-RTT Handshake\n\n')]
# Drop page breaks so that a value split across pages reads as one.
section = re.sub(r'\n+Thomson[^\n]*\n\x0c?\nRFC 8448[^\n]*\n+', '\n', section)

def value(after, label, start=0):
    """The hex octets following `label` in the first block after the line containing `after`."""
    at = section.index(after, start)
    at = section.index(label, at)
    rest = section[at + len(label):]
    octets = []
    for line in rest.split('\n'):
        words = line.split()
        if octets and (not words or not all(re.fullmatch(r'[0-9a-f]{2}', w) for w in words)):
            break
        octets.extend(w for w in words if re.fullmatch(r'[0-9a-f]{2}', w))
    return ''.join(octets)

items = [
    ('CLIENT_HELLO', value('construct a ClientHello', 'ClientHello (196 octets):')),
    ('SERVER_HELLO', value('construct a ServerHello', 'ServerHello (90 octets):')),
    ('ENCRYPTED_EXTENSIONS', value('construct an EncryptedExtensions', 'EncryptedExtensions (40 octets):')),
    ('CERTIFICATE', value('construct a Certificate handshake', 'Certificate (445 octets):')),
    ('CERTIFICATE_VERIFY', value('construct a CertificateVerify', 'CertificateVerify (136 octets):')),
    ('SERVER_FINISHED', value('{server}  construct a Finished', 'Finished (36 octets):')),
    ('CLIENT_PRIVATE', value('{client}  create an ephemeral x25519', 'private key (32 octets):')),
    ('SERVER_PUBLIC', value('{server}  create an ephemeral x25519', 'public key (32 octets):')),
    ('SHARED', value('extract secret "handshake"', 'IKM (32 octets):')),
    ('C_HS_TRAFFIC', value('derive secret "tls13 c hs traffic"', 'expanded (32 octets):')),
    ('S_HS_TRAFFIC', value('derive secret "tls13 s hs traffic"', 'expanded (32 octets):')),
    ('S_HS_KEY_16', value('derive write traffic keys for handshake data', 'key expanded (16 octets):')),
    ('S_HS_IV', value('derive write traffic keys for handshake data', 'iv expanded (12 octets):')),
    ('C_AP_TRAFFIC', value('{server}  derive secret "tls13 c ap traffic"', 'expanded (32 octets):')),
    ('S_AP_TRAFFIC', value('{server}  derive secret "tls13 s ap traffic"', 'expanded (32 octets):')),
]
lengths = {'CLIENT_HELLO': 196, 'SERVER_HELLO': 90, 'ENCRYPTED_EXTENSIONS': 40, 'CERTIFICATE': 445,
           'CERTIFICATE_VERIFY': 136, 'SERVER_FINISHED': 36, 'S_HS_KEY_16': 16, 'S_HS_IV': 12}
print('//! RFC 8448, section 3 (simple 1-RTT handshake), copied by `gen/rfc8448.py`. Hex.')
print()
for name, hexs in items:
    assert len(hexs) // 2 == lengths.get(name, 32), (name, len(hexs) // 2)
    print('pub const %s: &str = "%s";' % (name, hexs))
