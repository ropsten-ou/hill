import { expect, test } from 'claude-code/testing'

import { commandFileOf, GLYPHS, hasChanges, isAhead, parseItem, repoOf, setStatusLine, STATUSES } from './parse'

const ITEM = `---
status: waiting
since: 2026-10-08
next: "Once Pierre decides: park sessions"
---
# A session parks when its item hands off

## Goal
x

## Before
- [ ] Decide: when does waiting park?
- [x] Decided 2026-10-08: something (Pierre)
- [ ] Decide: desk sessions?

## Notes
- [ ] Decide: not in Before, not counted
`

test('an item gives its project, number, status, next, title and open decisions', () => {
  expect(parseItem('/Users/p/projects/hill/work/048-park.md', ITEM)).toEqual({
    project: 'hill', number: '048', title: 'A session parks when its item hands off',
    status: 'waiting', next: 'Once Pierre decides: park sessions', decisions: 2,
  })
})

test('a project key is no item', () => {
  expect(parseItem('/Users/p/projects/hill', ITEM)).toBeNull()
})

test("an item's repo is the folder its work/ is in", () => {
  expect(repoOf('/Users/p/projects/hill/work/090-x.md')).toBe('/Users/p/projects/hill')
  expect(repoOf('/Users/p/work/projects/hill/work/090-x.md')).toBe('/Users/p/work/projects/hill')
  expect(repoOf('/Users/p/projects/hill')).toBeNull()
})

test("there's something to commit when git status lists a file", () => {
  expect(hasChanges({ exitCode: 0, stdout: ' M src/hill/app.py\n?? new.md\n' })).toBe(true)
  expect(hasChanges({ exitCode: 0, stdout: '' })).toBe(false)
  expect(hasChanges({ exitCode: 0, stdout: '\n' })).toBe(false)
  expect(hasChanges({ exitCode: 128, stdout: 'fatal: not a git repository' })).toBe(false)
})

// git status --porcelain --branch: a header line first, which is no change.
test("the branch's header line is nothing to commit", () => {
  expect(hasChanges({ exitCode: 0, stdout: '## main...origin/main\n' })).toBe(false)
  expect(hasChanges({ exitCode: 0, stdout: '## main...origin/main [ahead 2]\n' })).toBe(false)
  expect(hasChanges({ exitCode: 0, stdout: '## main...origin/main\n M README.md\n' })).toBe(true)
  expect(hasChanges({ exitCode: 0, stdout: '## HEAD (no branch)\n' })).toBe(false)
  expect(hasChanges({ exitCode: 0, stdout: '## No commits yet on main\n' })).toBe(false)
})

test('commits to push are the header saying ahead', () => {
  expect(isAhead({ exitCode: 0, stdout: '## main...origin/main [ahead 2]\n' })).toBe(true)
  expect(isAhead({ exitCode: 0, stdout: '## main...origin/main [ahead 1, behind 3]\n M x.md\n' })).toBe(true)
  expect(isAhead({ exitCode: 0, stdout: '## main...origin/main [behind 3]\n' })).toBe(false)
  expect(isAhead({ exitCode: 0, stdout: '## main...origin/main\n' })).toBe(false)
  expect(isAhead({ exitCode: 0, stdout: '## main\n' })).toBe(false) // no upstream
  // mentions, not the header: a file's name, a status without --branch, a failure
  expect(isAhead({ exitCode: 0, stdout: '## main...origin/main\n?? notes [ahead 1].md\n' })).toBe(false)
  expect(isAhead({ exitCode: 0, stdout: '?? [ahead 1]\n' })).toBe(false)
  expect(isAhead({ exitCode: 128, stdout: '## main...origin/main [ahead 2]\n' })).toBe(false)
})

test("the band's command file sits beside palace's .select, and only there", () => {
  expect(commandFileOf('/s/claude/0123abcd.select')).toBe('/s/claude/0123abcd.command')
  expect(commandFileOf('')).toBe('')
  expect(commandFileOf('/s/claude/0123abcd.json')).toBe('')
})

test("a status pressed is one palace command line, in Space t's order", () => {
  expect(setStatusLine('done')).toBe('set-status done\n')
  expect([...STATUSES]).toEqual(['open', 'ready', 'doing', 'waiting', 'running', 'done', 'dropped'])
})

test("each status's glyph is palace's (app.py's GLYPHS and DROPPED); doing has none", () => {
  expect(GLYPHS).toEqual({ open: '○', ready: '▶', waiting: '□', running: '◐', done: '✓', dropped: '🕳️' })
  expect(STATUSES.filter(status => !(status in GLYPHS))).toEqual(['doing'])
})
