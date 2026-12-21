"""Writes src/tests/vectors.rs: certificate chains made with Python's cryptography for the
path-building tests. Keys are fresh at each run, so the generated file is the record.
Validity: 2026-01-01 to 2036-01-01 unless a name says otherwise; the tests check at
2030-01-01. It also embeds github.com's chain as served on 2026-12-20 (public
certificates, from `openssl s_client -showcerts`) and the two store roots it reaches.
Run: python3 gen/vectors.py gh-1.pem gh-2.pem gh-3.pem usertrust-ecc.der \
         sectigo-e46-self.der > src/tests/vectors.rs"""
import datetime, ipaddress, sys
from cryptography import x509
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

DER = serialization.Encoding.DER
UTC = datetime.timezone.utc
NB, NA = datetime.datetime(2026, 1, 1, tzinfo=UTC), datetime.datetime(2036, 1, 1, tzinfo=UTC)
PAST = (datetime.datetime(2020, 1, 1, tzinfo=UTC), datetime.datetime(2021, 1, 1, tzinfo=UTC))
FUTURE = (datetime.datetime(2040, 1, 1, tzinfo=UTC), datetime.datetime(2041, 1, 1, tzinfo=UTC))
serial = [100]

def key():
    return ec.generate_private_key(ec.SECP256R1())

def name(cn):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])

def ku(sign_certs, digital):
    return x509.KeyUsage(digital_signature=digital, content_commitment=False, key_encipherment=False,
                         data_encipherment=False, key_agreement=False, key_cert_sign=sign_certs,
                         crl_sign=sign_certs, encipher_only=False, decipher_only=False)

def cert(subject, subject_key, issuer, issuer_key, ca=None, path_len=None, key_usage=None, eku=None,
         sans=None, name_constraints=False, when=(NB, NA), hash_=hashes.SHA256):
    serial[0] += 1
    b = (x509.CertificateBuilder().subject_name(name(subject)).issuer_name(name(issuer))
         .public_key(subject_key.public_key()).serial_number(serial[0])
         .not_valid_before(when[0]).not_valid_after(when[1]))
    if ca is not None:
        b = b.add_extension(x509.BasicConstraints(ca=ca, path_length=path_len if ca else None), critical=True)
    if key_usage is not None:
        b = b.add_extension(key_usage, critical=True)
    if eku is not None:
        b = b.add_extension(x509.ExtendedKeyUsage(eku), critical=False)
    if sans is not None:
        b = b.add_extension(x509.SubjectAlternativeName(sans), critical=False)
    if name_constraints:
        b = b.add_extension(x509.NameConstraints(permitted_subtrees=[x509.DNSName('host.test')],
                                                 excluded_subtrees=None), critical=True)
    return b.sign(issuer_key, hash_()).public_bytes(DER)

def ca_cert(subject, subject_key, issuer, issuer_key, **kw):
    kw.setdefault('ca', True)
    kw.setdefault('key_usage', ku(True, False))
    return cert(subject, subject_key, issuer, issuer_key, **kw)

SANS = [x509.DNSName('host.test'), x509.DNSName('*.wild.test'),
        x509.IPAddress(ipaddress.ip_address('192.0.2.7')), x509.IPAddress(ipaddress.ip_address('2001:db8::7'))]
SERVER = [ExtendedKeyUsageOID.SERVER_AUTH]

def leaf(issuer, issuer_key, subject='host.test', **kw):
    kw.setdefault('ca', False)
    kw.setdefault('key_usage', ku(False, True))
    kw.setdefault('eku', SERVER)
    kw.setdefault('sans', SANS)
    return cert(subject, key(), issuer, issuer_key, **kw)

out = {}
root_key = ec.generate_private_key(ec.SECP384R1())
out['ROOT'] = ca_cert('Trust Root', root_key, 'Trust Root', root_key, hash_=hashes.SHA384)
ca_key = key()
out['CA'] = ca_cert('Trust CA', ca_key, 'Trust Root', root_key, hash_=hashes.SHA384)
out['LEAF'] = leaf('Trust CA', ca_key)
out['LEAF_EXPIRED'] = leaf('Trust CA', ca_key, when=PAST)
out['LEAF_FUTURE'] = leaf('Trust CA', ca_key, when=FUTURE)
out['LEAF_IS_CA'] = leaf('Trust CA', ca_key, ca=True, key_usage=ku(True, True))
out['LEAF_CLIENT_ONLY'] = leaf('Trust CA', ca_key, eku=[ExtendedKeyUsageOID.CLIENT_AUTH])
out['LEAF_ANY_PURPOSE'] = leaf('Trust CA', ca_key, eku=[x509.ExtendedKeyUsageOID.ANY_EXTENDED_KEY_USAGE])
out['LEAF_NO_DIGITAL_SIGNATURE'] = leaf('Trust CA', ca_key, key_usage=x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=True,
                                                      data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                                      crl_sign=False, encipher_only=False, decipher_only=False))
out['LEAF_NO_SAN'] = leaf('Trust CA', ca_key, sans=None)
out['LEAF_NAME_CONSTRAINTS'] = leaf('Trust CA', ca_key, name_constraints=True)
out['LEAF_BARE'] = leaf('Trust CA', ca_key, ca=None, key_usage=None, eku=None)
# Issued under the CA's name by another key.
out['LEAF_WRONG_KEY'] = leaf('Trust CA', key())
# A leaf straight under the root.
out['LEAF_UNDER_ROOT'] = leaf('Trust Root', root_key)

