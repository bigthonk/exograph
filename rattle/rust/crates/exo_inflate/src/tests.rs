//! Tests against the streams in `vectors.rs`, which zlib wrote or checked, and round
//! trips of this crate's own compressor.

use crate::checksum::CRC_TABLE;
use crate::vectors::*;
use crate::*;

// ---- The data that the vectors hold, made again here

const HELLO: &[u8] = b"hello, hello, hello world\n";

struct Lcg(u32);

impl Lcg {
    fn next(&mut self) -> usize {
        self.0 = (self.0.wrapping_mul(1103515245).wrapping_add(12345)) & 0x7fff_ffff;
        (self.0 >> 16) as usize
    }
}

fn words(seed: u32, len: usize) -> Vec<u8> {
    let list: [&[u8]; 8] = [
        b"tree ", b"blob ", b"commit ", b"parent ", b"author ", b"the ", b"memory ", b"graph\n",
    ];
    let mut lcg = Lcg(seed);
    let mut out = Vec::new();
    while out.len() < len {
        out.extend_from_slice(list[lcg.next() % 8]);
    }
    out.truncate(len);
    out
}

fn letters(seed: u32, len: usize) -> Vec<u8> {
    let list = b"eeeeeeetttttaaaaooooiiinnnsshhrrdlu \n";
    let mut lcg = Lcg(seed);
    let mut out = Vec::new();
    for _ in 0..len {
        out.push(list[lcg.next() % list.len()]);
    }
    out
}

fn noise(seed: u32, len: usize) -> Vec<u8> {
    let mut lcg = Lcg(seed);
    let mut out = Vec::new();
    for _ in 0..len {
        out.push((lcg.next() & 0xff) as u8);
    }
    out
}

fn skewed() -> Vec<u8> {
    let mut out = Vec::new();
    for i in 0..24usize {
        let count = if i <= 11 { 1 << (11 - i) } else { 1 };
        for _ in 0..count {
            out.push(65 + i as u8);
        }
    }
    out
}

fn far() -> Vec<u8> {
    let mut out = noise(4, 40);
    out.extend_from_slice(&vec![0u8; 32700]);
    out.extend_from_slice(&noise(4, 40));
    out
}

fn window_edge() -> Vec<u8> {
    let mut out = b"ABC".to_vec();
    out.extend_from_slice(&vec![0u8; 32765]);
    out.extend_from_slice(b"ABC");
    out
}

fn multi() -> Vec<u8> {
    let mut out = words(5, 2000);
    out.extend_from_slice(&noise(6, 100));
    out.extend_from_slice(b"end");
    out
}

/// Every way to decode a whole zlib stream gives `data`.
fn check_zlib(stream: &[u8], data: &[u8]) {
    let mut exact = vec![0u8; data.len()];
    assert_eq!(decompress(stream, &mut exact), Ok(data.len()));
    assert_eq!(exact, data);
    let mut roomy = vec![0xaau8; data.len() + 300];
    assert_eq!(
        decompress_prefix(stream, &mut roomy),
        Ok((data.len(), stream.len()))
    );
    assert_eq!(&roomy[..data.len()], data);
    assert_eq!(decompress_to_vec(stream, data.len()), Ok(data.to_vec()));
    assert_eq!(decompress_to_vec(stream, usize::MAX), Ok(data.to_vec()));
    if !data.is_empty() {
        let mut short = vec![0u8; data.len() - 1];
        assert_eq!(decompress(stream, &mut short), Err(Error::TooSmall));
        assert_eq!(
            decompress_to_vec(stream, data.len() - 1),
            Err(Error::TooSmall)
        );
    }
}

/// A bare deflate stream decodes to `data`, and all of it is read.
fn check_raw(stream: &[u8], data: &[u8]) {
    let mut out = vec![0u8; data.len()];
    assert_eq!(inflate(stream, &mut out), Ok((data.len(), stream.len())));
    assert_eq!(out, data);
}

fn check_raw_invalid(stream: &[u8]) {
    let mut out = vec![0u8; 70000];
    assert_eq!(inflate(stream, &mut out), Err(Error::Invalid));
}

