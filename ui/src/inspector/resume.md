# Check a handoff before copying

In Inspector, select a note and a day, then open **Resume**. Use **Limit to text**
or the byte budget to narrow the draft. Edit **Handoff Markdown** as needed.
**Copy Markdown** checks the citations that fit when the draft was generated.
Removing a citation by hand keeps it in the check. Adding one by hand does
not add it to the check.

If someone corrects a decision in another note, the selected note can keep
the same checksum. Resume follows visible incoming `supersedes` links within
the same vault, including corrections to corrections. It reads just the
referenced lines outside the selected note. The warning shows their wording,
provenance and dates. Starts are inclusive and ends exclusive. A change that
ends before its start is a withdrawal. A future change or a guess warrants
review too. Resume does not decide which wording to use.

The warning leaves the clipboard and your edits alone. Review the text, edit
if needed, then choose **Confirm copy** (or **Copy Markdown** again after an
edit). Confirmation checks again. If the evidence still matches, it copies
exactly the displayed draft, without adding the warning or linked text.

Citations and corrections share a limit of 64 distinct line IDs across notes.
Resume checks at most 64 correction links in total and one page of up to
50 incoming relations per line. A partial page, missing correction,
unknown correction dates, access loss or a limit hit leaves the check
incomplete. Retry when available. To check fewer citations, save any edits
before using **Reset draft** and narrowing the selection.

Only visible, resolved links count. A successful check cannot establish that
there are no unlinked changes, validate free-form edits or rule out a write
after a read. Switching projects or viewers cancels a pending check.
