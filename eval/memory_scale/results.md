# One edit and two readers, 2026-12-23

**Both connected readers reloaded the vault on their next search** before the
background sync. With 100,000 notes, median search time went from 0.95 s for
an unchanged repeat to 3.69 s after one append, then 0.84 s on the next repeat.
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
| 1,000 | first | 10 | 18.54 / 19.26 | 22.34 / 23.84 | 9,484 / 9,040 | 240,269 / 240,512 |
| 1,000 | repeat | 10 | 7.76 / 8.99 | 22.16 / 24.87 | 9,500 / 9,004 | 240,269 / 240,512 |
| 1,000 | append | 5 | 19.39 / 32.37 | 26.21 / 42.95 | 6,088 / 5,416 | 240,269 / 240,512 |
| 1,000 | changed | 10 | 31.27 / 32.56 | 35.75 / 38.38 | 11,580 / 10,480 | 240,269 / 240,512 |
| 1,000 | repeat_changed | 10 | 7.42 / 8.95 | 35.47 / 36.36 | 11,580 / 10,368 | 240,269 / 240,512 |
| 1,000 | rebuild | 5 | 33.29 / 35.09 | 32.66 / 34.82 | 9,472 / 9,656 | 240,512 / 240,755 |
| 10,000 | first | 10 | 194.56 / 212.98 | 199.03 / 208.54 | 30,352 / 30,344 | 2,390,269 / 2,390,512 |
| 10,000 | repeat | 10 | 92.35 / 99.93 | 199.01 / 218.35 | 31,088 / 30,368 | 2,390,269 / 2,390,512 |
| 10,000 | append | 5 | 45.82 / 56.94 | 51.96 / 74.35 | 7,004 / 6,460 | 2,390,269 / 2,390,512 |
| 10,000 | changed | 10 | 348.79 / 376.66 | 352.07 / 419.05 | 52,568 / 46,288 | 2,390,269 / 2,390,512 |
| 10,000 | repeat_changed | 10 | 77.98 / 84.66 | 345.98 / 421.09 | 52,568 / 46,324 | 2,390,269 / 2,390,512 |
| 10,000 | rebuild | 5 | 322.31 / 330.93 | 327.40 / 354.61 | 45,448 / 45,460 | 2,390,512 / 2,390,755 |
| 100,000 | first | 6 | 2023.40 / 2049.99 | 2041.25 / 2319.88 | 247,808 / 247,736 | 23,979,297 / 23,979,540 |
| 100,000 | repeat | 6 | 948.91 / 958.63 | 2063.68 / 2141.82 | 248,068 / 247,808 | 23,979,297 / 23,979,540 |
| 100,000 | append | 3 | 288.08 / 327.60 | 286.54 / 309.75 | 18,296 / 17,876 | 23,979,297 / 23,979,540 |
| 100,000 | changed | 6 | 3688.23 / 3770.12 | 3771.13 / 3838.09 | 468,124 / 403,936 | 23,979,297 / 23,979,540 |
| 100,000 | repeat_changed | 6 | 835.58 / 846.18 | 3713.29 / 3778.90 | 468,124 / 403,944 | 23,979,297 / 23,979,540 |
| 100,000 | rebuild | 3 | 3319.87 / 3438.47 | 3309.26 / 3332.83 | 403,084 / 403,088 | 23,979,540 / 23,979,783 |

### 80% sources, 20% authored

Same binary with `--notes 1000 --samples 5 --source-percent 80`.

| Notes | Phase | n each | Persistent ms p50 / p95 | Fresh ms p50 / p95 | Peak KiB P / F | Index bytes P / F |
|---:|---|---:|---:|---:|---:|---:|
| 1,000 | first | 10 | 31.79 / 116.31 | 28.07 / 109.45 | 8,936 / 8,436 | 183,269 / 183,512 |
| 1,000 | repeat | 10 | 10.64 / 15.87 | 30.40 / 41.37 | 8,960 / 8,508 | 183,269 / 183,512 |
| 1,000 | append | 5 | 78.01 / 174.48 | 72.95 / 339.00 | 6,476 / 6,076 | 183,269 / 183,512 |
| 1,000 | changed | 10 | 41.25 / 84.91 | 59.81 / 233.21 | 9,824 / 8,592 | 183,269 / 183,512 |
| 1,000 | repeat_changed | 10 | 11.03 / 17.79 | 38.71 / 51.58 | 9,824 / 9,052 | 183,269 / 183,512 |
| 1,000 | rebuild | 5 | 54.50 / 124.08 | 82.08 / 127.50 | 8,012 / 7,848 | 183,512 / 183,755 |
