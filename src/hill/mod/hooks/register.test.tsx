import { expect, mock, test } from 'claude-code/testing'

// A palace session on a work item: what printenv, the item's file and git say.
const KEY = '/p/projects/hill/work/159-band-status.md'
const SELECT = '/s/claude/0123abcd.select'
const ENV: Record<string, string> = { PALACE_CLAUDE_KEY: KEY, PALACE_SELECT: SELECT }
const ITEM = '---\nstatus: doing\nnext: build it\n---\n# A click on the status sets it\n'
const RUN = { stderr: '', isStdoutTruncated: false, isStderrTruncated: false }
const PROPS = {
  hasSurvey: false, isCollapsed: false, isWorking: false, maxRows: 10, bodyColumns: 80,
  scroll: { offset: 0, bodyRows: 10 }, view: {}, rows: [],
} as any

function palace(on: any, env: Record<string, string>, written: [string, string][], git = '## main\n',
                text = ITEM) {
  mock.clock(on)
  on('session.start', async (_$: unknown, e: { cwd: string }) => ({ cwd: e.cwd }))
  on('command.register', async () => ({ value: undefined }))
  on('tool.register', async () => ({ value: undefined }))
  on('process.run', async (_$: unknown, e: { argv: readonly string[] }) => {
    const [command, name = ''] = e.argv
    return {
      value: command === 'printenv'
        ? { ...RUN, exitCode: name in env ? 0 : 1, stdout: (env[name] ?? '') + '\n' }
        : { ...RUN, exitCode: 0, stdout: git },
    }
  })
  on('fs.read', async () => ({ value: text }))
  on('fs.write', async (_$: unknown, e: { path: string; text: string }) => {
    written.push([e.path, e.text])
    return { value: undefined }
  })
}

test('a press on the status shows the statuses; a press on one asks palace to set it', async ($, on) => {
  const written: [string, string][] = []
  palace(on, ENV, written)
  await $.session.start({ cwd: '/p/projects/hill', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ plugin: 'hill', surface: 'terminal', component: 'AbovePrompt', props: PROPS })
  expect(await ui.find({ key: 'status-done' })).toBeUndefined()
  await ui.press({ key: 'status' })
  expect(await ui.findAll({ type: 'Button' })).toHaveLength(1 + 6 + 1 + 2)  // the status, the others, next, what's next and clear
  expect(await ui.find({ key: 'status-doing' })).toBeUndefined()  // its own: no chip
  await ui.press({ key: 'status-done' })
  expect(written).toEqual([['/s/claude/0123abcd.command', 'set-status done\n']])
  expect(await ui.find({ key: 'status-done' })).toBeUndefined()  // put away
  await ui.press({ key: 'status' })
  await ui.press({ key: 'status' })  // again: put away, nothing written
  expect(await ui.find({ key: 'status-open' })).toBeUndefined()
  expect(written).toHaveLength(1)
})

test('outside palace the status is text: there is no command file', async ($, on) => {
  const written: [string, string][] = []
  palace(on, { PALACE_CLAUDE_KEY: KEY }, written)  // no $PALACE_SELECT: no command file
  await $.session.start({ cwd: '/p/projects/hill', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ plugin: 'hill', surface: 'terminal', component: 'AbovePrompt', props: PROPS })
  expect(await ui.find({ key: 'status' })).toBeUndefined()
  expect(await ui.findAll({ type: 'Button' })).toHaveLength(3)  // next, what's next and clear
})

test('while Claude works the status is text', async ($, on) => {
  const written: [string, string][] = []
  palace(on, ENV, written)
  await $.session.start({ cwd: '/p/projects/hill', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ plugin: 'hill', surface: 'terminal', component: 'AbovePrompt',
                                props: { ...PROPS, isWorking: true } })
  expect(await ui.find({ key: 'status' })).toBeUndefined()
  expect(await ui.findAll({ type: 'Button' })).toHaveLength(0)
})

// The ❓N (work item 166): a press asks palace to select the item, so its preview
// shows the decisions under its Goal; it types nothing, so Claude working or not.
const ASKS = '---\nstatus: waiting\nnext: answer\n---\n# Two to decide\n\n## Before\n\n' +
  '- [ ] Decide: one?\n- [x] Decided: done\n- [ ] Decide: two?\n'

