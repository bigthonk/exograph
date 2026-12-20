# Signatures made with Python's cryptography (OpenSSL); keys are fresh at each run.
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature, encode_dss_signature
from cryptography.hazmat.primitives import hashes, serialization
import hashlib
CURVES = {'P256': ec.SECP256R1(), 'P384': ec.SECP384R1()}
HASHES = {'sha256': (hashes.SHA256(), hashlib.sha256), 'sha384': (hashes.SHA384(), hashlib.sha384), 'sha512': (hashes.SHA512(), hashlib.sha512)}
def pub_hex(k):
    return k.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint).hex()
print('// (curve, public key, digest, DER signature): all valid.')
print('pub const VALID: &[(&str, &str, &str, &str)] = &[')
keys = {}
for cname, curve in CURVES.items():
    k = ec.generate_private_key(curve); keys[cname] = k
    for hname, (h, hl) in HASHES.items():
        for i in range(2):
            msg = ('%s %s %d' % (cname, hname, i)).encode()
            sig = k.sign(msg, ec.ECDSA(h))
            print('    ("%s", "%s", "%s", "%s"),' % (cname, pub_hex(k), hl(msg).hexdigest(), sig.hex()))
print('];')
# Multiples of G: k, affine x, y.
print('// (curve, k, x, y) of k x G.')
print('pub const MULTIPLES: &[(&str, &str, &str, &str)] = &[')
for cname, curve in CURVES.items():
    n = {'P256': 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551, 'P384': 0xffffffffffffffffffffffffffffffffffffffffffffffffc7634d81f4372ddf581a0db248b0a77aecec196accc52973}[cname]
    size = 32 if cname == 'P256' else 48
    for kk in (1, 2, 3, 0xdeadbeef, n - 1):
        pk = ec.derive_private_key(kk, curve)
        nums = pk.public_key().public_numbers()
        print('    ("%s", "%x", "%s", "%s"),' % (cname, kk, format(nums.x, 'x').rjust(2*size, '0'), format(nums.y, 'x').rjust(2*size, '0')))
print('];')
# One P-256 signature as (r, s) for the range tests.
k = keys['P256']; msg = b'range'; sig = k.sign(msg, ec.ECDSA(hashes.SHA256()))
r, s = decode_dss_signature(sig)
print('pub const P256_KEY: &str = "%s";' % pub_hex(k))
print('pub const P256_DIGEST: &str = "%s";' % hashlib.sha256(msg).hexdigest())
print('pub const P256_R: &str = "%064x";' % r)
print('pub const P256_S: &str = "%064x";' % s)
