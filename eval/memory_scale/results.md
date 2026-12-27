# One edit and two readers

## Post-#949 measurements, 2026-12-27 (settled and immediate)

Portable Rust release build of `74ddd63ca4d222e76985edec8782ccef2149f732`,
binary SHA-256 `76491cc36f95c5fa420bee4de8f58dded3d3f7f83fc078f24eee48decf178d5f`.
Linux 7.0.0 x86-64, AMD EPYC 9R14, 64 logical CPUs available, 246 GiB RAM.
The machine was shared with other builds. All measurements come from:

```sh
cargo build --release --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 eval/memory_scale/run.py --revision 74ddd63ca4d222e76985edec8782ccef2149f732 --notes 1000 10000 --samples 3
```

Every trial compared both readers to each other and to a clean rebuild (`rm -rf
index` + `sync --no-fetch`) for search (new and original observations),
outgoing references (`links`), full note `read` and checksums, verified zero
skipped/defective notes via `status`, and confirmed `person:bob` cannot access
`team/dispatch`. All comparisons matched.

### Read activity per persistent process (20% sources, 80% authored)

Read calls (`syscr`) and read bytes (`rchar`) come from Linux `/proc/<pid>/io`
and include OS-cached reads, stdin frames and EOF checks. One-shot `fresh` and
`rebuild` commands report `null` with `unsupported_counters` rather than `0`.
Do not infer wall-time savings from fewer read calls or bytes.

| Notes | Start | Reader `changed` calls (min–max, p50) | Reader `changed` bytes (min–max, p50) | Reader `changed` ms (p50 / p95) | Peak KiB P / F (`changed`) |
|---:|---|---:|---:|---:|---:|
| 1,000 | settled | 19–30 (22) | 3,401–8,065 (5,508) | 29.80 / 31.78 | 13,480 / 11,840 |
| 1,000 | immediate | 2,013–2,022 (2,013) | 436,881–441,756 (437,597) | 31.91 / 35.11 | 13,992 / 12,568 |
| 10,000 | settled | 22–31 (28) | 6,095–8,862 (7,564) | 328.73 / 336.61 | 59,964 / 51,180 |
| 10,000 | immediate | 20,013–20,023 (20,013) | 4,381,751–4,389,478 (4,386,198) | 350.15 / 353.02 | 65,640 / 53,004 |

At 10,000 notes, settled refreshes cut per-reader `changed` read calls from
20,013 to 28 and bytes from ~4.39 MB to ~7.56 KiB, while median wall time moved
only slightly (350.15 ms to 328.73 ms) because readers still walk the vault,
open each note to verify access and identity, reload logs and author records,
and rebuild the in-memory index.

### All phases (20% sources, 80% authored, 3 trial pairs per case)

In every row `p95` is the maximum (`n < 20`). Memory and index columns list
persistent (P) then fresh (F). `fresh` and `rebuild` I/O counters are
unsupported (`null` in JSON).

| Notes | Start | Phase | n each | Persistent ms p50 / p95 | Fresh ms p50 / p95 | Peak KiB P / F | Index bytes P / F |
|---:|---|---|---:|---:|---:|---:|---:|
| 1,000 | settled | first | 6 | 21.83 / 27.26 | 25.57 / 26.28 | 10,132 / 9,712 | 314,261 / 314,598 |
| 1,000 | settled | repeat | 6 | 7.98 / 8.41 | 25.28 / 25.76 | 11,036 / 9,792 | 314,261 / 314,598 |
| 1,000 | settled | append | 3 | 28.54 / 34.48 | 31.39 / 59.87 | 6,936 / 5,932 | 314,261 / 314,598 |
| 1,000 | settled | changed | 6 | 29.80 / 31.78 | 35.99 / 37.01 | 13,480 / 11,840 | 314,261 / 314,598 |
| 1,000 | settled | repeat_changed | 6 | 7.77 / 8.67 | 35.86 / 37.22 | 13,508 / 12,080 | 314,261 / 314,598 |
| 1,000 | settled | rebuild | 3 | 38.77 / 39.45 | 41.19 / 41.30 | 10,560 / 10,756 | 314,910 / 315,247 |
| 1,000 | immediate | first | 6 | 28.94 / 29.34 | 34.20 / 34.81 | 11,004 / 10,264 | 448,860 / 448,860 |
| 1,000 | immediate | repeat | 6 | 14.73 / 15.03 | 32.93 / 33.51 | 11,276 / 10,256 | 448,860 / 448,860 |
| 1,000 | immediate | append | 3 | 33.91 / 47.86 | 30.61 / 54.67 | 7,084 / 5,444 | 448,860 / 448,860 |
| 1,000 | immediate | changed | 6 | 31.91 / 35.11 | 36.83 / 41.53 | 13,992 / 12,568 | 448,860 / 448,860 |
| 1,000 | immediate | repeat_changed | 6 | 14.79 / 15.21 | 35.73 / 36.60 | 14,000 / 12,668 | 448,860 / 448,860 |
| 1,000 | immediate | rebuild | 3 | 45.60 / 51.77 | 42.54 / 45.11 | 10,640 / 10,616 | 450,130 / 450,109 |
| 10,000 | settled | first | 6 | 225.40 / 228.61 | 231.31 / 237.71 | 32,416 / 32,408 | 3,136,243 / 3,136,582 |
| 10,000 | settled | repeat | 6 | 92.11 / 93.07 | 227.59 / 231.47 | 33,928 / 32,332 | 3,136,243 / 3,136,582 |
| 10,000 | settled | append | 3 | 39.09 / 42.07 | 40.07 / 73.96 | 7,804 / 7,136 | 3,136,243 / 3,136,582 |
| 10,000 | settled | changed | 6 | 328.73 / 336.61 | 349.24 / 360.32 | 59,964 / 51,180 | 3,136,243 / 3,136,582 |
| 10,000 | settled | repeat_changed | 6 | 80.20 / 83.72 | 357.76 / 372.50 | 59,964 / 51,184 | 3,136,243 / 3,136,582 |
| 10,000 | settled | rebuild | 3 | 326.12 / 328.96 | 326.28 / 332.88 | 49,032 / 49,008 | 3,136,894 / 3,136,921 |
| 10,000 | immediate | first | 6 | 307.79 / 314.44 | 311.64 / 319.02 | 34,908 / 34,408 | 4,492,461 / 4,492,459 |
| 10,000 | immediate | repeat | 6 | 165.39 / 168.48 | 313.66 / 318.51 | 36,264 / 34,460 | 4,492,461 / 4,492,459 |
| 10,000 | immediate | append | 3 | 76.54 / 77.56 | 69.91 / 77.28 | 7,708 / 7,396 | 4,492,461 / 4,492,459 |
| 10,000 | immediate | changed | 6 | 350.15 / 353.02 | 354.76 / 371.51 | 65,640 / 53,004 | 4,492,461 / 4,492,459 |
| 10,000 | immediate | repeat_changed | 6 | 160.41 / 164.84 | 361.71 / 367.07 | 65,640 / 52,900 | 4,492,461 / 4,492,459 |
| 10,000 | immediate | rebuild | 3 | 335.55 / 390.63 | 332.13 / 336.88 | 50,456 / 48,952 | 3,988,509 / 3,137,850 |

