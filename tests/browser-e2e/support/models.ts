import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, type APIRequestContext, type Locator, type Page } from '@playwright/test'
import { change, readJson, runtimeDirectory } from './keeplane'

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
 * would type a key; it is never printed or put in an assertion message.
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
 * restore the data-class mode, and say what did not go back. Call it in `finally`.
 */
export async function restore(api: APIRequestContext, names: string[], mode: boolean | null): Promise<string[]> {
  const failures: string[] = []
  const listed = new Set((await listModels(api)).map(model => model.id))
  for (const name of names.filter(item => listed.has(item))) {
    const removed = await change(api, 'DELETE', `/api/models/${name}/setup`)
    if (removed.status() !== 200) failures.push(`${name} removal returned ${removed.status()}`)
  }
  const left = (await listModels(api)).filter(model => names.includes(model.id)).map(model => model.id)
  if (left.length) failures.push('still listed: ' + left.join(', '))
  if (mode !== null) {
    const response = await change(api, 'PUT', '/api/data-classes/mode', { enabled: mode })
    if (response.status() !== 200 || (await classMode(api)) !== mode) failures.push('the data-class mode was not put back')
  }
  return failures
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
