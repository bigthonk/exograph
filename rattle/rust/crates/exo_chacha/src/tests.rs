//! Known answers from RFC 8439 (sections 2.3.2, 2.4.2, 2.5.2, 2.6.2 and 2.8.2), and
//! Poly1305 cases chosen to exercise the carries and the final reduction. Every expected
//! value was also computed with Python's `cryptography` (OpenSSL).

use super::*;
use exo_hash::{hex_decode, hex_encode};

fn h(s: &str) -> Vec<u8> {
    match hex_decode(s) {
        Some(v) => v,
        None => panic!("bad hex in a test: {s}"),
    }
}

fn arr<const N: usize>(s: &str) -> [u8; N] {
    let v = h(s);
    let mut out = [0u8; N];
    assert_eq!(v.len(), N, "test constant of the wrong length");
    out.copy_from_slice(&v);
    out
}

fn counting_key() -> [u8; 32] {
    let mut k = [0u8; 32];
    for (i, b) in k.iter_mut().enumerate() {
        *b = i as u8;
    }
    k
}

const SUNSCREEN: &[u8] = b"Ladies and Gentlemen of the class of '99: If I could offer you only one tip for the future, sunscreen would be it.";

#[test]
fn rfc8439_2_3_2_block() {
    let out = block(&counting_key(), 1, &arr("000000090000004a00000000"));
    assert_eq!(
        hex_encode(&out),
        "10f1e7e4d13b5915500fdd1fa32071c4c7d1f4c733c068030422aa9ac3d46c4ed2826446079faa0914c2d705d98b02a2b5129cd1de164eb9cbd083e8a2503c4e"
    );
}

#[test]
fn rfc8439_2_4_2_encryption_and_back() {
    let nonce = arr("000000000000004a00000000");
    let mut data = SUNSCREEN.to_vec();
    assert_eq!(xor_in_place(&counting_key(), 1, &nonce, &mut data), Ok(()));
    assert_eq!(
        hex_encode(&data),
        "6e2e359a2568f98041ba0728dd0d6981e97e7aec1d4360c20a27afccfd9fae0bf91b65c5524733ab8f593dabcd62b3571639d624e65152ab8f530c359f0861d807ca0dbf500d6a6156a38e088a22b65e52bc514d16ccf806818ce91ab77937365af90bbf74a35be6b40b8eedf2785e42874d"
    );
    assert_eq!(xor_in_place(&counting_key(), 1, &nonce, &mut data), Ok(()));
    assert_eq!(data, SUNSCREEN);
}

#[test]
fn the_counter_may_reach_its_last_value_but_not_pass_it() {
    let nonce = [0u8; 12];
    let mut one_block = [0u8; 64];
    assert_eq!(
        xor_in_place(&counting_key(), u32::MAX, &nonce, &mut one_block),
        Ok(())
    );
    let mut two_blocks = [7u8; 65];
    assert_eq!(
        xor_in_place(&counting_key(), u32::MAX, &nonce, &mut two_blocks),
        Err(CounterOverflow)
    );
    assert_eq!(two_blocks, [7u8; 65], "nothing is changed on refusal");
    let mut empty: [u8; 0] = [];
    assert_eq!(
        xor_in_place(&counting_key(), u32::MAX, &nonce, &mut empty),
        Ok(())
    );
}

#[test]
fn rfc8439_2_5_2_poly1305() {
    let key = arr("85d6be7857556d337f4452fe42d506a80103808afb0db2fd4abff6af4149f51b");
    let tag = poly1305(&key, b"Cryptographic Forum Research Group");
    assert_eq!(hex_encode(&tag), "a8061dc1305136c6c22b8baf0c0127a9");
}

