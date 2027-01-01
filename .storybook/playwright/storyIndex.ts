import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import path from 'node:path'

export const STORYBOOK_URL = process.env.STORYBOOK_URL ?? 'http://127.0.0.1:6006'

// Every worker loads the spec, so they all read this saved copy instead of fetching their own.
const INDEX_FILE = path.resolve(__dirname, '../../node_modules/.cache/storybook-playwright/index.json')

export interface StoryEntry {
  id: string
  title: string
  name: string
  importPath: string
}

interface IndexEntry extends StoryEntry {
  type: 'story' | 'docs'
  tags?: string[]
}

/** Playwright `globalSetup`: saves the running Storybook's story index for the spec to read. */
export default async function downloadStoryIndex() {
  const url = new URL('index.json', STORYBOOK_URL)
  const response = await fetch(url).catch(() => undefined)
  if (!response?.ok) {
    throw new Error(`Couldn't load ${url}. Is Storybook running there?`)
  }
  mkdirSync(path.dirname(INDEX_FILE), { recursive: true })
  writeFileSync(INDEX_FILE, await response.text())
}

/** Stories to test, grouped by file. Needs `downloadStoryIndex` to have run, so `playwright test --list` fails. */
export function readStoriesByFile() {
  const index: { entries: Record<string, IndexEntry> } = JSON.parse(readFileSync(INDEX_FILE, 'utf8'))
  const storiesByFile = new Map<string, StoryEntry[]>()
  for (const entry of Object.values(index.entries)) {
    if (entry.type !== 'story' || !entry.tags?.includes('test')) continue
    const stories = storiesByFile.get(entry.importPath) ?? []
    stories.push(entry)
    storiesByFile.set(entry.importPath, stories)
  }
  return storiesByFile
}
