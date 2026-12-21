import { expect, test } from '@playwright/test'
import { adminApi, signInAtScreen, suffix } from './support/keeplane'
import { addButton, findModel, modelRow, openAddModel, restore } from './support/models'

// EE-06 (E2E-06), Spec 004 ST10: "Each developer adds their own key", the
// admin's half. The admin adds a cloud model at Add model and chooses that each
// developer adds their own key. What this proves: no key is asked for or given,
// Keeplane still adds the model (the preview's provider fixture refuses any
// request that carries no key, so Keeplane can only have checked that the
// provider answers), and the model is listed as each developer's own key. The
// developer's half, checking a key when it is added in the command, is not here.

test("EE-06: an admin sets a cloud model so that each developer adds their own key", async ({ page }) => {
  const admin = await adminApi()
  const name = `ee06-${suffix()}-own`
  try {
    expect(await findModel(admin, name)).toBeUndefined()
    await signInAtScreen(page)
    const dialog = await openAddModel(page)
    await dialog.getByLabel('Provider', { exact: true }).selectOption('openai')
    await dialog.getByLabel('Model', { exact: true }).fill(name)
    await expect(dialog.getByLabel('Shared key', { exact: true })).toBeVisible()

    // When: they choose that each developer adds their own key.
    await dialog.getByRole('radio', { name: 'Each developer adds their own key', exact: true }).check()
    await expect(dialog.getByLabel('Shared key', { exact: true })).toHaveCount(0)
    await expect(dialog.getByText('Developers add their own keys from the CLI.')).toBeVisible()
    await addButton(dialog).click()

    // Then: the model is added with no key given, and listed as each developer's own key.
    await expect(dialog).toBeHidden({ timeout: 60_000 })
    await expect(page.getByRole('status')).toContainText(`Added ${name}.`)
    const row = modelRow(page, name)
    await expect(row).toBeVisible()
    await expect(row.getByRole('cell').nth(1)).toHaveText('OpenAI')
    await expect(row.getByRole('cell').nth(3)).toContainText("Each developer's own")
    const entry = await findModel(admin, name)
    expect(entry).toMatchObject({ provider: 'OpenAI', kind: 'cloud', approved: true, key_choice: 'personal' })
  } finally {
    const failures = await restore(admin, [name], null)
    await admin.dispose()
    expect(failures, 'restore').toEqual([])
  }
})
