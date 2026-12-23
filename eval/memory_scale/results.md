# One edit and two readers, 2026-12-23

**Both connected readers reloaded the vault on their next search** before the
background sync. With 100,000 notes, median search time went from 0.94 s for
an unchanged repeat to 3.67 s after one append, then 0.83 s on the next repeat.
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
| 1,000 | first | 10 | 17.91 / 20.06 | 23.77 / 28.80 | 9,476 / 8,972 | 240,269 / 240,512 |
| 1,000 | repeat | 10 | 7.41 / 8.66 | 21.94 / 23.46 | 9,504 / 9,004 | 240,269 / 240,512 |
| 1,000 | append | 5 | 25.59 / 57.92 | 31.23 / 75.84 | 6,140 / 5,428 | 240,269 / 240,512 |
| 1,000 | changed | 10 | 30.28 / 33.88 | 35.96 / 38.90 | 11,584 / 10,608 | 240,269 / 240,512 |
| 1,000 | repeat_changed | 10 | 7.04 / 8.47 | 35.30 / 36.43 | 11,584 / 10,564 | 240,269 / 240,512 |
| 1,000 | rebuild | 5 | 34.10 / 48.90 | 41.82 / 53.02 | 9,456 / 9,428 | 240,512 / 240,755 |
| 10,000 | first | 10 | 190.62 / 195.74 | 192.42 / 201.01 | 30,292 / 30,256 | 2,390,269 / 2,390,512 |
| 10,000 | repeat | 10 | 86.18 / 87.64 | 191.87 / 200.88 | 30,672 / 30,252 | 2,390,269 / 2,390,512 |
| 10,000 | append | 5 | 44.98 / 100.64 | 46.72 / 95.17 | 7,036 / 6,524 | 2,390,269 / 2,390,512 |
| 10,000 | changed | 10 | 332.18 / 336.71 | 343.24 / 351.60 | 52,420 / 46,260 | 2,390,269 / 2,390,512 |
| 10,000 | repeat_changed | 10 | 75.78 / 80.02 | 342.15 / 352.76 | 52,420 / 46,172 | 2,390,269 / 2,390,512 |
| 10,000 | rebuild | 5 | 310.41 / 314.25 | 305.06 / 313.52 | 45,332 / 45,312 | 2,390,512 / 2,390,755 |
| 100,000 | first | 6 | 2032.88 / 2067.47 | 2035.33 / 2299.03 | 247,736 / 247,752 | 23,979,297 / 23,979,540 |
| 100,000 | repeat | 6 | 939.13 / 964.00 | 2043.89 / 2073.47 | 248,092 / 247,728 | 23,979,297 / 23,979,540 |
| 100,000 | append | 3 | 290.06 / 324.62 | 311.92 / 325.75 | 18,300 / 17,824 | 23,979,297 / 23,979,540 |
| 100,000 | changed | 6 | 3667.61 / 3952.71 | 3870.62 / 4143.35 | 468,336 / 403,836 | 23,979,297 / 23,979,540 |
| 100,000 | repeat_changed | 6 | 831.16 / 922.56 | 3869.32 / 3991.13 | 468,336 / 403,868 | 23,979,297 / 23,979,540 |
| 100,000 | rebuild | 3 | 3468.59 / 3514.52 | 3364.95 / 3608.56 | 403,024 / 402,524 | 23,979,540 / 23,979,783 |

### 80% sources, 20% authored

Same binary with `--notes 1000 --samples 5 --source-percent 80`.

| Notes | Phase | n each | Persistent ms p50 / p95 | Fresh ms p50 / p95 | Peak KiB P / F | Index bytes P / F |
|---:|---|---:|---:|---:|---:|---:|
| 1,000 | first | 10 | 16.85 / 18.82 | 20.06 / 21.11 | 8,944 / 8,496 | 183,269 / 183,512 |
| 1,000 | repeat | 10 | 6.78 / 7.39 | 19.54 / 20.62 | 8,976 / 8,508 | 183,269 / 183,512 |
| 1,000 | append | 5 | 19.96 / 30.38 | 22.96 / 29.04 | 6,480 / 5,940 | 183,269 / 183,512 |
| 1,000 | changed | 10 | 22.03 / 24.05 | 26.22 / 27.63 | 9,808 / 9,012 | 183,269 / 183,512 |
| 1,000 | repeat_changed | 10 | 6.17 / 6.53 | 26.39 / 27.66 | 9,808 / 8,640 | 183,269 / 183,512 |
| 1,000 | rebuild | 5 | 23.23 / 24.27 | 22.63 / 24.23 | 7,968 / 8,088 | 183,512 / 183,755 |
