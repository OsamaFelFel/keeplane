import { randomBytes, randomUUID } from 'node:crypto'
import { expect, request, type APIRequestContext, type Page } from '@playwright/test'
import { base, change, readJson, suffix } from './keeplane'
import type { StandInRunner } from './runner'

// Helpers for the Data classes and Audit user-story tests. The Given is set up
// through the admin API; the When and the Then are at the screen. Every helper
// that changes install-wide state has a matching "put it back and check it".

export const runnerAddress = 'http://host.docker.internal:14424'

export type AuditKind = 'settings' | 'held_requests' | 'model_answers'
export const auditKinds: AuditKind[] = ['settings', 'held_requests', 'model_answers']

type DataClass = { id: string; name: string; approved_model_ids: string[]; project_count: number }

export async function classMode(api: APIRequestContext): Promise<boolean> {
  const listing = await readJson(api, '/api/data-classes')
  return listing.enabled as boolean
}

export async function setClassMode(api: APIRequestContext, enabled: boolean) {
  const response = await change(api, 'PUT', '/api/data-classes/mode', { enabled })
  expect(response.status(), 'data class mode change: ' + await response.text()).toBe(200)
  expect(await classMode(api), `data classes are ${enabled ? 'on' : 'off'}`).toBe(enabled)
}

export async function dataClasses(api: APIRequestContext): Promise<DataClass[]> {
  return (await readJson(api, '/api/data-classes')).classes as DataClass[]
}

export async function classNamed(api: APIRequestContext, name: string) {
  return (await dataClasses(api)).find(item => item.name === name)
}

export async function addClass(api: APIRequestContext, name: string, modelIds: string[] = []) {
  const response = await change(api, 'POST', '/api/data-classes', { name, approved_model_ids: modelIds })
  expect(response.status(), `adding class ${name}: ${await response.text()}`).toBe(201)
  return (await response.json()).id as string
}

/** Remove a class by name if it is there, then check it is gone. */
export async function removeClassNamed(api: APIRequestContext, name: string, failures: string[]) {
  const found = await classNamed(api, name)
  if (found) {
    const removed = await change(api, 'DELETE', `/api/data-classes/${found.id}`)
    if (removed.status() !== 200) failures.push(`class ${name} removal returned ${removed.status()}`)
  }
  if (await classNamed(api, name)) failures.push(`class ${name} is still listed`)
}

export async function auditOptions(api: APIRequestContext): Promise<Record<string, boolean>> {
  return (await readJson(api, '/api/audit/options')).options
}

export async function setAuditOption(api: APIRequestContext, kind: AuditKind, enabled: boolean) {
  const response = await change(api, 'PUT', `/api/audit/options/${kind}`, { enabled })
  expect(response.status(), `audit switch ${kind}: ${await response.text()}`).toBe(200)
}

/** The Given of every Audit test: the three optional kinds are off (see the order rule). */
export async function expectAuditOptionsOff(api: APIRequestContext) {
  expect(await auditOptions(api), 'every optional record kind is off before this test').toEqual(
    { settings: false, held_requests: false, model_answers: false })
}

export type AuditRecord = { id: number; kind: string; when: string; who: string; what: string }

export async function auditRecords(api: APIRequestContext, kind: string, search: string, page = 1) {
  const query = new URLSearchParams({ kind, search, page: String(page) })
  return await readJson(api, '/api/audit/records?' + query) as { records: AuditRecord[]; total: number; has_more: boolean }
}

/** Put the optional kinds and the class mode back to off and say what did not go back. */
export async function restoreOffState(api: APIRequestContext, failures: string[], mode: boolean) {
  for (const kind of auditKinds) {
    const response = await change(api, 'PUT', `/api/audit/options/${kind}`, { enabled: false })
    if (response.status() !== 200) failures.push(`audit switch ${kind} returned ${response.status()}`)
  }
  const options = await auditOptions(api)
  if (auditKinds.some(kind => options[kind])) failures.push('an audit switch is still on: ' + JSON.stringify(options))
  const response = await change(api, 'PUT', '/api/data-classes/mode', { enabled: mode })
  if (response.status() !== 200) failures.push('class mode restore returned ' + response.status())
  if (await classMode(api) !== mode) failures.push('class mode is not back to ' + mode)
}

