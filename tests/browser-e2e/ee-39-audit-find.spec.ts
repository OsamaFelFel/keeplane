import { expect, test } from '@playwright/test'
import { adminApi, change, signInAtScreen, suffix } from './support/keeplane'
import {
  addClass, classMode, classNamed, expectAuditOptionsOff, removeClassNamed, restoreOffState, setAuditOption, setClassMode,
} from './support/classes-audit'

// EE-39 (E2E-39), Spec 006 ST22: "Find records". Settings changes are recorded
// (the Given) and a data class is added, renamed 26 times and removed, which
// makes 28 settings records with this test's tag: more than one page of 25. At
// the Audit screen the admin pages through them, searches, and picks a kind
// under Show; only the matching records are listed. Audit records cannot be
// removed, so these 28 stay (the cases file says so).

const RENAMES = 26

test('EE-39: an admin pages through, searches and filters the Audit records', async ({ page }) => {
  const admin = await adminApi()
  const tag = suffix()
  const nameAt = (index: number) => `ee39-${tag}-n${String(index).padStart(2, '0')}`
  const originalMode = await classMode(admin)
  let classId: string | null = null
  let last = nameAt(0)
  try {
    await expectAuditOptionsOff(admin)
    expect(originalMode, 'data classes are off before this test (see the order rule in tests/e2e/user-story-cases.md)').toBe(false)
    await setClassMode(admin, true)
    await setAuditOption(admin, 'settings', true)
    classId = await addClass(admin, nameAt(0))
    for (let index = 1; index <= RENAMES; index += 1) {
      const renamed = await change(admin, 'PUT', `/api/data-classes/${classId}`, { name: nameAt(index), approved_model_ids: [] })
      expect(renamed.status(), `rename ${index}`).toBe(200)
      last = nameAt(index)
    }
    const removed = await change(admin, 'DELETE', `/api/data-classes/${classId}`)
    expect(removed.status()).toBe(200)
    classId = null
    expect(await classNamed(admin, last)).toBeUndefined()

    await signInAtScreen(page)
    await page.goto('/app/audit')
    const table = page.getByRole('region', { name: 'Audit records table' })
    const rows = table.locator('tbody').getByRole('row')

    // When: search for the tag. 28 records do not fit on one page.
    await page.getByLabel('Search records').fill(tag)
    await expect(page.getByText('Showing 1–25 of 28 records')).toBeVisible()
    await expect(rows).toHaveCount(25)
    await expect(rows.first()).toContainText('Removed data class')
    await expect(page.getByRole('button', { name: 'Previous' })).toBeDisabled()
    await expect(page.getByRole('button', { name: 'Next' })).toBeEnabled()
    await page.getByRole('button', { name: 'Next' }).click()
    await expect(page.getByText('Showing 26–28 of 28 records')).toBeVisible()
    await expect(rows).toHaveCount(3)
    await expect(rows.last()).toContainText(`Added data class ${nameAt(0)}`)
    await expect(page.getByRole('button', { name: 'Next' })).toBeDisabled()
    await page.getByRole('button', { name: 'Previous' }).click()
    await expect(page.getByText('Showing 1–25 of 28 records')).toBeVisible()

    // A narrower search lists only what matches: this class's second rename.
    await page.getByLabel('Search records').fill(nameAt(2))
    await expect(page.getByText(/^Showing 1–\d+ of \d+ records$/)).toBeVisible()
    await expect(page.getByText('Showing 1–2 of 2 records')).toBeVisible() // renamed to n02, and renamed from n02
    await expect(rows).toHaveCount(2)
    for (const row of await rows.all()) await expect(row).toContainText(nameAt(2))

    // Show a kind: Settings changes keeps them, Model answers and Held-back requests have none, Break-glass has none with this tag.
    await page.getByLabel('Search records').fill(tag)
    await expect(page.getByText('Showing 1–25 of 28 records')).toBeVisible()
    const show = page.getByLabel('Show', { exact: true })
    await show.selectOption({ label: 'Settings changes' })
    await expect(page.getByText('Showing 1–25 of 28 records')).toBeVisible()
    const kinds: Record<string, string> = { 'Model answers': 'model_answers', 'Held-back requests': 'held_requests', 'Break-glass sign-ins': 'break_glass_sign_ins' }
    for (const [kind, value] of Object.entries(kinds)) {
      await Promise.all([
        page.waitForResponse(response => response.url().includes('/api/audit/records') && response.url().includes(`kind=${value}`)),
        show.selectOption({ label: kind }),
      ])
      await expect(page.getByText('No records found.')).toBeVisible()
      await expect(page.getByText('Showing 0–0 of 0 records')).toBeVisible()
    }
    // Without a search, Break-glass sign-ins lists only those records, whatever else was recorded.
    await page.getByLabel('Search records').fill('')
    await expect(page.getByText(/^Showing 1–\d+ of \d+ records$/)).toBeVisible()
    for (const row of await rows.all()) await expect(row).toContainText('Break-glass admin signed in.')
    // A search that matches nothing lists nothing.
    await page.getByLabel('Search records').fill('no-such-record-' + tag)
    await expect(page.getByText('No records found.')).toBeVisible()
  } finally {
    const failures: string[] = []
    if (classId) await removeClassNamed(admin, last, failures)
    await restoreOffState(admin, failures, originalMode)
    await admin.dispose()
    expect(failures, 'restore').toEqual([])
  }
})