test('a press on the decisions asks palace to select the item, Claude working or not', async ($, on) => {
  const written: [string, string][] = []
  palace(on, ENV, written, undefined, ASKS)
  await $.session.start({ cwd: '/p/projects/hill', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ plugin: 'hill', surface: 'terminal', component: 'AbovePrompt',
                                props: { ...PROPS, isWorking: true } })
  expect(await ui.findAll({ type: 'Button' })).toHaveLength(1)  // the decisions, alone while Claude works
  await ui.press({ key: 'asks' })
  expect(written).toEqual([['/s/claude/0123abcd.command', 'select\n']])
})

test('outside palace the decisions are text: there is no command file', async ($, on) => {
  const written: [string, string][] = []
  palace(on, { PALACE_CLAUDE_KEY: KEY }, written, undefined, ASKS)
  await $.session.start({ cwd: '/p/projects/hill', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ plugin: 'hill', surface: 'terminal', component: 'AbovePrompt', props: PROPS })
  expect(await ui.find({ key: 'asks' })).toBeUndefined()
  expect(await ui.findAll({ type: 'Button' })).toHaveLength(3)  // next, what's next and clear
})

test('statuses opened before a prompt are put away when its turn ends', async ($, on) => {
  const written: [string, string][] = []
  palace(on, ENV, written)
  on('turn.complete', async () => ({ text: '' }))
  await $.session.start({ cwd: '/p/projects/hill', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ plugin: 'hill', surface: 'terminal', component: 'AbovePrompt', props: PROPS })
  await ui.press({ key: 'status' })
  expect(await ui.find({ key: 'status-done' })).toBeDefined()
  await $.turn.complete({ turnId: 't1', reason: 'answer', answer: 'done', durationMs: 1, isAborted: false })
  await ui.redraw(PROPS)
  expect(await ui.find({ key: 'status-done' })).toBeUndefined()
  expect(written).toHaveLength(0)
})

// The clear chip (work item 167): while Claude is idle on an item, a press
// runs /clear as if typed, whether or not there is something to commit.
function runs(on: any, ran: string[]) {
  on('command.run', async (_$: unknown, e: { command: string }) => {
    ran.push(e.command)
    return { text: '' }
  })
}

test("idle on an item with nothing to commit, the band's row is what's next and clear; a press on clear runs /clear", async ($, on) => {
  const written: [string, string][] = []
  const ran: string[] = []
  palace(on, ENV, written)
  runs(on, ran)
  await $.session.start({ cwd: '/p/projects/hill', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ plugin: 'hill', surface: 'terminal', component: 'AbovePrompt', props: PROPS })
  expect(await ui.find({ key: 'clear' })).toBeDefined()
  expect(await ui.find({ key: 'push' })).toBeUndefined()
  expect(await ui.find({ key: 'wrap' })).toBeUndefined()
  expect((await ui.findAll({ type: 'Button' })).map(b => b.key).slice(-2)).toEqual(['whats-next', 'clear'])
  await ui.press({ key: 'clear' })
  expect(ran).toEqual(['clear'])
})

test('with something to commit, clear sits beside commit and push and wrap', async ($, on) => {
  const written: [string, string][] = []
  const ran: string[] = []
  palace(on, ENV, written, '## main\n M src/x.py\n')
  runs(on, ran)
  await $.session.start({ cwd: '/p/projects/hill', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ plugin: 'hill', surface: 'terminal', component: 'AbovePrompt', props: PROPS })
  expect(await ui.find({ key: 'push' })).toBeDefined()
  expect(await ui.find({ key: 'wrap' })).toBeDefined()
  expect(await ui.find({ key: 'clear' })).toBeDefined()
  await ui.press({ key: 'clear' })
  expect(ran).toEqual(['clear'])
})

