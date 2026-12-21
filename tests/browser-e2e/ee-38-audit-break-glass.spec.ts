import { expect, test } from '@playwright/test'
import { adminApi, base, change, firstAdminPassword, signInAtScreen } from './support/keeplane'
import { auditCount, auditRecords, expectAuditOptionsOff, openAudit } from './support/classes-audit'

// EE-38 (E2E-38), Spec 006 ST21: "Break-glass sign-ins". Every optional kind is
// off (the Given), so the only thing that can add a record is the always-on
// kind. The first admin is the install's break-glass admin. At the sign-in page
// a wrong password adds no record; a right one adds exactly one, and the Audit
// screen's Break-glass sign-ins list shows it: the admin, "Break-glass admin
// signed in." and when. The screen offers no switch to turn the kind off, and
// the API refuses one. Audit records cannot be removed, so the sign-in records
// this test makes stay (the cases file says so).

test('EE-38: every break-glass sign-in is recorded and the screen has no switch to turn that off', async ({ browser, page }) => {
  const admin = await adminApi()
  const started = Date.now()
  try {
    await expectAuditOptionsOff(admin)
    await signInAtScreen(page)
    await openAudit(page, 'Break-glass sign-ins', '')
    await expect(page.getByText(/^Showing 1–\d+ of \d+ records$/)).toBeVisible()
    const first = await auditCount(page)
    expect(first, 'the sign-in just made is recorded').toBeGreaterThanOrEqual(1)

    // A second person signs in at the real sign-in page: first a wrong password, then the right one.
    const other = await (await browser.newContext({ baseURL: base })).newPage()
    await other.goto('/app/')
    await other.getByLabel('Username').fill('first-admin')
    await other.getByLabel('Password').fill('not-the-password-' + started)
    await other.getByRole('button', { name: 'Sign in' }).click()
    await expect(other.getByText('The username or password is wrong.')).toBeVisible()
    await page.reload()
    await page.getByLabel('Show', { exact: true }).selectOption({ label: 'Break-glass sign-ins' })
    await expect(page.getByText(`of ${first} records`)).toBeVisible()
    expect((await auditRecords(admin, 'break_glass_sign_ins', '')).total, 'a wrong password adds no record').toBe(first)

    await other.getByLabel('Password').fill(firstAdminPassword())
    await other.getByRole('button', { name: 'Sign in' }).click()
    await expect(other.getByRole('heading', { name: 'Users' })).toBeVisible()
    await other.context().close()

    // Then: the list shows one more, newest first, with who and what and when.
    await page.reload()
    await page.getByLabel('Show', { exact: true }).selectOption({ label: 'Break-glass sign-ins' })
    await expect(page.getByText(`of ${first + 1} records`)).toBeVisible()
    const newest = page.getByRole('region', { name: 'Audit records table' }).locator('tbody').getByRole('row').first()
    await expect(newest.getByRole('cell').nth(1)).toHaveText('first-admin')
    await expect(newest.getByRole('cell').nth(2)).toHaveText('Break-glass admin signed in.')
    expect((await newest.getByRole('cell').nth(0).textContent())?.trim(), 'a time is shown').toMatch(/\d/)
    const stored = (await auditRecords(admin, 'break_glass_sign_ins', '')).records[0]
    expect(stored.when).toMatch(/\+00:00$/)
    expect(Date.parse(stored.when)).toBeGreaterThanOrEqual(started - 2_000)
    // They also show under All records.
    await page.getByLabel('Show', { exact: true }).selectOption({ label: 'All records' })
    await expect(page.getByRole('row').filter({ hasText: 'Break-glass admin signed in.' }).first()).toBeVisible()

    // No switch: the screen's break-glass control is on and cannot be changed, and the API refuses one.
    const breakGlass = page.getByRole('switch', { name: 'Sign-ins with the break-glass admin' })
    await expect(breakGlass).toBeChecked()
    await expect(breakGlass).toBeDisabled()
    const refused = await change(admin, 'PUT', '/api/audit/options/break_glass_sign_ins', { enabled: false })
    expect(refused.status(), 'the API has no break-glass switch').toBe(400)
    expect((await auditRecords(admin, 'break_glass_sign_ins', '')).total, 'still recorded').toBe(first + 1)
    await expectAuditOptionsOff(admin)
  } finally {
    await admin.dispose()
  }
})
