# Results: context spent on corrections and disputes

Written by `report.py` from `results.json`. Do not edit. [README.md](README.md) says what is counted.

- Binary: `exograph 0.1.0`, sha256 `4cd83168baf54bb4c6b51952647a8f61f8c2637f65e63f13819ec8624c5bbeee`, built from `188423be6` (as given, not checked)
- Question: For how many days are finished exports kept, who says so, and is that settled?
- Query `exports kept` on 2026-12-15, reader `--as agent:relay --for person:dee`

## What the model sees

Bytes, measured. The final context is the sum of the three columns before it.

| History | Route | Tool calls | Definitions | Calls | Results | Final context |
| --- | --- | --- | --- | --- | --- | --- |
| settled, 1 | raw, line by line | 5 | 12,718 | 594 | 24,562 | 37,874 |
| settled, 1 | raw, whole notes | 7 | 12,718 | 564 | 9,661 | 22,943 |
| settled, 1 | current-answer JSON | 1 | 12,718 | 188 | 7,228 | 20,134 |
| settled, 1 | compact projection | 1 | 12,718 | 230 | 622 | 13,570 |
| settled, 10 | raw, line by line | 14 | 12,718 | 1,656 | 39,737 | 54,111 |
| settled, 10 | raw, whole notes | 7 | 12,718 | 564 | 13,639 | 26,921 |
| settled, 10 | current-answer JSON | 1 | 12,718 | 188 | 20,727 | 33,633 |
| settled, 10 | compact projection | 1 | 12,718 | 230 | 635 | 13,583 |
| settled, 100 | raw, line by line | 104 | 12,718 | 12,310 | 197,021 | 222,049 |
| settled, 100 | raw, whole notes | 7 | 12,718 | 564 | 55,377 | 68,659 |
| settled, 100 | current-answer JSON | 1 | 12,718 | 188 | 156,426 | 169,332 |
| settled, 100 | compact projection | 1 | 12,718 | 230 | 627 | 13,575 |
| disputed, 1 | raw, line by line | 7 | 12,718 | 815 | 26,956 | 40,489 |
| disputed, 1 | raw, whole notes | 9 | 12,718 | 762 | 11,391 | 24,871 |
| disputed, 1 | current-answer JSON | 1 | 12,718 | 188 | 8,539 | 21,445 |
| disputed, 1 | compact projection | 1 | 12,718 | 230 | 1,231 | 14,179 |
| disputed, 10 | raw, line by line | 16 | 12,718 | 1,877 | 42,129 | 56,724 |
| disputed, 10 | raw, whole notes | 9 | 12,718 | 762 | 15,368 | 28,848 |
| disputed, 10 | current-answer JSON | 1 | 12,718 | 188 | 22,038 | 34,944 |
| disputed, 10 | compact projection | 1 | 12,718 | 230 | 1,244 | 14,192 |
| disputed, 100 | raw, line by line | 106 | 12,718 | 12,531 | 199,428 | 224,677 |
| disputed, 100 | raw, whole notes | 9 | 12,718 | 762 | 57,111 | 70,591 |
| disputed, 100 | current-answer JSON | 1 | 12,718 | 188 | 157,739 | 170,645 |
| disputed, 100 | compact projection | 1 | 12,718 | 230 | 1,238 | 14,186 |
| unconfirmed, 1 | raw, line by line | 7 | 12,718 | 815 | 27,352 | 40,885 |
| unconfirmed, 1 | raw, whole notes | 9 | 12,718 | 762 | 11,572 | 25,052 |
| unconfirmed, 1 | current-answer JSON | 1 | 12,718 | 188 | 8,693 | 21,599 |
| unconfirmed, 1 | compact projection | 1 | 12,718 | 230 | 2,051 | 14,999 |
| unconfirmed, 10 | raw, line by line | 16 | 12,718 | 1,877 | 42,527 | 57,122 |
| unconfirmed, 10 | raw, whole notes | 9 | 12,718 | 762 | 15,550 | 29,030 |
| unconfirmed, 10 | current-answer JSON | 1 | 12,718 | 188 | 22,192 | 35,098 |
| unconfirmed, 10 | compact projection | 1 | 12,718 | 230 | 2,103 | 15,051 |
| unconfirmed, 100 | raw, line by line | 106 | 12,718 | 12,531 | 199,826 | 225,075 |
| unconfirmed, 100 | raw, whole notes | 9 | 12,718 | 762 | 57,294 | 70,774 |
| unconfirmed, 100 | current-answer JSON | 1 | 12,718 | 188 | 157,893 | 170,799 |
| unconfirmed, 100 | compact projection | 1 | 12,718 | 230 | 2,613 | 15,561 |