test('while Claude works there is no clear', async ($, on) => {
  const written: [string, string][] = []
  palace(on, ENV, written, '## main\n M src/x.py\n')
  await $.session.start({ cwd: '/p/projects/hill', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ plugin: 'hill', surface: 'terminal', component: 'AbovePrompt',
                                props: { ...PROPS, isWorking: true } })
  expect(await ui.find({ key: 'clear' })).toBeUndefined()
})

// The what's next chip (work item 184): while Claude is idle, on an item
// before clear and on a desk under its line, a press submits `what's next`
// as if typed. The kit drops `consent` before a hook sees it (work item 178),
// so these see the text; work/184/check reads the consent off a real press.
function submits(on: any, sent: string[]) {
  on('prompt.submit', async (_$: unknown, e: { text: string }) => {
    sent.push(e.text)
    return { text: e.text }
  })
}

test("idle on an item, the band offers what's next; a press submits it", async ($, on) => {
  const written: [string, string][] = []
  const sent: string[] = []
  palace(on, ENV, written, '## main\n M src/x.py\n')
  submits(on, sent)
  await $.session.start({ cwd: '/p/projects/hill', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ plugin: 'hill', surface: 'terminal', component: 'AbovePrompt', props: PROPS })
  // with something to commit: after commit and push and wrap, before clear
  expect((await ui.findAll({ type: 'Button' })).map(b => b.key).slice(-4))
    .toEqual(['push', 'wrap', 'whats-next', 'clear'])
  await ui.press({ key: 'whats-next' })
  expect(sent).toEqual(["what's next"])
  expect(written).toHaveLength(0)
})

test("while Claude works on an item there is no what's next", async ($, on) => {
  const written: [string, string][] = []
  palace(on, ENV, written)
  await $.session.start({ cwd: '/p/projects/hill', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ plugin: 'hill', surface: 'terminal', component: 'AbovePrompt',
                                props: { ...PROPS, isWorking: true } })
  expect(await ui.find({ key: 'whats-next' })).toBeUndefined()
})

test("a desk session's band is its line, then what's next, its only button; a press submits it", async ($, on) => {
  const written: [string, string][] = []
  const sent: string[] = []
  palace(on, { PALACE_CLAUDE_KEY: '/p/projects/hill', PALACE_SELECT: SELECT }, written)
  submits(on, sent)
  await $.session.start({ cwd: '/p/projects/hill', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ plugin: 'hill', surface: 'terminal', component: 'AbovePrompt', props: PROPS })
  expect(await ui.find({ key: 'clear' })).toBeUndefined()
  expect(await ui.findAll({ type: 'Button' })).toHaveLength(1)
  await ui.press({ key: 'whats-next' })
  expect(sent).toEqual(["what's next"])
})

test("while Claude works a desk session's band is one line of text", async ($, on) => {
  const written: [string, string][] = []
  palace(on, { PALACE_CLAUDE_KEY: '/p/projects/hill', PALACE_SELECT: SELECT }, written)
  await $.session.start({ cwd: '/p/projects/hill', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ plugin: 'hill', surface: 'terminal', component: 'AbovePrompt',
                                props: { ...PROPS, isWorking: true } })
  expect(await ui.findAll({ type: 'Button' })).toHaveLength(0)
})

// The status's glyph (work item 162): palace's for each status it marks
// (app.py's GLYPHS, and DROPPED's hole), in its colour before the word; the
// dot for one palace draws no glyph for (doing), or one it doesn't know.
for (const [status, shown] of [
  ['running', '◐ running'], ['waiting', '□ waiting'], ['done', '✓ done'],
  ['dropped', '🕳️ dropped'], ['doing', '● doing'], ['parked', '● parked'],
] as const) {
  test(`a ${status} item's band shows ${shown}`, async ($, on) => {
    const written: [string, string][] = []
    palace(on, ENV, written, '## main\n', `---\nstatus: ${status}\nnext: go on\n---\n# Its glyph\n`)
    await $.session.start({ cwd: '/p/projects/hill', surface: 'terminal', isInteractive: true })
    const ui = await $.ui.mount({ plugin: 'hill', surface: 'terminal', component: 'AbovePrompt', props: PROPS })
    expect(await ui.find({ type: 'Text', text: shown })).toBeDefined()
  })
}
