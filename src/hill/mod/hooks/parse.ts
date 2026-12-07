import type { Item } from '../types'

const ITEM = /\/([^/]+)\/work\/(\d+)-[^/]+\.md$/

/** The repo a work item's file is in: the folder holding its work/; null
 * for a key that isn't a work item. */
export function repoOf(path: string): string | null {
  return ITEM.test(path) ? path.slice(0, path.lastIndexOf('/work/')) : null
}

type Status = { exitCode: number; stdout: string }

// `git status --porcelain --branch` starts with a header, `## main...origin/main
// [ahead 2, behind 1]` (or `## HEAD (no branch)`); no file's line starts `## `.
const isHeader = (line: string, at: number) => at === 0 && line.startsWith('## ')
const AHEAD = /\[ahead \d+(, behind \d+)?\]$/

/** Whether `git status --porcelain` listed anything to commit; the
 * header `--branch` adds is no change. */
export function hasChanges(status: Status): boolean {
  if (status.exitCode !== 0) return false
  return status.stdout.split('\n').some((line, at) => line.trim() !== '' && !isHeader(line, at))
}

/** Whether `git status --porcelain --branch`'s header says the branch has
 * commits its upstream hasn't: something to push. */
export function isAhead(status: Status): boolean {
  const first = status.stdout.split('\n')[0] ?? ''
  return status.exitCode === 0 && isHeader(first, 0) && AHEAD.test(first)
}

/** The item a palace session is on, from its file's path and text; null
 * for a key that isn't a work item (a project's desk session). */
export function parseItem(path: string, text: string): Item | null {
  const where = ITEM.exec(path)
  if (where === null || !text.startsWith('---\n')) return null
  const end = text.indexOf('\n---', 4)
  if (end < 0) return null
  const front = text.slice(4, end)
  const field = (name: string) => {
    const m = new RegExp(`^${name}:\\s*(.*)$`, 'm').exec(front)
    return m ? (m[1] ?? '').trim().replace(/^["']|["']$/g, '') : ''
  }
  const body = text.slice(end + 4)
  const title = /^# (.+)$/m.exec(body)?.[1]?.trim() ?? ''
  const before = /^## Before\n([\s\S]*?)(?=^## |$(?![\s\S]))/m.exec(body)?.[1] ?? ''
  const decisions = (before.match(/^[ \t]*[-*+][ \t]+\[ \][ \t]+Decide:/gm) ?? []).length
  return { project: where[1] ?? '', number: where[2] ?? '', title, status: field('status'), next: field('next'), decisions }
}

/** The statuses an item takes, in the order of palace's Space t (app.py's
 * _STATUS_KEYS): the chips a press on the band's status shows. */
export const STATUSES = ['open', 'ready', 'doing', 'waiting', 'running', 'done', 'dropped'] as const

/** Each status's glyph, palace's (app.py's GLYPHS, and DROPPED's hole): the
 * shape says what it waits on, so a status reads without its colour too
 * (hill work item 162). None for doing, which palace marks with none; the
 * band draws its dot. tests/test_mod_glyphs.py checks it against app.py. */
export const GLYPHS: Record<string, string> = {
  open: '○', ready: '▶', waiting: '□', running: '◐', done: '✓', dropped: '🕳️',
}

/** The band's command file, beside $PALACE_SELECT (claude.py's
 * command_file): '' when that isn't a palace session's .select. */
export function commandFileOf(selectFile: string): string {
  return selectFile.endsWith('.select') ? selectFile.slice(0, -'.select'.length) + '.command' : ''
}

/** The line a press on a status writes there: palace runs it on this
 * session's own item, as :set-status (hill work item 159). */
export function setStatusLine(status: string): string {
  return `set-status ${status}\n`
}