## What the compact projection saves

Final context, in bytes. Both sides of each comparison gave the state and citations of the key, but for one thing: raw, whole notes does not tell on whose behalf a line was written.

| History | Against the shortest raw route | Against the current-answer JSON |
| --- | --- | --- |
| settled, 1 | 9,373 (41%) | 6,564 (33%) |
| settled, 10 | 13,338 (50%) | 20,050 (60%) |
| settled, 100 | 55,084 (80%) | 155,757 (92%) |
| disputed, 1 | 10,692 (43%) | 7,266 (34%) |
| disputed, 10 | 14,656 (51%) | 20,752 (59%) |
| disputed, 100 | 56,405 (80%) | 156,459 (92%) |
| unconfirmed, 1 | 10,053 (40%) | 6,600 (31%) |
| unconfirmed, 10 | 13,979 (48%) | 20,047 (57%) |
| unconfirmed, 100 | 55,213 (78%) | 155,238 (91%) |

## What the server does for it

Not in the model's context on the last two routes.

| History | Route | `search` | `read` | `links` | Calls | Bytes returned |
| --- | --- | --- | --- | --- | --- | --- |
| settled, 1 | raw, line by line | 2 | 2 | 1 | 5 | 24,562 |
| settled, 1 | raw, whole notes | 1 | 5 | 1 | 7 | 9,661 |
| settled, 1 | current-answer JSON | 28 | 20 | 4 | 52 | 103,346 |
| settled, 1 | compact projection | 28 | 20 | 4 | 52 | 103,346 |
| settled, 10 | raw, line by line | 2 | 11 | 1 | 14 | 39,737 |
| settled, 10 | raw, whole notes | 1 | 5 | 1 | 7 | 13,639 |
| settled, 10 | current-answer JSON | 28 | 38 | 22 | 88 | 191,912 |
| settled, 10 | compact projection | 28 | 38 | 22 | 88 | 191,912 |
| settled, 100 | raw, line by line | 2 | 101 | 1 | 104 | 197,021 |
| settled, 100 | raw, whole notes | 1 | 5 | 1 | 7 | 55,377 |
| settled, 100 | current-answer JSON | 28 | 218 | 202 | 448 | 1,080,520 |
| settled, 100 | compact projection | 28 | 218 | 202 | 448 | 1,080,520 |
| disputed, 1 | raw, line by line | 2 | 3 | 2 | 7 | 26,956 |
| disputed, 1 | raw, whole notes | 1 | 6 | 2 | 9 | 11,391 |
| disputed, 1 | current-answer JSON | 28 | 24 | 6 | 58 | 110,372 |
| disputed, 1 | compact projection | 28 | 24 | 6 | 58 | 110,372 |
| disputed, 10 | raw, line by line | 2 | 12 | 2 | 16 | 42,129 |
| disputed, 10 | raw, whole notes | 1 | 6 | 2 | 9 | 15,368 |
| disputed, 10 | current-answer JSON | 28 | 42 | 24 | 94 | 198,934 |
| disputed, 10 | compact projection | 28 | 42 | 24 | 94 | 198,934 |
| disputed, 100 | raw, line by line | 2 | 102 | 2 | 106 | 199,428 |
| disputed, 100 | raw, whole notes | 1 | 6 | 2 | 9 | 57,111 |
| disputed, 100 | current-answer JSON | 28 | 222 | 204 | 454 | 1,087,492 |
| disputed, 100 | compact projection | 28 | 222 | 204 | 454 | 1,087,492 |
| unconfirmed, 1 | raw, line by line | 2 | 3 | 2 | 7 | 27,352 |
| unconfirmed, 1 | raw, whole notes | 1 | 6 | 2 | 9 | 11,572 |
| unconfirmed, 1 | current-answer JSON | 28 | 24 | 6 | 58 | 112,302 |
| unconfirmed, 1 | compact projection | 28 | 24 | 6 | 58 | 112,302 |
| unconfirmed, 10 | raw, line by line | 2 | 12 | 2 | 16 | 42,527 |
| unconfirmed, 10 | raw, whole notes | 1 | 6 | 2 | 9 | 15,550 |
| unconfirmed, 10 | current-answer JSON | 28 | 42 | 24 | 94 | 200,868 |
| unconfirmed, 10 | compact projection | 28 | 42 | 24 | 94 | 200,868 |
| unconfirmed, 100 | raw, line by line | 2 | 102 | 2 | 106 | 199,826 |
| unconfirmed, 100 | raw, whole notes | 1 | 6 | 2 | 9 | 57,294 |
| unconfirmed, 100 | current-answer JSON | 28 | 222 | 204 | 454 | 1,089,058 |
| unconfirmed, 100 | compact projection | 28 | 222 | 204 | 454 | 1,089,058 |

