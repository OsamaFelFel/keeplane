import { execFile } from 'node:child_process'
import { randomBytes, randomUUID } from 'node:crypto'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { expect, request, type APIRequestContext } from '@playwright/test'
import { adminApi, base, change, readJson, removeUsers, repoRoot, runtimeDirectory, suffix } from '../support/keeplane'
import { classMode, restore, RUNNER_ADDRESS, setClassMode } from '../support/models'
import { StandInRunner } from '../support/runner'

// Helpers for the tests that need an install with personal-data detection.
// They run only in the job that starts the preview with the detection image
// (live-e2e-detection). A test makes what it needs here (a stand-in runner, a
// few models, a developer and a project), does its When at the screen or by a
// developer's request, and puts everything back. All personal data is made up:
// the fixed English set in tests/fixtures/personal_data. Nothing here prints
// or keeps a request's text, a token or a key.

export const GUARDED = `http://127.0.0.1:${process.env.KEEPLANE_RUNTIME_PORT ?? '5000'}/v1/chat/completions`

export type Detection = { enabled: boolean; class_id: string | null; available: boolean }
export type Reply = { status: number; answer: string | null; error: string | null }

type FixtureCase = { id: string; kind: string; text: string; expect: { type: string; value: string }[] }

/** One case of the fixed English set, by id: its text and the values it carries. */
export function fixture(id: string): FixtureCase {
  const set = JSON.parse(readFileSync(join(repoRoot, 'tests/fixtures/personal_data/english-set.json'), 'utf8'))
  const found = (set.cases as FixtureCase[]).find(item => item.id === id)
  expect(found, `${id} is in the fixed English set`).toBeTruthy()
  return found as FixtureCase
}

/** The requests these tests send: PM-03 and PM-04 prove the detector on these forms. */
export const PERSONAL = { email: 'EN2-027', phone: 'EN2-045', card: 'EN2-061' }
export const CLEAN = { code: 'EN2-146', stack: 'EN2-151', log: 'EN2-155' }

/** The product's own sentence for a request held to a class a model isn't approved for. */
export function heldMessage(heldAs: string, model: string) {
  return `This request is handled as ${heldAs} and ${model} isn't approved for it, so nothing was sent. `
    + `Run it with a model approved for ${heldAs}, or ask your admin to approve one.`
}

export async function detectionSetting(admin: APIRequestContext): Promise<Detection> {
  return (await readJson(admin, '/api/data-classes')).detection as Detection
}

export async function setDetection(admin: APIRequestContext, enabled: boolean, classId: string) {
  const response = await change(admin, 'PUT', '/api/data-classes/detection', { enabled, class_id: classId })
  expect(response.status(), 'setting personal-data detection').toBe(200)
  expect(await detectionSetting(admin), 'detection after setting it').toMatchObject({ enabled, class_id: classId })
}

export async function heldRequestsRecorded(admin: APIRequestContext): Promise<boolean> {
  return (await readJson(admin, '/api/audit/options')).options.held_requests === true
}

export async function setHeldRequestsRecorded(admin: APIRequestContext, enabled: boolean) {
  const response = await change(admin, 'PUT', '/api/audit/options/held_requests', { enabled })
  expect(response.status(), 'the held-back requests switch').toBe(200)
  expect(await heldRequestsRecorded(admin), 'the held-back requests switch after setting it').toBe(enabled)
}

type Wanted = { key: string; classes: string[] }

export type World = {
  admin: APIRequestContext
  runner: StandInRunner
  tag: string
  names: Record<string, string>
  developer: { id: string; username: string; token: string } | null
  project: { id: string; name: string }
  send: (key: string, text: string) => Promise<Reply>
  /** Completions the stand-in runner answered, by model key. */
  counts: () => Record<string, number>
  before: { mode: boolean; detection: Detection | null; held: boolean | null }
  failures: string[]
  gate: APIRequestContext | null
}

