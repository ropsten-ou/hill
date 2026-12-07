# A repo stuck on sync

What palace's top line shows of a repo sync couldn't fetch, pull or push
for an hour or more, and the click that merges and pushes it (work/169).
The Overview's sync lines, which list every such repo, are in
[overview.md](overview.md); this part was written there first.

A repo stuck an hour or more also shows in palace's top line, where it
isn't missed while the count grows (work/169). sync counts the runs in a
row each repo has been stuck and writes the count in its rows, and each
machine's file holds the other machine's rows too (desk
work/229). At 4 runs, an hour of its timer, the repo gets a chip at the
start of the line, where a narrow list doesn't cut it off: *⚠ lantern-3
stuck ×6*, or *⚠ server: lantern-3 stuck ×6* for the other machine's,
most runs first, those a click can fix before the rest. Past two chips,
the line says *+N more*; a list as narrow as the usual one shows the
first chip only. Where integrate and a push are the
fix (not pushed, *N to pull*, a merge, fast-forward or push that failed), a
click asks *Merge origin into lantern-3 on server and push?*, and a yes runs
`~/projects/integrate` on the repo, then `git push`, on the machine named,
over ssh for the other one. The yes is your word for the push, a public
repo's too. Meanwhile the chip says *merging lantern-3…*; then a
notice says how it went:

- *merged and pushed*: the chip says *✓ lantern-3 pushed*, dim, and a
  click asks nothing more, until sync's next run drops it;
- *integrate refused, nothing touched*, with integrate's reason, such as a
  clash or a local change in a file origin changed;
- *merged, but the push was refused*, with git's line: the merge stays, as a
  merge has nothing to undo;
- *server unreachable*, when ssh can't get there.

While a runner run is on an item of that repo, as the scan shows it (a
live `item-run-` job), a click asks nothing and says so: a push
meanwhile sets the run aside. A refusal also goes to hill-ops's event log. A chip for any other note (a
fetch that failed, a login, a fold the runner holds) says the note when
clicked, since a click can't fix it; palace can't open the Overview from
its top line, so the notice points there.