// ---- Checksums

#[test]
fn adler32_known_values() {
    assert_eq!(adler32(b""), 1);
    assert_eq!(adler32(b"Wikipedia"), 0x11e6_0398);
    // Past one stride of 5552 bytes, where the sums would overflow if never reduced.
    assert_eq!(adler32(&vec![255u8; 100000]), 0x149a_302c);
    let mut ramp = Vec::new();
    for i in 0..256 * 40 {
        ramp.push((i % 256) as u8);
    }
    assert_eq!(adler32(&ramp), 0xf475_ed1e);
    assert_eq!(crc32(&ramp), 0xbbce_3b9d);
}

#[test]
fn crc32_known_values() {
    assert_eq!(crc32(b""), 0);
    assert_eq!(crc32(b"123456789"), 0xcbf4_3926);
}

#[test]
fn crc32_table_is_the_polynomial() {
    for n in 0..256u32 {
        let mut c = n;
        for _ in 0..8 {
            c = if c & 1 == 1 {
                c >> 1 ^ 0xedb8_8320
            } else {
                c >> 1
            };
        }
        assert_eq!(CRC_TABLE[n as usize], c);
    }
}

#[test]
fn checksums_continue() {
    let data = noise(9, 20000);
    for split in [0, 1, 5551, 5552, 5553, 19999, 20000] {
        let (a, b) = data.split_at(split);
        assert_eq!(adler32_update(adler32(a), b), adler32(&data));
        assert_eq!(crc32_update(crc32(a), b), crc32(&data));
    }
}

// ---- Decoding what zlib wrote

#[test]
fn empty_input() {
    check_zlib(EMPTY_STORED, b"");
    check_zlib(EMPTY_FIXED, b"");
    let mut none = [0u8; 0];
    assert_eq!(decompress(EMPTY_FIXED, &mut none), Ok(0));
    assert_eq!(decompress(b"", &mut none), Err(Error::Invalid));
    assert_eq!(inflate(b"", &mut none), Err(Error::Invalid));
    assert_eq!(decompress_to_vec(b"", 10), Err(Error::Invalid));
}

#[test]
fn stored_blocks() {
    check_zlib(HELLO_STORED, HELLO);
    check_raw(STORED_PADDED, &[1, 2, 3]);
    check_raw_invalid(STORED_BAD_CHECK);
}

#[test]
fn fixed_codes() {
    check_zlib(HELLO_FIXED, HELLO);
    check_zlib(LOOSE_BLOB, b"blob 12\0hello world\n");
    let mut out = vec![0u8; 259];
    assert_eq!(
        inflate(LENGTH_284_EXTRA_31, &mut out),
        Ok((259, LENGTH_284_EXTRA_31.len()))
    );
    assert_eq!(out, vec![b'A'; 259]);
}

#[test]
fn dynamic_codes() {
    check_zlib(WORDS_DYNAMIC, &words(1, 3000));
    check_zlib(WORDS_FAST, &words(1, 3000));
    check_zlib(LETTERS_DYNAMIC, &letters(2, 1500));
    check_zlib(NOISE, &noise(3, 300));
    check_raw(RAW_WORDS, &words(7, 500));
    check_raw(HUFFMAN_ONLY, &letters(8, 600));
}

#[test]
fn words_longer_than_the_fast_table() {
    check_raw(LONG_WORDS, &skewed());
}

#[test]
fn several_blocks() {
    check_zlib(MULTI, &multi());
}

#[test]
fn long_repeats_that_overlap() {
    check_zlib(ZEROS, &vec![0u8; 100000]);
    let mut abc = Vec::new();
    for _ in 0..5000 {
        abc.extend_from_slice(b"abc");
    }
    check_zlib(ABC, &abc);
}

#[test]
fn distances_across_the_window() {
    check_zlib(FAR, &far());
    check_raw(WINDOW_EDGE, &window_edge());
}

