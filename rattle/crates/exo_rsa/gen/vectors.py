# Seeded only in message choice; keys are fresh each run, so the output is committed.
from cryptography.hazmat.primitives.asymmetric import rsa, padding
from cryptography.hazmat.primitives import hashes
import random

def is_probable_prime(n, rounds=40):
    if n < 4:
        return n in (2, 3)
    for small in (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37):
        if n % small == 0:
            return n == small
    d, r = n - 1, 0
    while d % 2 == 0:
        d //= 2
        r += 1
    for _ in range(rounds):
        x = pow(random.randrange(2, n - 1), d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True

def prime(bits):
    while True:
        c = random.getrandbits(bits) | (1 << (bits - 1)) | (1 << (bits - 2)) | 1
        if is_probable_prime(c):
            return c

def key_of_exact_bits(bits, e=65537):
    """A key whose modulus has exactly `bits` bits (OpenSSL rounds sizes like 2049)."""
    while True:
        p, q = prime((bits + 1) // 2), prime(bits // 2)
        n = p * q
        phi = (p - 1) * (q - 1)
        if n.bit_length() != bits or phi % e == 0:
            continue
        d = pow(e, -1, phi)
        pub = rsa.RSAPublicNumbers(e, n)
        return rsa.RSAPrivateNumbers(p, q, d, d % (p - 1), d % (q - 1), pow(q, -1, p), pub).private_key()
H = {'Sha256': hashes.SHA256(), 'Sha384': hashes.SHA384(), 'Sha512': hashes.SHA512()}
print('// (bits, n, e, hash, scheme, message, signature): all valid signatures.')
print('pub const VALID: &[(usize, &str, &str, &str, &str, &str, &str)] = &[')
keys = {}
for bits in (2048, 2049, 3072, 4096):
    k = key_of_exact_bits(bits)
    keys[bits] = k
    n = k.public_key().public_numbers().n
    nh = format(n, 'x'); nh = ('0' if len(nh) % 2 else '') + nh
    for hname in ('Sha256', 'Sha384', 'Sha512'):
        for scheme in ('Pkcs1', 'Pss'):
            msg = ('%d %s %s' % (bits, hname, scheme)).encode()
            pad = padding.PKCS1v15() if scheme == 'Pkcs1' else padding.PSS(mgf=padding.MGF1(H[hname]), salt_length=H[hname].digest_size)
            sig = k.sign(msg, pad, H[hname])
            print('    (%d, "%s", "010001", "%s", "%s", "%s", "%s"),' % (bits, nh, hname, scheme, msg.hex(), sig.hex()))
print('];')
k = keys[2048]
n = k.public_key().public_numbers().n
nh = format(n, 'x')
msg = b'other salt lengths'
print('pub const N2048: &str = "%s";' % nh)
print('pub const PSS_SALT_0: (&str, &str) = ("%s", "%s");' % (msg.hex(), k.sign(msg, padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=0), hashes.SHA256()).hex()))
print('pub const PSS_SALT_20: (&str, &str) = ("%s", "%s");' % (msg.hex(), k.sign(msg, padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=20), hashes.SHA256()).hex()))
print('pub const PKCS1_SHA1: (&str, &str) = ("%s", "%s");' % (msg.hex(), k.sign(msg, padding.PKCS1v15(), hashes.SHA1()).hex()))
k3 = rsa.generate_private_key(public_exponent=3, key_size=2048)
n3 = format(k3.public_key().public_numbers().n, 'x')
print('pub const E3: (&str, &str, &str) = ("%s", "%s", "%s");' % (n3, msg.hex(), k3.sign(msg, padding.PKCS1v15(), hashes.SHA256()).hex()))
k1 = rsa.generate_private_key(public_exponent=65537, key_size=1024)
n1 = format(k1.public_key().public_numbers().n, 'x')
print('pub const N1024: (&str, &str, &str) = ("%s", "%s", "%s");' % (n1, msg.hex(), k1.sign(msg, padding.PKCS1v15(), hashes.SHA256()).hex()))
