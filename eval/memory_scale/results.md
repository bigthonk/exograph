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

Every trial began from a freshly seeded temporary root so settled and immediate
cases had identical edit histories, write logs and author records. Every trial
compared both readers to each other and to a clean rebuild (`rm -rf index` +
`sync --no-fetch`) for search (new and original observations), outgoing
references (`links`), full note `read`, checksums and normalized `status`,
verified zero skipped/defective notes, and confirmed `person:bob` cannot access
`team/dispatch`. All comparisons matched. Stored-index usability itself is not
verified directly through public MCP tools (see [Limitations](README.md#limitations)).

### Read activity per persistent process (20% sources, 80% authored)

Read calls (`syscr`) and read bytes (`rchar`) come from Linux `/proc/<pid>/io`
and include OS-cached reads, stdin frames and EOF checks. One-shot `fresh` and
`rebuild` commands report `null` with `unsupported_counters` rather than `0`.
Do not infer wall-time savings from fewer read calls or bytes.

| Notes | Start | Reader `changed` calls (min–max, p50) | Reader `changed` bytes (min–max, p50) | Reader `changed` ms (p50 / p95) | Peak KiB P / F (`changed`) |
|---:|---|---:|---:|---:|---:|
| 1,000 | settled | 13–22 (13) | 1,932–6,087 (1,932) | 31.17 / 32.68 | 13,612 / 12,148 |
| 1,000 | immediate | 2,013–2,022 (2,013) | 436,592–440,751 (438,602) | 31.66 / 33.36 | 14,044 / 12,676 |
| 10,000 | settled | 13–22 (13) | 1,932–6,095 (1,932) | 334.40 / 338.17 | 59,760 / 51,148 |
| 10,000 | immediate | 20,013–20,023 (20,013) | 4,379,689–4,397,671 (4,392,783) | 349.33 / 361.90 | 65,148 / 52,848 |

At 10,000 notes, settled refreshes cut per-reader `changed` read calls from
20,013 to 13 and median bytes from 4,392,783 bytes (4.19 MiB) to 1,932 bytes
(1.89 KiB), while median wall time moved only slightly (349.33 ms to 334.40 ms)
because readers still walk the vault, open each note to verify access and
identity, reload logs and author records, and rebuild the in-memory index.

### All phases (20% sources, 80% authored, 3 trial pairs per case)

In every row `p95` is the maximum (`n < 20`). Memory and index columns list
persistent (P) then fresh (F). `index_bytes` is measured after each phase
(including runtime files such as `events-v1.rattle`). `fresh` and `rebuild` I/O
counters are unsupported (`null` in JSON).

| Notes | Start | Phase | n each | Persistent ms p50 / p95 | Fresh ms p50 / p95 | Peak KiB P / F | Index bytes P / F |
|---:|---|---|---:|---:|---:|---:|---:|
| 1,000 | settled | first | 6 | 22.37 / 23.36 | 25.85 / 26.35 | 10,240 / 9,760 | 313,691 / 314,265 |
| 1,000 | settled | repeat | 6 | 7.89 / 8.68 | 25.13 / 26.20 | 11,144 / 9,712 | 314,476 / 314,265 |
| 1,000 | settled | append | 3 | 27.21 / 29.15 | 38.26 / 40.65 | 6,996 / 6,024 | 316,959 / 314,265 |
| 1,000 | settled | changed | 6 | 31.17 / 32.68 | 37.05 / 39.12 | 13,612 / 12,148 | 315,745 / 314,265 |
| 1,000 | settled | repeat_changed | 6 | 7.84 / 9.06 | 36.65 / 37.96 | 13,612 / 11,900 | 316,532 / 314,265 |
| 1,000 | settled | rebuild | 3 | 34.93 / 35.67 | 40.48 / 41.04 | 10,552 / 10,604 | 314,672 / 315,656 |
| 1,000 | immediate | first | 6 | 29.24 / 30.29 | 33.46 / 35.61 | 10,996 / 9,776 | 450,689 / 449,865 |
| 1,000 | immediate | repeat | 6 | 14.93 / 15.99 | 33.45 / 34.67 | 11,280 / 9,716 | 451,082 / 449,865 |
| 1,000 | immediate | append | 3 | 35.70 / 41.73 | 38.50 / 60.54 | 7,132 / 6,504 | 453,568 / 449,865 |
| 1,000 | immediate | changed | 6 | 31.66 / 33.36 | 35.80 / 42.16 | 14,044 / 12,676 | 454,445 / 449,865 |
| 1,000 | immediate | repeat_changed | 6 | 14.95 / 15.12 | 36.07 / 37.57 | 14,048 / 12,564 | 456,021 / 449,865 |
| 1,000 | immediate | rebuild | 3 | 42.39 / 44.94 | 42.41 / 47.89 | 10,664 / 10,776 | 451,141 / 451,120 |
| 10,000 | settled | first | 6 | 228.90 / 232.76 | 235.19 / 242.39 | 32,916 / 32,400 | 3,146,638 / 3,144,988 |
| 10,000 | settled | repeat | 6 | 91.47 / 94.60 | 231.35 / 241.57 | 33,464 / 32,420 | 3,147,031 / 3,144,988 |
| 10,000 | settled | append | 3 | 53.82 / 60.19 | 63.46 / 73.27 | 7,684 / 6,900 | 3,147,424 / 3,144,988 |
| 10,000 | settled | changed | 6 | 334.40 / 338.17 | 358.06 / 366.84 | 59,760 / 51,148 | 3,148,302 / 3,144,988 |
| 10,000 | settled | repeat_changed | 6 | 81.85 / 84.94 | 358.14 / 362.24 | 59,760 / 51,212 | 3,150,391 / 3,144,988 |
| 10,000 | settled | rebuild | 3 | 335.74 / 356.24 | 335.49 / 337.52 | 49,036 / 49,040 | 3,147,224 / 3,146,379 |
| 10,000 | immediate | first | 6 | 313.83 / 316.46 | 316.79 / 321.14 | 34,504 / 34,732 | 4,499,767 / 4,489,120 |
| 10,000 | immediate | repeat | 6 | 165.42 / 171.05 | 315.71 / 319.85 | 35,864 / 34,456 | 4,501,381 / 4,489,120 |
| 10,000 | immediate | append | 3 | 51.42 / 55.07 | 63.17 / 66.94 | 7,736 / 6,972 | 4,503,478 / 4,489,120 |
| 10,000 | immediate | changed | 6 | 349.33 / 361.90 | 363.52 / 367.37 | 65,148 / 52,848 | 4,502,259 / 4,489,120 |
| 10,000 | immediate | repeat_changed | 6 | 159.84 / 163.54 | 355.98 / 364.55 | 65,148 / 53,036 | 4,503,444 / 4,489,120 |
| 10,000 | immediate | rebuild | 3 | 352.71 / 407.01 | 330.79 / 336.12 | 51,120 / 49,188 | 4,483,056 / 3,134,045 |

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