#[test]
fn distance_too_far() {
    check_raw_invalid(WINDOW_PAST);
    check_raw_invalid(DISTANCE_TOO_FAR);
    check_raw_invalid(MATCH_AT_START);
}

#[test]
fn symbols_that_stand_for_nothing() {
    check_raw_invalid(LENGTH_SYMBOL_286);
    check_raw_invalid(DISTANCE_SYMBOL_30);
    check_raw_invalid(BLOCK_TYPE_3);
}

#[test]
fn odd_codes_that_zlib_accepts() {
    check_raw(LONE_DISTANCE, b"abbbb");
    check_raw(EMPTY_DISTANCES, b"aa");
    check_raw(LONE_LITERAL, b"");
}

#[test]
fn invalid_huffman_tables() {
    let all: [&[u8]; 15] = [
        LONE_DISTANCE_OTHER_BIT,
        EMPTY_DISTANCES_USED,
        LONE_LITERAL_OTHER_BIT,
        OVERSUBSCRIBED_LITERALS,
        INCOMPLETE_LITERALS,
        NO_END_OF_BLOCK,
        INCOMPLETE_DISTANCES,
        OVERSUBSCRIBED_DISTANCES,
        TOO_MANY_LITERALS,
        TOO_MANY_DISTANCES,
        REPEAT_WITH_NO_LENGTH,
        RUN_PAST_THE_END,
        INCOMPLETE_LENGTH_CODE,
        OVERSUBSCRIBED_LENGTH_CODE,
        BLOCK_TYPE_3,
    ];
    for stream in all {
        check_raw_invalid(stream);
    }
}

// ---- The zlib frame

#[test]
fn headers() {
    check_zlib(SMALL_WINDOW, HELLO);
    let mut out = [0u8; 64];
    assert_eq!(decompress(PRESET_DICTIONARY, &mut out), Err(Error::Invalid));
    // Not deflate, a window over 32 KiB, and a check that fails.
    for head in [[0x79u8, 0x9c], [0x88, 0x1c], [0x78, 0x9d], [0x1f, 0x8b]] {
        let mut stream = HELLO_FIXED.to_vec();
        stream[0] = head[0];
        stream[1] = head[1];
        assert_eq!(decompress(&stream, &mut out), Err(Error::Invalid));
    }
}

#[test]
fn bad_checksums() {
    let mut out = [0u8; 64];
    for at in HELLO_FIXED.len() - 4..HELLO_FIXED.len() {
        let mut stream = HELLO_FIXED.to_vec();
        stream[at] ^= 1;
        assert_eq!(decompress(&stream, &mut out), Err(Error::Invalid));
        assert_eq!(decompress_to_vec(&stream, 64), Err(Error::Invalid));
    }
    // A changed byte of stored data.
    let mut stream = HELLO_STORED.to_vec();
    stream[10] ^= 0x20;
    assert_eq!(decompress(&stream, &mut out), Err(Error::Invalid));
}

#[test]
fn truncated_streams() {
    let all: [&[u8]; 9] = [
        EMPTY_STORED,
        EMPTY_FIXED,
        HELLO_STORED,
        HELLO_FIXED,
        WORDS_DYNAMIC,
        LETTERS_DYNAMIC,
        ZEROS,
        MULTI,
        FAR,
    ];
    let mut out = vec![0u8; 100000];
    for stream in all {
        for len in 0..stream.len() {
            assert_eq!(
                decompress_prefix(&stream[..len], &mut out),
                Err(Error::Invalid)
            );
        }
    }
    for len in 0..RAW_WORDS.len() {
        assert_eq!(inflate(&RAW_WORDS[..len], &mut out), Err(Error::Invalid));
    }
}

// ---- Limits

