import { expect, test } from '@playwright/test'
import { adminApi, change, signInAtScreen } from './support/keeplane'
import { classMode, dataClasses } from './support/classes-audit'

// EE-25 (E2E-25), Spec 005 ST18: "Off by default" and "Starter classes". Data
// classes are off at the start (the order rule: no earlier test leaves them
// on). The admin turns them on at the Data classes screen and the three starter
// classes are listed; nothing else is answered by the test. The test turns them
// off again at the screen and checks that they are off. The starter classes
// stay in storage when data classes are turned off, which is the product's own
// behaviour, so they remain after this test.

test('EE-25: data classes are off at the start; turning them on lists Public, Internal and Confidential', async ({ page }) => {
  const admin = await adminApi()
  let turnedOn = false
  try {
    expect(await classMode(admin), 'data classes are off before this test (see the order rule in tests/e2e/user-story-cases.md)').toBe(false)
    await signInAtScreen(page)

    // Off by default: no class table, no Add class, and no model or project asks for a class.
    await page.goto('/app/data-classes')
    await expect(page.getByRole('heading', { name: 'Data classes', exact: true })).toBeVisible()
    const useClasses = page.getByRole('switch', { name: 'Use data classes' })
    await expect(useClasses).toBeEnabled() // the listing has loaded
    await expect(useClasses).not.toBeChecked()
    await expect(page.getByRole('region', { name: 'Data classes table' })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Add class' })).toHaveCount(0)
    await page.goto('/app/models')
    await expect(page.getByRole('heading', { name: 'Models and routing' })).toBeVisible()
    await expect(page.getByRole('region', { name: 'Models table' })).toBeVisible()
    await page.waitForLoadState('networkidle')
    await expect(page.getByRole('columnheader', { name: 'Approved for' })).toHaveCount(0)
    await page.goto('/app/projects')
    await expect(page.getByRole('heading', { name: 'Projects', exact: true })).toBeVisible()
    await expect(page.getByText('Loading projects…')).toHaveCount(0)
    await page.waitForLoadState('networkidle')
    await expect(page.getByRole('columnheader', { name: 'Actions' })).toHaveCount(0)
    await expect(page.getByRole('columnheader', { name: 'Data class' })).toHaveCount(0)

    // When the admin turns them on.
    await page.goto('/app/data-classes')
    await expect(useClasses).toBeEnabled()
    await expect(useClasses).not.toBeChecked()
    await useClasses.click()
    turnedOn = true
    await expect(page.getByRole('status')).toHaveText('Data classes turned on.')
    await expect(useClasses).toBeChecked()

    // Then Public, Internal and Confidential are listed, in that order, first.
    const table = page.getByRole('region', { name: 'Data classes table' })
    await expect(table).toBeVisible()
    const names = table.getByRole('row').getByRole('cell').filter({ hasText: /^(Public|Internal|Confidential)$/ })
    await expect(names).toHaveText(['Public', 'Internal', 'Confidential'])
    await expect(page.getByRole('button', { name: 'Add class' })).toBeVisible()
    expect((await dataClasses(admin)).slice(0, 3).map(item => item.name)).toEqual(['Public', 'Internal', 'Confidential'])
    // Now a model and a project do ask for a class.
    await page.goto('/app/models')
    await expect(page.getByRole('columnheader', { name: 'Approved for' })).toBeVisible()
    await page.goto('/app/projects')
    await expect(page.getByRole('columnheader', { name: 'Data class' })).toBeVisible()

    // Put it back at the screen.
    await page.goto('/app/data-classes')
    await expect(useClasses).toBeEnabled()
    await expect(useClasses).toBeChecked()
    await useClasses.click()
    await expect(page.getByRole('status')).toHaveText('Data classes turned off.')
    await expect(page.getByRole('region', { name: 'Data classes table' })).toHaveCount(0)
    turnedOn = false
    expect(await classMode(admin), 'data classes are off again').toBe(false)
  } finally {
    const failures: string[] = []
    if (turnedOn) {
      const response = await change(admin, 'PUT', '/api/data-classes/mode', { enabled: false })
      if (response.status() !== 200) failures.push('turning data classes off returned ' + response.status())
    }
    if (await classMode(admin)) failures.push('data classes are still on')
    await admin.dispose()
    expect(failures, 'restore').toEqual([])
  }
})
