import { expect, test } from '@playwright/test'
import { adminApi, change, readJson, signInAtScreen, suffix } from './support/keeplane'
import { addButton, cloudProviderKey, findModel, modelRow, modelsTable, openAddModel, restore, setClassMode, typeKey } from './support/models'

// EE-02 (E2E-02), Spec 004 ST10: "Add a cloud model" and "Data classes are
// off". The admin adds an OpenAI model at the Add model dialog of Models and
// routing, with the preview's cloud-provider fixture behind it. The key typed
// is the preview's own disposable one. The page's trace is off because the key
// is typed on it.

test.use({ trace: 'off' })

const ANSWER = 'mock cloud answer'

test('EE-02: with data classes on, an admin adds a cloud model with its key and approved classes', async ({ page }) => {
  const admin = await adminApi()
  const name = `ee02-${suffix()}-on`
  const key = cloudProviderKey()
  let mode: boolean | null = null
  try {
    // Given: data classes are on, and an admin is on Add model.
    mode = await setClassMode(admin, true)
    expect(await findModel(admin, name)).toBeUndefined()
    await signInAtScreen(page)
    const dialog = await openAddModel(page)

    // When: they pick a cloud provider, enter the model, its key and its approved classes, and add it.
    await dialog.getByLabel('Provider', { exact: true }).selectOption('openai')
    await expect(dialog.getByRole('radio', { name: 'One shared key for the organization', exact: true })).toBeChecked()
    await dialog.getByLabel('Model', { exact: true }).fill(name)
    await typeKey(dialog.getByLabel('Shared key', { exact: true }), 'wrong-key-control-123')
    await dialog.getByRole('checkbox', { name: 'Public', exact: true }).check()
    await addButton(dialog).click()

    // Then: the model appears in Models with its key choice and approved classes.
    await expect(dialog).toBeHidden({ timeout: 60_000 })
    await expect(page.getByRole('status')).toContainText(`Added ${name}.`)
    const row = modelRow(page, name)
    await expect(row).toBeVisible()
    await expect(row.getByRole('cell').nth(1)).toHaveText('OpenAI')
    await expect(row.getByRole('cell').nth(2)).toHaveText('Cloud')
    await expect(row.getByRole('cell').nth(3)).toHaveText('Shared')
    await expect(row.getByRole('cell').nth(4)).toHaveText('Public')
    // The key is not shown anywhere on the page or in the list.
    expect((await page.content()).includes(key), 'the key is on the page').toBe(false)

    // Confirmed through the API: the model is set up and registered in the
    // gateway, which answers a question for it through the fixture provider.
    const entry = await findModel(admin, name)
    expect(entry).toMatchObject({ provider: 'OpenAI', kind: 'cloud', approved: true, key_choice: 'shared', approved_classes: ['Public'] })
    const asked = await change(admin, 'POST', '/api/ask', { model: name, prompt: 'Say hello' })
    expect(asked.status(), 'asking the new model').toBe(200)
    expect((await asked.json()).answer).toBe(ANSWER)
    expect(JSON.stringify(await readJson(admin, '/api/models')).includes(key), 'the key is in the model list').toBe(false)
  } finally {
    const failures = await restore(admin, [name], mode)
    await admin.dispose()
    expect(failures, 'restore').toEqual([])
  }
})

test('EE-02: with data classes off, Add model asks for no classes and the model takes work from every project', async ({ page }) => {
  const admin = await adminApi()
  const name = `ee02-${suffix()}-off`
  const key = cloudProviderKey()
  let mode: boolean | null = null
  try {
    // Given: data classes are off.
    mode = await setClassMode(admin, true)
    expect(await findModel(admin, name)).toBeUndefined()
    await signInAtScreen(page)

    // When: an admin adds a model.
    const dialog = await openAddModel(page)
    await dialog.getByLabel('Provider', { exact: true }).selectOption('openai')
    // Then: Add model doesn't ask which classes the model is approved for.
    await expect(dialog.getByLabel('Model', { exact: true })).toBeVisible()
    await expect(dialog.getByText('Approved for')).toHaveCount(0)
    await expect(dialog.getByRole('checkbox')).toHaveCount(0)
    await dialog.getByLabel('Model', { exact: true }).fill(name)
    await typeKey(dialog.getByLabel('Shared key', { exact: true }), key)
    await addButton(dialog).click()
    await expect(dialog).toBeHidden({ timeout: 60_000 })
    await expect(page.getByRole('status')).toContainText(`Added ${name}.`)

    // And: the table has no Approved for column, and the model has no class
    // limit: it is set up, answers, and is approved for no class in particular.
    await expect(modelRow(page, name)).toBeVisible()
    await expect(modelsTable(page).getByRole('columnheader', { name: 'Approved for' })).toHaveCount(0)
    const entry = await findModel(admin, name)
    expect(entry).toMatchObject({ approved: true, key_choice: 'shared', approved_classes: [] })
    const asked = await change(admin, 'POST', '/api/ask', { model: name, prompt: 'Say hello' })
    expect(asked.status(), 'asking the new model').toBe(200)
    expect((await asked.json()).answer).toBe(ANSWER)
  } finally {
    const failures = await restore(admin, [name], mode)
    await admin.dispose()
    expect(failures, 'restore').toEqual([])
  }
})
