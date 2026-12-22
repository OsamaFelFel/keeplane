import { expect, type APIRequestContext, type Locator, type Page } from '@playwright/test'
import { change, readJson } from './keeplane'
import { RUNNER_ADDRESS } from './models'

// Helpers for the tests that remove a provider connection or a web access
// destination at the screen (the AR cases in tests/e2e/user-story-cases.md).
// The Given may be set up through the admin API; the When and the Then are at
// the screen. Nothing here answers a request on Keeplane's behalf.

/** An address a keyless connection may use: the stand-in runner's, as the preview allows it. */
export const CONNECTION_ADDRESS = RUNNER_ADDRESS + '/v1'

export type ConnectionEntry = { id: string; name: string; kind: string; base_url: string; has_key: boolean; models: string[] }
export type DestinationEntry = { id: number; host: string; label: string; created_by: string }

export async function listConnections(api: APIRequestContext): Promise<ConnectionEntry[]> {
  return (await readJson(api, '/api/connections')).connections as ConnectionEntry[]
}

export async function connectionNamed(api: APIRequestContext, name: string) {
  return (await listConnections(api)).find(item => item.name === name)
}

export async function listDestinations(api: APIRequestContext): Promise<DestinationEntry[]> {
  return (await readJson(api, '/api/web/destinations')).destinations as DestinationEntry[]
}

export async function destinationLabeled(api: APIRequestContext, label: string) {
  return (await listDestinations(api)).find(item => item.label === label)
}

/** A change that may wait for the model enroller, so it may take longer than the default. */
export async function changeSlow(api: APIRequestContext, method: 'POST' | 'DELETE', path: string, data: object = {}) {
  const token = (await (await api.get('/api/auth-options')).json()).csrf_token
  return api.fetch(path, { method, data, timeout: 150_000, headers: { 'X-CSRFToken': token, 'X-Keeplane-Action': '1' } })
}

/** Remove the named models (if listed), then the named connection (if listed); say what did not go. */
export async function removeConnectionNamed(api: APIRequestContext, name: string, failures: string[]) {
  try {
    const found = await connectionNamed(api, name)
    if (found) {
      for (const model of found.models) {
        const removed = await changeSlow(api, 'DELETE', `/api/models/${model}/setup`)
        if (removed.status() !== 200) failures.push(`model ${model} removal returned ${removed.status()}`)
      }
      const gone = await change(api, 'DELETE', `/api/connections/${found.id}`)
      if (gone.status() !== 200) failures.push(`connection ${name} removal returned ${gone.status()}`)
    }
    if (await connectionNamed(api, name)) failures.push(`connection ${name} is still listed`)
  } catch {
    failures.push(`connection ${name} could not be put back`)
  }
}

/** Remove the destination with this label if it is listed, then check it is gone. */
export async function removeDestinationLabeled(api: APIRequestContext, label: string, failures: string[]) {
  try {
    const found = await destinationLabeled(api, label)
    if (found) {
      const removed = await change(api, 'DELETE', `/api/web/destinations/${found.id}`)
      if (removed.status() !== 200) failures.push(`destination ${label} removal returned ${removed.status()}`)
    }
    if (await destinationLabeled(api, label)) failures.push(`destination ${label} is still listed`)
  } catch {
    failures.push(`destination ${label} could not be put back`)
  }
}

export function connectionsTable(page: Page): Locator {
  return page.getByRole('region', { name: 'Provider connections table' })
}

export function connectionRow(page: Page, name: string): Locator {
  return connectionsTable(page).getByRole('row').filter({ has: page.getByRole('cell', { name, exact: true }) })
}

export function destinationsTable(page: Page): Locator {
  return page.getByRole('region', { name: 'Approved destinations table' })
}

export function destinationRow(page: Page, label: string): Locator {
  return destinationsTable(page).getByRole('row').filter({ has: page.getByRole('cell', { name: label, exact: true }) })
}

/** Wait until a reloaded table has stopped showing its loading row. */
export async function loaded(table: Locator, loading: string) {
  await expect(table).toBeVisible()
  await expect(table).not.toContainText(loading)
}
