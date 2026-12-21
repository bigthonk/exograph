"""Writes src/vectors.rs: certificates made with Python's cryptography, plus github.com's
real chain (public certificates, fetched with `openssl s_client -showcerts` on 2026-12-20)
and the USERTrust ECC root from the system store. Keys are fresh at each run, so the
generated file is the record. Run: python3 gen/vectors.py <gh-1.pem> <gh-2.pem> <gh-3.pem>
<usertrust-ecc.der> > src/tests/vectors.rs"""
import datetime, ipaddress, sys
from cryptography import x509
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID, ObjectIdentifier
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa, padding

DER = serialization.Encoding.DER
NB = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
NA = datetime.datetime(2036, 1, 1, tzinfo=datetime.timezone.utc)

def name(cn):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])

def builder(subject, issuer, key, serial=1):
    return (x509.CertificateBuilder().subject_name(name(subject)).issuer_name(name(issuer))
            .public_key(key.public_key()).serial_number(serial)
            .not_valid_before(NB).not_valid_after(NA))

def ca(b, path_len=None):
    return (b.add_extension(x509.BasicConstraints(ca=True, path_length=path_len), critical=True)
             .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                            data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=True,
                            encipher_only=False, decipher_only=False), critical=True))

def leaf(b, sans):
    return (b.add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
             .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                            data_encipherment=False, key_agreement=False, key_cert_sign=False, crl_sign=False,
                            encipher_only=False, decipher_only=False), critical=True)
             .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
             .add_extension(x509.SubjectAlternativeName(sans), critical=False))

root_key = ec.generate_private_key(ec.SECP384R1())
root = ca(builder('Test Root P-384', 'Test Root P-384', root_key)).sign(root_key, hashes.SHA384())
inter_key = ec.generate_private_key(ec.SECP256R1())
inter = ca(builder('Test CA P-256', 'Test Root P-384', inter_key, 2), path_len=0).sign(root_key, hashes.SHA384())
leaf_key = ec.generate_private_key(ec.SECP256R1())
sans = [x509.DNSName('example.test'), x509.DNSName('*.wild.example.test'),
        x509.IPAddress(ipaddress.ip_address('192.0.2.1')), x509.IPAddress(ipaddress.ip_address('2001:db8::1')),
        x509.RFC822Name('someone@example.test')]
leaf_cert = leaf(builder('example.test', 'Test CA P-256', leaf_key, 3), sans).sign(inter_key, hashes.SHA256())

rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
rsa_root = ca(builder('Test Root RSA', 'Test Root RSA', rsa_key, 4)).sign(rsa_key, hashes.SHA256())
pss_leaf = leaf(builder('pss.test', 'Test Root RSA', leaf_key, 5), [x509.DNSName('pss.test')]).sign(
    rsa_key, hashes.SHA256(), rsa_padding=padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32))
pss_leaf_512 = leaf(builder('pss512.test', 'Test Root RSA', leaf_key, 6), [x509.DNSName('pss512.test')]).sign(
    rsa_key, hashes.SHA512(), rsa_padding=padding.PSS(mgf=padding.MGF1(hashes.SHA512()), salt_length=64))
pss_leaf_salt20 = leaf(builder('pss20.test', 'Test Root RSA', leaf_key, 7), [x509.DNSName('pss20.test')]).sign(
    rsa_key, hashes.SHA256(), rsa_padding=padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=20))
rsa_leaf_384 = leaf(builder('rsa384.test', 'Test Root RSA', leaf_key, 9), [x509.DNSName('rsa384.test')]).sign(rsa_key, hashes.SHA384())
critical_leaf = (leaf(builder('critical.test', 'Test CA P-256', leaf_key, 10), [x509.DNSName('critical.test')])
                 .add_extension(x509.UnrecognizedExtension(ObjectIdentifier('1.3.6.1.4.1.55555.1'), b'\x05\x00'), critical=True)
                 .sign(inter_key, hashes.SHA256()))
noncritical_leaf = (leaf(builder('noncritical.test', 'Test CA P-256', leaf_key, 11), [x509.DNSName('noncritical.test')])
                    .add_extension(x509.UnrecognizedExtension(ObjectIdentifier('1.3.6.1.4.1.55555.1'), b'\x05\x00'), critical=False)
                    .sign(inter_key, hashes.SHA256()))
v1_key = ec.generate_private_key(ec.SECP256R1())
v1 = (x509.CertificateBuilder().subject_name(name('v1')).issuer_name(name('v1')).public_key(v1_key.public_key())
      .serial_number(12).not_valid_before(NB).not_valid_after(NA))
# cryptography always writes v3; a v1 certificate is made by hand below.

# --- small DER helpers for hand-made variants -------------------------------------
def tlv(tag, body):
    n = len(body)
    if n < 0x80:
        head = bytes([tag, n])
    elif n < 0x100:
        head = bytes([tag, 0x81, n])
    else:
        head = bytes([tag, 0x82, n >> 8, n & 0xff])
    return head + body

def parse_tlv(b, at=0):
    tag = b[at]; l = b[at + 1]; p = at + 2
    if l & 0x80:
        k = l & 0x7f; l = int.from_bytes(b[p:p + k], 'big'); p += k
    return tag, b[p:p + l], p + l

def children(b):
    out = []; at = 0
    while at < len(b):
        tag, body, end = parse_tlv(b, at); out.append(b[at:end]); at = end
    return out

def rebuild(cert_der, tbs_fn=None, alg_fn=None):
    _, body, _ = parse_tlv(cert_der)
    tbs, alg, sig = children(body)
    if tbs_fn: tbs = tbs_fn(tbs)
    if alg_fn: alg = alg_fn(alg)
    return tlv(0x30, tbs + alg + sig)

