import { chromium, expect, test } from '@playwright/test'
import { adminApi, base, signInAtScreen, suffix } from './support/keeplane'
import { HoldingProxy } from './support/holding-proxy'
import { addCloudModel, cloudProviderKey, modelRow, modelsTable, pageText } from './support/models'
import { askModel, finishRouting, gatewayBack, modelsAnswer, pauseGateway, unpauseGateway } from './support/routing'

// EE-22 (E2E-22), Spec 004 ST25: "Loading", "The gateway isn't answering" and
// "No gateway name". Both faults are real and nothing answers for Keeplane.
// Loading: a forwarding proxy holds Keeplane's own answer to the model list for
// 10 seconds, so the page really is waiting for it. The gateway not answering:
// the preview's gateway container, and only that one, is paused (not stopped,
// which would also cut the model enroller, whose network it shares), and
// unpaused after the checks. These tests pause a service, so they run one at a
// time in the order the cases file gives. Not covered: "Edit can't be used" on
// a row that was already listed (see the second test).

// Set while this spec has the gateway paused; the hook below puts it back even
// after a test timeout.
let pausedHere = false
test.afterAll(async () => {
  if (pausedHere) await unpauseGateway().catch(() => undefined)
})

const NAMES = /agentgateway|agent gateway|litellm|portkey|envoy|kong/i

test('EE-22: while the models are loading, each table shows Loading models… in place of its rows', async () => {
  const admin = await adminApi()
  const name = `ee22-${suffix()}-load`
  const proxy = await HoldingProxy.start(base, ({ method, path }) => method === 'GET' && path === '/api/models', 10_000)
  const browser = await chromium.launch({ proxy: { server: `http://127.0.0.1:${proxy.port}`, bypass: '<-loopback>' } })
  let passed = false
  try {
    // Given: a model is set up, so a loaded table would show a row.
    await addCloudModel(admin, name, { key_choice: 'shared', shared_key: cloudProviderKey(), approved_classes: [] })
    const page = await (await browser.newContext({ baseURL: base })).newPage()
    await signInAtScreen(page)

    // When: an admin opens Models and routing and Keeplane's answer to the model list is still on its way.
    await page.goto('/app/models')
    await expect(page.getByRole('heading', { name: 'Models and routing' })).toBeVisible()

    // Then: each table shows "Loading models…" in place of its rows.
    const regions = ['Models table', 'Complexity levels table', 'Persona rules table']
    for (const region of regions) {
      await expect(page.getByRole('region', { name: region }).getByText('Loading models…', { exact: true })).toBeVisible()
    }
    await expect(modelsTable(page).getByRole('cell', { name, exact: true })).toHaveCount(0)

    // And when the answer arrives the rows take its place.
    await expect(modelRow(page, name)).toBeVisible({ timeout: 30_000 })
    for (const region of regions) {
      await expect(page.getByRole('region', { name: region }).getByText('Loading models…', { exact: true })).toHaveCount(0)
    }
    expect(proxy.held, 'the model list answer was held').toBeGreaterThanOrEqual(1)
    passed = true
  } finally {
    try {
      await browser.close()
      await proxy.stop()
    } finally {
      await finishRouting(admin, { models: [name], passed })
    }
  }
})

test("EE-22: when the gateway isn't answering a notice says so, Add model can't be used, and Try again checks again", async ({ page }) => {
  test.setTimeout(240_000)
  const admin = await adminApi()
  const name = `ee22-${suffix()}-down`
  let paused = false
  let passed = false
  try {
    // Given: a model is set up, the gateway answers, and the page lists the model with Edit and Add model usable.
    await addCloudModel(admin, name, { key_choice: 'shared', shared_key: cloudProviderKey(), approved_classes: [] })
    await signInAtScreen(page)
    await page.goto('/app/models')
    await expect(modelRow(page, name)).toBeVisible()
    await expect(modelRow(page, name).getByRole('button', { name: 'Edit', exact: true })).toBeEnabled()
    await expect(page.getByRole('button', { name: 'Add model', exact: true })).toBeEnabled()

    // The fault: the gateway container is paused, and Keeplane's own model list stops answering 200.
    paused = true
    pausedHere = true
    await pauseGateway()
    expect(await modelsAnswer(admin), 'the model list answers while the gateway is paused').toBe(false)

    // When: an admin opens Models and routing.
    await page.goto('/app/models')

    // Then: a notice at the top says the gateway isn't answering, and Add model and Edit can't be used.
    const notice = page.getByRole('alert').filter({ hasText: "The model gateway isn't answering." })
    await expect(notice).toBeVisible({ timeout: 60_000 })
    await expect(notice).toContainText("The model gateway isn't answering.")
    await expect(notice).toContainText("Developers' tasks can't reach any model, and models can't be added or changed, until it answers again.")
    await expect(page.getByRole('button', { name: 'Add model', exact: true })).toBeDisabled()
    await expect(modelsTable(page).getByRole('button', { name: 'Edit', exact: true })).toHaveCount(0)
    // And the page names no gateway product (a fixed list of names; see the cases file).
    expect(NAMES.test(await pageText(page)), 'a gateway name is on the page while the gateway is down').toBe(false)

    // And: Try again asks Keeplane again, and while the gateway is still down the notice stays.
    const asked = page.waitForResponse(response => response.request().method() === 'GET' && new URL(response.url()).pathname === '/api/models', { timeout: 60_000 })
    await notice.getByRole('button', { name: 'Try again', exact: true }).click()
    expect((await asked).status(), "Keeplane's answer to the second check").toBe(503)
    await expect(notice).toBeVisible()
    await expect(page.getByRole('button', { name: 'Add model', exact: true })).toBeDisabled()

    // The gateway is put back, and Try again then clears the notice and lists the model.
    expect(await gatewayBack(admin), 'the gateway answers again').toBe(true)
    paused = false
    pausedHere = false
    await notice.getByRole('button', { name: 'Try again', exact: true }).click()
    await expect(page.getByRole('alert').filter({ hasText: "The model gateway isn't answering." })).toHaveCount(0, { timeout: 60_000 })
    await expect(modelRow(page, name)).toBeVisible()
    await expect(modelRow(page, name).getByRole('button', { name: 'Edit', exact: true })).toBeEnabled()
    await expect(page.getByRole('button', { name: 'Add model', exact: true })).toBeEnabled()
    expect(NAMES.test(await pageText(page)), 'a gateway name is on the page while the gateway is up').toBe(false)
    expect(await askModel(admin, name), 'the model answers through the gateway again').toMatchObject({ status: 200, body: { answer: 'mock cloud answer' } })
    passed = true
  } finally {
    const more: string[] = []
    if (paused) {
      try {
        await unpauseGateway()
      } catch {
        more.push('the gateway could not be unpaused')
      }
      if (!(await gatewayBack(admin))) more.push('the gateway was not put back')
      pausedHere = false
    }
    await finishRouting(admin, { models: [name], passed, more })
  }
})
