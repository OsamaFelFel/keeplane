import { expect, test } from '@playwright/test'
import { adminApi, readJson, signInAtScreen, suffix } from './support/keeplane'
import { StandInRunner } from './support/runner'
import { addModel, classMode, classNamed, removeClassNamed, removeModelSetup, restoreClassMode, setClassMode } from './support/classes-audit'

// EE-26 (E2E-26), Spec 005 ST18: "Add a class". Data classes are on and one
// model is set up (through the admin API, from a stand-in runner). At the Data
// classes screen the admin presses Add class, enters a name, picks the model and
// adds it. The class is listed with that model, and (confirmed through the API)
// the model is approved for the class. Everything is put back and checked.

test('EE-26: an admin adds a data class with an approved model and Data classes shows it', async ({ page }) => {
  const admin = await adminApi()
  const tag = suffix()
  const model = `ee26-${tag}-m`
  const className = `Ee26 ${tag}`
  const originalMode = await classMode(admin)
  const runner = await StandInRunner.start()
  let modelAdded = false
  try {
    expect(originalMode, 'data classes are off before this test (see the order rule in tests/e2e/user-story-cases.md)').toBe(false)
    await setClassMode(admin, true)
    await addModel(admin, runner, model)
    modelAdded = true
    await signInAtScreen(page)
    await page.goto('/app/data-classes')

    // When: Add class, a name, the model, Add class.
    await page.getByRole('button', { name: 'Add class' }).click()
    const dialog = page.getByRole('dialog', { name: 'Add class' })
    await dialog.getByLabel('Name', { exact: true }).fill(className)
    await dialog.getByRole('checkbox', { name: model, exact: true }).check()
    await dialog.getByRole('button', { name: 'Add class', exact: true }).click()

    // Then: the class is listed with that model and no project.
    await expect(page.getByRole('status')).toHaveText(`Added ${className}.`)
    await expect(page.getByRole('dialog')).toHaveCount(0)
    const row = page.getByRole('region', { name: 'Data classes table' }).getByRole('row')
      .filter({ has: page.getByRole('cell', { name: className, exact: true }) })
    await expect(row.getByRole('cell').nth(1)).toHaveText(model)
    await expect(row.getByRole('cell').nth(2)).toHaveText('0')
    await page.reload()
    await expect(row.getByRole('cell').nth(1)).toHaveText(model)

    // Confirmed through the API: the class has the model and the model has the class.
    expect((await classNamed(admin, className))?.approved_model_ids).toEqual([model])
    const listed = (await readJson(admin, '/api/models')).models as { id: string; approved_classes: string[] }[]
    expect(listed.find(item => item.id === model)?.approved_classes).toEqual([className])
  } finally {
    const failures: string[] = []
    await removeClassNamed(admin, className, failures)
    if (modelAdded) await removeModelSetup(admin, model, failures)
    await runner.stop()
    await restoreClassMode(admin, originalMode, failures)
    await admin.dispose()
    expect(failures, 'restore').toEqual([])
  }
})
