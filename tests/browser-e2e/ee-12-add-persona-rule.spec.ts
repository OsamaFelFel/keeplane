import { expect, test } from '@playwright/test'
import { adminApi, signInAtScreen, suffix } from './support/keeplane'
import { addCloudModel, cloudProviderKey } from './support/models'
import { finishRouting, routing, ruleRow, setUpIds } from './support/routing'

// EE-12 (E2E-12), Spec 004 ST15: "Add a persona rule". An admin sends one
// persona's work to a chosen model at Add persona rule. A cloud model is set up
// through the admin API (the preview's cloud-provider fixture sits behind it).
// Not covered: "The rule applies" (the task going to that model), which needs
// the command to send a persona (the governance file holds it back, EE-13).

test("EE-12: an admin adds a rule that sends a persona's work to a chosen model", async ({ page }) => {
  const admin = await adminApi()
  const name = `ee12-${suffix()}-rule`
  let passed = false
  try {
    // Given: a model is set up and no persona has a rule.
    expect(await setUpIds(admin), 'no model is set up before this test (see the order rule in tests/e2e/user-story-cases.md)').toEqual([])
    await addCloudModel(admin, name, { key_choice: 'shared', shared_key: cloudProviderKey(), approved_classes: [] })
    expect(await setUpIds(admin)).toEqual([name])
    expect((await routing(admin)).rules, 'no persona rule before this test').toEqual([])
    await signInAtScreen(page)
    await page.goto('/app/models')
    const table = page.getByRole('region', { name: 'Persona rules table' })
    await expect(table.getByText('No persona rules yet')).toBeVisible()

    // When: the admin opens Add rule, picks a persona and the model, and adds the rule.
    await page.getByRole('button', { name: 'Add rule', exact: true }).click()
    const dialog = page.getByRole('dialog', { name: 'Add persona rule' })
    await expect(dialog).toBeVisible()
    await dialog.getByLabel('When the persona is', { exact: true }).selectOption({ label: 'Frontend' })
    await dialog.getByLabel('Route to', { exact: true }).selectOption(name)
    await dialog.getByRole('button', { name: 'Add rule', exact: true }).click()

    // Then: the rule shows under Persona rules, and it is still there after a reload.
    await expect(dialog).toBeHidden({ timeout: 30_000 })
    await expect(page.getByRole('status')).toContainText(`Frontend's work now goes to ${name}.`)
    await expect(table.getByText('No persona rules yet')).toHaveCount(0)
    await expect(ruleRow(page, 'Frontend')).toContainText(name)
    await expect(table.getByRole('row')).toHaveCount(2)
    await page.goto('/app/models')
    await expect(ruleRow(page, 'Frontend')).toContainText(name)
    expect((await routing(admin)).rules).toEqual([{ persona: 'frontend', name: 'Frontend', model_id: name, model_set_up: true }])
    passed = true
  } finally {
    await finishRouting(admin, { models: [name], passed })
  }
})
