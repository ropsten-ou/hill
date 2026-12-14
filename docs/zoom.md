# Zoom

Each project's line in the list has a box: ☑ when it's ticked into the
zoom, ☐ when not. `t` (or `:tick`) ticks the project under the cursor in
or out, and so does a click on its box; `:tick PROJECT` names one.
A tick names the projects you are on, for more than the zoom
(work/152). While one or more is ticked, the other projects' names are
dim, not bold, so the ticked ones stand out, zoomed or not; their marks
(counts, due, ❓, a session's `*`) and their items keep their colours,
since a colour says something waits on you. With none ticked every
name is bold, as nothing is set aside until you choose; an empty project
stays dim. And `:go all` gives the go and resumes only in the ticked
projects, a group together: its question says so and how many it leaves,
*Give the go to 2 items in the ticked projects on mac? (3 more in the
others)*, the go line keeps its totals whole with *:go all 2* for what it
would take, and with nothing in the ticked projects it says where they
wait. With none ticked it takes them all. A project in the zoom only for
its session, ☐, is not ticked: dim, and `:go all` leaves it. A tick on a
project no longer in the folder counts for nothing.

Ticking a project in also opens its folder, though not those of the
projects that count as one with it (below), and ticking it out closes it
and theirs, so the projects you choose are open and those you set aside fold away; on
a note in the project, `t` leaves the cursor on its closed folder. A click
on the folder's arrow (▶ ▼) still opens or closes it alone, and the ticks
`z` and List → Zoom on make open nothing. `z`
(or `:zoom`) zooms the list on the ticked projects, and `z` again shows
the whole list, on the same note, with the ticks kept and every project
folded but the one the cursor is in, so what you opened while zoomed
doesn't crowd it. The projects that were open in the zoom open again
the next time `z` turns it on, so it comes back as you left it. Only
`z` switches the zoom on or off. While it's on, a project with a Claude session in
Claude's pane (`*`, or a white `*`) joins it, its box
still ☐, and leaves it once the session ends or is parked, folded as
an unzoom folds it (on a note in it, the cursor goes to its folder);
tick it to keep it. With nothing
ticked, `z` first ticks the last projects you selected notes in, in this
hill-ops instance, 3 by default (settings: List → Zoom on). Moving around
never ticks anything, so you choose what's in the zoom, and in the
Overview with it. Projects that belong together count as one: they tick
together and take one of the 3. Two count as one when their names
are the same but for their last `-part` (`zinc-mcp`,
`zinc-desk`), or when one is the other plus `-something` (`atlas`,
`atlas-overlay`). What zooming does is a setting too
(settings: List → Zoom style): show only those projects, with the notes
at the top of the folder, such as `Home.md`, and the top line saying
*zoomed on 3*; or put them at the top, by name as the rest of the list is,
then a line across the list's whole width and the rest of the list as
usual. Ticking a project out while zoomed hides it at once, or moves it
below the line; ticking the last one out leaves the zoom on, on the
projects with a session, or on none: only the notes at the top of the
folder, *zoomed on 0*, or the whole list with nothing above a line. Changing
List → Zoom on ticks the last projects again, in place of those ticked.
A search, a day or `w` looks in the whole folder while zoomed.

The ticks are the machine's: one set, in palace's state folder
(`ticks.json`), which every palace on it shows and changes. So two
palaces running at once in two hill-ops instances show the same ticks, a
tick in one showing in the other within a poll (2 seconds), and a palace
resumed on an older instance, or started with `hill --new`, shows them
too. A tick is made on the ticks as the file holds them then, so it never
takes back one made beside it. The phone ticks too: a Tick or Untick on
parker's cards writes the same file by the same rule, a group together
(parker work/035), and shows here within a poll; the folders stay as they
are, since only a tick made here opens or closes one. What stays in the hill-ops instance:
whether `z` zoomed, the projects open in the zoom and the projects you
last selected notes in. Each machine keeps a set of its own (work/188).

hill-ops's Overview zooms with the list, in the same style: only the
zoomed projects' lines, its line under the list saying *zoomed on 3*, or those first,
then a line across the panel and the rest. A work item's project is the
folder it's in at the top. The sessions stay first either way, on
any project, so a Claude waiting on you never hides; then the sync's
lines, as they're about the machine. A search, a day or `w` leaves the
Overview zoomed.

palace keeps the last 10 projects you were in, the ticks, whether it's
zoomed and which projects were open in the zoom, in
hill-ops's instance (`$HILL_INSTANCE`), as long as the instance lasts:
after palace restarts, `:restart all`, a quit or a reboot, a hill-ops
resumed on the instance has the same ticks and zoom. Another instance,
running or started later, never sees them. A new instance (`--new`)
starts where the last one was, but that isn't work of this instance:
until you select a note in a project or tick one, `z` has nothing to
tick, zooms on nothing (or the projects with a session), and says so.
Outside hill-ops,
`z` zooms on what this palace has seen since it started.
