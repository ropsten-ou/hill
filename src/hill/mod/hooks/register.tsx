// hill's companion mod in the Claude sessions palace starts (claude.py's
// --plugin-dir): the work item above the prompt, a guard on git add -A /
// commit -a, /select with the select tool in place of $PALACE_SELECT, a
// click on the band's status that sets it (work item 159), and one on its
// open decisions that selects the item in palace's list (work item 166); the
// status's glyph is palace's (work item 162).
// palace's Python side stays authoritative: a broken mod loses only these
// extras, so no hook here refuses what it failed to judge (no .catch): a
// module that fails to load hooks nothing, a hook that throws is skipped,
// and Bash runs (both seen on CC 2.1.304, work item 070). Only a hooks
// worker that can't take the call or give its answer back refuses it, by
// the engine's rule since CC 2.1.299; that passes once the worker is back.
import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import { sweeps } from './guard'
import { commandFileOf, GLYPHS, hasChanges, isAhead, parseItem, repoOf, setStatusLine, STATUSES } from './parse'

const item = atom({ plugin: 'hill', key: 'item' } as const, null)
// A desk session's project (a key that's a folder, not an item).
const desk = atom({ plugin: 'hill', key: 'desk' } as const, null)
// Whether the item's repo has something to commit, for the push button.
const changes = atom({ plugin: 'hill', key: 'changes' } as const, false)
// Whether it has commits to push, for the wrap button with nothing to commit.
const ahead = atom({ plugin: 'hill', key: 'ahead' } as const, false)
// Whether a press on the status shows the statuses to pick from.
const picking = atom({ plugin: 'hill', key: 'picking' } as const, false)

// palace's mark colours (dark theme), as in hill's app.py MARKS.
const COLOURS: Record<string, string> = {
  open: '#f783ac',
  ready: '#ff6b6b',
  waiting: '#ffa94d',
  running: '#ffd43b',
  doing: '#e9ecef',
  done: '#b197fc',
  dropped: '#868e96',
}

// What a press on the next step submits: palace's :work types the same (claude.py's WORK).
// A press passes `consent`, the words on the button, so Claude Code reads the
// turn as the person's (origin.isByPerson), as it is: CC 2.1.333 vouches it by
// the press itself and takes a string of at most 4096 characters (work item 178).
const WORK = 'go'
// What a press on the push button submits: the wording audit/tally.py's PROMPTS counts as push.
const PUSH = 'commit and push'
// What a press on the what's next button submits, with its words as consent:
// the prompt typed most with no button, on a desk or an item, after a turn;
// audit/tally.py's PROMPTS counts it `what's next by button` (work item 184).
const NEXT_ASK = "what's next"
// What a press on the wrap button runs, as if typed: $.prompt.submit refuses a
// text starting with /, $.command.run runs it, a user-only skill too (work item 095).
const WRAP = 'wrap'
// What a press on the clear button runs, as if typed: the transcript marks it
// as the mod's, which audit/tally.py counts `by button` (work item 167).
const CLEAR = 'clear'

const SELECT_HELP =
  "Selects a note in palace's list, and its preview follows; Claude's pane stays on this session. " +
  'The path is relative to the project this session runs in, or absolute (work/014-x.md).'

// The work item's file palace named in $PALACE_CLAUDE_KEY, or '' for none,
// and the file a note's path written to selects it ($PALACE_SELECT).
let key = ''
let selectFile = ''
// Where a press on a status writes palace's command line (commandFileOf).
let commandFile = ''
// The line a press on the decisions writes there: palace selects this
// session's own item (claude.ASKABLE, work item 166).
const SELECT_ITEM = 'select\n'

async function env($: EngineInterface, name: string): Promise<string> {
  const got = await $.process.run(['printenv', name])
  return got.exitCode === 0 ? got.stdout.trim() : ''
}

/** Read the item again and redraw the band; nothing for a desk session. */
async function refresh($: EngineInterface): Promise<void> {
  if (!key) return
  if (!key.endsWith('.md')) {
    await update($, desk, () => key.split('/').filter(Boolean).pop() ?? null)
    return
  }
  try {
    const text = await $.fs.read(key)
    await update($, item, () => parseItem(key, text))
  } catch {
    await update($, item, () => null)
  }
  const repo = repoOf(key)
  try {
    const status = repo ? await $.process.run(['git', '-C', repo, 'status', '--porcelain', '--branch']) : null
    await update($, changes, () => (status ? hasChanges(status) : false))
    await update($, ahead, () => (status ? isAhead(status) : false))
  } catch {
    await update($, changes, () => false)
    await update($, ahead, () => false)
  }
}

