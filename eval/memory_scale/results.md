# One edit and two readers, 2026-12-23

**Both connected readers reloaded the vault on their next search** before the
background sync. With 100,000 notes, median search time went from 1.01 s for
an unchanged repeat to 4.00 s after one append, then 0.89 s on the next repeat.
The append itself took 0.37 s in a connected writer. Both readers saw the new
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
| 1,000 | first | 10 | 20.06 / 23.68 | 27.74 / 53.33 | 9,416 / 8,620 | 240,269 / 240,512 |
| 1,000 | repeat | 10 | 8.36 / 10.81 | 26.99 / 29.55 | 9,600 / 9,088 | 240,269 / 240,512 |
| 1,000 | append | 5 | 102.45 / 224.83 | 104.45 / 215.39 | 6,156 / 5,516 | 240,269 / 240,512 |
| 1,000 | changed | 10 | 60.54 / 133.12 | 82.19 / 126.73 | 11,764 / 10,248 | 240,269 / 240,512 |
| 1,000 | repeat_changed | 10 | 8.89 / 16.20 | 40.80 / 50.93 | 11,764 / 10,312 | 240,269 / 240,512 |
| 1,000 | rebuild | 5 | 49.30 / 94.03 | 71.30 / 169.15 | 9,556 / 9,516 | 240,512 / 240,755 |
| 10,000 | first | 10 | 218.16 / 242.04 | 217.23 / 237.45 | 30,232 / 30,344 | 2,390,269 / 2,390,512 |
| 10,000 | repeat | 10 | 99.51 / 122.89 | 226.97 / 300.58 | 30,896 / 30,296 | 2,390,269 / 2,390,512 |
| 10,000 | append | 5 | 130.75 / 360.72 | 199.25 / 434.38 | 7,056 / 6,408 | 2,390,269 / 2,390,512 |
| 10,000 | changed | 10 | 418.06 / 459.34 | 440.24 / 548.02 | 52,440 / 45,944 | 2,390,269 / 2,390,512 |
| 10,000 | repeat_changed | 10 | 89.85 / 103.75 | 394.62 / 425.37 | 52,440 / 46,292 | 2,390,269 / 2,390,512 |
| 10,000 | rebuild | 5 | 584.80 / 605.75 | 425.58 / 587.39 | 45,100 / 44,688 | 2,390,512 / 2,390,755 |
| 100,000 | first | 6 | 2135.47 / 2180.49 | 2270.42 / 2345.34 | 247,344 / 246,448 | 23,979,297 / 23,979,540 |
| 100,000 | repeat | 6 | 1007.24 / 1042.39 | 2199.67 / 2412.43 | 247,528 / 247,876 | 23,979,297 / 23,979,540 |
| 100,000 | append | 3 | 374.57 / 378.87 | 321.26 / 472.00 | 17,888 / 17,952 | 23,979,297 / 23,979,540 |
| 100,000 | changed | 6 | 4002.39 / 4150.86 | 4165.84 / 4492.65 | 467,100 / 402,144 | 23,979,297 / 23,979,540 |
| 100,000 | repeat_changed | 6 | 887.68 / 994.70 | 4317.72 / 4455.82 | 467,100 / 402,920 | 23,979,297 / 23,979,540 |
| 100,000 | rebuild | 3 | 3749.39 / 3833.11 | 4067.11 / 4282.58 | 401,812 / 401,548 | 23,979,540 / 23,979,783 |

### 80% sources, 20% authored

Same binary with `--notes 1000 --samples 5 --source-percent 80`.

| Notes | Phase | n each | Persistent ms p50 / p95 | Fresh ms p50 / p95 | Peak KiB P / F | Index bytes P / F |
|---:|---|---:|---:|---:|---:|---:|
| 1,000 | first | 10 | 20.89 / 32.34 | 25.68 / 39.39 | 8,964 / 8,368 | 183,269 / 183,512 |
| 1,000 | repeat | 10 | 7.89 / 9.60 | 26.61 / 33.05 | 8,996 / 8,652 | 183,269 / 183,512 |
| 1,000 | append | 5 | 102.34 / 190.87 | 121.47 / 158.91 | 6,516 / 5,972 | 183,269 / 183,512 |
| 1,000 | changed | 10 | 65.76 / 162.21 | 62.24 / 121.10 | 9,824 / 8,892 | 183,269 / 183,512 |
| 1,000 | repeat_changed | 10 | 7.66 / 9.60 | 33.08 / 38.80 | 9,824 / 8,792 | 183,269 / 183,512 |
| 1,000 | rebuild | 5 | 67.51 / 73.06 | 66.31 / 133.29 | 7,956 / 8,000 | 183,512 / 183,755 |
