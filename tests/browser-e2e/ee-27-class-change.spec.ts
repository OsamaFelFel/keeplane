import { expect, test } from '@playwright/test'
import { adminApi, readJson, signInAtScreen, suffix } from './support/keeplane'
import { StandInRunner } from './support/runner'
import { addClass, addModel, classMode, classNamed, removeClassNamed, removeModelSetup, restoreClassMode, setClassMode } from './support/classes-audit'

// EE-27 (E2E-27), Spec 005 ST18: "Change a class". Data classes are on, two
// models are set up and a class is approved for the first (the Given, through
// the admin API). At the Data classes screen the admin presses Edit, renames the
// class, takes the first model off and puts the second on, and saves. Data
// classes shows the new name and models, and the models' own approvals follow.

test('EE-27: an admin renames a data class and changes its approved models', async ({ page }) => {
  const admin = await adminApi()
  const tag = suffix()
  const first = `ee27-${tag}-a`
  const second = `ee27-${tag}-b`
  const oldName = `Ee27 ${tag}`
  const newName = `Ee27 ${tag} renamed`
  const originalMode = await classMode(admin)
  const runner = await StandInRunner.start()
  const added: string[] = []
  try {
    expect(originalMode, 'data classes are off before this test (see the order rule in tests/e2e/user-story-cases.md)').toBe(false)
    await setClassMode(admin, true)
    for (const model of [first, second]) {
      await addModel(admin, runner, model)
      added.push(model)
    }
    await addClass(admin, oldName, [first])
    await signInAtScreen(page)
    await page.goto('/app/data-classes')
    const table = page.getByRole('region', { name: 'Data classes table' })
    const rowOf = (name: string) => table.getByRole('row').filter({ has: page.getByRole('cell', { name, exact: true }) })
    await expect(rowOf(oldName).getByRole('cell').nth(1)).toHaveText(first)

    // When: Edit, rename, change the approved models, Save.
    await rowOf(oldName).getByRole('button', { name: 'Edit' }).click()
    const dialog = page.getByRole('dialog', { name: `Edit ${oldName}` })
    const name = dialog.getByLabel('Name', { exact: true })
    await expect(name).toHaveValue(oldName)
    await expect(dialog.getByRole('checkbox', { name: first, exact: true })).toBeChecked()
    await name.fill(newName)
    await dialog.getByRole('checkbox', { name: first, exact: true }).uncheck()
    await dialog.getByRole('checkbox', { name: second, exact: true }).check()
    await dialog.getByRole('button', { name: 'Save', exact: true }).click()

    // Then: Data classes shows the change.
    await expect(page.getByRole('status')).toHaveText(`Saved ${newName}.`)
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await expect(rowOf(newName).getByRole('cell').nth(1)).toHaveText(second)
    await expect(table.getByRole('cell', { name: oldName, exact: true })).toHaveCount(0)
    await page.reload()
    await expect(rowOf(newName).getByRole('cell').nth(1)).toHaveText(second)

    // Confirmed through the API: the class has the new name and model, and each model's approval follows.
    expect(await classNamed(admin, oldName)).toBeUndefined()
    expect((await classNamed(admin, newName))?.approved_model_ids).toEqual([second])
    const listed = (await readJson(admin, '/api/models')).models as { id: string; approved_classes: string[] }[]
    expect(listed.find(item => item.id === first)?.approved_classes).toEqual([])
    expect(listed.find(item => item.id === second)?.approved_classes).toEqual([newName])
  } finally {
    const failures: string[] = []
    await removeClassNamed(admin, oldName, failures)
    await removeClassNamed(admin, newName, failures)
    for (const model of added) await removeModelSetup(admin, model, failures)
    await runner.stop()
    await restoreClassMode(admin, originalMode, failures)
    await admin.dispose()
    expect(failures, 'restore').toEqual([])
  }
})
