import random
random.seed(7)
def h(x, n=None):
    s = format(x, 'x')
    if len(s) % 2: s = '0' + s
    if n: s = s.rjust(2*n, '0')
    return s
mods = [3, 5, 0xffffffffffffffff, (1<<64)+1, (1<<127)-1, (1<<255)-19,
        0xffffffff00000001000000000000000000000000ffffffffffffffffffffffff]
for bits in (512, 1024, 2048, 4096, 8192):
    mods.append(random.getrandbits(bits) | (1 << (bits-1)) | 1)
print('// (modulus, a, b, a*b mod m, a+b mod m, a-b mod m, a^e mod m, e)')
print('pub type Case = (' + ' &\'static str,' * 8 + ');')
print('pub const CASES: &[Case] = &[')
for m in mods:
    nb = (m.bit_length()+7)//8
    a = random.randrange(m); b = random.randrange(m)
    e = random.getrandbits(min(m.bit_length(), 300)) | 1
    print('    ("%s", "%s", "%s", "%s", "%s", "%s", "%s", "%s"),' % (h(m), h(a), h(b), h(a*b % m, nb), h((a+b) % m, nb), h((a-b) % m, nb), h(pow(a, e, m), nb), h(e)))
print('];')
