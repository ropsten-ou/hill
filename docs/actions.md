# Actions and the names the logs hold

Part of the [usability principles](usability-principles.md) ("When palace
changes"). The audit counts usage by action, such as "hide done items",
whichever control did it: a key, a click, a command or the panel. This
table maps each name hill-ops's event log can hold for palace to its
action, so a rename doesn't split a count.

A name is written as the log holds it:

- a key, click or wheel turn: the `used` action, such as `zoom`. Its part
  (List, Map, Calendar, Preview, Overview) is in the log line, not here;
  where the part changes what the name does, the action says so;
- a command: `:` and its name, such as `:zoom` (the log's `command`);
- a setting: its app and key, such as `palace notes.hide_done` (the log's
  `settings.changed`); hill-ops's own are `hill`, and `wrap` before
  2026-10-06.

A rename adds the new name to its row and marks the old one `(retired
<day>)`, in the same commit; nothing leaves the table. `(Textual)` marks a
name that a Textual widget inside a pane runs, not palace's code, such as
the scrollbar's `grab`. A command palace doesn't have is logged with no
name, and has no row.

`tests/test_actions.py` fails when a name palace declares (its keys' and
clicks' actions, its commands, its settings) has no row, or when a row
names something palace no longer has without marking it retired.

## The list and the map

| Action | Names |
|---|---|
| move the cursor | `cursor_down`, `cursor_up`, `cursor_parent`, `cursor_next_sibling`, `cursor_previous_sibling`, `cursor_parent_next_sibling`, `page_down`, `page_up`, `page_left`, `page_right` |
| scroll the view | `scroll_down`, `scroll_up`, `scroll_home`, `scroll_end`, `scroll_left`, `scroll_right`, `grab` (Textual) |
| select a note | `select_cursor` |
| open or close a folder, or a note's links in the map | `toggle_node`, `open_links`, `close_links`, `toggle_expand_all` |
| open the note in micro | `edit`, `:edit` |
| write a new note | `new_note`, `:new` |
| rename a note | `rename`, `:rename` |
| search titles | `search`, `:search`, `submit` (Textual), `delete_left` (Textual), `cancel` |
| show all notes again | `clear_filter` |
| only work items in progress, or with a status | `work`, `:status` |
| the done items the list hides, from the top line's *N done hidden* (work/165) | `show_hidden` |
| merge origin into a repo stuck on sync and push it, from its chip in the top line (work/169) | `sync_fix` |
| select a note by its path | `:select` |
| set an item's status | `:set-status`, `set_status` |
| zoom on the ticked projects | `zoom`, `:zoom` |
| tick a project into the zoom | `tick`, `:tick` |
| the links map, or back to the list | `toggle_map`, `:map` |
| the map from the selected note | `map_here`, `:here` |
| the map from the home note | `map_home`, `:home` |
| sort the list | `palace notes.sort` |
| where the map starts | `palace notes.map_start` |
| hide done items | `palace notes.hide_done` |
| how many projects z zooms on | `palace notes.zoom_on` |
| how the zoom shows them | `palace notes.zoom_style` |

## Work items and Claude's sessions

| Action | Names |
|---|---|
| open an item's session | `open_session`, `:work` |
| start Claude on an item's next step | `work_next` |
| give the go | `:go` |
| give the go to all here | `go_all`, `go_overview` (retired 2026-11-11) |
| bring back the sessions a crash cut off | `:resume` |
| why a job is dead | `job_why` |
| start a dead job again | `job_start` |
| select a desk row's item | `desk_pick` |
| rule an item's timed Decide with its option | `decide_pick` |
| select a session's own item, from Claude's band | `select` |
| pause the sessions | `:pause` |
| read replica's report | `read_replica_report` |
| select a replica row's item, the row dimmed | `pick_replica_row` |
| show the last replica reports read again | `:replica` |
| put away what `:replica` showed | `put_replica_away` |
| sessions a go all starts at once | `palace claude.goes_at_once` |
| park a session after | `palace claude.park_after` |
| restart when idle after | `palace restart.idle_after` |
| ask before pausing after | `palace claude.pause_asks_after` |

## The calendar

| Action | Names |
|---|---|
| move the calendar's day | `move`, `move(-1)`, `move(1)`, `move(-7)`, `move(7)` |
| pick a day | `pick`, `pick_day` |
| hide or show the calendar | `toggle_calendar`, `:calendar`, `palace notes.calendar` |
| weeks the calendar shows | `palace notes.weeks` |

## The preview

| Action | Names |
|---|---|
| hide or show the preview | `toggle_preview`, `:preview`, `palace notes.preview` |
| the preview at full width | `full`, `full_preview`, `:full` |
| hide or show the frontmatter | `toggle_frontmatter`, `:frontmatter`, `palace notes.frontmatter` |
| follow a link | `link` (Textual) |
| a preview key, told by its own name | `key` |

## The whole app

| Action | Names |
|---|---|
| settings | `settings`, `:settings` |
| a click that hit nothing: below the list's lines, on the top line, off the calendar's days, on the preview's text; `on` says which kind (hill-ops work/057) | `nothing` |
| help | `help`, `help_quit` |
| the command line | `command` |
| the key tree | `tree` |
| Claude in the panel | `claude` |
| next pane | `focus_next`, `focus_previous`, `next_pane` |
| a shell | `shell`, `:shell` |
| copy the selection | `copy_text` |
| restart the changed panes | `restart_pending`, `restart_all_pending`, `restart_now`, `:restart` |
| restart when idle, or kept by a key in its notice (by `idle`) | `restart`, `restart_kept` |
| quit | `quit`, `:quit` |
| run sync | `:sync` |
| run scan | `:scan` |
| commit notes | `palace sync.commit` |
| push notes | `palace sync.push` |
| theme | `palace theme` |
| hints that name the key for a command or a click | `palace hints` |

## hill-ops's settings that the audit reads

| Action | Names |
|---|---|
| the panel's height | `hill panel_height`, `wrap panel_height` (retired 2026-10-06) |
| Claude's model in the panel | `hill claude_model` |
| the layout's widths | `hill layout.app`, `hill layout.claude`, `hill layout.panel_claude` |