/// Keys and messages at the edges of the arithmetic: all-ones keys and messages (most
/// carries), h landing just above and just below 2^130 - 5 before the final reduction,
/// and s overflowing 2^128.
#[test]
fn poly1305_edge_cases() {
    let cases: [(&str, &str, &str); 6] = [
        (
            "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
            &"ff".repeat(112),
            "be9c030d74e939c36407394666656f2a",
        ),
        (
            "ffffffffffffffffffffffffffffffff00000000000000000000000000000000",
            &"ff".repeat(33),
            "87fa6a437bf4ec24a274504dc37495bc",
        ),
        (
            "0200000000000000000000000000000000000000000000000000000000000000",
            "ffffffffffffffffffffffffffffffff",
            "03000000000000000000000000000000",
        ),
        (
            "01000000000000000000000000000000ffffffffffffffffffffffffffffffff",
            "02000000000000000000000000000000",
            "01000000000000000000000000000000",
        ),
        (
            "0100000000000000000000000000000000000000000000000000000000000000",
            "fffffffffffffffffffffffffffffffff0ffffffffffffffffffffffffffffff11000000000000000000000000000000",
            "05000000000000000000000000000000",
        ),
        (
            "0100000000000000000000000000000000000000000000000000000000000000",
            "fffffffffffffffffffffffffffffffffbfefefefefefefefefefefefefefefe01010101010101010101010101010101",
            "00000000000000000000000000000000",
        ),
    ];
    for (i, (key, msg, want)) in cases.iter().enumerate() {
        assert_eq!(hex_encode(&poly1305(&arr(key), &h(msg))), *want, "case {i}");
    }
}

#[test]
fn poly1305_streaming_matches_one_shot() {
    let key = arr("85d6be7857556d337f4452fe42d506a80103808afb0db2fd4abff6af4149f51b");
    let msg: Vec<u8> = (0..100u8).collect();
    let whole = poly1305(&key, &msg);
    for cut in 0..=msg.len() {
        let mut mac = Poly1305::new(&key);
        mac.update(&msg[..cut]);
        mac.update(&msg[cut..]);
        assert_eq!(mac.finalize(), whole, "split at {cut}");
    }
}

#[test]
fn debug_shows_no_key() {
    assert_eq!(
        format!("{:?}", Poly1305::new(&[9u8; 32])),
        "Poly1305 { .. }"
    );
}

/// Section 2.6.2: the one-time key is the first half of block 0.
#[test]
fn rfc8439_2_6_2_key_generation() {
    let key = arr("808182838485868788898a8b8c8d8e8f909192939495969798999a9b9c9d9e9f");
    let out = block(&key, 0, &arr("000000000001020304050607"));
    assert_eq!(
        hex_encode(&out[..32]),
        "8ad5a08b905f81cc815040274ab29471a833b637e3fd0da508dbb8e2fdd1a646"
    );
}

fn aead_key() -> [u8; 32] {
    arr("808182838485868788898a8b8c8d8e8f909192939495969798999a9b9c9d9e9f")
}

const AEAD_NONCE: &str = "070000004041424344454647";
const AEAD_AAD: &str = "50515253c0c1c2c3c4c5c6c7";
const AEAD_CT: &str = "d31a8d34648e60db7b86afbc53ef7ec2a4aded51296e08fea9e2b5a736ee62d63dbea45e8ca9671282fafb69da92728b1a71de0a9e060b2905d6a5b67ecd3b3692ddbd7f2d778b8c9803aee328091b58fab324e4fad675945585808b4831d7bc3ff4def08e4b7a9de576d26586cec64b6116";
const AEAD_TAG: &str = "1ae10b594f09e26a7e902ecbd0600691";

#[test]
fn rfc8439_2_8_2_seal() {
    let mut data = SUNSCREEN.to_vec();
    let tag = seal(&aead_key(), &arr(AEAD_NONCE), &h(AEAD_AAD), &mut data);
    assert_eq!(tag.map(|t| hex_encode(&t)), Ok(AEAD_TAG.to_string()));
    assert_eq!(hex_encode(&data), AEAD_CT);
}

#[test]
fn rfc8439_2_8_2_open() {
    let mut data = h(AEAD_CT);
    assert_eq!(
        open(
            &aead_key(),
            &arr(AEAD_NONCE),
            &h(AEAD_AAD),
            &mut data,
            &h(AEAD_TAG)
        ),
        Ok(())
    );
    assert_eq!(data, SUNSCREEN);
}

