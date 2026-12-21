"""Writes the test PKI for gen/record.sh into the directory given: a P-256 root, an ECDSA
P-256 leaf and an RSA-2048 leaf for tls.test (and 127.0.0.1), valid 2026-01-01 to
2036-01-01, as PEM files. Keys are fresh at each run; the recorded transcript in
src/tests/vectors.rs is the record."""
import datetime, ipaddress, os, sys
from cryptography import x509
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

out = sys.argv[1]
UTC = datetime.timezone.utc
NB, NA = datetime.datetime(2026, 1, 1, tzinfo=UTC), datetime.datetime(2036, 1, 1, tzinfo=UTC)

def name(cn):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])

def ku(ca):
    return x509.KeyUsage(digital_signature=not ca, content_commitment=False, key_encipherment=False,
                         data_encipherment=False, key_agreement=False, key_cert_sign=ca, crl_sign=ca,
                         encipher_only=False, decipher_only=False)

def write(path, data):
    with open(os.path.join(out, path), 'wb') as f:
        f.write(data)

root_key = ec.generate_private_key(ec.SECP256R1())
root = (x509.CertificateBuilder().subject_name(name('TLS Test Root')).issuer_name(name('TLS Test Root'))
        .public_key(root_key.public_key()).serial_number(1).not_valid_before(NB).not_valid_after(NA)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(ku(True), critical=True).sign(root_key, hashes.SHA256()))
write('root.pem', root.public_bytes(serialization.Encoding.PEM))

for label, key in (('ecdsa', ec.generate_private_key(ec.SECP256R1())),
                   ('rsa', rsa.generate_private_key(public_exponent=65537, key_size=2048))):
    leaf = (x509.CertificateBuilder().subject_name(name('tls.test')).issuer_name(name('TLS Test Root'))
            .public_key(key.public_key()).serial_number(2 if label == 'ecdsa' else 3)
            .not_valid_before(NB).not_valid_after(NA)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(ku(False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName('tls.test'),
                           x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]), critical=False)
            .sign(root_key, hashes.SHA256()))
    write(label + '.pem', leaf.public_bytes(serialization.Encoding.PEM))
    write(label + '.key', key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                            serialization.NoEncryption()))
