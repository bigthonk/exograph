# Compare two corrections in Inspector

Select a correction or the line where the replacements split. Below 1100 pixels,
press Enter on the selected line or choose **Why this line**. In the panel or
drawer, open **Compare corrections**. Tab through **First correction** and
**Second correction** and choose a different line in each. If you selected a
correction, it starts in the first box. At an original observation, choose both.

The choices include visible corrections in this note and corrections connected
to the selected line in readable notes of the same vault. For a fork across
notes, start at the fork or on either branch. To see lines that held on a
particular day, set **As of** before comparing. The search can pass through
an ended observation to find a competing correction that still held that day.
**Now** lists the whole history.

**Last shared observation** links to the most recent common line by replacement
order. Each side links to the correction and any intermediate lines leading back
to a shared observation. A link keeps the day unless the observation falls
outside it, in which case it says **open at Now**. Close the comparison with
the same button. The ordinary **Replacement** chain stays available. Escape
closes the drawer and returns focus to its opener.

Only resolved `supersedes` pointers count. Words, line ids in different notes,
dates, citations and endorsements cannot establish a shared observation or say
which correction to use. One chain may have several roots. If several shared
lines are independent, the comparison lists them all. If one correction replaces
the other, they are on the same chain.

**No shared observation in these chains.** Both traces finished without meeting.
An unresolved pointer, an unreadable or changed note, a cycle or a limit leaves
the question open. Finding choices and tracing a pair each follow at most 32
replacement links and make at most 32 reads, including pages. When some choices
are missing, you can still compare two available lines. Close and reopen to
retry. If a refresh fails because of a network error, rate limit or server
error, the last complete reading stays on screen with a warning. If the server
refuses the read or cannot find the note, the comparison becomes unavailable
until the note can be read again. A fresh reading checks the choices again.
The comparison cannot account for unlinked edits or changes after a read.