## The largest avoidable costs

Bytes that can go with the same verified answer, for each history. The steps on the JSON are taken in the order of `project.py`, so they add up. The raw row is the whole difference between the two raw routes: one more search, both of them detailed, and a read for each line.

| Cost | settled, 1 | settled, 10 | settled, 100 | disputed, 1 | disputed, 10 | disputed, 100 | unconfirmed, 1 | unconfirmed, 10 | unconfirmed, 100 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| raw: line by line, not whole notes | 14,931 | 27,190 | 153,390 | 15,618 | 27,876 | 154,086 | 15,833 | 28,092 | 154,301 |
| JSON: settled history | 921 | 10,238 | 103,583 | 921 | 10,238 | 103,583 | 922 | 10,239 | 103,584 |
| JSON: indentation | 2,202 | 6,220 | 46,601 | 2,590 | 6,608 | 46,989 | 2,641 | 6,659 | 47,040 |
| JSON: leads | 3,002 | 3,153 | 5,134 | 3,002 | 3,153 | 5,134 | 0 | 0 | 0 |
| JSON: fields | 481 | 481 | 481 | 795 | 795 | 795 | 3,079 | 3,191 | 4,656 |

### Where the bytes of a long history are

The current-answer JSON of `settled, 100`, by field over all 104,447 bytes of the lines it lists, without indentation:

| Field | Bytes | Share |
| --- | --- | --- |
| sources | 20,968 | 20% |
| quote | 18,262 | 17% |
| checksum | 8,484 | 8% |
| by | 7,777 | 7% |
| replaced_by | 6,216 | 6% |
| replaces | 5,913 | 6% |
| id | 5,151 | 5% |
| ended | 4,400 | 4% |
| note | 3,535 | 3% |
| (framing) | 2,322 | 2% |
| category | 2,321 | 2% |
| written | 2,222 | 2% |
| provenance | 2,121 | 2% |
| from | 1,919 | 2% |
| has_source | 1,717 | 2% |
| to | 1,709 | 2% |
| unsourced | 1,616 | 2% |
| contradicts | 1,616 | 2% |
| endorsed_by | 1,616 | 2% |
| vault | 1,313 | 1% |
| anchors | 1,212 | 1% |
| copies | 1,111 | 1% |
| line | 926 | 1% |

The results of the raw routes on the same history, by tool and field:

