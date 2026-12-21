import { expect, test } from '@playwright/test'
import { adminApi, change, signInAtScreen, suffix } from './support/keeplane'
import { addButton, findModel, modelRow, openAddModel, RUNNER_ADDRESS, restore, setClassMode } from './support/models'
import { StandInRunner } from './support/runner'

// EE-03 (E2E-03), Spec 004 ST10: "Add a model from a local runner". The admin
// gives a runner's address, chooses Find models, picks the model it serves and
// adds it. The runner is the stand-in on the host; it reports a context window
// the way a llama.cpp runner does and answers the check Keeplane makes.

test('EE-03: an admin adds a model from a local runner by its address and the models it serves', async ({ page }) => {
  const admin = await adminApi()
  const name = `ee03-${suffix()}-a`
  const runner = await StandInRunner.start()
  let mode: boolean | null = null
  try {
    // Given: data classes are on, and an admin is on Add model.
    mode = await setClassMode(admin, true)
    runner.serve(name + '-other', 8192)
    expect(await findModel(admin, name)).toBeUndefined()
    await signInAtScreen(page)
    const dialog = await openAddModel(page)

    // When: they pick a local runner, enter its address and choose Find models.
    await expect(dialog.getByLabel('Provider', { exact: true })).toHaveValue('runner')
    await dialog.getByLabel('Runner address').fill(RUNNER_ADDRESS)
    await expect(dialog.getByLabel('Model', { exact: true })).toBeDisabled()
    await dialog.getByRole('button', { name: 'Find models' }).click()

    // Then: Keeplane lists the models that runner serves, and no key is asked for.
    const choice = dialog.getByLabel('Model', { exact: true })
    await expect(choice.locator('option')).toHaveText(['Choose a model', name])
    await expect(dialog.getByLabel('Shared key', { exact: true })).toHaveCount(0)
    await expect(dialog.getByRole('radio')).toHaveCount(0)

    // When: they pick the model, choose its approved classes and add it.
    await choice.selectOption(name)
    await expect(dialog.getByText('Active context: 8,192 tokens.')).toBeVisible()
    await dialog.getByRole('checkbox', { name: 'Public', exact: true }).check()
    await addButton(dialog).click()

    // Then: the model appears in Models as Local, with no key.
    await expect(dialog).toBeHidden({ timeout: 60_000 })
    await expect(page.getByRole('status')).toContainText(`Added ${name}.`)
    const row = modelRow(page, name)
    await expect(row).toBeVisible()
    await expect(row.getByRole('cell').nth(1)).toHaveText('Local runner')
    await expect(row.getByRole('cell').nth(2)).toHaveText('Local')
    await expect(row.getByRole('cell').nth(3)).toHaveText('None')
    await expect(row.getByRole('cell').nth(4)).toHaveText('Public')

    // Confirmed beside the screen: Keeplane saved it with no key, and the
    // stand-in runner was asked a question (the check, then the gateway's).
    const entry = await findModel(admin, name)
    expect(entry).toMatchObject({ approved: true, key_choice: 'none', approved_classes: ['Public'] })
    expect(runner.completions, 'the runner was asked to answer').toBeGreaterThan(0)
    const asked = await change(admin, 'POST', '/api/ask', { model: name, prompt: 'Say hello' })
    expect(asked.status(), 'asking the new model').toBe(200)
  } finally {
    const failures = await restore(admin, [name], mode)
    await runner.stop()
    await admin.dispose()
    expect(failures, 'restore').toEqual([])
  }
})
