# Sharing from a private recap

## Preview a text handoff

[export-1, “What is left out”](../../../../eval/context-export.md) asks to see the whole copy
and the writers, files and linked names that travel with it. The public pictures below carry
none of those details. To send selected observations as text instead, use the same export panel.

1. In **Briefing**, choose the project and **Review a week or a year**. Choose the period.
   With **Hide sources** off, open **Make a public picture…**, then **Prepare a text copy**.
   Picture settings and ticks apply only to pictures. No picture is made for a handoff.
2. Choose a project note and **Preview handoff**. This reads its dated observations in effect on
   the last day shown, up to today. It works even in a small vault. The recap exclusions apply.
3. Untick observations, individual sources or code references, or **Attribution** for all writer
   chains. A reference shared by several observations has one switch. Only retained observations
   contribute references. Each selected observation shows how many citations you kept and
   removed. Removing a shared source changes both counts for every observation that cites it.
   An observation with a second citation keeps that reference.
4. When a selected observation loses a citation, **Review omissions** appears under
   **Final handoff**. Choose it, then use Tab to move and Space to untick
   any affected observation whose meaning changed. The text, numbered references and UTF-8
   byte count update with each choice. A line you keep says **Some evidence omitted** if
   another reference remains, or **Evidence omitted · No citation included** if you removed
   the last one. Both labels travel with the copy and name no excluded source.
   **Copy handoff** stays disabled during review. **Apply changes** updates the selection.
   **Cancel changes** restores the exact preview from before the review. Neither copies
   anything. To drop all lines that lost their last citation at once, use
   **Omit unsupported observations** outside the review.
5. Read the entire plain text and press **Copy handoff**. The button rechecks the project, note
   and access, then passes the exact preview string to the clipboard. If the browser refuses the
   clipboard, the text can be selected by hand. **Back to pictures** discards the draft.

You can tick an observation again under **Include in the copy**. Any reference you unticked
stays off, even if its switch disappeared. Changing the references recalculates the labels.
If a fresh check finds different words or citations, the preview and observation choices
are discarded. Preview the note again and check every line. **Attribution** keeps its
previous setting for that note. If you had excluded references,
the new preview of that note starts with all references off. Choosing another note starts
a new draft.

“Unsupported” here means the selection removed all available citations. A line with no
recorded citation or only unavailable evidence gets its own explanation and stays selected
when you omit unsupported observations. Unresolved sources and missing or unresolved code
are unavailable. A changed code pin is labeled. The counts track references only. They
cannot tell whether a citation supports or contradicts a statement. Missing evidence leaves
the question open. The editor checks the references on the note and never reads their contents.

The size counts UTF-8 bytes before clipboard or paste-target conversions. No rich text, file,
note path, checksum, hidden metadata, source contents or session history is attached. Only
the text inside the preview travels. The writer switch removes structured attribution. It cannot
remove names, URLs or paths written as ordinary prose. Deselect any such observation yourself.
Wiki links and inline code pins in prose become `…`. The references below the observations come
from the server's resolved citations and code records. No link is followed. Control characters
and bidirectional controls are escaped. Ambiguous nested links, incomplete readings and mixed
revisions can prevent a handoff. The reading limits below apply.

This is a selection from one note. Other views, corrections, objections or contrary evidence
may be missing. The reader gains no project access. The copy cannot track later edits or be
revoked. A change after the last check is invisible to the tab. A manual copy bypasses that check.
Inspector's editable **Resume** draft is a separate workflow.

## A public picture of a private recap

**Question ([`eval/recap.md`](../../../../eval/recap.md)).** Can I show others how my memory grew
this week or this year, see exactly what they will get, and be sure that no note is in it?

`SharePanel` takes a person from a period to a saved file in four steps: choose, make, look,
save. `../../recap/review` opens it. It joins the [boundary](../privacy/README.md) of #691 to the
[portrait](../portrait/README.md) of #692 and the [movie](../movie/README.md) of #693, and changes
none of them.

```tsx
import { shareReader, SharePanel } from '../sharing/export';

const read = useMemo(() => shareReader(api, [scope]), [api, scope]);
<SharePanel
  session={useReadySession()}
  period={{ before: '2026-12-20', after: '2026-12-25', label: '2026-12-21 – 2026-12-27' }}
  read={read}
  exclusions={{ folders: ['people'] }}
  onClose={() => {}}
/>;
```

