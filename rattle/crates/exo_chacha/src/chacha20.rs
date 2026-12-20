//! The ChaCha20 stream cipher (RFC 8439, section 2.3 and 2.4).
//!
//! Additions, xors and fixed rotations only: no branch and no index depends on the key
//! or the data, so the time taken depends only on the length.

/// The length of a ChaCha20 key in bytes.
pub const KEY_LEN: usize = 32;

/// The length of a ChaCha20 nonce in bytes (the IETF form of RFC 8439).
pub const NONCE_LEN: usize = 12;

/// The length of one block of key stream.
pub const BLOCK_LEN: usize = 64;

/// "expand 32-byte k", the first four words of every block.
const SIGMA: [u32; 4] = [0x61707865, 0x3320646e, 0x79622d32, 0x6b206574];

fn le32(bytes: &[u8], at: usize) -> u32 {
    let mut word = [0u8; 4];
    let mut i = 0;
    while i < 4 {
        if at + i < bytes.len() {
            word[i] = bytes[at + i];
        }
        i += 1;
    }
    u32::from_le_bytes(word)
}

fn quarter_round(s: &mut [u32; 16], a: usize, b: usize, c: usize, d: usize) {
    s[a] = s[a].wrapping_add(s[b]);
    s[d] = (s[d] ^ s[a]).rotate_left(16);
    s[c] = s[c].wrapping_add(s[d]);
    s[b] = (s[b] ^ s[c]).rotate_left(12);
    s[a] = s[a].wrapping_add(s[b]);
    s[d] = (s[d] ^ s[a]).rotate_left(8);
    s[c] = s[c].wrapping_add(s[d]);
    s[b] = (s[b] ^ s[c]).rotate_left(7);
}

/// One 64-byte block of key stream (RFC 8439, section 2.3).
pub fn block(key: &[u8; KEY_LEN], counter: u32, nonce: &[u8; NONCE_LEN]) -> [u8; BLOCK_LEN] {
    let mut input = [0u32; 16];
    let mut i = 0;
    while i < 4 {
        input[i] = SIGMA[i];
        i += 1;
    }
    i = 0;
    while i < 8 {
        input[4 + i] = le32(key, i * 4);
        i += 1;
    }
    input[12] = counter;
    i = 0;
    while i < 3 {
        input[13 + i] = le32(nonce, i * 4);
        i += 1;
    }
    let mut s = input;
    let mut round = 0;
    while round < 10 {
        quarter_round(&mut s, 0, 4, 8, 12);
        quarter_round(&mut s, 1, 5, 9, 13);
        quarter_round(&mut s, 2, 6, 10, 14);
        quarter_round(&mut s, 3, 7, 11, 15);
        quarter_round(&mut s, 0, 5, 10, 15);
        quarter_round(&mut s, 1, 6, 11, 12);
        quarter_round(&mut s, 2, 7, 8, 13);
        quarter_round(&mut s, 3, 4, 9, 14);
        round += 1;
    }
    let mut out = [0u8; BLOCK_LEN];
    i = 0;
    while i < 16 {
        let word = s[i].wrapping_add(input[i]).to_le_bytes();
        out[i * 4] = word[0];
        out[i * 4 + 1] = word[1];
        out[i * 4 + 2] = word[2];
        out[i * 4 + 3] = word[3];
        i += 1;
    }
    out
}

/// The block counter would pass 2^32 - 1: RFC 8439 allows at most 2^32 blocks under one
/// nonce, from counter 0.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct CounterOverflow;

/// How many blocks `len` bytes need.
fn blocks_for(len: usize) -> u64 {
    (len as u64).div_ceil(BLOCK_LEN as u64)
}

/// Encrypts or decrypts `data` in place (RFC 8439, section 2.4): xors it with the key
/// stream that starts at block `counter`. Refuses, leaving `data` as it was, when the
/// counter would pass 2^32 - 1.
pub fn xor_in_place(
    key: &[u8; KEY_LEN],
    counter: u32,
    nonce: &[u8; NONCE_LEN],
    data: &mut [u8],
) -> Result<(), CounterOverflow> {
    let room = (u32::MAX as u64) - (counter as u64) + 1;
    if blocks_for(data.len()) > room {
        return Err(CounterOverflow);
    }
    let mut n = counter;
    let mut at = 0;
    while at < data.len() {
        let stream = block(key, n, nonce);
        let mut i = 0;
        while i < BLOCK_LEN && at < data.len() {
            data[at] ^= stream[i];
            at += 1;
            i += 1;
        }
        // The check above makes this wrap only after the last block.
        n = n.wrapping_add(1);
    }
    Ok(())
}