function asReply(status: number, raw: string): Reply {
  let body: unknown = {}
  try { body = JSON.parse(raw) } catch { /* not JSON */ }
  const record = (typeof body === 'object' && body !== null ? body : {}) as Record<string, unknown>
  let error: string | null = null
  if (typeof record.error === 'string') error = record.error
  else if (typeof record.error === 'object' && record.error !== null) {
    const message = (record.error as Record<string, unknown>).message
    error = typeof message === 'string' ? message : null
  }
  const choices = record.choices as { message?: { content?: string } }[] | undefined
  const answer = status === 200 && choices?.length ? (choices[0].message?.content ?? null) : null
  return { status, answer, error }
}

/**
 * Open a test's world: data classes on, a stand-in runner, the wanted models
 * (named `ee-<prefix>-<key>-<tag>`), a developer and a project with no class.
 * Waits until the guarded gateway has taken every model. The state to put back
 * is read first. Throws if the preview was not started with detection.
 */
export async function openWorld(prefix: string, wanted: Wanted[]): Promise<World> {
  expect(process.env.KEEPLANE_PERSONAL_DATA_DETECTION, 'this job starts the preview with detection installed').toBe('1')
  expect(process.env.KEEPLANE_RUNTIME_APP_IMAGE, 'this job starts the preview with the detection image').toBeTruthy()
  const admin = await adminApi()
  const tag = suffix()
  const world: World = {
    admin, tag, runner: await StandInRunner.start(), names: {}, developer: null,
    project: { id: randomUUID(), name: `Detection ${prefix} ${tag}` },
    send: async () => { throw new Error('the world is not open') },
    counts: () => ({}), before: { mode: false, detection: null, held: null }, failures: [], gate: null,
  }
  try {
    world.before.mode = await classMode(admin)
    expect(world.before.mode, 'data classes are off at the start (the order rule in tests/e2e/user-story-cases.md)').toBe(false)
    await setClassMode(admin, true)
    world.before.detection = await detectionSetting(admin)
    expect(world.before.detection, 'detection is installed and off at the start').toMatchObject({ enabled: false, available: true })
    world.before.held = await heldRequestsRecorded(admin)
    expect(world.before.held, 'recording held-back requests is off at the start').toBe(false)
    // Given: the models, one at a time (the runner lists the one it serves now).
    for (const model of wanted) {
      const name = `ee-${prefix}-${model.key}-${tag}`
      world.names[model.key] = name
      world.runner.serve(name, null)
      const added = await change(admin, 'POST', '/api/models', {
        name, model: name, source: 'runner', address: RUNNER_ADDRESS, approved_classes: model.classes,
      })
      expect(added.status(), `adding ${name} through the API`).toBe(200)
    }
    // A developer who signs in with a password, as the other tests of the family do.
    const username = `ee-${prefix}-dev-${tag}`
    const password = randomBytes(18).toString('base64url')
    const created = await change(admin, 'POST', '/api/users', { username, role: 'developer', password })
    expect(created.status(), 'creating the developer').toBe(201)
    world.developer = { id: (await created.json()).id as string, username, token: '' }
    const login = await request.newContext({ baseURL: base, extraHTTPHeaders: { Origin: base } })
    try {
      let signedIn = 0
      try {
        const options = await (await login.get('/api/auth-options')).json()
        const session = await login.post('/api/session', {
          data: { username, password }, headers: { 'X-CSRFToken': options.csrf_token, 'X-Keeplane-Action': '1' },
        })
        signedIn = session.status()
      } catch {
        throw new Error('the developer could not sign in')
      }
      expect(signedIn, 'the developer signs in').toBe(200)
      const cookie = (await login.storageState()).cookies.find(item => item.name === 'keeplane_session')
      expect(cookie, 'the developer has a session').toBeTruthy()
      world.developer.token = cookie!.value
    } finally {
      await login.dispose()
    }
    const bearer = { Authorization: 'Bearer ' + world.developer.token }
    const registering = await request.newContext({ baseURL: base, extraHTTPHeaders: { Origin: base } })
    try {
      let status = 0
      try {
        status = (await registering.post('/api/runtime/projects', {
          data: { project_id: world.project.id, name: world.project.name }, headers: bearer,
        })).status()
      } catch {
        throw new Error('the project could not be registered')
      }
      expect(status, 'registering the project').toBe(200)
    } finally {
      await registering.dispose()
    }
    // The developer's coding runtime sends to the guarded gateway directly.
    world.gate = await request.newContext()
    const gate = world.gate
    world.send = async (key, text) => {
      // A failed call says nothing of what was sent: its own message lists request headers.
      try {
        const response = await gate.post(GUARDED, {
          data: { model: world.names[key], messages: [{ role: 'user', content: text }], max_tokens: 8 },
          headers: { ...bearer, 'X-Keeplane-Project-ID': world.project.id },
          timeout: 90_000,
        })
        return asReply(response.status(), await response.text())
      } catch {
        throw new Error('the request to the guarded gateway did not get an answer')
      }
    }
    world.counts = () => Object.fromEntries(Object.entries(world.names).map(([key, name]) => [key, world.runner.by[name] ?? 0]))
    for (const model of wanted) await untilAnswered(world, model.key)
    return world
  } catch (error) {
    await closeWorld(world, false)
    throw error
  }
}