### What leaves in a picture, and how it is held to that

1. `read.ts` lists the notes of the recap's projects on two days, the day before the period and
   its last day, with `GET /api/session` and `GET /api/graph`. A note counts on a day when one of
   its lines was in effect then, as on the Atlas for a past day.
   Exclusions hold for a note as a whole: its path, title, categories, what it cites or links to, and the words
   and links in its text, which is read (`read`) when a note, a folder or a word is excluded.
2. `selection.ts` marks what the person ticked, less source files and exclusions, and asks
   `buildGraphExport`. Each end becomes one of three fixed templates, or nothing.
3. `art.ts` and `file.ts` take templates and no notes. There are three single pictures, nine pairs
   and nine movies, each on light or dark paper. Who made one, and from what, changes nothing.

| Kind             | File                                               | Needs                                         |
| ---------------- | -------------------------------------------------- | --------------------------------------------- |
| One picture      | `graph-portrait.png` or `.svg`                     | a vault with ten notes that count, at the end |
| Before and after | `graph-before-after.png` or `.svg`                 | such a vault at each end                      |
| Movie            | `graph-timelapse.webm`, else `graph-timelapse.png` | such a vault at each end                      |

- **Nothing is ticked at first.** A kind that cannot be made is refused in words. No other kind,
  screenshot or raw data takes its place. The one fallback is the movie's own closing picture, made
  from the same templates, and the preview says why.
- **The notes are listed again twice:** when the selection is approved, before anything is drawn,
  and when Save is pressed. If the viewer, the reach, a day, which notes count or what the list says
  of one of them (title, path, numbers of lines, categories) differs, or the server cannot say, the
  file is dropped. Nothing is saved.
- **Both ends, or nothing.** While either listing is not whole, no kind can be made.
- **It cannot be saved before it is seen.** Save works once the drawing is on the page.
- **The preview is the file.** A PNG is decoded from the bytes that Save hands over. An SVG is shown
  as its own elements. The app's content security policy plays no `blob:` video, so the movie is
  drawn by the code and the plan that made it, with a slider.
- **Nothing is asked for as somebody else.** The first session that is not of the viewer ends the
  look, before any list or text, and the file is dropped.
- **Another project, viewer, reach, period or exclusion starts it again.** `onSession` tells the page
  whose session each look was answered for.
- **One file in memory.** Discard, Back, Cancel and any change stop the work and let go of the file,
  the canvases and the encoder. A saved file is held for ten more seconds for the browser's
  download.

### Limits of the public picture

- The dots are made up. The renderer prints "6 nodes / 6 links" for a size of 10–49, and lays the
  ring out in its own way, as a closed loop that is not a circle. The panel says so.
- A size can still tell something, and a pair or a movie says whether a memory crossed 50 or 200
  notes in the period. Several exports side by side say more. See the boundary's README.
- The start of the period is worked out from what the server knows today. A note removed since is
  in neither end, and one whose lines give no date counts at neither.
- The steps of the movie are evenly spaced and made up. They say nothing about when notes came.
- A change on the server between the last look and the download is not seen. A copy that was saved
  cannot be called back.
- The server says whose session it is, and no list or text says it again. When the session becomes
  somebody else's while a listing runs, the calls up to the next look at the session are made as
  that person. The answer is dropped.
- A vault can stay ticked when its access ended while a listing failed and has come back since. The
  form shows the tick, and nothing is made without a new approval.
- A listing longer than 50 pages (10,000 notes in one project) is called incomplete.
- While a note, a folder or a word is excluded, at most 400 notes are read, and 2,000 lines of
  each. The others do not count, nor does a note with a link to what is not in the project's
  lists, since nobody can tell what is behind it. The form says how many. A server that keeps a
  trace of reads has these in it too.
- A category is held against the lines in effect at either end.
- An edit of a counted note that changes nothing its list says is not a difference. Nothing of the
  text is in the file.

## Check it

```sh
cd ui && npm ci && npx playwright install chromium-headless-shell
npm test -- src/sharing/export src/recap/review
```
