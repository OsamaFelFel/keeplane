import { expect, test } from '@playwright/test'
import { adminApi, signInAtScreen, suffix } from './support/keeplane'
import { addButton, findModel, finish, modelRow, openAddModel, startProvider, stopProvider } from './support/models'

// EE-06 (E2E-06), Spec 004 ST10: "Each developer adds their own key", the
// admin's half. The admin adds a cloud model at Add model and chooses that each
// developer adds their own key; no key is typed. What this proves: the add is
// refused while the preview's cloud-provider fixture is stopped (a fault) and
// goes through once it answers again, with no key given, so Keeplane checks that
// the provider answers and nothing more; the model is then listed as each
// developer's own key. The developer's half, a key being checked when it is
// added at the command, is not here.

const TRY_AGAIN = 'Nothing was saved. Check the details and try again.'

test("EE-06: an admin sets a cloud model so that each developer adds their own key", async ({ page }) => {
  const admin = await adminApi()
  const name = `ee06-${suffix()}-own`
  let passed = false
  let providerBack = true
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

    // Keeplane checks the provider: with the provider stopped, nothing is added.
    providerBack = false
    await stopProvider()
    await addButton(dialog).click()
    const failure = dialog.getByRole('alert').filter({ hasText: `${name} wasn't added` })
    await expect(failure).toBeVisible({ timeout: 90_000 })
    await expect(failure).toContainText(`OpenAI didn't answer. ${TRY_AGAIN}`)
    await expect(dialog.getByRole('radio', { name: 'Each developer adds their own key', exact: true })).toBeChecked()

    // With the provider back, the same add goes through, with no key given.
    providerBack = await startProvider()
    expect(providerBack, 'the provider fixture answers again').toBe(true)
    await addButton(dialog).click()

    // Then: the model is added and listed as each developer's own key.
    await expect(dialog).toBeHidden({ timeout: 90_000 })
    await expect(page.getByRole('status')).toContainText(`Added ${name}.`)
    const row = modelRow(page, name)
    await expect(row).toBeVisible()
    await expect(row.getByRole('cell').nth(1)).toHaveText('OpenAI')
    await expect(row.getByRole('cell').nth(3)).toContainText("Each developer's own")
    const entry = await findModel(admin, name)
    expect(entry).toMatchObject({ provider: 'OpenAI', kind: 'cloud', approved: true, key_choice: 'personal' })
    passed = true
  } finally {
    const more: string[] = []
    if (!providerBack && !(await startProvider())) more.push('the provider fixture was not put back')
    await finish(admin, [name], null, passed, more)
  }
})
