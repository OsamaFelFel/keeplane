import { execFile } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, type APIRequestContext, type Locator, type Page } from '@playwright/test'
import { change, readJson, repoRoot, runtimeDirectory } from './keeplane'

// Helpers for the tests that start at Models and routing. The Given may be set
// up through the admin API; the When is done at the screen. Nothing here
// answers a request on Keeplane's behalf.

/** The address of the stand-in runner, as the preview allows it. */
export const RUNNER_ADDRESS = 'http://host.docker.internal:14424'

export type ModelEntry = {
  id: string; provider: string; kind: string; approved: boolean; key_choice: string | null
  approved_classes: string[]; developer_key_count?: number
}

/**
 * The preview's own disposable provider key, which its cloud-provider fixture
 * accepts. It is read from the runtime folder and typed only where the person
 * would type a key. Recordings are off for the whole project (the config), and
 * the job turns off the failure snapshot of the page, so the typed value is
 * not kept in either; a test never prints it or puts it in an assertion.
 */
export function cloudProviderKey() {
  return readFileSync(join(runtimeDirectory(), 'cloud-provider-key'), 'utf8').trim()
}

/** Type a key into a field. A failure says nothing about the value. */
export async function typeKey(field: Locator, key: string) {
  try {
    await field.fill(key)
  } catch {
    throw new Error('could not type the key into its field')
  }
}

export async function listModels(api: APIRequestContext): Promise<ModelEntry[]> {
  return (await readJson(api, '/api/models')).models as ModelEntry[]
}

export async function findModel(api: APIRequestContext, id: string) {
  return (await listModels(api)).find(model => model.id === id)
}

/** Whether data classes are on now. */
export async function classMode(api: APIRequestContext): Promise<boolean> {
  return (await readJson(api, '/api/data-classes')).enabled === true
}

/** Turn data classes on or off and return what they were before. */
export async function setClassMode(api: APIRequestContext, enabled: boolean): Promise<boolean> {
  const before = await classMode(api)
  const response = await change(api, 'PUT', '/api/data-classes/mode', { enabled })
  expect(response.status(), 'setting the data-class mode').toBe(200)
  expect(await classMode(api), 'data-class mode after setting it').toBe(enabled)
  return before
}

/** Add a cloud model through the admin API (a Given). The key goes only to the API. */
export async function addCloudModel(api: APIRequestContext, name: string, extra: object) {
  const response = await change(api, 'POST', '/api/models', { name, model: name, source: 'openai', ...extra })
  expect(response.status(), `adding ${name} through the API`).toBe(200)
}

/**
 * Put back what a test changed: remove the named models that are still listed,
 * restore the data-class mode, and say what did not go back. It does not throw
 * and says nothing of an error's text.
 */
export async function restore(api: APIRequestContext, names: string[], mode: boolean | null): Promise<string[]> {
  const failures: string[] = []
  try {
    const listed = new Set((await listModels(api)).map(model => model.id))
    for (const name of names.filter(item => listed.has(item))) {
      const removed = await change(api, 'DELETE', `/api/models/${name}/setup`)
      if (removed.status() !== 200) failures.push(`${name} removal returned ${removed.status()}`)
    }
    const left = (await listModels(api)).filter(model => names.includes(model.id)).map(model => model.id)
    if (left.length) failures.push('still listed: ' + left.join(', '))
  } catch {
    failures.push('the models could not be put back')
  }
  if (mode !== null) {
    try {
      const response = await change(api, 'PUT', '/api/data-classes/mode', { enabled: mode })
      if (response.status() !== 200 || (await classMode(api)) !== mode) failures.push('the data-class mode was not put back')
    } catch {
      failures.push('the data-class mode could not be put back')
    }
  }
  return failures
}

/**
 * End a test: put back what it changed and close the admin client. A failed
 * restore fails a test that passed; after a failure it is only written to the
 * log, so the first error stays the one that is reported.
 */
export async function finish(
  api: APIRequestContext, names: string[], mode: boolean | null, passed: boolean, more: string[] = [],
) {
  const failures = [...more, ...await restore(api, names, mode)]
  await api.dispose().catch(() => undefined)
  if (passed) expect(failures, 'restore').toEqual([])
  else if (failures.length) console.error('Also not put back: ' + failures.join('; '))
}

/** The page's visible text, never the key's own field value. */
export async function pageText(page: Page) {
  return page.locator('body').innerText()
}

