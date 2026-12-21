//! Known answers: the FIPS 180-4 example messages (NIST's "SHA-512" and "SHA-384"
//! examples), and lengths around the padding boundary. Every expected digest was checked
//! against Python's `hashlib` (OpenSSL).

use super::*;

fn hex(bytes: &[u8]) -> String {
    const DIGITS: &[u8; 16] = b"0123456789abcdef";
    let mut out = String::with_capacity(bytes.len() * 2);
    for b in bytes {
        out.push(DIGITS[(b >> 4) as usize] as char);
        out.push(DIGITS[(b & 15) as usize] as char);
    }
    out
}

const M896: &[u8] = b"abcdefghbcdefghicdefghijdefghijkefghijklfghijklmghijklmnhijklmnoijklmnopjklmnopqklmnopqrlmnopqrsmnopqrstnopqrstu";

#[test]
fn sha512_fips_examples() {
    assert_eq!(
        hex(&sha512(b"")),
        "cf83e1357eefb8bdf1542850d66d8007d620e4050b5715dc83f4a921d36ce9ce47d0d13c5d85f2b0ff8318d2877eec2f63b931bd47417a81a538327af927da3e"
    );
    assert_eq!(
        hex(&sha512(b"abc")),
        "ddaf35a193617abacc417349ae20413112e6fa4e89a97ea20a9eeee64b55d39a2192992a274fc1a836ba3c23a3feebbd454d4423643ce80e2a9ac94fa54ca49f"
    );
    assert_eq!(
        hex(&sha512(M896)),
        "8e959b75dae313da8cf4f72814fc143f8f7779c6eb9f7fa17299aeadb6889018501d289e4900f7e4331b99dec4b5433ac7d329eeb6dd26545e96e55b874be909"
    );
}

#[test]
fn sha384_fips_examples() {
    assert_eq!(
        hex(&sha384(b"")),
        "38b060a751ac96384cd9327eb1b1e36a21fdb71114be07434c0cc7bf63f6e1da274edebfe76f65fbd51ad2f14898b95b"
    );
    assert_eq!(
        hex(&sha384(b"abc")),
        "cb00753f45a35e8bb5a03d699ac65007272c32ab0eded1631a8b605a43ff5bed8086072ba1e7cc2358baeca134c825a7"
    );
    assert_eq!(
        hex(&sha384(M896)),
        "09330c33f71147e83d192fc782cd1b4753111b173b3b05d22fa08086e3b0f712fcc7c71a557e2db966c3e9fa91746039"
    );
}

#[test]
fn one_million_a() {
    let mut h512 = Sha512::new();
    let mut h384 = Sha384::new();
    let chunk = [b'a'; 1000];
    let mut i = 0;
    while i < 1000 {
        h512.update(&chunk);
        h384.update(&chunk);
        i += 1;
    }
    assert_eq!(
        hex(&h512.finalize()),
        "e718483d0ce769644e2e42c7bc15b4638e1f98b13b2044285632a803afa973ebde0ff244877ea60a4cb0432ce577c31beb009c5c2c49aa2e4eadb217ad8cc09b"
    );
    assert_eq!(
        hex(&h384.finalize()),
        "9d0e1809716474cb086e834e310a4a1ced149e9c00f248527972cec5704c2a5b07b8b3dc38ecc4ebae97ddd87f3d8985"
    );
}

fn counting(n: usize) -> Vec<u8> {
    let mut v = Vec::with_capacity(n);
    let mut i = 0;
    while i < n {
        v.push((i % 251) as u8);
        i += 1;
    }
    v
}

