import { expect, type APIRequestContext, type Page } from '@playwright/test'
import { change, readJson } from './keeplane'
import { compose, findModel, finish, RUNNER_ADDRESS } from './models'
import type { StandInRunner } from './runner'

// Helpers for the tests of routing (complexity levels and persona rules), of a
// model added outside Keeplane, and of the gateway not answering. The Given may
// be set up through the admin API or the gateway's own management route; the
// When is done at the screen. Nothing here answers a request for Keeplane.

export type LevelEntry = {
  level: string; name: string; model_id: string | null; keeplane_pick: string | null
  changed_by_admin: boolean; admin_model_id: string | null; admin_model_set_up: boolean | null
}
export type RuleEntry = { persona: string; name: string; model_id: string; model_set_up: boolean }
export type LevelName = 'Simple' | 'Standard' | 'Complex'

/** The levels and persona rules as Models and routing reads them. */
export async function routing(api: APIRequestContext) {
  const body = await readJson(api, '/api/models')
  return { levels: body.levels as LevelEntry[], rules: body.persona_rules as RuleEntry[] }
}

/** Set up models by their IDs, as the screen's own list reports them. */
export async function setUpIds(api: APIRequestContext) {
  const body = await readJson(api, '/api/models')
  return (body.models as { id: string; approved: boolean }[]).filter(model => model.approved).map(model => model.id)
}

/** Add a model from the stand-in runner through the admin API, with a context window (a Given). */
export async function addRunnerModel(api: APIRequestContext, runner: StandInRunner, name: string, window: number | null) {
  runner.serve('up-' + name, window)
  const response = await change(api, 'POST', '/api/models', {
    name, model: 'up-' + name, source: 'runner', address: RUNNER_ADDRESS, approved_classes: [],
  })
  expect(response.status(), `adding ${name} through the API`).toBe(200)
}

/** Keeplane's pick for each level, worked out from the windows, as the spec says. */
export function expectedPicks(windows: Record<string, number | null>): Record<LevelName, string> {
  const order = Object.keys(windows).sort((a, b) => {
    const gap = (windows[a] ?? 0) - (windows[b] ?? 0)
    return gap !== 0 ? gap : a < b ? -1 : a > b ? 1 : 0
  })
  return { Simple: order[0], Standard: order[Math.floor((order.length - 1) / 2)], Complex: order[order.length - 1] }
}

/** Change a level's model, or with null go back to Keeplane's pick (a Given or a clean-up). */
export async function setLevel(api: APIRequestContext, level: 'simple' | 'standard' | 'complex', modelId: string | null) {
  const response = await change(api, 'POST', `/api/levels/${level}`, { model_id: modelId })
  expect(response.status(), `setting the ${level} level through the API`).toBe(200)
}

/** Send a persona's work to a model, or with null remove its rule (a Given or a clean-up). */
export async function setRule(api: APIRequestContext, persona: 'architect' | 'developer' | 'frontend', modelId: string | null) {
  const response = await change(api, 'POST', `/api/persona-rules/${persona}`, { model_id: modelId })
  expect(response.status(), `setting the ${persona} rule through the API`).toBe(200)
}

/** Ask a model a question through Keeplane's own Ask route (it goes to the model through the gateway). */
export async function askModel(api: APIRequestContext, model: string) {
  const response = await change(api, 'POST', '/api/ask', { model, prompt: 'Say hello' })
  return { status: response.status(), body: await response.json().catch(() => ({})) as { answer?: string; error?: string } }
}

/** Put every level back on Keeplane's pick and remove every persona rule. Returns what did not go back. */
export async function clearRouting(api: APIRequestContext): Promise<string[]> {
  const failures: string[] = []
  try {
    const before = await routing(api)
    for (const level of before.levels.filter(item => item.changed_by_admin)) {
      const response = await change(api, 'POST', `/api/levels/${level.level}`, { model_id: null })
      if (response.status() !== 200) failures.push(`${level.level} level reset returned ${response.status()}`)
    }
    for (const rule of before.rules) {
      const response = await change(api, 'POST', `/api/persona-rules/${rule.persona}`, { model_id: null })
      if (response.status() !== 200) failures.push(`${rule.persona} rule removal returned ${response.status()}`)
    }
    const after = await routing(api)
    if (after.levels.some(item => item.changed_by_admin)) failures.push('a level is still changed by an admin')
    if (after.rules.length) failures.push('a persona rule is still there')
  } catch {
    failures.push('the levels and persona rules could not be put back')
  }
  return failures
}

// The gateway's own management route, called from the app's container as the
// model-setup live test does. Only the status and the listing's IDs come back.
const GATEWAY_CALL = `
import json, os, pathlib, sys, urllib.error, urllib.request
method, path, payload = sys.argv[1:]
data = None if payload == '-' else payload.encode()
request = urllib.request.Request(os.environ['GATEWAY_URL'] + path, data=data, method=method)
key = pathlib.Path(os.environ['GATEWAY_ADMIN_KEY_FILE']).read_text().strip()
request.add_header('Authorization', 'Bearer ' + key)
if data is not None:
    request.add_header('Content-Type', 'application/json')
try:
    with urllib.request.urlopen(request, timeout=10) as response:
        status, raw = response.status, response.read()
except urllib.error.HTTPError as error:
    status, raw = error.code, error.read()
try:
    body = json.loads(raw)
except ValueError:
    body = {}
ids = [item.get('id') for item in body.get('resources', [])] if isinstance(body, dict) else []
print(json.dumps({'status': status, 'ids': ids}))
`