/** Set a model up from the stand-in runner through the admin API. */
export async function addModel(api: APIRequestContext, runner: StandInRunner, id: string, window = 8192) {
  runner.serve('up-' + id, window)
  const response = await change(api, 'POST', '/api/models', {
    name: id, model: 'up-' + id, source: 'runner', address: runnerAddress, approved_classes: [],
  })
  expect(response.status(), `adding model ${id}: ${await response.text()}`).toBe(200)
}

/** Remove a model's setup if it is there; a model a level or a rule uses is reported. */
export async function removeModelSetup(api: APIRequestContext, id: string, failures: string[]) {
  const removed = await change(api, 'DELETE', `/api/models/${id}/setup`)
  if (removed.status() !== 200) failures.push(`model ${id} removal returned ${removed.status()}`)
  const listing = await readJson(api, '/api/models')
  if ((listing.models as { id: string }[]).some(model => model.id === id)) failures.push(`model ${id} is still listed`)
}

export async function signInApi(username: string, password: string) {
  const api = await request.newContext({ baseURL: base, extraHTTPHeaders: { Origin: base } })
  const token = (await (await api.get('/api/auth-options')).json()).csrf_token
  const response = await api.post('/api/session', {
    data: { username, password },
    headers: { 'X-CSRFToken': token, 'X-Keeplane-Action': '1' },
  })
  expect(response.status(), `${username} could not sign in`).toBe(200)
  return api
}

export type Developer = { id: string; username: string; token: string }

/** A temporary developer, signed in, with the bearer token the command and the gateway use. */
export async function createDeveloper(admin: APIRequestContext, prefix: string): Promise<Developer> {
  const username = `${prefix}-${suffix()}`
  const password = randomBytes(18).toString('base64url')
  const created = await change(admin, 'POST', '/api/users', { username, role: 'developer', password })
  expect(created.status(), `creating ${username}: ${await created.text()}`).toBe(201)
  const id = (await created.json()).id as string
  const signedIn = await signInApi(username, password)
  const session = (await signedIn.storageState()).cookies.find(cookie => cookie.name === 'keeplane_session')
  await signedIn.dispose()
  expect(session, 'the developer has a session').toBeTruthy()
  return { id, username, token: session!.value }
}

export async function removeDeveloper(admin: APIRequestContext, developer: Developer | null, failures: string[]) {
  if (!developer) return
  const removed = await change(admin, 'DELETE', `/api/users/${developer.id}`)
  if (removed.status() !== 200) failures.push(`developer removal returned ${removed.status()}`)
}

/** The developer registers a project, as the command does before it asks for models. */
export async function registerProject(developer: Developer, name: string) {
  const id = randomUUID()
  const api = await request.newContext({ baseURL: base, extraHTTPHeaders: { Origin: base } })
  const registered = await api.post('/api/runtime/projects', {
    data: { project_id: id, name }, headers: { Authorization: 'Bearer ' + developer.token },
  })
  expect(registered.status(), `registering project ${name}`).toBe(200)
  await api.dispose()
  return id
}

/** The text of "Showing a–b of N records" on the Audit screen. */
export async function auditCount(page: Page) {
  const text = await page.getByText(/^Showing \d+–\d+ of \d+ records$/).textContent()
  return Number(/of (\d+) records/.exec(text ?? "")?.[1] ?? 0)
}

export async function openAudit(page: Page, show: string, search: string) {
  await page.goto('/app/audit')
  await expect(page.getByRole('heading', { name: 'Audit', exact: true })).toBeVisible()
  await page.getByLabel('Show', { exact: true }).selectOption({ label: show })
  await page.getByLabel('Search records').fill(search)
}

/** Put the class mode back and say if it did not go back. */
export async function restoreClassMode(api: APIRequestContext, mode: boolean, failures: string[]) {
  const response = await change(api, 'PUT', '/api/data-classes/mode', { enabled: mode })
  if (response.status() !== 200) failures.push('class mode restore returned ' + response.status())
  if (await classMode(api) !== mode) failures.push('class mode is not back to ' + mode)
}
