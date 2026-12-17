# Records demo/tour as demo/media/tour.gif. Run it with demo/media/render,
# which seeds demo/.root first if needed. Needs vhs (github.com/charmbracelet/vhs).
#
# Each step stays on screen for 5 s (--pace 5): 11 steps, then the scorecard, about 66 s
# in all. 120 columns gives the tour its two columns (it needs 100 or more); 32 rows fits
# its tallest step, 3a, at 30 rows.

Output demo/media/tour.gif

Set Shell "bash"
Set Columns 120
Set Rows 32
Set FontSize 16
Set Padding 16
Set Theme "Dracula"
Set Framerate 10
Set TypingSpeed 25ms
Set CursorBlink false
Set WaitTimeout 120s

Hide
Type "export PS1='$ '; unset NO_COLOR; clear"
Enter
Show

Type "demo/tour --pace 5 --clear --width 120"
Sleep 600ms
Enter

# The tour ends with its summary line under the scorecard.
Wait+Screen /\d+ calls, \d+ checks/
Sleep 9s
