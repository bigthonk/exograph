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
| 1,000 | settled | 13–22 (13) | 1,932–6,087 (1,932) | 27.98 / 28.70 | 13,520 / 11,708 |
| 1,000 | immediate | 2,013–2,023 (2,022) | 436,592–443,548 (440,751) | 31.84 / 34.00 | 13,984 / 12,456 |
| 10,000 | settled | 13–23 (13) | 1,932–6,884 (1,932) | 322.79 / 335.51 | 59,832 / 51,088 |
| 10,000 | immediate | 20,013–20,023 (20,017) | 4,374,403–4,401,159 (4,392,717) | 353.62 / 355.26 | 65,488 / 52,912 |

At 10,000 notes, settled refreshes cut per-reader `changed` read calls from
20,017 to 13 and median bytes from 4,392,717 bytes (4.19 MiB) to 1,932 bytes
(1.89 KiB), while median wall time moved only slightly (353.62 ms to 322.79 ms)
because readers still walk the vault, open each note to verify access and
identity, reload logs and author records, and rebuild the in-memory index.

### All phases (20% sources, 80% authored, 3 trial pairs per case)

In every row `p95` is the maximum (`n < 20`). Memory and index columns list
persistent (P) then fresh (F). `index_bytes` is measured after each phase
(including runtime files such as `events-v1.rattle`, and immediately after
`sync` for `rebuild`). `fresh` and `rebuild` I/O counters are unsupported
(`null` in JSON).

| Notes | Start | Phase | n each | Persistent ms p50 / p95 | Fresh ms p50 / p95 | Peak KiB P / F | Index bytes P / F |
|---:|---|---|---:|---:|---:|---:|---:|
| 1,000 | settled | first | 6 | 21.02 / 21.32 | 25.29 / 26.34 | 10,152 / 9,784 | 315,083 / 312,255 |
| 1,000 | settled | repeat | 6 | 7.67 / 7.71 | 25.32 / 26.13 | 11,056 / 9,644 | 315,481 / 312,255 |
| 1,000 | settled | append | 3 | 19.54 / 24.32 | 32.74 / 39.70 | 6,968 / 6,040 | 316,356 / 312,255 |
| 1,000 | settled | changed | 6 | 27.98 / 28.70 | 35.67 / 41.75 | 13,520 / 11,708 | 316,750 / 312,255 |
| 1,000 | settled | repeat_changed | 6 | 7.44 / 7.61 | 35.73 / 37.67 | 13,524 / 12,152 | 317,537 / 312,255 |
| 1,000 | settled | rebuild | 3 | 34.11 / 35.85 | 35.82 / 36.48 | 10,556 / 10,700 | 315,677 / 313,646 |
| 1,000 | immediate | first | 6 | 29.63 / 31.20 | 32.76 / 33.88 | 10,936 / 10,088 | 450,689 / 449,865 |
| 1,000 | immediate | repeat | 6 | 15.88 / 16.97 | 31.49 / 32.29 | 11,280 / 10,012 | 451,475 / 449,865 |
| 1,000 | immediate | append | 3 | 29.02 / 57.83 | 28.10 / 32.26 | 7,028 / 6,112 | 451,958 / 449,865 |
| 1,000 | immediate | changed | 6 | 31.84 / 34.00 | 35.73 / 37.50 | 13,984 / 12,456 | 452,746 / 449,865 |
| 1,000 | immediate | repeat_changed | 6 | 14.83 / 15.63 | 36.13 / 37.80 | 13,984 / 12,472 | 453,534 / 449,865 |
| 1,000 | immediate | rebuild | 3 | 41.68 / 42.34 | 40.87 / 44.73 | 10,992 / 10,768 | 451,141 / 451,120 |
| 10,000 | settled | first | 6 | 222.15 / 225.77 | 226.83 / 233.93 | 32,776 / 32,296 | 3,145,562 / 3,144,584 |
| 10,000 | settled | repeat | 6 | 88.68 / 91.46 | 231.18 / 232.71 | 33,436 / 32,352 | 3,146,348 / 3,144,584 |
| 10,000 | settled | append | 3 | 43.30 / 52.20 | 78.34 / 86.12 | 7,668 / 6,980 | 3,146,831 / 3,144,584 |
| 10,000 | settled | changed | 6 | 322.79 / 335.51 | 364.88 / 391.59 | 59,832 / 51,088 | 3,147,591 / 3,144,584 |
| 10,000 | settled | repeat_changed | 6 | 79.67 / 81.71 | 351.08 / 358.70 | 59,832 / 51,260 | 3,148,409 / 3,144,584 |
| 10,000 | settled | rebuild | 3 | 322.28 / 336.45 | 332.39 / 332.68 | 49,032 / 49,064 | 3,146,148 / 3,145,965 |
| 10,000 | immediate | first | 6 | 312.73 / 313.77 | 312.53 / 316.62 | 34,788 / 34,680 | 4,503,292 / 4,482,456 |
| 10,000 | immediate | repeat | 6 | 167.83 / 169.07 | 314.11 / 320.54 | 35,908 / 34,444 | 4,504,080 / 4,482,456 |
| 10,000 | immediate | append | 3 | 62.57 / 69.39 | 45.86 / 63.63 | 7,724 / 7,096 | 4,504,563 / 4,482,456 |
| 10,000 | immediate | changed | 6 | 353.62 / 355.26 | 358.19 / 363.53 | 65,488 / 52,912 | 4,505,353 / 4,482,456 |
| 10,000 | immediate | repeat_changed | 6 | 160.69 / 162.09 | 362.74 / 374.43 | 65,488 / 52,884 | 4,506,143 / 4,482,456 |
| 10,000 | immediate | rebuild | 3 | 340.29 / 418.14 | 328.58 / 333.18 | 51,180 / 48,996 | 4,503,742 / 3,127,380 |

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