| Part | raw, line by line | raw, whole notes |
| --- | --- | --- |
| read.lines | 89,513 | 0 |
| search.hits | 45,793 | 13,561 |
| read.superseded | 21,150 | 19,764 |
| read.text | 18,363 | 20,134 |
| read.loc | 15,992 | 671 |
| read.truncated | 1,717 | 85 |
| read.vaults | 1,616 | 80 |
| read.drift | 1,010 | 50 |
| links.edges | 883 | 883 |
| (framing) | 819 | 39 |
| search.vaults | 86 | 43 |
| links.vaults | 43 | 43 |
| search.more | 24 | 12 |
| links.more | 12 | 12 |

## Shortcuts that are no savings

Each looks right on a settled history and gives one answer to a dispute.

| History | Shortcut | Result bytes | State it gives | Checked against the key |
| --- | --- | --- | --- | --- |
| settled, 1 | only the first claim | 567 | current | agrees |
| settled, 1 | only the first two links | 9,661 | current | agrees |
| settled, 10 | only the first claim | 579 | current | agrees |
| settled, 10 | only the first two links | 13,639 | current | agrees |
| settled, 100 | only the first claim | 570 | current | agrees |
| settled, 100 | only the first two links | 55,377 | current | agrees |
| disputed, 1 | only the first claim | 567 | current | refused: state is current, not disputed; reason is None, not contradiction; holds: reviews/audit.md line 6 is missing or wrongly cited |
| disputed, 1 | only the first two links | 9,768 | current | refused: state is current, not disputed; reason is None, not contradiction; holds: reviews/audit.md line 6 is missing or wrongly cited |
| disputed, 10 | only the first claim | 579 | current | refused: state is current, not disputed; reason is None, not contradiction; holds: reviews/audit.md line 6 is missing or wrongly cited |
| disputed, 10 | only the first two links | 13,745 | current | refused: state is current, not disputed; reason is None, not contradiction; holds: reviews/audit.md line 6 is missing or wrongly cited |
| disputed, 100 | only the first claim | 570 | current | refused: state is current, not disputed; reason is None, not contradiction; holds: reviews/audit.md line 6 is missing or wrongly cited |
| disputed, 100 | only the first two links | 55,483 | current | refused: state is current, not disputed; reason is None, not contradiction; holds: reviews/audit.md line 6 is missing or wrongly cited |
| unconfirmed, 1 | only the first claim | 32 | unknown | refused: reason is None, not unconfirmed_replacement; replaced: projects/export-service.md line 17 is missing or wrongly cited; unconfirmed: reviews/audit.md line 6 is missing or wrongly cited |
| unconfirmed, 1 | only the first two links | 11,232 | unknown | agrees |
| unconfirmed, 10 | only the first claim | 32 | unknown | refused: reason is None, not unconfirmed_replacement; replaced: projects/export-service.md line 26 is missing or wrongly cited; unconfirmed: reviews/audit.md line 6 is missing or wrongly cited |
| unconfirmed, 10 | only the first two links | 15,210 | unknown | agrees |
| unconfirmed, 100 | only the first claim | 32 | unknown | refused: reason is None, not unconfirmed_replacement; replaced: projects/export-service.md line 116 is missing or wrongly cited; unconfirmed: reviews/audit.md line 6 is missing or wrongly cited |
| unconfirmed, 100 | only the first two links | 56,952 | unknown | agrees |

## Timing

Milliseconds, median (fastest to slowest) of 3 runs one after another on a shared Linux machine with 64 CPUs, Python 3.12.3. The total of a raw route runs from starting the server to its last answer. That of the other two is the whole command, with starting Python and the pipe. Each run gave the model just what the checked run gave. The time in tool calls of these two is from another run of the client without the command. The calls of the command itself are not seen: if it had to ask again it would wait half a second first, which would show in the slowest time. No model is in any of this, nor the 7 seconds that the client waits by default between its two passes (`--settle 0`).