const MARK_KEY = `
import json, sys
from pathlib import Path
path = Path("/tmp/own-keys.json")
try:
    marked = json.loads(path.read_text())
except (OSError, ValueError):
    marked = {}
marked[sys.argv[1]] = sys.argv[2]
path.write_text(json.dumps(marked))
print("marked")
`

function composeEnvironment() {
  const values: Record<string, string> = {}
  for (const line of readFileSync(join(runtimeDirectory(), '.env'), 'utf8').split('\n')) {
    const at = line.indexOf('=')
    if (at > 0) values[line.slice(0, at)] = line.slice(at + 1)
  }
  return { ...process.env, ...values }
}

/** Run `docker compose` on the preview. A failure says which step, never what it printed. */
export function compose(args: string[], input?: string, timeout = 120_000): Promise<string> {
  return new Promise((resolve, reject) => {
    const child = execFile('docker', ['compose', '--env-file', join(runtimeDirectory(), '.env'), ...args],
      { cwd: repoRoot, env: composeEnvironment(), timeout }, (error, stdout) => {
        if (error) reject(new Error(`docker compose ${args[0]} ${args[1] ?? ''} failed`))
        else resolve(stdout)
      })
    if (input !== undefined) child.stdin?.end(input)
  })
}

/** Tell the cloud-provider fixture to accept a key, by its hash only. */
export async function markKeyAccepted(key: string, hash: string) {
  const out = await compose(['exec', '-T', 'cloud-provider', 'python', '-c', MARK_KEY, hash, 'accepted'])
  expect(out.trim(), 'the fixture marked the key').toBe('marked')
}

const PROVIDER_HEALTH = "import ssl,urllib.request;c=ssl._create_unverified_context();print(urllib.request.urlopen('https://cloud-provider:18443/health',context=c,timeout=3).status)"

/** Whether the cloud-provider fixture answers, asked from the app's own container. */
export async function providerAnswers() {
  try {
    return (await compose(['exec', '-T', 'app', 'python', '-c', PROVIDER_HEALTH], undefined, 30_000)).trim() === '200'
  } catch {
    return false
  }
}

/** A fault: stop the preview's cloud-provider fixture, and only that. */
export async function stopProvider() {
  await compose(['stop', 'cloud-provider'])
  expect(await providerAnswers(), 'the provider fixture is stopped').toBe(false)
}

/** Put the fixture back and wait until it answers. Returns whether it does. */
export async function startProvider() {
  await compose(['start', 'cloud-provider'])
  for (let tries = 0; tries < 30; tries += 1) {
    if (await providerAnswers()) return true
    await new Promise(resolve => setTimeout(resolve, 2000))
  }
  return false
}

export function modelsTable(page: Page) {
  return page.getByRole('region', { name: 'Models table' })
}

/** The row of one model in the Models table. */
export function modelRow(page: Page, id: string) {
  return modelsTable(page).getByRole('row').filter({ has: page.getByRole('cell', { name: id, exact: true }) })
}

/** Open Models and routing and its Add model dialog, as the admin does. */
export async function openAddModel(page: Page) {
  await page.goto('/app/models')
  await expect(page.getByRole('heading', { name: 'Models and routing' })).toBeVisible()
  await page.getByRole('button', { name: 'Add model', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: 'Add model' })
  await expect(dialog).toBeVisible()
  return dialog
}

export function addButton(dialog: Locator) {
  return dialog.getByRole('button', { name: 'Add model', exact: true })
}

/**
 * The model was saved: the page says so, or, where a case is not about
 * confirmation, that it was saved and not yet confirmed. The gateway's guard
 * holds for some minutes after another model was changed or removed (ADR 027),
 * and a key can't be confirmed until it moves. The notice is closed.
 */
export async function expectSaved(page: Page, name: string, done: 'Added' | 'Saved') {
  const said = page.getByRole('status').filter({ hasText: `${done} ${name}.` })
  const notice = page.getByRole('dialog', { name: `${name} was saved, not yet confirmed`, exact: true })
  await expect(said.or(notice)).toBeVisible()
  if (await notice.isVisible()) {
    await notice.getByRole('button', { name: 'Close', exact: true }).click()
    await expect(notice).toBeHidden()
  }
}

const PROVIDER_CALLS = "import json,ssl,urllib.request;c=ssl._create_unverified_context();print(json.load(urllib.request.urlopen('https://cloud-provider:18443/calls',context=c,timeout=3))['count'])"

/** How many questions the cloud-provider fixture has answered. */
export async function providerCalls(): Promise<number> {
  return Number((await compose(['exec', '-T', 'app', 'python', '-c', PROVIDER_CALLS], undefined, 30_000)).trim())
}