/** Wait for the guarded gateway to take a model (the enroller works every two seconds). */
export async function untilAnswered(world: World, key: string, seconds = 420) {
  const end = Date.now() + seconds * 1000
  for (;;) {
    try {
      if ((await world.send(key, 'class check')).status === 200) return
    } catch { /* the guarded port is not there yet */ }
    if (Date.now() > end) throw new Error(`the guarded gateway did not take ${key} in time`)
    await new Promise(resolve => setTimeout(resolve, 3000))
  }
}

/**
 * Put back what the world changed and say what did not go back. A failed
 * restore fails a test that passed; after a failure it is only logged, so the
 * first error stays the one that is reported.
 */
export async function closeWorld(world: World, passed: boolean) {
  const failures = [...world.failures]
  const admin = world.admin
  try {
    // Detection and the Audit switch first: turning detection off needs data classes on.
    if (world.before.detection) {
      const response = await change(admin, 'PUT', '/api/data-classes/detection', {
        enabled: world.before.detection.enabled, class_id: world.before.detection.class_id,
      })
      if (response.status() !== 200) failures.push(`detection restore returned ${response.status()}`)
      const now = await detectionSetting(admin)
      if (now.enabled !== world.before.detection.enabled || now.class_id !== world.before.detection.class_id) {
        failures.push('detection is not back to its earlier setting')
      }
    }
    if (world.before.held !== null) {
      const response = await change(admin, 'PUT', '/api/audit/options/held_requests', { enabled: world.before.held })
      if (response.status() !== 200 || (await heldRequestsRecorded(admin)) !== world.before.held) {
        failures.push('the held-back requests switch is not back')
      }
    }
  } catch {
    failures.push('detection or the Audit switch could not be put back')
  }
  failures.push(...await restore(admin, Object.values(world.names), world.before.mode))
  try {
    if (world.developer) {
      await removeUsers(admin, world.developer.username)
    }
  } catch {
    failures.push('the developer could not be removed')
  }
  await world.runner.stop().catch(() => undefined)
  await world.gate?.dispose().catch(() => undefined)
  await admin.dispose().catch(() => undefined)
  if (passed) expect(failures, 'restore').toEqual([])
  else if (failures.length) console.error('Also not put back: ' + failures.join('; '))
}

// A fault for the detector. In this install it runs inside the app, so the one
// way to make only the detector fail from outside is to start the app again
// with a model name that is not installed (the app still starts, detection
// stays on and reports that it isn't installed), then start it again as the
// job started it.