/// Lengths where the padding fits, just fits, or needs another block (111 is the
/// longest message whose padding fits in one block; 112 needs two).
#[test]
fn lengths_around_the_padding_boundary() {
    let cases: [(usize, &str, &str); 9] = [
        (
            111,
            "a1a111449b198d9b1f538bad7f3fc1022b3a5b1a5e90a0bc860de8512746cbc31599e6c834de3a3235327af0b51ff57bf7acf1974a73014d9c3953812edc7c8d",
            "f5f9fe110d809d34029de262a01b208356caec6e054c7f926b2591f6c9780579d4b59f5578c6f531a84f158a33660cef",
        ),
        (
            112,
            "c5fbd731d19d2ae1180f001be72c2c1aaba1d7b094b3748880e24593b8e117a750e11c1bd867cc2f96dace8c8b74abd2d5c4f236be444e77d30d1916174070b9",
            "33ba080ec0ccb378e4e95fed3b26c23aa1a280476e007519ee47f60cd9c5c8a65d627259a9aa2fd33ca06d3c14ee5548",
        ),
        (
            127,
            "eab89674feaa34e27aebeeff3c0a4d70070bb872d5e9f186cf1dbbdee517b6e35724d629ff025a5b07185e911ada7e3c8acf830aa0e4f71777bd2d44f504f7f0",
            "d5fcfe2fcf6b3ef375ede37c8123d9b78065fecc1d55197e2f7721e6e9a93d0ba4d7fd15f9b96dea2744df24141ba2ef",
        ),
        (
            128,
            "1dffd5e3adb71d45d2245939665521ae001a317a03720a45732ba1900ca3b8351fc5c9b4ca513eba6f80bc7b1d1fdad4abd13491cb824d61b08d8c0e1561b3f7",
            "ca2385773319124534111a36d0581fc3f00815e907034b90cff9c3a861e126a741d5dfcff65a417b6d7296863ac0ec17",
        ),
        (
            129,
            "1d9da57fbbdab09afb3506ab2d223d06109d65c1c8ad197f50138f714bc4c3f2fe5787922639c680acad1c651f955990425954ce2cba0c5cc83f2667d878eb0f",
            "ef49ae5b9ad51433d00323528d81ea8d2e4d2b507dbd9f1cb84f952b66249a788b1c89fcdb77a0db9f1feb901d47fc73",
        ),
        (
            239,
            "cb4c7fd522756d5781ad3a4f590a1d862906b960e7720136cb3fb36b563caa1ea5689134291fa79c80ccc2b4092b41df32ebdcb36dbe79db483440228c1622a8",
            "2556cf077a788c49bb6d600f4a3cee635c4443832d169f761537afee2980742b9f34afbc87f598dd0aedc4a826ed6a73",
        ),
        (
            240,
            "6c48466c9f6c07e4ab762c696b7eeb35cfe236fca73683e5fab873ac3489b4d2eb3d7afcce7e8165dbbf37aded3b5b0c889c0b7e0f1790a8330d8677429d91a5",
            "d64769ad58f5a338669b935f3431e5bef31667d0a2437bff78f1e5275075f434fff675f9833ea04ac4e5c2e2c2c99b8c",
        ),
        (
            255,
            "e9746a5516961da1fdc8e6c59350cd147b7d80c120cc7ed621399faeb2462c28f34217a13009a8e6a721f538356db9a9b64d9a5412e0fd07d24cac1315d95548",
            "0ba9892ce126be582d86f75cd5e682092525cc6a232c5d8b83ce4b8b0eefd644a14cb58c7989108d90a16a99325e99b5",
        ),
        (
            256,
            "7ff1cd1e9773a4b7ba1f40e642db0d879bd5f6cc151a7d3401a0bc7778b8270c108b530fb195f2383f4cec8cf05778e6af4db56811673371674cec1524488f83",
            "2786ae11483c719dcb61b32652daf932d7c304f0d5d1e3904f6be6b44826d94de4fc922065558ad6aa10ae8b9eba005d",
        ),
    ];
    for (n, want512, want384) in cases {
        let msg = counting(n);
        assert_eq!(hex(&sha512(&msg)), want512, "SHA-512 of {n} bytes");
        assert_eq!(hex(&sha384(&msg)), want384, "SHA-384 of {n} bytes");
    }
}

/// Splitting the input at any point gives the one-shot digest.
#[test]
fn streaming_split_anywhere() {
    let msg = counting(300);
    let whole512 = sha512(&msg);
    let whole384 = sha384(&msg);
    let mut cut = 0;
    while cut <= msg.len() {
        let (a, b) = msg.split_at(cut);
        let mut h = Sha512::new();
        h.update(a);
        h.update(b);
        assert_eq!(h.finalize(), whole512, "SHA-512 split at {cut}");
        let mut h = Sha384::new();
        h.update(a);
        h.update(b);
        assert_eq!(h.finalize(), whole384, "SHA-384 split at {cut}");
        cut += 1;
    }
}

#[test]
fn a_clone_continues_independently() {
    let mut h = Sha512::new();
    h.update(b"ab");
    let mut fork = h.clone();
    h.update(b"c");
    fork.update(b"d");
    assert_eq!(h.finalize(), sha512(b"abc"));
    assert_eq!(fork.finalize(), sha512(b"abd"));
}
