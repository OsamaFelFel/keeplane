import { expect, test } from '@playwright/test'
import { adminApi, signInAtScreen, suffix } from './support/keeplane'
import {
  destinationLabeled, destinationRow, destinationsTable, listDestinations, loaded, removeDestinationLabeled,
} from './support/removal'

// AR-02, Web access: Approve destination and Remove. Not one of the 39 user
// stories (see "Removal at the screen" in tests/e2e/user-story-cases.md). The
// destination is only listed: nothing opens a page on it.

test('AR-02: an admin approves a destination and removes it with Remove, and web access turns off', async ({ page }) => {
  const admin = await adminApi()
  const host = `ar02-${suffix()}.example.com`
  let passed = false
  try {
    // Given: no destination is approved, so web access is off.
    expect(await listDestinations(admin), 'no destination is approved before this test').toEqual([])
    await signInAtScreen(page)
    await page.goto('/app/web-access')
    await loaded(destinationsTable(page), 'Loading destinations')
    await expect(destinationsTable(page)).toContainText('No destinations approved. Web access is off.')

    // When: the admin approves a destination at the screen.
    await page.getByLabel('Host', { exact: true }).fill(host)
    await page.getByRole('button', { name: 'Approve destination', exact: true }).click()
    await expect(page.getByRole('status')).toHaveText(`Approved ${host}.`)
    const row = destinationRow(page, host)
    await expect(row.getByRole('cell').nth(1)).toHaveText('No')
    await expect(row.getByRole('cell').nth(2)).toHaveText('first-admin')
    expect(await destinationLabeled(admin, host), 'Keeplane holds the destination').toBeDefined()

    // When: the admin chooses Remove and confirms.
    await row.getByRole('button', { name: `Remove ${host}`, exact: true }).click()
    const confirm = page.getByRole('dialog', { name: `Remove ${host}?` })
    await expect(confirm).toContainText('Coding turns stop opening pages on this destination. It is the last one, so web access turns off.')
    await confirm.getByRole('button', { name: 'Remove destination', exact: true }).click()

    // Then: the screen says it is removed, and after a reload the list is empty again.
    await expect(page.getByRole('status')).toHaveText(`Removed ${host}.`)
    await expect(confirm).toBeHidden()
    await expect(row).toHaveCount(0)
    await page.reload()
    await loaded(destinationsTable(page), 'Loading destinations')
    await expect(destinationRow(page, host)).toHaveCount(0)
    await expect(destinationsTable(page)).toContainText('No destinations approved. Web access is off.')
    expect(await listDestinations(admin), 'no destination is approved after this test').toEqual([])
    passed = true
  } finally {
    const failures: string[] = []
    await removeDestinationLabeled(admin, host, failures)
    await admin.dispose()
    if (passed) expect(failures, 'restore').toEqual([])
    else if (failures.length) console.error('Also not put back: ' + failures.join('; '))
  }
})

// CONTROL (removed before the final head): Remove is chosen and not confirmed, then the notice of a
// removal is expected. It must fail, which shows the assertions can fail.
test('AR-02: control, Remove chosen and not confirmed (fails by design)', async ({ page }) => {
  const admin = await adminApi()
  const host = `ar02c-${suffix()}.example.com`
  try {
    expect(await listDestinations(admin), 'no destination is approved before this test').toEqual([])
    await signInAtScreen(page)
    await page.goto('/app/web-access')
    await loaded(destinationsTable(page), 'Loading destinations')
    await page.getByLabel('Host', { exact: true }).fill(host)
    await page.getByRole('button', { name: 'Approve destination', exact: true }).click()
    await expect(page.getByRole('status')).toHaveText(`Approved ${host}.`)
    await destinationRow(page, host).getByRole('button', { name: `Remove ${host}`, exact: true }).click()
    await expect(page.getByRole('dialog', { name: `Remove ${host}?` })).toBeVisible()
    await expect(page.getByRole('status')).toHaveText(`Removed ${host}.`)
  } finally {
    const failures: string[] = []
    await removeDestinationLabeled(admin, host, failures)
    await admin.dispose()
    if (failures.length) console.error('Also not put back: ' + failures.join('; '))
  }
})