#[test]
fn output_limit_exceeded() {
    // 100000 zeros from 100-odd bytes.
    assert_eq!(decompress_to_vec(ZEROS, 99999), Err(Error::TooSmall));
    assert_eq!(decompress_to_vec(ZEROS, 1000), Err(Error::TooSmall));
    assert_eq!(decompress_to_vec(ZEROS, 0), Err(Error::TooSmall));
    assert_eq!(
        decompress_to_vec(ZEROS, 100000).map(|v| v.len()),
        Ok(100000)
    );
    for room in [0, 1, 25] {
        let mut out = vec![0u8; room];
        assert_eq!(decompress(HELLO_STORED, &mut out), Err(Error::TooSmall));
        assert_eq!(decompress(HELLO_FIXED, &mut out), Err(Error::TooSmall));
    }
    let mut out = vec![0u8; 2999];
    assert_eq!(decompress(WORDS_DYNAMIC, &mut out), Err(Error::TooSmall));
}

#[test]
fn to_vec_grows_past_its_first_buffer() {
    // Larger than the first buffer, with a limit that is larger still.
    let data = noise(11, 300_000);
    let stream = compress_to_vec(&data, 0);
    assert_eq!(decompress_to_vec(&stream, 1 << 30), Ok(data.clone()));
    assert_eq!(decompress_to_vec(&stream, 300_000), Ok(data.clone()));
    assert_eq!(decompress_to_vec(&stream, 299_999), Err(Error::TooSmall));
    // A small result doesn't keep the large buffer.
    let small = decompress_to_vec(HELLO_FIXED, 1 << 30);
    assert_eq!(small.map(|v| v.capacity() < 1024), Ok(true));
}

// ---- A pack's entries: streams with others after them

#[test]
fn trailing_bytes_and_the_count_consumed() {
    let parts: [(&[u8], Vec<u8>); 5] = [
        (LOOSE_BLOB, b"blob 12\0hello world\n".to_vec()),
        (EMPTY_FIXED, Vec::new()),
        (WORDS_DYNAMIC, words(1, 3000)),
        (HELLO_STORED, HELLO.to_vec()),
        (MULTI, multi()),
    ];
    let mut pack = Vec::new();
    for (stream, _) in &parts {
        pack.extend_from_slice(stream);
    }
    pack.extend_from_slice(&[0xde, 0xad, 0xbe, 0xef]);

    let mut at = 0;
    for (stream, data) in &parts {
        let (out, read) = decompress_prefix_to_vec(&pack[at..], data.len()).unwrap();
        assert_eq!(&out, data);
        assert_eq!(read, stream.len());
        let mut buffer = vec![0u8; data.len()];
        assert_eq!(
            decompress_prefix(&pack[at..], &mut buffer),
            Ok((data.len(), stream.len()))
        );
        assert_eq!(&buffer, data);
        at += read;
    }
    assert_eq!(&pack[at..], &[0xde, 0xad, 0xbe, 0xef]);

    // The strict functions refuse what follows a stream.
    let mut out = vec![0u8; 3000];
    assert_eq!(decompress(&pack, &mut out), Err(Error::Invalid));
    assert_eq!(decompress_to_vec(&pack, 3000), Err(Error::Invalid));
}

#[test]
fn bare_deflate_leaves_what_follows() {
    let mut input = RAW_WORDS.to_vec();
    input.extend_from_slice(&[0xff; 9]);
    let mut out = vec![0u8; 500];
    assert_eq!(inflate(&input, &mut out), Ok((500, RAW_WORDS.len())));
    assert_eq!(out, words(7, 500));
}

// ---- The compressor

fn round_trip(data: &[u8]) {
    for level in 0..=10u8 {
        let stream = compress_to_vec(data, level);
        assert!(stream.len() >= 8 && stream.len() <= compress_bound(data.len()));
        assert_eq!(stream[0], 0x78);
        assert_eq!((stream[0] as u32 * 256 + stream[1] as u32) % 31, 0);
        assert_eq!(
            decompress_to_vec(&stream, data.len()),
            Ok(data.to_vec()),
            "level {level}"
        );
    }
}

