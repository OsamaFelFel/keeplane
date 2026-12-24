import { randomBytes } from 'node:crypto'
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, request, type APIRequestContext, type Page, test } from '@playwright/test'

// Shared helpers for the user-story tests. A test starts at the real screen
// (signInAtScreen) and does its When there. The Given may be set up through the
// admin API (adminApi, change), and the Then may be confirmed through it too.
// Nothing here answers a request on Keeplane's behalf.

export const base = (process.env.KEEPLANE_BASE_URL ?? 'http://127.0.0.1:3000').replace(/\/$/, '')

export const repoRoot = fileURLToPath(new URL('../../../', import.meta.url))

export function runtimeDirectory() {
  const legacy = '/private/tmp/keeplane-accounts-trial'
  return process.env.KEEPLANE_RUNTIME_DIR ?? (existsSync(legacy) ? legacy : join(repoRoot, '.keeplane/local'))
}

export function firstAdminPassword() {
  return readFileSync(join(runtimeDirectory(), 'first-admin-password'), 'utf8').trim()
}

export function suffix() {
  return randomBytes(3).toString('hex')
}

/** A signed-in API client for the first admin. A missing or unready service fails the test. */
export async function adminApi(): Promise<APIRequestContext> {
  const api = await request.newContext({ baseURL: base, extraHTTPHeaders: { Origin: base } })
  const options = await api.get('/api/auth-options')
  expect(options.status(), 'Keeplane did not answer at ' + base + '; start the preview with deploy/local/up.py').toBe(200)
  const response = await api.post('/api/session', {
    data: { username: 'first-admin', password: firstAdminPassword() },
    headers: { 'X-CSRFToken': (await options.json()).csrf_token, 'X-Keeplane-Action': '1' },
  })
  expect(response.status(), 'first-admin could not sign in').toBe(200)
  return api
}

export async function change(api: APIRequestContext, method: 'POST' | 'PUT' | 'DELETE', path: string, data: object = {}) {
  const token = (await (await api.get('/api/auth-options')).json()).csrf_token
  return api.fetch(path, { method, data, headers: { 'X-CSRFToken': token, 'X-Keeplane-Action': '1' } })
}

const NOT_READY = 'This model is not ready on every gateway copy. That is normal for a few minutes after a model that is set up is changed or removed; a further change, an add too, starts the wait again. If it goes on, check Gateway copies.'

/**
 * Ask a model a question through Keeplane. After a model that is set up is
 * changed or removed, Ask can answer for a few minutes that the model is not
 * ready on every gateway copy; this waits that out and returns the answer that
 * follows.
 */
export async function ask(api: APIRequestContext, model: string) {
  const deadline = Date.now() + 330_000
  let extended = false
  for (;;) {
    const response = await change(api, 'POST', '/api/ask', { model, prompt: 'Say hello' })
    if (response.status() !== 503 || Date.now() > deadline) return response
    const body = await response.json().catch(() => ({})) as { error?: string }
    if (body.error !== NOT_READY) return response
    if (!extended) test.setTimeout(test.info().timeout + 360_000)
    extended = true
    await new Promise(resolve => setTimeout(resolve, 5_000))
  }
}

/**
 * Ask right after a change, without waiting: either the model answers, or Ask
 * says the model is not ready on every gateway copy and nothing was sent to the
 * runner or provider behind it (`calls` counts what reached it).
 */
export async function answersOrIsNotReady(api: APIRequestContext, model: string, answer: string, calls: () => number | Promise<number>) {
  const before = await calls()
  const response = await change(api, 'POST', '/api/ask', { model, prompt: 'Say hello' })
  const body = await response.json().catch(() => ({})) as { answer?: string; error?: string }
  if (response.status() === 200) {
    expect(body.answer, `asking ${model}`).toBe(answer)
    return
  }
  expect({ status: response.status(), error: body.error, sent: await calls() - before }, `asking ${model}`).toEqual({ status: 503, error: NOT_READY, sent: 0 })
}

/** GET a JSON path that must answer 200. A 503 or any other answer fails the test. */
export async function readJson(api: APIRequestContext, path: string) {
  const response = await api.get(path)
  expect(response.status(), `GET ${path}`).toBe(200)
  return response.json()
}

/** The users whose name matches `search`, as the Users screen's own list reads them. */
export async function usersMatching(api: APIRequestContext, search: string) {
  const listing = await readJson(api, '/api/users?' + new URLSearchParams({ page: '1', page_size: '25', search }))
  return (listing.users as { id: string; username: string }[]).filter(user => user.username === search)
}

/** Remove every user with this exact name, then check none is left. */
export async function removeUsers(api: APIRequestContext, username: string) {
  for (const user of await usersMatching(api, username)) {
    const removed = await change(api, 'DELETE', `/api/users/${user.id}`)
    expect(removed.status(), `removing ${username}`).toBe(200)
  }
  expect(await usersMatching(api, username), `${username} is gone after cleanup`).toHaveLength(0)
}

/** Sign in as the first admin at the real sign-in page; the person's own first step. */
export async function signInAtScreen(page: Page) {
  await page.goto('/app/')
  await page.getByLabel('Username').fill('first-admin')
  await page.getByLabel('Password').fill(firstAdminPassword())
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('heading', { name: 'Users' })).toBeVisible()
}