/// Any change to the ciphertext, the additional data, the tag, the nonce or the key is
/// refused, and the ciphertext is left as it was.
#[test]
fn open_refuses_every_single_bit_change() {
    let key = aead_key();
    let nonce: [u8; 12] = arr(AEAD_NONCE);
    let aad = h(AEAD_AAD);
    let ct = h(AEAD_CT);
    let tag = h(AEAD_TAG);
    for i in 0..ct.len() {
        let mut data = ct.clone();
        data[i] ^= 0x01;
        let changed = data.clone();
        assert_eq!(
            open(&key, &nonce, &aad, &mut data, &tag),
            Err(AeadError::BadTag),
            "ciphertext byte {i}"
        );
        assert_eq!(data, changed, "ciphertext byte {i} was decrypted");
    }
    for i in 0..aad.len() {
        let mut bad = aad.clone();
        bad[i] ^= 0x80;
        let mut data = ct.clone();
        assert_eq!(
            open(&key, &nonce, &bad, &mut data, &tag),
            Err(AeadError::BadTag),
            "aad byte {i}"
        );
    }
    for i in 0..16 {
        for bit in 0..8 {
            let mut bad = tag.clone();
            bad[i] ^= 1 << bit;
            let mut data = ct.clone();
            assert_eq!(
                open(&key, &nonce, &aad, &mut data, &bad),
                Err(AeadError::BadTag),
                "tag byte {i} bit {bit}"
            );
            assert_eq!(data, ct);
        }
    }
    let mut data = ct.clone();
    assert_eq!(
        open(&key, &nonce, &aad, &mut data, &tag[..15]),
        Err(AeadError::BadTag),
        "short tag"
    );
    assert_eq!(
        open(&key, &nonce, &aad, &mut data, b""),
        Err(AeadError::BadTag),
        "empty tag"
    );
    let mut other_nonce = nonce;
    other_nonce[11] ^= 1;
    assert_eq!(
        open(&key, &other_nonce, &aad, &mut data, &tag),
        Err(AeadError::BadTag),
        "nonce"
    );
    let mut other_key = key;
    other_key[0] ^= 1;
    assert_eq!(
        open(&other_key, &nonce, &aad, &mut data, &tag),
        Err(AeadError::BadTag),
        "key"
    );
    assert_eq!(data, ct);
}

/// Lengths around the 16-byte padding and the 64-byte block, with additional data of
/// twice the length. Tag and SHA-256 prefix of ciphertext||tag from `cryptography`.
#[test]
fn aead_lengths() {
    let cases: [(usize, &str, &str); 9] = [
        (
            0,
            "a0784d7a4716f3feb4f64e7f4b39bf04",
            "4beb58a946c2fe18a4d07e10728ccc14",
        ),
        (
            1,
            "08a870e12ae20ab180b91d6cc9ef1160",
            "686f4bbbd744058051cdfc5b4cd41983",
        ),
        (
            15,
            "c53c17df538ab688d7e872c2d1a1a102",
            "6e7721ccc838cce210124d63feb7464f",
        ),
        (
            16,
            "37e170cdb111cde1b23403ac7d5f51e2",
            "83addf1d8de75e24fe17cc9f20184cb6",
        ),
        (
            17,
            "ca0c115037d3b4cf264b8433467c521b",
            "6f277435269c66498e734c4d719a5ca5",
        ),
        (
            63,
            "3e8e0446259cc8d7a6c3ac3cd31bd0a5",
            "295bdc3a8e993ccde2ce8307b51181a8",
        ),
        (
            64,
            "a80ad7a210cc6fa117b1bbf0c4c05f9d",
            "96ff78c5ccc3c88eaf1a95b0f063f1d1",
        ),
        (
            65,
            "9556e6625ec33ede1a3e7a170f462930",
            "3a04264656f5e8534e8e8d8e5f5e5d91",
        ),
        (
            129,
            "3e810c7a1665f03c1809e15d39217879",
            "c581f987744ba4eb0dc261e7c5449be7",
        ),
    ];
    let key = aead_key();
    let nonce: [u8; 12] = arr(AEAD_NONCE);
    for (len, want_tag, want_sha) in cases {
        let plain: Vec<u8> = (0..len).map(|i| i as u8).collect();
        let aad = b"ad".repeat(len);
        let mut data = plain.clone();
        let tag = match seal(&key, &nonce, &aad, &mut data) {
            Ok(t) => t,
            Err(e) => panic!("seal {len}: {e}"),
        };
        assert_eq!(hex_encode(&tag), want_tag, "tag of {len} bytes");
        let mut sealed = data.clone();
        sealed.extend_from_slice(&tag);
        assert_eq!(
            &hex_encode(&exo_hash::sha256(&sealed))[..32],
            want_sha,
            "ciphertext of {len} bytes"
        );
        assert_eq!(open(&key, &nonce, &aad, &mut data, &tag), Ok(()));
        assert_eq!(data, plain);
    }
}