| History | Route | Total | In tool calls |
| --- | --- | --- | --- |
| settled, 1 | raw, line by line | 59 (59 to 60) | 6 (5 to 7) |
| settled, 1 | raw, whole notes | 58 (58 to 60) | 5 (5 to 7) |
| settled, 1 | current-answer JSON | 336 (329 to 344) | 37 (36 to 52) |
| settled, 1 | compact projection | 345 (332 to 356) | 37 (36 to 52) |
| settled, 10 | raw, line by line | 64 (64 to 69) | 11 (10 to 15) |
| settled, 10 | raw, whole notes | 59 (58 to 61) | 6 (5 to 8) |
| settled, 10 | current-answer JSON | 368 (363 to 408) | 61 (60 to 88) |
| settled, 10 | compact projection | 370 (364 to 397) | 61 (60 to 88) |
| settled, 100 | raw, line by line | 144 (144 to 194) | 85 (85 to 135) |
| settled, 100 | raw, whole notes | 64 (64 to 68) | 10 (10 to 14) |
| settled, 100 | current-answer JSON | 789 (788 to 796) | 376 (374 to 584) |
| settled, 100 | compact projection | 813 (789 to 816) | 376 (374 to 584) |
| disputed, 1 | raw, line by line | 60 (60 to 60) | 6 (6 to 7) |
| disputed, 1 | raw, whole notes | 59 (59 to 59) | 6 (6 to 6) |
| disputed, 1 | current-answer JSON | 337 (336 to 339) | 41 (40 to 41) |
| disputed, 1 | compact projection | 340 (340 to 348) | 41 (40 to 41) |
| disputed, 10 | raw, line by line | 66 (66 to 66) | 12 (11 to 12) |
| disputed, 10 | raw, whole notes | 60 (60 to 60) | 6 (6 to 6) |
| disputed, 10 | current-answer JSON | 368 (366 to 376) | 63 (63 to 64) |
| disputed, 10 | compact projection | 375 (372 to 379) | 63 (63 to 64) |
| disputed, 100 | raw, line by line | 146 (145 to 149) | 87 (86 to 90) |
| disputed, 100 | raw, whole notes | 66 (66 to 66) | 12 (12 to 12) |
| disputed, 100 | current-answer JSON | 802 (802 to 806) | 380 (377 to 380) |
| disputed, 100 | compact projection | 800 (799 to 804) | 380 (377 to 380) |
| unconfirmed, 1 | raw, line by line | 60 (60 to 61) | 6 (6 to 7) |
| unconfirmed, 1 | raw, whole notes | 59 (59 to 59) | 6 (6 to 6) |
| unconfirmed, 1 | current-answer JSON | 339 (336 to 344) | 39 (39 to 40) |
| unconfirmed, 1 | compact projection | 340 (337 to 345) | 39 (39 to 40) |
| unconfirmed, 10 | raw, line by line | 66 (66 to 66) | 12 (12 to 12) |
| unconfirmed, 10 | raw, whole notes | 60 (60 to 60) | 6 (6 to 6) |
| unconfirmed, 10 | current-answer JSON | 374 (361 to 380) | 63 (62 to 65) |
| unconfirmed, 10 | compact projection | 382 (370 to 404) | 63 (62 to 65) |
| unconfirmed, 100 | raw, line by line | 146 (145 to 148) | 87 (87 to 89) |
| unconfirmed, 100 | raw, whole notes | 66 (66 to 66) | 12 (12 to 12) |
| unconfirmed, 100 | current-answer JSON | 800 (797 to 804) | 380 (379 to 384) |
| unconfirmed, 100 | compact projection | 804 (803 to 813) | 380 (379 to 384) |

## Estimated tokens

**Not measured.** No tokenizer and no model was run: this is bytes divided by 4, rounded up. It has no place beside the tokens of the paid runs (`docs/EVAL.md`).

