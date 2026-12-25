# Public launch rehearsal · 25 December 2026

**HOLD the Atlas launch.** Public 0.1.0 passed the write, correction and
recall calls behind steps 3 and 4 of the quickstart. It cannot open the map
shown in the demo. Keep Atlas labelled as a preview, managed hosting closed
and the film in private review. The
[technical article](../rattle-story/README.md) has an independent decision.
This dry run authorizes no publication, outreach or collection of contacts.

## What a new visitor could do

We tested the [Pages source at 507521e6d](https://github.com/bigthonk/exograph/tree/507521e6db7d1e1de1cd834e4e333f1f49af0afd/site)
locally in Chromium. We simulated two viewports, 390 × 844 with touch and
1280 × 800 with Enter. Each passed with JavaScript on and off, four runs
in all. Reduced motion was on throughout. [Repeat the checks](run.md).

1. **Open the preview.** The social image decoded and its link opened the
   homepage. The description says “fictional handoff” and the still labels the
   reader as simulated. We used the exported metadata, without a social service.
2. **Follow the evidence.** In Atlas, Relay found Alice’s Friday correction.
   The Rollout call explains why Thursday was too early. Without scripts,
   the text gives both dates, the reason, the new reader and an install link.
   With scripts we also completed the separate simulated replay, where Scout’s
   guess about the review remains unconfirmed. Only this second demo showed
   “Handoff complete”, the [scorecard](../../../eval/launch_metrics/README.md)
   event. Atlas visits alone cannot count for it.
3. **Install and ask again.** From the install section we followed Quickstart.
   We fetched fresh files from GitHub’s public `releases/latest/download` and the
   [Actions review artifact](https://github.com/bigthonk/exograph/actions/runs/51800171041).
   The Quickstart installer matched the latest installer byte for byte.
   Both sets matched their pinned checksums. Each installer ran against local
   copies in a separate empty home on Linux x86-64. Both printed `exograph 0.1.0`.
   The Actions artifact requires sign-in. We did not run Quickstart’s separate
   clone and source build for Atlas.

   | Download | Installed result | SHA-256 of the Linux x86-64 archive |
   | --- | --- | --- |
   | [Public v0.1.0](https://github.com/bigthonk/exograph/releases/tag/v0.1.0) | Recall passed. `ui` and `demo` both unknown | `818dbeb7da3e01b9429b8432844cfff0cabf5f85afd4a42a1b214e3672bdadd0` |
   | [Portable candidate d4fd63442](../release-review/candidate.json) | Recall passed. `demo` returned Friday and Atlas found one Kestrel note | `077900a4c431c7fda607699249aa6f15aeede33877fc77fa8704233b59ad2a4b` |

   Separate processes wrote Thursday 3 June 2027 and its replacement, Friday
   4 June. After sync, a fresh search for just Kestrel linked Thursday to Friday.
   The detailed read credited Alice through Claude Code. Deleting the disposable
   index and rebuilding gave the same hits and text. Both checks used
   `exograph call` directly. We skipped client registration on the public
   release and simulated it in the extra candidate walkthrough. No person
   was timed and no model ran.
4. **Report friction.** “Report a problem” leads to public Issues. It skips the
   [five questions](../community/feedback.md). We checked their prefilled link
   offline and tried this response on paper — “Linux, public release. I found
   Friday but stopped at step 5 because ui was unknown. I went back to the
   browser sample.” No post. Strip paths, tokens, personal notes and screenshots.
   Never attach a vault. Use [private disclosure](../../../SECURITY.md) for
   security reports.
5. **Consider hosting.** Early access distinguishes free local use, a self-hosted
   preview and a possible managed service. The address and submit controls were
   disabled. The page declares `connect-src 'none'`. The journey sent no request
   to an intake service and recorded no signup or expression of interest.

## Who can clear each hold

| Owner | What remains |
| --- | --- |
| Quickstart maintainer | In a disposable setup, check client registration against the public installer and run the documented source build from a fresh clone. Verify the registered root and the map before recommending those routes. |
| Release owner | [All four platforms are on hold](../release-review/README.md). Give the rewrite its own version and matching notes, resolve the inconsistent Intel Mac upgrade and repeat the full review on fresh archives. The candidate predates [the first-step fix](https://github.com/bigthonk/exograph/pull/817). After separate publication approval, verify the actual public downloads and tap before claiming availability. On mismatch stop promotion and use the [rollback](../release-review/README.md#rollback). |
| Site owner and human privacy reviewer | Automated preflight without private words returned 3 twice. Atlas had 10 assets, zero problems and four pending reviews (two screenshots, still and icon). The social card had zero problems and one pending review. Use the [private word list and visual checklist](../../../scripts/launch-privacy/README.md) on the exact bytes. Require exit 0 and owner approval. Confirm the live preview and fallback on a real phone. |
| Film owner | The [film](../../../demo/atlas-film/exports/README.md) is a separate preview from `197d181dd`. Only its inventory and story were checked here. Verify the original files, captions, posters and transcripts, watch both cuts silently on a phone and complete the private frame review. Keep the static text route available. |
| Community maintainer | Before directing testers to Issues, make the redaction advice easy to find. Review the [welcome and response targets](../community/README.md), check both forms without sending and decide whether to pin the welcome. |
| Hosting operator and owner | No approved private destination or deletion test is recorded in [settings](../../../site/early-access/settings.js). **Do not advertise a waitlist.** Record operator approval, access, storage, consent, retention and deletion contact. Pass the [retry, deletion and expiry drill](../../../site/early-access/README.md#before-it-opens) with invented data before any separate decision to open. |

## Checkpoints if the owner proceeds

Use the [synthetic calendar](../../../eval/launch_metrics/fixture/report.md) for
practice. There is no scheduled launch. Shift the dates together when a day is chosen.
At any point, pause immediately on data loss, exposure or collection outside
the [protocol](../../../eval/launch_metrics/PROTOCOL.md). Collection itself needs approval.

- **Day 1, 1 March 2027.** The release and site owners compare the live revision,
  card, labels and links with the approved export. Repeat both screen sizes,
  fallback, fresh installation and corrected recall. Check Issues, private disclosure
  and the closed form. Stop on a wrong download.
- **Every week.** Triage [twice a week](../community/triage.md), reproduce friction
  with invented notes and assign any follow-up. Review voluntary,
  approved aggregates by channel and mature cohort. Separate downloads from
  confirmed installs, shown recall from reports, and repeat use from hosting
  interest. Keep unknowns. Use the [weekly rules](../../../eval/launch_metrics/DECISION.md)
  with thresholds agreed before day 1. If a change is needed, pick one and
  name its owner.
- **Day 30, 30 March 2027.** The owner records a provisional decision to continue,
  change or pause, with denominators and missing evidence. The invented day-30
  report has only eight reuse answers in mature weeks 1–2, too few to call success.
  Read the last sources on 31 March. Revisit the decision on 1 April (day 32)
  with the report through day 31, then on 16 April (day 47) through day 46.
  No real demand can be inferred from the exercise.
