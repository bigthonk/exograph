# One edit and two readers, 2026-12-23

**Both connected readers reloaded the vault on their next search** before the
background sync. With 100,000 notes, median search time went from 0.95 s for
an unchanged repeat to 3.72 s after one append, then 0.83 s on the next repeat.
The append itself took 0.30 s in a connected writer. Both readers saw the new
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
| 1,000 | first | 10 | 21.90 / 26.44 | 24.01 / 25.12 | 9,536 / 9,020 | 240,269 / 240,512 |
| 1,000 | repeat | 10 | 7.01 / 9.05 | 22.47 / 23.42 | 9,552 / 8,964 | 240,269 / 240,512 |
| 1,000 | append | 5 | 38.08 / 51.58 | 41.70 / 50.26 | 6,076 / 5,800 | 240,269 / 240,512 |
| 1,000 | changed | 10 | 30.86 / 38.35 | 36.48 / 44.62 | 11,632 / 10,588 | 240,269 / 240,512 |
| 1,000 | repeat_changed | 10 | 7.55 / 9.22 | 35.82 / 37.32 | 11,632 / 10,516 | 240,269 / 240,512 |
| 1,000 | rebuild | 5 | 39.72 / 41.88 | 38.82 / 40.13 | 9,384 / 9,504 | 240,512 / 240,755 |
| 10,000 | first | 10 | 191.80 / 199.42 | 199.43 / 203.80 | 30,304 / 30,292 | 2,390,269 / 2,390,512 |
| 10,000 | repeat | 10 | 88.25 / 90.16 | 197.51 / 231.26 | 30,672 / 30,316 | 2,390,269 / 2,390,512 |
| 10,000 | append | 5 | 48.41 / 62.41 | 48.23 / 59.02 | 6,972 / 6,488 | 2,390,269 / 2,390,512 |
| 10,000 | changed | 10 | 332.33 / 341.63 | 342.86 / 382.05 | 52,128 / 46,140 | 2,390,269 / 2,390,512 |
| 10,000 | repeat_changed | 10 | 78.06 / 82.84 | 342.83 / 402.64 | 52,128 / 46,292 | 2,390,269 / 2,390,512 |
| 10,000 | rebuild | 5 | 305.93 / 309.04 | 305.46 / 320.79 | 45,412 / 45,356 | 2,390,512 / 2,390,755 |
| 100,000 | first | 6 | 1988.66 / 2367.70 | 2108.37 / 2214.09 | 247,780 / 247,808 | 23,979,297 / 23,979,540 |
| 100,000 | repeat | 6 | 950.67 / 1046.23 | 2065.47 / 2147.04 | 248,312 / 247,800 | 23,979,297 / 23,979,540 |
| 100,000 | append | 3 | 296.25 / 309.90 | 293.92 / 310.43 | 18,380 / 17,944 | 23,979,297 / 23,979,540 |
| 100,000 | changed | 6 | 3718.07 / 3732.53 | 3758.88 / 3846.97 | 468,472 / 403,868 | 23,979,297 / 23,979,540 |
| 100,000 | repeat_changed | 6 | 826.89 / 921.10 | 3752.17 / 3863.88 | 468,472 / 403,792 | 23,979,297 / 23,979,540 |
| 100,000 | rebuild | 3 | 3353.95 / 3392.06 | 3340.93 / 3395.02 | 402,628 / 402,960 | 23,979,540 / 23,979,783 |

### 80% sources, 20% authored

Same binary with `--notes 1000 --samples 5 --source-percent 80`.

| Notes | Phase | n each | Persistent ms p50 / p95 | Fresh ms p50 / p95 | Peak KiB P / F | Index bytes P / F |
|---:|---|---:|---:|---:|---:|---:|
| 1,000 | first | 10 | 16.99 / 20.58 | 20.68 / 21.54 | 9,012 / 8,532 | 183,269 / 183,512 |
| 1,000 | repeat | 10 | 6.96 / 7.62 | 19.64 / 21.64 | 9,044 / 8,420 | 183,269 / 183,512 |
| 1,000 | append | 5 | 21.86 / 30.38 | 28.49 / 38.34 | 6,440 / 5,944 | 183,269 / 183,512 |
| 1,000 | changed | 10 | 22.50 / 25.59 | 27.22 / 28.50 | 9,848 / 9,044 | 183,269 / 183,512 |
| 1,000 | repeat_changed | 10 | 6.18 / 7.47 | 26.68 / 28.68 | 9,848 / 9,012 | 183,269 / 183,512 |
| 1,000 | rebuild | 5 | 25.66 / 26.86 | 23.97 / 27.34 | 7,968 / 7,992 | 183,512 / 183,755 |