/** Run a slash command as if typed, from a press (never from inside a hook,
 * which the engine refuses); a refusal (no wrap skill here, a host's limit)
 * says so. */
async function runCommand($: EngineInterface, command: string): Promise<void> {
  try {
    await $.command.run({ command })
  } catch (err) {
    await $.ui.toast(`/${command} didn't run: ${String(err)}`)
  }
}

/** Ask palace to set the item's status, as Space t does there: it reads the
 * command file each second, so the band reads the item again soon after. */
async function setStatus($: EngineInterface, status: string): Promise<void> {
  await update($, picking, () => false)
  if (!commandFile) return
  await $.fs.write(commandFile, setStatusLine(status))
  $.clock.after(1_500, () => void refresh($))
}

/** Ask palace to select this session's own item, as a click on the list's
 * N❓ does there: its preview shows the decisions under its Goal, and
 * Claude's pane stays on this session (work item 166). */
async function selectItem($: EngineInterface): Promise<void> {
  if (commandFile) await $.fs.write(commandFile, SELECT_ITEM)
}

/** Tell palace to select `path`; what to say back. */
async function select($: EngineInterface, path: string): Promise<string> {
  const note = path.trim()
  if (!selectFile) return 'This session runs outside palace: there is no list to select in.'
  if (!note) return 'Name a note: /select work/014-x.md'
  await $.fs.write(selectFile, note + '\n')
  return `palace selects ${note}.`
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const started = await next(e)
    // A mod has no environment of its own: palace's variables come from the process's.
    key = await env($, 'PALACE_CLAUDE_KEY')
    selectFile = await env($, 'PALACE_SELECT')
    commandFile = commandFileOf(selectFile)
    await refresh($)
    // The item's file changes under the session (Pierre, a runner, a pull).
    if (key) $.clock.every(20_000, () => void refresh($))
    if (selectFile) {
      await $.command.register({ name: 'select', description: SELECT_HELP })
      await $.tool.register({
        name: 'select',
        description: SELECT_HELP + ' Use it for the work item you move on to, then stop.',
        inputSchema: {
          type: 'object',
          properties: { path: { type: 'string', description: "The note's path" } },
          required: ['path'],
        },
        isDeferred: false,
      })
    }
    return started
  })

  on('turn.complete', async ($, e, next) => {
    const done = await next(e)
    await update($, picking, () => false)  // statuses opened before a prompt don't come back after it
    await refresh($)
    return done
  })

  on('command.run', { command: 'select' }, async ($, e) => ({ text: await select($, e.args) }))

  on('tool.call', { tool: 'mcp__hill__select' }, async ($, e) => {
    const path = (e as { path?: unknown }).path
    return { result: await select($, typeof path === 'string' ? path : '') }
  })

  on('tool.call', { tool: 'Bash' }, ($, e, next) => {
    const why = sweeps(e.command)
    return why ? { deny: why } : next(e)
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const shown = await read($, item)
    const project = await read($, desk)
    const toCommit = await read($, changes)
    const toPush = await read($, ahead)
    const isPicking = await read($, picking)
    if (e.props.hasSurvey || (shown === null && project === null)) return next(e)
    const { Box, Button, Text } = $.ui.resolve(e)
    // While Claude is idle, a press says NEXT_ASK as if typed, with its
    // words as consent, as commit and push does (work item 184).
    const nextAsk = (
      <Button key="whats-next" plain onPress={() => void $.prompt.submit({ text: NEXT_ASK, consent: NEXT_ASK })}>
        <Text backgroundColor="subtle"> {NEXT_ASK} </Text>
      </Button>
    )
    // A desk session: the project on a line, then, while Claude is idle, the
    // what's next chip under it, its only button.
    if (shown === null) {
      return (
        <Box flexDirection="column">
          <Text dimColor>✦ {project} · desk session, on no work item</Text>
          {!e.props.isWorking ? <Box paddingLeft={2}>{nextAsk}</Box> : null}
        </Box>
      )
    }
    // Two lines: the item, then its next step under it, each cut to the
    // pane's width rather than wrapped. The step is a button while Claude
    // is idle: a press says WORK, as palace's :work types it (work item 089),
    // and its words sit on a chip, palace's look for what a click acts on:
    // 'subtle' follows the theme, lighter than a dark one, darker than a
    // light one (work item 091).
    const step = <Text dimColor wrap="truncate-end">next: {shown.next}</Text>
    // The status is a button while Claude is idle, in a session palace started.
    const canPick = commandFile !== '' && !e.props.isWorking
    // The status's glyph, palace's, in its colour; the dot for doing, which
    // palace marks with none, or a status it doesn't know (work item 162).
    const dot = <Text color={COLOURS[shown.status] ?? 'gray'}>{GLYPHS[shown.status] ?? '●'} {shown.status}</Text>
    const asks = <Text color={COLOURS.waiting}> ❓{shown.decisions}</Text>
    const button = (
      <Text wrap="truncate-end">
        <Text dimColor>next: </Text>
        <Text backgroundColor="subtle"> {shown.next} </Text>
      </Text>
    )
    return (
      <Box flexDirection="column">
        <Box>
          {canPick ? (
            <Button key="status" plain onPress={() => void update($, picking, was => !was)}>
              {dot}
            </Button>
          ) : dot}
          <Text wrap="truncate-end">
            <Text> </Text>
            <Text dimColor>{shown.project} {shown.number} </Text>
            <Text>{shown.title}</Text>
          </Text>
          {/* The open decisions sit after the title's Text, so a title cut to
              the pane's width doesn't hide them. In a session palace started a
              press asks it to select the item, whose preview shows them under
              its Goal; it types nothing, so Claude working or not (work item 166). */}
          {shown.decisions > 0 && commandFile !== '' ? (
            <Button key="asks" plain onPress={() => void selectItem($)}>
              {asks}
            </Button>
          ) : shown.decisions > 0 ? asks : null}
        </Box>
        {/* A press on the status shows the other statuses as chips, each in
            its mark's colour, wrapped to the pane's width; a press on one asks
            palace to set it, as its Space t does, and a press on the status
            again puts them away (work item 159). */}
        {canPick && isPicking ? (
          <Box paddingLeft={2} columnGap={1} flexWrap="wrap">
            {STATUSES.filter(status => status !== shown.status).map(status => (
              <Button key={`status-${status}`} plain onPress={() => void setStatus($, status)}>
                <Text color={COLOURS[status]} backgroundColor="subtle"> {status} </Text>
              </Button>
            ))}
          </Box>
        ) : null}
        {shown.next ? (
          <Box paddingLeft={2}>
            {e.props.isWorking ? step : (
              <Button key="next" plain onPress={() => void $.prompt.submit({ text: WORK, consent: `next: ${shown.next}` })}>
                {button}
              </Button>
            )}
          </Box>
        ) : null}
        {/* While Claude is idle and the item's repo has something to commit, a
            press says PUSH: the prompt typed most after go (work item 090).
            Beside it, or alone with only commits to push, a press runs /wrap,
            which ends an item (work item 095). Then, whenever Claude is idle,
            a press says NEXT_ASK (work item 184), and last a press runs
            /clear: after a wrap there's nothing to commit, and that's when a
            /clear most likely comes (work item 167). */}
        {!e.props.isWorking ? (
          <Box paddingLeft={2}>
            {toCommit || toPush ? <Text dimColor>{toCommit ? 'to commit: ' : 'to push: '}</Text> : null}
            {toCommit ? (
              <Button key="push" plain onPress={() => void $.prompt.submit({ text: PUSH, consent: PUSH })}>
                <Text backgroundColor="subtle"> {PUSH} </Text>
              </Button>
            ) : null}
            {toCommit ? <Text> </Text> : null}
            {toCommit || toPush ? (
              <Button key="wrap" plain onPress={() => void runCommand($, WRAP)}>
                <Text backgroundColor="subtle"> {WRAP} </Text>
              </Button>
            ) : null}
            {toCommit || toPush ? <Text> </Text> : null}
            {nextAsk}
            <Text> </Text>
            <Button key="clear" plain onPress={() => void runCommand($, CLEAR)}>
              <Text backgroundColor="subtle"> {CLEAR} </Text>
            </Button>
          </Box>
        ) : null}
      </Box>
    )
  })
}
