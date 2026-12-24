import { chromium, expect, test, type Locator, type Page, type Route } from '@playwright/test'
import { adminApi, base, removeUsers, signInAtScreen, suffix, usersMatching } from './support/keeplane'
import { HoldingProxy } from './support/holding-proxy'

// EE-01 (E2E-01), Spec 003 ST8: "No answer", "Check finds the user",
// "Check doesn't find the user", "Sent twice". The fault is real and nothing
// answers for Keeplane. Case A: Keeplane's answer is held back past 10 seconds
// (a forwarding proxy), so the request was served but the dialog got nothing.
// Case B: the request is held in the browser and dropped, so the server never
// gets it. (Freezing the app does not do case A: the browser's give-up at 10
// seconds resets the connection, and the frozen app never serves the request.)

const password = 'ee01-disposable-password-1'

async function fillCreateUser(page: Page, username: string) {
  await page.getByRole('button', { name: 'Create user' }).click()
  const dialog = page.getByRole('dialog', { name: 'Create user' })
  await expect(dialog.getByRole('radio', { name: 'Developer' })).toBeChecked()
  await dialog.getByLabel('Username', { exact: true }).fill(username)
  await dialog.getByLabel('Password', { exact: true }).fill(password)
  return dialog
}

// The canvas words (Users-create-no-answer): the title names the user, and the
// body says Keeplane didn't answer in time.
async function expectNoAnswer(dialog: Locator, username: string) {
  await expect(dialog.getByText(`It isn't clear whether ${username} was created`, { exact: true })).toBeVisible({ timeout: 30_000 })
  await expect(dialog.getByText("Keeplane didn't answer in time. Check to find out.", { exact: true })).toBeVisible()
  await expect(dialog.getByRole('button', { name: 'Check' })).toBeVisible()
  await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeVisible()
}

async function usersShows(page: Page, username: string) {
  await page.getByLabel('Search users').fill(username)
  await expect(page.getByRole('row', { name: new RegExp(username) })).toBeVisible()
  await expect(page.getByRole('row')).toHaveCount(2)
}

test('EE-01: case A, no answer for over 10 seconds but the request was served; Check finds the user and it exists once', async () => {
  const admin = await adminApi()
  const username = 'ee01a-' + suffix()
  // The browser goes through a proxy that holds Keeplane's answer to the create
  // request for 13 seconds. Keeplane serves the request at once; the answer
  // reaches the browser only after the dialog gave up at 10 seconds.
  const proxy = await HoldingProxy.start(base, ({ method, path }) => method === 'POST' && path === '/api/users', 13_000)
  const browser = await chromium.launch({ proxy: { server: `http://127.0.0.1:${proxy.port}`, bypass: '<-loopback>' } })
  try {
    const page = await (await browser.newContext({ baseURL: base })).newPage()
    await signInAtScreen(page)
    const dialog = await fillCreateUser(page, username)
    const pressed = Date.now()
    await dialog.getByRole('button', { name: 'Create user' }).click()

    await expectNoAnswer(dialog, username)
    expect(Date.now() - pressed, 'the dialog waited for the 10 second limit').toBeGreaterThanOrEqual(9_500)
    expect(proxy.held, 'the create answer was held').toBe(1)
    expect(await usersMatching(admin, username), 'the request was served although the dialog got no answer').toHaveLength(1)

    await dialog.getByRole('button', { name: 'Check' }).click()
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await usersShows(page, username)
    expect(await usersMatching(admin, username), 'the user exists once').toHaveLength(1)
  } finally {
    await browser.close()
    await proxy.stop()
    await removeUsers(admin, username)
    await admin.dispose()
  }
})

test('EE-01: case B, the request is held and dropped; Check does not find the user and sending again creates one', async ({ page }) => {
  const admin = await adminApi()
  const username = 'ee01b-' + suffix()
  const operations: string[] = []
  let held: Route | undefined
  try {
    await signInAtScreen(page)
    await page.route(url => url.pathname === '/api/users', async (route: Route) => {
      if (route.request().method() !== 'POST') return route.fallback()
      operations.push(route.request().postDataJSON().operation_id)
      if (operations.length === 1) { held = route; return } // held: it never reaches the server
      await route.continue()
    })
    const dialog = await fillCreateUser(page, username)
    await dialog.getByRole('button', { name: 'Create user' }).click()

    await expectNoAnswer(dialog, username)
    await held!.abort().catch(() => { /* the browser had already given up on it */ })
    expect(await usersMatching(admin, username), 'the server never got the request').toHaveLength(0)

    await dialog.getByRole('button', { name: 'Check' }).click()
    await expect(dialog.getByLabel('Username', { exact: true })).toHaveValue(username)
    // Compared here, so that a failure does not show the password.
    await expect.poll(async () => (await dialog.getByLabel('Password', { exact: true }).inputValue()) === password).toBe(true)
    await expect(dialog.getByRole('button', { name: 'Create user' })).toBeVisible()

    await dialog.getByRole('button', { name: 'Create user' }).click()
    await expect(page.getByRole('status')).toContainText(`Created ${username}.`)
    await usersShows(page, username)
    expect(operations, 'sent twice with one operation ID').toHaveLength(2)
    expect(operations[1]).toBe(operations[0])
    expect(await usersMatching(admin, username), 'the user exists once').toHaveLength(1)
  } finally {
    await removeUsers(admin, username)
    await admin.dispose()
  }
})
