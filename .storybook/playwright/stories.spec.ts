// Storybook's own story tests (its Vitest addon) need a Vite builder and we use webpack, so this spec runs them.
import { type Page, test } from '@playwright/test'
import { STORYBOOK_URL, type StoryEntry, readStoriesByFile } from './storyIndex'

// Below the 30s test timeout, so a hung story still reports its browser logs.
const STORY_TIMEOUT = 25000
const LOG_ENTRY_LINES = 4

// This spec is a single file, so without this every story would run on one worker.
test.describe.configure({ mode: 'parallel' })

for (const stories of readStoriesByFile().values()) {
  test.describe(stories[0].title, () => {
    // Stories of one file share a page and switch over the Storybook channel, much faster than reloading the preview.
    test.describe.configure({ mode: 'default' })

    let page: Page
    let browserLogs: string[] = []
    // Cuts stack traces short, the failure message has the full one.
    const logBrowser = (type: string, text: string) => {
      const lines = text.split('\n')
      browserLogs.push([`[${type}] ${lines[0]}`, ...lines.slice(1, LOG_ENTRY_LINES)].join('\n'))
    }

    test.beforeAll(async ({ browser }) => {
      page = await browser.newPage()
      // Storybook reads this as a test run and pauses animations after each play, as it did for the old test runner,
      // instead of waiting for them to end.
      await page.addInitScript(() => Object.assign(globalThis, { __vitest_browser__: true }))
      page.on('console', (message) => logBrowser(message.type(), message.text().replaceAll('%c', '')))
      page.on('pageerror', (error) => logBrowser('pageerror', error.stack ?? error.message))
      await page.goto(new URL('iframe.html', STORYBOOK_URL).href)
      await page.waitForFunction(() => '__STORYBOOK_PREVIEW__' in globalThis)
    })

    test.afterAll(async () => {
      await page.close()
    })

    for (const story of stories) {
      test(story.name, async () => {
        browserLogs = []
        const failures = await page.evaluate(renderStory, { storyId: story.id, timeout: STORY_TIMEOUT })
        failures.push(...browserLogs.filter((entry) => entry.startsWith('[pageerror]')))
        if (failures.length > 0) {
          throw new Error(formatFailures(story, failures, browserLogs))
        }
      })
    }
  })
}

function formatFailures(story: StoryEntry, failures: string[], browserLogs: string[]) {
  const storyUrl = new URL(`?path=/story/${story.id}`, STORYBOOK_URL).href
  return [
    `Story "${story.title} › ${story.name}" failed. Open it in Storybook: ${storyUrl}`,
    ...failures,
    ...(browserLogs.length > 0 ? [`Browser logs:\n${browserLogs.join('\n')}`] : []),
  ].join('\n\n')
}

/** Runs in the preview page, so it can't use anything from this module. Resolves with one message per failure. */
async function renderStory({ storyId, timeout }: { storyId: string; timeout: number }): Promise<string[]> {
  interface SerializedError {
    name?: string
    message?: string
    stack?: string
  }
  interface Violation {
    id: string
    impact?: string
    help: string
    helpUrl: string
    nodes: Array<{ target: string[]; failureSummary?: string }>
  }
  interface Report {
    type: string
    status: string
    result?: { violations?: Violation[]; error?: SerializedError }
  }
  type Listener = (payload: never) => void
  interface StorybookGlobals {
    __STORYBOOK_PREVIEW__: { ready(): Promise<void> }
    __STORYBOOK_ADDONS_CHANNEL__: {
      on(event: string, listener: Listener): void
      off(event: string, listener: Listener): void
      emit(event: string, payload: unknown): void
    }
  }

  const { __STORYBOOK_PREVIEW__: preview, __STORYBOOK_ADDONS_CHANNEL__: channel } =
    globalThis as unknown as StorybookGlobals
  await preview.ready()

  // V8 stacks start with the message, Firefox and WebKit stacks don't.
  const describeError = ({ name = 'Error', message = '', stack = '' }: SerializedError) => {
    const heading = `${name}: ${message}`
    return stack.startsWith(heading) ? stack : [heading, stack].filter(Boolean).join('\n')
  }

  const describeReport = ({ type, result }: Report) => {
    if (result?.error) {
      return `The ${type} check crashed: ${describeError(result.error)}`
    }
    return [
      `${type} violations:`,
      ...(result?.violations ?? []).flatMap((violation) => [
        `- ${violation.id} (${violation.impact}): ${violation.help} ${violation.helpUrl}`,
        ...violation.nodes.map(
          (node) => `  ${node.target.join(' ')}\n    ${node.failureSummary?.replaceAll('\n', '\n    ') ?? ''}`,
        ),
      ]),
    ].join('\n')
  }

  return new Promise((resolve) => {
    const listeners: Record<string, Listener> = {
      storyErrored: ({ title, description }: { title: string; description: string }) =>
        finish([`${title}\n${description}`]),
      storyThrewException: (error: SerializedError) => finish([describeError(error)]),
      playFunctionThrewException: (error: SerializedError) => finish([describeError(error)]),
      unhandledErrorsWhilePlaying: (errors: SerializedError[]) => finish(errors.map(describeError)),
      storyMissing: (id: string) => {
        if (id === storyId) finish([`The preview has no story "${storyId}".`])
      },
      // Has the a11y result, failed for stories with `a11y.test: 'error'`.
      storyFinished: ({ storyId: id, status, reporters }: { storyId: string; status: string; reporters: Report[] }) => {
        if (id !== storyId) return
        const failures = reporters.filter((report) => report.status === 'failed').map(describeReport)
        finish(status === 'error' && failures.length === 0 ? ['The story finished with an error.'] : failures)
      },
    }

    const timer = setTimeout(() => finish([`The story didn't finish within ${timeout / 1000}s.`]), timeout)

    function finish(failures: string[]) {
      clearTimeout(timer)
      for (const [event, listener] of Object.entries(listeners)) channel.off(event, listener)
      resolve(failures)
    }

    for (const [event, listener] of Object.entries(listeners)) channel.on(event, listener)
    channel.emit('setCurrentStory', { storyId, viewMode: 'story' })
  })
}