Unverified in this run: 100,000-note scale, 80% source mix, non-Linux hosts,
physical disk I/O, network filesystems and native Rattle builds.

---

## Pre-#949 baseline, 2026-12-23 (schema v1)

**Both connected readers reloaded the vault on their next search** before the
background sync. With 100,000 notes, median search time went from 0.95 s for
an unchanged repeat to 3.72 s after one append, then 0.83 s on the next repeat.
The append itself took 0.30 s in a connected writer. Both readers saw the new
line every time, and all searches checked after a full rebuild matched.

### Read activity per persistent process

The two repeat phases each made one read call per search (167 or 168 bytes).
Here are the ranges across both readers for the first search after the edit,
and the median read call count for the writer. See the [counter definitions](README.md#reading-the-json-and-schema-conversion-v1---v2).

| Notes | Sources | Reader calls after edit | Bytes read after edit | Writer calls |
|---:|---:|---:|---:|---:|
| 1,000 | 200 | 2,007–2,025 | 226,002–231,834 | 414 |
| 10,000 | 2,000 | 20,007–20,025 | 2,281,002–2,286,834 | 4,014 |
| 100,000 | 20,000 | 200,007–200,017 | 23,101,002–23,104,050 | 40,013 |
| 1,000 | 800 | 2,007–2,025 | 184,332–190,164 | 1,614 |

This matches [`NotesState::refresh`](../../rattle/rust/crates/exo_tools/src/notes.rs)
prior to #949. An unchanged stamp let the session keep its index and documents.
The stamp itself still walked the vault. When both the session and stored stamps
were stale, each session loaded the vault and built its own index in memory.
These counters measure reads through the OS cache. They cannot tell how many
bytes came from the underlying storage.

### Measurements

Portable Rust release build of `17560a35cbb21d2a6066e60c64f08545851f4f74`,
binary SHA-256 `93471575ebf2477d31bb3c8cad14f436ef3a5eda7ec21a3beaef4ab071cc2b3c`.
Linux 7.0.0 x86-64, AMD EPYC 9R14, 64 logical CPUs available, 246 GiB RAM.
The machine was shared with other builds. These small samples describe this run
only. In every row p95 is the maximum.

Each row gives the sample count per mode. Memory and index columns list
persistent (P) then fresh (F). Each rebuild is the same fresh sync command,
grouped by the trial it followed. The two modes edit successive notes, so the
maximum index sizes differ slightly. See [the procedure and commands](README.md).

#### 20% sources, 80% authored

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

#### 80% sources, 20% authored

Same binary with `--notes 1000 --samples 5 --source-percent 80`.

| Notes | Phase | n each | Persistent ms p50 / p95 | Fresh ms p50 / p95 | Peak KiB P / F | Index bytes P / F |
|---:|---|---:|---:|---:|---:|---:|
| 1,000 | first | 10 | 16.99 / 20.58 | 20.68 / 21.54 | 9,012 / 8,532 | 183,269 / 183,512 |
| 1,000 | repeat | 10 | 6.96 / 7.62 | 19.64 / 21.64 | 9,044 / 8,420 | 183,269 / 183,512 |
| 1,000 | append | 5 | 21.86 / 30.38 | 28.49 / 38.34 | 6,440 / 5,944 | 183,269 / 183,512 |
| 1,000 | changed | 10 | 22.50 / 25.59 | 27.22 / 28.50 | 9,848 / 9,044 | 183,269 / 183,512 |
| 1,000 | repeat_changed | 10 | 6.18 / 7.47 | 26.68 / 28.68 | 9,848 / 9,012 | 183,269 / 183,512 |
| 1,000 | rebuild | 5 | 25.66 / 26.86 | 23.97 / 27.34 | 7,968 / 7,992 | 183,512 / 183,755 |
