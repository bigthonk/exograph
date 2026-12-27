# One edit and two readers

## Post-#949 measurements, 2026-12-27 (settled and immediate)

Portable Rust release build and runner at `74d1cfb5700796afefc9b85ea98dcea121c88925`,
binary SHA-256 `76491cc36f95c5fa420bee4de8f58dded3d3f7f83fc078f24eee48decf178d5f`.
Linux 7.0.0 x86-64, AMD EPYC 9R14, 64 logical CPUs available, 246 GiB RAM.
Other builds ran on the same machine. These commands produced the measurements.

```sh
cargo build --release --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 eval/memory_scale/run.py --revision 74d1cfb5700796afefc9b85ea98dcea121c88925 --notes 1000 10000 --samples 3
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
`rebuild` commands report `null` with `unsupported_counters`.
Do not infer wall-time savings from fewer read calls or bytes.

| Notes | Start | Reader `changed` calls (min–max, p50) | Reader `changed` bytes (min–max, p50) | Reader `changed` ms (p50 / p95) | Peak KiB P / F (`changed`) |
|---:|---|---:|---:|---:|---:|
| 1,000 | settled | 13–23 (22) | 1,932–6,874 (6,087) | 29.95 / 31.34 | 13,244 / 11,584 |
| 1,000 | immediate | 2,013–2,023 (2,022) | 439,601–444,547 (443,760) | 30.36 / 32.15 | 13,760 / 12,088 |
| 10,000 | settled | 13–23 (13) | 1,932–6,884 (1,932) | 328.66 / 343.79 | 59,664 / 50,816 |
| 10,000 | immediate | 20,013–20,023 (20,022) | 4,403,410–4,408,381 (4,407,577) | 349.10 / 355.74 | 65,264 / 52,828 |

At 10,000 notes the two start conditions produced markedly different read
counts and byte totals. The elapsed times in the table are separate samples
on a shared machine. They do not establish a speedup. Readers still walk the
vault, open notes to verify access and identity, reload logs and author records,
and rebuild the in-memory index.

### All phases (20% sources, 80% authored, 3 trial pairs per case)

In every row `p95` is the maximum (`n < 20`). Memory and index columns list
persistent (P) then fresh (F). `index_bytes` is measured after each phase
(including runtime files such as `events-v1.rattle`, and immediately after
`sync` for `rebuild`). `fresh` and `rebuild` I/O counters are unsupported
(`null` in JSON).

| Notes | Start | Phase | n each | Persistent ms p50 / p95 | Fresh ms p50 / p95 | Peak KiB P / F | Index bytes P / F |
|---:|---|---|---:|---:|---:|---:|---:|
| 1,000 | settled | first | 6 | 22.14 / 23.67 | 25.74 / 27.09 | 9,856 / 9,444 | 316,094 / 315,270 |
| 1,000 | settled | repeat | 6 | 8.00 / 8.59 | 24.99 / 26.91 | 10,752 / 9,348 | 316,869 / 315,270 |
| 1,000 | settled | append | 3 | 20.09 / 30.16 | 25.66 / 59.41 | 7,000 / 5,792 | 317,361 / 315,270 |
| 1,000 | settled | changed | 6 | 29.95 / 31.34 | 34.77 / 38.04 | 13,244 / 11,584 | 318,149 / 315,270 |
| 1,000 | settled | repeat_changed | 6 | 8.02 / 9.20 | 35.57 / 37.31 | 13,308 / 11,416 | 318,926 / 315,270 |
| 1,000 | settled | rebuild | 3 | 32.28 / 33.98 | 33.51 / 34.12 | 10,388 / 10,364 | 316,688 / 316,667 |
| 1,000 | immediate | first | 6 | 28.50 / 31.11 | 32.46 / 34.81 | 10,700 / 9,336 | 451,688 / 450,864 |
| 1,000 | immediate | repeat | 6 | 14.37 / 16.97 | 32.50 / 34.38 | 10,972 / 9,400 | 452,474 / 450,864 |
| 1,000 | immediate | append | 3 | 23.49 / 25.96 | 23.91 / 33.46 | 7,060 / 6,256 | 452,957 / 450,864 |
| 1,000 | immediate | changed | 6 | 30.36 / 32.15 | 35.92 / 37.31 | 13,760 / 12,088 | 453,745 / 450,864 |
| 1,000 | immediate | repeat_changed | 6 | 14.39 / 15.09 | 35.99 / 37.75 | 13,760 / 12,400 | 454,139 / 450,864 |
| 1,000 | immediate | rebuild | 3 | 40.51 / 41.63 | 41.61 / 42.70 | 10,812 / 10,380 | 452,146 / 452,125 |
| 10,000 | settled | first | 6 | 225.91 / 229.25 | 229.92 / 231.63 | 32,092 / 32,128 | 3,156,465 / 3,156,471 |
| 10,000 | settled | repeat | 6 | 90.47 / 94.49 | 230.07 / 232.31 | 33,272 / 32,116 | 3,157,684 / 3,156,471 |
| 10,000 | settled | append | 3 | 53.91 / 56.97 | 45.46 / 75.04 | 7,692 / 7,276 | 3,158,077 / 3,156,471 |
| 10,000 | settled | changed | 6 | 328.66 / 343.79 | 350.39 / 356.74 | 59,664 / 50,816 | 3,158,955 / 3,156,471 |
| 10,000 | settled | repeat_changed | 6 | 85.26 / 87.51 | 346.17 / 349.96 | 59,664 / 51,020 | 3,159,744 / 3,156,471 |
| 10,000 | settled | rebuild | 3 | 327.40 / 328.81 | 327.10 / 331.53 | 49,244 / 48,768 | 3,157,883 / 3,157,856 |
| 10,000 | immediate | first | 6 | 313.93 / 322.11 | 316.73 / 319.32 | 34,720 / 34,172 | 4,510,514 / 4,509,354 |
| 10,000 | immediate | repeat | 6 | 168.17 / 173.54 | 315.58 / 322.35 | 35,972 / 34,492 | 4,510,908 / 4,509,354 |
| 10,000 | immediate | append | 3 | 45.65 / 46.54 | 45.74 / 48.51 | 7,720 / 7,280 | 4,511,770 / 4,509,354 |
| 10,000 | immediate | changed | 6 | 349.10 / 355.74 | 357.67 / 361.28 | 65,264 / 52,828 | 4,512,575 / 4,509,354 |
| 10,000 | immediate | repeat_changed | 6 | 161.55 / 165.05 | 360.72 / 366.96 | 65,264 / 52,748 | 4,513,365 / 4,509,354 |
| 10,000 | immediate | rebuild | 3 | 341.59 / 363.00 | 334.08 / 335.05 | 49,776 / 49,252 | 3,571,115 / 3,154,292 |

This run did not cover 100,000 notes, the 80% source mix, non-Linux hosts,
physical disk I/O, network filesystems or native Rattle builds.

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