#[test]
fn round_trips() {
    round_trip(b"");
    round_trip(b"a");
    round_trip(b"ab");
    round_trip(b"abc");
    round_trip(b"aaaa");
    round_trip(HELLO);
    round_trip(b"blob 12\0hello world\n");
    round_trip(&words(21, 20000));
    round_trip(&letters(22, 5000));
    round_trip(&noise(23, 5000));
    round_trip(&skewed());
    round_trip(&far());
    round_trip(&window_edge());
    round_trip(&vec![0u8; 70000]);
    let mut every = Vec::new();
    for i in 0..1024 {
        every.push((i % 256) as u8);
    }
    round_trip(&every);
}

#[test]
fn round_trips_of_every_short_length() {
    let data = words(24, 600);
    for len in 0..data.len() {
        for level in [0, 1, 6] {
            let stream = compress_to_vec(&data[..len], level);
            assert_eq!(decompress_to_vec(&stream, len), Ok(data[..len].to_vec()));
        }
    }
}

#[test]
fn round_trips_across_stored_block_sizes() {
    for len in [65534, 65535, 65536, 131070, 131071] {
        let data = noise(len as u32, len);
        for level in [0, 6] {
            let stream = compress_to_vec(&data, level);
            assert_eq!(stream.len(), 6 + len + 5 * ((len - 1) / 65535 + 1));
            assert_eq!(decompress_to_vec(&stream, len), Ok(data.clone()));
        }
    }
}

#[test]
fn compression_gains() {
    let text = words(25, 20000);
    assert!(compress_to_vec(&text, 6).len() < text.len() / 2);
    assert!(compress_to_vec(&vec![0u8; 100000], 1).len() < 1000);
    // Level 0 stores, as zlib does, byte for byte.
    assert_eq!(compress_to_vec(HELLO, 0), HELLO_STORED);
    assert_eq!(compress_to_vec(b"", 0), EMPTY_STORED);
    assert_eq!(compress_to_vec(b"", 6), EMPTY_FIXED);
}

#[test]
fn compress_into_too_little_room_writes_nothing() {
    let mut out = [7u8; 20];
    assert_eq!(compress(HELLO, 6, &mut out), 0);
    assert_eq!(out, [7u8; 20]);
    assert_eq!(deflate(HELLO, 6, &mut out), 0);
    let mut enough = vec![0u8; compress_bound(HELLO.len())];
    assert!(compress(HELLO, 6, &mut enough) > 0);
    assert_eq!(compress_bound(usize::MAX), usize::MAX);
}

// ---- Hostile input: nothing panics, and nothing passes its limit

#[test]
fn damaged_streams_never_panic() {
    let all: [&[u8]; 6] = [
        HELLO_FIXED,
        WORDS_DYNAMIC,
        LETTERS_DYNAMIC,
        MULTI,
        FAR,
        LONG_WORDS,
    ];
    let mut lcg = Lcg(77);
    let mut out = vec![0u8; 40000];
    for stream in all {
        for _ in 0..400 {
            let mut damaged = stream.to_vec();
            for _ in 0..1 + lcg.next() % 3 {
                let at = lcg.next() % damaged.len();
                damaged[at] ^= 1 << (lcg.next() % 8);
            }
            if let Ok((len, read)) = decompress_prefix(&damaged, &mut out) {
                assert!(len <= out.len() && read <= damaged.len());
            }
            if let Ok((len, read)) = inflate(&damaged, &mut out) {
                assert!(len <= out.len() && read <= damaged.len());
            }
            if let Ok(data) = decompress_to_vec(&damaged, 5000) {
                assert!(data.len() <= 5000);
            }
        }
    }
}

#[test]
fn random_bytes_never_panic() {
    let mut out = vec![0u8; 4096];
    for seed in 0..3000u32 {
        let mut input = noise(seed, 64);
        // Lead with each block type in turn, so that the headers get past the first bits.
        input[0] = (input[0] & 0xf8) | (seed % 8) as u8;
        if let Ok((len, read)) = inflate(&input, &mut out) {
            assert!(len <= out.len() && read <= input.len());
        }
        input[0] = 0x78;
        input[1] = 0x9c;
        if let Ok((len, read)) = decompress_prefix(&input, &mut out) {
            assert!(len <= out.len() && read <= input.len());
        }
    }
}
