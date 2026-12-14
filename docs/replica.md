# replica in the Overview

replica's wake reports and its digest, each a group of the
[Overview](overview.md) in hill-ops's panel. Moved from overview.md word
for word when it passed 15 KB (work/171).

## replica's reports

Right after the sync's lines come replica's wake reports you haven't
read, where the folder has `scan`, whichever projects are zoomed: a
report is about the whole folder. palace reads them from
`~/.local/state/replica/reports.jsonl`, or on another machine from the copy
sync makes, `reports-<machine>.jsonl`, as it reads the scan's file. A heading
sums them up, *◆ replica 20:57: 2 your turn · 1 Decide · 1 done · 1 🤍 ·
3 unread*, with the newest report's time. Under it, a line for each
item that became your turn, with its why (*□ hill 126 reports.jsonl
24/1 due⏳*), each dead job (🤍), item done (✓), stuck repo (⚠) and new
Decide (❓, its line cut short, the whole of it in the line's help),
across the unread reports, the newest first; an item named twice shows
its newest why. What a report says you just did (items left, Decides
answered) doesn't show, and nor does a stuck repo the sync's own lines
show already. At most 8 lines; the heading's help counts the rest.

A your-turn line, here or in the digest's `pierre` list, starts and ends
as the list draws its item now, not as the report said (work item 189):
its session's ★ and its status's glyph, then *due⏳* or *go* in ready's
colour while it's your turn, a machine's dim *run⏳* once it's theirs, and
no mark once it's nobody's. An item palace can't read gets neither. So
the group and the list never say your turn differently, and the mark
stays whichever program writes the report.

Picking the heading marks every unread report read, and the group goes.
Picking one of its lines selects its item, as any pick does, and the
line turns dim; the group stays up, unread, so a pick doesn't take the
other lines away (work item 171). The cursor alone marks nothing: palace
never hears that the panel is open, only what you pick. Each pick adds a
row to the folder's `goes/<host>.jsonl`, `{at, kind: "report-read",
report, how}`, `how` `heading` or `row`, and `rows`, that report's lines
the group had on screen (work item 137): `<kind>:<path>`, a Decide's
`decides:<path>:<line>`, and `[]` for a report merged out of the 8.
replica's harvest reads it as what was shown, so a line's pick still
writes it. It never has an `item`, so nothing reads it as a go; hill-ops's
event log hears `read_replica_report` for the heading,
`pick_replica_row` for a line. The last report read is kept per machine,
in palace's `replica.json`, written one at a time. On the first run, with
none kept, every report so far counts as read, so the backlog never
shows.

`:replica` brings back the last report read and the last digest read,
in their groups, where no unread one of their kind is: headed *◆ replica
10:06, read:*, with every line, past the 8. Its lines select as above,
and its heading puts it away, reading nothing again.

## replica's digest

Under the reports, in a group of its own, comes replica's newest digest,
while you haven't read it: the standing view replica rewrites when its
set of lines changes, of what could close, what's stalled and what's
yours (work item 131). A heading sums it up, *◇ digest 10:06: close 11 ·
stalled 12 · diminishing 11 · pierre 36 · handoff 7*; its help names the
commonest loop-contract shapes the handoff items lack. Under it, a line
per item: could close (◎, a live check by hand before one to read),
stalled (⏸), diminishing (↘), your turn, each with replica's why,
and, when the digest carries a `next` field, the first item per project
(→), counted at the heading's end (*· next 12*). The handoff items are
counted, not listed: each is in another list already. At most 3 lines
from each list, so every list reaches the screen (work item 139), and a
list shorter than that leaves the rest unused; then at most 8 → lines
in a share of their own, so a long digest never hides them (work item
136); the heading's help counts the rest. Only the newest digest shows, since each re-lists the whole set.

First under the heading come the digest's limit resets, from its
`reset` field (work item 158, replica 036), each a line of its own: ⚡
*PRESS the fable reset now* while a planned Fable press is due, and the
heading then starts *PRESS ·*; ↻ the planned press and its pace while it
is ahead; ↻ a held reset under 21 days from its expiry, *unused, it is
lost*. A line's help has replica's words whole, how to press or plan it
too. They show while the digest is unread, as the rest of its group
(decided 2026-11-27): the status line and the SessionStart brief hold
PRESS until it's pressed. A reset line has no item, so picking it selects
nothing and dims the line, and the digest stays up; the `report-read` row
never names it.

Picking the heading marks the digest read, as for the reports (a
`report-read` row, `heading`, whose `rows` are the line ids drawn and
`next:<project>` for each → line, and `read_replica_report`); a line
selects its item and dims, and the digest stays up (its row `row`,
`pick_replica_row`). Reading the digest leaves the reports
unread and the other way round: `replica.json` keeps the last digest
read as `digest`, beside `read`, which stands for both until a digest
is read.