function composeEnvironment() {
  const values: Record<string, string> = {}
  for (const line of readFileSync(join(runtimeDirectory(), '.env'), 'utf8').split('\n')) {
    const at = line.indexOf('=')
    if (at > 0) values[line.slice(0, at)] = line.slice(at + 1)
  }
  return { ...process.env, ...values, KEEPLANE_RUNTIME_PORT: process.env.KEEPLANE_RUNTIME_PORT ?? '5000' }
}

function recreateApp(override?: string): Promise<void> {
  const files = ['-f', join(repoRoot, 'compose.yaml'), '-f', join(repoRoot, 'deploy/local/runtime.yaml')]
  if (override) files.push('-f', override)
  const args = ['compose', '--env-file', join(runtimeDirectory(), '.env'), ...files,
    'up', '-d', '--no-build', '--pull', 'never', '--no-deps', '--force-recreate', 'app']
  return new Promise((resolve, reject) => {
    execFile('docker', args, { cwd: repoRoot, env: composeEnvironment(), timeout: 240_000 }, (error, _out, errors) => {
      if (error) reject(new Error('the app could not be started again: ' + String(errors).slice(-400)))
      else resolve()
    })
  })
}

async function untilAppReady(seconds = 360) {
  const probe = await request.newContext()
  try {
    const end = Date.now() + seconds * 1000
    for (;;) {
      try {
        if ((await probe.get(base + '/health/app', { timeout: 5000 })).status() === 200) return
      } catch { /* not up yet */ }
      if (Date.now() > end) throw new Error('the app did not become ready')
      await new Promise(resolve => setTimeout(resolve, 3000))
    }
  } finally {
    await probe.dispose()
  }
}

/** The detector model name the running app was started with ('' when it has none set). */
export function appDetectorModel(): Promise<string> {
  const files = ['-f', join(repoRoot, 'compose.yaml'), '-f', join(repoRoot, 'deploy/local/runtime.yaml')]
  const args = ['compose', '--env-file', join(runtimeDirectory(), '.env'), ...files,
    'exec', '-T', 'app', 'sh', '-c', 'echo "${KEEPLANE_PERSONAL_DATA_MODEL:-}"']
  return new Promise((resolve, reject) => {
    execFile('docker', args, { cwd: repoRoot, env: composeEnvironment(), timeout: 60_000 }, (error, stdout) => {
      if (error) reject(new Error('the detector model setting could not be read'))
      else resolve(stdout.trim())
    })
  })
}

// What the app was started with before a test changed it; set by breakDetector
// and cleared once fixDetector has put it back and compared it.
const app = { changed: false, model: '' }

/** Start the app again with the detector unable to load its model. Returns a fresh admin client. */
export async function breakDetector(): Promise<APIRequestContext> {
  app.model = await appDetectorModel()
  app.changed = true
  const folder = mkdtempSync(join(tmpdir(), 'keeplane-detector-'))
  try {
    const file = join(folder, 'detector-down.yaml')
    writeFileSync(file, 'services:\n  app:\n    environment:\n      KEEPLANE_PERSONAL_DATA_MODEL: en_core_web_absent\n')
    await recreateApp(file)
  } finally {
    rmSync(folder, { recursive: true, force: true })
  }
  await untilAppReady()
  return adminApi()
}

/** Start the app again as the job started it. Returns a fresh admin client. */
export async function fixDetector(): Promise<APIRequestContext> {
  await recreateApp()
  await untilAppReady()
  const admin = await adminApi()
  expect(await appDetectorModel(), 'the app has its detector model setting again').toBe(app.model)
  const listing = await readJson(admin, '/api/data-classes')
  if (listing.detection) expect(listing.detection.available, 'the detector is installed again').toBe(true)
  app.changed = false
  return admin
}

/** For an afterAll: start the app as the job started it if a test left it changed. */
export async function restoreAppIfChanged() {
  if (!app.changed) return
  const admin = await fixDetector()
  await admin.dispose()
}
