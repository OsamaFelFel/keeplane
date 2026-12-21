import { expect, test } from '@playwright/test'
import { adminApi, change, signInAtScreen, suffix } from './support/keeplane'
import { addCloudModel, cloudProviderKey, findModel, modelRow, restore, setClassMode } from './support/models'

// EE-17 (E2E-17), Spec 004 ST23: "Edit a model" and "Keep the shared key". An
// admin edits a cloud model's approved classes at Edit model and leaves
// Replace shared key empty. The key choice is not changed here: on Keeplane's
// own gateway Edit offers only the model's own key choice (a shared key can't
// be picked, and No key can't be picked for a model that has a shared key), so
// the one change a screen can make to a model that can be added in this
// preview is its approved classes.

test("EE-17: an admin edits a model's approved classes and the shared key is kept", async ({ page }) => {
  const admin = await adminApi()
  const name = `ee17-${suffix()}-edit`
  const key = cloudProviderKey()
  let mode: boolean | null = null
  try {
    // Given: data classes are on and a cloud model has a shared key and one class.
    mode = await setClassMode(admin, true)
    await addCloudModel(admin, name, { key_choice: 'shared', shared_key: key, approved_classes: ['Internal'] })
    await signInAtScreen(page)
    await page.goto('/app/models')
    await expect(modelRow(page, name).getByRole('cell').nth(4)).toHaveText('Public')

    // When: an admin edits it, leaves Replace shared key empty and saves.
    await modelRow(page, name).getByRole('button', { name: 'Edit', exact: true }).click()
    const dialog = page.getByRole('dialog', { name: `Edit ${name}` })
    await expect(dialog).toBeVisible()
    await expect(dialog.getByRole('radio', { name: 'One shared key for the organization', exact: true })).toBeChecked()
    await expect(dialog.getByLabel('Replace shared key', { exact: true })).toHaveValue('')
    await expect(dialog.getByText('Leave it empty to keep the current key.')).toBeVisible()
    await expect(dialog.getByRole('checkbox', { name: 'Public', exact: true })).toBeChecked()
    await dialog.getByRole('checkbox', { name: 'Public', exact: true }).uncheck()
    await dialog.getByRole('checkbox', { name: 'Internal', exact: true }).check()
    await dialog.getByRole('button', { name: 'Save', exact: true }).click()

    // Then: Keeplane checked the model still answers and Models shows the change.
    await expect(dialog).toBeHidden({ timeout: 90_000 })
    await expect(page.getByRole('status')).toContainText(`Saved ${name}.`)
    await expect(modelRow(page, name).getByRole('cell').nth(4)).toHaveText('Internal')
    await expect(modelRow(page, name).getByRole('cell').nth(3)).toHaveText('Shared')

    // And the current key is kept: still shared, the new classes saved, and
    // the model still answers through the provider, which takes only that key.
    expect(await findModel(admin, name)).toMatchObject({ key_choice: 'shared', approved: true, approved_classes: ['Internal'] })
    const asked = await change(admin, 'POST', '/api/ask', { model: name, prompt: 'Say hello' })
    expect(asked.status(), 'asking the edited model').toBe(200)
    expect((await asked.json()).answer).toBe('mock cloud answer')
  } finally {
    const failures = await restore(admin, [name], mode)
    await admin.dispose()
    expect(failures, 'restore').toEqual([])
  }
})
