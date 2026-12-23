# One edit and two readers, 2026-12-23

**Both connected readers reloaded the vault on their next search** before the
background sync. With 100,000 notes, median search time went from 0.94 s for
an unchanged repeat to 3.75 s after one append, then 0.85 s on the next repeat.
The append itself took 0.29 s in a connected writer. Both readers saw the new
line every time, and all searches checked after a full rebuild matched.

## Read activity per persistent process

The two repeat phases each made one read call per search (167 or 168 bytes).
Here are the ranges across both readers for the first search after the edit,
and the median read call count for the writer. See the [counter definitions](README.md#reading-the-json).

| Notes | Sources | Reader calls after edit | Bytes read after edit | Writer calls |
|---:|---:|---:|---:|---:|
| 1,000 | 200 | 2,007–2,025 | 226,002–231,834 | 414 |
| 10,000 | 2,000 | 20,007–20,025 | 2,281,002–2,286,834 | 4,014 |
| 100,000 | 20,000 | 200,007–200,017 | 23,101,002–23,104,050 | 40,013 |
| 1,000 | 800 | 2,007–2,025 | 184,332–190,164 | 1,614 |

This matches [`NotesState::refresh`](../../rattle/rust/crates/exo_tools/src/notes.rs).
An unchanged stamp lets the session keep its index and documents. The stamp
itself still walks the vault. When both the session and stored stamps are
stale, each session loads the vault and builds its own index in memory.
These counters measure reads through the OS cache. They cannot tell how many
bytes came from the underlying storage.

## Measurements

Portable Rust release build of `17560a35cbb21d2a6066e60c64f08545851f4f74`,
binary SHA-256 `93471575ebf2477d31bb3c8cad14f436ef3a5eda7ec21a3beaef4ab071cc2b3c`.
Linux 7.0.0 x86-64, AMD EPYC 9R14, 64 logical CPUs available, 246 GiB RAM.
The machine was shared with other builds. These small samples describe this run
only. In every row p95 is the maximum.

Each row gives the sample count per mode. Memory and index columns list
persistent (P) then fresh (F). Each rebuild is the same fresh sync command,
grouped by the trial it followed. The two modes edit successive notes, so the
maximum index sizes differ slightly. See [the procedure and commands](README.md).

### 20% sources, 80% authored

| Notes | Phase | n each | Persistent ms p50 / p95 | Fresh ms p50 / p95 | Peak KiB P / F | Index bytes P / F |
|---:|---|---:|---:|---:|---:|---:|
| 1,000 | first | 10 | 18.98 / 26.30 | 23.75 / 24.89 | 9,532 / 8,992 | 240,269 / 240,512 |
| 1,000 | repeat | 10 | 7.12 / 8.13 | 22.62 / 25.38 | 9,548 / 9,052 | 240,269 / 240,512 |
| 1,000 | append | 5 | 25.18 / 37.63 | 29.02 / 31.50 | 6,064 / 5,440 | 240,269 / 240,512 |
| 1,000 | changed | 10 | 30.19 / 36.94 | 36.61 / 52.65 | 11,644 / 10,508 | 240,269 / 240,512 |
| 1,000 | repeat_changed | 10 | 7.20 / 7.84 | 36.62 / 38.17 | 11,644 / 10,492 | 240,269 / 240,512 |
| 1,000 | rebuild | 5 | 34.68 / 45.35 | 35.38 / 38.22 | 9,620 / 9,480 | 240,512 / 240,755 |
| 10,000 | first | 10 | 220.77 / 319.62 | 209.13 / 390.08 | 30,364 / 30,280 | 2,390,269 / 2,390,512 |
| 10,000 | repeat | 10 | 95.56 / 177.22 | 213.25 / 438.72 | 30,652 / 30,324 | 2,390,269 / 2,390,512 |
| 10,000 | append | 5 | 61.68 / 95.70 | 60.40 / 71.50 | 7,012 / 6,464 | 2,390,269 / 2,390,512 |
| 10,000 | changed | 10 | 385.90 / 452.72 | 403.25 / 528.73 | 52,412 / 46,280 | 2,390,269 / 2,390,512 |
| 10,000 | repeat_changed | 10 | 90.79 / 95.46 | 364.64 / 460.59 | 52,412 / 46,156 | 2,390,269 / 2,390,512 |
| 10,000 | rebuild | 5 | 330.59 / 543.53 | 333.70 / 426.24 | 45,344 / 45,320 | 2,390,512 / 2,390,755 |
| 100,000 | first | 6 | 2080.63 / 2213.30 | 2139.50 / 2166.13 | 247,880 / 247,816 | 23,979,297 / 23,979,540 |
| 100,000 | repeat | 6 | 936.57 / 978.48 | 2171.72 / 2184.19 | 248,064 / 247,924 | 23,979,297 / 23,979,540 |
| 100,000 | append | 3 | 293.98 / 301.31 | 311.71 / 322.85 | 17,844 / 17,912 | 23,979,297 / 23,979,540 |
| 100,000 | changed | 6 | 3750.58 / 4008.51 | 3840.76 / 3946.01 | 468,192 / 403,420 | 23,979,297 / 23,979,540 |
| 100,000 | repeat_changed | 6 | 845.74 / 889.95 | 3874.69 / 3915.47 | 468,192 / 403,812 | 23,979,297 / 23,979,540 |
| 100,000 | rebuild | 3 | 3502.96 / 3742.33 | 3377.70 / 3401.66 | 403,000 / 403,060 | 23,979,540 / 23,979,783 |

### 80% sources, 20% authored

Same binary with `--notes 1000 --samples 5 --source-percent 80`.

| Notes | Phase | n each | Persistent ms p50 / p95 | Fresh ms p50 / p95 | Peak KiB P / F | Index bytes P / F |
|---:|---|---:|---:|---:|---:|---:|
| 1,000 | first | 10 | 21.01 / 24.16 | 24.74 / 34.37 | 8,964 / 8,472 | 183,269 / 183,512 |
| 1,000 | repeat | 10 | 8.05 / 9.12 | 23.19 / 31.66 | 8,996 / 8,524 | 183,269 / 183,512 |
| 1,000 | append | 5 | 24.33 / 34.77 | 35.89 / 38.34 | 6,436 / 5,980 | 183,269 / 183,512 |
| 1,000 | changed | 10 | 27.51 / 30.34 | 29.49 / 45.75 | 9,780 / 8,960 | 183,269 / 183,512 |
| 1,000 | repeat_changed | 10 | 8.04 / 8.29 | 30.61 / 48.05 | 9,780 / 8,952 | 183,269 / 183,512 |
| 1,000 | rebuild | 5 | 28.68 / 34.40 | 34.58 / 44.57 | 7,968 / 7,892 | 183,512 / 183,755 |
