import { expect, test, type Page, type Route } from '@playwright/test'
import { adminApi, removeUsers, signInAtScreen, suffix, usersMatching } from './support/keeplane'
import { pauseApp, resumeApp } from './support/compose'

// EE-01 (E2E-01), Spec 003 ST8: "No answer", "Check finds the user",
// "Check doesn't find the user", "Sent twice". The fault is real: in case A the
// app is frozen, so the request waits in its socket and is served on resume; in
// case B the request is held in the browser and dropped, so the server never
// gets it. Nothing answers for Keeplane.

const password = 'ee01-disposable-password-1'

async function fillCreateUser(page: Page, username: string) {
  await page.getByRole('button', { name: 'Create user' }).click()
  const dialog = page.getByRole('dialog', { name: 'Create user' })
  await expect(dialog.getByRole('radio', { name: 'Developer' })).toBeChecked()
  await dialog.getByLabel('Username', { exact: true }).fill(username)
  await dialog.getByLabel('Password', { exact: true }).fill(password)
  return dialog
}

async function usersShows(page: Page, username: string) {
  await page.getByLabel('Search users').fill(username)
  await expect(page.getByRole('row', { name: new RegExp(username) })).toBeVisible()
  await expect(page.getByRole('row')).toHaveCount(2)
}

test('EE-01: case A, the app is paused past 10 seconds; Check finds the user and it exists once', async ({ page }) => {
  const admin = await adminApi()
  const username = 'ee01a-' + suffix()
  let paused = false
  try {
    await signInAtScreen(page)
    // Freeze the app just before the create request leaves the browser, so the
    // request reaches the app's socket and waits there.
    await page.route(url => url.pathname === '/api/users', async (route: Route) => {
      if (route.request().method() !== 'POST') return route.fallback()
      await pauseApp()
      paused = true
      await route.continue()
    })
    const dialog = await fillCreateUser(page, username)
    const pressed = Date.now()
    await dialog.getByRole('button', { name: 'Create user' }).click()

    await expect(dialog.getByText(`It isn't clear whether ${username} was created`)).toBeVisible({ timeout: 30_000 })
    const waited = Date.now() - pressed
    expect(waited, 'the dialog waited for the 10 second limit').toBeGreaterThanOrEqual(9_500)
    await expect(dialog.getByRole('button', { name: 'Check' })).toBeVisible()
    await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeVisible()

    await resumeApp()
    paused = false
    // The request was in the socket before the app froze; it is served now.
    // Wait for that so Check does not race it. If the user never appears, the
    // frozen app did not serve a request the browser had given up on.
    await expect.poll(async () => (await usersMatching(admin, username)).length, {
      timeout: 60_000,
      message: 'the app did not serve the held create request after it resumed',
    }).toBe(1)

    await dialog.getByRole('button', { name: 'Check' }).click()
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await usersShows(page, username)
    expect(await usersMatching(admin, username), 'the user exists once').toHaveLength(1)
  } finally {
    if (paused) await resumeApp()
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

    await expect(dialog.getByText(`It isn't clear whether ${username} was created`)).toBeVisible({ timeout: 30_000 })
    await expect(dialog.getByRole('button', { name: 'Check' })).toBeVisible()
    await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeVisible()
    await held!.abort().catch(() => { /* the browser had already given up on it */ })
    expect(await usersMatching(admin, username), 'the server never got the request').toHaveLength(0)

    await dialog.getByRole('button', { name: 'Check' }).click()
    await expect(dialog.getByLabel('Username', { exact: true })).toHaveValue(username)
    await expect(dialog.getByLabel('Password', { exact: true })).toHaveValue(password)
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