def under(label, subject, **kw):
    k = key()
    out['CA_' + label] = ca_cert(subject, k, 'Trust Root', root_key, **kw)
    out['LEAF_UNDER_' + label] = leaf(subject, k)

under('NOT_CA', 'Not CA', ca=False, key_usage=ku(True, False))
under('NO_BASIC_CONSTRAINTS', 'No BC', ca=None)
under('NO_CERT_SIGN', 'No CertSign', key_usage=ku(False, True))
under('CLIENT_ONLY', 'Client CA', eku=[ExtendedKeyUsageOID.CLIENT_AUTH])
under('SERVER_EKU', 'Server CA', eku=SERVER)
under('NAME_CONSTRAINTS', 'NC CA', name_constraints=True)
# A root with nameConstraints (permitting host.test), and a leaf for host.test under it:
# not trusted, since constraints are not processed.
nck = key()
out['ROOT_NAME_CONSTRAINTS'] = ca_cert('NC Root', nck, 'NC Root', nck, name_constraints=True)
out['LEAF_UNDER_ROOT_NAME_CONSTRAINTS'] = leaf('NC Root', nck)
# The CA again, with the same name and key, expired: a path must pass over it.
out['CA_EXPIRED'] = ca_cert('Trust CA', ca_key, 'Trust Root', root_key, when=PAST)

# pathLenConstraint: P0 (0) and P1 (1) each over one more CA, over a leaf.
for n in (0, 1):
    pk, qk = key(), key()
    out['CA_PATHLEN_%d' % n] = ca_cert('PathLen %d' % n, pk, 'Trust Root', root_key, path_len=n)
    out['CA_BELOW_PATHLEN_%d' % n] = ca_cert('Below %d' % n, qk, 'PathLen %d' % n, pk)
    out['LEAF_BELOW_PATHLEN_%d' % n] = leaf('Below %d' % n, qk)

# Depth: a line of seven CAs under the root, with a leaf under the sixth and the seventh.
prev, prev_key = 'Trust Root', root_key
for i in range(1, 8):
    k = key()
    out['DEPTH_%d' % i] = ca_cert('Depth %d' % i, k, prev, prev_key)
    prev, prev_key = 'Depth %d' % i, k
    if i >= 6:
        out['LEAF_DEPTH_%d' % i] = leaf(prev, prev_key)

# A loop: A and B issue each other, and nothing issues either from the root.
ak, bk = key(), key()
out['LOOP_A'] = ca_cert('Loop A', ak, 'Loop B', bk)
out['LOOP_B'] = ca_cert('Loop B', bk, 'Loop A', ak)
out['LEAF_UNDER_LOOP'] = leaf('Loop A', ak)

# Many dead ends that each verify: 5 CAs named "Fan 1" over 5 named "Fan 2" over 5 named
# "Fan 3", issued by a name no anchor has: 5 + 25 + 125 signature checks to exhaust.
fk = [key() for _ in range(4)]
for level in (1, 2, 3):
    issuer = 'Fan %d' % (level + 1) if level < 3 else 'Nowhere'
    for copy in range(5):
        out['FAN_%d_%d' % (level, copy)] = ca_cert('Fan %d' % level, fk[level - 1], issuer, fk[level])
out['LEAF_UNDER_FAN'] = leaf('Fan 1', fk[0])

# RSA: a 2048-bit root over a leaf, sha256WithRSAEncryption.
rk = rsa.generate_private_key(public_exponent=65537, key_size=2048)
out['RSA_ROOT'] = ca_cert('RSA Root', rk, 'RSA Root', rk)
out['LEAF_UNDER_RSA'] = leaf('RSA Root', rk)

pem = x509.load_der_x509_certificate(out['ROOT']).public_bytes(serialization.Encoding.PEM).decode()
rsa_pem = x509.load_der_x509_certificate(out['RSA_ROOT']).public_bytes(serialization.Encoding.PEM).decode()

def rs_str(s):
    return s.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n')

print('//! Made by `gen/vectors.py` (see its docstring). Hex of DER certificates, and PEM.')
print()
for k, v in out.items():
    print('pub const %s: &str = "%s";' % (k, v.hex()))
print('/// ROOT and RSA_ROOT as PEM.')
print('pub const ROOT_PEM: &str = "%s";' % rs_str(pem))
print('pub const RSA_ROOT_PEM: &str = "%s";' % rs_str(rsa_pem))

def pem_der(path):
    return x509.load_pem_x509_certificate(open(path, 'rb').read()).public_bytes(DER)

print('/// github.com, as served on 2026-12-20 (valid to 2027-01-27).')
print('pub const GITHUB_LEAF: &str = "%s";' % pem_der(sys.argv[1]).hex())
print('/// Sectigo Public Server Authentication CA DV E36.')
print('pub const GITHUB_CA: &str = "%s";' % pem_der(sys.argv[2]).hex())
print('/// Sectigo Public Server Authentication Root E46, cross-signed by USERTrust ECC.')
print('pub const GITHUB_E46_CROSS: &str = "%s";' % pem_der(sys.argv[3]).hex())
print('/// USERTrust ECC Certification Authority, from the system store.')
print('pub const USERTRUST_ECC: &str = "%s";' % open(sys.argv[4], 'rb').read().hex())
print('/// Sectigo Public Server Authentication Root E46, self-signed, from the system store.')
print('pub const SECTIGO_E46: &str = "%s";' % open(sys.argv[5], 'rb').read().hex())