const RESOURCES = '/api/config/resources/llm.model'

async function gatewayCall(method: string, path: string, body?: object) {
  const out = await compose(['exec', '-T', 'app', 'python', '-c', GATEWAY_CALL, method, path, body === undefined ? '-' : JSON.stringify(body)], undefined, 60_000)
  return JSON.parse(out.trim().split('\n').pop() ?? '{}') as { status: number; ids: string[] }
}

/** Put a model straight into the gateway, outside Keeplane, the way an operator would. */
export async function putOutsideModel(name: string, upstream: string) {
  const definition = {
    id: name, name, provider: { custom: { formats: [{ type: 'completions' }] } },
    params: { model: upstream, baseUrl: RUNNER_ADDRESS + '/v1' },
  }
  const result = await gatewayCall('PUT', RESOURCES, { resources: [{ value: definition }] })
  expect(result.status, `putting ${name} into the gateway outside Keeplane`).toBe(200)
}

/** Whether the gateway itself holds a model of this name. */
export async function gatewayHolds(name: string) {
  const result = await gatewayCall('GET', RESOURCES)
  expect(result.status, 'reading the gateway models').toBe(200)
  return result.ids.includes(name)
}

/** Wait until Models and routing lists a model, as the admin API reads it. */
export async function waitListed(api: APIRequestContext, name: string) {
  await expect.poll(async () => (await findModel(api, name)) !== undefined, { timeout: 30_000, message: `${name} is listed` }).toBe(true)
}

/** Remove a model added outside Keeplane: its setup if it has one, then the gateway's own copy. */
export async function removeOutside(api: APIRequestContext, name: string): Promise<string[]> {
  const failures: string[] = []
  try {
    if ((await findModel(api, name))?.approved) {
      const removed = await change(api, 'DELETE', `/api/models/${name}/setup`)
      if (removed.status() !== 200) failures.push(`${name} setup removal returned ${removed.status()}`)
    }
    const deleted = await gatewayCall('DELETE', `${RESOURCES}/${name}`)
    if (![200, 204, 404].includes(deleted.status)) failures.push(`${name} gateway removal returned ${deleted.status}`)
    // The gateway takes a moment to drop it from its own list and from Keeplane's.
    for (let tries = 0; tries < 15; tries += 1) {
      if (!(await gatewayHolds(name)) && !(await findModel(api, name))) break
      await new Promise(resolve => setTimeout(resolve, 2000))
    }
    if (await gatewayHolds(name)) failures.push(`${name} is still in the gateway`)
    if (await findModel(api, name)) failures.push(`${name} is still listed`)
  } catch {
    failures.push(`${name} could not be removed from the gateway`)
  }
  return failures
}

/**
 * End a test of routing: put every level and rule back first (a model that
 * routing uses can't be removed), remove the models added outside Keeplane,
 * then the rest as `finish` does. A failed restore fails a test that passed;
 * after a failure it is only logged, so the first error stays the one reported.
 */
export async function finishRouting(
  api: APIRequestContext,
  options: { models?: string[]; outside?: string[]; mode?: boolean | null; passed: boolean; more?: string[] },
) {
  const more = [...(options.more ?? []), ...await clearRouting(api)]
  for (const name of options.outside ?? []) more.push(...await removeOutside(api, name))
  await finish(api, options.models ?? [], options.mode ?? null, options.passed, more)
}

/** Pause the preview's gateway container, and only that: a fault. */
export async function pauseGateway() {
  await compose(['pause', 'gateway'])
}

/** Let the gateway container run again. */
export async function unpauseGateway() {
  await compose(['unpause', 'gateway'])
}

/** Whether Models and routing's own list answers 200 now. */
export async function modelsAnswer(api: APIRequestContext) {
  try {
    return (await api.get('/api/models', { timeout: 30_000 })).status() === 200
  } catch {
    return false
  }
}

/** Put the gateway back and wait until the list answers. Returns whether it does. */
export async function gatewayBack(api: APIRequestContext) {
  await unpauseGateway().catch(() => undefined)
  for (let tries = 0; tries < 30; tries += 1) {
    if (await modelsAnswer(api)) return true
    await new Promise(resolve => setTimeout(resolve, 2000))
  }
  return false
}

/** The row of a level in the Complexity table. */
export function levelRow(page: Page, level: LevelName) {
  return page.getByRole('region', { name: 'Complexity levels table' })
    .getByRole('row').filter({ has: page.getByRole('cell', { name: level, exact: true }) })
}

/** The row of a model that is not set up: its first cell also says it was added outside Keeplane. */
export function outsideRow(page: Page, id: string) {
  return page.getByRole('region', { name: 'Models table' }).getByRole('row').filter({ hasText: id })
}

/** The row of a persona rule in the Persona rules table. */
export function ruleRow(page: Page, persona: string) {
  return page.getByRole('region', { name: 'Persona rules table' })
    .getByRole('row').filter({ has: page.getByRole('cell', { name: `Persona is ${persona}`, exact: true }) })
}