def dup_ext(tbs):
    _, body, _ = parse_tlv(tbs)
    parts = children(body)
    ext_wrapper = parts[-1]
    _, ext_seq, _ = parse_tlv(ext_wrapper)
    _, ext_list, _ = parse_tlv(ext_seq)
    exts = children(ext_list)
    new_list = tlv(0x30, b''.join(exts) + exts[0])
    return tlv(0x30, b''.join(parts[:-1]) + tlv(0xa3, new_list))

def mismatch_inner_alg(tbs):
    # The TBS's own AlgorithmIdentifier changed to ecdsa-with-SHA384.
    _, body, _ = parse_tlv(tbs)
    parts = children(body)
    parts[2] = bytes.fromhex('300a06082a8648ce3d040303')
    return tlv(0x30, b''.join(parts))

def padded_serial(tbs):
    # The serial INTEGER 3 written with a needless leading zero byte.
    _, body, _ = parse_tlv(tbs)
    parts = children(body)
    assert parts[1] == bytes.fromhex('020103')
    parts[1] = bytes.fromhex('02020003')
    return tlv(0x30, b''.join(parts))

def v1_cert(c):
    # Drop [0] version and [3] extensions from the TBS.
    def f(tbs):
        _, body, _ = parse_tlv(tbs)
        parts = [p for p in children(body) if p[0] not in (0xa0, 0xa3)]
        return tlv(0x30, b''.join(parts))
    return rebuild(c, f)

leaf_der = leaf_cert.public_bytes(DER)

def sha1_cert():
    # cryptography will not sign certificates with SHA-1, so the TBS of a SHA-256 one is
    # given the sha1WithRSAEncryption identifier and signed again with the raw key.
    sha1_alg = bytes.fromhex('300d06092a864886f70d0101050500')
    base = leaf(builder('sha1.test', 'Test Root RSA', leaf_key, 8), [x509.DNSName('sha1.test')]).sign(rsa_key, hashes.SHA256())
    _, body, _ = parse_tlv(base.public_bytes(DER))
    tbs = children(body)[0]
    _, tbody, _ = parse_tlv(tbs)
    parts = children(tbody)
    parts[2] = sha1_alg
    tbs = tlv(0x30, b''.join(parts))
    sig = rsa_key.sign(tbs, padding.PKCS1v15(), hashes.SHA1())
    return tlv(0x30, tbs + sha1_alg + tlv(0x03, b'\x00' + sig))
variants = {
    'DUPLICATE_EXTENSION': rebuild(leaf_der, dup_ext),
    'INNER_ALG_MISMATCH': rebuild(leaf_der, mismatch_inner_alg),
    'V1': v1_cert(root.public_bytes(DER)),
    'PADDED_SERIAL': rebuild(leaf_der, padded_serial),
    'TRAILING_BYTE': leaf_der + b'\x00',
    'TRUNCATED': leaf_der[:-1],
}

def pem_der(path):
    return x509.load_pem_x509_certificate(open(path, 'rb').read()).public_bytes(DER)

def rs(name, der, doc):
    print('/// %s' % doc)
    print('pub const %s: &str = "%s";' % (name, der.hex()))

print('//! Made by `gen/vectors.py` (see its docstring). Hex of DER certificates.')
print()
rs('ROOT_P384', root.public_bytes(DER), 'Self-signed P-384 root, ecdsa-with-SHA384, CA, keyCertSign.')
rs('CA_P256', inter.public_bytes(DER), 'P-256 CA signed by ROOT_P384 (ecdsa-with-SHA384), pathLen 0.')
rs('LEAF', leaf_der, 'Leaf signed by CA_P256: SANs example.test, *.wild.example.test, 192.0.2.1, 2001:db8::1, an email.')
rs('ROOT_RSA', rsa_root.public_bytes(DER), 'Self-signed RSA-2048 root, sha256WithRSAEncryption.')
rs('LEAF_PSS256', pss_leaf.public_bytes(DER), 'Leaf signed by ROOT_RSA with RSA-PSS, SHA-256, salt 32.')
rs('LEAF_PSS512', pss_leaf_512.public_bytes(DER), 'Leaf signed by ROOT_RSA with RSA-PSS, SHA-512, salt 64.')
rs('LEAF_PSS_SALT20', pss_leaf_salt20.public_bytes(DER), 'Leaf signed by ROOT_RSA with RSA-PSS, SHA-256, salt 20 (unsupported).')
rs('LEAF_SHA1', sha1_cert(), 'Leaf signed by ROOT_RSA with sha1WithRSAEncryption (unsupported).')
rs('LEAF_RSA384', rsa_leaf_384.public_bytes(DER), 'Leaf signed by ROOT_RSA with sha384WithRSAEncryption.')
rs('LEAF_UNKNOWN_CRITICAL', critical_leaf.public_bytes(DER), 'Leaf with an unknown critical extension.')
rs('LEAF_UNKNOWN_NONCRITICAL', noncritical_leaf.public_bytes(DER), 'Leaf with the same extension, not critical.')
for k, v in variants.items():
    rs(k, v, 'Hand-made variant: %s.' % k.lower().replace('_', ' '))
rs('GITHUB_LEAF', pem_der(sys.argv[1]), 'github.com, as served on 2026-12-20.')
rs('GITHUB_CA', pem_der(sys.argv[2]), 'Sectigo Public Server Authentication CA DV E36.')
rs('GITHUB_ROOT_E46', pem_der(sys.argv[3]), 'Sectigo Public Server Authentication Root E46, cross-signed by USERTrust ECC.')
rs('USERTRUST_ECC', open(sys.argv[4], 'rb').read(), 'USERTrust ECC Certification Authority, from the system store.')
