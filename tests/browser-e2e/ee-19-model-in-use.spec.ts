import { expect, test, type Page } from '@playwright/test'
import { adminApi, signInAtScreen, suffix } from './support/keeplane'
import { addCloudModel, cloudProviderKey, findModel, modelRow, modelsTable } from './support/models'
import { askModel, clearRouting, finishRouting, gatewayHolds, levelRow, routing, ruleRow, setLevel, setRule, setUpIds } from './support/routing'

// EE-19 (E2E-19), Spec 004 ST23: "A model in use". An admin chooses Remove
// model for a model that a persona rule or an admin-changed level uses, and
// Keeplane keeps it and lists where routing still uses it. A cloud model is set
// up through the admin API (the preview's cloud-provider fixture sits behind
// it). Test 1 has the use in place when the page loads, so the page itself says
// it. Test 2 has the use added after the page loaded, so the page asks to
// remove and Keeplane's own server refuses.

const ANSWER = 'mock cloud answer'

async function addModel(admin: Awaited<ReturnType<typeof adminApi>>, name: string) {
  await addCloudModel(admin, name, { key_choice: 'shared', shared_key: cloudProviderKey(), approved_classes: [] })
  expect(await setUpIds(admin), 'only this model is set up (see the order rule in tests/e2e/user-story-cases.md)').toEqual([name])
  const routed = await routing(admin)
  expect(routed.rules).toEqual([])
  expect(routed.levels.some(level => level.changed_by_admin)).toBe(false)
}

async function openEdit(page: Page, name: string) {
  await modelRow(page, name).getByRole('button', { name: 'Edit', exact: true }).click()
  const edit = page.getByRole('dialog', { name: `Edit ${name}` })
  await expect(edit).toBeVisible()
  return edit
}

test('EE-19: removing a model that a persona rule and a level use is refused, and the dialog lists where routing still uses it', async ({ page }) => {
  const admin = await adminApi()
  const name = `ee19-${suffix()}-use`
  let passed = false
  try {
    // Given: a model that the Frontend persona rule and the Simple level, changed by an admin, use.
    await addModel(admin, name)
    await setLevel(admin, 'simple', name)
    await setRule(admin, 'frontend', name)
    await signInAtScreen(page)
    await page.goto('/app/models')
    await expect(levelRow(page, 'Simple')).toHaveText(new RegExp(`^Simple\\s*${name}\\s*·\\s*changed by an admin`))
    await expect(ruleRow(page, 'Frontend')).toContainText(name)

    // When: the admin chooses Remove model.
    const edit = await openEdit(page, name)
    await edit.getByRole('button', { name: 'Remove model', exact: true }).click()

    // Then: Keeplane keeps the model and lists where routing still uses it.
    const inUse = page.getByRole('dialog', { name: `${name} is still in use` })
    await expect(inUse).toBeVisible()
    await expect(inUse.getByText('Routing still sends work to it here:')).toBeVisible()
    await expect(inUse.getByRole('listitem')).toHaveText(['Complexity level: Simple', 'Persona rule: Frontend'])
    await expect(inUse.getByText('Move these to another model first, then remove it.')).toBeVisible()
    await expect(page.getByRole('dialog', { name: `Remove ${name}?` })).toHaveCount(0)
    await inUse.getByRole('button', { name: 'Close', exact: true }).click()
    await expect(inUse).toBeHidden()
    await expect(modelRow(page, name)).toBeVisible()
    expect(await findModel(admin, name)).toMatchObject({ approved: true })
    expect(await gatewayHolds(name), 'the gateway still holds the model').toBe(true)
    expect(await askModel(admin, name), 'the model still gets work').toMatchObject({ status: 200, body: { answer: ANSWER } })

    // And once routing no longer uses it, the same removal goes through.
    expect(await clearRouting(admin)).toEqual([])
    await page.goto('/app/models')
    const again = await openEdit(page, name)
    await again.getByRole('button', { name: 'Remove model', exact: true }).click()
    const confirm = page.getByRole('dialog', { name: `Remove ${name}?` })
    await expect(confirm).toBeVisible()
    await confirm.getByRole('button', { name: 'Remove model', exact: true }).click()
    await expect(confirm).toBeHidden({ timeout: 90_000 })
    await expect(page.getByRole('status')).toContainText(`Removed ${name} from Keeplane and the gateway.`)
    await expect(modelsTable(page).getByRole('cell', { name, exact: true })).toHaveCount(0)
    expect(await findModel(admin, name)).toBeUndefined()
    passed = true
  } finally {
    await finishRouting(admin, { models: [name], passed })
  }
})

test('EE-19: a level changed to the model after the page loaded makes Keeplane refuse the removal and list the level', async ({ page }) => {
  const admin = await adminApi()
  const name = `ee19-${suffix()}-late`
  let passed = false
  try {
    // Given: a model that nothing uses yet, and an admin on its Edit dialog.
    await addModel(admin, name)
    await signInAtScreen(page)
    await page.goto('/app/models')
    const edit = await openEdit(page, name)

    // When: the Standard level is changed to this model (by another admin, after the page loaded), and this admin chooses Remove model and confirms.
    await setLevel(admin, 'standard', name)
    await edit.getByRole('button', { name: 'Remove model', exact: true }).click()
    const confirm = page.getByRole('dialog', { name: `Remove ${name}?` })
    await expect(confirm).toBeVisible()
    await confirm.getByRole('button', { name: 'Remove model', exact: true }).click()

    // Then: Keeplane keeps the model and lists the level that still uses it.
    const inUse = page.getByRole('dialog', { name: `${name} is still in use` })
    await expect(inUse).toBeVisible({ timeout: 60_000 })
    await expect(inUse.getByRole('listitem')).toHaveText(['Complexity level: Standard'])
    await expect(inUse.getByText('Move these to another model first, then remove it.')).toBeVisible()
    await inUse.getByRole('button', { name: 'Close', exact: true }).click()
    await expect(modelRow(page, name)).toBeVisible()
    expect(await findModel(admin, name)).toMatchObject({ approved: true })
    expect(await gatewayHolds(name), 'the gateway still holds the model').toBe(true)
    expect((await routing(admin)).levels.find(level => level.level === 'standard')).toMatchObject({ model_id: name, changed_by_admin: true })
    passed = true
  } finally {
    await finishRouting(admin, { models: [name], passed })
  }
})