| History | Route | Definitions | Calls | Results | Final context |
| --- | --- | --- | --- | --- | --- |
| settled, 1 | raw, line by line | ~3,180 | ~149 | ~6,141 | ~9,469 |
| settled, 1 | raw, whole notes | ~3,180 | ~141 | ~2,416 | ~5,736 |
| settled, 1 | current-answer JSON | ~3,180 | ~47 | ~1,807 | ~5,034 |
| settled, 1 | compact projection | ~3,180 | ~58 | ~156 | ~3,393 |
| settled, 10 | raw, line by line | ~3,180 | ~414 | ~9,935 | ~13,528 |
| settled, 10 | raw, whole notes | ~3,180 | ~141 | ~3,410 | ~6,731 |
| settled, 10 | current-answer JSON | ~3,180 | ~47 | ~5,182 | ~8,409 |
| settled, 10 | compact projection | ~3,180 | ~58 | ~159 | ~3,396 |
| settled, 100 | raw, line by line | ~3,180 | ~3,078 | ~49,256 | ~55,513 |
| settled, 100 | raw, whole notes | ~3,180 | ~141 | ~13,845 | ~17,165 |
| settled, 100 | current-answer JSON | ~3,180 | ~47 | ~39,107 | ~42,333 |
| settled, 100 | compact projection | ~3,180 | ~58 | ~157 | ~3,394 |
| disputed, 1 | raw, line by line | ~3,180 | ~204 | ~6,739 | ~10,123 |
| disputed, 1 | raw, whole notes | ~3,180 | ~191 | ~2,848 | ~6,218 |
| disputed, 1 | current-answer JSON | ~3,180 | ~47 | ~2,135 | ~5,362 |
| disputed, 1 | compact projection | ~3,180 | ~58 | ~308 | ~3,545 |
| disputed, 10 | raw, line by line | ~3,180 | ~470 | ~10,533 | ~14,181 |
| disputed, 10 | raw, whole notes | ~3,180 | ~191 | ~3,842 | ~7,212 |
| disputed, 10 | current-answer JSON | ~3,180 | ~47 | ~5,510 | ~8,736 |
| disputed, 10 | compact projection | ~3,180 | ~58 | ~311 | ~3,548 |
| disputed, 100 | raw, line by line | ~3,180 | ~3,133 | ~49,857 | ~56,170 |
| disputed, 100 | raw, whole notes | ~3,180 | ~191 | ~14,278 | ~17,648 |
| disputed, 100 | current-answer JSON | ~3,180 | ~47 | ~39,435 | ~42,662 |
| disputed, 100 | compact projection | ~3,180 | ~58 | ~310 | ~3,547 |
| unconfirmed, 1 | raw, line by line | ~3,180 | ~204 | ~6,838 | ~10,222 |
| unconfirmed, 1 | raw, whole notes | ~3,180 | ~191 | ~2,893 | ~6,263 |
| unconfirmed, 1 | current-answer JSON | ~3,180 | ~47 | ~2,174 | ~5,400 |
| unconfirmed, 1 | compact projection | ~3,180 | ~58 | ~513 | ~3,750 |
| unconfirmed, 10 | raw, line by line | ~3,180 | ~470 | ~10,632 | ~14,281 |
| unconfirmed, 10 | raw, whole notes | ~3,180 | ~191 | ~3,888 | ~7,258 |
| unconfirmed, 10 | current-answer JSON | ~3,180 | ~47 | ~5,548 | ~8,775 |
| unconfirmed, 10 | compact projection | ~3,180 | ~58 | ~526 | ~3,763 |
| unconfirmed, 100 | raw, line by line | ~3,180 | ~3,133 | ~49,957 | ~56,269 |
| unconfirmed, 100 | raw, whole notes | ~3,180 | ~191 | ~14,324 | ~17,694 |
| unconfirmed, 100 | current-answer JSON | ~3,180 | ~47 | ~39,474 | ~42,700 |
| unconfirmed, 100 | compact projection | ~3,180 | ~58 | ~654 | ~3,891 |
